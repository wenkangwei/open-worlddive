"""CLI for the knowledge retrieval engine (invoked via scripts/kb_index.py)."""
from __future__ import annotations

import argparse
import json
import sys

from . import config, evaluate, indexer, search


def _print(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def cmd_build(args) -> int:
    paths = config.resolve_paths(root=args.root, index=args.index)
    res = indexer.build(paths)
    _print(res) if args.json else print(f"built {res['indexed']} docs -> {res['index']}")
    return 0


def cmd_update(args) -> int:
    paths = config.resolve_paths(root=args.root, index=args.index)
    res = indexer.update(paths)
    if args.json:
        _print(res)
    else:
        print(f"update: +{res.get('added', 0)} ~{res.get('updated', 0)} -{res.get('removed', 0)} "
              f"={res.get('unchanged', 0)} total={res.get('total', 0)}")
    return 0


def cmd_search(args) -> int:
    paths = config.resolve_paths(root=args.root, index=args.index)
    filters = {"domain": args.domain, "type": args.type, "status": args.status,
               "line": args.line, "tag": args.tag}
    payload = search.search(paths, " ".join(args.query), filters=filters, limit=args.limit,
                            min_score=args.min_score, ranking=args.ranking, with_meta=args.meta,
                            use_dense=args.dense, rerank=args.rerank,
                            rerank_min_score=args.rerank_min_score)
    if args.json:
        _print(payload)
        return 0
    if not payload["results"]:
        print(f"no results for: {' '.join(args.query)}")
        return 0
    for r in payload["results"]:
        tags = ",".join(r["tags"])
        print(f"{r['rank']}. [{r['score']:.3f}] {r['title']}")
        print(f"   {r['path']}  ({r['domain']}/{r['type']}/{r['status']}{' | line=' + r['line'] if r['line'] else ''})")
        if tags:
            print(f"   tags: {tags}")
        print(f"   {r['snippet']}")
        if r["duplicates"]:
            print(f"   duplicates: {', '.join(r['duplicates'])}")
    if args.meta:
        m = payload["meta"]
        print(f"\n[meta] tokens={m['tokens']} long={m['long_terms']} short={m['short_terms']} "
              f"routes={m['route_counts']} candidates={m['candidate_count']}")
    return 0


def cmd_stats(args) -> int:
    paths = config.resolve_paths(root=args.root, index=args.index)
    st = indexer.stats(paths)
    if args.json:
        _print(st)
        return 0
    print(f"index: {st['index']}  ({st['db_size_kb']} KB, schema v{st['schema_version']}, built {st['built_at']})")
    print(f"coverage: {st['indexed_docs']}/{st['eligible_files']} eligible files "
          f"({st['index_coverage']:.1%}); stale={st['index_stale']} missing={len(st['index_missing'])} "
          f"orphans={len(st['index_orphans'])}")
    print(f"frontmatter complete: {st['frontmatter_complete']}/{st['eligible_files']} "
          f"({st['frontmatter_complete_rate']:.1%}); missing fields: {st['frontmatter_missing']}")
    print(f"by domain: {st['by_domain']}")
    print(f"by type: {st['by_type']}")
    print(f"by status: {st['by_status']}")
    print(f"by line: {st['by_line']}")
    print(f"tags: {st['tag_count']} (vocab loaded: {st['vocab_loaded']}); unknown: {st['unknown_tags']}")
    print(f"vectors: {st.get('vectors_indexed', 0)}/{st['indexed_docs']} ({st.get('vector_model') or 'none'})")
    print(f"top tags: {st['top_tags']}")
    return 0


def cmd_eval(args) -> int:
    paths = config.resolve_paths(root=args.root, index=args.index,
                                 golden=args.golden, vocab=args.vocab)
    report = evaluate.run(paths, diagnose=args.diagnose, min_score=args.min_score,
                          write=not args.no_write, out_path=args.out, split=args.split,
                          use_dense=args.dense, rerank=args.rerank,
                          rerank_min_score=args.rerank_min_score,
                          ablation=not args.no_ablation)
    if args.json:
        _print(report)
    else:
        print(evaluate.format_report(report))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="kb_index.py", description="Knowledge retrieval engine (SQLite FTS5)")
    ap.add_argument("--root", help="repo root (default: WB_REPO or detected)")
    ap.add_argument("--index", help="index DB path (default: .agent/data/index/knowledge.db)")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("build", help="full rebuild of the index")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("update", help="incremental update of the index")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("search", help="search knowledge and return path + snippet + tags")
    p.add_argument("query", nargs="+")
    p.add_argument("--limit", type=int, default=config.DEFAULT_LIMIT)
    p.add_argument("--min-score", type=float, default=None)
    p.add_argument("--ranking", choices=["full", "bm25_only", "like_only"], default="full")
    p.add_argument("--domain")
    p.add_argument("--type")
    p.add_argument("--status")
    p.add_argument("--line")
    p.add_argument("--tag")
    p.add_argument("--json", action="store_true")
    p.add_argument("--meta", action="store_true")
    p.add_argument("--dense", action="store_true", help="enable Ollama embedding recall route")
    p.add_argument("--rerank", action="store_true", help="rerank top candidates with local small LLM")
    p.add_argument("--rerank-min-score", type=int, default=None,
                   help="drop reranked candidates below this 0-3 score")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("stats", help="index + frontmatter + tag stats")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("eval", help="evaluate retrieval on the frozen golden set")
    p.add_argument("--golden", help="golden set JSON path")
    p.add_argument("--vocab", help="controlled tag vocabulary JSON path")
    p.add_argument("--out", help="report output path (default: .agent/data/index/eval-latest.json)")
    p.add_argument("--no-write", action="store_true", help="do not write report file")
    p.add_argument("--split", choices=["all", "dev", "test"], default="all",
                   help="evaluate only one frozen split (tune on dev, verify on test; default all)")
    p.add_argument("--diagnose", action="store_true", help="run funnel diagnostics + interventions on failures")
    p.add_argument("--min-score", type=float, default=None)
    p.add_argument("--dense", action="store_true", help="enable Ollama embedding recall route")
    p.add_argument("--rerank", action="store_true", help="rerank top candidates with local small LLM")
    p.add_argument("--rerank-min-score", type=int, default=None,
                   help="drop reranked candidates below this 0-3 score")
    p.add_argument("--no-ablation", action="store_true", help="skip BM25-only ablation (faster)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_eval)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, ValueError) as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
