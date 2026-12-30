#!/usr/bin/env python3
"""调 PC bridge（Niji agent）做精筛与处理；解析模型返回的 JSON 决策。

bridge 协议（apps/companion/backend/bridge.py，stdlib HTTP）：
  POST /v1/sessions {"title": "..."} -> {"id": "niji-..."}
  POST /v1/chat     {"session_id": "...", "text": "..."} -> {"text": "..."}
鉴权：X-Niji-Token（env NIJI_BRIDGE_TOKEN 或 .agent/secrets/niji_bridge_token）。
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from . import store

REPO = Path(__file__).resolve().parents[5]
TOKEN_FILE = REPO / ".agent/secrets/niji_bridge_token"
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _bridge_url(conn) -> str:
    env = os.environ.get("NIJI_BRIDGE_URL")
    if env:
        return env.rstrip("/")
    return (store.get_setting(conn, "bridge_url") or "http://127.0.0.1:8791").rstrip("/")


def _token() -> str:
    tok = os.environ.get("NIJI_BRIDGE_TOKEN", "")
    if not tok and TOKEN_FILE.exists():
        tok = TOKEN_FILE.read_text(encoding="utf-8").strip()
    return tok


class MainAgentBusy(RuntimeError):
    """Niji 主会话正在跑一个回合（用户聊天/上一条任务），本轮让出、任务留在队列。"""


def _get(conn, path: str, timeout: float = 15) -> dict:
    url = _bridge_url(conn) + path
    headers = {}
    tok = _token()
    if tok:
        headers["X-Niji-Token"] = tok
    req = urllib.request.Request(url, headers=headers, method="GET")
    with _OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def resolve_main_session(conn, refresh: bool = False) -> str:
    """Niji 主会话 id：优先 settings.niji_main_session_id，否则挑最新 'Niji Phone' 会话。"""
    sid = "" if refresh else store.get_setting(conn, "niji_main_session_id", "")
    if sid:
        return sid
    sessions = []
    try:
        sessions = _get(conn, "/v1/sessions", timeout=15).get("sessions") or []
    except Exception:
        sessions = []
    cands = [x for x in sessions if str(x.get("title") or "").startswith("Niji Phone") and x.get("id")]
    if cands:
        sid = str(max(cands, key=lambda x: str(x.get("updated_at") or "")).get("id"))
    if not sid:
        r = _post(conn, "/v1/sessions", {"title": "Niji Phone"}, timeout=30)
        sid = str(r.get("id") or "")
    if not sid:
        raise RuntimeError("无法确定 Niji 主会话（bridge /v1/sessions 为空）")
    store.set_setting(conn, "niji_main_session_id", sid)
    return sid


def resolve_work_session(conn, refresh: bool = False) -> str:
    """Niji 工作会话（队列任务专用，独立于手机端用户聊天的 Niji 主会话）。

    同一 Niji 人格/SOP，但上下文只含队列任务（thread 上下文由 prompt 注入），
    不堵塞用户与 Niji 的实时聊天；累计轮数达 worker_session_max_turns 自动轮换。
    """
    sid = "" if refresh else store.get_setting(conn, "niji_work_session_id", "")
    try:
        sessions = _get(conn, "/v1/sessions", timeout=15).get("sessions") or []
    except Exception:
        sessions = []
    max_turns = store.get_setting_int(conn, "worker_session_max_turns", 20)
    current = next((x for x in sessions if str(x.get("id")) == sid), None) if sid else None
    if current is not None and max_turns > 0 and int(current.get("turns") or 0) >= max_turns:
        store.add_event(conn, "agent_session_rotated",
                        detail={"kind": "worker", "session": "work", "old": sid,
                                "turns": int(current.get("turns") or 0)})
        sid = ""
    if not sid:
        cands = [x for x in sessions if str(x.get("title") or "").startswith("Niji Work") and x.get("id")]
        if cands:
            cand = max(cands, key=lambda x: str(x.get("updated_at") or ""))
            if not (max_turns > 0 and int(cand.get("turns") or 0) >= max_turns):
                sid = str(cand["id"])
    if not sid:
        r = _post(conn, "/v1/sessions", {"title": "Niji Work"}, timeout=30)
        sid = str(r.get("id") or "")
    if not sid:
        raise RuntimeError("无法创建 Niji 工作会话")
    store.set_setting(conn, "niji_work_session_id", sid)
    return sid


def work_session_busy(conn) -> bool:
    try:
        sid = resolve_work_session(conn)
        busy = _get(conn, "/v1/busy", timeout=8).get("sessions") or []
        return sid in busy
    except Exception:
        return False


def main_agent_busy(conn) -> bool:
    return work_session_busy(conn)


def _call_worker_main(conn, thread_id: str, prompt: str, timeout: float) -> str:
    """worker 不起独立 subagent：任务交给 Niji 工作会话（Niji 人格 + inbox-reply SOP）。"""
    sid = resolve_work_session(conn)
    if work_session_busy(conn):
        raise MainAgentBusy("Niji 工作会话正忙（上一条任务还在跑/用户对话占用）")
    payload = {"session_id": sid, "text": prompt, "skill": "business/niji-studio/inbox-reply", "source": "queue"}
    try:
        r = _post(conn, "/v1/chat", payload, timeout=timeout)
        return str(r.get("text") or "")
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        store.set_setting(conn, "niji_work_session_id", "")
        sid = resolve_work_session(conn, refresh=True)
        payload["session_id"] = sid
        try:
            r = _post(conn, "/v1/chat", payload, timeout=timeout)
            return str(r.get("text") or "")
        except Exception:
            _cancel_bridge(conn, sid)
            raise
    except Exception:
        _cancel_bridge(conn, sid)
        raise


def _post(conn, path: str, payload: dict, timeout: float = 240) -> dict:
    url = _bridge_url(conn) + path
    headers = {"Content-Type": "application/json; charset=utf-8"}
    tok = _token()
    if tok:
        headers["X-Niji-Token"] = tok
    req = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers, method="POST",
    )
    with _OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def agent_enabled(conn) -> bool:
    return store.get_setting_bool(conn, "agent_enabled", False)


def paused(conn) -> bool:
    return store.get_setting_bool(conn, "paused", False)


def _session_keys(kind: str) -> tuple[str, str]:
    if kind not in ("triage", "worker"):
        raise ValueError(f"未知会话类型: {kind}（可选: triage, worker）")
    return f"agent_session_{kind}", f"agent_session_{kind}_calls"


def reset_session(conn, kind: str, reason: str = "manual") -> dict:
    """清除某类专用会话：下次调用会新建 bridge 会话（上下文清零）。"""
    key, ckey = _session_keys(kind)
    old = store.get_setting(conn, key, "")
    store.set_setting(conn, key, "")
    store.set_setting(conn, ckey, "0")
    if kind == "worker":
        conn.execute("UPDATE threads SET worker_session_id='', worker_session_calls=0")
        conn.commit()
    store.add_event(conn, "agent_session_reset",
                    detail={"kind": kind, "old": old, "reason": reason})
    return {"kind": kind, "old": old, "new": ""}


def _chat(conn, sid: str, prompt: str, timeout: float = 240) -> str:
    r = _post(conn, "/v1/chat", {"session_id": sid, "text": prompt, "source": "queue"}, timeout=timeout)
    return str(r.get("text") or "")


def _cancel_bridge(conn, sid: str) -> None:
    """客户端超时/断开时让 bridge 终止该会话的 claude -p，避免孤儿进程继续操作手机。"""
    if not sid:
        return
    try:
        _post(conn, "/v1/cancel", {"session_id": sid}, timeout=10)
    except Exception:  # noqa: BLE001
        pass


def _new_session(conn, title: str) -> str:
    r = _post(conn, "/v1/sessions", {"title": title}, timeout=30)
    sid = str(r.get("id") or "")
    if not sid:
        raise RuntimeError(f"创建 bridge 会话失败: {r}")
    return sid


def _ensure_thread_row(conn, thread_id: str) -> None:
    row = conn.execute("SELECT 1 FROM threads WHERE thread_id=?", (thread_id,)).fetchone()
    if row:
        return
    app, _, tkey = thread_id.partition(":")
    store.upsert_thread(conn, thread_id, app or "unknown", tkey or thread_id, title=thread_id)


def _call_worker_thread(conn, thread_id: str, prompt: str, timeout: float) -> str:
    """worker 按 thread_id 使用独立 bridge 会话（跨联系人/App 上下文隔离），达上限轮换。"""
    _ensure_thread_row(conn, thread_id)
    row = conn.execute(
        "SELECT worker_session_id, worker_session_calls FROM threads WHERE thread_id=?", (thread_id,)
    ).fetchone()
    sid = str(row["worker_session_id"] or "") if row else ""
    calls = int(row["worker_session_calls"] or 0) if row else 0
    max_calls = store.get_setting_int(conn, "agent_session_max_calls", 20)
    if sid and max_calls > 0 and calls >= max_calls:
        store.add_event(conn, "agent_session_rotated",
                        detail={"kind": "worker", "thread_id": thread_id, "old": sid, "calls": calls})
        sid = ""
        calls = 0
        conn.execute("UPDATE threads SET worker_session_id='', worker_session_calls=0 WHERE thread_id=?",
                     (thread_id,))
        conn.commit()
    if sid:
        try:
            text = _chat(conn, sid, prompt, timeout=timeout)
            conn.execute("UPDATE threads SET worker_session_calls=? WHERE thread_id=?", (calls + 1, thread_id))
            conn.commit()
            return text
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            sid = ""   # bridge 重启后会话丢了 → 重建
        except Exception:
            _cancel_bridge(conn, sid)
            raise
    sid = _new_session(conn, f"notify-queue-worker-{thread_id[:40]}")
    conn.execute("UPDATE threads SET worker_session_id=?, worker_session_calls=0 WHERE thread_id=?",
                 (sid, thread_id))
    conn.commit()
    try:
        text = _chat(conn, sid, prompt, timeout=timeout)
    except Exception:
        _cancel_bridge(conn, sid)
        raise
    conn.execute("UPDATE threads SET worker_session_calls=1 WHERE thread_id=?", (thread_id,))
    conn.commit()
    return text


def call_agent(conn, kind: str, prompt: str, timeout: float = 240,
               thread_id: str | None = None) -> str:
    """在专用持久会话里调一次 Niji；返回回复文本。kind=triage|worker。

    worker 传 thread_id 时按会话隔离独立 bridge 会话；triage 用全局专用会话。
    同一会话调用达到 agent_session_max_calls 后自动轮换（新建会话），防止上下文无限膨胀。
    """
    if kind == "worker" and thread_id:
        return _call_worker_main(conn, thread_id, prompt, timeout)
    key, ckey = _session_keys(kind)
    sid = store.get_setting(conn, key, "")
    calls = store.get_setting_int(conn, ckey, 0)
    max_calls = store.get_setting_int(conn, "agent_session_max_calls", 20)
    if sid and max_calls > 0 and calls >= max_calls:
        store.add_event(conn, "agent_session_rotated",
                        detail={"kind": kind, "old": sid, "calls": calls})
        sid = ""
        store.set_setting(conn, key, "")
        store.set_setting(conn, ckey, "0")
        calls = 0
    if sid:
        try:
            text = _chat(conn, sid, prompt, timeout=timeout)
            store.set_setting(conn, ckey, calls + 1)
            return text
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            sid = ""   # bridge 重启后会话丢了 → 重建
        except Exception:
            _cancel_bridge(conn, sid)
            raise
    sid = _new_session(conn, f"notify-queue-{kind}")
    store.set_setting(conn, key, sid)
    store.set_setting(conn, ckey, "0")
    try:
        text = _chat(conn, sid, prompt, timeout=timeout)
    except Exception:
        _cancel_bridge(conn, sid)
        raise
    store.set_setting(conn, ckey, "1")
    return text


def extract_json(text: str):
    """从模型回复里提取首个 JSON 值（容忍代码围栏/前后废话/角色口吻）。"""
    if not text:
        raise ValueError("空回复")
    s = text.strip()
    if "```" in s:
        parts = s.split("```")
        for p in parts:
            p = p.strip()
            if p.startswith("json"):
                p = p[4:].strip()
            if p and p[0] in "[{":
                s = p
                break
    try:
        return json.loads(s)
    except ValueError:
        pass
    starts = [i for i in (s.find("["), s.find("{")) if i >= 0]
    if not starts:
        raise ValueError("回复中未找到 JSON")
    start = min(starts)
    open_ch = s[start]
    close_ch = "]" if open_ch == "[" else "}"
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(s)):
        ch = s[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return json.loads(s[start:i + 1])
    raise ValueError("JSON 括号未闭合")
