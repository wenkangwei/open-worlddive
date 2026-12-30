#!/usr/bin/env python3
"""Knowledge candidate validation gate: inbox/memory → validate → review → canonical knowledge/.

Pipeline:
  1. scan: ingest candidates from
       - knowledge/inbox/organized/*-note.md (default; optional --include-raw)
       - .agent/data/runtime/memory/memory.sqlite (optional --include-memory)
     and run deterministic checks: provenance, completeness, privacy/secrets,
     duplicate against canonical knowledge/ + approved/promoted candidates.
  2. list/show: inspect status (ready/needs_review/rejected/duplicate/approved/promoted).
  3. approve/reject: explicit review (or --auto only for ready with zero warnings).
  4. promote [--apply] [--commit]: write approved candidate into canonical
     knowledge/ (default dest knowledge/kb/notes/), update manifest, optionally
     git commit --only the new file (never push). Dry-run by default.

Manifest DB: .agent/data/runtime/knowledge/knowledge_gate.sqlite (runtime, gitignored).
Exit codes: 0 ok; 1 error; 2 no candidates/approved rows where required.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_REPO = HERE.parent
ALLOWED_KNOWLEDGE_DIRS = {"persona", "blogger", "marketing", "orgs", "pm", "kb", "rubrics", "sops", "assets"}

_SECRET_RE = [
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]{16,}"),
    re.compile(r"(?i)\b(?:api[_-]?key|password|passwd|secret|token)\b\s*[:=]\s*[\"']?[^\s\"']{6,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
]
_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_ID_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PRIVATE_HINT_RE = re.compile(r"(?:聊天记录|联系人|私聊|com\.tencent\.mm|微信随手记|私密|验证码|转账|红包)", re.I)
_TEST_HINT_RE = re.compile(r"(?:^|[：:\s])(?:测试|试玩|demo|sim-test)(?:$|[：:\s])|example\.com/test", re.I)
_INTERNAL_PATH_RE = re.compile(r"(?:\.agent/|/home/[A-Za-z0-9_]+/|/mnt/[a-z]/|secrets/)", re.I)
_PRIVATE_URL_RE = re.compile(r"^https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)", re.I)


def _repo(value: str | None = None) -> Path:
    return Path(value or os.environ.get("WB_REPO") or DEFAULT_REPO).expanduser().resolve()


def _now() -> float:
    return time.time()


def _iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or _now()).astimezone().isoformat(timespec="seconds")


def _strip_quotes(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def parse_frontmatter(text: str) -> tuple[dict, str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text.strip()
    fm: dict = {}
    key = ""
    end = None
    for i, ln in enumerate(lines[1:], 1):
        if ln.strip() == "---":
            end = i
            break
        m_item = re.match(r"^\s*-\s+(.*)$", ln)
        if m_item and key:
            if not isinstance(fm.get(key), list):
                fm[key] = []
            fm[key].append(_strip_quotes(m_item.group(1)))
            continue
        if ":" not in ln:
            continue
        k, _, v = ln.partition(":")
        key = k.strip()
        v = v.strip()
        if v in ("", "null", "~"):
            fm[key] = None
        elif v.startswith("[") and v.endswith("]"):
            fm[key] = [_strip_quotes(x) for x in v[1:-1].split(",") if x.strip()]
        else:
            fm[key] = _strip_quotes(v)
    if end is None:
        return {}, text.strip()
    body = "\n".join(lines[end + 1:]).strip()
    return fm, body


def _norm_title(s: str) -> str:
    return re.sub(r"[\W_]+", "", (s or "").lower())


def _norm_url(s: str) -> str:
    u = (s or "").strip().lower()
    u = re.sub(r"^https?://", "", u)
    u = u.rstrip("/")
    return u


def _slug(text: str, limit: int = 48) -> str:
    seg = re.sub(r"\s+", " ", (text or "").strip())[:limit]
    slug = re.sub(r"[^0-9A-Za-z一-鿿]+", "-", seg).strip("-")
    return slug or "note"


def _quote(v: object) -> str:
    return json.dumps(str(v or ""), ensure_ascii=False)


def _tags_list(v: object) -> list[str]:
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()][:30]
    if isinstance(v, str) and v.strip():
        return [x.strip() for x in re.split(r"[,，]", v) if x.strip()][:30]
    return []


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _tokens(text: str) -> set[str]:
    """ASCII words + CJK bigrams for lightweight similarity/retrieval."""
    t = (text or "").lower()
    out: set[str] = set()
    for w in re.findall(r"[a-z0-9_]{2,}", t):
        out.add(w)
    for seq in re.findall(r"[\u4e00-\u9fff]+", t):
        if len(seq) == 1:
            out.add(seq)
        else:
            out.update(seq[i:i + 2] for i in range(len(seq) - 1))
    return out


def _parse_date(s: str) -> str:
    m = re.match(r"(\d{4}-\d{2}-\d{2})", str(s or ""))
    return m.group(1) if m else ""


class Gate:
    def __init__(self, repo: Path):
        self.repo = repo
        self.knowledge = repo / "knowledge"
        self.db_path = repo / ".agent" / "data" / "runtime" / "knowledge" / "knowledge_gate.sqlite"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            pass
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS candidates (
                    id TEXT PRIMARY KEY,
                    source TEXT NOT NULL DEFAULT '',
                    source_path TEXT NOT NULL DEFAULT '',
                    content_hash TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    title_norm TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL DEFAULT '',
                    url_norm TEXT NOT NULL DEFAULT '',
                    source_app TEXT NOT NULL DEFAULT '',
                    collected TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    body TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'ready',
                    checks_json TEXT NOT NULL DEFAULT '[]',
                    warnings_json TEXT NOT NULL DEFAULT '[]',
                    failures_json TEXT NOT NULL DEFAULT '[]',
                    dest_path TEXT NOT NULL DEFAULT '',
                    reviewer TEXT NOT NULL DEFAULT '',
                    review_note TEXT NOT NULL DEFAULT '',
                    commit_hash TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    promoted_at REAL
                );
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    ts TEXT NOT NULL,
                    source TEXT NOT NULL,
                    scanned INTEGER NOT NULL,
                    ready INTEGER NOT NULL,
                    needs_review INTEGER NOT NULL,
                    rejected INTEGER NOT NULL,
                    duplicate INTEGER NOT NULL,
                    details_json TEXT NOT NULL DEFAULT '{}'
                );
                """
            )
            conn.commit()
        finally:
            conn.close()

    # ---------- canonical index ----------

    def canonical_index(self) -> dict:
        idx = {"urls": {}, "titles": {}, "hashes": {}, "token_sets": []}
        if not self.knowledge.is_dir():
            return idx
        for p in sorted(self.knowledge.rglob("*.md")):
            rel = p.relative_to(self.repo).as_posix()
            if rel.startswith("knowledge/inbox/"):
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            fm, body = parse_frontmatter(text)
            t = _norm_title(str(fm.get("title") or ""))
            u = _norm_url(str(fm.get("url") or ""))
            h = _sha(body)
            if t:
                idx["titles"].setdefault(t, rel)
            if u:
                idx["urls"].setdefault(u, rel)
            if h:
                idx["hashes"].setdefault(h, rel)
            toks = _tokens(body[:6000])
            if len(toks) >= 10:
                idx["token_sets"].append((rel, toks))
        return idx

    # ---------- ingestion ----------

    def _candidate_from_note(self, path: Path, source: str, raw_path: Path | None = None) -> dict | None:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        fm, body = parse_frontmatter(text)
        title = str(fm.get("title") or "").strip()
        if not title:
            first = next((re.sub(r"^#+\s*", "", ln).strip()
                          for ln in body.splitlines() if ln.strip() and not ln.lstrip().startswith("![")), "")
            title = first[:120]
        url = str(fm.get("url") or "").strip()
        if url.lower() in ("null", "none", "~"):
            url = ""
        source_app = str(fm.get("source") or "").strip()
        collected = str(fm.get("collected") or "").strip()
        tags = _tags_list(fm.get("tags"))
        image = str(fm.get("image") or "").strip()
        rel = path.relative_to(self.repo).as_posix()
        content_hash = _sha(f"{title}\n{url}\n{body}")
        return {
            "id": "kn-" + content_hash[:12],
            "source": source,
            "source_path": rel,
            "content_hash": content_hash,
            "title": title,
            "url": url,
            "source_app": source_app,
            "collected": collected,
            "tags": tags,
            "body": body,
            "image": image,
            "raw_path": raw_path.relative_to(self.repo).as_posix() if raw_path else "",
        }

    def _candidates_from_inbox(self, include_raw: bool) -> list[dict]:
        inbox = self.knowledge / "inbox"
        out: list[dict] = []
        seen_raw: set[Path] = set()
        org = inbox / "organized"
        if org.is_dir():
            for p in sorted(org.glob("*-note.md")):
                stem = p.name[:-len("-note.md")]
                raw = inbox / "raw" / f"{stem}.md"
                raw_p = raw if raw.is_file() else None
                if raw_p:
                    seen_raw.add(raw_p)
                c = self._candidate_from_note(p, "inbox:organized", raw_p)
                if c:
                    out.append(c)
        if include_raw and (inbox / "raw").is_dir():
            for p in sorted((inbox / "raw").glob("*.md")):
                if p in seen_raw:
                    continue
                c = self._candidate_from_note(p, "inbox:raw")
                if c:
                    out.append(c)
        return out

    def _candidates_from_memory(self) -> list[dict]:
        db = self.repo / ".agent" / "data" / "runtime" / "memory" / "memory.sqlite"
        if not db.is_file():
            return []
        out: list[dict] = []
        try:
            conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT * FROM memories WHERE status = 'active'
                   AND kind NOT IN ('working') ORDER BY updated_at DESC LIMIT 500""").fetchall()
            conn.close()
        except sqlite3.Error:
            return []
        for r in rows:
            content = str(r["content"] or "").strip()
            if not content:
                continue
            title = str(r["key"] or "").strip() or re.sub(r"\s+", " ", content)[:80]
            tags = []
            try:
                t = json.loads(r["tags"] or "[]")
                tags = [str(x) for x in t if isinstance(t, str)] if isinstance(t, list) else []
            except (ValueError, TypeError):
                pass
            content_hash = _sha(f"{title}\n\n{content}")
            out.append({
                "id": "kn-" + content_hash[:12],
                "source": "memory",
                "source_path": f".agent/data/runtime/memory/memory.sqlite#{r['id']}",
                "content_hash": content_hash,
                "title": title,
                "url": "",
                "source_app": f"agent-memory:{r['workspace_id']}/{r['agent_id']}",
                "collected": _iso(float(r["created_at"] or 0)),
                "tags": tags,
                "body": content,
                "image": "",
                "raw_path": "",
            })
        return out

    # ---------- validation ----------

    def validate(self, cand: dict, canonical: dict, conn: sqlite3.Connection | None = None) -> dict:
        checks: list[dict] = []
        warnings: list[str] = []
        failures: list[str] = []

        def add(name: str, ok: bool, severity: str, detail: str = "") -> None:
            checks.append({"name": name, "ok": bool(ok), "severity": severity, "detail": detail})
            if not ok:
                if severity == "hard":
                    failures.append(f"{name}: {detail}" if detail else name)
                elif severity == "warn":
                    warnings.append(f"{name}: {detail}" if detail else name)

        title = str(cand.get("title") or "").strip()
        body = str(cand.get("body") or "").strip()
        source = str(cand.get("source_app") or "").strip()
        url = str(cand.get("url") or "").strip()
        tags = _tags_list(cand.get("tags"))
        image = str(cand.get("image") or "")

        add("title", len(title) >= 2, "hard", f"len={len(title)}")
        plain_body = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", body).strip()
        add("body", len(plain_body) >= 60, "hard", f"chars={len(plain_body)}")
        add("provenance", bool(source or url or cand.get("source")), "hard", "source/url 至少一项")
        if url:
            ok_url = bool(re.match(r"^https?://\S+$", url, re.I))
            add("url_valid", ok_url, "hard", url[:120])
            add("url_public", not _PRIVATE_URL_RE.match(url), "hard", url[:120])
        else:
            checks.append({"name": "url_valid", "ok": True, "severity": "hard", "detail": "无 url（仅来源 App）"})

        scan_text = "\n".join([title, body, source, url, image])
        secret_hit = next((p.pattern for p in _SECRET_RE if p.search(scan_text)), "")
        add("privacy_secret", not secret_hit, "hard", "疑似密钥/token/密码" if secret_hit else "ok")
        phone_hit = bool(_PHONE_RE.search(scan_text))
        email_hit = bool(_EMAIL_RE.search(scan_text))
        id_hit = bool(_ID_RE.search(scan_text))
        add("privacy_pii", not (phone_hit or email_hit or id_hit), "hard",
            "疑似手机号/邮箱/身份证" if (phone_hit or email_hit or id_hit) else "ok")

        if _PRIVATE_HINT_RE.search("\n".join([title, body, source])):
            add("privacy_private_context", False, "warn", "疑似聊天/联系人/私密上下文，需人工确认")
        if not tags:
            add("tags", False, "warn", "缺少 tags")
        if _TEST_HINT_RE.search("\n".join([title, source, url])):
            add("test_content", False, "warn", "疑似测试/demo 内容")
        if _INTERNAL_PATH_RE.search(scan_text):
            add("internal_paths", False, "warn", "包含内部路径/密钥目录")
        if "knowledge/inbox/" in scan_text:
            add("inbox_asset", False, "warn", "引用 gitignored 的 knowledge/inbox 资源")
        if cand.get("source") == "inbox:raw":
            add("organized_note", False, "warn", "仅有 raw，需确认整理/人工审阅")

        # Raw fidelity: organized note should share meaningful tokens/url with paired raw.
        raw_rel = str(cand.get("raw_path") or cand.get("raw_rel") or "").strip()
        if raw_rel:
            raw_file = self.repo / raw_rel
            if raw_file.is_file():
                try:
                    raw_text = raw_file.read_text(encoding="utf-8", errors="replace")
                    raw_fm, raw_body = parse_frontmatter(raw_text)
                    ctoks = _tokens(title + "\n" + plain_body)
                    rtoks = _tokens(raw_text)
                    overlap = (len(ctoks & rtoks) / max(1, len(ctoks))) if ctoks else 0.0
                    if ctoks and overlap < 0.25:
                        add("raw_fidelity", False, "warn", f"overlap={overlap:.2f}")
                    raw_url = str(raw_fm.get("url") or "").strip()
                    if raw_url and url and _norm_url(raw_url) != _norm_url(url):
                        add("raw_url_match", False, "warn", f"raw={raw_url[:80]}")
                except OSError:
                    pass

        # Duplicate against canonical knowledge/ (exact url/title/hash, then near-duplicate tokens).
        tn, un, h = _norm_title(title), _norm_url(url), cand.get("content_hash", "")
        dup_of = ""
        dup_kind = ""
        if un and un in canonical["urls"]:
            dup_of, dup_kind = canonical["urls"][un], "url"
        elif tn and tn in canonical["titles"]:
            dup_of, dup_kind = canonical["titles"][tn], "title"
        elif h and h in canonical["hashes"]:
            dup_of, dup_kind = canonical["hashes"][h], "content_hash"
        if not dup_of and len(_tokens(plain_body)) >= 10:
            ct = _tokens(plain_body[:6000])
            best, best_rel = 0.0, ""
            for rel, rt in canonical.get("token_sets", []):
                inter = len(ct & rt)
                if not inter:
                    continue
                jac = inter / max(1, len(ct | rt))
                if jac > best:
                    best, best_rel = jac, rel
            if best >= 0.82:
                dup_of, dup_kind = best_rel, f"near_duplicate:{best:.2f}"
        if not dup_of and conn is not None and cand.get("id"):
            try:
                row = conn.execute(
                    """SELECT id, dest_path, source_path FROM candidates
                       WHERE id != ? AND status IN ('approved','promoted')
                       AND ((? != '' AND url_norm = ?) OR (? != '' AND title_norm = ?)
                            OR (? != '' AND content_hash = ?)) LIMIT 1""",
                    (cand["id"], un, un, tn, tn, h, h)).fetchone()
                if row is not None:
                    dup_of = row["dest_path"] or row["source_path"] or row["id"]
            except sqlite3.Error:
                pass
        checks.append({
            "name": "duplicate", "ok": not dup_of, "severity": "dedupe",
            "detail": f"duplicate_of={dup_of} ({dup_kind})" if dup_of else "ok",
        })

        if failures:
            status = "rejected"
        elif dup_of:
            status = "duplicate"
        elif warnings:
            status = "needs_review"
        else:
            status = "ready"
        return {"status": status, "checks": checks, "warnings": warnings, "failures": failures,
                "duplicate_of": dup_of}

    # ---------- scan ----------

    def scan(self, *, include_raw: bool = False, include_memory: bool = False) -> dict:
        candidates = self._candidates_from_inbox(include_raw)
        if include_memory:
            candidates.extend(self._candidates_from_memory())
        canonical = self.canonical_index()
        conn = self._connect()
        counts = {"scanned": 0, "ready": 0, "needs_review": 0, "rejected": 0, "duplicate": 0}
        details: list[dict] = []
        now = _now()
        try:
            for c in candidates:
                counts["scanned"] += 1
                existing = conn.execute("SELECT * FROM candidates WHERE id = ?", (c["id"],)).fetchone()
                v = self.validate(c, canonical, conn)
                status = v["status"]
                if existing is not None and existing["content_hash"] == c["content_hash"] \
                        and existing["status"] in ("approved", "promoted"):
                    status = existing["status"]
                dest_path = existing["dest_path"] if existing is not None else ""
                reviewer = existing["reviewer"] if existing is not None else ""
                review_note = existing["review_note"] if existing is not None else ""
                commit_hash = existing["commit_hash"] if existing is not None else ""
                promoted_at = existing["promoted_at"] if existing is not None else None
                if existing is not None and existing["content_hash"] != c["content_hash"]:
                    dest_path, reviewer, review_note, commit_hash, promoted_at = "", "", "", "", None
                counts[status] = counts.get(status, 0) + 1
                tags_json = json.dumps(_tags_list(c.get("tags")), ensure_ascii=False)
                conn.execute(
                    """INSERT INTO candidates
                       (id, source, source_path, content_hash, title, title_norm, url, url_norm,
                        source_app, collected, tags_json, body, status, checks_json, warnings_json,
                        failures_json, dest_path, reviewer, review_note, commit_hash,
                        created_at, updated_at, promoted_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(id) DO UPDATE SET
                        source=excluded.source, source_path=excluded.source_path,
                        content_hash=excluded.content_hash, title=excluded.title,
                        title_norm=excluded.title_norm, url=excluded.url, url_norm=excluded.url_norm,
                        source_app=excluded.source_app, collected=excluded.collected,
                        tags_json=excluded.tags_json, body=excluded.body, status=excluded.status,
                        checks_json=excluded.checks_json, warnings_json=excluded.warnings_json,
                        failures_json=excluded.failures_json, dest_path=excluded.dest_path,
                        reviewer=excluded.reviewer, review_note=excluded.review_note,
                        commit_hash=excluded.commit_hash, updated_at=excluded.updated_at,
                        promoted_at=excluded.promoted_at""",
                    (c["id"], c["source"], c["source_path"], c["content_hash"], c["title"], _norm_title(c["title"]),
                     c["url"], _norm_url(c["url"]), c["source_app"], c["collected"], tags_json,
                     c["body"], status, json.dumps(v["checks"], ensure_ascii=False),
                     json.dumps(v["warnings"], ensure_ascii=False),
                     json.dumps(v["failures"], ensure_ascii=False),
                     dest_path, reviewer, review_note, commit_hash,
                     existing["created_at"] if existing is not None else now, now, promoted_at),
                )
                details.append({"id": c["id"], "status": status, "title": c["title"],
                                "source": c["source"], "warnings": v["warnings"],
                                "failures": v["failures"], "duplicate_of": v["duplicate_of"]})
            run_id = f"kg-{datetime.now():%Y%m%d-%H%M%S%f}"
            conn.execute(
                "INSERT INTO runs(id, ts, source, scanned, ready, needs_review, rejected, duplicate, details_json)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (run_id, _iso(), "inbox+memory" if include_memory else "inbox",
                 counts["scanned"], counts["ready"], counts["needs_review"],
                 counts["rejected"], counts["duplicate"], json.dumps(details, ensure_ascii=False)))
            conn.commit()
        finally:
            conn.close()
        return {"ok": True, **counts, "details": details}

    # ---------- queries / review ----------

    def _row(self, row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        for k in ("tags_json", "checks_json", "warnings_json", "failures_json"):
            key = k.replace("_json", "")
            try:
                d[key] = json.loads(d.get(k) or "[]")
            except ValueError:
                d[key] = []
        # convenience aliases
        d["tags"] = d.get("tags_json") if isinstance(d.get("tags_json"), list) else d.get("tags", [])
        return d

    def list(self, *, status: str | None = None, limit: int = 100) -> list[dict]:
        conn = self._connect()
        try:
            sql = "SELECT * FROM candidates"
            params: list = []
            if status:
                sql += " WHERE status = ?"
                params.append(status)
            sql += " ORDER BY updated_at DESC LIMIT ?"
            params.append(max(1, min(int(limit or 100), 500)))
            out = []
            for r in conn.execute(sql, params).fetchall():
                d = self._row(r) or {}
                d.pop("body", None)
                out.append(d)
            return out
        finally:
            conn.close()

    def get(self, cid: str) -> dict | None:
        conn = self._connect()
        try:
            return self._row(conn.execute("SELECT * FROM candidates WHERE id = ?", (cid,)).fetchone())
        finally:
            conn.close()

    def approve(self, cid: str, *, reviewer: str = "user", note: str = "", auto: bool = False) -> dict:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM candidates WHERE id = ?", (cid,)).fetchone()
            if row is None:
                raise ValueError(f"candidate 不存在：{cid}")
            if row["status"] in ("rejected", "duplicate"):
                raise ValueError(f"candidate 状态 {row['status']} 不能批准")
            warnings = json.loads(row["warnings_json"] or "[]")
            if auto:
                if row["status"] != "ready" or warnings:
                    raise ValueError("auto approve 仅允许 status=ready 且无 warnings")
                reviewer = "gate:auto"
            elif row["status"] not in ("ready", "needs_review"):
                raise ValueError(f"candidate 状态 {row['status']} 不能批准")
            conn.execute(
                """UPDATE candidates SET status='approved', reviewer=?, review_note=?, updated_at=?
                   WHERE id=?""",
                (str(reviewer or "user")[:80], str(note or "")[:500], _now(), cid))
            conn.commit()
            return self._row(conn.execute("SELECT * FROM candidates WHERE id = ?", (cid,)).fetchone()) or {}
        finally:
            conn.close()

    def reject(self, cid: str, *, reviewer: str = "user", note: str = "") -> dict:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM candidates WHERE id = ?", (cid,)).fetchone()
            if row is None:
                raise ValueError(f"candidate 不存在：{cid}")
            conn.execute(
                """UPDATE candidates SET status='rejected', reviewer=?, review_note=?, updated_at=?
                   WHERE id=?""",
                (str(reviewer or "user")[:80], str(note or "")[:500], _now(), cid))
            conn.commit()
            return self._row(conn.execute("SELECT * FROM candidates WHERE id = ?", (cid,)).fetchone()) or {}
        finally:
            conn.close()

    # ---------- promotion ----------

    def _dest_path(self, cand: dict, dest_dir: str | None) -> Path:
        base_rel = (dest_dir or "knowledge/kb/notes").strip().strip("/")
        if not base_rel.startswith("knowledge/"):
            base_rel = "knowledge/" + base_rel
        parts = [p for p in base_rel.split("/") if p and p != "."]
        if any(p == ".." for p in parts) or len(parts) < 2:
            raise ValueError(f"非法 dest-dir: {dest_dir}")
        if parts[1] == "inbox":
            raise ValueError("不能写入 knowledge/inbox/（候选区）")
        if parts[1] not in ALLOWED_KNOWLEDGE_DIRS:
            raise ValueError(f"dest-dir 必须在允许的 knowledge 子目录：{sorted(ALLOWED_KNOWLEDGE_DIRS)}")
        base = self.repo / base_rel
        date = _parse_date(cand.get("collected") or "") or datetime.now().strftime("%Y-%m-%d")
        slug = _slug(cand.get("title") or "note", 48)
        dest = base / f"{date}-{slug}.md"
        n = 2
        while dest.exists():
            # If an already promoted candidate owns this file, caller handles.
            dest = base / f"{date}-{slug}-{n}.md"
            n += 1
        return dest

    @staticmethod
    def _render_note(cand: dict, cid: str, added: str) -> str:
        tags = _tags_list(cand.get("tags"))
        fm = [
            "---",
            f"title: {_quote(cand.get('title'))}",
            f"source: {_quote(cand.get('source_app'))}",
            f"url: {_quote(cand.get('url'))}",
            f"collected: {_quote(cand.get('collected'))}",
            "tags: [" + ", ".join(tags) + "]",
            f"added: {_quote(added)}",
            "provenance: knowledge_gate",
            f"candidate_id: {cid}",
        ]
        if cand.get("image"):
            fm.append(f"image: {_quote(cand.get('image'))}")
        fm.append("---")
        return "\n".join(fm) + "\n\n" + str(cand.get("body") or "").strip() + "\n"

    def _git_commit(self, rels: list[str], message: str) -> tuple[bool, str]:
        def run(args: list[str]) -> subprocess.CompletedProcess:
            return subprocess.run(["git", "-C", str(self.repo), *args],
                                  capture_output=True, text=True, timeout=30)
        r = run(["rev-parse", "--is-inside-work-tree"])
        if r.returncode != 0 or r.stdout.strip() != "true":
            return False, "not a git worktree"
        r = run(["add", "--", *rels])
        if r.returncode != 0:
            return False, (r.stderr or r.stdout)[:300]
        r = run(["commit", "--only", "-m", message, "--", *rels])
        if r.returncode != 0:
            return False, (r.stderr or r.stdout)[:300]
        h = run(["rev-parse", "--short", "HEAD"])
        return True, h.stdout.strip()

    def promote(self, *, ids: list[str] | None = None, apply: bool = False,
                commit: bool = False, auto_approve: bool = False,
                dest_dir: str | None = None) -> dict:
        conn = self._connect()
        results: list[dict] = []
        try:
            if ids:
                rows = []
                for cid in ids:
                    row = conn.execute("SELECT * FROM candidates WHERE id = ?", (cid,)).fetchone()
                    if row is None:
                        results.append({"id": cid, "action": "error", "error": "candidate 不存在"})
                    else:
                        rows.append(row)
            else:
                rows = conn.execute(
                    "SELECT * FROM candidates WHERE status IN ('ready','approved') ORDER BY updated_at"
                ).fetchall()
            for row in rows:
                cand = self._row(row) or {}
                cid = cand["id"]
                if cand["status"] == "ready" and auto_approve:
                    try:
                        self.approve(cid, auto=True)
                        cand = self.get(cid) or cand
                    except ValueError as e:
                        results.append({"id": cid, "action": "skip", "reason": str(e)})
                        continue
                if cand["status"] != "approved":
                    results.append({"id": cid, "action": "skip", "reason": f"status={cand['status']} (需先 approve)"})
                    continue
                try:
                    dest = self._dest_path(cand, dest_dir)
                except ValueError as e:
                    results.append({"id": cid, "action": "error", "error": str(e)})
                    continue
                rel = dest.relative_to(self.repo).as_posix()
                if not apply:
                    results.append({"id": cid, "action": "plan", "dest": rel, "title": cand["title"]})
                    continue
                try:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    added = datetime.now().strftime("%Y-%m-%d")
                    text = self._render_note(cand, cid, added)
                    tmp = dest.with_suffix(dest.suffix + ".tmp")
                    tmp.write_text(text, encoding="utf-8")
                    tmp.replace(dest)
                    conn.execute(
                        """UPDATE candidates SET status='promoted', dest_path=?, promoted_at=?,
                           updated_at=? WHERE id=?""",
                        (rel, _now(), _now(), cid))
                    conn.commit()
                    result = {"id": cid, "action": "promoted", "dest": rel, "title": cand["title"]}
                    if commit:
                        ok, info = self._git_commit(
                            [rel], f"knowledge(gate): add {cand['title'][:60]} ({cid})")
                        if ok:
                            conn.execute("UPDATE candidates SET commit_hash=?, updated_at=? WHERE id=?",
                                         (info, _now(), cid))
                            conn.commit()
                            result["commit"] = info
                        else:
                            result["commit_error"] = info
                    results.append(result)
                except Exception as e:  # noqa: BLE001
                    results.append({"id": cid, "action": "error", "error": f"{type(e).__name__}: {e}"})
            return {"ok": all(r["action"] != "error" and "commit_error" not in r for r in results),
                    "applied": bool(apply), "results": results}
        finally:
            conn.close()

    def search(self, query: str, limit: int = 10) -> list[dict]:
        """检索 canonical knowledge/（排除 inbox）title/tags/body 的简单相关度排序。"""
        qt = _tokens(query)
        q = (query or "").strip().lower()
        out: list[dict] = []
        if not self.knowledge.is_dir():
            return out
        for p in sorted(self.knowledge.rglob("*.md")):
            rel = p.relative_to(self.repo).as_posix()
            if rel.startswith("knowledge/inbox/"):
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            fm, body = parse_frontmatter(text)
            title = str(fm.get("title") or "")
            tags = " ".join(_tags_list(fm.get("tags")))
            hay = f"{title}\n{tags}\n{body}"
            score = 0.0
            if q and q in hay.lower():
                score += 4.0
            if qt:
                tt = _tokens(title)
                tg = _tokens(tags)
                bt = _tokens(body[:8000])
                score += 3.0 * len(qt & tt) + 2.0 * len(qt & tg) + 1.0 * len(qt & bt)
            if score <= 0:
                continue
            excerpt = re.sub(r"\s+", " ", body)[:160]
            out.append({"path": rel, "title": title, "score": round(score, 3), "excerpt": excerpt})
        out.sort(key=lambda x: (-x["score"], x["path"]))
        return out[:max(1, min(int(limit or 10), 100))]

    def stats(self) -> dict:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT status, COUNT(*) AS n FROM candidates GROUP BY status").fetchall()
            by = {r["status"]: r["n"] for r in rows}
            total = sum(by.values())
            return {"total": total, "by_status": by}
        finally:
            conn.close()


def _print_rows(rows: list[dict], as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if not rows:
        print("(empty)")
        return
    print("id             status        warning  title")
    for r in rows:
        warns = len(r.get("warnings") or [])
        print(f"{r['id']:14} {r['status']:12} {warns:>3}      {str(r.get('title') or '')[:60]}")


def selftest() -> int:
    with tempfile.TemporaryDirectory(prefix="knowledge-gate-") as td:
        repo = Path(td)
        (repo / "knowledge/kb").mkdir(parents=True)
        (repo / "knowledge/inbox/organized").mkdir(parents=True)
        (repo / "knowledge/kb/README.md").write_text(
            "---\ntitle: \"已有知识\"\nsource: test\nurl: https://example.org/existing\n---\n\n已有内容。\n",
            encoding="utf-8")
        long_existing = ("系统设计长文：先定义可靠性目标，再评估一致性、可用性与分区容忍的边界；"
                         "通过故障注入验证降级路径，并用可观测指标持续验证假设，避免把偶然现象当成结论。"
                         "本文只记录公开资料整理。")
        (repo / "knowledge/kb/existing-note.md").write_text(
            "---\ntitle: \"已有长文\"\nsource: test\nurl: https://example.org/long\n"
            "tags: [systems]\n---\n\n" + long_existing + "\n", encoding="utf-8")
        good_body = ("分布式系统笔记：CAP 与一致性模型的核心取舍在于分区时的可用性边界。"
                     "工程落地时先明确读写路径的延迟预算，再决定同步复制还是异步复制，并用故障演练验证降级行为。"
                     "本笔记仅记录公开资料整理。")
        (repo / "knowledge/inbox/organized/20261220-good-note.md").write_text(
            "---\ntitle: \"分布式一致性阅读笔记\"\nsource: https://example.org/article\n"
            "url: https://example.org/consistency\ncollected: 2026-12-20 10:00:00\n"
            "tags: [distributed, notes]\n---\n\n" + good_body + "\n", encoding="utf-8")
        (repo / "knowledge/inbox/organized/20261220-secret-note.md").write_text(
            "---\ntitle: \"泄露测试\"\nsource: web\nurl: https://example.org/secret\n---\n\n"
            "这里包含 sk-abcdefghijklmnopqrstuvwxyz123456 和配置 password=supersecretvalue。"
            "这是一段足够长的内容用于验证密钥检测必须拒绝进入正式知识库，避免任何凭据泄露风险。\n",
            encoding="utf-8")
        (repo / "knowledge/inbox/organized/20261220-pii-note.md").write_text(
            "---\ntitle: \"联系人记录\"\nsource: web\nurl: https://example.org/pii\n---\n\n"
            "手机号 13812345678 与邮箱 someone@example.org 不应进入知识库。"
            "这是一段足够长的内容用于验证个人隐私检测必须拒绝进入正式知识库，避免隐私数据入库。\n", encoding="utf-8")
        (repo / "knowledge/inbox/organized/20261220-dup-note.md").write_text(
            "---\ntitle: \"已有知识\"\nsource: web\nurl: https://example.org/existing\n---\n\n"
            "重复内容但长度足够长足够长足够长足够长足够长足够长足够长足够长足够长足够长足够长足够长"
            "足够长足够长足够长足够长足够长足够长足够长足够长足够长足够长足够长足够长足够长。\n",
            encoding="utf-8")
        (repo / "knowledge/inbox/organized/20261220-near-dup-note.md").write_text(
            "---\ntitle: \"换了标题的系统长文\"\nsource: web\nurl: https://example.org/long-2\n"
            "tags: [systems]\n---\n\n" + long_existing + "\n", encoding="utf-8")
        (repo / "knowledge/inbox/raw").mkdir(parents=True)
        (repo / "knowledge/inbox/raw/20261220-raw-mismatch.md").write_text(
            "---\ntitle: \"原始文章\"\nurl: https://example.org/raw-original\n---\n\n"
            "这是原始网页完全不同的一段材料，讨论园艺种植与季节修剪，和整理笔记内容几乎没有词汇重叠，"
            "用来验证 raw fidelity 警告必须触发而不是默默放行进入正式知识库。\n", encoding="utf-8")
        (repo / "knowledge/inbox/organized/20261220-raw-mismatch-note.md").write_text(
            "---\ntitle: \"分布式系统故障演练笔记\"\nsource: web\nurl: https://example.org/raw-organized\n"
            "collected: 2026-12-20 11:00:00\ntags: [systems]\n---\n\n"
            "系统可靠性来自可验证的故障演练与指标闭环，需要明确读写延迟预算、同步与异步复制取舍，"
            "并在压力条件下记录可观测证据，任何结论都必须能够回查原始记录。\n", encoding="utf-8")
        # git repo baseline
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "test"], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "knowledge/kb/README.md", "knowledge/kb/existing-note.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

        gate = Gate(repo)
        out = gate.scan()
        by_title = {d["title"]: d for d in out["details"]}
        assert out["scanned"] == 6, out
        assert by_title["分布式一致性阅读笔记"]["status"] == "ready", by_title
        assert by_title["泄露测试"]["status"] == "rejected", by_title
        assert by_title["联系人记录"]["status"] == "rejected", by_title
        assert by_title["已有知识"]["status"] == "duplicate", by_title
        assert by_title["换了标题的系统长文"]["status"] == "duplicate", by_title
        rf = by_title["分布式系统故障演练笔记"]
        assert rf["status"] == "needs_review" and any(w.startswith("raw_fidelity") for w in rf["warnings"]), rf
        good_id = by_title["分布式一致性阅读笔记"]["id"]
        # auto approve only ready/no warnings (good one should be clean; don't auto-approve others)
        try:
            gate.approve(good_id, auto=True)
        except ValueError as e:
            raise AssertionError(f"good candidate should auto-approve cleanly: {e}")
        plan = gate.promote(apply=False)
        assert any(r["id"] == good_id and r["action"] == "plan" for r in plan["results"]), plan
        out = gate.promote(apply=True, commit=True)
        assert out["ok"], out
        res = next(r for r in out["results"] if r["id"] == good_id)
        assert res["action"] == "promoted" and res.get("commit"), res
        dest = repo / res["dest"]
        assert dest.is_file()
        text = dest.read_text(encoding="utf-8")
        assert "candidate_id:" in text and "分布式系统笔记" in text
        log = subprocess.run(["git", "-C", str(repo), "log", "-1", "--pretty=%s"],
                             capture_output=True, text=True, check=True).stdout
        assert "knowledge(gate):" in log, log
        row = gate.get(good_id)
        assert row and row["status"] == "promoted" and row["commit_hash"], row
        hits = gate.search("分布式 一致性")
        assert hits and any(h["path"] == res["dest"] for h in hits), hits
        # rescan must not reset promoted status or duplicate it
        gate.scan()
        assert gate.get(good_id)["status"] == "promoted"
        assert gate.stats()["total"] >= 4
    print("knowledge_gate selftest: PASS")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=None)
    sub = ap.add_subparsers(dest="command", required=True)
    sp = sub.add_parser("scan")
    sp.add_argument("--include-raw", action="store_true")
    sp.add_argument("--include-memory", action="store_true")
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser("list")
    sp.add_argument("--status")
    sp.add_argument("--limit", type=int, default=100)
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser("show")
    sp.add_argument("id")
    sp = sub.add_parser("approve")
    sp.add_argument("id")
    sp.add_argument("--reviewer", default="user")
    sp.add_argument("--note", default="")
    sp.add_argument("--auto", action="store_true")
    sp = sub.add_parser("reject")
    sp.add_argument("id")
    sp.add_argument("--reviewer", default="user")
    sp.add_argument("--note", default="")
    sp = sub.add_parser("promote")
    sp.add_argument("--id", action="append", default=None)
    sp.add_argument("--apply", action="store_true")
    sp.add_argument("--commit", action="store_true")
    sp.add_argument("--auto-approve", action="store_true")
    sp.add_argument("--dest-dir", default=None)
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser("stats")
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser("search")
    sp.add_argument("query")
    sp.add_argument("--limit", type=int, default=10)
    sp.add_argument("--json", action="store_true")
    sub.add_parser("selftest")
    args = ap.parse_args(argv)

    if args.command == "selftest":
        return selftest()
    gate = Gate(_repo(args.repo))
    if args.command == "scan":
        out = gate.scan(include_raw=args.include_raw, include_memory=args.include_memory)
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print(f"scanned={out['scanned']} ready={out['ready']} needs_review={out['needs_review']} "
                  f"rejected={out['rejected']} duplicate={out['duplicate']}")
            for d in out["details"]:
                extra = "; ".join(d["warnings"] + d["failures"])[:120]
                print(f"  [{d['status']:12}] {d['id']} {d['title'][:50]} {extra}")
        return 0
    if args.command == "list":
        rows = gate.list(status=args.status, limit=args.limit)
        _print_rows(rows, args.json)
        return 0
    if args.command == "show":
        row = gate.get(args.id)
        if row is None:
            print(f"candidate 不存在：{args.id}", file=sys.stderr)
            return 1
        print(json.dumps(row, ensure_ascii=False, indent=2))
        return 0
    if args.command == "approve":
        try:
            row = gate.approve(args.id, reviewer=args.reviewer, note=args.note, auto=args.auto)
        except ValueError as e:
            print(f"[error] {e}", file=sys.stderr)
            return 1
        print(json.dumps({"id": row["id"], "status": row["status"], "reviewer": row["reviewer"]},
                         ensure_ascii=False))
        return 0
    if args.command == "reject":
        try:
            row = gate.reject(args.id, reviewer=args.reviewer, note=args.note)
        except ValueError as e:
            print(f"[error] {e}", file=sys.stderr)
            return 1
        print(json.dumps({"id": row["id"], "status": row["status"], "reviewer": row["reviewer"]},
                         ensure_ascii=False))
        return 0
    if args.command == "promote":
        out = gate.promote(ids=args.id, apply=args.apply, commit=args.commit,
                           auto_approve=args.auto_approve, dest_dir=args.dest_dir)
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        elif not out["results"]:
            print("没有可晋升的 approved candidate")
        else:
            for r in out["results"]:
                extra = r.get("reason") or r.get("error") or r.get("commit_error") or r.get("dest") or ""
                print(f"[{r['action']}] {r['id']} {extra}")
            if not args.apply:
                print("dry-run; add --apply to write canonical file (and --commit for git commit)", file=sys.stderr)
        return 0 if out["ok"] else 1
    if args.command == "stats":
        st = gate.stats()
        if args.json:
            print(json.dumps(st, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(st, ensure_ascii=False))
        return 0
    if args.command == "search":
        rows = gate.search(args.query, limit=args.limit)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            for r in rows:
                print(f"{r['score']:6.2f} {r['path']} · {r['title'][:60]}")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
