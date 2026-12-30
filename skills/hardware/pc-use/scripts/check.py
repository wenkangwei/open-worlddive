#!/usr/bin/env python3
"""Self-check for pc-use skill (no side effects)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pc_common as C  # noqa: E402

ok = True

def check(cond: bool, msg: str) -> None:
    global ok
    print(("OK   " if cond else "FAIL ") + msg)
    ok = ok and cond

check(C.AGENT_SCRIPT.exists(), f"agent script exists: {C.AGENT_SCRIPT.name}")
check(C.REPO.exists(), "repo root resolved")
try:
    C.spool_dir()
    check(True, "spool dir resolvable")
except OSError as exc:
    check(False, f"spool dir: {exc}")
cfg = C.load_config()
check("enabled" in cfg and "allow" in cfg, "config shape valid")
check(isinstance(cfg.get("enabled"), bool), "enabled is bool")
for cat in C.CATEGORIES:
    check(cat in cfg["allow"], f"category {cat} present")
try:
    json.loads(json.dumps(cfg))
    check(True, "config JSON serializable")
except TypeError as exc:
    check(False, f"config serialization: {exc}")
raise SystemExit(0 if ok else 1)
