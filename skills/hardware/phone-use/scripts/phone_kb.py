#!/usr/bin/env python3
"""phone-use RSI 知识库（快循环，仅标准库；技能零平台依赖）。

存储（运行数据，按 P1-8 不进 skill 目录；按 workspace_id/agent_id 分区）：
  .agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/knowledge/
    task/<subskill>.json      每个子 skill 自己的经验库（candidate/stable）
    common/facts.json         通用事实
    device/<model>.json       机型适配事实
    drafts/<name>/SKILL.md    新 App 子 skill 候选草案（待审核，不是正式 skill）
  .agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/approval.json
  .agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/learning/events.jsonl
  （Niji 默认 niji/niji-phone；scope 来自 backend 注入的 NIJI_MEMORY_WORKSPACE_ID/AGENT_ID）

机制沿用 PocketAgent phone-control（candidate → verified_count≥2 → stable，
冲突不覆盖，expire 留痕），但写入由受限 MCP 工具完成，不开放 PC 文件写权限。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
DEFAULT_REPO = Path(__file__).resolve().parents[4]
SCOPES = ("task", "common", "device")
SCOPE_PREFIX = {"task": "TAS", "common": "COM", "device": "DEV"}
APPROVAL_MODES = ("off", "ask", "auto_check", "auto")
DEFAULT_POLICY = {
    "phone-use": {
        "capture": "auto",
        "approval": "ask",
        "new_subskill": "ask",
        "max_auto_updates_per_day": 3,
        "require_frozen_eval": True,
    },
    "subskills": {},
    "knowledge": {
        "approval": "ask",
        "capture": "auto",
        "require_frozen_eval": False,
    },
}

_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_ID_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_URL_RE = re.compile(r"https?://\S+")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
_TOPIC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
_FM_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.S)
_OFFICIAL_RISKS = ("safe", "read", "send")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _today() -> str:
    return date.today().isoformat()


def _scope() -> tuple[str, str]:
    ws = str(os.environ.get("NIJI_MEMORY_WORKSPACE_ID") or "niji").strip()
    ag = str(os.environ.get("NIJI_MEMORY_AGENT_ID") or "niji-phone").strip()
    for name, value in (("workspace_id", ws), ("agent_id", ag)):
        if (not value or len(value) > 80 or value in (".", "..")
                or "/" in value or "\\" in value or "\x00" in value
                or any(ord(ch) < 32 for ch in value)):
            raise ValueError(f"invalid memory scope {name}: {value!r}")
    return ws, ag


def _data_dir() -> Path:
    env = os.environ.get("WB_PHONE_KB_DIR", "").strip()
    if env:
        return Path(env).expanduser().parent
    root = Path(os.environ.get("WB_WORKSPACE", "").strip() or DEFAULT_REPO)
    ws, ag = _scope()
    return root / ".agent" / "data" / "skills" / "hardware" / "phone-use" / "agents" / ws / ag


def _kb_dir() -> Path:
    env = os.environ.get("WB_PHONE_KB_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    return _data_dir() / "knowledge"


def _display_path(path: Path) -> str:
    root = Path(os.environ.get("WB_WORKSPACE", "").strip() or DEFAULT_REPO)
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return str(path)


def _approval_path() -> Path:
    env = os.environ.get("WB_PHONE_APPROVAL_FILE", "").strip()
    return Path(env).expanduser() if env else _data_dir() / "approval.json"


def _events_path() -> Path:
    env = os.environ.get("WB_PHONE_LEARNING_EVENTS", "").strip()
    return Path(env).expanduser() if env else _data_dir() / "learning" / "events.jsonl"


def _drafts_dir() -> Path:
    return _kb_dir() / "drafts"


def _subskills_dir() -> Path:
    env = os.environ.get("WB_PHONE_SUBSKILLS_DIR", "").strip()
    return Path(env).expanduser() if env else SKILL_DIR / "subskills"


@contextmanager
def _lock():
    """串行化 JSON 读改写（同机多进程调用）。"""
    path = _kb_dir() / ".lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import fcntl
    except Exception:
        yield
        return
    with open(path, "a+", encoding="utf-8") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        except OSError:
            yield
            return
        try:
            yield
        finally:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass


def _clean(raw: object, max_len: int, multiline: bool = False) -> str:
    s = str(raw or "")
    s = "".join(ch for ch in s if ch == "\n" or ch == "\t" or ord(ch) >= 32)
    s = _PHONE_RE.sub("[phone]", s)
    s = _EMAIL_RE.sub("[email]", s)
    s = _ID_RE.sub("[id]", s)
    s = _URL_RE.sub("[url]", s)
    if not multiline:
        s = re.sub(r"\s+", " ", s)
    else:
        s = re.sub(r"[ \t]+", " ", s)
        s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()[:max_len]


def _slug(name: str, what: str = "name") -> str:
    s = (name or "").strip().lower()
    if not _SLUG_RE.match(s):
        raise ValueError(f"非法{what}：{name!r}（只允许小写字母/数字/短横线，2-40 字符）")
    return s


def _topic(scope: str, topic: str | None, subskill: str | None) -> str:
    if scope == "common":
        return "facts"
    raw = (topic or subskill or "").strip()
    if not _TOPIC_RE.match(raw):
        raise ValueError(f"非法 topic：{raw!r}")
    return raw


def _file_for(scope: str, topic: str) -> Path:
    if scope not in SCOPES:
        raise ValueError(f"scope 必须是 {SCOPES}")
    if scope == "common":
        return _kb_dir() / "common" / "facts.json"
    return _kb_dir() / scope / f"{_slug(topic, 'topic')}.json"


def _load_list(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save_list(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _all_files() -> list[tuple[str, str, Path]]:
    out: list[tuple[str, str, Path]] = []
    for scope in SCOPES:
        d = _kb_dir() / scope
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")):
            out.append((scope, p.stem, p))
    return out


def _find(entry_id: str, subskill: str | None = None) -> tuple[Path, list[dict], dict] | None:
    """按 id 查条目。KB id 按子 skill/主题各自编号（不同文件可重号），
    传 subskill 时只在该子 skill 内查找；不传且命中多个时拒绝猜测。"""
    eid = (entry_id or "").strip()
    sub = (subskill or "").strip()
    hits: list[tuple[Path, list[dict], dict]] = []
    for _scope, _topic_name, path in _all_files():
        entries = _load_list(path)
        for e in entries:
            if e.get("id") != eid:
                continue
            era = str(e.get("subskill") or e.get("topic") or "").strip()
            if sub and era != sub:
                continue
            hits.append((path, entries, e))
    if not hits:
        return None
    if not sub and len({str(e.get("subskill") or e.get("topic") or "") for _, _, e in hits}) > 1:
        where = sorted({str(e.get("subskill") or e.get("topic") or "?") for _, _, e in hits})
        raise ValueError(f"条目 id {eid} 在多个子 skill 中重复：{', '.join(where)}；请指定 subskill")
    return hits[0]


def _next_id(entries: list[dict], scope: str) -> str:
    pre = f"KB-{SCOPE_PREFIX[scope]}-"
    n = 0
    for e in entries:
        m = re.match(re.escape(pre) + r"(\d+)$", str(e.get("id") or ""))
        if m:
            n = max(n, int(m.group(1)))
    return f"{pre}{n + 1:03d}"


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _similar(a: str, b: str) -> bool:
    wa = set(re.findall(r"[a-z0-9_]+|[一-鿿]{1,2}", (a or "").lower()))
    wb = set(re.findall(r"[a-z0-9_]+|[一-鿿]{1,2}", (b or "").lower()))
    if not wa or not wb:
        return False
    return len(wa & wb) / len(wa | wb) > 0.6


def _tokens(text: str) -> set[str]:
    out: set[str] = set()
    t = (text or "").lower()
    for w in re.findall(r"[a-z0-9_]+", t):
        if len(w) >= 2:
            out.add(w)
    for seq in re.findall(r"[一-鿿]+", t):
        if len(seq) == 1:
            out.add(seq)
        else:
            out.update(seq[i:i + 2] for i in range(len(seq) - 1))
    return out


# ---------- knowledge ----------

def add_entry(subskill: str | None, problem: str, solution: str, detail: str = "",
              conditions: dict | None = None, tags: list[str] | None = None,
              scope: str = "task", topic: str | None = None,
              source: dict | None = None, emit_event: bool = True) -> dict:
    if scope not in SCOPES:
        raise ValueError(f"scope 必须是 {SCOPES}")
    sub = _slug(subskill, "subskill") if (subskill or "").strip() else None
    if scope == "task" and not sub:
        raise ValueError("task 作用域需要 subskill")
    topic_name = _topic(scope, topic, sub)
    problem_s = _clean(problem, 240)
    solution_s = _clean(solution, 360)
    detail_s = _clean(detail, 2400, multiline=True)
    if not problem_s or not solution_s:
        raise ValueError("problem 和 solution 不能为空")
    cond: dict[str, str] = {}
    for k, v in (conditions or {}).items():
        if k in ("device", "os", "app", "version", "resolution"):
            val = _clean(v, 80)
            if val:
                cond[k] = val
    tag_list = []
    for t in (tags or []):
        s = _clean(t, 24)
        if s and s not in tag_list:
            tag_list.append(s)
    src = dict(source or {})
    src = {
        "skill": sub or _clean(src.get("skill"), 40) or "phone-use",
        "session": _clean(src.get("session"), 80) or _today(),
        "turn": _clean(src.get("turn"), 80) or "",
    }
    path = _file_for(scope, topic_name)
    with _lock():
        entries = _load_list(path)
        for old in entries:
            if (_norm(old.get("problem_l0")) == _norm(problem_s)
                    and _norm(old.get("solution_l0")) == _norm(solution_s)):
                return {"entry": old, "dedup": True, "path": str(path.relative_to(_kb_dir()))}
        conflict = next((old.get("id") for old in entries
                         if old.get("confidence") == "stable"
                         and _similar(old.get("problem_l0", ""), problem_s)), None)
        now = _now_iso()
        entry = {
            "id": _next_id(entries, scope),
            "scope": scope,
            "topic": topic_name,
            "subskill": sub,
            "problem_l0": problem_s,
            "solution_l0": solution_s,
            "detail_l1": detail_s,
            "conditions": cond,
            "tags": tag_list,
            "source": src,
            "confidence": "candidate",
            "verified_count": 0,
            "failed_count": 0,
            "status": "unverified",
            "last_verified": None,
            "created": now,
            "updated": now,
        }
        if conflict:
            entry["conflicts_with"] = conflict
        entries.append(entry)
        _save_list(path, entries)
    event = record_event("knowledge_add", {
        "subskill": sub or topic_name, "scope": scope, "id": entry["id"],
        "confidence": entry["confidence"],
        "summary": f"{entry['problem_l0']} ⇒ {entry['solution_l0']}"[:240],
    }) if emit_event else None
    return {"entry": entry, "dedup": False, "conflict_with": conflict,
            "event": event, "approval": get_approval(sub or "phone-use")}


def query_entries(query: str = "", subskill: str | None = None,
                  scopes: list[str] | tuple[str, ...] | None = None,
                  include_candidates: bool = True, limit: int = 8,
                  include_expired: bool = False, include_detail: bool = False) -> list[dict]:
    qtext = (query or "").strip().lower()
    q_tokens = _tokens(qtext)
    sub = (subskill or "").strip().lower()
    scope_set = set(scopes or SCOPES)
    hits: list[tuple[float, dict]] = []
    for scope, _topic_name, path in _all_files():
        if scope not in scope_set:
            continue
        for e in _load_list(path):
            if not include_expired and e.get("status") == "expired":
                continue
            if sub and (e.get("subskill") or e.get("topic") or "").lower() != sub:
                continue
            conf = e.get("confidence")
            if not include_candidates and conf != "stable":
                continue
            hay = " ".join([
                str(e.get("problem_l0") or ""), str(e.get("solution_l0") or ""),
                str(e.get("detail_l1") or "") if qtext else "",
                str(e.get("topic") or ""), str(e.get("subskill") or ""),
                " ".join(e.get("tags") or []), " ".join((e.get("conditions") or {}).values()),
            ]).lower()
            score = 0.0
            if qtext:
                if qtext in hay:
                    score += 6.0
                if q_tokens:
                    hay_tokens = _tokens(hay)
                    score += 2.0 * len(q_tokens & hay_tokens)
                if score <= 0:
                    continue
            else:
                score = 1.0
            # stable 优先、验证次数多优先（仅用于同分排序）
            score += 0.4 if conf == "stable" else 0.0
            score += min(int(e.get("verified_count") or 0), 5) * 0.05
            item = {
                "id": e.get("id"), "scope": e.get("scope"), "topic": e.get("topic"),
                "subskill": e.get("subskill"), "problem_l0": e.get("problem_l0"),
                "solution_l0": e.get("solution_l0"), "confidence": conf,
                "verified_count": e.get("verified_count", 0), "status": e.get("status"),
                "conditions": e.get("conditions") or {}, "tags": e.get("tags") or [],
            }
            if include_detail:
                item["detail_l1"] = e.get("detail_l1", "")
            hits.append((score, item))
    hits.sort(key=lambda x: (-x[0], x[1]["confidence"] != "stable",
                              -int(x[1].get("verified_count") or 0), str(x[1]["id"])))
    return [h[1] for h in hits[: max(1, min(int(limit or 8), 50))]]


def show_entry(entry_id: str, subskill: str | None = None) -> dict | None:
    hit = _find(entry_id, subskill)
    return hit[2] if hit else None


def verify_entry(entry_id: str, success: bool = True, note: str = "",
                 subskill: str | None = None) -> dict:
    hit = _find(entry_id, subskill)
    if hit is None:
        raise ValueError(f"未找到知识条目：{entry_id}")
    path, entries, e = hit
    target_sub = str(e.get("subskill") or e.get("topic") or "").strip()
    note_s = _clean(note, 240)
    promoted = False
    with _lock():
        # 重新读，避免并发覆盖；同文件内按 id+subskill 精确定位
        entries = _load_list(path)
        e = next((x for x in entries if x.get("id") == entry_id
                  and str(x.get("subskill") or x.get("topic") or "").strip() == target_sub), None)
        if e is None:
            raise ValueError(f"未找到知识条目：{entry_id}")
        e["updated"] = _now_iso()
        if success:
            e["verified_count"] = int(e.get("verified_count") or 0) + 1
            e["last_verified"] = _today()
            if e["verified_count"] >= 2 and e.get("confidence") != "stable":
                e["confidence"] = "stable"
                e["status"] = "verified"
                promoted = True
            elif e.get("confidence") == "stable":
                e["status"] = "verified"
        else:
            e["failed_count"] = int(e.get("failed_count") or 0) + 1
            e["last_failed"] = _today()
        if note_s:
            e["verify_note"] = note_s
        _save_list(path, entries)
    event = record_event("knowledge_verify", {
        "subskill": e.get("subskill") or e.get("topic"), "id": entry_id,
        "success": bool(success), "verified_count": e.get("verified_count", 0),
        "confidence": e.get("confidence"), "promoted": promoted,
    })
    return {"entry": e, "promoted": promoted, "event": event,
            "approval": get_approval(e.get("subskill") or "phone-use")}


def expire_entry(entry_id: str, reason: str = "", subskill: str | None = None) -> dict:
    hit = _find(entry_id, subskill)
    if hit is None:
        raise ValueError(f"未找到知识条目：{entry_id}")
    path, _entries, _e = hit
    target_sub = str(_e.get("subskill") or _e.get("topic") or "").strip()
    with _lock():
        entries = _load_list(path)
        e = next((x for x in entries if x.get("id") == entry_id
                  and str(x.get("subskill") or x.get("topic") or "").strip() == target_sub), None)
        if e is None:
            raise ValueError(f"未找到知识条目：{entry_id}")
        e["status"] = "expired"
        e["updated"] = _now_iso()
        if reason:
            e["detail_l1"] = (str(e.get("detail_l1") or "").rstrip()
                              + f"\n[过期原因] {_clean(reason, 200)}").strip()
        _save_list(path, entries)
    return {"entry": e}


def list_entries(scope: str | None = None, confidence: str | None = None,
                 subskill: str | None = None) -> list[dict]:
    out = []
    for sc, _topic_name, path in _all_files():
        if scope and sc != scope:
            continue
        for e in _load_list(path):
            if confidence and e.get("confidence") != confidence:
                continue
            if subskill and (e.get("subskill") or e.get("topic")) != subskill:
                continue
            out.append(e)
    return out


# ---------- approval / events / drafts ----------

def _merge_policy(raw: dict) -> dict:
    policy = {"phone-use": dict(DEFAULT_POLICY["phone-use"]), "subskills": {},
              "knowledge": dict(DEFAULT_POLICY["knowledge"])}
    if isinstance(raw, dict):
        base = raw.get("phone-use")
        if isinstance(base, dict):
            policy["phone-use"].update(base)
            for k in ("capture", "approval", "new_subskill"):
                if policy["phone-use"].get(k) not in (("auto", "ask") if k == "capture" else APPROVAL_MODES):
                    policy["phone-use"][k] = DEFAULT_POLICY["phone-use"][k]
        subs = raw.get("subskills")
        if isinstance(subs, dict):
            for name, item in subs.items():
                if isinstance(item, dict) and item.get("approval") in APPROVAL_MODES:
                    policy["subskills"][str(name)] = dict(item)
        kn = raw.get("knowledge")
        if isinstance(kn, dict):
            policy["knowledge"].update(kn)
            if policy["knowledge"].get("approval") not in APPROVAL_MODES:
                policy["knowledge"]["approval"] = DEFAULT_POLICY["knowledge"]["approval"]
    return policy


def load_policy() -> dict:
    try:
        raw = json.loads(_approval_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    return _merge_policy(raw)


def get_approval(subskill: str | None = None) -> dict:
    policy = load_policy()
    base = dict(policy["phone-use"])
    sub = (subskill or "").strip().lower()
    if sub == "knowledge":
        out = dict(policy["knowledge"])
        out["source"] = "knowledge"
        out["subskill"] = "knowledge"
        return out
    if sub and sub in policy["subskills"]:
        base.update(policy["subskills"][sub])
        base["source"] = "subskill"
    else:
        base["source"] = "phone-use"
    base["subskill"] = sub or "phone-use"
    return base


def set_approval(subskill: str | None, mode: str, approved_by: str = "user",
                 field: str = "approval") -> dict:
    mode = (mode or "").strip().lower()
    if mode not in APPROVAL_MODES:
        raise ValueError(f"mode 必须是 {APPROVAL_MODES}")
    field = (field or "approval").strip().lower()
    if field not in ("approval", "new_subskill"):
        raise ValueError("field 必须是 approval 或 new_subskill")
    sub = (subskill or "").strip().lower()
    if sub and sub != "phone-use":
        _slug(sub, "subskill")
    policy = load_policy()
    if field == "new_subskill":
        policy["phone-use"]["new_subskill"] = mode
        policy["phone-use"]["new_subskill_granted_by"] = _clean(approved_by, 40) or "user"
        policy["phone-use"]["new_subskill_granted_at"] = _now_iso()
    elif sub == "knowledge":
        policy["knowledge"]["approval"] = mode
        policy["knowledge"]["granted_by"] = _clean(approved_by, 40) or "user"
        policy["knowledge"]["granted_at"] = _now_iso()
    elif not sub or sub == "phone-use":
        policy["phone-use"]["approval"] = mode
        policy["phone-use"]["granted_by"] = _clean(approved_by, 40) or "user"
        policy["phone-use"]["granted_at"] = _now_iso()
    else:
        policy["subskills"][sub] = {
            "approval": mode,
            "granted_by": _clean(approved_by, 40) or "user",
            "granted_at": _now_iso(),
        }
    path = _approval_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(policy, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return get_approval(sub or "phone-use")


def record_event(kind: str, data: dict | None = None) -> dict:
    path = _events_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now().astimezone()
    rec = {
        "ts": now.isoformat(timespec="seconds"),
        "id": f"LE-{now:%Y%m%d-%H%M%S}-{os.getpid()}",
        "kind": _clean(kind, 60) or "event",
    }
    for k, v in (data or {}).items():
        if k in ("ts", "id", "kind"):
            continue
        rec[k] = v
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def list_events(limit: int = 20, kind: str | None = None) -> list[dict]:
    path = _events_path()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out: list[dict] = []
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and (not kind or rec.get("kind") == kind):
            out.append(rec)
    return out[-max(1, min(int(limit or 20), 200)):]


def _split_frontmatter(text: str) -> tuple[dict, str]:
    m = _FM_RE.match(text or "")
    if not m:
        return {}, text or ""
    meta: dict = {}
    for line in m.group(1).splitlines():
        s = line.strip()
        if not s or s.startswith("#") or ":" not in s:
            continue
        k, v = s.split(":", 1)
        meta[k.strip()] = v.strip().strip("\"'")
    return meta, (text or "")[m.end():]


def _parse_fm_list(raw) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    s = str(raw).strip()
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1]
    return [x.strip().strip("\"'") for x in re.split(r"[,，]", s) if x.strip()]


def _fmt_fm_list(items: list[str]) -> str:
    return "[" + ", ".join(items) + "]" if items else "[]"


def _steps_text(steps) -> str:
    if isinstance(steps, list):
        lines = []
        for i, s in enumerate(steps, 1):
            t = _clean(s, 500)
            if t:
                lines.append(f"{i}. {t}")
        return "\n".join(lines)
    return _clean(steps, 4000, multiline=True)


def save_draft(name: str, description: str, steps, pitfalls="", apps=None,
               source: dict | None = None) -> dict:
    slug = _slug(name, "subskill name")
    desc = _clean(description, 300)
    if not desc:
        raise ValueError("description 不能为空")
    apps_list = [_clean(a, 40) for a in (apps or []) if _clean(a, 40)]
    if isinstance(apps, str):
        apps_list = [_clean(a, 40) for a in re.split(r"[,，\s]+", apps) if _clean(a, 40)]
    steps_s = _steps_text(steps)
    pitfalls_s = _steps_text(pitfalls)
    d = _drafts_dir() / slug
    d.mkdir(parents=True, exist_ok=True)
    now = _now_iso()
    ws, ag = _scope()
    meta = {
        "name": slug, "description": desc, "apps": apps_list,
        "status": "draft", "created": now, "risk": "review",
        "source": {
            "skill": "phone-use", "workspace_id": ws, "agent_id": ag,
            "session": _clean((source or {}).get("session"), 80) or _today(),
        },
    }
    md = (
        "---\n"
        f"name: {slug}\n"
        f"description: {desc}\n"
        f"apps: [{', '.join(apps_list) if apps_list else '*' }]\n"
        "aliases: []\n"
        "triggers: []\n"
        "intent: [operate]\n"
        "risk: review\n"
        f"knowledge_in: {_display_path(_kb_dir() / 'task' / f'{slug}.json')}\n"
        f"knowledge_out: {_display_path(_kb_dir() / 'task' / f'{slug}.json')}（candidate）\n"
        "---\n\n"
        f"# {slug} — 候选操作草稿（待审核）\n\n"
        f"{desc}\n\n"
        "> 状态：draft。不是正式子 skill；需仓库侧审核/真机复盘、补齐独立 evals"
        "（evals/test.jsonl + evals/runner.py）并用 "
        f"`python3 scripts/phone_kb.py promote-draft {slug} --risk safe|read|send --confirm` "
        "晋升到 `skills/hardware/phone-use/subskills/` 并自动重建索引。\n\n"
        "## 步骤\n\n"
        f"{steps_s or '（待补充，按真机操作复盘整理）'}\n\n"
        "## 失败处理 / 边界\n\n"
        f"{pitfalls_s or '- 只读/只操作前先读屏确认；失败回报用户，不盲点。'}\n\n"
        "## 写回知识库\n\n"
        "- 任务中遇到新坑/验证有效 → `mcp__localfiles__phone_skill` "
        f"`action=knowledge_add`（subskill={slug}）或 `knowledge_verify`。\n"
        "- 只写通用 UI 操作事实，不写联系人、聊天正文、验证码、账号等隐私内容。\n"
    )
    (d / "SKILL.md").write_text(md, encoding="utf-8")
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                                  encoding="utf-8")
    event = record_event("new_subskill_draft", {
        "subskill": slug, "draft": f"drafts/{slug}/SKILL.md",
        "workspace_id": ws, "agent_id": ag,
        "summary": f"新 App 操作草稿：{desc}"[:240],
    })
    return {"draft": f"drafts/{slug}/SKILL.md", "meta": meta, "event": event,
            "approval": get_approval(slug)}


def set_draft_risk(name: str, risk: str) -> dict:
    """仓库维护动作：人工审核后给草案定级 risk（safe/read/send）；不暴露给手机 MCP。"""
    slug = _slug(name, "subskill name")
    risk = (risk or "").strip().lower()
    if risk not in _OFFICIAL_RISKS:
        raise ValueError(f"risk 必须是 {'/'.join(_OFFICIAL_RISKS)}")
    d = _drafts_dir() / slug
    md_path = d / "SKILL.md"
    meta_path = d / "meta.json"
    if not md_path.is_file():
        raise ValueError(f"未找到草案：drafts/{slug}/SKILL.md")
    text = md_path.read_text(encoding="utf-8")
    m = _FM_RE.match(text)
    if not m:
        raise ValueError("草案缺少 frontmatter")
    body = text[m.end():]
    fm_lines = m.group(1).splitlines()
    out_lines: list[str] = []
    replaced = False
    for ln in fm_lines:
        if re.match(r"^\s*risk\s*:", ln):
            out_lines.append(f"risk: {risk}")
            replaced = True
        else:
            out_lines.append(ln)
    if not replaced:
        out_lines.append(f"risk: {risk}")
    md_path.write_text("---\n" + "\n".join(out_lines) + "\n---\n" + body, encoding="utf-8")
    meta: dict = {}
    if meta_path.is_file():
        try:
            loaded = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                meta = loaded
        except (OSError, ValueError):
            pass
    meta["risk"] = risk
    meta["risk_set_at"] = _now_iso()
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    event = record_event("draft_risk_set", {"subskill": slug, "risk": risk})
    return {"ok": True, "name": slug, "risk": risk, "event": event}


EXP_HEADER = """# experience · 已验证 gene 列表

> 由 merge 过 retained-gain 门禁后写入；条目必带 because（EV 出处），无出处 gene 不存在。
> 格式：- id / if / then / because / added_in
"""


def _run_draft_evals(draft_dir: Path) -> dict:
    """新 subskill 晋升前必须通过自己的独立 evals（冻结考卷/runner）。"""
    evals = draft_dir / "evals"
    suite = evals / "test.jsonl"
    runner = evals / "runner.py"
    if not suite.is_file() or not runner.is_file():
        raise ValueError("草案缺少独立 evals：需 evals/test.jsonl + evals/runner.py（补考卷/runner 后再晋升）")
    cases: list[dict] = []
    for ln in suite.read_text(encoding="utf-8", errors="replace").splitlines():
        if not ln.strip():
            continue
        try:
            case = json.loads(ln)
        except json.JSONDecodeError:
            raise ValueError("草案 evals/test.jsonl 含非法 JSON 行") from None
        if not isinstance(case, dict) or not case.get("id"):
            raise ValueError("草案 evals/test.jsonl 的 case 缺 id")
        cases.append(case)
    if not cases:
        raise ValueError("草案 evals/test.jsonl 为空考卷")
    passed = 0
    for case in cases:
        timeout = float(case.get("timeout_s") or 30)
        fd, case_path = tempfile.mkstemp(prefix="phone-subskill-case-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(case, fh, ensure_ascii=False)
            try:
                cp = subprocess.run(
                    [sys.executable, str(runner), case_path, str(draft_dir)],
                    capture_output=True, text=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                raise ValueError(f"草案独立 evals 超时：{case.get('id')}") from None
            lines = (cp.stdout or "").strip().splitlines()
            verdict = None
            if lines:
                try:
                    verdict = json.loads(lines[-1])
                except json.JSONDecodeError:
                    verdict = None
            if not isinstance(verdict, dict) or not isinstance(verdict.get("passed"), bool):
                raise ValueError(
                    f"草案独立 evals 输出非法：{case.get('id')} exit={cp.returncode} "
                    f"{(cp.stdout or cp.stderr or '')[:160]!r}")
            if not verdict["passed"]:
                raise ValueError(
                    f"草案独立 evals 未通过：{case.get('id')} "
                    f"score={verdict.get('score')} {str(verdict.get('detail') or '')[:160]}")
            passed += 1
        finally:
            Path(case_path).unlink(missing_ok=True)
    return {"cases": len(cases), "passed": passed}


def promote_draft(name: str, confirm: bool = False, risk: str = "",
                  aliases: str | list | None = None,
                  triggers: str | list | None = None,
                  approved_by: str = "user", force: bool = False) -> dict:
    """把已审核草案晋升为正式子 skill（仓库维护动作，必须显式确认）。"""
    slug = _slug(name, "subskill name")
    d = _drafts_dir() / slug
    md_path = d / "SKILL.md"
    meta_path = d / "meta.json"
    if not md_path.is_file():
        raise ValueError(f"未找到草案：drafts/{slug}/SKILL.md")
    if not confirm:
        raise ValueError("晋升正式子 skill 需要人工审核确认：加 --confirm")
    risk = (risk or "").strip().lower()
    if risk not in _OFFICIAL_RISKS:
        raise ValueError(f"晋升需要显式指定 --risk {'/'.join(_OFFICIAL_RISKS)}（审核后定级）")
    text = md_path.read_text(encoding="utf-8")
    fm, body = _split_frontmatter(text)
    if fm.get("name") and fm.get("name") != slug:
        raise ValueError(f"草案 name 与目录不一致：{fm.get('name')!r} != {slug!r}")
    desc = _clean(fm.get("description") or "", 300)
    if not desc:
        raise ValueError("草案缺少 description")
    if "## 步骤" not in body or "（待补充" in body:
        raise ValueError("草案缺少可执行步骤（或仍是待补充占位），不能晋升")
    eval_result = _run_draft_evals(d)
    target_dir = _subskills_dir() / slug
    target_md = target_dir / "SKILL.md"
    if target_md.exists() and not force:
        raise ValueError(f"正式子 skill 已存在：subskills/{slug}/SKILL.md（覆盖需 --force）")
    apps = _parse_fm_list(fm.get("apps", "")) or ["*"]
    alias_list = (_parse_fm_list(aliases) if aliases is not None
                  else _parse_fm_list(fm.get("aliases", "")))
    trigger_list = (_parse_fm_list(triggers) if triggers is not None
                    else _parse_fm_list(fm.get("triggers", "")))
    intent_list = _parse_fm_list(fm.get("intent", "")) or ["operate"]
    lines: list[str] = []
    replaced_title = False
    for line in body.strip().splitlines():
        s = line.strip()
        if s.startswith("> 状态：draft") or s.startswith("> 状态:draft"):
            continue
        if s.startswith(f"# {slug} — 候选操作草稿"):
            lines.append(f"# {slug} — {desc}")
            replaced_title = True
            continue
        lines.append(line)
    out_body = "\n".join(lines).strip()
    if not replaced_title:
        out_body = f"# {slug} — {desc}\n\n{out_body}"
    task_rel = _display_path(_kb_dir() / "task" / f"{slug}.json")
    ki = f"{task_rel} + common/facts.json"
    ko = f"{task_rel}（candidate）"
    official = (
        "---\n"
        f"name: {slug}\n"
        f"description: {desc}\n"
        f"apps: {_fmt_fm_list(apps)}\n"
        f"aliases: {_fmt_fm_list(alias_list)}\n"
        f"triggers: {_fmt_fm_list(trigger_list)}\n"
        f"intent: {_fmt_fm_list(intent_list)}\n"
        f"risk: {risk}\n"
        f"knowledge_in: {ki}\n"
        f"knowledge_out: {ko}\n"
        "---\n\n"
        f"{out_body}\n"
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    target_md.write_text(official, encoding="utf-8")
    # 独立 evals 随子 skill 一起进入正式目录（self-evolve 可立即冻结/评估）
    if (d / "evals").is_dir():
        shutil.copytree(d / "evals", target_dir / "evals", dirs_exist_ok=True)
    if not (target_dir / "manifest.json").exists():
        manifest = {
            "name": slug, "version": "0.1.0", "kind": "subskill", "domain": "hardware",
            "requires": {"tools": ["python3"], "mcp": [], "devices": [], "env": []},
            "check": {"cmd": "true", "timeout": 10},
            "provides": ["phone-use-subskill"], "domains": ["hardware"],
        }
        (target_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not (target_dir / "experience.md").exists():
        (target_dir / "experience.md").write_text(EXP_HEADER, encoding="utf-8")
    now = _now_iso()
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if not isinstance(meta, dict):
            meta = {}
    except (OSError, ValueError):
        meta = {}
    ws, ag = _scope()
    src = meta.get("source") if isinstance(meta.get("source"), dict) else {}
    meta.update({
        "name": slug, "status": "promoted", "risk": risk,
        "reviewed_by": _clean(approved_by, 40) or "user",
        "promoted_at": now, "promoted_to": f"subskills/{slug}/SKILL.md",
        "origin_workspace_id": src.get("workspace_id") or ws,
        "origin_agent_id": src.get("agent_id") or ag,
        "evals": eval_result,
    })
    tmp = meta_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(meta_path)
    index_rebuilt = False
    index_note = ""
    is_repo_target = target_dir.parent.resolve() == (SKILL_DIR / "subskills").resolve()
    if is_repo_target:
        try:
            cp = subprocess.run(
                [sys.executable, str(SKILL_DIR / "scripts" / "skill_index.py"), "build"],
                capture_output=True, text=True, timeout=30)
            index_rebuilt = cp.returncode == 0
            out_lines = (cp.stdout or cp.stderr or "").strip().splitlines()
            index_note = out_lines[-1] if out_lines else ""
        except Exception as exc:  # noqa: BLE001
            index_note = f"{type(exc).__name__}: {exc}"
    else:
        index_note = "目标非仓库 subskills 目录，跳过索引重建"
    event = record_event("subskill_promoted", {
        "subskill": slug, "risk": risk,
        "target": f"subskills/{slug}/SKILL.md",
        "evals": eval_result,
        "summary": f"草案晋升正式子 skill：{desc}"[:240],
    })
    ok = index_rebuilt if is_repo_target else True
    return {
        "ok": ok,
        "draft": f"drafts/{slug}/SKILL.md",
        "target": f"subskills/{slug}/SKILL.md",
        "evals": eval_result,
        "meta": meta, "index_rebuilt": index_rebuilt, "index": index_note,
        "event": event,
    }


# ---------- self test ----------

def selftest() -> int:
    import tempfile
    old = {k: os.environ.get(k) for k in
           ("WB_PHONE_KB_DIR", "WB_PHONE_APPROVAL_FILE", "WB_PHONE_LEARNING_EVENTS",
            "WB_PHONE_SUBSKILLS_DIR")}
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            os.environ["WB_PHONE_KB_DIR"] = str(root / "knowledge")
            os.environ["WB_PHONE_APPROVAL_FILE"] = str(root / "approval.json")
            os.environ["WB_PHONE_LEARNING_EVENTS"] = str(root / "learning" / "events.jsonl")
            os.environ["WB_PHONE_SUBSKILLS_DIR"] = str(root / "subskills")
            out = add_entry("wechat-chat", "微信搜索框点错", "点 Search 按钮",
                            detail="搜索与加号相邻；先屏幕树核对", tags=["微信", "坐标"],
                            conditions={"app": "wechat", "device": "MAR-LX3A"})
            e = out["entry"]
            assert e["id"] == "KB-TAS-001" and e["confidence"] == "candidate", e
            assert not out["dedup"]
            dup = add_entry("wechat-chat", "微信搜索框点错", "点 Search 按钮")
            assert dup["dedup"] and dup["entry"]["id"] == e["id"]
            hits = query_entries("微信 搜索", subskill="wechat-chat")
            assert hits and hits[0]["id"] == e["id"], hits
            assert show_entry(e["id"])["detail_l1"].startswith("搜索与加号")
            r1 = verify_entry(e["id"], True)
            assert r1["entry"]["verified_count"] == 1 and r1["entry"]["confidence"] == "candidate"
            r2 = verify_entry(e["id"], True)
            assert r2["promoted"] and r2["entry"]["confidence"] == "stable"
            assert r2["entry"]["status"] == "verified"
            priv = add_entry("wechat-chat", "手机号 13812345678 邮箱 a@b.com", "不要记录 13812345678")
            assert "[phone]" in priv["entry"]["problem_l0"]
            assert "[email]" in priv["entry"]["problem_l0"]
            assert "[phone]" in priv["entry"]["solution_l0"]
            draft = save_draft("meituan-check", "美团查店", ["launch_app", "screen_state"], "不下单", ["meituan"])
            assert (root / "knowledge" / draft["draft"]).is_file(), draft
            assert "meituan-check" in (root / "knowledge" / draft["draft"]).read_text(encoding="utf-8")
            for bad_kwargs in ({}, {"confirm": True}, {"confirm": True, "risk": "review"}):
                try:
                    promote_draft("meituan-check", **bad_kwargs)
                    raise AssertionError(f"promote 应该被拒绝：{bad_kwargs}")
                except ValueError:
                    pass
            draft_dir = d = root / "knowledge" / "drafts" / "meituan-check"
            rr = set_draft_risk("meituan-check", "read")
            assert rr["ok"] and "risk: read" in (draft_dir / "SKILL.md").read_text(encoding="utf-8")
            # 缺独立 evals：拒绝晋升
            try:
                promote_draft("meituan-check", confirm=True, risk="read")
                raise AssertionError("缺 evals 草案不应允许晋升")
            except ValueError as exc:
                assert "evals" in str(exc), exc
            evals_dir = draft_dir / "evals"
            evals_dir.mkdir(parents=True)
            runner_src = (
                "import json, sys\n"
                "case = json.load(open(sys.argv[1], encoding='utf-8'))\n"
                "ok = not str(case.get('id','')).startswith('FAIL')\n"
                "print(json.dumps({'passed': ok, 'score': 1.0 if ok else 0.0, 'detail': 'stub'}))\n")
            (evals_dir / "runner.py").write_text(runner_src, encoding="utf-8")
            (evals_dir / "test.jsonl").write_text(
                json.dumps({"id": "FAIL-001"}, ensure_ascii=False) + "\n", encoding="utf-8")
            try:
                promote_draft("meituan-check", confirm=True, risk="read")
                raise AssertionError("evals 失败草案不应允许晋升")
            except ValueError as exc:
                assert "未通过" in str(exc), exc
            (evals_dir / "test.jsonl").write_text(
                json.dumps({"id": "OK-001"}, ensure_ascii=False) + "\n", encoding="utf-8")
            promoted = promote_draft("meituan-check", confirm=True, risk="read",
                                     aliases="美团,查店", triggers=["查店"], approved_by="tester")
            assert promoted["ok"] and promoted["meta"]["status"] == "promoted", promoted
            assert promoted["evals"] == {"cases": 1, "passed": 1}, promoted
            assert not promoted["index_rebuilt"]
            assert (root / "subskills" / "meituan-check" / "evals" / "runner.py").is_file()
            assert (root / "subskills" / "meituan-check" / "manifest.json").is_file()
            assert (root / "subskills" / "meituan-check" / "experience.md").is_file()
            sub_md = root / "subskills" / "meituan-check" / "SKILL.md"
            sub_text = sub_md.read_text(encoding="utf-8")
            assert "risk: read" in sub_text and "候选操作草稿" not in sub_text, sub_text
            assert "1. launch_app" in sub_text and "不下单" in sub_text
            assert "aliases: [美团, 查店]" in sub_text and "triggers: [查店]" in sub_text
            try:
                promote_draft("meituan-check", confirm=True, risk="read")
                raise AssertionError("重复晋升应被拒绝")
            except ValueError:
                pass
            assert promote_draft("meituan-check", confirm=True, risk="read", force=True)["ok"]
            save_draft("empty-steps", "空步骤草案", "", "", [])
            try:
                promote_draft("empty-steps", confirm=True, risk="safe")
                raise AssertionError("空步骤草案不应允许晋升")
            except ValueError:
                pass
            assert get_approval("wechat-chat")["approval"] == "ask"
            set_approval("wechat-chat", "auto", "user")
            assert get_approval("wechat-chat")["approval"] == "auto"
            assert get_approval("bilibili-search")["approval"] == "ask"
            assert get_approval("knowledge")["approval"] == "ask"
            set_approval("knowledge", "auto_check", "user")
            assert get_approval("knowledge")["approval"] == "auto_check"
            set_approval("knowledge", "ask", "user")
            assert get_approval("knowledge")["approval"] == "ask"
            assert get_approval("phone-use")["new_subskill"] == "ask"
            set_approval("phone-use", "auto_check", "user", field="new_subskill")
            assert get_approval("phone-use")["new_subskill"] == "auto_check"
            set_approval("phone-use", "ask", "user", field="new_subskill")
            assert get_approval("phone-use")["new_subskill"] == "ask"
            ev = list_events(50)
            assert any(x["kind"] == "new_subskill_draft" for x in ev)
            assert any(x["kind"] == "subskill_promoted" for x in ev)
            assert any(x["kind"] == "knowledge_verify" for x in ev)
            expire_entry(e["id"], "App 改版")
            assert show_entry(e["id"])["status"] == "expired"
            assert not query_entries("微信 搜索")  # expired excluded by default
        print("phone_kb self-test: PASS (add/dedup/query/verify->stable/privacy/draft/promote/approval/events/expire)")
        return 0
    except Exception as exc:
        print(f"phone_kb self-test: FAIL: {type(exc).__name__}: {exc}")
        return 1
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# ---------- CLI ----------

def _out(obj) -> int:
    print(json.dumps(obj, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="phone_kb", description="phone-use RSI 知识库")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("add")
    p.add_argument("--subskill", required=True)
    p.add_argument("--problem", required=True)
    p.add_argument("--solution", required=True)
    p.add_argument("--detail", default="")
    p.add_argument("--conditions", default="{}")
    p.add_argument("--tags", default="")
    p.add_argument("--scope", default="task", choices=SCOPES)
    p.add_argument("--topic", default="")
    p.add_argument("--session", default="")
    p.add_argument("--no-event", action="store_true")

    p = sub.add_parser("query")
    p.add_argument("text", nargs="?", default="")
    p.add_argument("--subskill", default="")
    p.add_argument("--limit", type=int, default=8)
    p.add_argument("--candidates", action="store_true", default=True)
    p.add_argument("--detail", action="store_true")

    p = sub.add_parser("show")
    p.add_argument("id")
    p.add_argument("--subskill", default="")

    p = sub.add_parser("verify")
    p.add_argument("id")
    p.add_argument("--fail", action="store_true")
    p.add_argument("--note", default="")
    p.add_argument("--subskill", default="")

    p = sub.add_parser("expire")
    p.add_argument("id")
    p.add_argument("--reason", default="")
    p.add_argument("--subskill", default="")

    p = sub.add_parser("list")
    p.add_argument("--scope", choices=SCOPES)
    p.add_argument("--confidence", choices=("candidate", "stable"))
    p.add_argument("--subskill")

    p = sub.add_parser("draft-skill")
    p.add_argument("--name", required=True)
    p.add_argument("--description", required=True)
    p.add_argument("--steps", default="")
    p.add_argument("--pitfalls", default="")
    p.add_argument("--apps", default="")
    p.add_argument("--session", default="")

    p = sub.add_parser("promote-draft")
    p.add_argument("name")
    p.add_argument("--confirm", action="store_true")
    p.add_argument("--risk", default="")
    p.add_argument("--aliases", default=None)
    p.add_argument("--triggers", default=None)
    p.add_argument("--approved-by", default="user")
    p.add_argument("--force", action="store_true")

    p = sub.add_parser("draft-risk")
    p.add_argument("name")
    p.add_argument("--risk", required=True, choices=_OFFICIAL_RISKS)

    p = sub.add_parser("approval-get")
    p.add_argument("--subskill", default="")

    p = sub.add_parser("approval-set")
    p.add_argument("--subskill", default="phone-use")
    p.add_argument("--mode", required=True, choices=APPROVAL_MODES)
    p.add_argument("--approved-by", default="user")
    p.add_argument("--field", default="approval", choices=("approval", "new_subskill"))

    p = sub.add_parser("events")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--kind", default="")

    sub.add_parser("selftest")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "add":
            cond = json.loads(args.conditions or "{}")
            tags = [x.strip() for x in re.split(r"[,，]", args.tags) if x.strip()]
            return _out(add_entry(args.subskill, args.problem, args.solution, args.detail,
                                  cond, tags, scope=args.scope, topic=args.topic or None,
                                  source={"session": args.session} if args.session else None,
                                  emit_event=not args.no_event))
        if args.cmd == "query":
            return _out({"ok": True, "query": args.text,
                         "items": query_entries(args.text, args.subskill or None,
                                                limit=args.limit,
                                                include_detail=args.detail)})
        if args.cmd == "show":
            e = show_entry(args.id, args.subskill or None)
            return _out({"ok": bool(e), "entry": e} if e else {"ok": False, "error": f"未找到 {args.id}"})
        if args.cmd == "verify":
            return _out({"ok": True, **verify_entry(args.id, success=not args.fail, note=args.note,
                                                    subskill=args.subskill or None)})
        if args.cmd == "expire":
            return _out({"ok": True, **expire_entry(args.id, args.reason, subskill=args.subskill or None)})
        if args.cmd == "list":
            return _out({"ok": True, "items": list_entries(args.scope, args.confidence, args.subskill)})
        if args.cmd == "draft-skill":
            steps = args.steps
            pitfalls = args.pitfalls
            try:
                if steps.strip().startswith("["):
                    steps = json.loads(steps)
                if pitfalls.strip().startswith("["):
                    pitfalls = json.loads(pitfalls)
            except ValueError:
                pass
            apps = [x.strip() for x in re.split(r"[,，\s]+", args.apps) if x.strip()]
            return _out({"ok": True, **save_draft(args.name, args.description, steps,
                                                   pitfalls, apps,
                                                   source={"session": args.session} if args.session else None)})
        if args.cmd == "promote-draft":
            out = promote_draft(args.name, confirm=args.confirm, risk=args.risk,
                                aliases=args.aliases, triggers=args.triggers,
                                approved_by=args.approved_by, force=args.force)
            print(json.dumps(out, ensure_ascii=False))
            return 0 if out.get("ok") else 1
        if args.cmd == "draft-risk":
            return _out(set_draft_risk(args.name, args.risk))
        if args.cmd == "approval-get":
            return _out({"ok": True, "approval": get_approval(args.subskill or None)})
        if args.cmd == "approval-set":
            return _out({"ok": True, "approval": set_approval(
                args.subskill, args.mode, args.approved_by, field=args.field)})
        if args.cmd == "events":
            return _out({"ok": True, "items": list_events(args.limit, args.kind or None)})
        if args.cmd == "selftest":
            return selftest()
    except (ValueError, AssertionError) as exc:
        return _out({"ok": False, "error": str(exc)}) or 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
