"""Golden-set evaluation: retrieval metrics, funnel diagnostics, interventions.

Answers "is it in the library?" (coverage/frontmatter/index) separately from
"can we find it?" (recall/ranking/ablation), and reports unanswerable queries
separately (false-hit rate / rejection rate).
"""
from __future__ import annotations

import hashlib
import json
import math
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config, indexer, small_model
from .search import prepare_query, search


def _load_golden(golden_path: Path) -> dict:
    if not golden_path.is_file():
        raise FileNotFoundError(f"golden set not found: {golden_path}")
    data = json.loads(golden_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("queries"), list):
        raise ValueError(f"invalid golden set: {golden_path}")
    return data


def _ndcg_at(paths: list[str], expected: set[str], k: int = 10) -> float:
    rels = [1 if p in expected else 0 for p in paths[:k]]
    if not any(rels):
        return 0.0
    dcg = sum(r / math.log2(i + 2) for i, r in enumerate(rels))
    ideal = [1] * min(len(expected), k)
    idcg = sum(r / math.log2(i + 2) for i, r in enumerate(ideal))
    return dcg / idcg if idcg else 0.0


def _rank_of(paths: list[str], expected: set[str]) -> int:
    for i, p in enumerate(paths, 1):
        if p in expected:
            return i
    return 0


def _metrics_for(query: dict, results: list[dict]) -> dict:
    expected = set(query.get("expect", []))
    paths = [r["path"] for r in results]
    rank = _rank_of(paths, expected)
    return {
        "recall50": bool(rank and rank <= 50),
        "top1": bool(rank and rank <= 1),
        "top5": bool(rank and rank <= 5),
        "top10": bool(rank and rank <= 10),
        "mrr": (1.0 / rank) if rank else 0.0,
        "ndcg10": round(_ndcg_at(paths, expected, 10), 4),
        "rank": rank,
        "zero_results": len(results) == 0,
    }


def _avg(vals: list[float]) -> float:
    return round(sum(vals) / len(vals), 4) if vals else 0.0


def _bool_rate(items: list[dict], key: str) -> float:
    return round(sum(1 for x in items if x[key]) / len(items), 4) if items else 0.0


def _run_one(paths: config.Paths, query: str, filters: dict | None, min_score: float | None,
             limit: int = 50, ranking: str = "full", recall_limit: int | None = None,
             use_dense: bool = False, rerank: bool = False,
             rerank_min_score: int | None = None) -> tuple[list[dict], dict, float]:
    t0 = time.perf_counter()
    payload = search(paths, query, filters=filters, limit=limit, min_score=min_score,
                     ranking=ranking, with_meta=True, recall_limit=recall_limit,
                     use_dense=use_dense, rerank=rerank, rerank_min_score=rerank_min_score)
    ms = (time.perf_counter() - t0) * 1000
    return payload["results"], payload["meta"], ms


def _found(paths: config.Paths, query: dict, interventions: bool = True) -> dict:
    """Funnel diagnostics + intervention experiments for one failed query."""
    expected = set(query.get("expect", []))
    filters = query.get("filters") or {}
    out: dict = {"id": query.get("id"), "query": query["query"], "expect": sorted(expected),
                 "filters": filters, "tokens": prepare_query(query["query"])["tokens"]}
    base, meta, _ = _run_one(paths, query["query"], filters, None, limit=50)
    out.update({
        "route_counts": meta["route_counts"],
        "candidate_count": meta["candidate_count"],
        "scored_count": meta["scored_count"],
        "got_paths_top10": [r["path"] for r in base[:10]],
    })
    if not interventions:
        return out
    variants = {
        "relax_filters": (query["query"], {}, "full", None, 50),
        "expand_candidates_200": (query["query"], filters, "full", 200, 50),
        "expand_topk_200": (query["query"], filters, "full", None, 200),
        "bm25_only": (query["query"], filters, "bm25_only", None, 50),
        "like_only": (query["query"], filters, "like_only", 200, 50),
    }
    res = {}
    for name, (q, f, ranking, rlimit, lim) in variants.items():
        if name == "relax_filters" and not filters:
            res[name] = {"skipped": True}
            continue
        r, m, _ = _run_one(paths, q, f, None, limit=lim, ranking=ranking, recall_limit=rlimit)
        rp = [x["path"] for x in r]
        rank = _rank_of(rp, expected)
        res[name] = {"found": bool(rank), "rank": rank, "candidate_count": m["candidate_count"],
                     "routes": m["route_counts"]}
    out["interventions"] = res
    return out


def run(paths: config.Paths, diagnose: bool = False, min_score: float | None = None,
        write: bool = True, out_path: str | None = None, split: str | None = None,
        use_dense: bool = False, rerank: bool = False,
        rerank_min_score: int | None = None, ablation: bool = True) -> dict:
    golden = _load_golden(paths.golden)
    queries = golden["queries"]
    selected_split = split if split and split != "all" else None
    if selected_split:
        queries = [q for q in queries if q.get("split", "dev") == selected_split]
    answerable = [q for q in queries if q.get("answerable", True)]
    unanswerable = [q for q in queries if not q.get("answerable", True)]

    per_query: list[dict] = []
    ablation_rows: list[dict] = []
    latencies: list[float] = []
    for q in answerable:
        filters = q.get("filters") or {}
        results, meta, ms = _run_one(paths, q["query"], filters, min_score, limit=50,
                                     use_dense=use_dense, rerank=rerank,
                                     rerank_min_score=rerank_min_score)
        latencies.append(ms)
        m = _metrics_for(q, results)
        per_query.append({"id": q.get("id"), "query": q["query"], **m,
                          "latency_ms": round(ms, 2), "candidate_count": meta["candidate_count"],
                          "route_counts": meta["route_counts"]})
        if ablation:
            # BM25-only ablation (same candidate pool, ranking signal isolated)
            ab_results, _, _ = _run_one(paths, q["query"], filters, min_score, limit=50, ranking="bm25_only")
            ablation_rows.append(_metrics_for(q, ab_results))

    no_answer_rows: list[dict] = []
    for q in unanswerable:
        filters = q.get("filters") or {}
        results, meta, ms = _run_one(paths, q["query"], filters, min_score, limit=10,
                                     use_dense=use_dense, rerank=rerank,
                                     rerank_min_score=rerank_min_score)
        latencies.append(ms)
        no_answer_rows.append({
            "id": q.get("id"), "query": q["query"], "mis_hit": bool(results),
            "returned": [{"path": r["path"], "score": r["score"]} for r in results],
            "candidate_count": meta["candidate_count"], "latency_ms": round(ms, 2),
        })

    index_stats = indexer.stats(paths)
    sorted_lat = sorted(latencies)
    p95 = sorted_lat[min(len(sorted_lat) - 1, int(math.ceil(0.95 * len(sorted_lat))) - 1)] if sorted_lat else 0.0

    failures_hard = [
        f for f in per_query if not f["recall50"]
    ]
    failures_rank = [
        f for f in per_query if f["recall50"] and not f["top5"]
    ]
    diag = []
    if diagnose:
        by_id = {q.get("id"): q for q in queries}
        for f in failures_hard + failures_rank:
            diag.append(_found(paths, by_id[f["id"]], interventions=True))

    report = {
        "evaluated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "golden_path": str(paths.golden),
        "golden_sha": hashlib.sha256(paths.golden.read_bytes()).hexdigest()[:12],
        "golden_version": golden.get("version"),
        "split": selected_split or "all",
        "min_score": config.MIN_SCORE if min_score is None else min_score,
        "variant": {
            "use_dense": bool(use_dense), "embed_model": small_model.EMBED_MODEL if use_dense else "",
            "dense_weight": config.DENSE_WEIGHT if use_dense else 0.0,
            "dense_floor": config.DENSE_FLOOR if use_dense else 0.0,
            "dense_evidence_cos": config.DENSE_EVIDENCE_COS if use_dense else 0.0,
            "rerank": bool(rerank), "rerank_model": small_model.RERANK_MODEL if rerank else "",
            "rerank_top_n": config.RERANK_TOP_N if rerank else 0,
            "rerank_min_score": rerank_min_score,
        },
        "index": {
            "path": index_stats["index"],
            "docs": index_stats["indexed_docs"],
            "eligible_files": index_stats["eligible_files"],
            "index_coverage": index_stats["index_coverage"],
            "frontmatter_complete_rate": index_stats["frontmatter_complete_rate"],
            "frontmatter_missing": index_stats["frontmatter_missing"],
            "unknown_tags": index_stats["unknown_tags"],
        },
        "answerable": {
            "count": len(answerable),
            "recall50": _bool_rate(per_query, "recall50"),
            "top1": _bool_rate(per_query, "top1"),
            "top5": _bool_rate(per_query, "top5"),
            "top10": _bool_rate(per_query, "top10"),
            "mrr": _avg([f["mrr"] for f in per_query]),
            "ndcg10": _avg([f["ndcg10"] for f in per_query]),
            "zero_result_rate": _bool_rate(per_query, "zero_results"),
            "latency_ms_avg": round(_avg(latencies), 2),
            "latency_ms_p95": round(p95, 2),
        },
        "bm25_only_ablation": {
            "recall50": _bool_rate(ablation_rows, "recall50"),
            "top1": _bool_rate(ablation_rows, "top1"),
            "top5": _bool_rate(ablation_rows, "top5"),
            "top10": _bool_rate(ablation_rows, "top10"),
            "mrr": _avg([f["mrr"] for f in ablation_rows]),
            "ndcg10": _avg([f["ndcg10"] for f in ablation_rows]),
        } if ablation else None,
        "no_answer": {
            "count": len(unanswerable),
            "mis_hit_rate": round(sum(1 for r in no_answer_rows if r["mis_hit"]) / len(no_answer_rows), 4) if no_answer_rows else 0.0,
            "rejection_rate": round(sum(1 for r in no_answer_rows if not r["mis_hit"]) / len(no_answer_rows), 4) if no_answer_rows else 0.0,
            "rows": no_answer_rows,
        },
        "failures": {
            "hard_miss": failures_hard,
            "rank_miss_top5": failures_rank,
            "diagnostics": diag,
        },
        "per_query": per_query,
    }
    if write:
        target = Path(out_path) if out_path else paths.index.parent / "eval-latest.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        report["report_path"] = str(target)
    return report


def format_report(report: dict) -> str:
    a = report["answerable"]
    ab = report.get("bm25_only_ablation") or {}
    na = report["no_answer"]
    idx = report["index"]
    lines = [
        f"golden: {report['golden_path']} (sha {report['golden_sha']}, v{report['golden_version']}, split={report.get('split', 'all')})",
        f"variant: {report.get('variant')}",
        f"index : {idx['docs']}/{idx['eligible_files']} docs ({idx['index_coverage']:.1%}), "
        f"frontmatter complete {idx['frontmatter_complete_rate']:.1%}, unknown tags {len(idx['unknown_tags'])}",
        f"answerable ({a['count']}): recall@50={a['recall50']:.1%} top1={a['top1']:.1%} "
        f"top5={a['top5']:.1%} top10={a['top10']:.1%} mrr={a['mrr']:.3f} ndcg@10={a['ndcg10']:.3f} "
        f"zero={a['zero_result_rate']:.1%}",
        f"latency: avg={a['latency_ms_avg']}ms p95={a['latency_ms_p95']}ms",
        (f"bm25-only ablation: recall@50={ab['recall50']:.1%} top10={ab['top10']:.1%} "
         f"mrr={ab['mrr']:.3f} ndcg@10={ab['ndcg10']:.3f}") if ab else "bm25-only ablation: (skipped)",
        f"no-answer ({na['count']}): mis_hit={na['mis_hit_rate']:.1%} rejection={na['rejection_rate']:.1%}",
    ]
    fails = report["failures"]
    if fails["hard_miss"]:
        lines.append(f"hard misses ({len(fails['hard_miss'])}):")
        for f in fails["hard_miss"]:
            lines.append(f"  - {f['id']}: {f['query']} -> expect {f.get('rank')} cand={f['candidate_count']}")
    if fails["rank_miss_top5"]:
        lines.append(f"rank misses top5 ({len(fails['rank_miss_top5'])}):")
        for f in fails["rank_miss_top5"]:
            lines.append(f"  - {f['id']}: {f['query']} rank={f['rank']} cand={f['candidate_count']}")
    for d in fails.get("diagnostics", []):
        lines.append(f"diag {d['id']}: routes={d['route_counts']} cand={d['candidate_count']}")
        for name, v in (d.get("interventions") or {}).items():
            if v.get("skipped"):
                continue
            lines.append(f"   {name}: found={v['found']} rank={v['rank']} cand={v['candidate_count']}")
    if na["rows"] and any(r["mis_hit"] for r in na["rows"]):
        for r in na["rows"]:
            if r["mis_hit"]:
                lines.append(f"no-answer mis-hit {r['id']}: {r['query']} -> {[x['path'] for x in r['returned'][:3]]}")
    if report.get("report_path"):
        lines.append(f"report written: {report['report_path']}")
    return "\n".join(lines)
