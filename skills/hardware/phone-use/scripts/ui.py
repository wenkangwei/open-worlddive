#!/usr/bin/env python3
"""ui —— 手机交互原语：截屏 / UI 树解析 / 点按 / 滑动 / 输入 / 按键 / 启动应用。

方法论（写进 SKILL.md 的纪律）：
  先看后动 —— 任何点按前先 `dump`（可点元素坐标）或 `screenshot`（图证），
  盲点坐标是坏实践；每步动作留 trace，截图自动按内容哈希入 evidence/figs/。

用法（子命令）：
    python3 ui.py screenshot [--plain]        # 截屏入图证库；--plain 打印 PNG 路径仅本文件
    python3 ui.py dump [--all]                # uiautomator 树 → 可交互元素中心坐标 JSON
    python3 ui.py tap X Y
    python3 ui.py swipe X1 Y1 X2 Y2 [DURms] [--no-fig]
    python3 ui.py type TEXT                   # 英文/数字（中文需 ADBKeyboard 输入法，见 SKILL.md）
    python3 ui.py key back|home|recents|power|wake|sleep|volup|voldown|enter|del
    python3 ui.py text                        # 读当前输入框（dump 里 text 属性）
    python3 ui.py launch PACKAGE[/.ACTIVITY]
    python3 ui.py apps [--all]                # 三方应用清单（--all 含系统）
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
import device_lock  # noqa: E402 — 手机全局锁（跨进程互斥）

KEYCODES = {"back": 4, "home": 3, "recents": 187, "power": 26, "wake": 224, "sleep": 223,
            "volup": 24, "voldown": 25, "enter": 66, "del": 67, "tab": 61, "esc": 111}


def sh(*args: str, timeout: float = 30) -> tuple[int, str]:  # EMUI input 服务冷启动慢，默认放宽
    s = common.serial_of()
    if not s:
        print("[error] 无在线设备（device.py status / connect）")
        return 1, ""
    return common.run_adb(["-s", s, "shell", *args], timeout=timeout)


def parse_bounds(b: str) -> tuple[int, int, int, int] | None:
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))) if m else None


def grab_png(s: str) -> bytes | None:
    """截屏，兼容老设备：screencap -n -p → -p → 落文件再 cat。"""
    for args in (["screencap", "-n", "-p"], ["screencap", "-p"]):
        try:
            png = common.adb_bytes(["-s", s, "exec-out", *args], timeout=20)
            if png.startswith(b"\x89PNG"):
                return png
        except Exception:  # noqa: BLE001 — 逐级降级
            continue
    try:  # 最后手段：落文件再读（部分 EMUI/老 ROM）
        common.run_adb(["-s", s, "shell", "screencap", "-p", "/sdcard/_wb_shot.png"], timeout=20)
        png = common.adb_bytes(["-s", s, "exec-out", "cat", "/sdcard/_wb_shot.png"], timeout=15)
        return png if png.startswith(b"\x89PNG") else None
    except Exception:  # noqa: BLE001
        return None


def grab_ui_xml(s: str) -> str | None:
    """uiautomator dump，兼容老设备：/dev/tty 直出失败 → 落文件再 cat。"""
    import subprocess as sp
    try:
        rc, out = common.run_adb(["-s", s, "shell", "uiautomator", "dump", "/dev/tty"], timeout=15)
        if rc == 0 and "<hierarchy" in out:
            return out
    except sp.TimeoutExpired:
        pass
    try:
        rc, _ = common.run_adb(["-s", s, "shell", "uiautomator", "dump", "/sdcard/_wb_dump.xml"],
                               timeout=25)
        if rc != 0:
            return None
        rc, xml = common.run_adb(["-s", s, "shell", "cat", "/sdcard/_wb_dump.xml"], timeout=10)
        return xml if "<hierarchy" in xml else None
    except sp.TimeoutExpired:
        return None


def cmd_screenshot(args) -> int:
    s = common.serial_of()
    if not s:
        print("[error] 无在线设备")
        return 1
    png = grab_png(s)
    if png is None:
        print("[error] 截屏失败（设备可能锁屏/断连）")
        common.trace("screenshot", "fail", "非 PNG 输出")
        return 1
    if not png.startswith(b"\x89PNG"):
        print("[error] 输出非 PNG（设备可能锁屏/断连）")
        common.trace("screenshot", "fail", "非 PNG 输出")
        return 1
    if args.plain:
        out = Path(common.SKILL_DIR) / "evidence" / "figs" / "tmp-shot.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(png)
        print(out)
    else:
        rel = common.save_fig(png)
        print(f"{rel}（{len(png) // 1024}KB）")
        common.trace("screenshot", "done", f"截屏 {len(png)//1024}KB", [rel])
    return 0


def cmd_dump(args) -> int:
    s = common.serial_of()
    if not s:
        print("[error] 无在线设备")
        return 1
    xml = grab_ui_xml(s)
    if not xml:
        print("[error] uiautomator dump 失败（可能锁屏；试 key wake 后再 dump）")
        common.trace("dump", "fail", "无 hierarchy XML")
        return 1
    m = re.search(r"<hierarchy.*</hierarchy>", xml, re.S)
    if not m:
        print("[error] 输出中无 hierarchy XML")
        return 1
    root = ET.fromstring(m.group(0))
    items = []
    for node in root.iter("node"):
        b = parse_bounds(node.get("bounds", ""))
        if not b:
            continue
        center = [(b[0] + b[2]) // 2, (b[1] + b[3]) // 2]
        clickable = node.get("clickable") == "true"
        text = node.get("text", "")
        desc = node.get("content-desc", "")
        rid = node.get("resource-id", "")
        if args.all or clickable or text or desc:
            items.append({"id": rid or None, "text": text or None, "desc": desc or None,
                          "cls": (node.get("class") or "").rsplit(".", 1)[-1],
                          "clickable": clickable, "scrollable": node.get("scrollable") == "true",
                          "center": center, "bounds": list(b)})
    print(json.dumps(items, ensure_ascii=False, indent=1))
    common.trace("dump", "done", f"UI 树 {len(items)} 个可交互元素")
    return 0


def _fig_after(action: str, summary: str, no_fig: bool) -> None:
    """动作后自动截屏留证（--no-fig 跳过；截图失败不毁动作）。"""
    if no_fig:
        common.trace(action, "done", summary)
        return
    try:
        s = common.serial_of()
        png = grab_png(s) if s else None
        rel = common.save_fig(png) if png else None
        common.trace(action, "done", summary, [rel] if rel else None)
    except Exception:  # noqa: BLE001 — 留证失败不影响动作结果
        common.trace(action, "done", summary)


def cmd_tap(args) -> int:
    rc, out = sh("input", "tap", str(args.x), str(args.y))
    if rc != 0:
        print(f"[error] tap 失败：{out.strip()[:80]}")
        common.trace("tap", "fail", f"({args.x},{args.y}) {out.strip()[:60]}")
        return 1
    print(f"tap ({args.x}, {args.y})")
    _fig_after("tap", f"点按 ({args.x},{args.y})", args.no_fig)
    return 0


def cmd_swipe(args) -> int:
    rc, out = sh("input", "swipe", str(args.x1), str(args.y1), str(args.x2), str(args.y2), str(args.dur))
    if rc != 0:
        print(f"[error] swipe 失败：{out.strip()[:80]}")
        return 1
    print(f"swipe ({args.x1},{args.y1})→({args.x2},{args.y2}) {args.dur}ms")
    _fig_after("swipe", f"滑动 ({args.x1},{args.y1})→({args.x2},{args.y2})", args.no_fig)
    return 0


def cmd_type(args) -> int:
    safe = args.text.replace(" ", "%s").replace("'", "").replace('"', "").replace("\\", "")
    rc, out = sh("input", "text", safe)
    if rc != 0:
        print(f"[error] type 失败：{out.strip()[:80]}（中文需 ADBKeyboard，见 SKILL.md）")
        common.trace("type", "fail", args.text[:40])
        return 1
    print(f"type: {args.text[:40]}")
    _fig_after("type", f"输入 {args.text[:30]}", args.no_fig)
    return 0


ADB_IME = "com.android.adbkeyboard/.AdbIME"


def _current_ime() -> str:
    rc, out = sh("settings", "get", "secure", "default_input_method")
    return out.strip() if rc == 0 else ""


def cmd_typezh(args) -> int:
    """中文输入：自动切 ADBKeyboard → B64 广播 → 还原原输入法。

    2026-12-08 实测：ADB_INPUT_TEXT 明文通道对长中文消息会静默失效（短消息可进），
    一律走 ADB_INPUT_B64 base64 编码，绕开 adb shell 传输层的编码问题。
    2026-12-17 修复：广播只对「当前 IME == ADBKeyboard」生效——用户平时用
    SwiftKey/讯飞，忘了切就静默无效。现在自动切换+打完还原，不再依赖外部状态。
    注意：广播只对「当前聚焦的输入框」生效，发送后应 dump 复核文字确实进框。
    """
    prev = _current_ime()
    if prev != ADB_IME:
        sh("ime", "set", ADB_IME)
        time.sleep(0.4)
    try:
        b64 = base64.b64encode(args.text.encode("utf-8")).decode("ascii")
        rc, out = sh("am", "broadcast", "-a", "ADB_INPUT_B64", "--es", "msg", b64)
        if rc != 0:
            print(f"[error] 中文输入失败：{out.strip()[:80]}（需已装并启用 ADBKeyboard）")
            common.trace("typezh", "fail", args.text[:40])
            return 1
        time.sleep(0.4)
    finally:
        if prev and prev != ADB_IME:
            sh("ime", "set", prev)  # 还原用户原输入法
    print(f"typezh: {args.text[:40]}（B64 通道，请 dump 复核进框）")
    _fig_after("typezh", f"中文输入 {args.text[:30]}", args.no_fig)
    return 0


def cmd_key(args) -> int:
    code = KEYCODES.get(args.name)
    if code is None:
        print(f"[error] 未知按键 {args.name}，可选：{', '.join(KEYCODES)}")
        return 1
    rc, out = sh("input", "keyevent", str(code))
    if rc != 0:
        print(f"[error] keyevent 失败：{out.strip()[:80]}")
        return 1
    print(f"key: {args.name} ({code})")
    _fig_after("key", f"按键 {args.name}", args.no_fig)
    return 0


def cmd_launch(args) -> int:
    target = args.target
    rc, out = sh("am", "start", "-n", target) if "/" in target else sh("monkey", "-p", target,
              "-c", "android.intent.category.LAUNCHER", "1")
    ok = rc == 0 and "Error" not in out and "Exception" not in out
    print(out.strip().splitlines()[-1] if out.strip() else f"exit={rc}")
    common.trace("launch", "done" if ok else "fail", f"{target} → {(out.strip() or '')[:60]}")
    return 0 if ok else 1


def cmd_apps(args) -> int:
    flag = "-3" if not args.all else ""
    rc, out = sh("pm", "list", "packages", flag) if flag else sh("pm", "list", "packages")
    pkgs = sorted(l.replace("package:", "").strip() for l in out.splitlines() if l.startswith("package:"))
    print("\n".join(pkgs))
    common.trace("apps", "done", f"应用 {len(pkgs)} 个（{'含系统' if args.all else '三方'}）")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ui", description="手机交互原语（先 dump/screenshot 后动作）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("screenshot"); p.add_argument("--plain", action="store_true"); p.set_defaults(fn=cmd_screenshot)
    p = sub.add_parser("dump"); p.add_argument("--all", action="store_true"); p.set_defaults(fn=cmd_dump)
    p = sub.add_parser("tap"); p.add_argument("x", type=int); p.add_argument("y", type=int)
    p.add_argument("--no-fig", action="store_true"); p.set_defaults(fn=cmd_tap)
    p = sub.add_parser("swipe"); p.add_argument("x1", type=int); p.add_argument("y1", type=int)
    p.add_argument("x2", type=int); p.add_argument("y2", type=int)
    p.add_argument("dur", type=int, nargs="?", default=300)
    p.add_argument("--no-fig", action="store_true"); p.set_defaults(fn=cmd_swipe)
    p = sub.add_parser("type"); p.add_argument("text"); p.add_argument("--no-fig", action="store_true"); p.set_defaults(fn=cmd_type)
    p = sub.add_parser("typezh"); p.add_argument("text"); p.add_argument("--no-fig", action="store_true"); p.set_defaults(fn=cmd_typezh)
    p = sub.add_parser("key"); p.add_argument("name"); p.add_argument("--no-fig", action="store_true"); p.set_defaults(fn=cmd_key)
    p = sub.add_parser("launch"); p.add_argument("target"); p.set_defaults(fn=cmd_launch)
    p = sub.add_parser("apps"); p.add_argument("--all", action="store_true"); p.set_defaults(fn=cmd_apps)
    args = ap.parse_args(argv)
    try:
        with device_lock.lock(owner=os.environ.get("PHONE_LOCK_OWNER") or "phone-use:ui"):
            return args.fn(args)
    except device_lock.DeviceBusy as exc:
        print(f"[busy] {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
