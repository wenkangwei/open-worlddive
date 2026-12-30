"""Scan knowledge/ Markdown files and maintain the SQLite FTS5 index.

Schema:
  docs(id INTEGER PK, path UNIQUE, title, type, status, domain, line, owner,
       updated, source, tags JSON, headings, mtime, size, sha)
  docs_fts USING fts5(title, tags, headings, body, tokenize='trigram')
  doc_vectors(doc_id PK, model, dim, vec BLOB, doc_sha)
  meta(key, value)
Markdown files are canonical; deleting the DB and rebuilding is always safe.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import struct
from datetime import datetime, timezone
from pathlib import Path

from . import config, small_model

H1_RE = re.compile(r"^#\s+(.+?)\s*$", re.M)
HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.M)


def _strip_quotes(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Parse a YAML-ish frontmatter block (stdlib only, subset: scalars + inline/block lists)."""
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
        if ":" not in ln or ln.startswith((" ", "\t")):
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


def _tags_of(v) -> list[str]:
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    if isinstance(v, str) and v.strip():
        return [x.strip() for x in re.split(r"[,，]", v) if x.strip()]
    return []


def _first_str(v) -> str:
    if isinstance(v, list):
        return "; ".join(str(x) for x in v if str(x))
    return str(v or "").strip()


def scan_knowledge(knowledge_dir: Path) -> list[Path]:
    """Eligible Markdown files: exclude inbox/ and _template files."""
    knowledge_dir = knowledge_dir.resolve()
    files: list[Path] = []
    if not knowledge_dir.is_dir():
        return files
    for p in sorted(knowledge_dir.rglob("*.md")):
        rel_parts = p.relative_to(knowledge_dir).parts
        if any(part in config.EXCLUDED_DIRS for part in rel_parts[:-1]):
            continue
        if p.name.startswith(config.EXCLUDED_NAME_PREFIXES) or p.name.startswith("."):
            continue
        files.append(p)
    return files


def load_line_resolver(knowledge_dir: Path):
    """Map a repo-relative knowledge path to its business line id (from registry)."""
    mapping: list[tuple[str, str]] = []
    registry = knowledge_dir / "orgs" / "business-lines.json"
    if registry.is_file():
        try:
            data = json.loads(registry.read_text(encoding="utf-8"))
            for line in data.get("lines", []):
                for d in line.get("knowledge_dirs", []) or []:
                    prefix = str(d).rstrip("/") + "/"
                    mapping.append((prefix, str(line.get("id") or "")))
        except (ValueError, OSError):
            pass
    mapping.sort(key=lambda x: len(x[0]), reverse=True)

    def resolve(rel_path: str) -> str | None:
        for prefix, line_id in mapping:
            if rel_path == prefix.rstrip("/") or rel_path.startswith(prefix):
                return line_id or None
        return None

    return resolve


def derive_domain(knowledge_rel: str) -> str:
    parts = Path(knowledge_rel).parts
    return "root" if len(parts) <= 1 else parts[0]


def collect_doc(path: Path, knowledge_dir: Path, root: Path, line_lookup) -> dict:
    raw = path.read_bytes()
    text = raw.decode("utf-8", errors="replace")
    fm, body = parse_frontmatter(text)
    rel_knowledge = path.resolve().relative_to(knowledge_dir.resolve()).as_posix()
    rel_repo = path.resolve().relative_to(root.resolve()).as_posix()
    title = _first_str(fm.get("title")) or ""
    if not title:
        m = H1_RE.search(body)
        title = m.group(1).strip() if m else path.stem
    headings = " | ".join(re.findall(HEADING_RE, body))
    st = path.stat()
    return {
        "path": rel_repo,
        "title": title,
        "type": _first_str(fm.get("type")) or "doc",
        "status": _first_str(fm.get("status")) or "unspecified",
        "domain": _first_str(fm.get("domain")) or derive_domain(rel_knowledge),
        "line": line_lookup(rel_repo) or "",
        "owner": _first_str(fm.get("owner")),
        "updated": _first_str(fm.get("updated")) or _first_str(fm.get("date")) or "",
        "source": _first_str(fm.get("source")) or _first_str(fm.get("url")),
        "tags": _tags_of(fm.get("tags")),
        "headings": headings,
        "body": body,
        "mtime": st.st_mtime,
        "size": st.st_size,
        "sha": hashlib.sha256(raw).hexdigest(),
        "fm_keys": sorted(k for k, v in fm.items() if v not in (None, "", [])),
    }


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT UNIQUE NOT NULL,
    title TEXT, type TEXT, status TEXT, domain TEXT, line TEXT,
    owner TEXT, updated TEXT, source TEXT,
    tags TEXT NOT NULL DEFAULT '[]',
    headings TEXT NOT NULL DEFAULT '',
    mtime REAL, size INTEGER, sha TEXT
);
CREATE INDEX IF NOT EXISTS idx_docs_domain ON docs(domain);
CREATE INDEX IF NOT EXISTS idx_docs_type ON docs(type);
CREATE INDEX IF NOT EXISTS idx_docs_status ON docs(status);
CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
    title, tags, headings, body,
    tokenize='trigram'
);
CREATE TABLE IF NOT EXISTS doc_vectors (
    doc_id INTEGER NOT NULL,
    model TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vec BLOB NOT NULL,
    doc_sha TEXT,
    PRIMARY KEY (doc_id, model)
);
"""


def connect(index_path: Path) -> sqlite3.Connection:
    index_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(index_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _drop_db(index_path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(index_path) + suffix)
        if p.exists():
            p.unlink()


def _insert(conn: sqlite3.Connection, doc: dict) -> int:
    tags_json = json.dumps(doc["tags"], ensure_ascii=False)
    cur = conn.execute(
        """INSERT INTO docs(path,title,type,status,domain,line,owner,updated,source,tags,headings,mtime,size,sha)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (doc["path"], doc["title"], doc["type"], doc["status"], doc["domain"], doc["line"],
         doc["owner"], doc["updated"], doc["source"], tags_json, doc["headings"],
         doc["mtime"], doc["size"], doc["sha"]),
    )
    doc_id = int(cur.lastrowid)
    conn.execute(
        "INSERT INTO docs_fts(rowid, title, tags, headings, body) VALUES (?,?,?,?,?)",
        (doc_id, doc["title"], " ".join(doc["tags"]), doc["headings"], doc["body"]),
    )
    return doc_id


def _replace(conn: sqlite3.Connection, doc_id: int, doc: dict) -> None:
    tags_json = json.dumps(doc["tags"], ensure_ascii=False)
    conn.execute(
        """UPDATE docs SET title=?,type=?,status=?,domain=?,line=?,owner=?,updated=?,source=?,
           tags=?,headings=?,mtime=?,size=?,sha=? WHERE id=?""",
        (doc["title"], doc["type"], doc["status"], doc["domain"], doc["line"], doc["owner"],
         doc["updated"], doc["source"], tags_json, doc["headings"], doc["mtime"], doc["size"],
         doc["sha"], doc_id),
    )
    conn.execute("DELETE FROM docs_fts WHERE rowid=?", (doc_id,))
    conn.execute(
        "INSERT INTO docs_fts(rowid, title, tags, headings, body) VALUES (?,?,?,?,?)",
        (doc_id, doc["title"], " ".join(doc["tags"]), doc["headings"], doc["body"]),
    )


def _set_meta(conn: sqlite3.Connection, extra: dict | None = None) -> None:
    now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    meta = {"schema_version": config.SCHEMA_VERSION, "built_at": now}
    if extra:
        meta.update(extra)
    for k, v in meta.items():
        conn.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (k, str(v)))


def _embed_text(title: str, tags: str, headings: str, body: str) -> str:
    """Compact text fed to the embedding model (title/tags/headings + body prefix)."""
    return (f"{title}\n标签: {tags}\n{(headings or '')[:300]}\n"
            f"{(body or '')[:config.DENSE_TEXT_CHARS]}").strip()


def _vec_blob(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *[float(x) for x in vec])


_VECTOR_SCHEMA = """CREATE TABLE IF NOT EXISTS doc_vectors (
    doc_id INTEGER NOT NULL, model TEXT NOT NULL, dim INTEGER NOT NULL,
    vec BLOB NOT NULL, doc_sha TEXT, PRIMARY KEY (doc_id, model))"""


def _ensure_vector_table(conn: sqlite3.Connection) -> None:
    """Create doc_vectors, migrating the legacy single-model schema (doc_id PK)."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='doc_vectors'").fetchone()
    if row is not None:
        pk = [r for r in conn.execute("PRAGMA table_info(doc_vectors)") if r["pk"]]
        if len(pk) < 2:
            conn.execute("DROP TABLE doc_vectors")
    conn.execute(_VECTOR_SCHEMA)


def embed_pending(conn: sqlite3.Connection, batch_size: int = 8) -> dict:
    """Embed docs missing/stale vectors (best-effort; skips silently if Ollama absent)."""
    model = small_model.EMBED_MODEL
    if not config.DENSE_ENABLED:
        return {"embedded": 0, "skipped": "disabled"}
    if not small_model.has_model(model):
        return {"embedded": 0, "skipped": "ollama_or_model_unavailable"}
    _ensure_vector_table(conn)
    rows = conn.execute(
        "SELECT d.id, d.sha, d.title, d.tags, f.headings, f.body FROM docs d "
        "JOIN docs_fts f ON f.rowid = d.id "
        "LEFT JOIN doc_vectors v ON v.doc_id = d.id AND v.model = ? "
        "WHERE v.doc_id IS NULL OR v.doc_sha != d.sha", (model,)
    ).fetchall()
    if not rows:
        return {"embedded": 0, "model": model}
    embedded = 0
    for i in range(0, len(rows), batch_size):
        batch = rows[i:i + batch_size]
        texts = [_embed_text(r["title"], r["tags"], r["headings"], r["body"]) for r in batch]
        vecs = small_model.embed(texts, model=model)
        if vecs is None:
            return {"embedded": embedded, "model": model, "error": "embed_failed"}
        for r, v in zip(batch, vecs):
            conn.execute(
                "INSERT INTO doc_vectors(doc_id, model, dim, vec, doc_sha) VALUES(?,?,?,?,?) "
                "ON CONFLICT(doc_id, model) DO UPDATE SET dim=excluded.dim, "
                "vec=excluded.vec, doc_sha=excluded.doc_sha",
                (int(r["id"]), model, len(v), _vec_blob(v), r["sha"]),
            )
            embedded += 1
    conn.execute("DELETE FROM doc_vectors WHERE doc_id NOT IN (SELECT id FROM docs)")
    return {"embedded": embedded, "model": model}


def build(paths: config.Paths) -> dict:
    """Full rebuild: drop DB and index every eligible Markdown file."""
    _drop_db(paths.index)
    conn = connect(paths.index)
    try:
        conn.executescript(SCHEMA)
        line_lookup = load_line_resolver(paths.knowledge)
        files = scan_knowledge(paths.knowledge)
        for p in files:
            _insert(conn, collect_doc(p, paths.knowledge, paths.root, line_lookup))
        try:
            vec_info = embed_pending(conn)
        except Exception as e:  # never let optional vectors break the lexical index
            vec_info = {"embedded": 0, "error": str(e)[:120]}
        _set_meta(conn, {"doc_count": len(files),
                         "vectors": vec_info.get("embedded", 0),
                         "embed_model": vec_info.get("model", "")})
        conn.commit()
    finally:
        conn.close()
    return {"mode": "build", "indexed": len(files), "index": str(paths.index),
            "vectors": vec_info.get("embedded", 0)}


def update(paths: config.Paths) -> dict:
    """Incremental update: add changed/new files, drop deleted ones."""
    if not paths.index.exists():
        res = build(paths)
        res["mode"] = "update(full)"
        return res
    conn = connect(paths.index)
    added = updated = removed = unchanged = 0
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
        if "docs" not in tables or "docs_fts" not in tables:
            conn.close()
            return build(paths)
        _ensure_vector_table(conn)
        existing = {r["path"]: r for r in conn.execute("SELECT id,path,mtime,size,sha FROM docs")}
        line_lookup = load_line_resolver(paths.knowledge)
        seen: set[str] = set()
        for p in scan_knowledge(paths.knowledge):
            rel = p.resolve().relative_to(paths.root.resolve()).as_posix()
            seen.add(rel)
            st = p.stat()
            row = existing.get(rel)
            if row is not None and abs(float(row["mtime"]) - st.st_mtime) < 1e-6 and int(row["size"]) == st.st_size:
                unchanged += 1
                continue
            doc = collect_doc(p, paths.knowledge, paths.root, line_lookup)
            if row is None:
                _insert(conn, doc)
                added += 1
            elif row["sha"] != doc["sha"]:
                _replace(conn, int(row["id"]), doc)
                updated += 1
            else:
                conn.execute("UPDATE docs SET mtime=?, size=? WHERE id=?", (doc["mtime"], doc["size"], int(row["id"])))
                unchanged += 1
        for rel, row in existing.items():
            if rel not in seen:
                conn.execute("DELETE FROM docs WHERE id=?", (int(row["id"]),))
                conn.execute("DELETE FROM docs_fts WHERE rowid=?", (int(row["id"]),))
                conn.execute("DELETE FROM doc_vectors WHERE doc_id=?", (int(row["id"]),))
                removed += 1
        try:
            vec_info = embed_pending(conn)
        except Exception as e:
            vec_info = {"embedded": 0, "error": str(e)[:120]}
        _set_meta(conn, {"doc_count": conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0],
                         "vectors": conn.execute("SELECT COUNT(*) FROM doc_vectors").fetchone()[0],
                         "embed_model": vec_info.get("model", "")})
        conn.commit()
    finally:
        conn.close()
    return {"mode": "update", "added": added, "updated": updated, "removed": removed,
            "unchanged": unchanged, "total": added + updated + unchanged,
            "index": str(paths.index), "vectors_embedded": vec_info.get("embedded", 0)}


def load_vocab(vocab_path: Path) -> set[str] | None:
    if not vocab_path.is_file():
        return None
    try:
        data = json.loads(vocab_path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    tags = data.get("tags", data if isinstance(data, list) else [])
    return {str(t).strip().lower() for t in tags if str(t).strip()}


def tag_is_valid(tag: str, vocab: set[str] | None) -> bool:
    t = tag.lower()
    if vocab is None:
        return True
    if t in vocab:
        return True
    return t.startswith(config.TAG_PREFIX_NAMESPACES)


def stats(paths: config.Paths) -> dict:
    """Index + corpus quality stats (frontmatter completeness, coverage, tags)."""
    if not paths.index.exists():
        raise FileNotFoundError(f"index not found: {paths.index} (run build first)")
    conn = connect(paths.index)
    try:
        docs = [dict(r) for r in conn.execute("SELECT * FROM docs ORDER BY path")]
        meta = {r["key"]: r["value"] for r in conn.execute("SELECT key,value FROM meta")}
        try:
            vec_rows = conn.execute(
                "SELECT COUNT(*) AS n, COALESCE(GROUP_CONCAT(DISTINCT model), '') AS model "
                "FROM doc_vectors").fetchone()
            vector_count, vector_model = int(vec_rows["n"]), vec_rows["model"]
        except sqlite3.OperationalError:
            vector_count, vector_model = 0, ""
    finally:
        conn.close()
    by_domain: dict[str, int] = {}
    by_type: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_line: dict[str, int] = {}
    tag_counts: dict[str, int] = {}
    for d in docs:
        by_domain[d["domain"] or "?"] = by_domain.get(d["domain"] or "?", 0) + 1
        by_type[d["type"] or "?"] = by_type.get(d["type"] or "?", 0) + 1
        by_status[d["status"] or "?"] = by_status.get(d["status"] or "?", 0) + 1
        by_line[d["line"] or "(shared)"] = by_line.get(d["line"] or "(shared)", 0) + 1
        for t in json.loads(d["tags"] or "[]"):
            tag_counts[t] = tag_counts.get(t, 0) + 1
    vocab = load_vocab(paths.vocab)
    unknown_tags = sorted(t for t in tag_counts if not tag_is_valid(t, vocab)) if vocab is not None else []
    # Frontmatter completeness + index coverage recomputed from disk.
    line_lookup = load_line_resolver(paths.knowledge)
    files = scan_knowledge(paths.knowledge)
    indexed = {d["path"] for d in docs}
    complete = 0
    missing_fields: dict[str, int] = {}
    stale = 0
    for p in files:
        rel = p.resolve().relative_to(paths.root.resolve()).as_posix()
        fm, _ = parse_frontmatter(p.read_text(encoding="utf-8", errors="replace"))
        present = {k for k, v in fm.items() if v not in (None, "", [])}
        miss = [k for k in config.REQUIRED_FM_FIELDS if k not in present]
        if not miss:
            complete += 1
        for k in miss:
            missing_fields[k] = missing_fields.get(k, 0) + 1
        if rel in indexed:
            row = next(d for d in docs if d["path"] == rel)
            if p.stat().st_mtime > float(row["mtime"]) + 1e-6:
                stale += 1
    db_kb = round(paths.index.stat().st_size / 1024, 1)
    return {
        "index": str(paths.index),
        "db_size_kb": db_kb,
        "schema_version": meta.get("schema_version", ""),
        "built_at": meta.get("built_at", ""),
        "eligible_files": len(files),
        "indexed_docs": len(docs),
        "index_coverage": round(len(docs) / len(files), 4) if files else 0.0,
        "index_missing": sorted({p.resolve().relative_to(paths.root.resolve()).as_posix() for p in files} - indexed),
        "index_orphans": sorted(indexed - {p.resolve().relative_to(paths.root.resolve()).as_posix() for p in files}),
        "index_stale": stale,
        "frontmatter_complete": complete,
        "frontmatter_complete_rate": round(complete / len(files), 4) if files else 0.0,
        "frontmatter_missing": missing_fields,
        "by_domain": dict(sorted(by_domain.items())),
        "by_type": dict(sorted(by_type.items(), key=lambda x: -x[1])),
        "by_status": dict(sorted(by_status.items(), key=lambda x: -x[1])),
        "by_line": dict(sorted(by_line.items())),
        "tag_count": len(tag_counts),
        "vocab_loaded": vocab is not None,
        "unknown_tags": unknown_tags,
        "top_tags": sorted(tag_counts.items(), key=lambda x: (-x[1], x[0]))[:20],
        "vectors_indexed": vector_count,
        "vector_model": vector_model,
    }
