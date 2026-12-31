#!/usr/bin/env bash
# Start the Open Worlddive world server (:8787).
# Usage: scripts/start-world.sh              # background + health check
#        scripts/start-world.sh --foreground # systemd / direct exec
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY="${PYTHON:-python3}"
PORT="${A2A_PORT:-8787}"
mkdir -p .agent/data/logs

if [ "${1:-}" = "--foreground" ]; then
  exec "$PY" -m uvicorn app:app --host 0.0.0.0 --port "$PORT"
fi

PIDFILE=".agent/data/world.pid"
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "world already running (pid $(cat "$PIDFILE"))"
  exit 0
fi

nohup "$PY" -m uvicorn app:app --host 0.0.0.0 --port "$PORT" \
  >> .agent/data/logs/world.log 2>&1 &
echo $! > "$PIDFILE"

for _ in $(seq 1 60); do
  if curl -sf --noproxy '*' "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
    echo "world up: http://127.0.0.1:${PORT} (pid $(cat "$PIDFILE"))"
    exit 0
  fi
  sleep 0.5
done

echo "world failed to become healthy; see .agent/data/logs/world.log" >&2
exit 1
