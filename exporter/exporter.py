#!/usr/bin/env python3
"""
Team token-usage exporter for Prometheus.

Polls the Anthropic Usage & Cost Analytics API (Admin key) and exposes
per-member token usage, spend and budget headroom as Prometheus metrics.

Members are mapped to API keys in members.yaml. Each member gets a monthly
budget; "remaining" tells you who has headroom you can reallocate.

Env vars:
  ANTHROPIC_ADMIN_KEY   Admin API key (sk-ant-admin01-...). Required unless MOCK=1.
  MEMBERS_FILE          Path to members.yaml (default: /config/members.yaml)
  POLL_INTERVAL         Seconds between API polls (default: 300)
  LISTEN_PORT           Metrics port (default: 9488)
  MOCK                  "1" = generate fake data (demo without a key)
  LOG_LEVEL             INFO / DEBUG
"""
import logging
import os
import random
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone

import requests
import yaml
from prometheus_client import Gauge, start_http_server

API_BASE = os.getenv("ANTHROPIC_API_BASE", "https://api.anthropic.com")
API_VERSION = os.getenv("ANTHROPIC_VERSION", "2026-10-21")
ANALYTICS_BETA = os.getenv("ANALYTICS_BETA", "analytics-usage-cost-2026-08-24")
ADMIN_KEY = os.getenv("ANTHROPIC_ADMIN_KEY", "")
MEMBERS_FILE = os.getenv("MEMBERS_FILE", "/config/members.yaml")
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "300"))
LISTEN_PORT = int(os.getenv("LISTEN_PORT", "9488"))
MOCK = os.getenv("MOCK", "0") == "1"

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("usage-exporter")

TOKEN_TYPES = ("uncached_input", "cache_read", "cache_write_5m", "cache_write_1h", "output")

# ---------------------------------------------------------------- metrics
L_MEMBER = ["member", "api_key_id"]

tokens_mtd = Gauge("team_llm_tokens_mtd", "Tokens used month-to-date (UTC)",
                   L_MEMBER + ["model", "token_type"])
tokens_today = Gauge("team_llm_tokens_today", "Tokens used today so far (UTC, partial)",
                     L_MEMBER + ["token_type"])
requests_mtd = Gauge("team_llm_requests_mtd", "Requests month-to-date", L_MEMBER)
spend_mtd = Gauge("team_llm_spend_usd_mtd", "Spend month-to-date in USD", L_MEMBER)
budget = Gauge("team_llm_budget_usd", "Monthly budget in USD", L_MEMBER)
remaining = Gauge("team_llm_budget_remaining_usd", "Budget minus spend (can go negative)", L_MEMBER)
used_ratio = Gauge("team_llm_budget_used_ratio", "Spend / budget (0..1+)", L_MEMBER)
projected = Gauge("team_llm_spend_projected_usd", "Linear month-end spend projection", L_MEMBER)

data_refreshed = Gauge("team_llm_data_refreshed_timestamp", "API data_refreshed_at (unix)")
last_success = Gauge("team_llm_exporter_last_success_timestamp", "Last successful poll (unix)")
poll_errors = Gauge("team_llm_exporter_poll_errors", "Consecutive failed polls")
unmapped_spend = Gauge("team_llm_unmapped_spend_usd_mtd",
                       "Spend on API keys not listed in members.yaml")


# ---------------------------------------------------------------- config
def load_members(path):
    """Returns ({api_key_id: member_name}, {member_name: budget_usd})."""
    with open(path) as f:
        cfg = yaml.safe_load(f) or {}
    default_budget = float(cfg.get("default_monthly_budget_usd", 0))
    key_to_member, budgets = {}, {}
    for m in cfg.get("members", []):
        name = m["name"]
        budgets[name] = float(m.get("monthly_budget_usd", default_budget))
        for k in m.get("api_key_ids", []):
            key_to_member[k] = name
    return key_to_member, budgets


# ---------------------------------------------------------------- API client
class AnalyticsClient:
    def __init__(self, admin_key):
        self.s = requests.Session()
        self.s.headers.update({
            "x-api-key": admin_key,
            "anthropic-version": API_VERSION,
            "anthropic-beta": ANALYTICS_BETA,
            "User-Agent": "team-usage-exporter/1.0",
        })

    def _get_all(self, path, params):
        rows, page = [], None
        while True:
            p = list(params)
            if page:
                p.append(("page", page))
            for attempt in range(4):
                r = self.s.get(f"{API_BASE}{path}", params=p, timeout=30)
                if r.status_code == 429 or r.status_code >= 500:
                    wait = int(r.headers.get("retry-after", 2 ** (attempt + 1)))
                    log.warning("%s %s -> %s, retry in %ss", path, r.status_code, r.reason, wait)
                    time.sleep(wait)
                    continue
                break
            r.raise_for_status()
            body = r.json()
            rows.extend(body.get("data", []))
            self.refreshed_at = body.get("data_refreshed_at") or getattr(self, "refreshed_at", None)
            if not body.get("has_more"):
                return rows
            page = body.get("next_page")

    def usage(self, start, end, group_by, bucket=None):
        p = [("starting_at", start), ("ending_at", end), ("limit", "1000")]
        p += [("group_by[]", g) for g in group_by]
        if bucket:
            p.append(("time_bucket_width", bucket))
        return self._get_all("/v1/organizations/analytics/usage", p)

    def cost(self, start, end, group_by):
        p = [("starting_at", start), ("ending_at", end), ("limit", "1000")]
        p += [("group_by[]", g) for g in group_by]
        return self._get_all("/v1/organizations/analytics/cost", p)


def split_tokens(u):
    cc = u.get("cache_creation") or {}
    return {
        "uncached_input": u.get("uncached_input_tokens", 0) or 0,
        "cache_read": u.get("cache_read_input_tokens", 0) or 0,
        "cache_write_5m": cc.get("ephemeral_5m_input_tokens", 0) or 0,
        "cache_write_1h": cc.get("ephemeral_1h_input_tokens", 0) or 0,
        "output": u.get("output_tokens", 0) or 0,
    }


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- mock data
def mock_rows(key_to_member, now):
    """Deterministic-ish fake data so the stack can be demoed with no key."""
    models = ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"]
    price = {"claude-sonnet-5-5": 6e-6, "claude-opus-5-5": 25e-6, "claude-haiku-5-5": 1.5e-6}
    day_frac = (now.day - 1 + now.hour / 24) / 30
    usage_mtd, usage_today, cost_rows = [], [], []
    for i, key in enumerate(sorted(key_to_member)):
        rnd = random.Random(i)
        intensity = rnd.uniform(0.1, 1.6)  # some members heavy, some light
        total_cost = 0.0
        for m in models:
            base = int(rnd.uniform(1e5, 1.6e6) * intensity * max(day_frac, 0.03))
            u = {"uncached_input_tokens": base, "cache_read_input_tokens": base * 2,
                 "cache_creation": {"ephemeral_5m_input_tokens": base // 5, "ephemeral_1h_input_tokens": 0},
                 "output_tokens": base // 3, "requests": base // 2000 + 1}
            usage_mtd.append({"group": {"api_key_id": key, "model": m}, "usage": u})
            total_cost += sum(split_tokens(u).values()) * price[m]
        t = int(rnd.uniform(1e4, 2e5) * intensity * (1 + 0.1 * random.random()))
        usage_today.append({"group": {"api_key_id": key},
                            "usage": {"uncached_input_tokens": t, "output_tokens": t // 3}})
        cost_rows.append({"group": {"api_key_id": key},
                          "cost": {"amount": f"{total_cost * 100:.6f}", "currency": "USD"}})
    return usage_mtd, usage_today, cost_rows, iso(now)


# ---------------------------------------------------------------- poll loop
def poll_once(client):
    key_to_member, budgets = load_members(MEMBERS_FILE)
    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    if MOCK:
        usage_mtd, usage_today, cost_rows, refreshed = mock_rows(key_to_member, now)
    else:
        # On the 1st, MTD can be a zero-length window; API needs start < end.
        end = iso(now)
        usage_mtd = client.usage(iso(month_start), end, ["api_key_id", "model"])
        usage_today = client.usage(iso(day_start), end, ["api_key_id"]) if now > day_start else []
        cost_rows = client.cost(iso(month_start), end, ["api_key_id"])
        refreshed = client.refreshed_at

    def member_of(key):
        return key_to_member.get(key or "", None)

    # Reset so removed members / keys disappear
    for g in (tokens_mtd, tokens_today, requests_mtd, spend_mtd, budget,
              remaining, used_ratio, projected):
        g.clear()

    reqs = defaultdict(int)
    for row in usage_mtd:
        key = row["group"].get("api_key_id")
        member = member_of(key)
        if member is None:
            member, key = "unmapped", key or "none"
        for tt, v in split_tokens(row["usage"]).items():
            tokens_mtd.labels(member, key, row["group"].get("model") or "unknown", tt).inc(v)
        reqs[(member, key)] += row["usage"].get("requests", 0) or 0
    for (member, key), v in reqs.items():
        requests_mtd.labels(member, key).set(v)

    for row in usage_today:
        key = row["group"].get("api_key_id")
        member = member_of(key) or "unmapped"
        for tt, v in split_tokens(row["usage"]).items():
            tokens_today.labels(member, key or "none", tt).inc(v)

    spend_by_member = defaultdict(float)
    key_of_member = {}
    unmapped = 0.0
    for row in cost_rows:
        key = row["group"].get("api_key_id")
        usd = float(row["cost"]["amount"]) / 100.0  # amounts are cents
        member = member_of(key)
        if member is None:
            unmapped += usd
            continue
        spend_by_member[member] += usd
        key_of_member.setdefault(member, key)
    unmapped_spend.set(unmapped)

    elapsed = (now - month_start).total_seconds()
    if now.month == 12:
        next_month = month_start.replace(year=now.year + 1, month=1)
    else:
        next_month = month_start.replace(month=now.month + 1)
    month_secs = (next_month - month_start).total_seconds()

    # Every member in config gets budget series, even with zero spend
    member_keys = defaultdict(list)
    for k, m in key_to_member.items():
        member_keys[m].append(k)
    for member, b in budgets.items():
        label_key = ",".join(sorted(member_keys.get(member, []))) or "none"
        s = spend_by_member.get(member, 0.0)
        spend_mtd.labels(member, label_key).set(s)
        budget.labels(member, label_key).set(b)
        remaining.labels(member, label_key).set(b - s)
        used_ratio.labels(member, label_key).set(s / b if b > 0 else 0)
        projected.labels(member, label_key).set(s * month_secs / max(elapsed, 3600))

    if refreshed:
        try:
            data_refreshed.set(datetime.fromisoformat(refreshed.replace("Z", "+00:00")).timestamp())
        except ValueError:
            pass
    last_success.set(time.time())
    log.info("poll ok: %d members, team spend MTD $%.2f, unmapped $%.2f",
             len(budgets), sum(spend_by_member.values()), unmapped)


def main():
    if not MOCK and not ADMIN_KEY:
        raise SystemExit("ANTHROPIC_ADMIN_KEY is not set (or set MOCK=1 for demo data)")
    client = None if MOCK else AnalyticsClient(ADMIN_KEY)
    start_http_server(LISTEN_PORT)
    log.info("metrics on :%d, polling every %ss%s", LISTEN_PORT, POLL_INTERVAL, " (MOCK)" if MOCK else "")
    errors = 0
    while True:
        try:
            poll_once(client)
            errors = 0
        except Exception as e:  # keep serving last-known metrics
            errors += 1
            log.error("poll failed (%d in a row): %s", errors, e)
        poll_errors.set(errors)
        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
