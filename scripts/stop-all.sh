#!/usr/bin/env bash
# Stop gateway and world started by the scripts (PID-file based).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

for name in gateway world; do
  pidfile=".agent/data/${name}.pid"
  if [ -f "$pidfile" ]; then
    pid="$(cat "$pidfile")"
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      echo "stopped ${name} (pid ${pid})"
    fi
    rm -f "$pidfile"
  fi
done
