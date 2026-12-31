"""现实世界桥接：真实 TCS（只读）、知识库、飞书 webhook、Tailscale 网络信息。"""
from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.request
from pathlib import Path


# ---------------------------------------------------------------- TCS 只读桥
class TcsBridge:
    """以只读方式打开 TCS 的 SQLite，把真实任务/节点同步进世界。

    不写库、不调写接口，真人对 TCS 的操作是唯一权威来源。
    """

    CANDIDATES = [
        "team-collaboration-system/server/data/app.db",
        "team-collaboration-system/server/data-local/app.db",
    ]

    def __init__(self, root: Path, interval: float = 3.0):
        env = os.environ.get("A2A_TCS_DB")
        if env:
            self.db_path = Path(env)
        else:
            self.db_path = None
            for rel in self.CANDIDATES:
                p = root.parent / rel
                if p.exists():
                    self.db_path = p
                    break
        self.interval = interval
        self.available = False
        self.error: str | None = None
        self.last_poll = -1e9
        self.settled: set[int] = set()
        self.seen_running: set[str] = set()
        self.running: list[dict] = []
        self.users: dict[str, str] = {}
        self.done_events: list[dict] = []
        self.node_count = 0

    def _connect(self):
        uri = f"file:{self.db_path}?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=1.0)
        con.row_factory = sqlite3.Row
        return con

    def poll(self, force: bool = False) -> bool:
        """返回本次是否产生了新的 done 事件。"""
        now = time.monotonic()
        if not force and now - self.last_poll < self.interval:
            return False
        self.last_poll = now
        if self.db_path is None or not self.db_path.exists():
            self.available = False
            self.error = "未找到 TCS 数据库（可用 A2A_TCS_DB 指定）"
            return False
        try:
            con = self._connect()
            cur = con.cursor()
            self.users = {r["username"]: (r["display_name"] or r["username"])
                          for r in cur.execute("select username, display_name from user")}
            tasks = list(cur.execute(
                "select id, public_id, title, status from task where status != 'archived' "
                "order by id desc limit 20"))
            task_ids = [t["id"] for t in tasks]
            nodes: list[sqlite3.Row] = []
            if task_ids:
                q = ",".join("?" for _ in task_ids)
                nodes = list(cur.execute(
                    f"select id, task_id, name, type, assignee_username, status, pct "
                    f"from node_instance where task_id in ({q}) order by id", task_ids))
            con.close()

            by_task: dict[int, list] = {}
            new_done = False
            for n in nodes:
                by_task.setdefault(n["task_id"], []).append(n)
                if n["status"] == "done" and n["id"] not in self.settled:
                    self.settled.add(n["id"])
                    task = next(t for t in tasks if t["id"] == n["task_id"])
                    self.done_events.append({
                        "node_id": n["id"],
                        "public_id": task["public_id"],
                        "task_title": task["title"],
                        "node": n["name"],
                        "assignee": n["assignee_username"] or "",
                        "display": self.users.get(n["assignee_username"] or "", n["assignee_username"] or "未指派"),
                    })
                    new_done = True

            running = []
            for t in tasks:
                tnodes = by_task.get(t["id"], [])
                running.append({
                    "public_id": t["public_id"],
                    "title": t["title"],
                    "status": t["status"],
                    "nodes": [{
                        "name": n["name"],
                        "assignee": n["assignee_username"] or "",
                        "display": self.users.get(n["assignee_username"] or "", n["assignee_username"] or "未指派"),
                        "status": n["status"],
                        "pct": n["pct"],
                    } for n in tnodes],
                })
            self.running = running
            self.node_count = len(nodes)
            self.available = True
            self.error = None
            return new_done
        except Exception as exc:  # 只读桥失败不影响世界运行
            self.available = False
            self.error = f"{type(exc).__name__}: {exc}"
            return False

    def status(self) -> dict:
        return {
            "mode": "readonly-live" if self.available else "simulated",
            "db": str(self.db_path) if self.db_path else None,
            "available": self.available,
            "tasks": len(self.running),
            "nodes": self.node_count,
            "error": self.error,
        }


# ---------------------------------------------------------------- 知识库
_FALLBACK_KB = [
    ("Open Worlddive 世界协议", "世界内的组织、建筑、货币与传送门约定；agent 通过 token 结算任务。", "世界"),
    ("TCS 节点作业规范", "接单 → 读 skill → 执行 → 结构化提交；世界里的图书馆承担知识检索。", "世界"),
    ("Token 经济说明", "任务奖励从金库发放，知识检索与技能租用向金库付费，平台抽 2%。", "世界"),
    ("飞书网关手册", "世界事件可手动推送到飞书群；通话自动生成转写纪要。", "世界"),
]


def _md_title(text: str, fallback: str) -> str:
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("# "):
            return s[2:].strip()
    return fallback


def _md_summary(text: str) -> str:
    body = re.sub(r"```.*?```", " ", text, flags=re.S)
    body = re.sub(r"^#{1,6}\s.*$", " ", body, flags=re.M)
    body = re.sub(r"[*_>`#|-]+", " ", body)
    body = re.sub(r"\s+", " ", body).strip()
    return body[:118] + ("…" if len(body) > 118 else "")


class KnowledgeBase:
    def __init__(self, docs_dir: Path, skills_dir: Path):
        self.entries: list[dict] = []
        self._load(docs_dir, "TCS docs", recursive=False, limit=18)
        self._load(skills_dir, "TCS skills", recursive=True, limit=20)
        if len(self.entries) < 4:
            for i, (title, summary, source) in enumerate(_FALLBACK_KB):
                self.entries.append({
                    "id": f"kb-{len(self.entries)}", "title": title,
                    "summary": summary, "source": source,
                    "content": f"# {title}\n\n{summary}",
                })

    def _load(self, base: Path, source: str, recursive: bool, limit: int) -> None:
        if not base.exists():
            return
        files = sorted(base.rglob("*.md") if recursive else base.glob("*.md"))
        count = 0
        for f in files:
            if count >= limit or len(self.entries) >= 34:
                break
            if f.name.startswith(".") or f.name == "index.md":
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if len(text.strip()) < 120:
                continue
            title = _md_title(text, f.stem)
            if any(e["title"] == title for e in self.entries):
                continue
            self.entries.append({
                "id": f"kb-{len(self.entries)}",
                "title": title,
                "summary": _md_summary(text),
                "source": source,
                "content": text[:6000],
            })
            count += 1

    def pick(self, rng) -> dict:
        return rng.choice(self.entries)

    def get(self, kb_id: str) -> dict | None:
        for e in self.entries:
            if e["id"] == kb_id:
                return e
        return None

    def list(self) -> list[dict]:
        return [{k: e[k] for k in ("id", "title", "summary", "source")} for e in self.entries]


# ---------------------------------------------------------------- 飞书
class FeishuBridge:
    """可选的真实飞书群机器人推送。默认关闭，需要手动填 webhook 并开启。"""

    def __init__(self):
        self.url = os.environ.get("A2A_FEISHU_WEBHOOK", "")
        self.enabled = os.environ.get("A2A_FEISHU_AUTO", "0") == "1" and bool(self.url)
        self.sent = 0
        self.last_error = ""
        self._lock = threading.Lock()

    def configure(self, url: str | None, enabled: bool | None) -> None:
        if url is not None:
            self.url = url.strip()
        if enabled is not None:
            self.enabled = bool(enabled)
        if not self.url:
            self.enabled = False

    def status(self) -> dict:
        return {"enabled": self.enabled, "configured": bool(self.url), "sent": self.sent, "error": self.last_error}

    def push_async(self, text: str) -> None:
        if not self.enabled or not self.url:
            return
        threading.Thread(target=self._push, args=(text,), daemon=True).start()

    def _push(self, text: str) -> None:
        payload = json.dumps({"msg_type": "text", "content": {"text": text}}).encode()
        req = urllib.request.Request(self.url, data=payload, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=4) as resp:
                resp.read()
            with self._lock:
                self.sent += 1
                self.last_error = ""
        except Exception as exc:
            with self._lock:
                self.last_error = f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------- 网络信息
def _lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def _tailscale() -> dict | None:
    try:
        out = subprocess.run(["tailscale", "status", "--json"], capture_output=True,
                             text=True, timeout=3)
        if out.returncode != 0:
            return None
        data = json.loads(out.stdout)
        self_info = data.get("Self") or {}
        peers = []
        for p in (data.get("Peer") or {}).values():
            peers.append({
                "name": p.get("HostName") or p.get("DNSName", "?").split(".")[0],
                "ips": p.get("TailscaleIPs") or [],
                "online": bool(p.get("Online")),
            })
        return {"self": self_info, "peers": peers}
    except Exception:
        return None


class NetworkProbe:
    def __init__(self, port: int):
        self.port = port
        self._cache: dict | None = None
        self._at = -1e9

    def info(self) -> dict:
        now = time.monotonic()
        if self._cache is not None and now - self._at < 30:
            return self._cache
        lan = _lan_ip()
        ts = _tailscale()
        self_ip = None
        host = socket.gethostname()
        nodes: list[dict] = []
        edges: list[dict] = []
        if ts:
            self_info = ts["self"]
            ips = self_info.get("TailscaleIPs") or []
            self_ip = ips[0] if ips else None
            host = self_info.get("HostName") or host
            real_peers = [p for p in ts["peers"] if p["ips"]]
            nodes.append({"id": "self", "label": "A2A 总部", "sub": host,
                          "ip": self_ip or lan, "kind": "self", "online": True})
            for i, p in enumerate(real_peers[:5]):
                nid = f"peer{i}"
                nodes.append({"id": nid, "label": p["name"], "sub": "Tailscale 真实节点",
                              "ip": p["ips"][0], "kind": "real", "online": p["online"]})
                edges.append({"from": "self", "to": nid, "label": "tailscale", "kind": "real"})
        else:
            nodes.append({"id": "self", "label": "A2A 总部", "sub": host,
                          "ip": lan, "kind": "self", "online": True})
        nodes.append({"id": "ally", "label": "AllyCorp", "sub": "友商镇 · 地图拼图",
                      "ip": "100.64.21.8", "kind": "demo", "online": True})
        nodes.append({"id": "beta", "label": "BetaLabs", "sub": "研究所 · 地图拼图",
                      "ip": "100.64.21.9", "kind": "demo", "online": True})
        edges.append({"from": "self", "to": "ally", "label": "拼图链路", "kind": "planned"})
        edges.append({"from": "ally", "to": "beta", "label": "拼图链路", "kind": "planned"})
        self._cache = {
            "nodes": nodes, "edges": edges,
            "urls": {
                "lan": f"http://{lan}:{self.port}",
                "tailscale": f"http://{self_ip}:{self.port}" if self_ip else None,
            },
            "tailscale": bool(ts),
            "peer_count": sum(1 for n in nodes if n["kind"] == "real"),
        }
        self._at = now
        return self._cache
