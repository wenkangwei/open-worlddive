#!/usr/bin/env python3
"""Minimal MCP stdio bridge to a PocketMCP server running on the phone.

Claude Code (or any MCP client) can launch this as a stdio MCP server;
it forwards tools/list and tools/call to the phone over HTTP.

Config (no secrets committed):
  POCKETMCP_URL   default http://mar-lx3a:8080/mcp (MagicDNS/Tailscale)
  POCKETMCP_KEY   optional; otherwise read from <repo>/.agent/pocketmcp.key

Stdio protocol: newline-delimited JSON-RPC 2.0 (MCP stdio transport).
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import device_lock  # noqa: E402 — 手机全局锁（跨进程互斥）
DEFAULT_URL = os.environ.get("POCKETMCP_URL", "http://mar-lx3a:8080/mcp")
# 候选：env（逗号分隔）→ Tailscale MagicDNS/IP → 常见 LAN IP（手机 LAN DHCP 会变）
_CANDIDATES = [u.strip().rstrip("/") for u in DEFAULT_URL.split(",") if u.strip()]
for _u in ("http://niji-phone:8080/mcp", "http://100.64.0.2:8080/mcp", "http://mar-lx3a:8080/mcp", "http://100.64.0.1:8080/mcp",
           "http://192.168.1.10:8080/mcp", "http://192.168.1.20:8080/mcp",
           os.environ.get("POCKETMCP_LAN_URL", "").rstrip("/")):
    if _u and _u not in _CANDIDATES:
        _CANDIDATES.append(_u)
_ACTIVE: str | None = None
import socket
from urllib.parse import urlparse as _urlparse


def _probe(url: str, timeout: float = 1.5) -> bool:
    """快速 TCP 探测：避免 Tailscale 半死时每个死地址等满 60s read timeout。"""
    try:
        u = _urlparse(url)
        host = u.hostname or ""
        port = u.port or (443 if u.scheme == "https" else 80)
        if not host:
            return False
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False
KEY_FILE = REPO / ".agent" / "pocketmcp.key"
PROTOCOL = "2024-11-05"

# Phone is on LAN/tailnet: bypass env http_proxy.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def key() -> str:
    if os.environ.get("POCKETMCP_KEY"):
        return os.environ["POCKETMCP_KEY"]
    if KEY_FILE.exists():
        return KEY_FILE.read_text(encoding="utf-8").strip()
    raise RuntimeError("PocketMCP key missing: set POCKETMCP_KEY or write .agent/pocketmcp.key")


def rpc(method: str, params: dict | None = None, timeout: float = 60) -> dict:
    global _ACTIVE
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    candidates = ([_ACTIVE] if _ACTIVE else []) + [u for u in _CANDIDATES if u != _ACTIVE]
    last_exc: Exception | None = None
    for url in candidates:
        if url != _ACTIVE and not _probe(url):
            last_exc = RuntimeError(f"probe failed: {url}")
            continue
        request = urllib.request.Request(
            f"{url}/mcp" if not url.endswith("/mcp") else url,
            data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-API-Key": key()})
        try:
            with _OPENER.open(request, timeout=timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
            _ACTIVE = url  # sticky：记住当前可用地址
            return result
        except (urllib.error.HTTPError, urllib.error.URLError, OSError, RuntimeError) as exc:
            last_exc = exc
            if url == _ACTIVE:
                _ACTIVE = None
            continue
    raise RuntimeError(f"phone MCP unreachable: tried {_CANDIDATES} ({last_exc})")


_LOW_NODE_STREAK = 0


def _apply_phone_guard(message: dict, result: dict) -> dict:
    """screen_state 连续低节点数（相机/扫码/自绘页）时，在结果里追加早退提醒。"""
    global _LOW_NODE_STREAK
    params = message.get("params") or {}
    if message.get("method") != "tools/call" or params.get("name") != "screen_state":
        return result
    res = result.get("result") or {}
    content = res.get("content")
    if not isinstance(content, list):
        return result
    node_count = None
    for blk in content:
        if isinstance(blk, dict) and blk.get("type") == "text":
            try:
                d = json.loads(blk.get("text") or "{}")
                if isinstance(d, dict) and isinstance(d.get("node_count"), int):
                    node_count = d["node_count"]
                    break
            except (ValueError, TypeError):
                continue
    if node_count is None:
        return result
    if node_count < 5:
        _LOW_NODE_STREAK += 1
        if _LOW_NODE_STREAK >= 2:
            content.append({"type": "text", "text": (
                f"[phone-guard] screen_state node_count={node_count}（连续 {_LOW_NODE_STREAK} 次偏低，"
                "疑似相机/扫码/自绘页面）。不要继续盲点：按 SOP 最多 back/home 一次，仍无可用元素"
                "就立即返回 status=needs_user 或 skipped 并说明原因。")})
            res["content"] = content
            result["result"] = res
    else:
        _LOW_NODE_STREAK = 0
    return result


def reply(message: dict) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(message: dict) -> bool:
    """Return False to terminate the loop."""
    method = message.get("method")
    request_id = message.get("id")
    is_notification = request_id is None

    if method == "initialize":
        params = message.get("params") or {}
        reply({"jsonrpc": "2.0", "id": request_id, "result": {
            "protocolVersion": params.get("protocolVersion") or PROTOCOL,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "pocketmcp-bridge", "version": "0.1.0"},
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

    if method in ("tools/list", "tools/call"):
        try:
            if method == "tools/call":
                name = (message.get("params") or {}).get("name") or "tool"
                owner = os.environ.get("PHONE_LOCK_OWNER") or f"mcp:{os.getpid()}:{name}"
                with device_lock.lock(owner=owner):
                    result = rpc(method, message.get("params") or {})
            else:
                result = rpc(method, message.get("params") or {})
        except (urllib.error.HTTPError, urllib.error.URLError, OSError, RuntimeError) as exc:
            if not is_notification:
                reply({"jsonrpc": "2.0", "id": request_id,
                       "error": {"code": -32603, "message": f"PocketMCP bridge: {exc}"}})
            return True
        if "error" in result and not is_notification:
            reply({"jsonrpc": "2.0", "id": request_id, "error": result["error"]})
        else:
            if method == "tools/call":
                result = _apply_phone_guard(message, result)
            reply({"jsonrpc": "2.0", "id": request_id, "result": result.get("result", {})})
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
