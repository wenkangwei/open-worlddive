#!/bin/bash
# 输出一个「实测可通」的外网 HTTP 代理 URL；找不到则输出为空。
# 用途：cron/systemd/agent 拉起的进程拿不到或继承了过期代理 env，需要统一挑代理。
# 首选：WSL 本地代理中继 proxy_relay.py（固定 127.0.0.1:17890，后台自动选上游/故障切换，
#       接口未启动时自动拉起；这样所有进程的 env 永远不变，也不改 Windows 任何设置）。
# 回退（中继起不来时）：现有 http_proxy → Windows 注册表系统代理 → 常见本地端口 → WSL 网关。
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RELAY_PORT="${WB_PROXY_RELAY_PORT:-17890}"
RELAY_URL="http://127.0.0.1:${RELAY_PORT}"

_relay_alive() {
    timeout 1 bash -c "exec 3<>/dev/tcp/127.0.0.1/${RELAY_PORT}" 2>/dev/null
}

# 确保本地代理中继已启动（幂等；并发拉起时后者 bind 失败自动退出）
if ! _relay_alive; then
    _py=/usr/bin/python3
    [ -x "$_py" ] || _py=python3
    mkdir -p "$REPO/.agent/data/logs"
    nohup "$_py" "$REPO/scripts/proxy_relay.py" --port "$RELAY_PORT" \
        </dev/null >> "$REPO/.agent/data/logs/proxy-relay.log" 2>&1 &
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        sleep 0.1
        _relay_alive && break
    done
fi
if _relay_alive; then
    printf '%s' "$RELAY_URL"
    exit 0
fi

_proxy_alive() {
    local p="$1" code
    [ -n "$p" ] || return 1
    code=$(curl -sS -m 3 -x "$p" -o /dev/null -w '%{http_code}' \
        https://api.deepseek.com/anthropic 2>/dev/null || true)
    [ -n "$code" ] && [ "$code" != "000" ]
}

# Windows 系统代理（Internet Settings）：ProxyEnable=1 时返回 http://host:port
_win_sys_proxy() {
    local reg=/mnt/c/Windows/System32/reg.exe en srv
    [ -x "$reg" ] || return 0
    en=$(timeout 3 "$reg" query 'HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings' \
        /v ProxyEnable 2>/dev/null | tr -d '\r' | awk '/ProxyEnable/{print $NF}')
    srv=$(timeout 3 "$reg" query 'HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings' \
        /v ProxyServer 2>/dev/null | tr -d '\r' | awk '/ProxyServer/{print $NF}')
    [ "$en" = "0x1" ] || return 0
    case "$srv" in
        *"http="*) srv=$(printf '%s' "$srv" | tr ';' '\n' | sed -n 's/^http=//p' | head -1) ;;
    esac
    printf '%s' "$srv" | grep -Eq '^[^=;]+:[0-9]+$' && echo "http://$srv"
}

GW=$(ip route 2>/dev/null | awk '/^default/{print $3; exit}')
WIN_PROXY=$(_win_sys_proxy)
for cand in "${http_proxy:-}" "${HTTP_PROXY:-}" "$WIN_PROXY" "http://127.0.0.1:7897" \
            "http://127.0.0.1:7890" "http://${GW:-}:7897" "http://${GW:-}:7890"; do
    if _proxy_alive "$cand"; then
        printf '%s' "$cand"
        exit 0
    fi
done
exit 0
