#!/usr/bin/env python3
"""
headroom server - collects Claude Code plan-limit reports from each team member
and exposes them as Prometheus metrics.

Each member's Claude Code status line (agent/headroom_statusline.py) POSTs a
small JSON report: the 5-hour and weekly limit usage % that Claude Code
receives for Pro/Max subscribers, plus when each window resets.
No prompts, code or file names are ever sent.

Endpoints
  POST /report   Authorization: Bearer <HEADROOM_TOKEN>   body: report JSON
  GET  /metrics  Prometheus scrape
  GET  /healthz  liveness

Env
  HEADROOM_TOKEN   shared team token (required)
  MEMBERS_FILE     members.yaml (default /config/members.yaml)
  STATE_FILE       where latest reports are persisted (default /data/state.json)
  LISTEN_PORT      default 8080
"""
import json
import logging
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import yaml
from prometheus_client import CollectorRegistry, generate_latest, CONTENT_TYPE_LATEST
from prometheus_client.core import GaugeMetricFamily

TOKEN = os.getenv("HEADROOM_TOKEN", "")
MEMBERS_FILE = os.getenv("MEMBERS_FILE", "/config/members.yaml")
STATE_FILE = os.getenv("STATE_FILE", "/data/state.json")
PORT = int(os.getenv("LISTEN_PORT", "8080"))
MAX_BODY = 8 * 1024
WEEK = 7 * 24 * 3600
FIVE_H = 5 * 3600
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("headroom")

_lock = threading.Lock()
_state = {}  # member -> latest report dict


def load_state():
    global _state
    try:
        with open(STATE_FILE) as f:
            _state = json.load(f)
        log.info("loaded state for %d members", len(_state))
    except FileNotFoundError:
        _state = {}
    except Exception as e:
        log.warning("could not read state file: %s", e)
        _state = {}


def save_state():
    tmp = STATE_FILE + ".tmp"
    os.makedirs(os.path.dirname(STATE_FILE) or ".", exist_ok=True)
    with open(tmp, "w") as f:
        json.dump(_state, f)
    os.replace(tmp, STATE_FILE)


def load_members():
    """Returns list of member names from members.yaml (roster), or [] if absent."""
    try:
        with open(MEMBERS_FILE) as f:
            cfg = yaml.safe_load(f) or {}
        return [str(m["name"]).lower() for m in cfg.get("members", []) if m.get("name")]
    except FileNotFoundError:
        return []


def num(v, lo=0.0, hi=1000.0):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if lo <= x <= hi else None


def clean_window(w):
    if not isinstance(w, dict):
        return None
    pct = num(w.get("used_percentage"), 0, 1000)
    reset = num(w.get("resets_at"), 1.5e9, 4e9)
    if pct is None:
        return None
    return {"used_percentage": pct, "resets_at": reset}


def window_values(w, length, now):
    """Effective (used%, resets_at, elapsed_fraction) for a window; a window
    whose reset time has passed counts as 0% used."""
    if not w:
        return None
    pct, reset = w["used_percentage"], w.get("resets_at")
    if reset and now >= reset:
        return 0.0, None, None
    elapsed = None
    if reset:
        elapsed = min(max(1 - (reset - now) / length, 0.0), 1.0)
    return pct, reset, elapsed


class HeadroomCollector:
    def collect(self):
        now = time.time()
        roster = load_members()
        with _lock:
            snap = dict(_state)
        names = sorted(set(roster) | set(snap))

        g = lambda n, d: GaugeMetricFamily(n, d, labels=["member"])
        five = g("headroom_five_hour_used_percent", "5-hour limit used (%)")
        five_reset = g("headroom_five_hour_resets_at", "5-hour window reset (unix)")
        week = g("headroom_weekly_used_percent", "Weekly limit used (%)")
        week_left = g("headroom_weekly_remaining_percent", "Weekly limit remaining (%)")
        week_reset = g("headroom_weekly_resets_at", "Weekly window reset (unix)")
        week_elapsed = g("headroom_weekly_elapsed_percent", "How far through the weekly window (%)")
        week_proj = g("headroom_weekly_projected_percent",
                      "Projected weekly usage at reset at current pace (%)")
        spare = g("headroom_weekly_spare_at_reset_percent",
                  "Projected unused weekly capacity at reset (%)")
        session_cost = g("headroom_last_session_cost_usd",
                         "Estimated cost of the member's latest Claude Code session (USD)")
        last_seen = g("headroom_last_seen_timestamp", "Last report from member (unix)")
        reporting = g("headroom_member_reporting", "1 if the member has ever reported")

        for m in names:
            r = snap.get(m)
            reporting.add_metric([m], 1 if r else 0)
            if not r:
                continue
            last_seen.add_metric([m], r["received_at"])
            if r.get("session_cost_usd") is not None:
                session_cost.add_metric([m], r["session_cost_usd"])

            fv = window_values(r.get("five_hour"), FIVE_H, now)
            if fv:
                five.add_metric([m], fv[0])
                if fv[1]:
                    five_reset.add_metric([m], fv[1])

            wv = window_values(r.get("seven_day"), WEEK, now)
            if wv:
                pct, reset, elapsed = wv
                week.add_metric([m], pct)
                week_left.add_metric([m], max(100 - pct, 0))
                if reset:
                    week_reset.add_metric([m], reset)
                if elapsed is not None:
                    week_elapsed.add_metric([m], elapsed * 100)
                    # Pace projection needs a bit of the week behind it to be meaningful
                    if elapsed >= 0.05:
                        proj = min(pct / elapsed, 999)
                        week_proj.add_metric([m], proj)
                        spare.add_metric([m], max(100 - proj, 0))

        yield from (five, five_reset, week, week_left, week_reset, week_elapsed,
                    week_proj, spare, session_cost, last_seen, reporting)

        total = GaugeMetricFamily("headroom_members_total", "Members in roster or reporting")
        total.add_metric([], len(names))
        yield total


REGISTRY = CollectorRegistry()
REGISTRY.register(HeadroomCollector())


class Handler(BaseHTTPRequestHandler):
    server_version = "headroom/1.0"

    def log_message(self, fmt, *args):
        log.debug("%s " + fmt, self.address_string(), *args)

    def _send(self, code, body=b"", ctype="text/plain; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/metrics":
            self._send(200, generate_latest(REGISTRY), CONTENT_TYPE_LATEST)
        elif self.path == "/healthz":
            self._send(200, b"ok\n")
        else:
            self._send(404, b"not found\n")

    def do_POST(self):
        if self.path != "/report":
            return self._send(404, b"not found\n")
        if self.headers.get("Authorization", "") != f"Bearer {TOKEN}":
            return self._send(401, b"unauthorized\n")
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return self._send(413, b"bad size\n")
        try:
            body = json.loads(self.rfile.read(length))
        except json.JSONDecodeError:
            return self._send(400, b"bad json\n")

        member = str(body.get("member", "")).strip().lower()
        if not NAME_RE.match(member):
            return self._send(400, b"bad member name\n")
        rl = body.get("rate_limits") or {}
        report = {
            "received_at": time.time(),
            "five_hour": clean_window(rl.get("five_hour")),
            "seven_day": clean_window(rl.get("seven_day")),
            "session_cost_usd": num(body.get("session_cost_usd"), 0, 1e5),
            "agent_version": str(body.get("agent_version", ""))[:20],
        }
        with _lock:
            prev = _state.get(member, {})
            # Keep the last known window if this report lacks it (e.g. a fresh
            # session before its first response)
            for k in ("five_hour", "seven_day"):
                if report[k] is None and prev.get(k):
                    report[k] = prev[k]
            _state[member] = report
            try:
                save_state()
            except Exception as e:
                log.warning("could not persist state: %s", e)
        log.info("report from %s: 5h=%s week=%s", member,
                 (report["five_hour"] or {}).get("used_percentage"),
                 (report["seven_day"] or {}).get("used_percentage"))
        self._send(204)


def main():
    if not TOKEN or len(TOKEN) < 16:
        raise SystemExit("HEADROOM_TOKEN must be set (16+ chars)")
    load_state()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    log.info("headroom server on :%d", PORT)
    srv.serve_forever()


if __name__ == "__main__":
    main()
