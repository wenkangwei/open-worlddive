#!/usr/bin/env python3
"""Serve one of the live2d-agent static packs over local HTTP."""
from __future__ import annotations

import argparse
import http.server
import os
import socketserver
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKS = {
    "mark-agent-demo": ROOT / "packs" / "mark-agent-demo",
    "pseudo-live2d-character": ROOT / "packs" / "pseudo-live2d-character",
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve a live2d-agent pack")
    parser.add_argument("pack", nargs="?", default="mark-agent-demo", choices=sorted(PACKS))
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--bind", default="127.0.0.1")
    args = parser.parse_args()

    directory = PACKS[args.pack]
    if not directory.is_dir():
        print(f"pack not found: {directory}")
        return 2

    os.chdir(directory)
    handler = http.server.SimpleHTTPRequestHandler
    with socketserver.TCPServer((args.bind, args.port), handler) as httpd:
        print(f"Serving {args.pack} at http://{args.bind}:{args.port}/index.html")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
