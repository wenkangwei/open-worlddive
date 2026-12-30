#!/usr/bin/env bash
# sop-trend-daily 的确定性前半段：n1 采集 + n2 预筛。
# 优先通过 gateway 的 SOP 引擎发起一次运行（POST /api/sops/sop-trend-daily/runs）：
#   由引擎执行 n1/n2 并记账到 sop.sqlite → 停等在 n3（agent 评分），
#   World 前端的工作流进度 / 运行历史 / 步骤产出都能看到这次运行。
# gateway 不可达时回退为直接调用 collect.py + prefilter.py（数据照常产出，只是没有运行记录）。
# 被 crontab（每日 09:10，经 wsl_proxy_pick 注入代理）调用。
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKILL_DIR="$REPO/skills/business/trend-research/daily-research"
PY="${PYTHON:-python3}"
# 数据目录与脚本一致（WB_DATA_DIR / .agent/config.json / skill data 回退），日志落在同一处
DATA_DIR="$("$PY" -c 'import sys; sys.path.insert(0, sys.argv[1]); import common; print(common.data_dir())' "$SKILL_DIR/scripts")"
LOG="$DATA_DIR/tick.log"
GW="${WB_GATEWAY:-http://127.0.0.1:8790}"
mkdir -p "$DATA_DIR"

{
  echo "[$(date -Is)] tick start"
  if curl -sS --noproxy '*' -m 5 "$GW/api/sops" >/dev/null 2>&1; then
    echo "[$(date -Is)] via gateway: POST $GW/api/sops/sop-trend-daily/runs"
    resp=$(curl -sS --noproxy '*' -m 300 -X POST "$GW/api/sops/sop-trend-daily/runs" -w '\n%{http_code}' 2>&1)
    code=$(printf '%s' "$resp" | tail -n 1)
    body=$(printf '%s' "$resp" | sed '$d')
    echo "[$(date -Is)] gateway HTTP $code: $(printf '%s' "$body" | head -c 600)"
    if [ "$code" = "200" ]; then
      echo "[$(date -Is)] tick done（n1/n2 已由 SOP 引擎执行，n3 评分待 agent 领卡）"
      exit 0
    fi
    echo "[$(date -Is)] gateway run failed, fallback to direct scripts"
  else
    echo "[$(date -Is)] gateway unreachable, fallback to direct scripts"
  fi
  "$PY" "$SKILL_DIR/scripts/collect.py"
  "$PY" "$SKILL_DIR/scripts/prefilter.py"
  echo "[$(date -Is)] tick done（直接模式，无运行记录；评分待 agent 领卡）"
} >> "$LOG" 2>&1
