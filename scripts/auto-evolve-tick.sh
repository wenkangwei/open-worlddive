#!/bin/bash
# auto-evolve-tick.sh — 定时自动迭代（P0-2 事件触发）：
#   fetch → 门禁比较 last-seen（SHA / PROGRESS 可自动推进待办 / 显式需求标记）
#   → skip 直接退出不调 LLM；sync 仅 pull 同步；run 才调用 claude -p 闭环
# 由 crontab 每小时触发；日志 .agent/data/logs/auto-evolve.log
set -u

REPO=~/workspace/open-worlddive
LOG_DIR="$REPO/.agent/data/logs"
LOCK_FILE="$REPO/.agent/data/auto-evolve.lock"
START_FILE="$REPO/.agent/data/auto-evolve.start"
STATE_FILE="$REPO/.agent/data/auto-evolve.last-seen"
REQUEST_FILE="$REPO/.agent/data/auto-evolve.request"
GATE_PY="$REPO/scripts/auto_evolve_gate.py"
GIT_HELPER="$REPO/scripts/auto_evolve_git.sh"
LOG="$LOG_DIR/auto-evolve.log"
mkdir -p "$LOG_DIR"
# git 同步健壮性：fetch 重试 / 分叉 rebase / push 重试（见 auto_evolve_git.sh）
[ -f "$GIT_HELPER" ] && . "$GIT_HELPER"

# crontab 环境没有用户 shell 的 PATH/代理/env，这里显式补齐
export PATH="~/.local/bin:~/.nvm/versions/node/v24.14.1/bin:/usr/local/bin:/usr/bin:/bin"
# 代理：cron 拿不到 WSL autoProxy 的 env，用共享探测脚本（读 Windows 系统代理 + 实测隧道）
PICKED_PROXY=$(bash "$REPO/scripts/wsl_proxy_pick.sh" 2>/dev/null | head -1)
if [ -n "$PICKED_PROXY" ]; then
    export http_proxy="$PICKED_PROXY" https_proxy="$PICKED_PROXY"
    export HTTP_PROXY="$PICKED_PROXY" HTTPS_PROXY="$PICKED_PROXY"
else
    unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
fi
export NO_PROXY="localhost,127.0.0.1,::1,100.64.0.3,100.64.0.1,100.64.0.2,niji-phone,mar-lx3a,.example.ts.net,.ts.net,192.168.1.10,192.168.1.20"
export no_proxy="$NO_PROXY"
export GIT_TERMINAL_PROMPT=0

log() { echo "$(date '+%F %T') $*" >> "$LOG"; }

# 启动时间守卫（用户指定从 2026-12-18 09:00 起生效）
if [ -f "$START_FILE" ] && [ "${DRY_RUN:-0}" != "1" ]; then
    start_ts=$(date -d "$(cat "$START_FILE")" +%s 2>/dev/null || echo 0)
    now_ts=$(date +%s)
    if [ "$now_ts" -lt "$start_ts" ]; then
        log "skip before start time ($(cat "$START_FILE"))"
        exit 0
    fi
fi

# 防重入
exec 9>"$LOCK_FILE"
flock -n 9 || { log "skip: another auto-evolve tick running"; exit 0; }

cd "$REPO" || exit 1

# 1) 检查 GitHub 更新（先 fetch，门禁决定是否需要拉取/调 LLM）
if declare -F sync_fetch >/dev/null 2>&1; then
    sync_fetch || { log "git fetch failed after retries, skip this tick"; exit 0; }
else
    if ! timeout 60 git fetch origin main >> "$LOG" 2>&1; then
        log "git fetch failed, skip this tick"
        exit 0
    fi
fi

# 1.1) 分叉自愈：本地未推送提交 + 远端前进时先 rebase 到 origin/main，
#      避免旧逻辑 pull --ff-only 永远失败导致 tick 每小时卡死
pre_ahead=$(git rev-list --count origin/main..main 2>/dev/null || echo 0)
pre_behind=$(git rev-list --count main..origin/main 2>/dev/null || echo 0)
if [ "${DRY_RUN:-0}" != "1" ] && [ "$pre_ahead" -gt 0 ] && [ "$pre_behind" -gt 0 ] && declare -F sync_integrate >/dev/null 2>&1; then
    log "pre-gate: local main diverged from origin/main (ahead=$pre_ahead, behind=$pre_behind), trying rebase"
    if sync_integrate; then
        log "pre-gate: divergence resolved (ahead=$(git rev-list --count origin/main..main 2>/dev/null || echo 0))"
    else
        log "pre-gate: divergence not resolved (skip this tick)"
        exit 0
    fi
fi

# 1.5) 事件门禁：无新提交且无可自动推进待办变化 → 直接退出（不消耗 token）
GATE_OUT=$(timeout 20 /usr/bin/python3 "$GATE_PY" check --repo "$REPO" \
    --state "$STATE_FILE" --request-file "$REQUEST_FILE" 2>>"$LOG")
GATE_RC=$?
if [ "$GATE_RC" -ne 0 ] || [ -z "$GATE_OUT" ]; then
    log "gate check failed rc=$GATE_RC, skip this tick"
    exit 0
fi
ACTION=$(printf '%s\n' "$GATE_OUT" | sed -n '1p')
REASON=$(printf '%s\n' "$GATE_OUT" | sed -n '2p')
behind=$(git rev-list --count HEAD..origin/main 2>/dev/null || echo 0)

if [ "$ACTION" = "skip" ]; then
    log "gate skip: $REASON"
    # 本地有未推送提交（上次 push 失败/auto-backup）时顺手补推，避免一直领先
    if [ "${DRY_RUN:-0}" != "1" ] && [ "$(git rev-list --count origin/main..main 2>/dev/null || echo 0)" -gt 0 ]; then
        if declare -F push_main >/dev/null 2>&1 && push_main; then
            log "skip-push: pushed local commits to origin/main"
        else
            log "skip-push: push failed; local main still ahead of origin/main"
        fi
    fi
    exit 0
fi

if [ "${DRY_RUN:-0}" = "1" ]; then
    echo "DRY_RUN: gate action=$ACTION ($REASON), behind=$behind, proxy=${http_proxy:-none}, request=$([ -f "$REQUEST_FILE" ] && echo yes || echo no)"
    exit 0
fi

if [ "$ACTION" = "sync" ]; then
    if [ "$behind" -gt 0 ]; then
        log "gate sync: $REASON; syncing $behind commit(s) from origin/main"
        if ! sync_integrate; then
            log "git sync failed (rebase conflict or dirty tree), skip this tick (will retry next tick)"
            exit 0
        fi
    else
        log "gate sync: $REASON"
    fi
    sync_result="ok"
    if [ "$(git rev-list --count origin/main..main 2>/dev/null || echo 0)" -gt 0 ]; then
        if push_main; then
            log "gate sync: pushed rebased local commits to origin/main"
        else
            log "gate sync: push of rebased local commits failed (will retry next tick)"
            sync_result="failed"
        fi
    fi
    # 纯代码/文档同步：只更新 last-seen，不动 PROGRESS，不调 LLM
    timeout 20 /usr/bin/python3 "$GATE_PY" record --repo "$REPO" --state "$STATE_FILE" \
        --action sync --result "$sync_result" --reason "$REASON" >> "$LOG" 2>&1 || true
    exit 0
fi

# 2) 需要自动迭代：拉取最新提交后要求工作区干净
log "gate run: $REASON"
if [ "$behind" -gt 0 ]; then
    log "syncing $behind commit(s) from origin/main before run"
    if ! sync_integrate; then
        log "git sync failed (rebase conflict or dirty tree), skip this tick (will retry next tick)"
        exit 0
    fi
fi
# 自动备份 skills/ 下的未提交改动：新生成/修改的 skill 没 commit 会一直卡住 tick
if [ -n "$(git status --porcelain)" ]; then
    dirty_outside=$(git status --porcelain -- . ':(exclude)skills' 2>/dev/null)
    dirty_skills=$(git status --porcelain -- skills 2>/dev/null)
    if [ -z "$dirty_outside" ] && [ -n "$dirty_skills" ]; then
        log "auto-backup: committing uncommitted skill changes"
        if git add -A -- skills >> "$LOG" 2>&1 \
            && git commit -m "chore(auto-backup): commit skill changes before auto-evolve tick" >> "$LOG" 2>&1; then
            log "auto-backup: committed skill changes"
            timeout 60 git push origin main >> "$LOG" 2>&1 || log "auto-backup: push failed"
        else
            log "auto-backup: failed to commit skill changes"
        fi
    fi
fi
if [ -n "$(git status --porcelain)" ]; then
    log "skip: working tree dirty: $(git status --porcelain | head -3 | tr '\n' ' ')"
    exit 0
fi

read -r -d '' PROMPT <<'EOF' || true
你是 open-worlddive 的自动迭代 agent（auto-evolve tick，定时任务）。
仓库：~/workspace/open-worlddive（外层脚本已 git fetch/pull，工作区干净）。

请按顺序执行：
1. 读 PROGRESS.md（特别看各项目「待办」、Niji Phone 待办、架构/运维注意事项）及必要上下文。
2. 优先处理 PROGRESS.md 顶部「最高优先级待办」中可自动推进的条目；若没有，再选 1 个（最多 2 个）
   不依赖用户操作/凭证/手机设备的、可本地验证的待办或明确小优化；
   若没有可自动推进的待办：只输出「无可自动推进待办」并结束，不要提交。
3. 实现并验证（编译/测试/脚本自检/layout.py check/registry validate 等）。
   遵守 AGENTS.md 与 CONSTITUTION.md 红线：不改 evals/ 冻结考卷、不依赖外部项目、
   不提交 secrets/.agent 数据/knowledge/inbox、不虚报未验证的完成。
4. 更新 PROGRESS.md（勾掉完成项/记录进展与新坑）；涉及技能改动更新对应 SKILL.md。
5. git status --short 确认无敏感/数据文件后：
   git add -A && git commit -m "chore(auto-evolve): <摘要>" && git push origin main
   （push 被拒说明远端被并发推送：先 git pull --rebase origin main，有冲突不要强行解决，如实说明后结束）
   （push 失败在最终输出里写明）。
6. 控制变更小而可回滚；不重写历史、不做大重构；最后输出一句话总结改了什么/验证结果。
EOF

# 远程通道（飞书 remote-ops）显式需求：request 文件可能是 JSON {"text": "..."} 或纯文本
REQUEST_TEXT=""
if [ -f "$REQUEST_FILE" ]; then
    REQUEST_TEXT=$(/usr/bin/python3 - "$REQUEST_FILE" <<'PY' 2>/dev/null || true
import json, sys
raw = open(sys.argv[1], encoding="utf-8", errors="replace").read().strip()
try:
    d = json.loads(raw)
    if isinstance(d, dict):
        print(str(d.get("text") or d.get("request") or "").strip())
    else:
        print(raw)
except Exception:
    print(raw[:4000])
PY
)
fi
if [ -n "$REQUEST_TEXT" ]; then
    PROMPT="$PROMPT

## 本次显式需求（来自远程通道，最高优先级）
$REQUEST_TEXT

请优先完成以上显式需求（同样遵守红线、本地验证、更新 PROGRESS、commit & push 流程）。"
fi

log "tick start: claude headless (behind=$behind, reason=$REASON)"
TMP_OUT=$(mktemp /tmp/auto-evolve-out.XXXXXX)
timeout 2400 claude -p "$PROMPT" \
    --output-format text \
    --allowedTools "Bash,Read,Write,Edit,Glob,Grep,WebFetch" \
    > "$TMP_OUT" 2>&1
rc=$?
{
    echo "$(date '+%F %T') tick done rc=$rc:"
    tail -c 2000 "$TMP_OUT"
    echo
} >> "$LOG"
rm -f "$TMP_OUT"

# 完成后（含失败/无可做项）推进 last-seen，避免自身 push 或失败导致重复触发；
# 手动 request 文件已完成使命，一并清除。
if [ "$rc" -eq 0 ]; then RESULT=ok; else RESULT=failed; fi
timeout 20 /usr/bin/python3 "$GATE_PY" record --repo "$REPO" --state "$STATE_FILE" \
    --action run --result "$RESULT" --reason "$REASON" >> "$LOG" 2>&1 || true
rm -f "$REQUEST_FILE"

# 兜底记录（不擅自替 agent 提交/推送）
if [ -n "$(git status --porcelain)" ]; then
    log "warning: tree dirty after tick (agent left uncommitted changes)"
fi
ahead_after=$(git rev-list --count origin/main..main 2>/dev/null || echo 0)
if [ "$ahead_after" -gt 0 ]; then
    # agent 可能因远端在 tick 期间被并发推进导致 push 失败：fetch+rebase 后自动补推；
    # 冲突则 abort 保持干净并留 warning，不重写历史、不丢提交
    log "note: local main ahead of origin/main by $ahead_after after tick, retrying push"
    if sync_fetch && sync_integrate && push_main; then
        log "post-run: pushed local commits to origin/main"
    else
        log "warning: local main still ahead of origin/main after retry (push/rebase failed)"
    fi
fi
exit 0
