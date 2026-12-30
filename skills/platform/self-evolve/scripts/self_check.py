#!/usr/bin/env python3
"""manifest.check 入口：四脚本冒烟自检 + distill LLM 精炼（本地 mock）。"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import distill  # noqa: E402


class _MockLLM(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        body = json.dumps({"choices": [{"message": {
            "content": '[{"index":0,"if":"IF-LLM","then":"THEN-LLM"}]'}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def check_llm_refine() -> bool:
    server = HTTPServer(("127.0.0.1", 0), _MockLLM)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        candidates = [{"skill": "demo", "kind": "success-pattern", "if": "old-if",
                       "then": "old-then", "support": 2, "confidence": 0.9,
                       "tags": [], "samples": ["样本"]}]
        refined, info = distill.refine_with_llm(candidates, base, "test-key", "mock", timeout=5)
        return (info.get("ok") is True and refined[0]["if"] == "IF-LLM"
                and refined[0]["then"] == "THEN-LLM" and refined[0].get("llm_refined"))
    except Exception as exc:  # noqa: BLE001
        print(f"distill.llm: FAIL（{exc}）")
        return False
    finally:
        server.shutdown()
        server.server_close()


def main() -> int:
    rc = 0
    for m in ("collect", "distill", "evaluate", "merge"):
        try:
            r = subprocess.run([sys.executable, str(HERE / f"{m}.py"), "--help"],
                               capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as e:
            print(f"{m}: FAIL（{e}）")
            rc = 1
            continue
        ok = r.returncode == 0
        rc |= 0 if ok else 1
        print(f"{m}: {'ok' if ok else 'FAIL'}")

    llm_ok = check_llm_refine()
    print(f"distill.llm: {'ok' if llm_ok else 'FAIL'}")
    rc |= 0 if llm_ok else 1
    print("self-evolve self-check: " + ("PASS" if rc == 0 else "FAIL"))
    return rc


if __name__ == "__main__":
    sys.exit(main())
