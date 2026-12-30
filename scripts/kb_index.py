#!/usr/bin/env python3
"""Knowledge retrieval engine entry point (thin wrapper around scripts/kb_engine).

Usage:
  python3 scripts/kb_index.py build            # full rebuild (.agent/data/index/knowledge.db)
  python3 scripts/kb_index.py update           # incremental update
  python3 scripts/kb_index.py search "关键词" [--domain X --type X --status X --tag X --limit 10]
  python3 scripts/kb_index.py stats            # coverage / frontmatter / tags
  python3 scripts/kb_index.py eval [--diagnose]
Markdown under knowledge/ stays canonical; the SQLite DB is rebuildable.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kb_engine.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
