#!/usr/bin/env python3
"""Run every frozen case in evals/test.jsonl and print a summary."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from runner import run_case  # noqa: E402

EVALS = Path(__file__).resolve().parent
SKILL_DIR = EVALS.parent


def main() -> int:
    results = []
    for line in (EVALS / "test.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        result = run_case(case, SKILL_DIR)
        results.append({"id": case.get("id"), **result})
    passed = sum(1 for item in results if item["passed"])
    summary = {"passed": passed == len(results), "total": len(results),
               "passed_count": passed,
               "failures": [item for item in results if not item["passed"]]}
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
