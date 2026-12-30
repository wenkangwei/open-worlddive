#!/usr/bin/env bash
# claude-code adapter：把仓库 skills/ 同步进 ~/.claude/skills
# 用法：adapters/claude-code.sh [--force] [--target DIR] [--source DIR]
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH=runtime/src
exec python3 -m workbench.registry sync --adapter claude-code "$@"
