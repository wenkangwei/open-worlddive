"""SOP DAG 引擎：读 knowledge/sops/*.json，校验、建运行、执行可执行节点。

设计要点（ARCHITECTURE §6/§9/§10.5/§12）：
- SOP = 部门（业务线 DAG spec）；节点 = 岗位/工位（skill+action+toolbelt+验收）。
- 节点两种执行形态（按 station.kind 或自动探测）：
    script —— 技能包里存在 scripts/<action>.py 即视为可执行：subprocess 真跑
              （cwd=技能目录，args 支持 {workspace}/{date}/{run_id} 占位符）；
    agent  —— 无对应脚本（需 harness agent 上工）：置 agent_ready 停等，等真人/agent 领卡。
- 权威分离：本引擎只产生 sop_run/node_run 记账（.agent/data/runtime/sop.sqlite）与技能侧 trace，
  不写世界状态；世界要看，走 gateway 投影。
- 证据回流：script 节点执行完给技能的 evidence/traces/ 追加一行（含 sop_run 字段），
  self-evolve collect 会起草 EV——SOP 驱动的运行天然进闭环。
- 验收 v0：退出码 0 + stdout 非空；station.acceptance 文本留给 rubric/judge（后续接）。
- 线程模型：gateway 在 FastAPI 线程池复用本引擎；连接 check_same_thread=False，
  start/advance 整体持锁（防并发把同一节点跑两遍；子进程期间持锁是有意为之）。

CLI（仓库根目录）：
    PYTHONPATH=runtime/src python3 -m workbench.sop list
    PYTHONPATH=runtime/src python3 -m workbench.sop validate [--sop ID]
    PYTHONPATH=runtime/src python3 -m workbench.sop run <sop_id>        # 建运行并推进到停等点
    PYTHONPATH=runtime/src python3 -m workbench.sop show <run_id>
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from .paths import data_dir
from .registry import find_skill_dirs, load_manifest, skill_id

ROOT = Path(__file__).resolve().parents[3]
SOPS_DIR = ROOT / "knowledge" / "sops"
SKILLS_DIR = ROOT / "skills"
DB_PATH = data_dir(ROOT) / "runtime" / "sop.sqlite"

DDL = """
CREATE TABLE IF NOT EXISTS sop_run(
  id TEXT PRIMARY KEY, sop_id TEXT NOT NULL, started TEXT NOT NULL,
  finished TEXT, status TEXT NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS node_run(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, node_id TEXT NOT NULL,
  status TEXT NOT NULL, kind TEXT NOT NULL, attempt INTEGER DEFAULT 0,
  started TEXT, finished TEXT, exit_code INTEGER, log_tail TEXT, summary TEXT,
  assignee TEXT, approved_by TEXT, approved_at TEXT);
CREATE INDEX IF NOT EXISTS idx_node_run ON node_run(run_id);
"""

READY = "ready"              # 待执行（依赖已满足）
AGENT_READY = "agent_ready"  # 停等：需 agent/真人上工
AGENT_WORKING = "agent_working"  # 已领卡：agent/真人执行中
DONE, FAILED, PENDING = "done", "failed", "pending"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ------------------------------------------------ spec 加载与校验

def load_specs() -> dict[str, dict]:
    specs: dict[str, dict] = {}
    if SOPS_DIR.is_dir():
        for f in sorted(SOPS_DIR.glob("*.json")):
            try:
                spec = json.loads(f.read_text(encoding="utf-8"))
            except json.JSONDecodeError as e:
                print(f"[warn] {f.name} 解析失败：{e}")
                continue
            sid = spec.get("id") or f.stem
            specs[sid] = spec
    return specs


def validate_spec(spec: dict) -> list[str]:
    errs: list[str] = []
    for k in ("id", "name", "nodes"):
        if not spec.get(k):
            errs.append(f"缺必填字段 {k}")
    nodes = spec.get("nodes") or []
    ids = [n.get("id") for n in nodes]
    if len(ids) != len(set(ids)):
        errs.append("节点 id 重复")
    idset = set(ids)
    for n in nodes:
        st = n.get("station") or {}
        if not st.get("skill") or not st.get("action"):
            errs.append(f"节点 {n.get('id')} station 缺 skill/action")
        if not str(n.get("acceptance") or "").strip():
            errs.append(f"节点 {n.get('id')} 缺 acceptance（验收标准）")
        if st.get("skill") and resolve_skill_dir(str(st["skill"])) is None:
            errs.append(f"节点 {n.get('id')} 引用了不存在的技能 {st['skill']}")
        for d in n.get("deps") or []:
            if d not in idset:
                errs.append(f"节点 {n.get('id')} 依赖不存在的 {d}")
    # 环检测（Kahn）
    indeg = {i: 0 for i in ids}
    adj: dict[str, list[str]] = {i: [] for i in ids}
    for n in nodes:
        for d in n.get("deps") or []:
            adj[d].append(n["id"])
            indeg[n["id"]] += 1
    q = [i for i, d in indeg.items() if d == 0]
    seen = 0
    while q:
        cur = q.pop()
        seen += 1
        for nxt in adj[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                q.append(nxt)
    if nodes and seen != len(nodes):
        errs.append("DAG 有环")
    return errs


# ------------------------------------------------ 技能/动作解析

def resolve_skill_dir(skill_ref: str) -> Path | None:
    dirs = find_skill_dirs(SKILLS_DIR)
    for d in dirs:
        if d.name == skill_ref or skill_id(d, SKILLS_DIR) == skill_ref:
            return d
        mf, _ = load_manifest(d)
        if mf and mf.get("name") == skill_ref:
            return d
    return None


def node_kind(node: dict, skill_dir: Path) -> str:
    st = node.get("station") or {}
    if st.get("kind") in ("script", "agent"):
        return st["kind"]
    return "script" if (skill_dir / "scripts" / f"{st.get('action')}.py").exists() else "agent"


# ------------------------------------------------ 引擎

class SopEngine:
    def __init__(self, root: Path = ROOT):
        self.root = root
        # gateway 在 FastAPI 线程池里复用本引擎：连接允许跨线程；写路径用 self.lock 串行
        self.db = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=10)
        self.db.executescript(DDL)
        for col, ddl in (("assignee", "ALTER TABLE node_run ADD COLUMN assignee TEXT"),
                         ("approved_by", "ALTER TABLE node_run ADD COLUMN approved_by TEXT"),
                         ("approved_at", "ALTER TABLE node_run ADD COLUMN approved_at TEXT")):
            try:  # 旧库平滑升级：node_run 加列（幂等）
                self.db.execute(ddl)
            except sqlite3.OperationalError:
                pass
        self.db.commit()
        self.lock = threading.Lock()
        self.events: list[dict] = []  # 进程内事件环（gateway SSE 消费）

    def event(self, run_id: str, msg: str, node_id: str | None = None) -> None:
        self.events.append({"ts": now_iso(), "run_id": run_id, "node_id": node_id, "msg": msg})
        if len(self.events) > 200:
            del self.events[: len(self.events) - 200]

    # ---------- 运行生命周期

    def start(self, sop_id: str) -> tuple[str | None, str]:
        with self.lock:
            spec = load_specs().get(sop_id)
            if spec is None:
                return None, f"未找到 SOP {sop_id}"
            errs = validate_spec(spec)
            if errs:
                return None, "spec 非法：" + "；".join(errs)
            rid = f"SR-{datetime.now():%Y%m%d-%H%M%S}-{sop_id.replace('_', '-')[:24]}"
            self.db.execute("INSERT INTO sop_run(id, sop_id, started, status) VALUES(?,?,?,?)",
                            (rid, sop_id, now_iso(), "running"))
            for n in spec["nodes"]:
                skill_dir = resolve_skill_dir(n["station"]["skill"])
                self.db.execute(
                    "INSERT INTO node_run(run_id, node_id, status, kind) VALUES(?,?,?,?)",
                    (rid, n["id"], PENDING, node_kind(n, skill_dir) if skill_dir else "agent"))
            self.db.commit()
            self.event(rid, f"SOP {spec.get('name') or sop_id} 开工")
            self._refresh(rid, spec)
            return rid, ""

    def advance(self, rid: str) -> tuple[bool, str]:
        """执行 ready 的 script 节点，迭代到不动点（链式依赖一次推进到底）。"""
        with self.lock:
            spec = load_specs().get(self._sop_id(rid))
            if spec is None:
                return False, f"运行 {rid} 的 spec 已丢失"
            row = self.db.execute("SELECT status FROM sop_run WHERE id=?", (rid,)).fetchone()
            if row is None or row[0] != "running":
                return False, f"运行 {rid} 不存在或已结束"
            progressed = False
            while True:
                rows = self._node_rows(rid)
                batch = [n for n in spec["nodes"] if rows[n["id"]]["status"] == READY]
                if not batch:
                    break
                for n in batch:
                    ok, summary, exit_code = self._exec_node(rid, n)
                    progressed = True
                    self.db.execute(
                        "UPDATE node_run SET status=?, finished=?, exit_code=?, summary=? "
                        "WHERE run_id=? AND node_id=? AND status=?",
                        (DONE if ok else FAILED, now_iso(), exit_code, summary, rid, n["id"], READY))
                    self.event(rid, f"节点 {n['id']} {'完成' if ok else '失败'}：{summary}", n["id"])
                self._refresh(rid, spec)  # 失败节点不再 ready；链式解锁进下一轮 while
            self._refresh(rid, spec)
            self._settle(rid, spec)
            return progressed, ""

    # ---------- agent 节点：领卡 / 交付（悬赏协议）

    def claim(self, rid: str, nid: str, by: str) -> tuple[bool, str]:
        """agent/真人领卡：agent_ready → agent_working（记 assignee）。"""
        with self.lock:
            spec = load_specs().get(self._sop_id(rid))
            node = next((n for n in (spec or {}).get("nodes", []) if n["id"] == nid), None)
            if node is None:
                return False, f"运行 {rid} 无节点 {nid}"
            row = self.db.execute("SELECT status, assignee FROM node_run WHERE run_id=? AND node_id=?",
                                  (rid, nid)).fetchone()
            if row is None:
                return False, "节点记录不存在"
            if row[0] == AGENT_WORKING:
                return False, f"已被 {row[1] or '他人'} 领卡"
            if row[0] != AGENT_READY:
                return False, f"节点状态 {row[0]}，不可领卡（须 {AGENT_READY}）"
            self.db.execute("UPDATE node_run SET status=?, assignee=?, started=? "
                            "WHERE run_id=? AND node_id=?",
                            (AGENT_WORKING, by, now_iso(), rid, nid))
            self.db.execute("UPDATE sop_run SET status='running', finished=NULL WHERE id=? AND status='waiting_agent'",
                            (rid,))
            self.db.commit()
            self.event(rid, f"节点 {nid} 被 {by} 领卡（{node['station']['skill']}·{node['station']['action']}）", nid)
            return True, ""

    def retry(self, rid: str, nid: str, by: str = "") -> tuple[bool, str]:
        """重试失败节点：failed → ready/script 或 agent_ready/agent，运行复活。"""
        with self.lock:
            spec = load_specs().get(self._sop_id(rid))
            node = next((n for n in (spec or {}).get("nodes", []) if n["id"] == nid), None)
            if node is None:
                return False, f"运行 {rid} 无节点 {nid}"
            row = self.db.execute("SELECT status FROM node_run WHERE run_id=? AND node_id=?",
                                  (rid, nid)).fetchone()
            if row is None:
                return False, "节点记录不存在"
            if row[0] != FAILED:
                return False, f"节点状态 {row[0]}，只有失败节点可重试"
            skill_dir = resolve_skill_dir(node["station"]["skill"])
            kind = node_kind(node, skill_dir) if skill_dir else "agent"
            self.db.execute("UPDATE node_run SET status=?, finished=NULL, summary=NULL, "
                            "approved_by=NULL, approved_at=NULL WHERE run_id=? AND node_id=?",
                            (READY if kind == "script" else AGENT_READY, rid, nid))
            self.db.execute("UPDATE sop_run SET status='running', finished=NULL, note=? WHERE id=?",
                            (f"节点 {nid} 由 {by or '手动'} 重试", rid))
            self.db.commit()
            self.event(rid, f"节点 {nid} 由 {by or '手动'} 重试", nid)
            return True, ""

    # ---------- 对外审批门：饲主通过 / 驳回

    def approve(self, rid: str, nid: str, by: str = "饲主") -> tuple[bool, str]:
        """饲主批准对外审批节点：记录批准人，仍待执行方（agent/本尊）完成节点。"""
        with self.lock:
            spec = load_specs().get(self._sop_id(rid))
            node = next((n for n in (spec or {}).get("nodes", []) if n["id"] == nid), None)
            if node is None:
                return False, f"运行 {rid} 无节点 {nid}"
            if not node.get("approval"):
                return False, f"节点 {nid} 不是对外审批节点"
            row = self.db.execute("SELECT status, approved_by FROM node_run WHERE run_id=? AND node_id=?",
                                  (rid, nid)).fetchone()
            if row is None:
                return False, "节点记录不存在"
            if row[0] == DONE:
                return False, "节点已完成，无需再批准"
            if row[0] not in (AGENT_READY, AGENT_WORKING):
                return False, f"节点状态 {row[0]}，当前不可审批"
            if row[1]:
                return True, ""  # 幂等：已批准过
            who = (by or "饲主").strip()[:40] or "饲主"
            self.db.execute("UPDATE node_run SET approved_by=?, approved_at=? WHERE run_id=? AND node_id=?",
                            (who, now_iso(), rid, nid))
            self.db.execute("UPDATE sop_run SET note=? WHERE id=? AND status='waiting_agent'",
                            (f"已获 {who} 批准，等待执行：{nid}", rid))
            self.db.commit()
            self.event(rid, f"节点 {nid} 经 {who} 批准，等待执行", nid)
            return True, ""

    def reject(self, rid: str, nid: str, by: str = "饲主", reason: str = "") -> tuple[bool, str]:
        """饲主驳回对外审批节点：节点记失败，运行停在失败态（可重试重新走审批）。"""
        with self.lock:
            spec = load_specs().get(self._sop_id(rid))
            node = next((n for n in (spec or {}).get("nodes", []) if n["id"] == nid), None)
            if node is None:
                return False, f"运行 {rid} 无节点 {nid}"
            if not node.get("approval"):
                return False, f"节点 {nid} 不是对外审批节点"
            row = self.db.execute("SELECT status FROM node_run WHERE run_id=? AND node_id=?",
                                  (rid, nid)).fetchone()
            if row is None:
                return False, "节点记录不存在"
            if row[0] == DONE:
                return False, "节点已完成，不可驳回"
            if row[0] not in (AGENT_READY, AGENT_WORKING):
                return False, f"节点状态 {row[0]}，当前不可驳回"
            who = (by or "饲主").strip()[:40] or "饲主"
            why = (reason or "").strip()[:200]
            summary = f"{who} 驳回" + (f"：{why}" if why else "")
            self.db.execute("UPDATE node_run SET status=?, finished=?, summary=?, "
                            "approved_by=NULL, approved_at=NULL WHERE run_id=? AND node_id=?",
                            (FAILED, now_iso(), summary, rid, nid))
            self.db.execute("UPDATE sop_run SET status='failed', finished=?, note=? WHERE id=?",
                            (now_iso(), f"节点 {nid} 被 {who} 驳回", rid))
            self.db.commit()
            self.event(rid, f"节点 {nid} 被 {who} 驳回" + (f"（{why}）" if why else ""), nid)
            return True, ""

    def deliver(self, rid: str, nid: str, by: str, outcome: str, summary: str) -> tuple[bool, str]:
        """交付：agent_working → done|failed；写 trace、解锁下游、结算运行。"""
        if outcome not in ("done", "fail"):
            return False, "outcome 须 done|fail"
        with self.lock:
            spec = load_specs().get(self._sop_id(rid))
            node = next((n for n in (spec or {}).get("nodes", []) if n["id"] == nid), None)
            if node is None:
                return False, f"运行 {rid} 无节点 {nid}"
            row = self.db.execute("SELECT status, assignee FROM node_run WHERE run_id=? AND node_id=?",
                                  (rid, nid)).fetchone()
            if row is None:
                return False, "节点记录不存在"
            if row[0] != AGENT_WORKING:
                return False, f"节点状态 {row[0]}（先 claim 再交付）"
            if by and row[1] and by != row[1]:
                return False, f"卡在 {row[1]} 手上，{by} 不能代交付"
            ok = outcome == "done"
            summary = summary or (f"{by} 交付（{outcome}）")
            self.db.execute("UPDATE node_run SET status=?, finished=?, summary=?, attempt=attempt+1 "
                            "WHERE run_id=? AND node_id=?",
                            (DONE if ok else FAILED, now_iso(), summary, rid, nid))
            self.db.commit()
            st = node["station"]
            skill_dir = resolve_skill_dir(st["skill"])
            if skill_dir:
                self._write_trace(rid, node, {**st, "action": st["action"]}, ok, summary, skill_dir,
                                  harness="agent")
            self.event(rid, f"节点 {nid} 由 {by} 交付：{'完成' if ok else '失败'}（{summary[:80]}）", nid)
            self._refresh(rid, spec)
            self._settle(rid, spec)
            return True, ""

    def _exec_node(self, rid: str, node: dict) -> tuple[bool, str, int]:
        """执行一个 script 节点（须在 self.lock 内调用）。"""
        st = node["station"]
        skill_dir = resolve_skill_dir(st["skill"])
        script = skill_dir / "scripts" / f"{st['action']}.py"
        args = [str(a).format(workspace=str(self.root), date=f"{datetime.now():%Y-%m-%d}", run_id=rid)
                for a in (st.get("args") or [])]
        timeout = float(st.get("timeout_s") or 300)
        self.db.execute("UPDATE node_run SET started=?, attempt=attempt+1, kind='script' "
                        "WHERE run_id=? AND node_id=?", (now_iso(), rid, node["id"]))
        self.db.commit()
        try:
            r = subprocess.run([sys.executable, str(script), *args], cwd=str(skill_dir),
                               capture_output=True, text=True, timeout=timeout)
            out = (r.stdout or "") + (r.stderr or "")
            exit_code = r.returncode
        except subprocess.TimeoutExpired:
            out, exit_code = f"超时（>{timeout:g}s）", -1
        except OSError as e:
            out, exit_code = f"启动失败：{e}", -1
        tail = out.strip()[-4000:]
        lines = [l for l in out.strip().splitlines() if l.strip()]
        summary = lines[-1][:200] if lines else "（无输出）"
        ok = exit_code == 0 and bool(lines)
        self.db.execute("UPDATE node_run SET log_tail=? WHERE run_id=? AND node_id=?",
                        (tail, rid, node["id"]))
        self._write_trace(rid, node, st, ok, summary, skill_dir)
        return ok, summary, exit_code

    def _write_trace(self, rid: str, node: dict, st: dict, ok: bool, summary: str, skill_dir: Path,
                     harness: str = "workbench-sop") -> None:
        """SOP 驱动的执行也留 trace（含 sop_run 字段）→ self-evolve 闭环可采集。"""
        try:
            tdir = skill_dir / "evidence" / "traces"
            tdir.mkdir(parents=True, exist_ok=True)
            rec = {"ts": now_iso(), "skill": st["skill"], "action": st["action"],
                   "harness": harness, "run_id": rid, "sop_run": rid,
                   "outcome": "done" if ok else "fail", "tokens": 0,
                   "summary": summary, "artifacts": []}
            with (tdir / f"{datetime.now():%Y-%m-%d}.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _node_rows(self, rid: str) -> dict[str, dict]:
        rows = self.db.execute(
            "SELECT node_id, status, kind, attempt, exit_code, summary FROM node_run WHERE run_id=?",
            (rid,)).fetchall()
        return {r[0]: {"status": r[1], "kind": r[2], "attempt": r[3], "exit_code": r[4], "summary": r[5]}
                for r in rows}

    def _refresh(self, rid: str, spec: dict) -> None:
        """依赖满足且未执行的节点 → ready / agent_ready（须在 self.lock 内调用）。"""
        rows = self._node_rows(rid)
        for n in spec["nodes"]:
            nid = n["id"]
            if rows[nid]["status"] != PENDING:
                continue
            deps = n.get("deps") or []
            if all(rows[d]["status"] == DONE for d in deps):
                skill_dir = resolve_skill_dir(n["station"]["skill"])
                kind = node_kind(n, skill_dir) if skill_dir else "agent"
                status = READY if kind == "script" else AGENT_READY
                self.db.execute("UPDATE node_run SET status=?, kind=? WHERE run_id=? AND node_id=?",
                                (status, kind, rid, nid))
                rows[nid]["status"] = status
        self.db.commit()

    def _settle(self, rid: str, spec: dict) -> None:
        rows = self._node_rows(rid)
        statuses = [rows[n["id"]]["status"] for n in spec["nodes"]]
        status, note = None, ""
        if FAILED in statuses:
            status, note = "failed", "存在失败节点"
        elif all(s == DONE for s in statuses):
            status, note = "done", "全部节点完成"
        elif READY not in statuses and AGENT_READY in statuses:
            status, note = "waiting_agent", "停等 agent 上工：" + ",".join(
                n["id"] for n in spec["nodes"] if rows[n["id"]]["status"] == AGENT_READY)
        if status:
            self.db.execute("UPDATE sop_run SET status=?, finished=?, note=? WHERE id=?",
                            (status, now_iso(), note, rid))
            self.db.commit()
            self.event(rid, f"运行状态 → {status}（{note}）")

    def _sop_id(self, rid: str) -> str:
        row = self.db.execute("SELECT sop_id FROM sop_run WHERE id=?", (rid,)).fetchone()
        return row[0] if row else ""

    # ---------- 查询（免锁：sqlite serialized 模式下跨线程读安全）

    def run_detail(self, rid: str) -> dict | None:
        row = self.db.execute("SELECT id, sop_id, started, finished, status, note "
                              "FROM sop_run WHERE id=?", (rid,)).fetchone()
        if row is None:
            return None
        spec = load_specs().get(row[1], {})
        approval = {str(n.get("id")): bool(n.get("approval")) for n in spec.get("nodes", [])}
        nodes = self.db.execute(
            "SELECT node_id, status, kind, attempt, started, finished, exit_code, summary, assignee, "
            "log_tail, approved_by, approved_at "
            "FROM node_run WHERE run_id=? ORDER BY id", (rid,)).fetchall()
        return {"id": row[0], "sop_id": row[1], "started": row[2], "finished": row[3],
                "status": row[4], "note": row[5], "name": spec.get("name"),
                "nodes": [{"node": n[0], "status": n[1], "kind": n[2], "attempt": n[3],
                           "started": n[4], "finished": n[5], "exit_code": n[6], "summary": n[7],
                           "assignee": n[8], "log_tail": n[9],
                           "approval": approval.get(str(n[0]), False),
                           "approved_by": n[10], "approved_at": n[11]}
                          for n in nodes]}

    def runs(self, limit: int = 20, sop_id: str | None = None,
             with_stats: bool = False) -> list[dict]:
        """最近运行（可按 SOP 过滤）；with_stats=True 时附带节点完成统计。

        节点统计走一次 GROUP BY，不逐条查详情（业务线历史页一次拉齐）。
        """
        sql = "SELECT id, sop_id, started, finished, status, note FROM sop_run"
        params: list = []
        if sop_id:
            sql += " WHERE sop_id=?"
            params.append(sop_id)
        sql += " ORDER BY started DESC, rowid DESC LIMIT ?"
        params.append(max(1, int(limit)))
        rows = self.db.execute(sql, params).fetchall()
        stats: dict[str, dict[str, int]] = {}
        if with_stats and rows:
            ids = [r[0] for r in rows]
            marks = ",".join("?" for _ in ids)
            for rid, st, cnt in self.db.execute(
                    f"SELECT run_id, status, COUNT(*) FROM node_run "
                    f"WHERE run_id IN ({marks}) GROUP BY run_id, status", ids):
                stats.setdefault(rid, {})[st] = cnt
        out = []
        for r in rows:
            item = {"id": r[0], "sop_id": r[1], "started": r[2], "finished": r[3],
                    "status": r[4], "note": r[5]}
            if with_stats:
                s = stats.get(r[0], {})
                total = sum(s.values())
                item.update({"steps_total": total, "steps_done": s.get(DONE, 0),
                             "steps_failed": s.get(FAILED, 0)})
            out.append(item)
        return out


# ------------------------------------------------ CLI

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="workbench.sop", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    p = sub.add_parser("validate")
    p.add_argument("--sop")
    p = sub.add_parser("run")
    p.add_argument("sop_id")
    p = sub.add_parser("show")
    p.add_argument("run_id")
    args = ap.parse_args(argv)

    if args.cmd == "list":
        specs = load_specs()
        for sid, spec in specs.items():
            errs = validate_spec(spec)
            mark = "✓" if not errs else "✗"
            print(f"{mark} {sid:32} {len(spec.get('nodes', []))} 节点 · {spec.get('name')}")
        print(f"共 {len(specs)} 个 SOP（{SOPS_DIR}）")
        return 0
    if args.cmd == "validate":
        specs = load_specs()
        if args.sop:
            specs = {k: v for k, v in specs.items() if k == args.sop}
        n_err = 0
        for sid, spec in specs.items():
            for e in validate_spec(spec):
                print(f"[error] {sid}: {e}")
                n_err += 1
        print(f"校验完成：{len(specs)} 个 SOP，{n_err} 个错误")
        return 1 if n_err else 0
    eng = SopEngine()
    if args.cmd == "run":
        rid, err = eng.start(args.sop_id)
        if rid is None:
            print(f"[error] {err}")
            return 1
        eng.advance(rid)
        d = eng.run_detail(rid)
        print(f"运行 {rid} · 状态 {d['status']}" + (f" · {d['note']}" if d["note"] else ""))
        for n in d["nodes"]:
            print(f"  {n['status']:12} {n['node']:4} [{n['kind']}] {n['summary'] or ''}")
        return 0
    if args.cmd == "show":
        d = eng.run_detail(args.run_id)
        if d is None:
            print(f"[error] 无此运行 {args.run_id}")
            return 1
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
