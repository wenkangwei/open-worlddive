#!/usr/bin/env python3
"""Convenience entry point for the vendored cli-anything-live2d package."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENDOR = ROOT / "cli_anything_live2d"
sys.path.insert(0, str(VENDOR))

from cli_anything.live2d.live2d_cli import main


if __name__ == "__main__":
    main()
