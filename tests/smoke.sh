#!/usr/bin/env bash
# End-to-end: start server, install agent into a throwaway HOME, run the
# status line with sample Claude Code input, check metrics, then uninstall.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(mktemp -d)
TOKEN=ci-token-0123456789abcdef
PORT=18099
trap 'kill $SRV 2>/dev/null || true; rm -rf "$WORK"' EXIT

HEADROOM_TOKEN=$TOKEN MEMBERS_FILE="$ROOT/members.yaml" STATE_FILE="$WORK/state.json" \
  LISTEN_PORT=$PORT python3 "$ROOT/server/server.py" > "$WORK/server.log" 2>&1 &
SRV=$!
for _ in $(seq 20); do curl -sf "localhost:$PORT/healthz" >/dev/null && break; sleep 0.25; done

export HOME="$WORK/home"; mkdir -p "$HOME/.claude"
echo '{"statusLine":{"type":"command","command":"echo old-line"}}' > "$HOME/.claude/settings.json"
python3 "$ROOT/agent/install.py" --server "http://localhost:$PORT" --token $TOKEN --member ci-user >/dev/null

NOW=$(date +%s)
INPUT="{\"cost\":{\"total_cost_usd\":1.5},\"rate_limits\":{\"five_hour\":{\"used_percentage\":30,\"resets_at\":$((NOW+3600))},\"seven_day\":{\"used_percentage\":40,\"resets_at\":$((NOW+3*86400))}}}"
OUT=$(echo "$INPUT" | python3 "$HOME/.claude/headroom_statusline.py")
echo "status line: $OUT"
grep -q "old-line" <<<"$OUT"
grep -q "week 40%" <<<"$OUT"

for _ in $(seq 20); do
  curl -s "localhost:$PORT/metrics" | grep -q 'headroom_weekly_used_percent{member="ci-user"} 40.0' && break
  sleep 0.25
done
curl -s "localhost:$PORT/metrics" | grep -q 'headroom_weekly_used_percent{member="ci-user"} 40.0'

CODE=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Authorization: Bearer wrong' -d '{}' "localhost:$PORT/report")
[ "$CODE" = "401" ]

python3 "$ROOT/agent/install.py" --uninstall >/dev/null
grep -q '"echo old-line"' "$HOME/.claude/settings.json"
[ ! -f "$HOME/.claude/headroom.json" ]
echo "smoke test passed"
