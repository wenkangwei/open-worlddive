#!/usr/bin/env python3
"""Tailscale 重启守卫：区分“控制面 Offline”与“数据面不可用”。

背景：WSL 里 tailscaled 到 controlplane 的 long-poll 偶发超时（代理/网络），
`tailscale status --json` 会报 Self.Online=false，但手机↔PC 的 Tailscale 数据面
（局域网直连或已建立的 WireGuard 会话）仍然可用。旧 watchdog 只要看到
Self.Online=false 就立刻 `systemctl restart tailscaled`，反而打断手机→PC bridge 的
现有连接，造成“PC bridge 断开 / out of sync 断线”。

策略：
  - Self.Online=true → ok，清零连续失败计数。
  - Self.Online=false 但 `tailscale ping <peer>` 有 pong → 控制面抖动，数据面正常，
    不重启（skip:control_offline_data_plane_ok）。
  - Self.Online=false 且数据面也 ping 不通 → 连续 ≥3 次（watchdog 每 2min 一次=6min）
    且距上次重启 ≥30min 才重启一次（restart）。

输出单行 decision:reason，供 watchdog/shell 判断。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STATE_FILE = REPO / ".agent/data/runtime/tailscale_guard.json"
TAILSCALE_BIN = "/usr/bin/tailscale"
# 手机有两个 tailnet 身份：系统 Tailscale(mar-lx3a 100.64.0.1) 与 App 内嵌 tsnet(niji-phone 100.64.0.2)。
# 任一数据面有 pong 即说明手机↔PC 通道可用，避免系统节点休眠时误重启 tailscaled 打断 tsnet 现连。
DEFAULT_PEER = os.environ.get("NIJI_TS_PEERS") or os.environ.get("NIJI_TS_PEER") or \
    "100.64.0.1,100.64.0.2"
MIN_FAILS = int(os.environ.get("NIJI_TS_GUARD_MIN_FAILS", "3"))
COOLDOWN_S = float(os.environ.get("NIJI_TS_GUARD_COOLDOWN_S", "1800"))


def decide(online, ping_ok, state: dict, now: float) -> tuple[str, str]:
    """纯函数决策：返回 (action, detail)。action ∈ ok/skip/restart。"""
    if online is True:
        state["fails"] = 0
        state["last_ok_at"] = now
        return "ok", "Self.Online=true"
    if ping_ok:
        state["fails"] = 0
        state["last_data_plane_ok_at"] = now
        return "skip", "control_offline_data_plane_ok"
    fails = int(state.get("fails") or 0) + 1
    state["fails"] = fails
    last_restart = float(state.get("last_restart_at") or 0)
    if fails < MIN_FAILS:
        return "skip", f"offline_fail_{fails}/{MIN_FAILS}"
    if last_restart and now - last_restart < COOLDOWN_S:
        left = int(COOLDOWN_S - (now - last_restart))
        return "skip", f"cooldown_{left}s"
    state["fails"] = 0
    state["last_restart_at"] = now
    return "restart", f"offline_and_data_plane_down_after_{MIN_FAILS}_checks"


def _load_state() -> dict:
    try:
        obj = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _save_state(state: dict) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(STATE_FILE)
    except Exception:
        pass


def _status_online() -> bool | None:
    try:
        p = subprocess.run(
            [TAILSCALE_BIN, "status", "--json"],
            capture_output=True, text=True, timeout=15,
        )
        data = json.loads(p.stdout or "{}")
        online = (data.get("Self") or {}).get("Online")
        return online if isinstance(online, bool) else None
    except Exception:
        return None


def _peer_ping_ok(peer: str) -> bool:
    if not peer:
        return False
    try:
        p = subprocess.run(
            ["timeout", "5", TAILSCALE_BIN, "ping", peer],
            capture_output=True, text=True, timeout=8,
        )
        out = (p.stdout or "") + (p.stderr or "")
        return "pong" in out.lower()
    except Exception:
        return False


def _split_peers(peer: str) -> list[str]:
    return [p.strip() for p in str(peer or "").replace(";", ",").split(",") if p.strip()]


def _any_peer_ping_ok(peers: list[str]) -> bool:
    for p in peers:
        if _peer_ping_ok(p):
            return True
    return False


def check(peer: str = DEFAULT_PEER) -> str:
    state = _load_state()
    online = _status_online()
    if online is None:
        print("skip:status_unavailable")
        return "skip:status_unavailable"
    ping_ok = False
    if online is not True:
        ping_ok = _any_peer_ping_ok(_split_peers(peer))
    action, detail = decide(online, ping_ok, state, time.time())
    _save_state(state)
    out = f"{action}:{detail}"
    print(out)
    return out


def selftest() -> int:
    fails = 0

    def chk(name, cond, detail=""):
        nonlocal fails
        if not cond:
            fails += 1
        print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" — {detail}" if detail and not cond else ""))

    st = {}
    a, d = decide(True, False, st, 1000.0)
    chk("online → ok", a == "ok" and st["fails"] == 0, f"{a}/{d}")
    st = {"fails": 2}
    a, d = decide(False, True, st, 1000.0)
    chk("control offline but data plane ok → skip no restart", a == "skip" and "data_plane_ok" in d, f"{a}/{d}")
    st = {}
    a, d = decide(False, False, st, 1000.0)
    chk("first offline fail → grace skip", a == "skip" and st["fails"] == 1, f"{a}/{d}")
    st = {"fails": 2}
    a, d = decide(False, False, st, 1000.0)
    chk("third fail → restart", a == "restart" and st["fails"] == 0, f"{a}/{d}")
    st = {"fails": 5, "last_restart_at": 900.0}
    a, d = decide(False, False, st, 1000.0)
    chk("cooldown prevents restart", a == "skip" and "cooldown" in d, f"{a}/{d}")
    # 多 peer：第一个节点休眠/无响应、第二个（内嵌 tsnet）有 pong 也算数据面正常
    global _peer_ping_ok
    old_ping = _peer_ping_ok
    try:
        seen = []
        _peer_ping_ok = lambda p: (seen.append(p) or p == "100.64.0.2")
        chk("multi-peer any pong counts as data-plane ok",
            _any_peer_ping_ok(_split_peers("100.64.0.1,100.64.0.2"))
            and seen == ["100.64.0.1", "100.64.0.2"], str(seen))
    finally:
        _peer_ping_ok = old_ping
    print(f"tailscale_guard selftest: {'PASS' if fails == 0 else f'{fails} FAIL'}")
    return 1 if fails else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    pc = sub.add_parser("check")
    pc.add_argument("--peer", default=DEFAULT_PEER)
    sub.add_parser("selftest")
    args = ap.parse_args(argv)
    if args.cmd == "check":
        check(args.peer)
        return 0
    if args.cmd == "selftest":
        return selftest()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
