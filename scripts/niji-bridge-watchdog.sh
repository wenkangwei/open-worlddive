#!/bin/bash
# Niji Phone bridge 看门狗：bridge 进程死了就拉起（幂等）。
# 由 cron 每 2 分钟调用；systemd 用户单元启用后与之共存（pgrep 探活互不干扰）。
# 场景：bridge 崩溃 / WSL 重启后无人拉起 / systemd --user 因 WSLg runtime-dir 竞态失效。
set -u

REPO=~/workspace/open-worlddive
LOG_DIR="$REPO/.agent/data/logs"
# bridge 会 spawn `claude`（nvm）并调 `piper`（~/.local/bin），PATH 必须带齐
export PATH="~/.local/bin:~/.nvm/versions/node/v24.14.1/bin:/usr/local/bin:/usr/bin:/bin"
# 保留代理：claude 的 API 中转直连会 MTU 黑洞式卡死（2026-12-16 实测，211KB 请求
# 堵在 Send-Q）。cron 环境没有用户 shell 的代理变量，需要自动挑一个「真正能通」的代理：
# scripts/wsl_proxy_pick.sh 会读 Windows 注册表系统代理并实测隧道（不再写死网关 7890）。
PICKED=$(bash "$REPO/scripts/wsl_proxy_pick.sh" 2>/dev/null | head -1)
if [ -n "$PICKED" ]; then
    export http_proxy="$PICKED" https_proxy="$PICKED"
    export HTTP_PROXY="$PICKED" HTTPS_PROXY="$PICKED"
else
    # 无可用代理时清掉失效变量，避免子进程连死代理
    unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY
fi
# localhost/手机 tailscale IP 豁免代理（防劫持 + MCP 握手直连 0.02s）
# 本机 + Tailscale(PC 100.64.0.3 / 手机 100.64.0.1 / 手机内嵌 tsnet 100.64.0.2) + MagicDNS + 手机 LAN
export NO_PROXY="localhost,127.0.0.1,::1,100.64.0.3,100.64.0.1,100.64.0.2,niji-phone,mar-lx3a,.example.ts.net,.ts.net,192.168.1.10,192.168.1.20"
export no_proxy="$NO_PROXY"
# bridge 鉴权 token（LAN/funnel 暴露面收紧；App 侧存同值 pref，通过 X-Niji-Token 头发送）
if [ -f "$REPO/.agent/secrets/niji_bridge_token" ]; then
    export NIJI_BRIDGE_TOKEN="$(cat "$REPO/.agent/secrets/niji_bridge_token")"
fi

pgrep -f 'bridge\.py --host 0\.0\.0\.0 --port 8791' >/dev/null 2>&1

BRIDGE_OK=$?
mkdir -p "$LOG_DIR"
cd "$REPO" || exit 1

start_bridge() {
    # ClaudeSDKClient 需要 claude_agent_sdk（本机装在 /usr/bin/python3）；bridge 其余依赖均可用。
    local BRIDGE_PY=/usr/bin/python3
    [ -x "$BRIDGE_PY" ] || BRIDGE_PY=python3
    NIJI_AGENT_BACKEND="${NIJI_AGENT_BACKEND:-claude_sdk}" nohup "$BRIDGE_PY" \
        apps/companion/backend/bridge.py --host 0.0.0.0 --port 8791 \
        >> "$LOG_DIR/niji-bridge.log" 2>&1 &
    echo "$(date '+%F %T') watchdog: bridge 已拉起 (pid $!, py=$BRIDGE_PY, backend=${NIJI_AGENT_BACKEND:-claude_sdk})" >> "$LOG_DIR/niji-bridge-watchdog.log"
}

if [ "$BRIDGE_OK" -ne 0 ]; then
    start_bridge
fi

# 健康/卡死会话检查（P0-1）：HTTP 连续失败或卡死会话 cancel 无效 → 重启 bridge
BRIDGE_CHECK="$REPO/scripts/bridge_watchdog_check.py"
if [ -f "$BRIDGE_CHECK" ] && [ "$BRIDGE_OK" -eq 0 ]; then
    CHECK_OUT=$(timeout 20 /usr/bin/python3 "$BRIDGE_CHECK" --url "http://127.0.0.1:8791" 2>&1)
    CHECK_RC=$?
    if [ -n "$CHECK_OUT" ]; then
        echo "$(date '+%F %T') watchdog: $CHECK_OUT" >> "$LOG_DIR/niji-bridge-watchdog.log"
    fi
    if [ "$CHECK_RC" -eq 12 ] || [ "$CHECK_RC" -eq 13 ]; then
        REASON="bridge 健康检查连续失败"
        [ "$CHECK_RC" -eq 13 ] && REASON="卡死会话 cancel 后仍未恢复"
        echo "$(date '+%F %T') watchdog: $REASON，重启 bridge" >> "$LOG_DIR/niji-bridge-watchdog.log"
        PIDS=$(pgrep -f 'bridge\.py --host 0\.0\.0\.0 --port 8791' || true)
        if [ -n "$PIDS" ]; then
            kill -TERM $PIDS 2>/dev/null || true
            for _ in 1 2 3 4 5; do
                sleep 1
                pgrep -f 'bridge\.py --host 0\.0\.0\.0 --port 8791' >/dev/null 2>&1 || break
            done
            PIDS=$(pgrep -f 'bridge\.py --host 0\.0\.0\.0 --port 8791' || true)
            [ -n "$PIDS" ] && kill -KILL $PIDS 2>/dev/null || true
        fi
        start_bridge
    fi
fi

# CosyVoice2 TTS 服务（venv python，loopback :8792；模型加载慢，尽量少重启）
if ! pgrep -f 'cosyvoice_server\.py' >/dev/null 2>&1; then
    COSY_PY=~/.local/share/cosyvoice/venv_vllm/bin/python
    [ -x "$COSY_PY" ] || COSY_PY=~/.local/share/cosyvoice/venv/bin/python3
    if [ -x "$COSY_PY" ] && \
       [ -d ~/.local/share/cosyvoice/pretrained_models/CosyVoice2-0.5B ]; then
        VLLM_ENABLE_V1_MULTIPROCESSING=0 nohup "$COSY_PY" \
            "$REPO/skills/software/voice-clone/scripts/cosyvoice_server.py" \
            >> "$LOG_DIR/cosyvoice-server.log" 2>&1 &
        echo "$(date '+%F %T') watchdog: cosyvoice server 已拉起 (pid $!)" >> "$LOG_DIR/niji-bridge-watchdog.log"
    fi
fi

# 飞书消息通道（WS 长连接 ↔ agent；system python + lark-oapi）
if ! pgrep -f 'feishu_channel\.py' >/dev/null 2>&1; then
    if [ -f "$REPO/.agent/secrets/feishu.json" ]; then
        nohup /usr/bin/python3 "$REPO/apps/companion/backend/feishu_channel.py" \
            >> "$LOG_DIR/feishu-channel.log" 2>&1 &
        echo "$(date '+%F %T') watchdog: feishu channel 已拉起 (pid $!)" >> "$LOG_DIR/niji-bridge-watchdog.log"
    fi
fi

# tailscale 数据面自愈：区分控制面抖动与数据面真挂死（tailscale_guard.py）。
# 旧逻辑只要 Self.Online=false 就立刻重启 tailscaled，会打断手机↔PC 现有 TCP bridge 连接；
# 现在：数据面 tailscale ping 手机有 pong 时不重启；连续失败且冷却期满才重启。
# （wsl.exe -u root 免密；cron 的 PATH 无 Windows 目录，wsl.exe 必须用绝对路径）
WSL_EXE=/mnt/c/Windows/System32/wsl.exe
TS_GUARD="$REPO/scripts/tailscale_guard.py"
if [ -f "$WSL_EXE" ] && [ -f "$TS_GUARD" ]; then
    GUARD_OUT=$(timeout 20 /usr/bin/python3 "$TS_GUARD" check 2>/dev/null || echo "skip:guard_error")
    case "$GUARD_OUT" in
        restart:*)
            "$WSL_EXE" -u root -d Ubuntu-22.04 systemctl restart tailscaled >> "$LOG_DIR/niji-bridge-watchdog.log" 2>&1
            echo "$(date '+%F %T') watchdog: tailscaled 已重启（$GUARD_OUT）" >> "$LOG_DIR/niji-bridge-watchdog.log"
            sleep 5
            ;;
        skip:*)
            # 仅记录非例行跳过（数据面正常/冷却/未达阈值）——写入状态文件由 guard 维护，不刷日志
            ;;
    esac
fi

# 整理完的笔记自动推飞书知识库（幂等：已有 feishu_url 的笔记自动跳过）
ORG_DIR="$REPO/knowledge/inbox/organized"
if [ -d "$ORG_DIR" ] && ls "$ORG_DIR"/*.md >/dev/null 2>&1; then
    # 手机收藏入口统一收进「收藏夹」分区（按标题找/建，不写死 node_token）
    COLLECT_PARENT=$(/usr/bin/python3 "$REPO/scripts/kb_feishu_sync.py" ensure-child "收藏夹" 2>/dev/null | tail -1)
    case "$COLLECT_PARENT" in
        ""|*" "*|*"{"*)
            /usr/bin/python3 "$REPO/scripts/kb_feishu_sync.py" push "$ORG_DIR"/*.md \
                >> "$LOG_DIR/feishu-sync.log" 2>&1 || true
            ;;
        *)
            /usr/bin/python3 "$REPO/scripts/kb_feishu_sync.py" push "$ORG_DIR"/*.md --parent "$COLLECT_PARENT" \
                >> "$LOG_DIR/feishu-sync.log" 2>&1 || true
            ;;
    esac
fi

# 审批自动更新 worker（默认 approval=ask 时直接 no-op；仅用户显式设 auto_check/auto 才动作；
# 内部有 600s cooldown + 文件锁 + 每日更新上限 + 干净 git 树检查，不 push）
EVOLVE_WORKER="$REPO/skills/hardware/phone-use/scripts/evolve_worker.py"
if [ -f "$EVOLVE_WORKER" ]; then
    nohup timeout 180 /usr/bin/python3 "$EVOLVE_WORKER" --workspace "$REPO" --apply \
        >> "$LOG_DIR/evolve-worker.log" 2>&1 &
fi

# 手机微信通知队列 daemon（池子/召回/粗筛；默认 agent_enabled=0 只采集不调 Niji）
QUEUE_CLI="$REPO/skills/hardware/phone-use/scripts/notify_queue/cli.py"
if [ -f "$QUEUE_CLI" ] && ! pgrep -f 'notify_queue/cli\.py daemon' >/dev/null 2>&1; then
    nohup python3 "$QUEUE_CLI" daemon --interval 8 \
        >> "$LOG_DIR/notify-queue.log" 2>&1 &
    echo "$(date '+%F %T') watchdog: notify-queue daemon 已拉起 (pid $!)" >> "$LOG_DIR/niji-bridge-watchdog.log"
fi
# PC 侧常驻自动修复服务（P0-2）：本 cron watchdog 作为 watchdog-of-watchdog 确保它常驻；
# daemon 自身 8s 循环监控 bridge/卡死会话/Tailscale/ADB reverse/gateway/world/僵尸进程。
REPAIR_DAEMON="$REPO/scripts/system_repair.py"
if [ -f "$REPAIR_DAEMON" ] && ! pgrep -f 'scripts/system_repair\.py daemon' >/dev/null 2>&1; then
    nohup /usr/bin/python3 "$REPAIR_DAEMON" daemon --interval 8 \
        >> "$LOG_DIR/system-repair-daemon.log" 2>&1 &
    echo "$(date '+%F %T') watchdog: system_repair daemon 已拉起 (pid $!)" >> "$LOG_DIR/niji-bridge-watchdog.log"
fi

# Niji Phone 常驻更新源（:8795，无鉴权静态 manifest + APK；供手机 App 内自动更新，
# 手机经 Tailscale/局域网访问；不携带 bridge token）
UPDATE_SERVER="$REPO/apps/companion/backend/update_server.py"
if [ -f "$UPDATE_SERVER" ] && ! pgrep -f 'update_server\.py' >/dev/null 2>&1; then
    nohup /usr/bin/python3 "$UPDATE_SERVER" --port "${NIJI_UPDATE_PORT:-8795}" \
        >> "$LOG_DIR/niji-update-server.log" 2>&1 &
    echo "$(date '+%F %T') watchdog: niji update server 已拉起 (pid $!)" >> "$LOG_DIR/niji-bridge-watchdog.log"
fi

# 无线 adb 在线时保持 reverse：手机 127.0.0.1:8791 → PC bridge
# （funnel 对大包 POST 会超时；reverse 走 adb 通道，上传/STT 秒回）
# 手机地址会变：NIJI_PHONE_ADB_SERIAL 支持逗号分隔；默认 Tailscale + 常见 LAN IP 逐个试
ADB_BIN="$REPO/vendor/android-platform-tools/platform-tools/adb"
ADB_SERIALS="${NIJI_PHONE_ADB_SERIAL:-100.64.0.1:5555 192.168.1.10:5555 192.168.1.20:5555}"
if [ -x "$ADB_BIN" ]; then
    for ADB_SERIAL in $(echo "$ADB_SERIALS" | tr ',' ' '); do
        timeout 5 "$ADB_BIN" connect "$ADB_SERIAL" >/dev/null 2>&1 || true
        if timeout 5 "$ADB_BIN" -s "$ADB_SERIAL" get-state >/dev/null 2>&1; then
            timeout 5 "$ADB_BIN" -s "$ADB_SERIAL" reverse tcp:8791 tcp:8791 >/dev/null 2>&1 || true
        fi
    done
fi
exit 0
