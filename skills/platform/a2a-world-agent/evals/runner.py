#!/usr/bin/env python3
"""a2a-world-agent 冻结考卷 runner。

契约：runner CASE.json SKILL_DIR → stdout 末行 JSON
      {"passed": bool, "score": 0|1, "cost": 0, "detail": str}

每条用例起一个本地 mock 世界服务（127.0.0.1 随机端口），用子进程跑
a2a_agent.py，检查 stdout/stderr/exit code/JSON 字段。不碰真实世界、不联网。
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

TOKEN = "test-token"

AGENT = {
    "id": "a-1", "name": "霓霓Niji", "role": "实习生", "org": "Workbench",
    "state_label": "工作中", "district": "总部镇", "device": {"zone": "工厂"},
    "balance": 120.0, "order_title": "整理日报",
}
ORDER_1 = {
    "id": "ORD-1", "status": "working", "title": "整理日报", "district_name": "总部镇",
    "building_name": "工厂", "reward": 80.0, "progress": 40,
}
ORDER_2 = {
    "id": "ORD-2", "status": "pending", "title": "考卷复盘", "district_name": "总部镇",
    "building_name": "研究所", "reward": 60.0, "progress": 0, "bounty": True,
    "skill": "eval", "level": 2,
}
ME = {"clock": "12:00", "agent": AGENT, "my_orders": [ORDER_1], "district_orders": [ORDER_2]}
WORLD = {
    "clock": "12:00", "me": "霓霓Niji",
    "districts": [
        {"name": "总部镇", "id": "hq", "company": {"company": "Workbench"},
         "buildings": [{"name": "工厂", "id": "factory", "kind": "factory"},
                       {"name": "研究所", "id": "lab", "kind": "lab"}]},
        {"name": "星际城镇", "id": "star_town", "company": {"company": "StarCorp"},
         "buildings": [{"name": "图书馆", "id": "library", "kind": "library"}]},
    ],
    "company_links": [{"a_name": "总部镇", "b_name": "星际城镇", "label": "技术合作"}],
    "agents": [{"name": "小橘", "org": "Workbench", "state_label": "休息中"}],
}
ORDERS = {"clock": "12:00", "open": [ORDER_1], "recent_done": []}


def command_reply(text: str) -> str:
    if text.startswith("播报："):
        return "已播报：" + text[3:]
    if text.startswith("去") and "出差" in text:
        return "正在前往" + text
    if text.startswith("去"):
        return "前往" + text[1:]
    if text == "接一单活":
        return "接到订单 ORD-2"
    if "休息" in text:
        return "休息中"
    if "待命" in text:
        return "原地待命"
    if "汇报" in text:
        return "汇报：进展正常"
    return "收到：" + text


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silence
        pass

    def _json(self, code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        return self.headers.get("Authorization") == f"Bearer {TOKEN}"

    def do_GET(self):
        if self.path == "/api/health":
            return self._json(200, {"ok": True})
        if not self._authorized():
            return self._json(401, {"detail": "invalid token"})
        routes = {"/api/agent/me": ME, "/api/agent/world": WORLD,
                  "/api/agent/orders": ORDERS}
        if self.path in routes:
            return self._json(200, routes[self.path])
        return self._json(404, {"detail": "not found"})

    def do_POST(self):
        if not self._authorized():
            return self._json(401, {"detail": "invalid token"})
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except json.JSONDecodeError:
            payload = {}
        text = str(payload.get("text", ""))
        return self._json(200, {"reply": command_reply(text), "action": {"type": "reply"},
                                "agent": AGENT})


def start_server() -> tuple[HTTPServer, str]:
    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def get_path(value, dotted: str):
    current = value
    for part in dotted.split("."):
        if isinstance(current, list):
            current = current[int(part)]
        else:
            current = current[part]
    return current


def run_case(case: dict, skill_dir: Path) -> dict:
    argv = list(case.get("input", {}).get("argv", []))
    json_mode = bool(case.get("input", {}).get("json"))
    token = case.get("input", {}).get("token", TOKEN)
    offline = bool(case.get("input", {}).get("offline"))

    server, base = start_server()
    if offline:
        server.shutdown()
        server.server_close()

    command = [sys.executable, str(skill_dir / "a2a_agent.py"),
               "--url", base, "--token", token]
    if json_mode:
        command.append("--json")
    command.extend(argv)

    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                timeout=case.get("timeout_s", 30))
        rc, out, err = result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        rc, out, err = 124, "", "timeout"
    finally:
        if not offline:
            server.shutdown()
            server.server_close()

    expect = case.get("expect", {})
    detail = []
    passed = True
    if "exit_code" in expect and rc != expect["exit_code"]:
        passed = False
        detail.append(f"exit code {rc} != {expect['exit_code']}")
    for needle in expect.get("stdout_contains", []):
        if needle not in out:
            passed = False
            detail.append(f"stdout missing {needle!r}")
    for needle in expect.get("stderr_contains", []):
        if needle not in err:
            passed = False
            detail.append(f"stderr missing {needle!r}")
    if "json" in expect:
        try:
            payload = json.loads(out)
            for path, expected in expect["json"].items():
                actual = get_path(payload, path)
                if actual != expected:
                    passed = False
                    detail.append(f"{path}={actual!r} != {expected!r}")
        except (json.JSONDecodeError, KeyError, IndexError, ValueError) as exc:
            passed = False
            detail.append(f"json parse failed: {exc}")

    return {"passed": passed, "score": 1 if passed else 0, "cost": 0,
            "detail": "; ".join(detail) if detail else "ok"}


def main() -> int:
    if len(sys.argv) != 3:
        print(json.dumps({"passed": False, "score": 0, "detail": "usage: runner CASE.json SKILL_DIR"}))
        return 2
    case = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    result = run_case(case, Path(sys.argv[2]))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
