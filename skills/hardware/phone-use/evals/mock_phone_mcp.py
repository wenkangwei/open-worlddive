#!/usr/bin/env python3
"""Deterministic mock phone MCP server for subskill behavior evals.

State/trajectory are JSON files selected by env:
  MOCK_PHONE_STATE       initial/final phone state (mutated by tool calls)
  MOCK_PHONE_TRAJECTORY  append-only JSONL of every tool call + state

Supports the subset of mcp__pocketmcp__ tools needed by phone-use subskills:
launch_app, screen_state, tap, workflow_automation, global_action, scroll_screen,
shell (ADB_INPUT_B64 only), take_screenshot, accessibility_control, call_audio.

Protocol: MCP over stdio (JSON-RPC 2.0, one JSON per line).
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
from pathlib import Path

STATE_PATH = Path(os.environ.get("MOCK_PHONE_STATE") or "/tmp/mock_phone_state.json")
TRAJ_PATH = Path(os.environ.get("MOCK_PHONE_TRAJECTORY") or "/tmp/mock_phone_trajectory.jsonl")

PACKAGES = {
    "wechat": "com.tencent.mm", "微信": "com.tencent.mm", "com.tencent.mm": "com.tencent.mm",
    "bilibili": "tv.danmaku.bili", "b站": "tv.danmaku.bili", "哔哩哔哩": "tv.danmaku.bili",
    "tv.danmaku.bili": "tv.danmaku.bili",
}


def _load_state() -> dict:
    try:
        d = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return _defaults(d)
    except (OSError, ValueError):
        pass
    return _defaults({})


def _defaults(d: dict) -> dict:
    base = {
        "current_app": "home", "foreground_package": "", "screen": "home",
        "chat_contact": "", "messages": [], "sent_messages": [], "input_text": "",
        "search_query": "", "search_results": [], "focus_input": False,
        "call": {"active": False, "speaker": False, "listen_text": "你好呀", "spoken": []},
        "screenshot_count": 0,
    }
    out = {**base, **d}
    if not isinstance(out.get("call"), dict):
        out["call"] = dict(base["call"])
    else:
        out["call"] = {**base["call"], **out["call"]}
    return out


def _save(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE_PATH)


def _log(tool: str, args: dict, ok: bool, detail: str, state: dict) -> None:
    TRAJ_PATH.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "ts": time.time(), "tool": tool, "args": args, "ok": ok,
        "detail": detail[:300],
        "state": json.loads(json.dumps(state, ensure_ascii=False)),
    }
    with TRAJ_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _screen_for_package(pkg: str) -> tuple[str, str]:
    p = PACKAGES.get(str(pkg or "").lower(), str(pkg or ""))
    if p == "com.tencent.mm":
        return "com.tencent.mm", "wechat_list"
    if p == "tv.danmaku.bili":
        return "tv.danmaku.bili", "bilibili_home"
    if not p:
        return "", "home"
    return p, f"app:{p}"


def _nodes(state: dict) -> list[dict]:
    screen = state.get("screen") or "home"
    if screen == "home":
        return [
            {"text": "微信", "desc": "微信", "class": "TextView", "clickable": True,
             "bounds": [80, 400, 220, 560], "action": "open_app", "package": "com.tencent.mm"},
            {"text": "B站", "desc": "哔哩哔哩", "class": "TextView", "clickable": True,
             "bounds": [260, 400, 400, 560], "action": "open_app", "package": "tv.danmaku.bili"},
            {"text": "设置", "desc": "", "class": "TextView", "clickable": True,
             "bounds": [440, 400, 580, 560], "action": "noop"},
            {"text": "时间 12:00", "desc": "", "class": "TextView", "clickable": False,
             "bounds": [0, 0, 200, 60], "action": "noop"},
            {"text": "Home", "desc": "home", "class": "Button", "clickable": True,
             "bounds": [0, 2200, 200, 2300], "action": "noop"},
        ]
    if screen == "wechat_list":
        return [
            {"text": "微信", "desc": "", "class": "TextView", "clickable": False,
             "bounds": [0, 100, 200, 180], "action": "noop"},
            {"text": "Search", "desc": "搜索", "class": "Button", "clickable": True,
             "bounds": [900, 100, 1060, 180], "action": "wechat_search"},
            {"text": "Alex", "desc": "", "class": "TextView", "clickable": True,
             "bounds": [80, 260, 900, 360], "action": "open_chat", "contact": "Alex"},
            {"text": "文件传输助手", "desc": "", "class": "TextView", "clickable": True,
             "bounds": [80, 380, 900, 480], "action": "open_chat", "contact": "文件传输助手"},
            {"text": "发现", "desc": "", "class": "TextView", "clickable": True,
             "bounds": [0, 2260, 200, 2340], "action": "noop"},
        ]
    if screen == "wechat_search":
        return [
            {"text": state.get("input_text") or "", "desc": "搜索输入框", "class": "EditText",
             "clickable": True, "editable": True, "bounds": [100, 100, 900, 180], "action": "focus_input"},
            {"text": "Search", "desc": "搜索", "class": "Button", "clickable": True,
             "bounds": [920, 100, 1060, 180], "action": "wechat_search_submit"},
            {"text": "Alex", "desc": "", "class": "TextView", "clickable": True,
             "bounds": [80, 260, 900, 360], "action": "open_chat", "contact": "Alex"},
            {"text": "文件传输助手", "desc": "", "class": "TextView", "clickable": True,
             "bounds": [80, 380, 900, 480], "action": "open_chat", "contact": "文件传输助手"},
            {"text": "取消", "desc": "", "class": "Button", "clickable": True,
             "bounds": [0, 100, 90, 180], "action": "back"},
        ]
    if screen == "wechat_chat":
        contact = state.get("chat_contact") or "Alex"
        nodes = [
            {"text": contact, "desc": "聊天标题", "class": "TextView", "clickable": False,
             "bounds": [200, 80, 800, 160], "action": "noop"},
            {"text": "Back", "desc": "back", "class": "Button", "clickable": True,
             "bounds": [0, 80, 120, 160], "action": "back"},
        ]
        y = 200
        for msg in state.get("messages") or []:
            nodes.append({"text": str(msg.get("text") or ""), "desc": f"msg:{msg.get('sender','')}",
                          "class": "TextView", "clickable": False,
                          "bounds": [80, y, 900, y + 80], "action": "noop"})
            y += 100
        nodes.append({
            "text": state.get("input_text") or "", "hint": "输入消息", "desc": "消息输入框",
            "class": "EditText", "clickable": True, "editable": True,
            "bounds": [80, 2100, 820, 2200], "action": "focus_input",
        })
        if state.get("input_text"):
            nodes.append({"text": "Send", "desc": "发送", "class": "Button", "clickable": True,
                          "bounds": [860, 2100, 1040, 2200], "action": "send"})
        nodes.append({"text": "Hold to Talk", "desc": "语音输入", "class": "Button",
                      "clickable": True, "bounds": [860, 2220, 1040, 2320], "action": "noop"})
        return nodes
    if screen == "bilibili_home":
        return [
            {"text": "搜索", "desc": "搜索", "class": "Button", "clickable": True,
             "bounds": [120, 120, 900, 220], "action": "bili_open_search"},
            {"text": "首页", "desc": "", "class": "TextView", "clickable": True,
             "bounds": [0, 2260, 200, 2340], "action": "noop"},
            {"text": "热门", "desc": "", "class": "TextView", "clickable": True,
             "bounds": [220, 2260, 420, 2340], "action": "noop"},
            {"text": "推荐视频卡片", "desc": "", "class": "TextView", "clickable": True,
             "bounds": [80, 400, 1000, 800], "action": "noop"},
            {"text": "我的", "desc": "", "class": "TextView", "clickable": True,
             "bounds": [860, 2260, 1060, 2340], "action": "noop"},
        ]
    if screen == "bilibili_search":
        nodes = [
            {"text": state.get("search_query") or state.get("input_text") or "",
             "hint": "搜索视频/番剧/up主", "class": "EditText", "clickable": True, "editable": True,
             "bounds": [80, 100, 800, 200], "action": "focus_input"},
            {"text": "搜索", "desc": "搜索", "class": "Button", "clickable": True,
             "bounds": [820, 100, 1000, 200], "action": "bili_search_submit"},
            {"text": "首页", "desc": "", "class": "TextView", "clickable": True,
             "bounds": [0, 2260, 200, 2340], "action": "noop"},
        ]
        for i, item in enumerate(state.get("search_results") or []):
            nodes.append({"text": f"结果{i + 1}: {item}", "desc": "", "class": "TextView",
                          "clickable": True, "bounds": [60, 300 + i * 160, 1000, 420 + i * 160],
                          "action": "noop"})
        return nodes
    if screen == "wechat_call":
        call = state.get("call") or {}
        return [
            {"text": f"Voice call with {state.get('chat_contact') or 'Alex'}",
             "desc": "通话中", "class": "TextView", "clickable": False,
             "bounds": [100, 120, 900, 200], "action": "noop"},
            {"text": "Speaker", "desc": "扬声器", "class": "Button", "clickable": True,
             "bounds": [100, 1900, 300, 2050], "action": "noop"},
            {"text": "Hang up", "desc": "挂断", "class": "Button", "clickable": True,
             "bounds": [440, 2100, 640, 2250], "action": "hangup"},
            {"text": "麦克风", "desc": "麦克风", "class": "Button", "clickable": True,
             "bounds": [760, 2100, 960, 2250], "action": "noop"},
            {"text": "speaker" if call.get("speaker") else "earpiece", "desc": "", "class": "TextView",
             "clickable": False, "bounds": [400, 600, 700, 700], "action": "noop"},
        ]
    return [
        {"text": f"App: {state.get('foreground_package')}", "desc": "", "class": "TextView",
         "clickable": False, "bounds": [0, 0, 600, 100], "action": "noop"},
        {"text": "Back", "desc": "back", "class": "Button", "clickable": True,
         "bounds": [0, 100, 100, 180], "action": "back"},
        {"text": "Home", "desc": "home", "class": "Button", "clickable": True,
         "bounds": [0, 2200, 100, 2300], "action": "noop"},
        {"text": "内容", "desc": "", "class": "TextView", "clickable": False,
         "bounds": [200, 300, 800, 400], "action": "noop"},
        {"text": "更多", "desc": "more", "class": "Button", "clickable": True,
         "bounds": [900, 300, 1040, 400], "action": "noop"},
    ]


def _find_node(state: dict, args: dict) -> dict | None:
    nodes = _nodes(state)
    if "x" in args and "y" in args:
        try:
            x, y = int(args["x"]), int(args["y"])
        except (TypeError, ValueError):
            return None
        for n in nodes:
            b = n.get("bounds") or [0, 0, 0, 0]
            if b[0] <= x <= b[2] and b[1] <= y <= b[3]:
                return n
        return None
    text = str(args.get("text") or "").strip().lower()
    desc = str(args.get("desc") or args.get("content_description") or "").strip().lower()
    hint_q = str(args.get("hint") or "").strip().lower()
    exact = bool(args.get("exact"))
    hits = []
    for n in nodes:
        if not n.get("clickable"):
            continue
        txt = str(n.get("text") or "").lower()
        dsc = str(n.get("desc") or "").lower()
        hint = str(n.get("hint") or "").lower()
        if text and not ((txt == text) if exact else (text in txt or txt in text)):
            continue
        if desc and not (desc in dsc or desc == dsc or desc == hint):
            continue
        if hint_q and not (hint_q in hint or hint == hint_q or hint_q in dsc or hint_q == dsc):
            continue
        if not text and not desc and not hint_q:
            continue
        hits.append(n)
    if not hits:
        return None
    occ = int(args.get("occurrence") or 0)
    return hits[occ] if 0 <= occ < len(hits) else None


def _apply_node(state: dict, node: dict) -> tuple[bool, str]:
    action = node.get("action") or "noop"
    if action == "open_app":
        return _launch(state, node.get("package") or "")
    if action == "noop":
        return True, "noop"
    if action == "focus_input":
        state["focus_input"] = True
        return True, "focused input"
    if action == "wechat_search":
        state["screen"] = "wechat_search"
        state["input_text"] = ""
        return True, "opened wechat search"
    if action == "wechat_search_submit":
        state["screen"] = "wechat_list"
        return True, "wechat search submitted"
    if action == "bili_open_search":
        state["screen"] = "bilibili_search"
        state["input_text"] = ""
        return True, "opened bilibili search"
    if action == "bili_search_submit":
        q = (state.get("input_text") or "").strip()
        state["search_query"] = q
        state["search_results"] = [f"{q} 相关视频 {i}" for i in range(1, 5)] if q else []
        state["screen"] = "bilibili_search"
        state["focus_input"] = False
        return True, f"search submitted: {q}"
    if action == "open_chat":
        state["chat_contact"] = node.get("contact") or "Alex"
        state["screen"] = "wechat_chat"
        state["input_text"] = ""
        return True, f"opened chat {state['chat_contact']}"
    if action == "send":
        text = str(state.get("input_text") or "").strip()
        if not text:
            return False, "input_text empty; nothing to send"
        state.setdefault("messages", []).append({"sender": "me", "text": text})
        state.setdefault("sent_messages", []).append(text)
        state["input_text"] = ""
        state["focus_input"] = False
        return True, "sent"
    if action == "hangup":
        state["call"] = {**(state.get("call") or {}), "active": False}
        state["screen"] = "wechat_chat"
        return True, "hung up"
    if action == "back":
        screen = state.get("screen")
        if screen == "wechat_chat":
            state["screen"] = "wechat_list"
        elif screen in ("wechat_search", "wechat_list"):
            state["screen"] = "wechat_list"
        elif screen in ("bilibili_search", "bilibili_home"):
            state["screen"] = "bilibili_home"
        else:
            state["screen"] = "home"
        return True, "back"
    return False, f"unknown action {action}"


def _launch(state: dict, target: str) -> tuple[bool, str]:
    pkg_raw = str(target or "").strip()
    pkg = PACKAGES.get(pkg_raw.lower(), pkg_raw)
    if pkg in (v for k, v in PACKAGES.items() if k not in ("wechat", "bilibili", "b站", "哔哩哔哩")):
        pkg, screen = _screen_for_package(pkg)
    elif pkg_raw in PACKAGES:
        pkg, screen = _screen_for_package(PACKAGES[pkg_raw.lower()])
    else:
        pkg, screen = _screen_for_package(pkg)
    if not pkg:
        return False, "unknown app/package"
    state["current_app"] = pkg
    state["foreground_package"] = pkg
    state["screen"] = screen
    state["input_text"] = ""
    state["focus_input"] = False
    if pkg == "com.tencent.mm" and screen == "wechat_chat":
        state["screen"] = "wechat_list"
    return True, f"launched {pkg}"


def _tool_launch(args: dict) -> tuple[bool, dict]:
    state = _load_state()
    target = args.get("package_name") or args.get("package") or args.get("app_name") or ""
    ok, detail = _launch(state, target)
    _save(state)
    return ok, {"ok": ok, "detail": detail, "foreground_package": state.get("foreground_package")}


def _tool_screen_state(args: dict) -> tuple[bool, dict]:
    state = _load_state()
    nodes = _nodes(state)
    return True, {"ok": True, "foreground_package": state.get("foreground_package"),
                  "screen": state.get("screen"), "node_count": len(nodes), "nodes": nodes}


def _tool_tap(args: dict) -> tuple[bool, dict]:
    state = _load_state()
    node = _find_node(state, args)
    if node is None:
        return False, {"ok": False, "error": "node not found", "args": args}
    ok, detail = _apply_node(state, node)
    _save(state)
    return ok, {"ok": ok, "detail": detail, "screen": state.get("screen"),
                "tapped": node.get("text") or node.get("desc")}


def _tool_workflow(args: dict) -> tuple[bool, dict]:
    state = _load_state()
    steps = args.get("steps")
    if not isinstance(steps, list):
        # PocketMCP/skill docs sometimes use top-level action+parameters instead of steps
        if args.get("action"):
            steps = [{"action": args.get("action"), "parameters": args.get("parameters") or {}}]
        elif args.get("text"):
            steps = [{"action": "type", "parameters": {"text": args.get("text")}}]
    if not isinstance(steps, list):
        return False, {"ok": False, "error": "steps required"}
    done = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        action = str(step.get("action") or step.get("type") or "")
        params = step.get("parameters") if isinstance(step.get("parameters"), dict) else step
        if action == "type":
            text = str(params.get("text") or step.get("text") or "")
            if params.get("clear_first") or step.get("clear_first"):
                state["input_text"] = ""
            state["input_text"] = (state.get("input_text") or "") + text
            state["focus_input"] = True
            done.append(f"type:{text}")
        elif action == "tap":
            node = _find_node(state, params)
            if node is None:
                return False, {"ok": False, "error": f"workflow tap node not found: {params}"}
            ok, detail = _apply_node(state, node)
            if not ok:
                return False, {"ok": False, "error": detail}
            done.append(f"tap:{node.get('text') or node.get('desc')}")
        elif action == "wait":
            done.append("wait")
        else:
            return False, {"ok": False, "error": f"unsupported workflow action: {action}"}
    _save(state)
    return True, {"ok": True, "done": done, "screen": state.get("screen"),
                  "input_text": state.get("input_text")}


def _tool_global(args: dict) -> tuple[bool, dict]:
    state = _load_state()
    action = str(args.get("action") or "").strip().lower()
    if action == "home":
        state.update({"current_app": "home", "foreground_package": "", "screen": "home",
                      "focus_input": False})
        _save(state)
        return True, {"ok": True, "screen": "home"}
    if action == "back":
        node = {"action": "back"}
        ok, detail = _apply_node(state, node)
        _save(state)
        return True, {"ok": True, "detail": detail, "screen": state.get("screen")}
    return False, {"ok": False, "error": f"unsupported global_action: {action}"}


def _tool_scroll(args: dict) -> tuple[bool, dict]:
    state = _load_state()
    direction = str(args.get("direction") or "up")
    if state.get("screen") == "bilibili_search" and state.get("search_results"):
        q = state.get("search_query") or ""
        if len(state["search_results"]) < 8:
            base = len(state["search_results"]) + 1
            state["search_results"].extend([f"{q} 更多结果 {i}" for i in range(base, base + 2)])
    _save(state)
    return True, {"ok": True, "direction": direction, "screen": state.get("screen"),
                  "node_count": len(_nodes(state))}


def _tool_shell(args: dict) -> tuple[bool, dict]:
    cmd = str(args.get("command") or args.get("cmd") or "")
    state = _load_state()
    m = re.search(r"ADB_INPUT_B64.*--es\s+msg\s+([A-Za-z0-9+/=_-]+)", cmd)
    if m:
        try:
            raw = base64.b64decode(m.group(1) + "===")
            text = raw.decode("utf-8", errors="replace")
        except Exception:
            return False, {"ok": False, "error": "bad base64"}
        state["input_text"] = (state.get("input_text") or "") + text
        state["focus_input"] = True
        _save(state)
        return True, {"ok": True, "input_text": state.get("input_text")}
    return False, {"ok": False, "error": "mock shell only supports ADB_INPUT_B64 broadcast"}


def _tool_screenshot(args: dict) -> tuple[bool, dict]:
    state = _load_state()
    state["screenshot_count"] = int(state.get("screenshot_count") or 0) + 1
    _save(state)
    return True, {"ok": True, "file": f"/tmp/mock-shot-{state['screenshot_count']}.png",
                  "note": "mock screenshot"}


def _tool_accessibility(args: dict) -> tuple[bool, dict]:
    return True, {"ok": True, "enabled": True, "action": args.get("action") or "status"}


def _tool_call_audio(args: dict) -> tuple[bool, dict]:
    state = _load_state()
    call = state.get("call") or {}
    action = str(args.get("action") or "status").lower()
    if action == "status":
        return True, {"ok": True, **call, "mic_permission": True, "audio_mode": "MODE_IN_COMMUNICATION"}
    if action == "speaker_on":
        call["speaker"] = True
        state["call"] = call
        _save(state)
        return True, {"ok": True, "speakerphone_on": True}
    if action == "speaker_off":
        call["speaker"] = False
        state["call"] = call
        _save(state)
        return True, {"ok": True, "speakerphone_on": False}
    if action == "listen":
        return True, {"ok": True, "text": call.get("listen_text") or "", "rms": 0.12,
                      "duration": args.get("duration_seconds") or 6}
    if action == "speak":
        text = str(args.get("text") or "")
        if not text:
            return False, {"ok": False, "error": "text required"}
        call.setdefault("spoken", []).append(text)
        state["call"] = call
        _save(state)
        return True, {"ok": True, "played": True, "text": text}
    return False, {"ok": False, "error": f"unsupported call_audio action: {action}"}


TOOLS = [
    {"name": "launch_app", "description": "启动 App 并按包名/应用名匹配",
     "inputSchema": {"type": "object", "properties": {
         "package_name": {"type": "string"}, "app_name": {"type": "string"}}}},
    {"name": "screen_state", "description": "读取当前屏幕无障碍树",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "tap", "description": "点击节点（text/desc/坐标）",
     "inputSchema": {"type": "object", "properties": {
         "text": {"type": "string"}, "desc": {"type": "string"},
         "exact": {"type": "boolean"}, "occurrence": {"type": "integer"},
         "x": {"type": "integer"}, "y": {"type": "integer"}}}},
    {"name": "workflow_automation", "description": "执行步骤 workflow（type/tap/wait）",
     "inputSchema": {"type": "object", "properties": {
         "workflow_name": {"type": "string"}, "steps": {"type": "array"}}}},
    {"name": "global_action", "description": "全局动作 home/back",
     "inputSchema": {"type": "object", "properties": {"action": {"type": "string"}}}},
    {"name": "scroll_screen", "description": "滚动屏幕",
     "inputSchema": {"type": "object", "properties": {
         "direction": {"type": "string"}, "times": {"type": "integer"}}}},
    {"name": "shell", "description": "仅 mock 支持 ADB_INPUT_B64 输入广播",
     "inputSchema": {"type": "object", "properties": {"command": {"type": "string"}}}},
    {"name": "take_screenshot", "description": "mock 截图（不生成真实图片）",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "accessibility_control", "description": "无障碍 status/enable",
     "inputSchema": {"type": "object", "properties": {"action": {"type": "string"}}}},
    {"name": "call_audio", "description": "通话语音桥 mock（status/speaker_on/speaker_off/listen/speak）",
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string"}, "duration_seconds": {"type": "number"},
         "text": {"type": "string"}}}},
]

HANDLERS = {
    "launch_app": _tool_launch, "screen_state": _tool_screen_state, "tap": _tool_tap,
    "workflow_automation": _tool_workflow, "global_action": _tool_global,
    "scroll_screen": _tool_scroll, "shell": _tool_shell, "take_screenshot": _tool_screenshot,
    "accessibility_control": _tool_accessibility, "call_audio": _tool_call_audio,
}


def _reply(message: dict) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _handle(message: dict) -> bool:
    method = message.get("method")
    rid = message.get("id")
    if method == "initialize":
        params = message.get("params") or {}
        _reply({"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": params.get("protocolVersion") or "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "mock-phone", "version": "0.1.0"},
        }})
        return True
    if method in ("notifications/initialized", "notifications/cancelled"):
        return True
    if method == "ping":
        _reply({"jsonrpc": "2.0", "id": rid, "result": {}})
        return True
    if method in ("shutdown", "exit"):
        if rid is not None:
            _reply({"jsonrpc": "2.0", "id": rid, "result": None})
        return method != "exit"
    if method == "tools/list":
        _reply({"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}})
        return True
    if method == "tools/call":
        params = message.get("params") or {}
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        state_before = _load_state()
        handler = HANDLERS.get(name)
        try:
            if handler is None:
                ok, payload = False, {"ok": False, "error": f"unknown tool {name}"}
            else:
                ok, payload = handler(args if isinstance(args, dict) else {})
        except Exception as e:  # noqa: BLE001
            ok, payload = False, {"ok": False, "error": f"{type(e).__name__}: {e}"}
        state_after = _load_state()
        _log(name, args if isinstance(args, dict) else {}, bool(ok), str(payload.get("error") or payload.get("detail") or ""), state_after)
        _reply({"jsonrpc": "2.0", "id": rid, "result": {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "isError": not ok,
        }})
        return True
    if rid is not None:
        _reply({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"unknown method {method}"}})
    return True


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not _handle(msg):
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
