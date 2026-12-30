#!/usr/bin/env python3
"""device —— 手机连接与状态：发现 / 无线配对 / tcpip / 信息 / 探活。

两条连接路（WSL2 友好，均为出站连接，无需 root/usbipd）：
  A. 无线配对（Android 11+，全程无 USB）：
       手机：设置→关于手机→连点「版本号」7 次开开发者选项
            → 开发者选项→「无线调试」开 →「使用配对码配对设备」
       电脑：python3 device.py pair <手机IP>:<配对端口> <六位配对码>
            python3 device.py connect <手机IP>:5555
  B. USB 先连再转 WiFi：插 USB → python3 device.py wifi → 拔线 → connect <IP>:5555

用法：
    python3 device.py status              # 设备清单+状态（offline/unauthorized/device）
    python3 device.py pair IP:PORT CODE   # 无线配对（Android 11+）
    python3 device.py connect [IP:PORT]   # 连接（默认口令 5555；缺 IP 时连上次/常试）
    python3 device.py wifi                # USB 在连时切 tcpip 5555
    python3 device.py info                # 型号/系统/电量/分辨率
    python3 device.py disconnect IP:PORT  # 断开无线
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402


def parse_devices() -> list[dict]:
    rc, out = common.run_adb(["devices", "-l"])
    rows = []
    for ln in out.splitlines():
        m = re.match(r"^(\S+)\s+(\S+)(.*)$", ln)
        if not m or m.group(2) in ("devices",) or "List of" in ln:
            continue
        if m.group(1).startswith("*") or m.group(2) in ("of",):
            continue
        meta = dict(re.findall(r"(\w+(?::\w+)?)[:=](\S+)", m.group(3)))
        rows.append({"serial": m.group(1), "state": m.group(2), "model": meta.get("model", ""),
                     "device": meta.get("device", "")})
    return rows


def cmd_status(args) -> int:
    rows = parse_devices()
    if not rows:
        print("（无设备。连接方式见 device.py --help：无线配对 pair / USB 转 WiFi wifi）")
        common.trace("status", "fail", "无在线设备")
        return 1
    for r in rows:
        mark = "✅" if r["state"] == "device" else "⚠️"
        print(f"{mark} {r['serial']:28} {r['state']:12} {r['model']}")
    if any(r["state"] == "unauthorized" for r in rows):
        print("⚠️ unauthorized：手机上弹「允许 USB 调试」勾选一律允许后重试")
    if any(r["state"] == "offline" for r in rows):
        print("⚠️ offline：python3 device.py connect <ip:port> 重连，或手机端关开无线调试")
    common.trace("status", "done" if any(r["state"] == "device" for r in rows) else "fail",
                 f"设备 {len(rows)} 台：" + ", ".join(f"{r['serial']}({r['state']})" for r in rows))
    return 0 if any(r["state"] == "device" for r in rows) else 1


def cmd_pair(args) -> int:
    rc, out = common.run_adb(["pair", args.addr, args.code], timeout=20)
    ok = rc == 0 and ("Success" in out or "successfully" in out.lower())
    print(out.strip() or f"exit={rc}")
    if ok:
        port5555 = args.addr.rsplit(":", 1)[0] + ":5555"
        print(f"[ok] 配对成功，接着：python3 device.py connect {port5555}")
    common.trace("pair", "done" if ok else "fail", f"{args.addr} → {out.strip()[:80]}")
    return 0 if ok else 1


def cmd_connect(args) -> int:
    addr = args.addr or ""
    if not addr:
        rows = [r for r in parse_devices() if ":" in r["serial"]]
        if not rows:
            print("[error] 无历史无线地址：python3 device.py connect <手机IP>:5555")
            return 1
        addr = rows[0]["serial"]
    rc, out = common.run_adb(["connect", addr], timeout=15)
    ok = rc == 0 and "connected" in out and "cannot" not in out
    print(out.strip() or f"exit={rc}")
    common.trace("connect", "done" if ok else "fail", f"{addr} → {out.strip()[:60]}")
    return 0 if ok else 1


def cmd_wifi(args) -> int:
    s = common.serial_of()
    if not s:
        print("[error] 无 USB 设备在连（wifi 命令用于 USB 在连时切换 tcpip）")
        return 1
    rc, out = common.run_adb(["-s", s, "tcpip", "5555"])
    print(out.strip() or f"exit={rc}")
    rc2, ip_out = common.run_adb(["-s", s, "shell", "ip", "route"])
    ipm = re.search(r"src (\d+\.\d+\.\d+\.\d+)", ip_out)
    hint = f"python3 device.py connect {ipm.group(1)}:5555" if ipm else "python3 device.py connect <手机IP>:5555"
    print(f"[next] 拔线后 5 秒内执行：{hint}")
    common.trace("wifi", "done" if rc == 0 else "fail", f"tcpip 5555（{hint}）")
    return rc


def cmd_info(args) -> int:
    s = common.serial_of()
    if not s:
        print("[error] 无在线设备（先 status/connect）")
        return 1
    props = {}
    for key in ("ro.product.model", "ro.product.brand", "ro.build.version.release",
                "ro.build.version.sdk", "ro.build.display.id"):
        _, v = common.run_adb(["-s", s, "shell", "getprop", key])
        props[key] = v.strip()
    _, wm = common.run_adb(["-s", s, "shell", "wm", "size"])
    _, bat = common.run_adb(["-s", s, "shell", "dumpsys", "battery"])
    level = re.search(r"level: (\d+)", bat)
    info = {"serial": s, "model": props["ro.product.model"], "brand": props["ro.product.brand"],
            "android": props["ro.build.version.release"], "sdk": props["ro.build.version.sdk"],
            "build": props["ro.build.display.id"], "screen": wm.strip().replace("Physical size: ", ""),
            "battery": int(level.group(1)) if level else None}
    print(json.dumps(info, ensure_ascii=False, indent=2))
    common.trace("info", "done", f"{info['brand']} {info['model']} Android {info['android']} 电量{info['battery']}%")
    return 0


def cmd_disconnect(args) -> int:
    rc, out = common.run_adb(["disconnect", args.addr])
    print(out.strip() or f"exit={rc}")
    return rc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="device", description="手机连接与状态")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    p = sub.add_parser("pair"); p.add_argument("addr"); p.add_argument("code"); p.set_defaults(fn=cmd_pair)
    p = sub.add_parser("connect"); p.add_argument("addr", nargs="?"); p.set_defaults(fn=cmd_connect)
    sub.add_parser("wifi").set_defaults(fn=cmd_wifi)
    sub.add_parser("info").set_defaults(fn=cmd_info)
    p = sub.add_parser("disconnect"); p.add_argument("addr"); p.set_defaults(fn=cmd_disconnect)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
