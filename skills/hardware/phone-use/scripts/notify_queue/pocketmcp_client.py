#!/usr/bin/env python3
"""读手机 PocketMCP 通知（stdlib HTTP JSON-RPC；绕过 http_proxy）。

URL 候选：POCKETMCP_URL（逗号分隔）→ MagicDNS/Tailscale → 常见 LAN IP。
Key：POCKETMCP_KEY 或 <repo>/.agent/pocketmcp.key。
"""
from __future__ import annotations

import json
import os
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

SKILL_DIR = Path(__file__).resolve().parents[2]
REPO = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import device_lock  # noqa: E402 — 手机全局锁（跨进程互斥）
KEY_FILE = REPO / ".agent/pocketmcp.key"
DEFAULT_URLS = [
    "http://niji-phone:8080/mcp",
    "http://100.64.0.2:8080/mcp",
    "http://100.64.0.1:8080/mcp",
    "http://mar-lx3a:8080/mcp",
    "http://192.168.1.10:8080/mcp",
    "http://192.168.1.20:8080/mcp",
]
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_ACTIVE: list[str | None] = [None]
_SEQ = [0]


def _urls() -> list[str]:
    env = os.environ.get("POCKETMCP_URL", "")
    urls = [u.strip() for u in env.split(",") if u.strip()]
    if _ACTIVE[0] and _ACTIVE[0] not in urls:
        urls.append(_ACTIVE[0])
    for u in DEFAULT_URLS:
        if u not in urls:
            urls.append(u)
    return urls


def api_key() -> str:
    k = os.environ.get("POCKETMCP_KEY", "")
    if not k and KEY_FILE.exists():
        k = KEY_FILE.read_text(encoding="utf-8").strip()
    if not k:
        raise RuntimeError("PocketMCP key 缺失：设 POCKETMCP_KEY 或写 .agent/pocketmcp.key")
    return k


def _probe(url: str, timeout: float = 1.2) -> bool:
    try:
        u = urlparse(url)
        with socket.create_connection((u.hostname or "", u.port or 80), timeout=timeout):
            return True
    except OSError:
        return False


def rpc(method: str, params: dict | None = None, timeout: float = 6) -> dict:
    """所有通知队列的 PocketMCP 调用都走手机全局锁；默认不等（被占用就跳过本轮）。"""
    try:
        wait = float(os.environ.get("PHONE_LOCK_TIMEOUT", "0"))
    except ValueError:
        wait = 0.0
    with device_lock.lock(owner="notify-queue", timeout=wait):
        return _rpc_unlocked(method, params, timeout)


def _rpc_unlocked(method: str, params: dict | None = None, timeout: float = 6) -> dict:
    key = api_key()
    _SEQ[0] += 1
    payload = json.dumps({
        "jsonrpc": "2.0", "id": _SEQ[0], "method": method, "params": params or {},
    }, ensure_ascii=False).encode("utf-8")
    last_exc: Exception | None = None
    failed_probes: list[str] = []
    for url in _urls():
        if url != _ACTIVE[0] and not _probe(url):
            failed_probes.append(url)
            last_exc = RuntimeError(f"probe failed: {', '.join(failed_probes)}")
            continue
        req = urllib.request.Request(
            url, data=payload, method="POST",
            headers={"Content-Type": "application/json", "X-API-Key": key},
        )
        try:
            with _OPENER.open(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if "error" in data:
                last_exc = RuntimeError(str(data["error"]))
                continue
            _ACTIVE[0] = url
            return data
        except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError) as exc:
            last_exc = exc
            _ACTIVE[0] = None
            continue
    raise RuntimeError(f"手机 PocketMCP 不可达（{last_exc}）")


def _parse_tool_text(result: dict) -> dict | list:
    """MCP tools/call result → 文本内容里的 JSON（PocketMCP 工具返回 content[].text=JSON）。"""
    blocks = ((result.get("result") or {}).get("content")) or []
    texts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
    for text in texts:
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            continue
    raise RuntimeError(f"通知工具返回无法解析: {str(texts)[:200]}")


def fetch_notifications(limit: int = 100) -> list[dict]:
    """调 notifications(action=list) 取手机通知历史（含 posted/removed 记录）。"""
    limit = max(1, min(int(limit), 100))
    result = rpc("tools/call", {"name": "notifications",
                                "arguments": {"action": "list", "limit": limit}})
    payload = _parse_tool_text(result)
    items = payload.get("notifications") if isinstance(payload, dict) else payload
    out: list[dict] = []
    for item in items or []:
        if isinstance(item, str):
            try:
                item = json.loads(item)
            except ValueError:
                continue
        if isinstance(item, dict):
            out.append(item)
    return out


def phone_home(timeout: float = 8) -> bool:
    """让手机回到桌面（微信退后台，后续新消息才能正常产生系统通知）。"""
    try:
        rpc("tools/call", {"name": "global_action", "arguments": {"action": "home"}}, timeout=timeout)
        return True
    except Exception:
        return False


def set_bubble_expression(expression: str, timeout: float = 8) -> bool:
    """设置 Niji 手机气泡表情（default/happy/thinking/surprised/sleepy/wink/pout）。"""
    try:
        rpc("tools/call", {"name": "bubble_expression", "arguments": {"expression": expression}},
            timeout=timeout)
        return True
    except Exception:
        return False


def bubble_reply(text: str, timeout: float = 8, source: str = "queue") -> bool:
    """把一条消息写入手机 App 的 Niji ChatHub。
    source=queue 仅状态日志；source=proactive/agent 会触发交互模式角色主动出现并朗读。
    """
    text = (text or "").strip()
    if not text:
        return False
    try:
        rpc("tools/call", {"name": "bubble_chat",
                           "arguments": {"action": "reply", "text": text[:400], "source": source}},
            timeout=timeout)
        return True
    except Exception:
        return False
