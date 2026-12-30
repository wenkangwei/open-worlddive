#!/usr/bin/env python3
"""MCP stdio server: control the user's Windows PC via the elevated pc-use agent.

Permission gate lives HERE (repo file .agent/pc_use/config.json), managed by
`python3 skills/hardware/pc-use/scripts/pc_ctl.py enable|disable|start|stop`.
Even when enabled, every action is checked against the per-category allow flags.

MCP tools (server name "pcuse"):
  pc_status, pc_screenshot, pc_windows, pc_focus, pc_launch,
  pc_move, pc_click, pc_drag, pc_scroll, pc_key, pc_type
"""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pc_common as C  # noqa: E402

PROTOCOL = "2024-11-05"
SERVER_NAME = "pc-use"

TOOLS = [
    {
        "name": "pc_status",
        "description": "查看 pc-use 权限开关、允许的类别、Windows 端 agent 是否在运行（只读，永远可用）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "pc_screenshot",
        "description": "截取用户 Windows 整屏（物理像素坐标，便于后续点击定位）。返回图片与屏幕尺寸。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "pc_windows",
        "description": "列出 Windows 当前可见窗口（hwnd、标题、矩形、是否最小化）和当前前台窗口。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "pc_focus",
        "description": "把指定窗口（hwnd 来自 pc_windows）切到前台。",
        "inputSchema": {
            "type": "object",
            "properties": {"hwnd": {"type": "integer", "description": "窗口句柄 hwnd"}},
            "required": ["hwnd"],
        },
    },
    {
        "name": "pc_launch",
        "description": "在 Windows 上启动程序、文件或 URL（Start-Process）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "program": {"type": "string", "description": "可执行文件路径/名称或网址"},
                "args": {"type": "string", "description": "可选命令行参数"},
            },
            "required": ["program"],
        },
    },
    {
        "name": "pc_move",
        "description": "移动鼠标到屏幕坐标 (x, y)。",
        "inputSchema": {
            "type": "object",
            "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
            "required": ["x", "y"],
        },
    },
    {
        "name": "pc_click",
        "description": "移动鼠标并点击 (x, y)；button=left/right/middle，count=1 单击、2 双击。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "count": {"type": "integer", "default": 1},
            },
            "required": ["x", "y"],
        },
    },
    {
        "name": "pc_drag",
        "description": "从 (x1,y1) 按住拖到 (x2,y2)。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x1": {"type": "integer"}, "y1": {"type": "integer"},
                "x2": {"type": "integer"}, "y2": {"type": "integer"},
                "duration_ms": {"type": "integer", "default": 350},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
    },
    {
        "name": "pc_scroll",
        "description": "在 (x,y) 处滚动滚轮；delta 正数向上、负数向下（一格约 120）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "integer"}, "y": {"type": "integer"},
                "delta": {"type": "integer", "description": "如 120 / -120"},
            },
            "required": ["delta"],
        },
    },
    {
        "name": "pc_key",
        "description": "按一个按键或组合键，如 enter、esc、f5、ctrl+s、ctrl+shift+s、alt+tab。",
        "inputSchema": {
            "type": "object",
            "properties": {"keys": {"type": "string"}},
            "required": ["keys"],
        },
    },
    {
        "name": "pc_type",
        "description": "向当前焦点窗口输入文本（含中文，走剪贴板粘贴，会覆盖剪贴板）。",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
]

TOOL_CATEGORY = {
    "pc_screenshot": "screen",
    "pc_windows": "window",
    "pc_focus": "window",
    "pc_launch": "launch",
    "pc_move": "mouse",
    "pc_click": "mouse",
    "pc_drag": "mouse",
    "pc_scroll": "mouse",
    "pc_key": "keyboard",
    "pc_type": "keyboard",
}


class GateError(Exception):
    pass


def _agent_alive() -> tuple[bool, float | None]:
    age = C.agent_heartbeat_age()
    return (age is not None and age < 3.0), age


def _gate(category: str | None) -> None:
    cfg = C.load_config()
    if category is None:
        return
    if not cfg["enabled"]:
        raise GateError(
            "pc-use 权限已关闭：当前不允许控制电脑。"
            "如用户明确同意，请用户运行 pc_ctl.py enable && pc_ctl.py start 重新授权。"
        )
    if not cfg["allow"].get(category, False):
        raise GateError(f"pc-use 的「{category}」类别权限已关闭（由用户在 config.json 管理）。")
    alive, age = _agent_alive()
    if not alive:
        raise GateError(
            "pc-use Windows 端 agent 未在运行（或未获管理员授权）。"
            "请先运行 pc_ctl.py start 并在 Windows UAC 弹窗点「是」。"
        )


def _call(name: str, args: dict) -> list[dict]:
    if name == "pc_status":
        cfg = C.load_config()
        alive, age = _agent_alive()
        info = {
            "enabled": cfg["enabled"],
            "allow": cfg["allow"],
            "agent_running": alive,
            "heartbeat_age_s": None if age is None else round(age, 2),
            "config_file": str(C.CONFIG_PATH.relative_to(C.REPO)),
            "manage": "python3 skills/hardware/pc-use/scripts/pc_ctl.py {status|enable|disable|start|stop}",
        }
        if alive:
            try:
                info["agent"] = C.request("ping", timeout=4)
            except Exception as exc:  # noqa: BLE001
                info["agent_error"] = str(exc)
        return [{"type": "text", "text": json.dumps(info, ensure_ascii=False)}]

    if name not in TOOL_CATEGORY:
        raise GateError(f"unknown tool: {name}")
    _gate(TOOL_CATEGORY[name])

    if name == "pc_screenshot":
        res = C.request("shot", timeout=30)
        if not res.get("ok"):
            raise RuntimeError(res.get("error") or "screenshot failed")
        win_path = res["path"]
        wsl_path = C.win_to_wsl(win_path) or str(C.spool_dir() / Path(win_path).name)
        p = Path(wsl_path)
        try:
            data = p.read_bytes()
        finally:
            try:
                p.unlink()
            except OSError:
                pass
        meta = {k: v for k, v in res.items() if k != "path"}
        return [
            {"type": "text", "text": json.dumps(meta, ensure_ascii=False)},
            {"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": "image/png"},
        ]

    payload_map = {
        "pc_windows": ("windows", {}),
        "pc_focus": ("focus", {"hwnd": int(args.get("hwnd", 0))}),
        "pc_launch": ("launch", {k: args[k] for k in ("program", "args") if k in args}),
        "pc_move": ("move", {"x": int(args.get("x", -1)), "y": int(args.get("y", -1))}),
        "pc_click": ("click", {
            "x": int(args.get("x", -1)), "y": int(args.get("y", -1)),
            "button": str(args.get("button", "left")), "count": int(args.get("count", 1)),
        }),
        "pc_drag": ("drag", {
            "x1": int(args.get("x1", -1)), "y1": int(args.get("y1", -1)),
            "x2": int(args.get("x2", -1)), "y2": int(args.get("y2", -1)),
            "duration_ms": int(args.get("duration_ms", 350)),
            "button": str(args.get("button", "left")),
        }),
        "pc_scroll": ("scroll", {
            "x": int(args.get("x", -1)), "y": int(args.get("y", -1)),
            "delta": int(args.get("delta", 0)),
        }),
        "pc_key": ("key", {"keys": str(args.get("keys", ""))}),
        "pc_type": ("type", {"text": str(args.get("text", ""))}),
    }
    action, payload = payload_map[name]
    res = C.request(action, payload, timeout=20)
    if not res.get("ok"):
        raise RuntimeError(res.get("error") or f"{action} failed")
    out = {k: v for k, v in res.items() if k != "id"}
    if action == "windows" and isinstance(out.get("windows"), str):
        try:
            out["windows"] = json.loads(out["windows"])
        except ValueError:
            pass
    return [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}]


def reply(message: dict) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(message: dict) -> bool:
    method = message.get("method")
    request_id = message.get("id")
    is_notification = request_id is None

    if method == "initialize":
        params = message.get("params") or {}
        reply({"jsonrpc": "2.0", "id": request_id, "result": {
            "protocolVersion": params.get("protocolVersion") or PROTOCOL,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": "0.1.0"},
        }})
        return True

    if method in ("notifications/initialized", "notifications/cancelled"):
        return True

    if method == "ping":
        reply({"jsonrpc": "2.0", "id": request_id, "result": {}})
        return True

    if method in ("shutdown", "exit"):
        if not is_notification:
            reply({"jsonrpc": "2.0", "id": request_id, "result": None})
        return method != "exit"

    if method == "tools/list":
        if not is_notification:
            reply({"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}})
        return True

    if method == "tools/call":
        params = message.get("params") or {}
        name = params.get("name", "")
        args = params.get("arguments") or {}
        try:
            content = _call(name, args)
            result = {"content": content, "isError": False}
        except (GateError, RuntimeError, TimeoutError, OSError, ValueError) as exc:
            result = {"content": [{"type": "text", "text": f"pc-use error: {exc}"}], "isError": True}
        if not is_notification:
            reply({"jsonrpc": "2.0", "id": request_id, "result": result})
        return True

    if not is_notification:
        reply({"jsonrpc": "2.0", "id": request_id,
               "error": {"code": -32601, "message": f"method not supported: {method}"}})
    return True


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not handle(message):
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
