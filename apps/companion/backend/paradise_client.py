#!/usr/bin/env python3
"""Minimal Paradise server client for Niji Phone P0.

Talks to an already-running Paradise server:
  POST {PARADISE_BASE_URL}/v1/agent/chat/completions

Env:
  PARADISE_BASE_URL   default http://127.0.0.1:8000
  PARADISE_API_KEY    required by the server (X-API-Key)
  PARADISE_MODEL      default qwen2.5:7b-instruct
  PARADISE_CONV_ID    default niji-p0

The Android app will port this request shape. This file is only a smoke client.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def chat(messages: list[dict], conv_id: str, model: str | None = None) -> dict:
    base = os.environ.get("PARADISE_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    key = os.environ.get("PARADISE_API_KEY")
    if not key:
        raise SystemExit("PARADISE_API_KEY is required")
    model = model or os.environ.get("PARADISE_MODEL", "qwen2.5:7b-instruct")
    payload = json.dumps({"model": model, "stream": False, "messages": messages}).encode()
    req = urllib.request.Request(
        f"{base}/v1/agent/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "X-API-Key": key,
            "X-Conversation-Id": conv_id,
        },
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        raise SystemExit(f"HTTP {e.code}: {body}") from None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("prompt")
    ap.add_argument("--conv-id", default=os.environ.get("PARADISE_CONV_ID", "niji-p0"))
    ap.add_argument("--model", default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    data = chat([{"role": "user", "content": args.prompt}], args.conv_id, args.model)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        try:
            print(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError):
            print(json.dumps(data, ensure_ascii=False, indent=2))
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
