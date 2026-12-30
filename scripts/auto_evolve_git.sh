#!/bin/bash
# auto_evolve_git.sh — auto-evolve tick 的 git 同步健壮性辅助函数。
#
# 背景（2026-12-25）：cron 每小时 tick 与本地会话/远端并发提交并存时，旧逻辑有两处会
# 让 tick 永久卡住：
#   1) fetch 单次失败（DNS/代理抖动）直接 skip，这一小时的待办与同步全丢；
#   2) 本地 main 有未推送提交（上次 push 失败/auto-backup）且远端也前进了 → 分叉，
#      `git pull --ff-only` 永远失败 → 每小时 skip，卡死到人工介入。
# 本模块提供：sync_fetch（退避重试）/ sync_integrate（分叉时 rebase 本地未推送提交，
# 冲突则 abort 保持工作区干净）/ push_main（push 失败时 fetch+rebase 后重试）。
# 调用前须 cd 到仓库根、定义 LOG（日志文件路径）；函数只操作当前目录的 git 仓库。
#
# 环境变量：AUTO_EVOLVE_FETCH_RETRIES（默认 3）、AUTO_EVOLVE_RETRY_DELAY（默认 5 秒，
# 每次重试翻倍；selftest 设为 0）。
#
# 自测：bash scripts/auto_evolve_git.sh selftest

FETCH_RETRIES=${AUTO_EVOLVE_FETCH_RETRIES:-3}
RETRY_BASE_DELAY=${AUTO_EVOLVE_RETRY_DELAY:-5}
LOG=${LOG:-/dev/null}

_git_log() {
    if declare -F log >/dev/null 2>&1; then
        log "$@"
    else
        echo "$(date '+%F %T') $*" >> "$LOG"
    fi
}

# SSH 通道兜底（2026-12-26）：默认按 ~/.ssh/config 直连；失败后再试备选 github SSH 地址。
# 仅对 git@github.com / ssh://github.com 远端生效，本地路径等其他远端不触发。
AUTO_EVOLVE_SSH_FALLBACKS=${AUTO_EVOLVE_SSH_FALLBACKS:-"22:github.com 443:ssh.github.com"}

_git_net() {
    # $1 = timeout 秒；其余为 git 参数。默认通道失败后按 AUTO_EVOLVE_SSH_FALLBACKS 逐个重试。
    local t="$1"; shift
    local url spec port host
    url=$(git remote get-url origin 2>/dev/null || true)
    case "$url" in
        git@github.com:*|ssh://*github.com/*) ;;
        *) timeout "$t" git "$@" >> "$LOG" 2>&1; return $? ;;
    esac
    if timeout "$t" git "$@" >> "$LOG" 2>&1; then
        return 0
    fi
    for spec in $AUTO_EVOLVE_SSH_FALLBACKS; do
        port="${spec%%:*}"; host="${spec#*:}"
        _git_log "git ssh default failed, trying ${host}:${port}"
        if timeout "$t" git -c "core.sshCommand=ssh -o HostName=${host} -p ${port} -o ConnectTimeout=8 -o BatchMode=yes" "$@" >> "$LOG" 2>&1; then
            return 0
        fi
    done
    return 1
}

# fetch origin main，失败按退避重试；返回 0=成功
sync_fetch() {
    local attempt=1 delay="$RETRY_BASE_DELAY"
    while [ "$attempt" -le "$FETCH_RETRIES" ]; do
        if _git_net 60 fetch origin main; then
            return 0
        fi
        if [ "$attempt" -lt "$FETCH_RETRIES" ]; then
            _git_log "git fetch failed (attempt $attempt/$FETCH_RETRIES), retry in ${delay}s"
            sleep "$delay"
            delay=$((delay * 2))
        fi
        attempt=$((attempt + 1))
    done
    return 1
}

# 让本地 main 与 origin/main 对齐（前提：已 fetch）。
#   本地不领先 → pull --ff-only；
#   本地领先且远端也前进（分叉）→ rebase 本地未推送提交到 origin/main（本地提交只可能是
#   tick 自己的 auto-evolve/auto-backup 提交，重放不丢内容）；冲突或工作区脏 → abort，返回 1。
sync_integrate() {
    local ahead behind
    ahead=$(git rev-list --count origin/main..main 2>/dev/null || echo 0)
    behind=$(git rev-list --count main..origin/main 2>/dev/null || echo 0)
    if [ "$behind" -eq 0 ]; then
        return 0
    fi
    if [ "$ahead" -eq 0 ]; then
        if _git_net 60 pull --ff-only origin main; then
            return 0
        fi
        _git_log "sync: ff-only pull failed although local ahead=0 behind=$behind"
        return 1
    fi
    _git_log "sync: diverged (local ahead=$ahead, behind=$behind), rebasing local commits onto origin/main"
    if timeout 120 git rebase origin/main >> "$LOG" 2>&1; then
        _git_log "sync: rebase ok (local ahead now=$(git rev-list --count origin/main..main 2>/dev/null || echo 0))"
        return 0
    fi
    _git_log "sync: rebase failed (conflict or dirty tree), aborting rebase to leave tree clean"
    git rebase --abort >> "$LOG" 2>&1 || true
    return 1
}

# 推送本地 main；失败时 fetch + rebase 后重试（远端在 tick 期间被并发推送的情况）
push_main() {
    local attempt=1 delay="$RETRY_BASE_DELAY"
    while [ "$attempt" -le "$FETCH_RETRIES" ]; do
        if _git_net 60 push origin main; then
            return 0
        fi
        if [ "$attempt" -lt "$FETCH_RETRIES" ]; then
            _git_log "git push failed (attempt $attempt/$FETCH_RETRIES), retry after fetch+rebase in ${delay}s"
            sleep "$delay"
            delay=$((delay * 2))
            sync_fetch || continue
            sync_integrate || return 1
        fi
        attempt=$((attempt + 1))
    done
    return 1
}

# ── 自测（临时仓库模拟分叉/fetch 失败/冲突）────────────────────────────────────
_selftest() {
    local fails=0
    _check() { if eval "$2"; then echo "PASS $1"; else echo "FAIL $1"; fails=$((fails + 1)); fi; }
    local tmp
    tmp=$(mktemp -d /tmp/ae-git-selftest.XXXXXX)
    LOG="$tmp/git.log"
    AUTO_EVOLVE_FETCH_RETRIES=2
    AUTO_EVOLVE_RETRY_DELAY=0
    export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
    git init --bare -q "$tmp/origin.git" || return 2
    git clone -q "$tmp/origin.git" "$tmp/a" 2>/dev/null || return 2
    ( cd "$tmp/a" && echo base > f.txt && git add f.txt && git commit -qm base \
        && git push -q origin main 2>/dev/null ) || {
        # 默认分支可能不是 main（容器 git 配置不同），统一成 main
        ( cd "$tmp/a" && git branch -M main && git push -q -u origin main ) || return 2
    }
    git clone -q -b main "$tmp/origin.git" "$tmp/b" || return 2

    # 场景 1：远端前进、本地也提交（分叉）→ fetch + rebase + push 成功
    ( cd "$tmp/b" && echo remote > r.txt && git add r.txt && git commit -qm remote && git push -q origin main )
    ( cd "$tmp/a" && echo local > l.txt && git add l.txt && git commit -qm local )
    (
        cd "$tmp/a" || exit 1
        sync_fetch || exit 2
        [ "$(git rev-list --count origin/main..main)" = "1" ] || exit 3
        [ "$(git rev-list --count main..origin/main)" = "1" ] || exit 4
        sync_integrate || exit 5
        [ "$(git rev-list --count main..origin/main)" = "0" ] || exit 6
        [ "$(git rev-list --count origin/main..main)" = "1" ] || exit 7
        push_main || exit 8
        [ "$(git --git-dir="$tmp/origin.git" rev-list --count main)" = "3" ] || exit 9
        [ -f l.txt ] && [ -f r.txt ] || exit 10
    )
    _check "diverged rebase+push" "[ $? -eq 0 ]"

    # 场景 2：冲突 rebase → 返回 1 且工作区干净、本地提交保留
    ( cd "$tmp/b" && git pull -q --rebase origin main && echo remote2 > f.txt \
        && git add f.txt && git commit -qm remote2 && git push -q origin main )
    ( cd "$tmp/a" && echo local2 > f.txt && git add f.txt && git commit -qm local2 )
    (
        cd "$tmp/a" || exit 1
        export AUTO_EVOLVE_FETCH_RETRIES=1
        sync_fetch || exit 2
        if sync_integrate; then exit 3; fi
        [ -z "$(git status --porcelain)" ] || exit 4
        [ "$(git rev-list --count origin/main..main)" = "1" ] || exit 5
        [ "$(git log -1 --format=%s)" = "local2" ] || exit 6
    )
    _check "conflict aborts cleanly" "[ $? -eq 0 ]"
    # 复原 a 到与 origin 同步（丢弃冲突提交）
    ( cd "$tmp/a" && git reset -q --hard origin/main )

    # 场景 3：fetch 失败重试后成功（先指向坏地址再恢复）
    (
        cd "$tmp/a" || exit 1
        good=$(git remote get-url origin)
        git remote set-url origin "$tmp/does-not-exist.git"
        AUTO_EVOLVE_FETCH_RETRIES=2 sync_fetch && exit 2  # 两次都失败应返回非 0
        git remote set-url origin "$good"
        AUTO_EVOLVE_FETCH_RETRIES=2 sync_fetch || exit 3
    )
    _check "fetch retries then succeeds" "[ $? -eq 0 ]"

    # 场景 4：非 github 远端不走 SSH 兜底（坏路径应快速失败，不浪费时间）
    (
        cd "$tmp/a" || exit 1
        good=$(git remote get-url origin)
        git remote set-url origin "$tmp/does-not-exist.git"
        AUTO_EVOLVE_SSH_FALLBACKS="22:github.com 443:ssh.github.com" _git_net 5 fetch origin main && exit 2
        git remote set-url origin "$good"
    )
    _check "non-github remote skips ssh fallback" "[ $? -eq 0 ]"

    rm -rf "$tmp"
    echo "auto_evolve_git selftest: $([ "$fails" -eq 0 ] && echo PASS || echo "$fails FAIL")"
    [ "$fails" -eq 0 ]
}

if [ "${1:-}" = "selftest" ]; then
    _selftest
    exit $?
fi
