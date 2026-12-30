"""Search: lightweight query prep -> multi-route recall -> linear weighted ranking.

Routes (each capped at RECALL_LIMIT, merged by doc id):
  1. fts      : FTS5 trigram BM25 (>=3-char terms; CJK long terms also shingle)
  2. like     : 2-char (short) term LIKE fallback against title/tags/headings/body
  3. title_tag: terms appearing in title or tags
  4. filter   : filter-only query (no terms) returns filtered docs by updated desc
  5. fallback : LIKE across content if keyword routes find nothing

Ranking (full mode) is a hand-tuned linear combination (see config.SCORE_WEIGHTS)
times a status multiplier, followed by near-duplicate folding.
"""
from __future__ import annotations

import json
import math
import re
import struct
import unicodedata
from pathlib import Path

from . import config, small_model
from .indexer import connect

CJK_RE = re.compile(r"[一-鿿]")


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").lower()


def escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def prepare_query(query: str) -> dict:
    """NFKC/lowercase -> synonym expansion -> stopword removal -> content tokens."""
    raw_norm = normalize(query).strip()
    cleaned = re.sub(r"[^\w一-鿿]+", " ", raw_norm)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    # 语音同音词纠错：把常见 STT 误识别词替换回正确词（长词优先，避免嵌套误替换）。
    for wrong in sorted(config.STT_HOMOPHONE_FIXES, key=len, reverse=True):
        if wrong in cleaned:
            cleaned = cleaned.replace(wrong, config.STT_HOMOPHONE_FIXES[wrong])
    # Synonym expansion: if any member appears, add the other members as terms.
    expansions: list[str] = []
    for group in config.SYNONYM_GROUPS:
        members = [normalize(x) for x in group if str(x).strip()]
        if any(m in cleaned for m in members):
            for m in members:
                if m not in cleaned:
                    expansions.append(m)
    # Drop question/function words, then split on particles.
    work = cleaned
    for sw in sorted({normalize(x) for x in config.STOPWORDS}, key=len, reverse=True):
        work = work.replace(sw, " ")
    for ch in config.STOP_CHARS:
        work = work.replace(ch, " ")
    raw_tokens = [t for t in work.split() if t]
    multi = [t for t in raw_tokens if len(t) >= 2]
    tokens = multi if multi else raw_tokens
    ordered: list[str] = []
    seen: set[str] = set()
    for t in tokens + [e for e in expansions if len(e) >= 2]:
        if t not in seen:
            seen.add(t)
            ordered.append(t)
    long_terms = [t for t in ordered if len(t) >= 3]
    short_terms = [t for t in ordered if len(t) <= 2]
    weighted: list[tuple[str, float]] = []
    for t in tokens:
        weighted.append((t, 1.0))
    for e in expansions:
        if len(e) >= 2 and e not in tokens:
            weighted.append((e, config.EXPANSION_WEIGHT))
    return {
        "raw": query,
        "normalized": cleaned,
        "tokens": ordered,
        "primary_tokens": tokens,
        "weighted_tokens": weighted,
        "long_terms": long_terms,
        "short_terms": short_terms,
    }


def expand_fts_terms(long_terms: list[str]) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()
    for t in long_terms:
        candidates = [t]
        if CJK_RE.search(t) and len(t) >= 4:
            candidates += [t[i:i + 3] for i in range(len(t) - 2)]
        for c in candidates:
            if c not in seen:
                seen.add(c)
                terms.append(c)
    return terms


def _filter_sql(filters: dict | None) -> tuple[list[str], list]:
    clauses: list[str] = []
    params: list = []
    filters = filters or {}
    for field in ("domain", "type", "status", "line"):
        val = str(filters.get(field) or "").strip().lower()
        if val:
            clauses.append(f"lower(d.{field}) = ?")
            params.append(val)
    tag = str(filters.get("tag") or "").strip().lower()
    if tag:
        clauses.append("lower(d.tags) LIKE ? ESCAPE '\\'")
        params.append(f'%"{escape_like(tag)}"%')
    return clauses, params


_DOC_COLS = "d.id, d.path, d.title, d.type, d.status, d.domain, d.line, d.tags, d.updated, d.mtime"


def _row_to_cand(row, routes: dict, route: str | None = None, bm25_raw: float | None = None) -> dict:
    cid = int(row["id"])
    cand = routes.get(cid)
    if cand is None:
        cand = {
            "id": cid, "path": row["path"], "title": row["title"] or "",
            "type": row["type"] or "", "status": row["status"] or "",
            "domain": row["domain"] or "", "line": row["line"] or "",
            "tags_json": row["tags"] or "[]", "updated": row["updated"] or "",
            "routes": set(), "bm25_raw": 0.0,
        }
        routes[cid] = cand
    if route:
        cand["routes"].add(route)
    if bm25_raw is not None:
        cand["bm25_raw"] = max(cand["bm25_raw"], -float(bm25_raw))
    return cand


def _recall(conn, prep: dict, filters: dict | None, limit: int = config.RECALL_LIMIT) -> dict:
    routes: dict[int, dict] = {}
    counts = {"fts": 0, "like": 0, "title_tag": 0, "filter": 0, "fallback": 0}
    fclauses, fparams = _filter_sql(filters)
    fsql = (" AND " + " AND ".join(fclauses)) if fclauses else ""
    tokens = prep["tokens"]
    long_terms = prep["long_terms"]
    short_terms = prep["short_terms"]

    # Route 1: FTS5 trigram BM25
    fts_terms = expand_fts_terms(long_terms)
    if fts_terms:
        expr = " OR ".join('"' + t.replace('"', '""') + '"' for t in fts_terms)
        weights = [config.FTS_WEIGHTS[c] for c in config.FTS_COLUMNS]
        sql = (
            f"SELECT {_DOC_COLS}, bm25(docs_fts, {weights[0]}, {weights[1]}, {weights[2]}, {weights[3]}) AS bm25_raw "
            "FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid "
            f"WHERE docs_fts MATCH ?{fsql} ORDER BY bm25_raw ASC LIMIT ?"
        )
        rows = conn.execute(sql, [expr] + fparams + [limit]).fetchall()
        for r in rows:
            _row_to_cand(r, routes, "fts", r["bm25_raw"])
        counts["fts"] = len(rows)

    # Route 2: short (<=2 char) terms via LIKE fallback
    for tok in short_terms:
        pat = f"%{escape_like(tok)}%"
        sql = (
            f"SELECT {_DOC_COLS} FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid "
            "WHERE (lower(d.title) LIKE ? ESCAPE '\\' OR lower(d.tags) LIKE ? ESCAPE '\\' "
            "OR lower(docs_fts.headings) LIKE ? ESCAPE '\\' OR lower(docs_fts.body) LIKE ? ESCAPE '\\')"
            f"{fsql} ORDER BY d.updated DESC LIMIT ?"
        )
        rows = conn.execute(sql, [pat, pat, pat, pat] + fparams + [limit]).fetchall()
        for r in rows:
            _row_to_cand(r, routes, "like")
        counts["like"] += len(rows)

    # Route 3: title / tags matches (any token)
    for tok in tokens:
        pat = f"%{escape_like(tok)}%"
        sql = (
            f"SELECT {_DOC_COLS} FROM docs d "
            "WHERE (lower(d.title) LIKE ? ESCAPE '\\' OR lower(d.tags) LIKE ? ESCAPE '\\')"
            f"{fsql} ORDER BY d.updated DESC LIMIT ?"
        )
        rows = conn.execute(sql, [pat, pat] + fparams + [limit]).fetchall()
        for r in rows:
            _row_to_cand(r, routes, "title_tag")
        counts["title_tag"] += len(rows)

    # Route 4: filter-only query
    if filters and not tokens:
        sql = f"SELECT {_DOC_COLS} FROM docs d WHERE 1=1{fsql} ORDER BY d.updated DESC LIMIT ?"
        rows = conn.execute(sql, fparams + [limit]).fetchall()
        for r in rows:
            _row_to_cand(r, routes, "filter")
        counts["filter"] = len(rows)

    # Route 5: LIKE fallback across content when keyword routes found nothing
    if not routes and tokens:
        for tok in tokens:
            pat = f"%{escape_like(tok)}%"
            sql = (
                f"SELECT {_DOC_COLS} FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid "
                "WHERE (lower(docs_fts.title) LIKE ? ESCAPE '\\' OR lower(d.tags) LIKE ? ESCAPE '\\' "
                "OR lower(docs_fts.headings) LIKE ? ESCAPE '\\' OR lower(docs_fts.body) LIKE ? ESCAPE '\\')"
                f"{fsql} ORDER BY d.updated DESC LIMIT ?"
            )
            rows = conn.execute(sql, [pat, pat, pat, pat] + fparams + [limit]).fetchall()
            for r in rows:
                _row_to_cand(r, routes, "fallback")
            counts["fallback"] += len(rows)

    # Attach full text from FTS for scoring / snippets.
    ids = list(routes)
    if ids:
        marks = ",".join("?" for _ in ids)
        for r in conn.execute(
            f"SELECT rowid, title, tags, headings, body FROM docs_fts WHERE rowid IN ({marks})", ids
        ):
            cand = routes[int(r["rowid"])]
            cand["fts_title"] = r["title"] or ""
            cand["fts_tags"] = r["tags"] or ""
            cand["headings"] = r["headings"] or ""
            cand["body"] = r["body"] or ""
    return {"routes": routes, "counts": counts}


def _attach_dense(conn, routes: dict, prep: dict, filters: dict | None,
                  limit: int = config.RECALL_LIMIT) -> dict:
    """Add a `dense` route + dense_cos signal using local Ollama embeddings.

    Best-effort: returns count=0 when vectors are missing or Ollama is unreachable.
    """
    if not config.DENSE_ENABLED:
        return {"count": 0, "skipped": "disabled"}
    model = small_model.EMBED_MODEL
    try:
        qv = small_model.embed([prep["raw"]], model=model, timeout=15.0)
        if not qv:
            return {"count": 0, "skipped": "embed_unavailable"}
        fclauses, fparams = _filter_sql(filters)
        fsql = (" AND " + " AND ".join(fclauses)) if fclauses else ""
        rows = conn.execute(
            "SELECT d.id, d.path, d.title, d.type, d.status, d.domain, d.line, d.tags, "
            "d.updated, d.mtime, v.vec FROM doc_vectors v JOIN docs d ON d.id = v.doc_id "
            f"WHERE v.model = ?{fsql}", [model] + fparams
        ).fetchall()
        if not rows:
            return {"count": 0, "skipped": "no_vectors"}
        qvec = qv[0]
        qnorm = math.sqrt(sum(x * x for x in qvec)) or 1.0
        scored: list[tuple[float, int, object]] = []
        for r in rows:
            raw = r["vec"] or b""
            n = len(raw) // 4
            if n != len(qvec):
                continue
            vec = struct.unpack(f"<{n}f", raw)
            vnorm = math.sqrt(sum(x * x for x in vec)) or 1.0
            cos = sum(a * b for a, b in zip(qvec, vec)) / (qnorm * vnorm)
            scored.append((cos, int(r["id"]), r))
        scored.sort(key=lambda x: (-x[0], x[1]))
        top = scored[:limit]
        all_cos = {cid: cos for cos, cid, _ in scored}
        for cos, cid, r in top:
            cand = routes.get(cid)
            if cand is None:
                cand = _row_to_cand(r, routes, "dense")
            else:
                cand["routes"].add("dense")
            cand["dense_cos"] = float(cos)
        for cid, cand in routes.items():
            if "dense_cos" not in cand and cid in all_cos:
                cand["dense_cos"] = float(all_cos[cid])
        return {"count": len(top), "model": model}
    except Exception as e:
        return {"count": 0, "skipped": f"error: {str(e)[:80]}"}


def _ngrams(text: str, n: int = 3) -> set[str]:
    compact = re.sub(r"\s+", "", text)
    if len(compact) < n:
        return {compact} if compact else set()
    return {compact[i:i + n] for i in range(len(compact) - n + 1)}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _norm_title(s: str) -> str:
    return re.sub(r"[\W_]+", "", (s or "").lower())


def _snippet(body: str, tokens: list[str], width_before: int = 60, width_after: int = 140) -> str:
    flat = re.sub(r"\s+", " ", body or "").strip()
    low = flat.lower()
    pos = -1
    for t in sorted(tokens, key=len, reverse=True):
        idx = low.find(t.lower())
        if idx >= 0 and (pos < 0 or idx < pos):
            pos = idx
    if pos < 0:
        seg = flat[:width_before + width_after]
        return (seg + "…") if len(flat) > len(seg) else seg
    start = max(0, pos - width_before)
    end = min(len(flat), pos + width_after)
    seg = flat[start:end]
    seg = re.sub(r"[#*`>|]+", " ", seg)
    seg = re.sub(r"\s+", " ", seg).strip()
    return ("…" if start > 0 else "") + seg + ("…" if end < len(flat) else "")


def _presence(tok: str, text_raw: str, text_norm: str) -> float:
    """1.0 if token appears whole; long CJK tokens get partial credit by trigram coverage."""
    if tok in text_raw or tok in text_norm:
        return 1.0
    if CJK_RE.search(tok) and len(tok) >= 4:
        grams = [tok[i:i + 3] for i in range(len(tok) - 2)]
        hit = sum(1 for g in grams if g in text_raw or g in text_norm)
        return hit / len(grams) if grams else 0.0
    return 0.0


ASCII_TERM_RE = re.compile(r"^[a-z0-9][a-z0-9_.+-]*$")


def _tag_match(tok: str, tag: str) -> bool:
    """Match token against a tag: exact, or as a hyphen/word component (paper != papers)."""
    if tok == tag:
        return True
    parts = re.split(r"[-_/ ]+", tag)
    return tok in parts


def _corpus_stats(conn) -> dict:
    """Document-frequency/IDF helpers over all indexed docs (for IDF-weighted signals).

    Loads each doc's lowercased title+tags+headings+body once per search (~1 ms for 70 docs)
    and caches df/idf per term on demand.
    """
    rows = conn.execute(
        "SELECT rowid, lower(coalesce(title,'') || ' ' || coalesce(tags,'') || ' ' || "
        "coalesce(headings,'') || ' ' || coalesce(body,'')) FROM docs_fts"
    ).fetchall()
    texts = {int(r[0]): (r[1] or "") for r in rows}
    n = len(texts)
    cache: dict[str, tuple[int, float]] = {}

    def get(tok: str) -> tuple[int, float]:
        v = cache.get(tok)
        if v is None:
            d = sum(1 for x in texts.values() if tok in x)
            v = (d, math.log((n + 1) / (d + config.IDF_SMOOTH)))
            cache[tok] = v
        return v

    return {"n": n, "texts": texts, "get": get}


def _evidence_ok(cand: dict, prep: dict, corpus: dict) -> tuple[bool, str]:
    """Answer-evidence gate: does this candidate match any informative query term?

    Informative terms: primary tokens with idf >= EVIDENCE_IDF (rare enough to be
    distinctive), 2-char tokens with idf >= EVIDENCE_SHORT_IDF, trigrams of long CJK
    tokens (at least two informative trigrams must hit), or a synonym expansion that
    equals the doc's title/tag.  Queries with no informative term at all (short or
    generic-only) pass untouched.
    """
    def idf(tok: str) -> float:
        return corpus["get"](tok)[1]

    long_terms: list[str] = []
    trig_groups: list[tuple[str, list[str]]] = []
    for t in prep["primary_tokens"]:
        if len(t) == 2:
            if idf(t) >= config.EVIDENCE_SHORT_IDF:
                long_terms.append(t)
            continue
        if len(t) < 3:
            continue
        if idf(t) >= config.EVIDENCE_IDF:
            long_terms.append(t)
        if CJK_RE.search(t) and not ASCII_TERM_RE.match(t) and len(t) >= 4:
            grams = [t[i:i + 3] for i in range(len(t) - 2)]
            if grams and sum(idf(g) for g in grams) / len(grams) >= config.EVIDENCE_IDF:
                trig_groups.append((t, grams))
    if not long_terms and not trig_groups:
        return True, "no_informative_terms"
    tx = corpus["texts"].get(int(cand["id"]), "")
    for t in long_terms:
        if t in tx:
            return True, "term"
    for t, grams in trig_groups:
        if t in tx:
            return True, "term"
        if sum(1 for g in grams if g in tx and idf(g) >= config.EVIDENCE_IDF) >= 2:
            return True, "trigram"
    title = normalize(cand.get("fts_title") or cand["title"])
    tags = normalize(" ".join(json.loads(cand["tags_json"] or "[]")))
    primary = set(prep["primary_tokens"])
    for e, _w in prep.get("weighted_tokens") or []:
        if e in primary or len(e) < 2:
            continue
        if idf(e) >= config.EVIDENCE_IDF and (e in title or e in tags):
            return True, "synonym_title_tag"
    return False, "no_evidence"


def _score_candidate(cand: dict, prep: dict, mode: str, max_bm25: float,
                     corpus: dict | None = None) -> dict:
    weighted = prep.get("weighted_tokens") or [(t, 1.0) for t in prep["tokens"]]
    tokens = [t for t, _ in weighted]

    def idf(tok: str) -> float:
        return corpus["get"](tok)[1] if corpus is not None else 1.0

    tw = [(t, wt * idf(t)) for t, wt in weighted]
    wsum = sum(w for _, w in tw) or 1.0
    title = cand.get("fts_title") or cand["title"]
    tags_list = [str(t) for t in json.loads(cand["tags_json"] or "[]")]
    tags_text = " ".join(tags_list)
    headings = cand.get("headings", "")
    body = cand.get("body", "")
    raw_lower = f"{title}\n{tags_text}\n{headings}\n{body}".lower()
    norm_lower = normalize(raw_lower)
    title_raw = title.lower()
    title_norm = normalize(title)
    low_tags = [t.strip().lower() for t in tags_list]

    if tokens:
        coverage = sum(w * _presence(t, raw_lower, norm_lower) for t, w in tw) / wsum
        title_hit = sum(w * _presence(t, title_raw, title_norm) for t, w in tw) / wsum
        tag_hit = sum(w for t, w in tw if any(_tag_match(t, tg) for tg in low_tags)) / wsum
        phrase_hit = sum(w for t, w in tw
                         if len(t) >= 2 and _presence(t, raw_lower, norm_lower) >= 1.0) / wsum
        compact = re.sub(r"[\W_]+", "", "".join(prep["primary_tokens"]))
        title_compact = re.sub(r"[\W_]+", "", title_norm)
        if compact and title_compact and (compact == title_compact or title_compact.startswith(compact)):
            title_hit = max(title_hit, 1.0)
        entity_hit = 0.0
        for t in prep["primary_tokens"]:
            if len(t) >= 3 and ASCII_TERM_RE.match(t):
                if (corpus is not None and corpus["n"]
                        and corpus["get"](t)[0] > corpus["n"] * config.ENTITY_MAX_DF_RATIO):
                    continue  # too common (agent/skill/app...) to count as an entity hit
                if re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", title_raw) or any(_tag_match(t, tg) for tg in low_tags):
                    entity_hit = 1.0
                    break
    else:
        coverage = title_hit = tag_hit = phrase_hit = entity_hit = 0.0

    raw_bm25 = max(0.0, cand.get("bm25_raw", 0.0))
    bm25_norm = raw_bm25 / (raw_bm25 + config.BM25_SAT_K) if raw_bm25 > 0 else 0.0
    dense_cos = float(cand.get("dense_cos", 0.0) or 0.0)
    dense_sig = max(0.0, min(1.0, (dense_cos - config.DENSE_FLOOR) / (1.0 - config.DENSE_FLOOR))) \
        if dense_cos > 0 else 0.0
    w = config.SCORE_WEIGHTS
    if mode == "bm25_only":
        score = bm25_norm
    elif mode == "like_only":
        score = coverage
    elif not tokens:
        score = 1.0  # filter-only query: rank by updated desc, bypass min_score
    else:
        score = (
            w["bm25"] * bm25_norm
            + w["phrase"] * phrase_hit
            + w["title"] * title_hit
            + w["tag"] * tag_hit
            + w["coverage"] * coverage
            + w["entity"] * entity_hit
            + config.DENSE_WEIGHT * dense_sig
        )
        status = cand["status"].lower()
        score *= config.STATUS_WEIGHTS.get(status, config.STATUS_DEFAULT_WEIGHT)
    cand_out = dict(cand)
    cand_out["score"] = round(score, 6)
    cand_out["signals"] = {
        "bm25_norm": round(bm25_norm, 3), "phrase": round(phrase_hit, 3),
        "title": round(title_hit, 3), "tag": round(tag_hit, 3), "coverage": round(coverage, 3),
        "entity": round(entity_hit, 3),
        "dense": round(dense_sig, 3),
        "dense_cos": round(dense_cos, 3),
    }
    cand_out["tags"] = tags_list
    return cand_out


def search(paths: config.Paths, query: str, filters: dict | None = None,
           limit: int = config.DEFAULT_LIMIT, min_score: float | None = None,
           ranking: str = "full", with_meta: bool = False,
           recall_limit: int | None = None, use_dense: bool = False,
           rerank: bool = False, rerank_min_score: int | None = None) -> dict:
    """Search the index. `ranking`: full | bm25_only | like_only.

    `use_dense` adds the optional Ollama embedding route (best-effort).
    `rerank` reorders the top RERANK_TOP_N candidates with the local small LLM.
    """
    if not paths.index.exists():
        raise FileNotFoundError(f"index not found: {paths.index} (run build first)")
    prep = prepare_query(query)
    if min_score is None:
        min_score = 0.0 if ranking in ("bm25_only", "like_only") else config.MIN_SCORE
    else:
        min_score = float(min_score)
    conn = connect(paths.index)
    try:
        if ranking == "like_only":
            recall = _recall_like_only(conn, prep, filters, recall_limit=recall_limit)
        else:
            recall = _recall(conn, prep, filters, limit=recall_limit or config.RECALL_LIMIT)
        dense_info = {"count": 0, "skipped": "ranking"}
        if ranking == "full" and use_dense and prep["raw"].strip():
            dense_info = _attach_dense(conn, recall["routes"], prep, filters,
                                       limit=recall_limit or config.RECALL_LIMIT)
            recall["counts"]["dense"] = dense_info.get("count", 0)
        corpus = _corpus_stats(conn)
    finally:
        conn.close()

    cands = list(recall["routes"].values())
    if ranking == "bm25_only":
        cands = [c for c in cands if "fts" in c["routes"]] or cands
    max_bm25 = max((c.get("bm25_raw", 0.0) for c in cands), default=0.0)
    scored = [_score_candidate(c, prep, ranking, max_bm25, corpus) for c in cands]
    filter_only = not prep["tokens"] and bool(filters)
    if filter_only:
        scored = [c for c in scored if c["score"] > 0]
    else:
        scored = [c for c in scored if c["score"] > 0 and c["score"] >= min_score]
    if ranking == "full" and not filter_only:
        kept = []
        for c in scored:
            ok, why = _evidence_ok(c, prep, corpus)
            if not ok and float(c.get("dense_cos", 0.0) or 0.0) >= config.DENSE_EVIDENCE_COS:
                ok, why = True, "dense"
            if ok:
                c["signals"]["evidence"] = why
                kept.append(c)
        scored = kept
    scored.sort(key=lambda c: (-c["score"], c["path"]))

    # Near-duplicate folding: same normalized title + similar content -> keep best.
    folded: list[dict] = []
    for c in scored:
        nt = _norm_title(c["title"])
        placed = False
        if nt:
            cg = _ngrams(c.get("body", ""))
            for primary in folded:
                if _norm_title(primary["title"]) != nt:
                    continue
                if _jaccard(cg, _ngrams(primary.get("body", ""))) >= config.DUP_JACCARD:
                    primary.setdefault("duplicates", []).append(c["path"])
                    placed = True
                    break
        if not placed:
            c.setdefault("duplicates", [])
            folded.append(c)

    reranked = False
    if rerank and ranking == "full" and not filter_only and folded:
        top_n = min(config.RERANK_TOP_N, len(folded))
        top = folded[:top_n]
        scores = small_model.rerank(query, top)
        if scores and any(sc is not None for sc in scores):
            scored_pairs: list[tuple[int, dict]] = []
            rest: list[dict] = []
            for c, sc in zip(top, scores):
                if sc is None:
                    rest.append(c)
                    continue
                c["signals"]["rerank"] = sc
                if rerank_min_score is not None and sc < rerank_min_score:
                    continue
                scored_pairs.append((sc, c))
            scored_pairs.sort(key=lambda x: (-x[0], -x[1]["score"], x[1]["path"]))
            folded = [c for _, c in scored_pairs] + rest + folded[top_n:]
            reranked = True
    results = []
    for i, c in enumerate(folded[:limit], 1):
        results.append({
            "rank": i,
            "path": c["path"],
            "title": c["title"],
            "type": c["type"],
            "status": c["status"],
            "domain": c["domain"],
            "line": c["line"],
            "tags": c["tags"],
            "updated": c["updated"],
            "score": c["score"],
            "signals": c["signals"],
            "routes": sorted(c["routes"]),
            "snippet": _snippet(c.get("body", "") or c["title"], prep["tokens"]),
            "duplicates": c["duplicates"],
        })
    payload = {
        "query": query,
        "filters": filters or {},
        "ranking": ranking,
        "min_score": min_score,
        "results": results,
    }
    if with_meta:
        payload["meta"] = {
            "normalized": prep["normalized"],
            "tokens": prep["tokens"],
            "long_terms": prep["long_terms"],
            "short_terms": prep["short_terms"],
            "fts_terms": expand_fts_terms(prep["long_terms"]),
            "route_counts": recall["counts"],
            "candidate_count": len(cands),
            "scored_count": len(scored),
            "folded_count": len(folded),
            "dense": dense_info,
            "reranked": reranked,
        }
    return payload


def _recall_like_only(conn, prep: dict, filters: dict | None, recall_limit: int | None = None) -> dict:
    """Ablation/intervention route: LIKE all tokens across full content (no BM25)."""
    routes: dict[int, dict] = {}
    counts = {"like_all": 0}
    like_limit = recall_limit or config.RECALL_LIMIT
    fclauses, fparams = _filter_sql(filters)
    fsql = (" AND " + " AND ".join(fclauses)) if fclauses else ""
    for tok in prep["tokens"] or []:
        pat = f"%{escape_like(tok)}%"
        sql = (
            f"SELECT {_DOC_COLS} FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid "
            "WHERE (lower(d.title) LIKE ? ESCAPE '\\' OR lower(d.tags) LIKE ? ESCAPE '\\' "
            "OR lower(docs_fts.headings) LIKE ? ESCAPE '\\' OR lower(docs_fts.body) LIKE ? ESCAPE '\\')"
            f"{fsql} ORDER BY d.updated DESC LIMIT ?"
        )
        rows = conn.execute(sql, [pat, pat, pat, pat] + fparams + [like_limit]).fetchall()
        for r in rows:
            _row_to_cand(r, routes, "like_all")
        counts["like_all"] += len(rows)
    ids = list(routes)
    if ids:
        marks = ",".join("?" for _ in ids)
        for r in conn.execute(
            f"SELECT rowid, title, tags, headings, body FROM docs_fts WHERE rowid IN ({marks})", ids
        ):
            cand = routes[int(r["rowid"])]
            cand["fts_title"] = r["title"] or ""
            cand["fts_tags"] = r["tags"] or ""
            cand["headings"] = r["headings"] or ""
            cand["body"] = r["body"] or ""
    return {"routes": routes, "counts": counts}
