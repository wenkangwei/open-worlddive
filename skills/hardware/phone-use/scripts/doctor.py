#!/usr/bin/env python3
"""Phone connection doctor: diagnose ADB state and print the next action.

Read-only except reconnect attempts. Pure stdlib.

Exit codes: 0 online; 4 unauthorized; 3 no listener (needs USB tcpip re-init).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from autoconnect import adb, adb_bin, load_state, scan, try_connect  # noqa: E402

KNOWN = os.environ.get("A2A_PHONE_ADDR", "192.168.1.20:5555")
WIN_ADB = "/mnt/c/Users/<user>/platform-tools/adb.exe"


def devices() -> list[dict]:
    result = adb("devices", "-l")
    rows = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] in ("device", "unauthorized", "offline"):
            rows.append({"serial": parts[0], "state": parts[1],
                         "detail": " ".join(parts[2:])})
    return rows


def windows_check() -> dict:
    path = Path(WIN_ADB)
    if not path.exists():
        return {"available": False}
    try:
        result = subprocess.run([WIN_ADB, "devices", "-l"], capture_output=True,
                                text=True, timeout=15)
        return {"available": True, "output": result.stdout.strip()}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": True, "error": str(exc)}


def main() -> int:
    checks: dict[str, object] = {"adb_bin": adb_bin(), "known": KNOWN}
    rows = devices()
    checks["devices"] = rows

    if any(row["state"] == "device" for row in rows):
        serial = next(row["serial"] for row in rows if row["state"] == "device")
        try:
            model = adb("-s", serial, "shell", "getprop", "ro.product.model").stdout.strip()
            release = adb("-s", serial, "shell", "getprop", "ro.build.version.release").stdout.strip()
            checks["device_info"] = {"serial": serial, "model": model, "android": release}
        except subprocess.TimeoutExpired:
            checks["device_info"] = {"serial": serial, "error": "shell timeout"}
        checks["next"] = "在线，无需处理"
        print(json.dumps(checks, ensure_ascii=False, indent=2))
        return 0

    if any(row["state"] == "unauthorized" for row in rows):
        checks["next"] = "解锁手机 → 点「允许 USB 调试」并勾一律允许；没弹窗先撤销授权再重连"
        print(json.dumps(checks, ensure_ascii=False, indent=2))
        return 4

    if any(row["state"] == "offline" for row in rows):
        serial = next(row["serial"] for row in rows if row["state"] == "offline")
        adb("disconnect", serial)
        adb("kill-server")
        adb("start-server")
        state = try_connect(serial)
        checks["reconnect"] = state
        if state == "device":
            checks["next"] = "已自动恢复"
            print(json.dumps(checks, ensure_ascii=False, indent=2))
            return 0
        checks["next"] = "offline 未恢复：手机关/开 USB 调试或重启，再走 USB tcpip 恢复"

    last = load_state().get("last_addr")
    candidates = [addr for addr in (last, KNOWN) if addr]
    for addr in dict.fromkeys(candidates):
        state = try_connect(addr)
        checks[f"try:{addr}"] = state
        if state == "device":
            checks["next"] = f"已连接 {addr}"
            print(json.dumps(checks, ensure_ascii=False, indent=2))
            return 0
        if state == "unauthorized":
            checks["next"] = "解锁手机并允许 USB 调试"
            print(json.dumps(checks, ensure_ascii=False, indent=2))
            return 4

    hits = scan("192.168.1", 5555)
    checks["scan_5555"] = hits
    checks["windows_adb"] = windows_check()
    if hits:
        checks["next"] = "网段发现 5555：运行 autoconnect.py 连接"
    else:
        checks["next"] = ("5555 未监听：Android 10 无线 ADB 已复位。数据线连电脑→通知栏选传输文件→"
                          "Windows 执行 adb.exe tcpip 5555→回 WSL 跑 autoconnect.py")
    print(json.dumps(checks, ensure_ascii=False, indent=2))
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
