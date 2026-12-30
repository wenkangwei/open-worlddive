#!/usr/bin/env python3
"""phone-use 冻结考卷的 mock adb（契约：与真 adb 的 CLI 一致，输出可编程）。

用法（runner 内部使用）：环境变量 FAKE_STATE 指向 JSON：
  {"devices": "...多行输出...", "shell": {"uiautomator dump /dev/tty": "<xml>...", ...},
   "png_b64": "...", "no_devices": bool}
所有调用 argv 追加写入 $FAKE_LOG。
"""
from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

PNG = b"\x89PNG\r\n\x1a\n" + b"MOCK" * 64


def main() -> int:
    argv = sys.argv[1:]
    log = os.environ.get("FAKE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(argv) + "\n")
    sp = os.environ.get("FAKE_STATE")
    state = json.loads(Path(sp).read_text(encoding="utf-8")) if sp and Path(sp).exists() else {}

    if "devices" in argv:
        sys.stdout.write(state.get("devices", ""))
        return 0
    if "version" in argv:
        print("Android Debug Bridge version 1.0.41\nVersion 37.0.3-mock")
        return 0
    if "pair" in argv:
        print(state.get("pair_out", "Success!"))
        return 0
    if "connect" in argv:
        print(state.get("connect_out", "connected to 192.168.1.22:5555"))
        return 0
    if "tcpip" in argv:
        print("restarting in TCP mode port: 5555")
        return 0
    if "exec-out" in argv and "screencap" in argv:
        sys.stdout.buffer.write(base64.b64decode(state.get("png_b64", "")) or PNG)
        return 0
    if "shell" in argv:
        cmd = " ".join(a for a in argv[argv.index("shell") + 1:])
        table = state.get("shell", {})
        if cmd in table:
            sys.stdout.write(table[cmd])
            return 0
        if cmd.startswith("input "):
            return 0  # 交互命令默认成功
        if cmd.startswith("uiautomator"):
            sys.stdout.write(state.get("dump_out", ""))
            return 0
        if cmd.startswith("pm list packages"):
            sys.stdout.write("package:com.example.app\npackage:com.tencent.mm\npackage:tv.danmaku.bili\n")
            return 0
        if cmd.startswith("getprop"):
            key = cmd.split()[-1]
            print({"ro.product.model": "Pixel 8a", "ro.product.brand": "google",
                   "ro.build.version.release": "14", "ro.build.version.sdk": "34",
                   "ro.build.display.id": "AP4A.241205.013"}.get(key, ""))
            return 0
        if cmd.startswith("wm size"):
            print("Physical size: 1080x2340")
            return 0
        if cmd.startswith("dumpsys battery"):
            print("Current Battery Service state:\n  level: 88")
            return 0
        if cmd.startswith("ip route"):
            print("192.168.1.0/24 dev wlan0 proto kernel scope link src 192.168.1.22")
            return 0
        if cmd.startswith(("am start", "monkey")):
            print("Starting: Intent { cmp=com.example.app/.Main }")
            return 0
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
