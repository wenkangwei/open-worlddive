#!/usr/bin/env bash
# Open Worlddive · 启动脚本
# 用法: ./run.sh            (默认 8787 端口)
#       A2A_PORT=9000 ./run.sh
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-/Users/<user>/workspace/.venv/bin/python}"
if [ ! -x "$PY" ]; then
  PY="$(command -v python3)"
fi

PORT="${A2A_PORT:-8787}"
echo "Open Worlddive → http://127.0.0.1:${PORT}"
exec "$PY" -m uvicorn app:app --host 0.0.0.0 --port "$PORT"
