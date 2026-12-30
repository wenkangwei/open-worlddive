#!/usr/bin/env bash
# agents-dir adapter：把仓库 skills/ 同步进 ~/.agents/skills（openclaw 等跨工具约定目录）
# 用法：adapters/agents-dir.sh [--force] [--target DIR] [--source DIR]
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH=runtime/src
exec python3 -m workbench.registry sync --adapter agents-dir "$@"
