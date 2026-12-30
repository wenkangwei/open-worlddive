#!/usr/bin/env python3
"""Deterministic contract evaluator for phone-use subskill evals (v0).

self-evolve calls:
    runner CASE.json SUB_SKILL_DIR
and expects the last stdout line:
    {"passed": bool, "score": float, "detail": str}

The evaluator reads `SKILL.md` and `experience.md` in SUB_SKILL_DIR and checks
declarative rubric items. It is intentionally deterministic and offline
(no LLM / no phone): it freezes subskill SOP contracts and rewards verified
`experience.md` genes via partial scores, so self-evolve's retained-gain gate
can run. Real mock-trajectory runners can replace/extend this later.

Case schema:
  {
    "id": "wechat-chat-contract-001",
    "pass_threshold": 0.6,
    "checks": [
      {"type": "frontmatter", "field": "risk", "equals": "send", "weight": 1},
      {"type": "doc_contains", "path": "SKILL.md", "all": ["screen_state", "Send"]},
      {"type": "doc_contains", "any": ["复核", "验证"]},
      {"type": "doc_not_contains", "any": ["盲点发送"]},
      {"type": "experience_gene", "min_entries": 1}
    ]
  }
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path


def _frontmatter(text: str) -> dict:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    out: dict = {}
    for ln in lines[1:]:
        if ln.strip() == "---":
            break
        if ":" not in ln:
            continue
        k, v = ln.split(":", 1)
        out[k.strip()] = v.strip().strip("\"'")
    return out


def _contains(haystack: str, needle: str) -> bool:
    return needle.lower() in haystack.lower()


def _check_gene(exp_text: str, min_entries: int) -> tuple[bool, str]:
    blocks = re.findall(r"(?ms)^\s*-\s*id:\s*(G-\d+)\s*$.*?(?=^\s*-\s*id:\s*G-\d+\s*$|\Z)",
                        exp_text)
    valid = 0
    for block in blocks:
        if re.search(r"(?m)^\s+if:\s*\S", block) and re.search(r"(?m)^\s+then:\s*\S", block) \
                and re.search(r"(?m)^\s+because:\s*\S", block):
            valid += 1
    return valid >= max(1, int(min_entries)), f"experience genes={valid}"


def _check(skill_dir: Path, check: dict, docs: dict) -> tuple[bool, str]:
    kind = str(check.get("type") or "")
    label = str(check.get("label") or kind)
    if kind == "frontmatter":
        meta = docs["frontmatter"]
        field = str(check.get("field") or "")
        got = meta.get(field, "")
        if "equals" in check:
            ok = str(check["equals"]).lower() == str(got).lower()
        elif "in" in check and isinstance(check["in"], list):
            ok = str(got).lower() in {str(x).lower() for x in check["in"]}
        elif "contains" in check:
            ok = _contains(str(got), str(check["contains"]))
        else:
            ok = bool(got)
        return ok, f"{field}={got!r}"
    if kind in ("doc_contains", "doc_not_contains"):
        scope = str(check.get("path") or "all")
        hay = docs["SKILL.md"] if scope == "SKILL.md" else (
            docs["experience.md"] if scope == "experience.md" else docs["all"])
        if kind == "doc_contains":
            all_terms = check.get("all") or []
            any_terms = check.get("any") or []
            ok = all(_contains(hay, str(t)) for t in all_terms)
            if any_terms:
                ok = ok and any(_contains(hay, str(t)) for t in any_terms)
        else:
            any_terms = check.get("any") or check.get("all") or []
            ok = not any(_contains(hay, str(t)) for t in any_terms)
        return ok, label
    if kind == "experience_gene":
        return _check_gene(docs["experience.md"], int(check.get("min_entries") or 1))
    return False, f"unknown check type {kind}"


def evaluate_case(skill_dir: Path, case: dict) -> dict:
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        return {"passed": False, "score": 0.0, "detail": "SKILL.md 不存在"}
    exp_md = skill_dir / "experience.md"
    skill_text = skill_md.read_text(encoding="utf-8", errors="replace")
    exp_text = exp_md.read_text(encoding="utf-8", errors="replace") if exp_md.is_file() else ""
    docs = {
        "SKILL.md": skill_text,
        "experience.md": exp_text,
        "all": skill_text + "\n" + exp_text,
        "frontmatter": _frontmatter(skill_text),
    }
    checks = case.get("checks") or []
    if not checks:
        return {"passed": False, "score": 0.0, "detail": "case 缺 checks"}
    total = passed = 0.0
    failed: list[str] = []
    for c in checks:
        weight = float(c.get("weight", 1.0)) if isinstance(c, dict) else 1.0
        total += max(0.0, weight)
        ok, detail = _check(skill_dir, c if isinstance(c, dict) else {}, docs)
        if ok:
            passed += max(0.0, weight)
        else:
            failed.append(str((c or {}).get("label") or (c or {}).get("type") or "check"))
    score = round(passed / total, 4) if total > 0 else 0.0
    threshold = float(case.get("pass_threshold", 0.6))
    return {
        "passed": score + 1e-9 >= threshold,
        "score": score,
        "detail": f"checks {score:.2f} (threshold {threshold:g})"
                  + (f" failed={','.join(failed)}" if failed else ""),
    }


def run_case_file(case_path: Path, skill_dir: Path) -> dict:
    try:
        case = json.loads(case_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return {"passed": False, "score": 0.0, "detail": f"无法读取 case: {e}"}
    if not isinstance(case, dict) or not case.get("id"):
        return {"passed": False, "score": 0.0, "detail": "case 缺 id"}
    try:
        return evaluate_case(skill_dir, case)
    except Exception as e:  # noqa: BLE001
        return {"passed": False, "score": 0.0, "detail": f"runner 异常: {type(e).__name__}: {e}"}


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print(json.dumps({"passed": False, "detail": "用法：runner CASE.json SKILL_DIR"}, ensure_ascii=False))
        return 0
    result = run_case_file(Path(args[0]), Path(args[1]).resolve())
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
