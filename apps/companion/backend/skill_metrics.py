"""skill / subskill 运行指标埋点（JSONL 原始事件）。

存储：.agent/data/logs/skill_metrics.jsonl（只追加、一行一事件；不记正文/截图/隐私）
报表：skill_metrics_report.py 读取后按 skill/subskill/source 聚合；
      JSONL 负责原始事实，聚合表现在报告时计算，不做二级数据库缓存。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DEFAULT_LOG = REPO / ".agent" / "data" / "logs" / "skill_metrics.jsonl"
_LOCK = threading.Lock()

PROBE_TOOLS = {
    "mcp__pocketmcp__screen_state", "mcp__pocketmcp__take_screenshot",
    "mcp__pocketmcp__device_info", "mcp__pocketmcp__list_apps",
    "mcp__pocketmcp__accessibility_control", "mcp__localfiles__read_file",
    "mcp__localfiles__read_image",
}

_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_ID_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_URL_RE = re.compile(r"https?://\S+")


def metrics_log_path() -> Path:
    env = os.environ.get("WB_SKILL_METRICS_LOG", "").strip()
    return Path(env).expanduser() if env else DEFAULT_LOG


def _sanitize_error(raw: object) -> str:
    s = str(raw or "")
    s = _PHONE_RE.sub("[phone]", s)
    s = _EMAIL_RE.sub("[email]", s)
    s = _ID_RE.sub("[id]", s)
    s = _URL_RE.sub("[url]", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:160]


def log_event(kind: str, **fields) -> None:
    rec = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "epoch_ms": int(time.time() * 1000),
        "kind": kind,
        **fields,
    }
    try:
        path = metrics_log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with _LOCK:
            with path.open("a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        pass


def _input_hash(inp: object) -> str:
    try:
        raw = json.dumps(inp if isinstance(inp, dict) else {}, sort_keys=True,
                         ensure_ascii=False, default=str)
    except Exception:
        raw = str(inp)
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:12]


def _is_phone_tool(name: str) -> bool:
    return name.startswith("mcp__pocketmcp__") or name.endswith("phone_skill") or name.endswith("__phone_skill")


class TurnTracker:
    """记录一轮对话/任务内的工具事件与汇总，供 bridge 调用。"""

    def __init__(self, turn: str, session_id: str, source: str = "api",
                 skill: str = "", backend: str = ""):
        self.turn = str(turn or "")
        self.session_id = str(session_id or "")
        self.source = str(source or "api")
        self.skill = str(skill or "")
        self.backend = str(backend or "")
        self.active_subskill = ""
        self.phone_tools = 0
        self.tool_calls = 0
        self.tool_errors = 0
        self.retries = 0
        self.repeat_calls = 0
        self.knowledge_actions: list[str] = []
        self.pending: dict[str, dict] = {}
        self.seen: dict[str, int] = {}
        self._seq = 0
        self._t0 = time.monotonic()

    def _phone_skill_action(self, inp: dict, name: str) -> tuple[str, str]:
        action = ""
        sub = self.active_subskill
        if name.endswith("phone_skill") or name.endswith("__phone_skill"):
            action = str(inp.get("action") or "index").strip().lower()
            if action == "show":
                nm = str(inp.get("name") or "").strip().lower()
                if nm:
                    self.active_subskill = nm
                sub = nm or self.active_subskill
            elif action == "knowledge_add":
                nm = str(inp.get("subskill") or "").strip().lower()
                if nm:
                    self.active_subskill = nm
                sub = nm or self.active_subskill
            elif action == "draft_skill":
                nm = str(inp.get("name") or "").strip().lower()
                sub = f"draft:{nm}" if nm else self.active_subskill
            elif action in ("knowledge_query", "knowledge_verify", "approval_get", "approval_set"):
                nm = str(inp.get("subskill") or "").strip().lower()
                if nm:
                    sub = nm
            else:
                sub = self.active_subskill
        return action, sub

    def _skill_for(self, name: str) -> str:
        if _is_phone_tool(name):
            return "phone-use"
        return self.skill or "other"

    def on_tool_call(self, data: dict, now_ms: int | None = None) -> None:
        name = str(data.get("name") or "")
        inp = data.get("input") if isinstance(data.get("input"), dict) else {}
        action, sub = self._phone_skill_action(inp, name)
        key = name + "|" + _input_hash(inp)
        n = self.seen.get(key, 0) + 1
        self.seen[key] = n
        is_probe = name in PROBE_TOOLS
        retry_index = 0
        if n > 1:
            self.repeat_calls += 1
            if not is_probe:
                self.retries += 1
                retry_index = n - 1
        self.tool_calls += 1
        if name.startswith("mcp__pocketmcp__"):
            self.phone_tools += 1
        self._seq += 1
        tid = str(data.get("id") or f"{name}#{self._seq}")
        self.pending[tid] = {
            "id": tid,
            "name": name,
            "tool_action": action,
            "input_hash": _input_hash(inp),
            "subskill": sub,
            "retry_index": retry_index,
            "is_probe": is_probe,
            "start_ms": now_ms,
        }

    def on_tool_result(self, data: dict, now_ms: int | None = None) -> None:
        tid = str(data.get("tool_use_id") or "")
        rec = self.pending.pop(tid, None)
        if rec is None:
            return
        ok = not bool(data.get("is_error"))
        if not ok:
            self.tool_errors += 1
        dur = None
        if now_ms is not None and rec.get("start_ms") is not None:
            dur = max(0, int(now_ms) - int(rec["start_ms"]))
        action = rec.get("tool_action") or ""
        sub = rec.get("subskill") or ""
        if action:
            self.knowledge_actions.append(f"{action}:{sub or '-'}:{'ok' if ok else 'err'}")
        log_event(
            "skill_tool",
            turn=self.turn, session=self.session_id, source=self.source,
            skill=self._skill_for(rec["name"]), subskill=sub,
            tool=rec["name"], tool_action=action,
            ok=ok, is_error=not ok,
            error=_sanitize_error(data.get("content") or "") if not ok else "",
            duration_ms=dur, retry_index=rec.get("retry_index", 0),
            input_hash=rec.get("input_hash", ""), is_probe=bool(rec.get("is_probe")),
        )

    def finish(self, status: str, done: bool, error: str = "",
               duration_ms: int | None = None) -> None:
        # 没等到 tool_result 的调用也记一条（ok=None，不伪装成功/失败）
        for rec in self.pending.values():
            log_event(
                "skill_tool",
                turn=self.turn, session=self.session_id, source=self.source,
                skill=self._skill_for(rec["name"]), subskill=rec.get("subskill") or "",
                tool=rec["name"], tool_action=rec.get("tool_action") or "",
                ok=None, is_error=False, error="no_tool_result",
                duration_ms=None, retry_index=rec.get("retry_index", 0),
                input_hash=rec.get("input_hash", ""), is_probe=bool(rec.get("is_probe")),
            )
        self.pending.clear()
        is_phone = bool(self.phone_tools or self.knowledge_actions or self.active_subskill)
        skill = "phone-use" if is_phone else (self.skill or "other")
        if self.skill and self.skill.startswith("business/"):
            skill = self.skill
        subskill = self.active_subskill or ("generic" if is_phone else "")
        if duration_ms is None:
            duration_ms = round((time.monotonic() - self._t0) * 1000)
        log_event(
            "skill_run",
            turn=self.turn, session=self.session_id, source=self.source,
            skill=skill, subskill=subskill, backend=self.backend,
            status=status, done=bool(done), success=(status == "done"),
            error=_sanitize_error(error) if error else "",
            tool_calls=self.tool_calls, tool_errors=self.tool_errors,
            retries=self.retries, repeat_calls=self.repeat_calls,
            duration_ms=int(duration_ms),
            knowledge_actions=self.knowledge_actions[:20],
        )


def selftest() -> int:
    import tempfile
    old = os.environ.get("WB_SKILL_METRICS_LOG")
    try:
        with tempfile.TemporaryDirectory() as td:
            os.environ["WB_SKILL_METRICS_LOG"] = str(Path(td) / "skill_metrics.jsonl")
            tr = TurnTracker("t1", "s1", source="niji", backend="test")
            tr.on_tool_call({"id": "1", "name": "mcp__localfiles__phone_skill",
                             "input": {"action": "show", "name": "wechat-chat"}}, 10)
            tr.on_tool_result({"tool_use_id": "1", "is_error": False}, 20)
            tr.on_tool_call({"id": "2", "name": "mcp__pocketmcp__tap",
                             "input": {"text": "Search"}}, 30)
            tr.on_tool_result({"tool_use_id": "2", "is_error": True,
                               "content": "element not found 13812345678"}, 60)
            tr.on_tool_call({"id": "3", "name": "mcp__pocketmcp__tap",
                             "input": {"text": "Search"}}, 70)
            tr.on_tool_result({"tool_use_id": "3", "is_error": False}, 90)
            tr.finish("done", True, duration_ms=100)
            rows = [json.loads(x) for x in Path(os.environ["WB_SKILL_METRICS_LOG"]).read_text().splitlines() if x.strip()]
            runs = [r for r in rows if r["kind"] == "skill_run"]
            tools = [r for r in rows if r["kind"] == "skill_tool"]
            assert len(runs) == 1 and runs[0]["subskill"] == "wechat-chat"
            assert runs[0]["tool_calls"] == 3 and runs[0]["tool_errors"] == 1 and runs[0]["retries"] == 1, runs
            assert any("[phone]" in r["error"] for r in tools), tools
            assert all("text" not in r for r in tools)
        print("skill_metrics self-test: PASS")
        return 0
    except Exception as exc:
        print(f"skill_metrics self-test: FAIL: {type(exc).__name__}: {exc}")
        return 1
    finally:
        if old is None:
            os.environ.pop("WB_SKILL_METRICS_LOG", None)
        else:
            os.environ["WB_SKILL_METRICS_LOG"] = old


if __name__ == "__main__":
    import sys
    raise SystemExit(selftest() if len(sys.argv) > 1 and sys.argv[1] == "selftest" else print(__doc__) or 0)
