#!/usr/bin/env python3
"""Self check: registry parses, validates, and health/report run."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pm import DEFAULT_REGISTRY, load_registry, project_warnings, validate_registry  # noqa: E402


def main() -> int:
    registry = load_registry(DEFAULT_REGISTRY)
    errors = validate_registry(registry)
    policy = registry.get("policy", {})
    warnings = []
    for project in registry.get("projects", []):
        warnings.extend(project_warnings(project, policy))
    result = {
        "passed": not errors,
        "registry": str(DEFAULT_REGISTRY),
        "projects": len(registry.get("projects", [])),
        "errors": errors,
        "warnings": len(warnings),
    }
    print(json.dumps(result, ensure_ascii=False))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
