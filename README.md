# headroom

[![CI](https://github.com/SujeethDurairaj/headroom/actions/workflows/ci.yml/badge.svg)](https://github.com/SujeethDurairaj/headroom/actions/workflows/ci.yml)

See how much of their Claude plan each teammate has used, in one dashboard. It's for teams where everyone has their **own personal Claude Pro/Max account** and uses **Claude Code**.

It answers two questions:

- Who is close to their 5-hour or weekly limit?
- Who will leave capacity unused this week, so work can go to them?

## How it works

```
 Each laptop (Claude Code)                     Your server
 ─────────────────────────                     ───────────────────────────────
 status line script  ── 5h %, week % ──▶  /report     ─▶ headroom server ─┐
 built-in telemetry  ── tokens, cost ──▶  /v1/metrics ─▶ OTel collector ──┤─▶ Prometheus ─▶ Grafana
 (optional)                                (Caddy, HTTPS)                  │
```

- Claude Code gives its status line your **real plan usage**: the 5-hour and weekly limit percentages, plus when each one resets. headroom's status line script shows these numbers in your terminal and sends them to the team server.
- Optionally, Claude Code's **built-in OpenTelemetry** adds token counts, an API-equivalent cost and active coding time.
- **What's never sent:** prompts, code, file names, paths or repo names. Telemetry runs with prompt logging off and event logs disabled. The collector also drops session and account IDs.

## Admin setup (once)

You need a small Linux server (an EC2 t3.small is plenty) and a domain name pointing to it.

```bash
git clone https://github.com/SujeethDurairaj/headroom && cd headroom
cp .env.example .env
# edit .env: HEADROOM_TOKEN=$(openssl rand -hex 24), HEADROOM_DOMAIN=headroom.yourco.com
# edit members.yaml: one line per teammate (short lowercase names)
docker compose up -d --build
```

To use the published images instead of building locally (built automatically on every GitHub release):

```bash
docker compose pull server && docker compose up -d --no-build
# pin a version: HEADROOM_VERSION=1.0.0 in .env
```

- Laptops talk to `https://<HEADROOM_DOMAIN>`. Caddy gets the HTTPS certificate automatically.
- Grafana, Prometheus and the internal ports listen on `127.0.0.1` only. Reach them with `ssh -L 3000:localhost:3000 your-server` and then open http://localhost:3000.
- Open ports 80 and 443 in the security group. Keep everything else closed.

## Member setup (2 minutes each)

See [docs/TEAM-SETUP.md](docs/TEAM-SETUP.md). It's written so you can forward it to your team.

## Dashboard

| Panel | Meaning |
|---|---|
| Weekly limit used | Everyone's weekly % at a glance |
| Who has spare capacity | Ranked by projected unused capacity at the weekly reset |
| Weekly / 5-hour over time | Usage patterns, and who hits limits and when |
| Tokens, value, active time | Telemetry: how much each seat is actually used |
| Agent last seen | Whose agent stopped reporting |

**Projected at reset** is current weekly % divided by how far through the week that person is. For example, someone at 20% who is 43% of the way through their week is on pace for about 47%, so about 53% would be left unused.

## Alerts (`prometheus/alerts.yml`)

- Near the weekly limit (above 85%)
- On pace to run out before the reset
- Likely to leave more than 60% unused
- Agent silent for 3 days
- On the roster but never set up

## Limits to know about

- **The numbers update only while someone uses Claude Code.** A person who is idle keeps their last reported %. The server treats a window as 0% once its reset time passes.
- **Each person's reset time is different.** Weekly windows are per account, so the dashboard shows each person's own reset time.
- **Chat on claude.ai isn't tracked separately.** Plan limits are shared across claude.ai and Claude Code, so the % shown includes chat usage, but only gets refreshed when the person uses Claude Code.
- **Usage can't be moved between accounts.** headroom shows where spare capacity is. Each person still works on their own account.

## Optional: API-organization mode

If the team later moves to a shared API organization, `api-exporter/` tracks spend per API key against budgets. Start it with `docker compose --profile api up -d`.
