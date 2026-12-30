#!/usr/bin/env python3
"""薄封装：转发到 skills/software/feishu-kb 的 feishu_kb.py（单一来源）。

保留本路径供 watchdog / 既有脚本调用：
  python3 scripts/kb_feishu_sync.py spaces
  python3 scripts/kb_feishu_sync.py push NOTES/*.md [--space ...]
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "skills/software/feishu-kb/scripts"))

import feishu_kb  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(feishu_kb.main())
