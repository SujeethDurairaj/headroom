# headroom

Team token usage & budget dashboard.

Shows per-member token usage, spend and **remaining budget**, so you can see who has headroom and move it to whoever needs it.

```
Anthropic Analytics API  ->  exporter (Python)  ->  Prometheus  ->  Grafana
   (Admin key, polled)         :9488                 :9090          :3000
```

## How the "pool" works

All 10 people share **one API organization** (one credit balance). Each person gets their own API key. The dashboard tracks each key's spend against a soft monthly budget set in `members.yaml`.

- **Remaining** = budget minus spend. The person with the most remaining has spare capacity.
- **Reallocating** means editing two numbers in `members.yaml`, for example taking $20 off member-05 and adding it to sujeeth. The exporter re-reads the file on every poll, so no restart is needed.
- If you also want **hard caps**, put each person in their own Console workspace and set workspace spend limits there. The dashboard keeps working because it reads by API key.

## Quick start

```bash
cp .env.example .env

# 1) Demo on fake data first
sed -i 's/^MOCK=0/MOCK=1/' .env
docker compose up -d --build
# open http://localhost:3000  (admin / GRAFANA_ADMIN_PASSWORD)

# 2) Switch to real data
#    - Console > Settings > Admin keys -> create key, put it in ANTHROPIC_ADMIN_KEY
#    - Console > Settings > API keys   -> copy each person's key ID into members.yaml
sed -i 's/^MOCK=1/MOCK=0/' .env
docker compose up -d
```

## Dashboard panels

| Panel | What it tells you |
|---|---|
| Team spend / budget / pool remaining / projected | Is the team on track this month |
| Budget used per member | Who is close to their limit (green / orange / red) |
| Who has headroom | Table sorted by remaining budget: borrow from the top rows |
| Spend over time | Who is burning fast this month |
| Tokens by model | Opus vs Sonnet vs Haiku mix (the biggest cost lever) |
| Tokens today | Today's activity, split by input, output and cache |
| Health | Failed polls and spend on keys you forgot to map |

## Alerts (`prometheus/alerts.yml`)

- A member is above 80% of their budget
- A member is projected to go over budget by month end
- The team pool is below 10%
- The exporter is stale
- There's spend on unmapped API keys

To get notified, connect Alertmanager to Slack or email.

## Metrics

| Metric | Labels |
|---|---|
| `team_llm_tokens_mtd` | member, api_key_id, model, token_type |
| `team_llm_tokens_today` | member, api_key_id, token_type |
| `team_llm_requests_mtd` | member, api_key_id |
| `team_llm_spend_usd_mtd` | member, api_key_id |
| `team_llm_budget_usd` / `_remaining_usd` / `_used_ratio` | member, api_key_id |
| `team_llm_spend_projected_usd` | member, api_key_id |
| `team_llm_unmapped_spend_usd_mtd`, `team_llm_data_refreshed_timestamp`, `team_llm_exporter_*` | none |

## Notes

- **Data lag:** usage usually shows up in the API within about 4 hours and can take up to 24 hours. So this is a budget view, not a real-time meter. The "Data freshness" stat shows how old the data is.
- **Month boundaries** are UTC. The dashboard displays in IST.
- **Polling:** the default is every 300 s. Keep it at 60 s or more.
- **API:** the exporter uses `GET /v1/organizations/analytics/usage` and `/cost` with the `analytics-usage-cost-2026-08-24` beta header. Both are configurable through env vars if the version changes.
- **Security:** the Admin key can manage the whole org. Keep `.env` out of git, and consider running the stack on an internal host or behind SSO.
