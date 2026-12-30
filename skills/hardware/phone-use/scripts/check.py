#!/usr/bin/env python3
"""manifest.check 入口：adb 可用性 + 在线设备探测。

退出码：0 = adb 就绪且有在线设备；2 = adb 未找到；3 = adb 就绪但无设备。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    try:
        binpath = Path(__import__("common").adb_bin())
    except SystemExit as e:
        print(f"[adb 缺失] {e}")
        return 2
    print(f"[adb] {binpath}")
    import common
    rc, out = common.run_adb(["version"])
    print((out.splitlines() or ["?"])[0])
    rows = __import__("device").parse_devices()
    online = [r for r in rows if r["state"] == "device"]
    for r in rows:
        print(f"[device] {r['serial']} {r['state']} {r['model']}")
    if not online:
        print("[device] 无在线设备：连接方法见 scripts/device.py --help（无线配对 pair / USB 转 wifi）")
        return 3
    print(f"[ok] 在线设备 {len(online)} 台")
    return 0


if __name__ == "__main__":
    sys.exit(main())
