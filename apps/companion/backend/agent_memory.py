#!/usr/bin/env python3
"""Structured memory, working state, and run checkpoints for companion agents.

Storage: `.agent/data/runtime/memory/memory.sqlite` (SQLite + optional FTS5).
Every row is isolated by `(workspace_id, agent_id)`; a separate `session_id`
scopes working memory / runs / checkpoints / tool ledger.

Phase 2 scope:
  - long-term memory: write/read/search/list/forget (FTS5 + LIKE fallback)
  - working memory: per-session goal/state JSON (versioned upsert)
  - run/checkpoint/tool ledger: start/finish turn, checkpoint after steps,
    classify external failures, recover the latest unrecovered failed run once
  - stdlib-only; safe to import from bridge/MCP servers in any process
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DEFAULT_WORKSPACE = "niji"
DEFAULT_AGENT = "niji-phone"
IMPORTANCE = {"low", "normal", "high", "critical"}
FAILURE_CLASSES = {
    "network", "timeout", "rate_limit", "auth", "context_limit",
    "cancelled", "interrupted", "external", "unknown",
}
SIDE_EFFECT_TOOLS = {
    "tap", "intelligent_action", "global_action", "accessibility_control",
    "workflow_automation", "shell", "niji_proactive", "bubble_chat",
    "bubble_expression", "call_audio", "voice_record", "launch_app",
    "scroll_screen", "search_screen",
}
READ_ONLY_NQ_ACTIONS = {
    "status", "pool", "tasks", "task", "why", "rules", "config_get",
    "config_list", "threads", "thread", "channels",
}
READ_ONLY_PHONE_ACTIONS = {
    "index", "search", "show", "knowledge_query", "knowledge_show",
    "approval_get", "learning_events",
}
READ_ONLY_WORKSPACE_ACTIONS = {"info", "list", "read", "search"}


def _now() -> float:
    return time.time()


def _ts(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts or _now()))


def _clean_scope(value: str | None, default: str) -> str:
    v = str(value or default).strip()
    if not re.fullmatch(r"[^\s/\\\x00]{1,80}", v):
        raise ValueError(f"invalid isolation scope: {value!r}")
    return v


def _json_loads(value: str | None, fallback):
    try:
        out = json.loads(value or "")
        return out if isinstance(out, type(fallback)) else fallback
    except (ValueError, TypeError):
        return fallback


def classify_error(message: str) -> str:
    """Classify external failures for recovery/retry policy."""
    m = (message or "").lower()
    if not m:
        return "unknown"
    if any(k in m for k in ("client_disconnected", "cancelled", "canceled", "interrupted by user",
                            "request interrupted")):
        return "cancelled"
    if any(k in m for k in ("context length", "context window", "maximum context", "too many tokens",
                            "token limit", "prompt is too long", "context_limit")):
        return "context_limit"
    if any(k in m for k in ("rate limit", "too many requests", "429", "quota exhausted")):
        return "rate_limit"
    if any(k in m for k in ("timeout", "timed out", "deadline exceeded", "read timeout")):
        return "timeout"
    if any(k in m for k in ("401", "403", "unauthorized", "forbidden", "invalid api key",
                            "authentication", "permission denied")):
        return "auth"
    if any(k in m for k in ("connection", "network", "dns", "econn", "socket", "broken pipe",
                            "proxy", "ssl", "tls", "unreachable", "reset by peer")):
        return "network"
    if any(k in m for k in ("500", "502", "503", "504", "upstream", "server error",
                            "service unavailable", "api error", "overloaded")):
        return "external"
    return "unknown"


def _tool_leaf(tool_name: str) -> str:
    return (tool_name or "").split("__")[-1]


def side_effect_kind(tool_name: str, tool_input: dict | None) -> int:
    """1 if this tool call can mutate phone/PC state or send external content."""
    leaf = _tool_leaf(tool_name)
    args = tool_input if isinstance(tool_input, dict) else {}
    if leaf in {"memory"}:
        return 0
    if leaf in {"notify_queue"}:
        return 0 if str(args.get("action") or "status").lower() in READ_ONLY_NQ_ACTIONS else 1
    if leaf in {"phone_skill"}:
        return 0 if str(args.get("action") or "index").lower() in READ_ONLY_PHONE_ACTIONS else 1
    if leaf in {"workspace"}:
        return 0 if str(args.get("action") or "info").lower() in READ_ONLY_WORKSPACE_ACTIONS else 1
    if leaf == "call_audio":
        return 0 if str(args.get("action") or "status").lower() == "status" else 1
    if leaf in {"voice_clone_list"}:
        return 0
    if leaf.startswith("voice_clone_"):
        return 1
    if leaf in {"read_file", "read_image"}:
        return 0
    if leaf in {"take_screenshot", "notifications", "screen_state", "list_apps", "device_info"}:
        return 0
    return 1 if leaf in SIDE_EFFECT_TOOLS else 0


class MemoryStore:
    def __init__(self, repo: Path | str = REPO, *, workspace_id: str | None = None,
                 agent_id: str | None = None, db_path: Path | str | None = None):
        self.repo = Path(repo).resolve()
        self.workspace_id = _clean_scope(
            workspace_id or os.environ.get("NIJI_MEMORY_WORKSPACE_ID") or DEFAULT_WORKSPACE,
            DEFAULT_WORKSPACE,
        )
        self.agent_id = _clean_scope(
            agent_id or os.environ.get("NIJI_MEMORY_AGENT_ID") or DEFAULT_AGENT,
            DEFAULT_AGENT,
        )
        if db_path is not None:
            self.db_path = Path(db_path)
        else:
            env_db = os.environ.get("NIJI_MEMORY_DB", "").strip()
            self.db_path = Path(env_db) if env_db else (
                self.repo / ".agent" / "data" / "runtime" / "memory" / "memory.sqlite")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            pass
        return conn

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    scope TEXT NOT NULL DEFAULT 'long',
                    kind TEXT NOT NULL DEFAULT 'note',
                    key TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '[]',
                    importance TEXT NOT NULL DEFAULT 'normal',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    source_session TEXT NOT NULL DEFAULT '',
                    source_turn TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    last_access_at REAL,
                    expires_at REAL,
                    status TEXT NOT NULL DEFAULT 'active'
                );
                CREATE INDEX IF NOT EXISTS idx_memories_scope
                    ON memories(workspace_id, agent_id, status, kind);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_memories_key_active
                    ON memories(workspace_id, agent_id, key)
                    WHERE key <> '' AND status = 'active';
                CREATE TABLE IF NOT EXISTS working_memory (
                    workspace_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    goal TEXT NOT NULL DEFAULT '',
                    state_json TEXT NOT NULL DEFAULT '{}',
                    version INTEGER NOT NULL DEFAULT 1,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (workspace_id, agent_id, session_id)
                );
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    turn_id TEXT NOT NULL DEFAULT '',
                    user_text TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'running',
                    error_class TEXT NOT NULL DEFAULT '',
                    error_message TEXT NOT NULL DEFAULT '',
                    meta_json TEXT NOT NULL DEFAULT '{}',
                    started_at REAL NOT NULL,
                    finished_at REAL,
                    recovered INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_runs_session
                    ON runs(workspace_id, agent_id, session_id, started_at);
                CREATE TABLE IF NOT EXISTS checkpoints (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    workspace_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    step INTEGER NOT NULL,
                    label TEXT NOT NULL DEFAULT '',
                    state_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_checkpoints_run
                    ON checkpoints(run_id, step);
                CREATE TABLE IF NOT EXISTS tool_ledger (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    workspace_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    tool_use_id TEXT NOT NULL DEFAULT '',
                    tool_name TEXT NOT NULL DEFAULT '',
                    input_hash TEXT NOT NULL DEFAULT '',
                    input_json TEXT NOT NULL DEFAULT '{}',
                    side_effect INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'running',
                    result_preview TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    idempotency_key TEXT NOT NULL DEFAULT '',
                    started_at REAL NOT NULL,
                    finished_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_ledger_run
                    ON tool_ledger(run_id, started_at);
                CREATE INDEX IF NOT EXISTS idx_ledger_session
                    ON tool_ledger(workspace_id, agent_id, session_id, started_at);
                """
            )
            self._fts = True
            try:
                conn.execute(
                    """CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                       memory_id UNINDEXED, content, tags, tokenize='unicode61')"""
                )
            except sqlite3.Error:
                self._fts = False
            conn.commit()
        finally:
            conn.close()

    # ---------- scope helpers ----------

    def _scope(self) -> tuple[str, str]:
        return self.workspace_id, self.agent_id

    def _mem_row(self, row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        d["tags"] = _json_loads(d.get("tags"), [])
        d["pinned"] = bool(d.get("pinned"))
        return d

    def _fts_delete(self, conn: sqlite3.Connection, memory_id: str) -> None:
        if getattr(self, "_fts", False):
            try:
                conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,))
            except sqlite3.Error:
                pass

    def _fts_insert(self, conn: sqlite3.Connection, memory_id: str, content: str, tags: list) -> None:
        if getattr(self, "_fts", False):
            try:
                conn.execute(
                    "INSERT INTO memories_fts(memory_id, content, tags) VALUES (?, ?, ?)",
                    (memory_id, content, " ".join(str(t) for t in tags)),
                )
            except sqlite3.Error:
                pass

    # ---------- long-term memory ----------

    def write(self, content: str, *, key: str = "", kind: str = "note", tags: list | None = None,
              importance: str = "normal", pinned: bool = False, source_session: str = "",
              source_turn: str = "", expires_at: float | None = None) -> dict:
        content = str(content or "").strip()
        if not content:
            raise ValueError("content 不能为空")
        if len(content) > 16000:
            content = content[:16000]
        key = str(key or "").strip()[:160]
        kind = (str(kind or "note").strip() or "note")[:60]
        if importance not in IMPORTANCE:
            importance = "normal"
        if tags is None:
            tags = []
        elif isinstance(tags, str):
            tags = [t.strip() for t in re.split(r"[,，]", tags) if t.strip()]
        tags = [str(t).strip()[:80] for t in tags if str(t).strip()][:30]
        now = _now()
        conn = self._connect()
        try:
            row = None
            if key:
                row = conn.execute(
                    """SELECT * FROM memories WHERE workspace_id = ? AND agent_id = ?
                       AND key = ? AND status = 'active'""",
                    (*self._scope(), key),
                ).fetchone()
            if row is not None:
                mid = row["id"]
                self._fts_delete(conn, mid)
                conn.execute(
                    """UPDATE memories SET content = ?, kind = ?, tags = ?, importance = ?,
                       pinned = ?, source_session = ?, source_turn = ?, updated_at = ?,
                       expires_at = ? WHERE id = ?""",
                    (content, kind, json.dumps(tags, ensure_ascii=False), importance,
                     1 if pinned else 0, source_session, source_turn, now, expires_at, mid),
                )
            else:
                mid = f"mem-{uuid.uuid4().hex[:12]}"
                if not key:
                    key = f"note-{int(now)}-{uuid.uuid4().hex[:4]}"
                conn.execute(
                    """INSERT INTO memories
                       (id, workspace_id, agent_id, scope, kind, key, content, tags, importance,
                        pinned, source_session, source_turn, created_at, updated_at, expires_at, status)
                       VALUES (?, ?, ?, 'long', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')""",
                    (mid, *self._scope(), kind, key, content,
                     json.dumps(tags, ensure_ascii=False), importance, 1 if pinned else 0,
                     source_session, source_turn, now, now, expires_at),
                )
            self._fts_insert(conn, mid, content, tags)
            conn.commit()
            out = conn.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone()
            return self._mem_row(out) or {}
        finally:
            conn.close()

    def read(self, id_or_key: str, *, touch: bool = True) -> dict | None:
        ref = str(id_or_key or "").strip()
        if not ref:
            return None
        conn = self._connect()
        try:
            row = conn.execute(
                """SELECT * FROM memories WHERE workspace_id = ? AND agent_id = ?
                   AND status = 'active' AND (id = ? OR key = ?)""",
                (*self._scope(), ref, ref),
            ).fetchone()
            if row is None:
                return None
            if touch:
                try:
                    conn.execute("UPDATE memories SET last_access_at = ? WHERE id = ?",
                                 (_now(), row["id"]))
                    conn.commit()
                except sqlite3.Error:
                    pass
            return self._mem_row(row)
        finally:
            conn.close()

    def search(self, query: str, *, limit: int = 5, kind: str | None = None,
               include_forgotten: bool = False) -> list[dict]:
        q = str(query or "").strip()
        limit = max(1, min(int(limit or 5), 50))
        conn = self._connect()
        try:
            status_sql = "" if include_forgotten else " AND m.status = 'active'"
            kind_sql = " AND m.kind = ?" if kind else ""
            base_params: list = [*self._scope()]
            if kind:
                base_params.append(kind)
            found: dict[str, dict] = {}
            if q and getattr(self, "_fts", False):
                terms = re.findall(r"[A-Za-z0-9_]+|[一-鿿]+", q)
                fts_q = " OR ".join('"' + t.replace('"', '""') + '"' for t in terms[:12])
                if fts_q:
                    try:
                        sql = (
                            "SELECT m.*, bm25(memories_fts) AS rank FROM memories_fts "
                            "JOIN memories m ON m.id = memories_fts.memory_id "
                            "WHERE memories_fts MATCH ? AND m.workspace_id = ? AND m.agent_id = ?"
                            + status_sql + kind_sql + " ORDER BY m.pinned DESC, rank LIMIT ?"
                        )
                        for r in conn.execute(sql, [fts_q, *base_params, limit]).fetchall():
                            d = self._mem_row(r) or {}
                            d["score"] = round(-float(r["rank"] or 0), 4)
                            found[d["id"]] = d
                    except sqlite3.Error:
                        pass
            if len(found) < limit:
                if q:
                    like = f"%{q}%"
                    sql = (
                        "SELECT m.* FROM memories m WHERE m.workspace_id = ? AND m.agent_id = ?"
                        + status_sql + kind_sql
                        + " AND (m.content LIKE ? OR m.key LIKE ? OR m.tags LIKE ?)"
                        + " ORDER BY m.pinned DESC, m.updated_at DESC LIMIT ?"
                    )
                    params = [*base_params, like, like, like, limit]
                else:
                    sql = (
                        "SELECT m.* FROM memories m WHERE m.workspace_id = ? AND m.agent_id = ?"
                        + status_sql + kind_sql
                        + " ORDER BY m.pinned DESC, m.updated_at DESC LIMIT ?"
                    )
                    params = [*base_params, limit]
                for r in conn.execute(sql, params).fetchall():
                    d = self._mem_row(r) or {}
                    d.setdefault("score", 0.0)
                    found.setdefault(d["id"], d)
            rows = list(found.values())[:limit]
            if rows:
                now = _now()
                conn.executemany("UPDATE memories SET last_access_at = ? WHERE id = ?",
                                 [(now, r["id"]) for r in rows])
                conn.commit()
            return rows
        finally:
            conn.close()

    def list_memories(self, *, kind: str | None = None, limit: int = 100,
                      include_forgotten: bool = False) -> list[dict]:
        limit = max(1, min(int(limit or 100), 500))
        conn = self._connect()
        try:
            sql = "SELECT * FROM memories WHERE workspace_id = ? AND agent_id = ?"
            params: list = [*self._scope()]
            if not include_forgotten:
                sql += " AND status = 'active'"
            if kind:
                sql += " AND kind = ?"
                params.append(kind)
            sql += " ORDER BY pinned DESC, updated_at DESC LIMIT ?"
            params.append(limit)
            return [self._mem_row(r) or {} for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def forget(self, id_or_key: str, *, hard: bool = False) -> bool:
        ref = str(id_or_key or "").strip()
        if not ref:
            return False
        conn = self._connect()
        try:
            row = conn.execute(
                """SELECT id FROM memories WHERE workspace_id = ? AND agent_id = ?
                   AND status = 'active' AND (id = ? OR key = ?)""",
                (*self._scope(), ref, ref),
            ).fetchone()
            if row is None:
                return False
            self._fts_delete(conn, row["id"])
            if hard:
                conn.execute("DELETE FROM memories WHERE id = ?", (row["id"],))
            else:
                conn.execute("UPDATE memories SET status = 'forgotten', updated_at = ? WHERE id = ?",
                             (_now(), row["id"]))
            conn.commit()
            return True
        finally:
            conn.close()

    # ---------- working memory ----------

    def working_get(self, session_id: str) -> dict | None:
        sid = str(session_id or "").strip()
        if not sid:
            return None
        conn = self._connect()
        try:
            row = conn.execute(
                """SELECT * FROM working_memory WHERE workspace_id = ? AND agent_id = ?
                   AND session_id = ?""",
                (*self._scope(), sid),
            ).fetchone()
            if row is None:
                return None
            out = dict(row)
            out["state"] = _json_loads(out.pop("state_json", "{}"), {})
            return out
        finally:
            conn.close()

    def working_set(self, session_id: str, *, goal: str | None = None,
                    state: dict | None = None, merge: bool = True) -> dict:
        sid = str(session_id or "").strip()
        if not sid:
            raise ValueError("session_id 不能为空")
        conn = self._connect()
        try:
            row = conn.execute(
                """SELECT * FROM working_memory WHERE workspace_id = ? AND agent_id = ?
                   AND session_id = ?""",
                (*self._scope(), sid),
            ).fetchone()
            now = _now()
            old_state = _json_loads(row["state_json"], {}) if row else {}
            if state is None:
                new_state = old_state
            elif merge and isinstance(state, dict):
                new_state = {**old_state, **state}
            else:
                new_state = state if isinstance(state, dict) else {"value": state}
            new_goal = str(goal).strip() if goal is not None else (row["goal"] if row else "")
            state_json = json.dumps(new_state, ensure_ascii=False, default=str)
            if len(state_json) > 32000:
                state_json = json.dumps({"truncated": True, "value": state_json[:31500]},
                                        ensure_ascii=False)
            if row is None:
                conn.execute(
                    """INSERT INTO working_memory
                       (workspace_id, agent_id, session_id, goal, state_json, version, updated_at)
                       VALUES (?, ?, ?, ?, ?, 1, ?)""",
                    (*self._scope(), sid, new_goal[:2000], state_json, now),
                )
            else:
                conn.execute(
                    """UPDATE working_memory SET goal = ?, state_json = ?, version = version + 1,
                       updated_at = ? WHERE workspace_id = ? AND agent_id = ? AND session_id = ?""",
                    (new_goal[:2000], state_json, now, *self._scope(), sid),
                )
            conn.commit()
            out = conn.execute(
                """SELECT * FROM working_memory WHERE workspace_id = ? AND agent_id = ?
                   AND session_id = ?""",
                (*self._scope(), sid),
            ).fetchone()
            d = dict(out)
            d["state"] = _json_loads(d.pop("state_json", "{}"), {})
            return d
        finally:
            conn.close()

    # ---------- runs / checkpoints / tool ledger ----------

    def run_start(self, session_id: str, user_text: str = "", *, turn_id: str = "",
                  meta: dict | None = None) -> dict:
        sid = str(session_id or "").strip()
        if not sid:
            raise ValueError("session_id 不能为空")
        rid = f"run-{uuid.uuid4().hex[:12]}"
        now = _now()
        conn = self._connect()
        try:
            conn.execute(
                """INSERT INTO runs
                   (id, workspace_id, agent_id, session_id, turn_id, user_text, status,
                    meta_json, started_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?)""",
                (rid, *self._scope(), sid, str(turn_id or ""), str(user_text or "")[:4000],
                 json.dumps(meta or {}, ensure_ascii=False, default=str), now),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (rid,)).fetchone()
            return dict(row)
        finally:
            conn.close()

    def checkpoint_save(self, run_id: str, session_id: str, state: dict, *,
                        label: str = "", step: int | None = None) -> str:
        rid = str(run_id or "").strip()
        if not rid:
            raise ValueError("run_id 不能为空")
        conn = self._connect()
        try:
            if step is None:
                row = conn.execute("SELECT COALESCE(MAX(step), -1) AS m FROM checkpoints WHERE run_id = ?",
                                   (rid,)).fetchone()
                step = int(row["m"]) + 1
            cid = f"ckpt-{uuid.uuid4().hex[:12]}"
            state_json = json.dumps(state or {}, ensure_ascii=False, default=str)
            if len(state_json) > 50000:
                state_json = json.dumps({"truncated": True, "value": state_json[:49500]},
                                        ensure_ascii=False)
            conn.execute(
                """INSERT INTO checkpoints
                   (id, run_id, workspace_id, agent_id, session_id, step, label, state_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (cid, rid, *self._scope(), str(session_id or ""), int(step),
                 str(label or "")[:200], state_json, _now()),
            )
            conn.commit()
            return cid
        finally:
            conn.close()

    def checkpoint_latest(self, *, run_id: str | None = None,
                          session_id: str | None = None) -> dict | None:
        conn = self._connect()
        try:
            if run_id:
                row = conn.execute(
                    "SELECT * FROM checkpoints WHERE run_id = ? ORDER BY step DESC, created_at DESC LIMIT 1",
                    (str(run_id),),
                ).fetchone()
            else:
                row = conn.execute(
                    """SELECT * FROM checkpoints WHERE workspace_id = ? AND agent_id = ?
                       AND session_id = ? ORDER BY created_at DESC, step DESC LIMIT 1""",
                    (*self._scope(), str(session_id or "")),
                ).fetchone()
            if row is None:
                return None
            d = dict(row)
            d["state"] = _json_loads(d.pop("state_json", "{}"), {})
            return d
        finally:
            conn.close()

    def run_finish(self, run_id: str, status: str, *, error: str = "",
                   error_class: str = "", meta: dict | None = None) -> dict | None:
        rid = str(run_id or "").strip()
        if not rid:
            return None
        status = str(status or "done").strip().lower()
        if status not in {"done", "failed", "cancelled", "incomplete"}:
            status = "failed" if error else "done"
        err_class = error_class or (classify_error(error) if error else
                                    ("interrupted" if status == "incomplete" else ""))
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (rid,)).fetchone()
            if row is None:
                return None
            old_meta = _json_loads(row["meta_json"], {})
            if meta:
                old_meta.update(meta)
            conn.execute(
                """UPDATE runs SET status = ?, error_class = ?, error_message = ?,
                   meta_json = ?, finished_at = ? WHERE id = ?""",
                (status, err_class, str(error or "")[:2000],
                 json.dumps(old_meta, ensure_ascii=False, default=str), _now(), rid),
            )
            conn.commit()
            out = conn.execute("SELECT * FROM runs WHERE id = ?", (rid,)).fetchone()
            d = dict(out)
            d["meta"] = _json_loads(d.pop("meta_json", "{}"), {})
            return d
        finally:
            conn.close()

    def runs(self, session_id: str | None = None, *, limit: int = 20) -> list[dict]:
        conn = self._connect()
        try:
            sql = "SELECT * FROM runs WHERE workspace_id = ? AND agent_id = ?"
            params: list = [*self._scope()]
            if session_id:
                sql += " AND session_id = ?"
                params.append(str(session_id))
            sql += " ORDER BY started_at DESC LIMIT ?"
            params.append(max(1, min(int(limit or 20), 200)))
            out = []
            for r in conn.execute(sql, params).fetchall():
                d = dict(r)
                d["meta"] = _json_loads(d.pop("meta_json", "{}"), {})
                out.append(d)
            return out
        finally:
            conn.close()

    def tool_start(self, run_id: str, tool_use_id: str, tool_name: str,
                   tool_input: dict | None = None, *, session_id: str = "") -> str:
        rid = str(run_id or "").strip()
        if not rid:
            raise ValueError("run_id 不能为空")
        tid = str(tool_use_id or "").strip()
        input_obj = tool_input if isinstance(tool_input, dict) else {"value": tool_input}
        input_json = json.dumps(input_obj, ensure_ascii=False, default=str, sort_keys=True)
        input_hash = hashlib.sha256(input_json.encode("utf-8")).hexdigest()[:32]
        side = side_effect_kind(tool_name, input_obj)
        lid = f"tl-{uuid.uuid4().hex[:12]}"
        idem = f"{rid}:{tid}" if tid else ""
        conn = self._connect()
        try:
            conn.execute(
                """INSERT INTO tool_ledger
                   (id, run_id, workspace_id, agent_id, session_id, tool_use_id, tool_name,
                    input_hash, input_json, side_effect, status, idempotency_key, started_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'running', ?, ?)""",
                (lid, rid, *self._scope(), str(session_id or ""), tid,
                 str(tool_name or "")[:160], input_hash, input_json[:16000], side,
                 idem, _now()),
            )
            conn.commit()
            return lid
        finally:
            conn.close()

    def tool_finish(self, run_id: str, tool_use_id: str, *, result_text: str = "",
                    is_error: bool = False, tool_name: str | None = None) -> bool:
        rid = str(run_id or "").strip()
        tid = str(tool_use_id or "").strip()
        if not rid or not tid:
            return False
        conn = self._connect()
        try:
            row = conn.execute(
                """SELECT id FROM tool_ledger WHERE run_id = ? AND tool_use_id = ?
                   AND status = 'running' ORDER BY started_at DESC LIMIT 1""",
                (rid, tid),
            ).fetchone()
            if row is None:
                return False
            conn.execute(
                """UPDATE tool_ledger SET status = ?, result_preview = ?, error = ?, finished_at = ?
                   WHERE id = ?""",
                ("error" if is_error else "ok", str(result_text or "")[:800],
                 str(result_text or "")[:500] if is_error else "", _now(), row["id"]),
            )
            conn.commit()
            return True
        finally:
            conn.close()

    def ledger_for_run(self, run_id: str, *, limit: int = 100) -> list[dict]:
        conn = self._connect()
        try:
            rows = conn.execute(
                """SELECT * FROM tool_ledger WHERE run_id = ? ORDER BY started_at DESC LIMIT ?""",
                (str(run_id), max(1, min(int(limit or 100), 500))),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["input"] = _json_loads(d.pop("input_json", "{}"), {})
                d["side_effect"] = bool(d.get("side_effect"))
                out.append(d)
            return out
        finally:
            conn.close()

    def unrecovered_failure(self, session_id: str) -> dict | None:
        conn = self._connect()
        try:
            row = conn.execute(
                """SELECT * FROM runs WHERE workspace_id = ? AND agent_id = ?
                   AND session_id = ? AND recovered = 0
                   AND status IN ('failed', 'cancelled', 'incomplete')
                   ORDER BY started_at DESC LIMIT 1""",
                (*self._scope(), str(session_id or "")),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def recovery_brief(self, session_id: str, *, mark_recovered: bool = True) -> str:
        """Build a one-shot LangGraph-like resume hint for the latest failed run."""
        run = self.unrecovered_failure(session_id)
        if run is None:
            return ""
        ckpt = self.checkpoint_latest(run_id=run["id"])
        ledger = [x for x in self.ledger_for_run(run["id"], limit=80) if x["side_effect"]]
        parts = [
            "【上次任务中断恢复信息（外部原因；继续前先核对手机/文件当前状态，不要盲目重复副作用操作）】",
            f"失败类型：{run.get('error_class') or 'unknown'}；状态：{run.get('status')}",
        ]
        if run.get("error_message"):
            parts.append("错误：" + str(run["error_message"])[:300])
        if run.get("user_text"):
            parts.append("上次用户目标：" + str(run["user_text"])[:500])
        state = (ckpt or {}).get("state") or {}
        if ckpt:
            parts.append(f"最近 checkpoint：step={ckpt.get('step')} label={ckpt.get('label')}")
        if state.get("last_tool"):
            parts.append("最近工具：" + str(state["last_tool"])[:300])
        if ledger:
            lines = []
            for item in ledger[:8]:
                status = item.get("status")
                name = item.get("tool_name")
                inp = json.dumps(item.get("input") or {}, ensure_ascii=False)[:220]
                lines.append(f"- {name} [{status}] {inp}")
            parts.append("已产生副作用的操作（先确认再决定是否继续）：\n" + "\n".join(lines))
        if state.get("next_steps"):
            parts.append("记录的下一步：" + str(state["next_steps"])[:300])
        if mark_recovered:
            conn = self._connect()
            try:
                conn.execute("UPDATE runs SET recovered = 1 WHERE id = ?", (run["id"],))
                conn.commit()
            finally:
                conn.close()
        return "\n".join(parts)

    def relevant_memories(self, query: str, *, limit: int = 4) -> list[dict]:
        rows = self.search(query, limit=limit)
        if len(rows) < limit:
            conn = self._connect()
            try:
                pinned = conn.execute(
                    """SELECT * FROM memories WHERE workspace_id = ? AND agent_id = ?
                       AND status = 'active' AND pinned = 1 AND kind NOT IN ('working')
                       ORDER BY updated_at DESC LIMIT ?""",
                    (*self._scope(), limit),
                ).fetchall()
                existing = {r["id"] for r in rows}
                for r in pinned:
                    if r["id"] not in existing:
                        rows.append(self._mem_row(r) or {})
                    if len(rows) >= limit:
                        break
            finally:
                conn.close()
        return rows[:limit]

    def stats(self) -> dict:
        conn = self._connect()
        try:
            def one(sql: str, params=()) -> int:
                return int(conn.execute(sql, params).fetchone()[0] or 0)
            return {
                "workspace_id": self.workspace_id,
                "agent_id": self.agent_id,
                "memories": one("SELECT COUNT(*) FROM memories WHERE workspace_id=? AND agent_id=? AND status='active'",
                                self._scope()),
                "working_sessions": one("SELECT COUNT(*) FROM working_memory WHERE workspace_id=? AND agent_id=?",
                                        self._scope()),
                "runs": one("SELECT COUNT(*) FROM runs WHERE workspace_id=? AND agent_id=?", self._scope()),
                "checkpoints": one("SELECT COUNT(*) FROM checkpoints WHERE workspace_id=? AND agent_id=?",
                                   self._scope()),
                "tool_calls": one("SELECT COUNT(*) FROM tool_ledger WHERE workspace_id=? AND agent_id=?",
                                  self._scope()),
                "unrecovered_failures": one(
                    """SELECT COUNT(*) FROM runs WHERE workspace_id=? AND agent_id=?
                       AND recovered=0 AND status IN ('failed','cancelled','incomplete')""",
                    self._scope()),
            }
        finally:
            conn.close()


# ---------- convenience for CLI / selftest ----------

def format_memories(rows: list[dict], max_chars: int = 1600) -> str:
    lines = []
    for r in rows:
        text = re.sub(r"\s+", " ", str(r.get("content") or "")).strip()
        lines.append(f"- [{r.get('key') or r.get('id')}] {text[:300]}")
    out = "\n".join(lines)
    return out[:max_chars]


def selftest() -> int:
    with tempfile.TemporaryDirectory(prefix="agent-memory-") as tmp:
        repo = Path(tmp)
        db = repo / ".agent/data/runtime/memory/memory.sqlite"
        store = MemoryStore(repo, workspace_id="ws-a", agent_id="niji-phone", db_path=db)
        other_agent = MemoryStore(repo, workspace_id="ws-a", agent_id="other", db_path=db)
        other_ws = MemoryStore(repo, workspace_id="ws-b", agent_id="niji-phone", db_path=db)

        m = store.write("用户喜欢喝无糖乌龙茶，周末常去图书馆", key="pref-drink",
                        kind="preference", tags=["user", "偏好"], importance="high", pinned=True)
        assert m["id"].startswith("mem-") and m["pinned"] is True
        m2 = store.write("用户喜欢喝美式咖啡", key="pref-drink", kind="preference", tags=["user"])
        assert m2["id"] == m["id"] and "美式" in m2["content"]
        assert store.read("pref-drink")["key"] == "pref-drink"
        hits = store.search("美式咖啡", limit=5)
        assert hits and hits[0]["key"] == "pref-drink", hits
        assert not store.search("乌龙茶")  # old content removed by upsert
        assert not other_agent.search("美式咖啡")
        assert not other_ws.list_memories()
        note = store.write("会议纪要：周五讨论新企划", key="meeting-1", kind="note")
        assert store.read(note["id"])["content"].startswith("会议纪要")
        assert store.forget("meeting-1") is True
        assert store.read("meeting-1") is None
        assert store.search("会议纪要") == []

        w = store.working_set("sess-1", goal="查天气", state={"last_user": "明天天气"})
        assert w["version"] == 1 and w["state"]["last_user"] == "明天天气"
        w = store.working_set("sess-1", state={"next_steps": "打开天气 App"})
        assert w["version"] == 2 and w["goal"] == "查天气"
        assert w["state"]["last_user"] == "明天天气" and w["state"]["next_steps"] == "打开天气 App"
        assert store.working_get("sess-1")["goal"] == "查天气"
        assert other_agent.working_get("sess-1") is None

        run = store.run_start("sess-1", "帮我打开微信给朋友发消息", turn_id="t1")
        ck = store.checkpoint_save(run["id"], "sess-1",
                                   {"user_text": "帮我打开微信给朋友发消息", "last_tool": "launch_app"})
        assert ck.startswith("ckpt-")
        assert store.checkpoint_latest(run_id=run["id"])["state"]["last_tool"] == "launch_app"
        store.tool_start(run["id"], "tu-1", "mcp__pocketmcp__launch_app",
                         {"package": "com.tencent.mm"}, session_id="sess-1")
        assert store.tool_finish(run["id"], "tu-1", result_text="ok") is True
        # read-only tool marked no side effect, side-effect tool marked 1
        assert side_effect_kind("mcp__localfiles__memory", {}) == 0
        assert side_effect_kind("mcp__pocketmcp__tap", {"x": 1}) == 1
        assert side_effect_kind("mcp__localfiles__workspace", {"action": "write"}) == 1
        assert side_effect_kind("mcp__localfiles__workspace", {"action": "read"}) == 0
        store.tool_start(run["id"], "tu-2", "mcp__pocketmcp__tap", {"x": 10, "y": 20},
                         session_id="sess-1")
        finished = store.run_finish(run["id"], "failed",
                                    error="ConnectTimeout: connection timed out")
        assert finished["status"] == "failed" and finished["error_class"] == "timeout"
        brief = store.recovery_brief("sess-1")
        assert "ConnectTimeout" in brief and "tap" in brief and "launch_app" in brief, brief
        assert store.recovery_brief("sess-1") == ""  # one-shot
        assert classify_error("context window exceeded") == "context_limit"
        assert classify_error("429 too many requests") == "rate_limit"
        assert classify_error("client_disconnected") == "cancelled"

        # Memory write sets isolation columns and store stats are scoped
        assert store.stats()["memories"] >= 1 and other_agent.stats()["memories"] == 0
        assert store.relevant_memories("美式咖啡")
        assert format_memories(hits).startswith("- ")
    print("agent_memory selftest: PASS")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", default=None)
    ap.add_argument("--agent", default=None)
    ap.add_argument("--db", default=None)
    sub = ap.add_subparsers(dest="command", required=True)
    sp = sub.add_parser("stats")
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser("search")
    sp.add_argument("query")
    sp.add_argument("--limit", type=int, default=5)
    sp = sub.add_parser("write")
    sp.add_argument("content")
    sp.add_argument("--key", default="")
    sp.add_argument("--kind", default="note")
    sp.add_argument("--tags", default="")
    sp.add_argument("--importance", default="normal", choices=sorted(IMPORTANCE))
    sp.add_argument("--pinned", action="store_true")
    sp = sub.add_parser("list")
    sp.add_argument("--kind")
    sp.add_argument("--limit", type=int, default=50)
    sp = sub.add_parser("forget")
    sp.add_argument("id_or_key")
    sp.add_argument("--hard", action="store_true")
    sp = sub.add_parser("runs")
    sp.add_argument("--session")
    sp.add_argument("--limit", type=int, default=20)
    sub.add_parser("selftest")
    args = ap.parse_args()
    if args.command == "selftest":
        return selftest()
    store = MemoryStore(workspace_id=args.workspace, agent_id=args.agent, db_path=args.db)
    if args.command == "stats":
        print(json.dumps(store.stats(), ensure_ascii=False, indent=2))
    elif args.command == "search":
        print(json.dumps(store.search(args.query, limit=args.limit), ensure_ascii=False, indent=2))
    elif args.command == "write":
        tags = [t.strip() for t in args.tags.split(",") if t.strip()]
        out = store.write(args.content, key=args.key, kind=args.kind, tags=tags,
                          importance=args.importance, pinned=args.pinned)
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif args.command == "list":
        print(json.dumps(store.list_memories(kind=args.kind, limit=args.limit),
                         ensure_ascii=False, indent=2))
    elif args.command == "forget":
        print(json.dumps({"ok": store.forget(args.id_or_key, hard=args.hard)}, ensure_ascii=False))
    elif args.command == "runs":
        print(json.dumps(store.runs(args.session, limit=args.limit), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
