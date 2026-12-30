#!/usr/bin/env bash
# 每日数据契约维护：backup（打包 data，不含 cache/secrets）+ artifact_lifecycle 安全清理
# （登记→摘要→归档→删除；knowledge/ 与源码 skills/ 永不触碰）。
# 保留策略见 .agent/config.json 的 retention 字段；被 scripts/systemd/agent-data-maint.timer
# 每日 03:30 调用（启用步骤见 scripts/systemd/README.md）。
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG="$REPO/.agent/data/logs/agent-data-maint.log"
mkdir -p "$(dirname "$LOG")"

{
  echo "[$(date -Is)] maint start"
  python3 "$REPO/scripts/agent_data.py" backup
  python3 "$REPO/scripts/artifact_lifecycle.py" --repo "$REPO" scan
  python3 "$REPO/scripts/artifact_lifecycle.py" --repo "$REPO" prune --apply
  echo "[$(date -Is)] maint done"
} >> "$LOG" 2>&1
