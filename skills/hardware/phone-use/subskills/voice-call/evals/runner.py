#!/usr/bin/env python3
"""Subskill frozen-eval runner wrapper → phone-use shared contract evaluator."""
from __future__ import annotations

import sys
from pathlib import Path

PHONE_USE = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PHONE_USE / "scripts"))
from subskill_evals import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
