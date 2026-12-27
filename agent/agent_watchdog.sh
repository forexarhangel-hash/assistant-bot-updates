#!/bin/sh
set -eu
AGENT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
DATA_DIR="$AGENT_DIR/data"
LOCK="$DATA_DIR/reliability_deploying"
FAILURES="$DATA_DIR/watchdog_failures"
COOLDOWN="$DATA_DIR/watchdog_last_restart"
mkdir -p "$DATA_DIR"
[ -f "$LOCK" ] && exit 0
if curl -fsS --max-time 10 "http://127.0.0.1:8000/health?deep=1" >/dev/null 2>&1; then
    rm -f "$FAILURES"
    exit 0
fi
count=0
[ ! -f "$FAILURES" ] || count=$(cat "$FAILURES" 2>/dev/null || echo 0)
case "$count" in ''|*[!0-9]*) count=0 ;; esac
count=$((count + 1))
echo "$count" > "$FAILURES"
[ "$count" -lt 3 ] && exit 0
now=$(date +%s)
last=0
[ ! -f "$COOLDOWN" ] || last=$(cat "$COOLDOWN" 2>/dev/null || echo 0)
case "$last" in ''|*[!0-9]*) last=0 ;; esac
[ $((now - last)) -ge 900 ] || exit 0
echo "$now" > "$COOLDOWN"
echo "$(date -Is) watchdog: перезапуск agent после трёх неуспешных проверок"
cd "$AGENT_DIR"
docker compose restart agent || docker compose up -d agent
rm -f "$FAILURES"
