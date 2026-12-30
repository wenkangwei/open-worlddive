#!/usr/bin/env python3
"""Auto-connect the phone over wireless ADB.

Order: known address -> subnet scan (port 5555) -> actionable error.
Handles offline/unauthorized states with explicit messages. Pure stdlib.

Usage:
  python3 scripts/autoconnect.py [--subnet 192.168.1] [--port 5555]
Exit codes: 0 connected; 3 no listener found (USB re-init needed); 4 unauthorized.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
REPO = SKILL_DIR.parents[2]
STATE = SKILL_DIR / ".phone_state.json"
DEFAULT_ADB = REPO / "vendor" / "android-platform-tools" / "platform-tools" / "adb"
DEFAULT_ADDR = "192.168.1.20:5555"


def adb_bin() -> str:
    env = os.environ.get("ADB_BIN")
    if env and Path(env).exists():
        return env
    found = shutil.which("adb")
    if found:
        return found
    return str(DEFAULT_ADB)


def adb(*args: str, timeout: float = 20) -> subprocess.CompletedProcess:
    return subprocess.run([adb_bin(), *args], capture_output=True, text=True,
                          timeout=timeout)


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(addr: str) -> None:
    STATE.write_text(json.dumps({"last_addr": addr, "updated": time.strftime("%F %T")},
                                ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def wired_devices() -> list[str]:
    result = adb("devices")
    rows = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] in ("device", "unauthorized", "offline"):
            rows.append(f"{parts[0]}\t{parts[1]}")
    return rows


def try_connect(addr: str) -> str:
    """Return one of: device / unauthorized / offline / absent."""
    adb("disconnect", addr)
    adb("connect", addr)
    time.sleep(0.6)
    result = adb("devices")
    for line in result.stdout.splitlines():
        parts = line.split()
        if parts and parts[0] == addr:
            return parts[1] if len(parts) > 1 else "absent"
    return "absent"


def port_open(host: str, port: int, timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def scan(subnet: str, port: int, workers: int = 64) -> list[str]:
    hosts = [f"{subnet}.{i}" for i in range(1, 255)]
    hits = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(port_open, host, port): host for host in hosts}
        for future in concurrent.futures.as_completed(futures):
            if future.result():
                hits.append(futures[future])
    return sorted(hits, key=lambda ip: int(ip.rsplit(".", 1)[1]))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--subnet", default="192.168.1")
    ap.add_argument("--port", type=int, default=5555)
    args = ap.parse_args()

    known = [f"{args.subnet}.35:{args.port}"]
    last = load_state().get("last_addr")
    if last and last not in known:
        known.insert(0, last)

    existing = wired_devices()
    if existing:
        print("已经在线：\n" + "\n".join(existing))
        return 0

    for addr in known:
        state = try_connect(addr)
        if state == "device":
            save_state(addr)
            print(f"已连接 {addr}")
            return 0
        if state == "unauthorized":
            print(f"{addr} unauthorized：解锁手机，点「允许 USB 调试」并勾选一律允许")
            return 4

    print(f"端口 {args.port} 未监听，扫描 {args.subnet}.0/24 ...")
    hits = scan(args.subnet, args.port)
    for ip in hits:
        addr = f"{ip}:{args.port}"
        state = try_connect(addr)
        if state == "device":
            save_state(addr)
            print(f"扫描发现并连接 {addr}")
            return 0
        if state == "unauthorized":
            print(f"{addr} unauthorized：解锁手机并允许 USB 调试")
            return 4

    print("没有找到在线设备。无线 ADB 端口未监听通常是手机重启/USB 断开后 tcpip 复位。\n"
          "需要一次性 USB 恢复：数据线连接电脑 → 手机通知栏选「传输文件」→\n"
          "  adb.exe tcpip 5555  （Windows platform-tools）\n"
          "然后重新运行本脚本。", file=sys.stderr)
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
