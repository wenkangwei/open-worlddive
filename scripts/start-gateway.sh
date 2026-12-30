#!/usr/bin/env bash
# Start the workbench gateway (:8790).
# Usage: scripts/start-gateway.sh              # background + health check
#        scripts/start-gateway.sh --foreground # systemd / direct exec
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY="${PYTHON:-python3}"
PORT="${WB_GATEWAY_PORT:-8790}"
export PYTHONPATH="$ROOT/runtime/src${PYTHONPATH:+:$PYTHONPATH}"
mkdir -p .agent/data/logs

if [ "${1:-}" = "--foreground" ]; then
  exec "$PY" -m workbench.gateway --host 127.0.0.1 --port "$PORT"
fi

PIDFILE=".agent/data/gateway.pid"
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "gateway already running (pid $(cat "$PIDFILE"))"
  exit 0
fi

nohup "$PY" -m workbench.gateway --host 127.0.0.1 --port "$PORT" \
  >> .agent/data/logs/gateway.log 2>&1 &
echo $! > "$PIDFILE"

for _ in $(seq 1 40); do
  if curl -sf --noproxy '*' "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
    echo "gateway up: http://127.0.0.1:${PORT} (pid $(cat "$PIDFILE"))"
    exit 0
  fi
  sleep 0.5
done

echo "gateway failed to become healthy; see .agent/data/logs/gateway.log" >&2
exit 1
