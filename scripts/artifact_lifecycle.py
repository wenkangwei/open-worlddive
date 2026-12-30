#!/usr/bin/env python3
"""Artifact lifecycle: manifest, priority/pin, summary-before-delete, archive, decay.

Scope (Phase 1):
  - Registers runtime artifacts under `.agent/data/` (media, logs, exports, cache,
    skill raw snapshots) into a local SQLite manifest.
  - Tracks importance/tags/pin and computes expiry from retention config.
  - `prune --apply` summarizes -> gzip-archives -> deletes originals, in that order.
  - Hard-protects `knowledge/`, source `skills/`, `.git/`, `.agent/secrets/`,
    `.agent/backups/`; models/workspace are pinned/critical and never auto-deleted.
  - Dry-run by default. No scheduler is enabled by this script.

Usage:
  python3 scripts/artifact_lifecycle.py scan
  python3 scripts/artifact_lifecycle.py list [--kind K] [--pinned] [--json]
  python3 scripts/artifact_lifecycle.py stats [--json]
  python3 scripts/artifact_lifecycle.py pin PATH
  python3 scripts/artifact_lifecycle.py unpin PATH
  python3 scripts/artifact_lifecycle.py tag PATH --tags a,b
  python3 scripts/artifact_lifecycle.py importance PATH --level high
  python3 scripts/artifact_lifecycle.py plan [--json]
  python3 scripts/artifact_lifecycle.py prune [--apply] [--limit N] [--json]
  python3 scripts/artifact_lifecycle.py selftest
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_REPO = HERE.parent

RETENTION_DEFAULTS = {
    "logs_days": 30,
    "cache_days": 7,
    "backups_days": 30,
    "exports_days": 180,
    "raw_days": 150,
    # Optional knobs for artifact lifecycle (config can override).
    "media_days": 90,
    "attachment_days": 365,
    "high_days": 365,
}

# (path relative to data dir, kind, importance, pinned by default)
TARGETS = [
    ("media/attachments", "attachment", "high", False),
    ("media/sketches", "sketch", "normal", False),
    ("media/recordings", "recording", "normal", False),
    ("media/concepts", "concept", "normal", False),
    ("media/models", "model", "critical", True),
    ("companion/workspace", "workspace", "high", True),
    ("logs", "log", "normal", False),
    ("exports", "export", "normal", False),
    ("cache", "cache", "low", False),
]
KIND_TTL = {
    "attachment": "attachment_days",
    "sketch": "media_days",
    "recording": "media_days",
    "concept": "media_days",
    "model": None,
    "workspace": None,
    "log": "logs_days",
    "export": "exports_days",
    "cache": "cache_days",
    "raw": "raw_days",
}
IMPORTANCE = {"low", "normal", "high", "critical"}
SKIP_SUFFIXES = {".sqlite", ".sqlite3", ".db", ".db-wal", ".db-shm", ".lock", ".part", ".tmp"}
PROTECTED_PREFIXES = ("knowledge", "skills", ".git", ".agent/secrets", ".agent/backups")


def _repo_root(cli_repo: str | None = None) -> Path:
    value = cli_repo or os.environ.get("WB_REPO") or str(DEFAULT_REPO)
    return Path(value).expanduser().resolve()


def _load_config(repo: Path) -> dict:
    try:
        return json.loads((repo / ".agent" / "config.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _data_dir(repo: Path) -> Path:
    cfg = _load_config(repo)
    value = cfg.get("data_dir") or ".agent/data"
    p = Path(value)
    return p if p.is_absolute() else repo / p


def _artifact_root(repo: Path) -> Path:
    return _data_dir(repo) / "runtime" / "artifacts"


def _db_path(repo: Path) -> Path:
    return _artifact_root(repo) / "manifest.sqlite"


def _retention(repo: Path) -> dict:
    cfg = _load_config(repo).get("retention") or {}
    return {**RETENTION_DEFAULTS, **{k: v for k, v in cfg.items() if isinstance(v, (int, float))}}


def _rel(repo: Path, path: Path) -> str | None:
    try:
        return path.resolve().relative_to(repo.resolve()).as_posix()
    except (OSError, ValueError):
        return None


def _abs(repo: Path, rel: str) -> Path:
    return repo / rel


def _is_protected(rel: str) -> bool:
    norm = rel.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    if norm.startswith("/") or "/../" in f"/{norm}/":
        return True
    return any(norm == prefix or norm.startswith(prefix + "/") for prefix in PROTECTED_PREFIXES)


def _ttl_for(kind: str, ret: dict, importance: str) -> int | None:
    if importance == "critical":
        return None
    key = KIND_TTL.get(kind)
    if not key:
        return None
    days = ret.get(key)
    if days is None:
        return None
    days = float(days)
    if importance == "high":
        days = max(days, float(ret.get("high_days", 365)))
    return int(days) if days > 0 else None


def _expiry_for(mtime: float, kind: str, importance: str, ret: dict) -> float | None:
    days = _ttl_for(kind, ret, importance)
    return None if days is None else float(mtime) + days * 86400.0


def _sha256(path: Path, max_bytes: int = 50 * 1024 * 1024) -> str:
    try:
        if path.stat().st_size > max_bytes:
            return ""
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def _connect(repo: Path) -> sqlite3.Connection:
    db = _db_path(repo)
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS artifacts (
            path TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            importance TEXT NOT NULL DEFAULT 'normal',
            pinned INTEGER NOT NULL DEFAULT 0,
            tags TEXT NOT NULL DEFAULT '[]',
            size INTEGER NOT NULL DEFAULT 0,
            mtime REAL NOT NULL DEFAULT 0,
            sha256 TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            summary TEXT NOT NULL DEFAULT '',
            summary_path TEXT NOT NULL DEFAULT '',
            archive_path TEXT NOT NULL DEFAULT '',
            first_seen REAL NOT NULL,
            last_seen REAL NOT NULL,
            expires_at REAL,
            updated_at REAL NOT NULL
        )
        """
    )
    return conn


def _discover(repo: Path) -> list[dict]:
    data = _data_dir(repo)
    ret = _retention(repo)
    found: list[dict] = []
    seen: set[str] = set()

    def add(path: Path, kind: str, importance: str, pinned: bool) -> None:
        if path.is_symlink() or not path.is_file():
            return
        if path.suffix.lower() in SKIP_SUFFIXES:
            return
        rel = _rel(repo, path)
        if not rel or rel in seen or _is_protected(rel):
            return
        seen.add(rel)
        try:
            st = path.stat()
        except OSError:
            return
        expires = None if pinned else _expiry_for(st.st_mtime, kind, importance, ret)
        found.append({
            "path": rel,
            "kind": kind,
            "importance": importance,
            "pinned": 1 if pinned else 0,
            "tags": [f"kind:{kind}"],
            "size": st.st_size,
            "mtime": st.st_mtime,
            "sha256": _sha256(path),
            "expires_at": expires,
        })

    for root_rel, kind, importance, pinned in TARGETS:
        root = data / root_rel
        if not root.is_dir():
            continue
        for p in root.rglob("*"):
            add(p, kind, importance, pinned)

    # Skill runtime raw snapshots: .agent/data/skills/**/raw/**
    skills_data = data / "skills"
    if skills_data.is_dir():
        for p in skills_data.rglob("*"):
            if not p.is_file():
                continue
            try:
                rel_data = p.relative_to(data)
            except ValueError:
                continue
            if "raw" not in rel_data.parts:
                continue
            add(p, "raw", "normal", False)
    return found


def scan(repo: Path) -> dict:
    now = time.time()
    entries = _discover(repo)
    conn = _connect(repo)
    inserted = updated = 0
    try:
        for e in entries:
            row = conn.execute("SELECT * FROM artifacts WHERE path = ?", (e["path"],)).fetchone()
            if row is None:
                conn.execute(
                    """INSERT INTO artifacts
                       (path, kind, importance, pinned, tags, size, mtime, sha256, status,
                        summary, summary_path, archive_path, first_seen, last_seen, expires_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', '', '', '', ?, ?, ?, ?)""",
                    (e["path"], e["kind"], e["importance"], e["pinned"],
                     json.dumps(e["tags"], ensure_ascii=False), e["size"], e["mtime"],
                     e["sha256"], now, now, e["expires_at"], now),
                )
                inserted += 1
            else:
                # Preserve user overrides (importance/pin/tags/status/summary/archive).
                status = row["status"]
                if status == "archived" and _abs(repo, e["path"]).is_file():
                    status = "active"
                expires = row["expires_at"]
                if not row["pinned"] and row["importance"] != "critical":
                    expires = _expiry_for(e["mtime"], row["kind"], row["importance"], _retention(repo))
                conn.execute(
                    """UPDATE artifacts SET kind = ?, size = ?, mtime = ?, sha256 = ?,
                       status = ?, last_seen = ?, expires_at = ?, updated_at = ? WHERE path = ?""",
                    (e["kind"], e["size"], e["mtime"], e["sha256"], status,
                     now, expires, now, e["path"]),
                )
                updated += 1
        # Mark missing originals for non-archived rows (do not delete manifest rows).
        missing = 0
        for row in conn.execute("SELECT path, status FROM artifacts").fetchall():
            if row["status"] == "archived":
                continue
            if not _abs(repo, row["path"]).is_file():
                conn.execute("UPDATE artifacts SET updated_at = ? WHERE path = ?", (now, row["path"]))
                missing += 1
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "discovered": len(entries), "inserted": inserted,
            "updated": updated, "missing_originals": missing}


def _row_dict(row: sqlite3.Row, repo: Path) -> dict:
    d = dict(row)
    try:
        d["tags"] = json.loads(d.get("tags") or "[]")
    except json.JSONDecodeError:
        d["tags"] = []
    d["pinned"] = bool(d.get("pinned"))
    d["exists"] = _abs(repo, d["path"]).is_file()
    return d


def list_entries(repo: Path, kind: str | None = None, pinned: bool | None = None) -> list[dict]:
    conn = _connect(repo)
    try:
        sql = "SELECT * FROM artifacts"
        clauses, params = [], []
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if pinned is not None:
            clauses.append("pinned = ?")
            params.append(1 if pinned else 0)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY path"
        return [_row_dict(r, repo) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def stats(repo: Path) -> dict:
    conn = _connect(repo)
    try:
        rows = conn.execute(
            """SELECT kind, COUNT(*) AS files, COALESCE(SUM(size), 0) AS bytes
               FROM artifacts GROUP BY kind ORDER BY kind"""
        ).fetchall()
        by_kind = [{"kind": r["kind"], "files": r["files"], "bytes": r["bytes"]} for r in rows]
        total = conn.execute(
            "SELECT COUNT(*) AS files, COALESCE(SUM(size), 0) AS bytes FROM artifacts"
        ).fetchone()
        archived = conn.execute(
            "SELECT COUNT(*) AS files FROM artifacts WHERE status = 'archived'"
        ).fetchone()["files"]
        return {"files": total["files"], "bytes": total["bytes"], "archived": archived,
                "by_kind": by_kind}
    finally:
        conn.close()


def _fmt_bytes(n: int | float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def _iso(ts: float | None) -> str:
    if not ts:
        return "-"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _due(repo: Path, now: float | None = None) -> list[dict]:
    now = now or time.time()
    due: list[dict] = []
    for d in list_entries(repo):
        if d["status"] != "active" or not d["exists"]:
            continue
        if d["pinned"] or d["importance"] == "critical":
            continue
        if _is_protected(d["path"]):
            continue
        if d["expires_at"] is not None and now >= float(d["expires_at"]):
            due.append(d)
    due.sort(key=lambda x: (float(x["expires_at"] or 0), -int(x["size"] or 0)))
    return due


def _preview_text(path: Path, max_lines: int = 20, max_chars: int = 1200) -> str:
    try:
        if path.stat().st_size > 5 * 1024 * 1024:
            return ""
        raw = path.read_bytes()
        if b"\x00" in raw[:4096]:
            return ""
        text = raw.decode("utf-8", errors="replace")
    except OSError:
        return ""
    lines = text.splitlines()
    return "\n".join(lines[:max_lines])[:max_chars]


def build_summary(repo: Path, entry: dict) -> dict:
    path = _abs(repo, entry["path"])
    st = path.stat()
    kind = entry["kind"]
    mtime_iso = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
    meta = {
        "path": entry["path"],
        "kind": kind,
        "size": st.st_size,
        "mtime": st.st_mtime,
        "mtime_iso": mtime_iso,
        "importance": entry["importance"],
        "tags": entry.get("tags") or [],
        "sha256": entry.get("sha256") or "",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    extra: dict = {}
    parts = [f"{kind} 文件 {path.name}（{_fmt_bytes(st.st_size)}，{mtime_iso[:10]}）"]
    if kind in {"log", "raw", "export"} and path.suffix.lower() in {".jsonl", ".log", ".txt", ".json", ""}:
        preview = _preview_text(path)
        if preview:
            lines = preview.splitlines()
            extra["line_count_in_preview"] = len(lines)
            extra["preview"] = preview[:400]
            parts.append(f"文本预览 {len(lines)} 行")
    if entry.get("tags"):
        parts.append("标签: " + ",".join(str(t) for t in entry["tags"]))
    meta["extra"] = extra
    meta["summary"] = "；".join(parts)
    return meta


def _write_summary(repo: Path, entry: dict, summary: dict) -> tuple[str, str]:
    key = hashlib.sha1(entry["path"].encode("utf-8")).hexdigest()[:16]
    out = _artifact_root(repo) / "summaries" / f"{key}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    rel = _rel(repo, out)
    if not rel:
        raise OSError(f"summary path outside repo: {out}")
    return rel, str(summary.get("summary") or "")


def _archive(repo: Path, entry: dict) -> str:
    src = _abs(repo, entry["path"])
    key = hashlib.sha1(entry["path"].encode("utf-8")).hexdigest()[:10]
    date_dir = datetime.now().strftime("%Y%m%d")
    dest_dir = _artifact_root(repo) / "archive" / entry["kind"] / date_dir
    dest_dir.mkdir(parents=True, exist_ok=True)
    base = f"{key}_{src.name}.gz"
    dest = dest_dir / base
    n = 1
    while dest.exists():
        dest = dest_dir / f"{key}_{n}_{src.name}.gz"
        n += 1
    with src.open("rb") as fin, gzip.open(dest, "wb", compresslevel=6) as fout:
        shutil.copyfileobj(fin, fout, length=1024 * 1024)
    if not dest.is_file() or dest.stat().st_size <= 0:
        raise OSError(f"archive verification failed: {dest}")
    rel = _rel(repo, dest)
    if not rel:
        raise OSError(f"archive path outside repo: {dest}")
    return rel


def _event(repo: Path, event: dict) -> None:
    try:
        p = _artifact_root(repo) / "events.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"), **event},
                               ensure_ascii=False) + "\n")
    except OSError:
        pass


def prune(repo: Path, apply: bool = False, limit: int | None = None) -> dict:
    due = _due(repo)
    if limit is not None:
        due = due[:max(0, limit)]
    results = []
    total_orig = total_arch = 0
    conn = _connect(repo)
    try:
        for entry in due:
            path = _abs(repo, entry["path"])
            if _is_protected(entry["path"]) or path.is_symlink() or not path.is_file():
                results.append({"path": entry["path"], "action": "skip_protected_or_missing"})
                continue
            if not apply:
                results.append({
                    "path": entry["path"], "kind": entry["kind"],
                    "size": entry["size"], "expires": _iso(entry["expires_at"]),
                    "action": "summarize_archive_delete",
                })
                total_orig += int(entry["size"] or 0)
                continue
            try:
                summary = build_summary(repo, entry)
                summary_path, summary_text = _write_summary(repo, entry, summary)
                # Summary is durable before archive/delete.
                conn.execute(
                    """UPDATE artifacts SET summary = ?, summary_path = ?, updated_at = ?
                       WHERE path = ?""",
                    (summary_text, summary_path, time.time(), entry["path"]),
                )
                conn.commit()
                archive_path = _archive(repo, entry)
                conn.execute(
                    """UPDATE artifacts SET archive_path = ?, updated_at = ? WHERE path = ?""",
                    (archive_path, time.time(), entry["path"]),
                )
                conn.commit()
                orig_size = path.stat().st_size
                path.unlink()
                arch_size = _abs(repo, archive_path).stat().st_size
                conn.execute(
                    """UPDATE artifacts SET status = 'archived', updated_at = ? WHERE path = ?""",
                    (time.time(), entry["path"]),
                )
                conn.commit()
                total_orig += orig_size
                total_arch += arch_size
                results.append({
                    "path": entry["path"], "kind": entry["kind"],
                    "size": orig_size, "archive_size": arch_size,
                    "summary_path": summary_path, "archive_path": archive_path,
                    "action": "archived_deleted",
                })
            except Exception as e:  # noqa: BLE001
                conn.rollback()
                results.append({"path": entry["path"], "action": "error",
                                "error": f"{type(e).__name__}: {e}"})
    finally:
        conn.close()

    backups = {"due": 0, "deleted": 0}
    if apply:
        bdir = Path(_load_config(repo).get("backup_dir") or ".agent/backups")
        if not bdir.is_absolute():
            bdir = repo / bdir
        if bdir.is_dir():
            cutoff = time.time() - float(_retention(repo).get("backups_days", 30)) * 86400
            for p in bdir.rglob("*"):
                if p.is_file() and not p.is_symlink() and p.stat().st_mtime < cutoff:
                    backups["due"] += 1
                    try:
                        p.unlink()
                        backups["deleted"] += 1
                    except OSError:
                        pass
        _event(repo, {"action": "prune", "applied": True, "results": results, "backups": backups})
    return {
        "ok": all(r["action"] != "error" for r in results),
        "applied": bool(apply),
        "due": len(due),
        "files_processed": sum(1 for r in results if r["action"] in {"archived_deleted", "summarize_archive_delete"}),
        "original_bytes": total_orig,
        "archive_bytes": total_arch,
        "backups": backups,
        "results": results,
    }


def _resolve_entry_path(repo: Path, value: str) -> str:
    p = Path(value).expanduser()
    if not p.is_absolute():
        p = repo / p
    rel = _rel(repo, p)
    if not rel:
        raise SystemExit(f"path outside repo: {value}")
    return rel


def _update_entry(repo: Path, value: str, sets: dict) -> dict:
    rel = _resolve_entry_path(repo, value)
    conn = _connect(repo)
    try:
        row = conn.execute("SELECT * FROM artifacts WHERE path = ?", (rel,)).fetchone()
        if row is None:
            raise SystemExit(f"not in manifest (run scan first): {rel}")
        now = time.time()
        fields, params = [], []
        for k, v in sets.items():
            fields.append(f"{k} = ?")
            params.append(v)
        fields.append("updated_at = ?")
        params.append(now)
        if "pinned" in sets or "importance" in sets:
            pinned = bool(sets.get("pinned", row["pinned"]))
            importance = sets.get("importance", row["importance"])
            expires = None if (pinned or importance == "critical") else _expiry_for(
                row["mtime"], row["kind"], importance, _retention(repo))
            fields.append("expires_at = ?")
            params.append(expires)
        params.append(rel)
        conn.execute(f"UPDATE artifacts SET {', '.join(fields)} WHERE path = ?", params)
        conn.commit()
        out = conn.execute("SELECT * FROM artifacts WHERE path = ?", (rel,)).fetchone()
        return _row_dict(out, repo)
    finally:
        conn.close()


def _print_rows(rows: list[dict], as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if not rows:
        print("(empty)")
        return
    print("status    kind        imp       pin  expires     size      path")
    for r in rows:
        print(
            f"{r['status']:9} {r['kind']:11} {r['importance']:9} "
            f"{'Y' if r['pinned'] else '-':>3}  {_iso(r.get('expires_at')):10} "
            f"{_fmt_bytes(r.get('size') or 0):>9}  {r['path']}"
        )


def selftest() -> int:
    old = {k: os.environ.get(k) for k in ("WB_REPO",)}
    with tempfile.TemporaryDirectory(prefix="artifact-lifecycle-") as tmp:
        repo = Path(tmp)
        (repo / ".agent").mkdir()
        (repo / ".agent" / "config.json").write_text(json.dumps({
            "data_dir": ".agent/data",
            "retention": {"raw_days": 150, "logs_days": 30, "cache_days": 7,
                          "exports_days": 180, "media_days": 90, "attachment_days": 365},
        }), encoding="utf-8")
        data = repo / ".agent" / "data"
        old_ts = time.time() - 200 * 86400
        medium_ts = time.time() - 100 * 86400
        files = {
            "raw_old": data / "skills" / "hardware" / "phone-use" / "raw" / "old.jsonl",
            "raw_100d": data / "skills" / "hardware" / "phone-use" / "raw" / "recent.jsonl",
            "cache_old": data / "cache" / "old.bin",
            "log_old": data / "logs" / "old.log",
            "sketch_old": data / "media" / "sketches" / "old.png",
            "attachment_old": data / "media" / "attachments" / "old.wav",
            "model_old": data / "media" / "models" / "model.bin",
            "workspace_old": data / "companion" / "workspace" / "notes.md",
            "protected_knowledge": repo / "knowledge" / "kb" / "keep.md",
            "protected_skill": repo / "skills" / "hardware" / "phone-use" / "SKILL.md",
            "protected_secret": repo / ".agent" / "secrets" / "tok.json",
        }
        for name, p in files.items():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('{"ts":"2026-01-01","msg":"hello"}\n' if p.suffix in {".jsonl", ".log"} else "x",
                         encoding="utf-8")
            if name != "raw_100d":
                os.utime(p, (old_ts, old_ts))
            else:
                os.utime(p, (medium_ts, medium_ts))
        # pin one due cache file to verify pin protection
        s = scan(repo)
        assert s["discovered"] == 8, s
        paths = {r["path"] for r in list_entries(repo)}
        assert "knowledge/kb/keep.md" not in paths
        assert "skills/hardware/phone-use/SKILL.md" not in paths
        assert ".agent/secrets/tok.json" not in paths
        assert _is_protected("knowledge/kb/keep.md")
        assert _is_protected("skills/hardware/phone-use/SKILL.md")
        assert _is_protected(".agent/secrets/tok.json")
        assert _is_protected(".git/config")
        assert not _is_protected(".agent/data/skills/hardware/phone-use/raw/old.jsonl")
        plan = prune(repo, apply=False)
        due_paths = {r["path"] for r in plan["results"]}
        assert ".agent/data/skills/hardware/phone-use/raw/old.jsonl" in due_paths
        assert ".agent/data/skills/hardware/phone-use/raw/recent.jsonl" not in due_paths
        assert ".agent/data/media/models/model.bin" not in due_paths
        assert ".agent/data/companion/workspace/notes.md" not in due_paths
        assert ".agent/data/media/attachments/old.wav" not in due_paths
        assert ".agent/data/cache/old.bin" in due_paths
        assert files["cache_old"].exists()
        # pin protection
        rel_cache = _rel(repo, files["cache_old"])
        _update_entry(repo, rel_cache, {"pinned": 1})
        plan = prune(repo, apply=False)
        assert rel_cache not in {r["path"] for r in plan["results"]}
        _update_entry(repo, rel_cache, {"pinned": 0})
        # apply: summary -> archive -> delete
        out = prune(repo, apply=True)
        assert out["ok"], out
        done = {r["path"]: r for r in out["results"] if r["action"] == "archived_deleted"}
        assert rel_cache in done
        assert not files["cache_old"].exists()
        assert _abs(repo, done[rel_cache]["archive_path"]).is_file()
        assert _abs(repo, done[rel_cache]["summary_path"]).is_file()
        assert files["raw_100d"].exists()
        assert files["protected_knowledge"].exists()
        assert files["protected_skill"].exists()
        assert files["protected_secret"].exists()
        assert files["model_old"].exists()
        assert files["workspace_old"].exists()
        assert files["attachment_old"].exists()
        rows = {r["path"]: r for r in list_entries(repo)}
        assert rows[rel_cache]["status"] == "archived"
        assert rows[rel_cache]["summary"]
        assert rows[rel_cache]["archive_path"]
    for k, v in old.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    print("artifact_lifecycle selftest: PASS")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=None, help="repo root (default: WB_REPO or parent of scripts/)")
    sub = ap.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("scan")
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser("list")
    sp.add_argument("--kind")
    sp.add_argument("--pinned", action="store_true")
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser("stats")
    sp.add_argument("--json", action="store_true")
    for name in ("pin", "unpin"):
        sp = sub.add_parser(name)
        sp.add_argument("path")
        sp.add_argument("--json", action="store_true")
    sp = sub.add_parser("tag")
    sp.add_argument("path")
    sp.add_argument("--tags", required=True, help="comma-separated tags")
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser("importance")
    sp.add_argument("path")
    sp.add_argument("--level", required=True, choices=sorted(IMPORTANCE))
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser("plan")
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser("prune")
    sp.add_argument("--apply", action="store_true")
    sp.add_argument("--limit", type=int, default=None)
    sp.add_argument("--json", action="store_true")
    sub.add_parser("selftest")
    args = ap.parse_args()

    if args.command == "selftest":
        return selftest()
    repo = _repo_root(args.repo)
    if args.command == "scan":
        out = scan(repo)
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print(f"scan: discovered={out['discovered']} inserted={out['inserted']} "
                  f"updated={out['updated']} missing={out['missing_originals']}")
        return 0
    if args.command == "list":
        rows = list_entries(repo, kind=args.kind, pinned=True if args.pinned else None)
        _print_rows(rows, args.json)
        return 0
    if args.command == "stats":
        s = stats(repo)
        if args.json:
            print(json.dumps(s, ensure_ascii=False, indent=2))
        else:
            print(f"artifacts={s['files']} size={_fmt_bytes(s['bytes'])} archived={s['archived']}")
            for r in s["by_kind"]:
                print(f"  {r['kind']:11} {r['files']:>4} files {_fmt_bytes(r['bytes']):>9}")
        return 0
    if args.command in {"pin", "unpin"}:
        row = _update_entry(repo, args.path, {"pinned": 1 if args.command == "pin" else 0})
        if args.json:
            print(json.dumps(row, ensure_ascii=False, indent=2))
        else:
            print(f"{row['path']}: pinned={row['pinned']} expires={_iso(row['expires_at'])}")
        return 0
    if args.command == "tag":
        tags = [t.strip() for t in args.tags.split(",") if t.strip()]
        row = _update_entry(repo, args.path, {"tags": json.dumps(tags, ensure_ascii=False)})
        if args.json:
            print(json.dumps(row, ensure_ascii=False, indent=2))
        else:
            print(f"{row['path']}: tags={row['tags']}")
        return 0
    if args.command == "importance":
        row = _update_entry(repo, args.path, {"importance": args.level})
        if args.json:
            print(json.dumps(row, ensure_ascii=False, indent=2))
        else:
            print(f"{row['path']}: importance={row['importance']} expires={_iso(row['expires_at'])}")
        return 0
    if args.command == "plan":
        out = prune(repo, apply=False)
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print(f"due={out['due']} bytes={_fmt_bytes(out['original_bytes'])}")
            for r in out["results"]:
                print(f"  [{r['action']}] {r['kind']:10} {_fmt_bytes(r.get('size') or 0):>9} {r['path']}")
        return 0
    if args.command == "prune":
        out = prune(repo, apply=args.apply, limit=args.limit)
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print(f"{'APPLIED' if out['applied'] else 'DRY-RUN'}: due={out['due']} "
                  f"processed={out['files_processed']} orig={_fmt_bytes(out['original_bytes'])} "
                  f"archive={_fmt_bytes(out['archive_bytes'])} backups_deleted={out['backups']['deleted']}")
            for r in out["results"]:
                extra = r.get("error") or r.get("archive_path") or ""
                print(f"  [{r['action']}] {r['path']} {extra}")
            if not out["applied"]:
                print("dry-run; add --apply to summarize/archive/delete", file=sys.stderr)
        return 0 if out["ok"] else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
