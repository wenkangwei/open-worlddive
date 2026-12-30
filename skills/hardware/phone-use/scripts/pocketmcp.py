#!/usr/bin/env python3
"""Minimal PocketMCP client (JSON-RPC over HTTP, stdlib only).

URL: --url / POCKETMCP_URL / default http://100.64.0.1:8080/mcp
Key: --key / POCKETMCP_KEY / <repo>/.agent/pocketmcp.key

Usage:
  python3 scripts/pocketmcp.py health
  python3 scripts/pocketmcp.py tools
  python3 scripts/pocketmcp.py call accessibility_control --args '{"action":"status"}'
  python3 scripts/pocketmcp.py call screen_state --json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
REPO = SKILL_DIR.parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import device_lock  # noqa: E402 — 手机全局锁（跨进程互斥）
DEFAULT_URL = os.environ.get("POCKETMCP_URL", "http://niji-phone:8080/mcp")
_FALLBACK_URLS = [
    "http://niji-phone:8080/mcp",
    "http://100.64.0.2:8080/mcp",
    "http://mar-lx3a:8080/mcp",
    "http://100.64.0.1:8080/mcp",
    "http://192.168.1.10:8080/mcp",
    "http://192.168.1.20:8080/mcp",
]
KEY_FILE = REPO / ".agent" / "pocketmcp.key"

# PocketMCP runs on the phone/tailnet: bypass env http_proxy.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_seq = [0]


def _key(args) -> str:
    if args.key:
        return args.key
    if os.environ.get("POCKETMCP_KEY"):
        return os.environ["POCKETMCP_KEY"]
    if KEY_FILE.exists():
        return KEY_FILE.read_text(encoding="utf-8").strip()
    raise SystemExit("missing API key: pass --key, set POCKETMCP_KEY, or write .agent/pocketmcp.key")


def _post(url: str, key: str, payload: dict, timeout: float = 15) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json", "X-API-Key": key})
    with _OPENER.open(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _rpc(url: str, key: str, method: str, params: dict | None = None,
         timeout: float = 15) -> dict:
    _seq[0] += 1
    return _post(url, key, {"jsonrpc": "2.0", "id": _seq[0],
                            "method": method, "params": params or {}}, timeout)


def _health(url: str) -> dict:
    base = url.rsplit("/mcp", 1)[0]
    with _OPENER.open(base + "/health", timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--key", default="")
    ap.add_argument("--json", action="store_true", help="raw JSON output")
    sub = ap.add_subparsers(dest="command", required=True)

    sub.add_parser("health")
    sub.add_parser("tools")

    p_call = sub.add_parser("call")
    p_call.add_argument("name")
    p_call.add_argument("--args", default="{}", help="JSON object")
    p_call.add_argument("--timeout", type=float, default=30)

    args = ap.parse_args()
    url = args.url
    expanded = [url]
    if url == DEFAULT_URL:
        env_urls = [u.strip() for u in os.environ.get("POCKETMCP_URL", "").split(",") if u.strip()]
        for u in env_urls + _FALLBACK_URLS:
            if u and u not in expanded:
                expanded.append(u)

    def _try(fn):
        last_exc = None
        for cand in expanded:
            try:
                return fn(cand)
            except urllib.error.HTTPError:
                raise
            except urllib.error.URLError as exc:
                last_exc = exc
                continue
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("no candidate urls")

    try:
        if args.command == "health":
            print(json.dumps(_try(_health), ensure_ascii=False))
            return 0
        key = _key(args)
        if args.command == "tools":
            result = _try(lambda u: _rpc(u, key, "tools/list"))
            tools = result.get("result", {}).get("tools", [])
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                for tool in tools:
                    print(f"- {tool['name']}: {tool.get('description', '')[:100]}")
                print(f"\n{len(tools)} tools")
            return 0
        if args.command == "call":
            try:
                payload = json.loads(args.args)
            except json.JSONDecodeError as exc:
                print(f"error: --args must be JSON: {exc}", file=sys.stderr)
                return 2
            with device_lock.lock(owner=os.environ.get("PHONE_LOCK_OWNER") or "pocketmcp-cli"):
                result = _try(lambda u: _rpc(u, key, "tools/call",
                              {"name": args.name, "arguments": payload}, args.timeout))
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                for item in result.get("result", {}).get("content", []):
                    if item.get("type") == "text":
                        print(item.get("text", ""))
                    else:
                        print(json.dumps(item, ensure_ascii=False))
            return 0 if "error" not in result else 1
    except device_lock.DeviceBusy as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    except urllib.error.HTTPError as exc:
        print(f"HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:300]}", file=sys.stderr)
        return 1
    except urllib.error.URLError as exc:
        print(f"connection failed: {exc.reason}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
