#!/usr/bin/env python3
"""Repository layout law: check and scaffold directories.

Reads <repo>/layout.json. Run before creating directories or committing.

  python3 scripts/layout.py check
  python3 scripts/layout.py scaffold --domain platform --name my-skill --desc "..."
  python3 scripts/layout.py scaffold --domain business/niji-studio --name content-ops --desc "..." --kind sop
  python3 scripts/layout.py tree
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LAYOUT = REPO / "layout.json"


def load() -> dict:
    return json.loads(LAYOUT.read_text(encoding="utf-8"))


def _ignored(name: str) -> bool:
    return name in {".git", "__pycache__", ".pytest_cache"} or name.startswith(".git")


def check_top(problems: list[str], warnings: list[str], layout: dict) -> None:
    allowed = set(layout["top_level"])
    for entry in sorted(REPO.iterdir(), key=lambda p: p.name):
        name = entry.name
        if _ignored(name):
            continue
        if name.startswith(".") and name not in allowed:
            continue
        if name not in allowed:
            problems.append(f"unknown top-level entry: {name}")


def _has_manifest(path: Path) -> bool:
    return (path / "SKILL.md").exists() and (path / "manifest.json").exists()


def check_skills(problems: list[str], warnings: list[str], layout: dict) -> list[Path]:
    root = REPO / "skills"
    skills: list[Path] = []
    cfg = layout["skills"]
    for domain in sorted(root.iterdir()):
        if not domain.is_dir() or _ignored(domain.name):
            continue
        if domain.name not in cfg["domains"]:
            problems.append(f"skills/: unknown domain {domain.name}")
            continue
        if domain.name in cfg["one_level"]:
            for child in sorted(domain.iterdir()):
                if not child.is_dir() or _ignored(child.name):
                    continue
                if not _has_manifest(child):
                    problems.append(f"skills/{domain.name}/{child.name}: missing SKILL.md or manifest.json")
                skills.append(child)
        elif domain.name in cfg["two_level"]:
            for child in sorted(domain.iterdir()):
                if not child.is_dir() or _ignored(child.name):
                    continue
                if (child / "SKILL.md").exists():
                    if child.name not in cfg.get("flat_business_exceptions", []):
                        problems.append(f"skills/business/{child.name}: flat business skill not registered")
                    else:
                        warnings.append(f"skills/business/{child.name}: flat skill; migrate to business/<domain>/<skill>")
                    skills.append(child)
                else:
                    for skill in sorted(child.iterdir()):
                        if not skill.is_dir() or _ignored(skill.name):
                            continue
                        if not _has_manifest(skill):
                            problems.append(f"skills/business/{child.name}/{skill.name}: missing SKILL.md or manifest.json")
                        skills.append(skill)

    for skill in skills:
        rel = skill.relative_to(REPO).as_posix()
        for entry in skill.iterdir():
            if entry.name in cfg["forbidden_skill_entries"]:
                skill_id = skill.relative_to(REPO / "skills").as_posix()
                if skill_id in cfg.get("skill_data_exceptions", []):
                    warnings.append(f"{rel}/{entry.name}: runtime data in skill dir; move to .agent/data/skills/{skill_id}/")
                else:
                    problems.append(f"{rel}/{entry.name}: runtime data must not live in skill dir")
    return skills


def check_data(problems: list[str], warnings: list[str], layout: dict, skills: list[Path]) -> None:
    mirror = REPO / layout["data"]["mirror_root"]
    if not mirror.exists():
        return
    known = {s.relative_to(REPO / "skills").as_posix() for s in skills}
    for entry in sorted(mirror.rglob("*")):
        if not entry.is_dir() or _ignored(entry.name):
            continue
        rel = entry.relative_to(mirror).as_posix()
        if any(k.startswith(rel + "/") for k in known):
            continue
        if not any(rel == k or rel.startswith(k + "/") for k in known):
            warnings.append(f".agent/data/skills/{rel}: no matching skill directory")


def check_knowledge(problems: list[str], warnings: list[str], layout: dict) -> None:
    root = REPO / "knowledge"
    cfg = layout["knowledge"]
    allowed = set(cfg["allowed_dirs"]) | set(cfg.get("legacy_dirs", []))
    allowed_roots = {"README.md"} | set(cfg.get("allowed_root_files", []))
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if entry.is_dir():
            if entry.name not in allowed:
                problems.append(f"knowledge/{entry.name}: unknown knowledge directory")
        elif entry.name not in allowed_roots:
            if entry.name not in cfg.get("legacy_files", []):
                problems.append(f"knowledge/{entry.name}: unknown root file")
            else:
                warnings.append(f"knowledge/{entry.name}: legacy root file; migrate into a domain dir")


def cmd_check(args) -> int:
    layout = load()
    problems: list[str] = []
    warnings: list[str] = []
    check_top(problems, warnings, layout)
    skills = check_skills(problems, warnings, layout)
    check_data(problems, warnings, layout, skills)
    check_knowledge(problems, warnings, layout)
    for warning in warnings:
        print(f"[warn] {warning}")
    for problem in problems:
        print(f"[error] {problem}")
    print(f"layout: {len(problems)} errors, {len(warnings)} warnings, {len(skills)} skills")
    return 1 if problems else 0


def cmd_scaffold(args) -> int:
    domain = args.domain.strip("/")
    if domain in ("platform", "software", "hardware"):
        base = REPO / "skills" / domain / args.name
    elif domain.startswith("business/") and domain.count("/") == 1:
        base = REPO / "skills" / domain / args.name
    else:
        print("error: --domain must be platform|software|hardware|business/<domain>", file=sys.stderr)
        return 2
    if base.exists():
        print(f"error: {base} already exists", file=sys.stderr)
        return 2
    base.mkdir(parents=True)
    (base / "scripts").mkdir()
    title = args.name.replace("-", " ").title()
    (base / "SKILL.md").write_text(
        f"---\nname: {args.name}\ndescription: {args.desc or title}\n---\n\n# {title}\n\n"
        f"{args.desc or 'TODO: describe this skill.'}\n", encoding="utf-8")
    manifest = {"name": args.name, "version": "0.1.0",
                "kind": args.kind, "domain": domain,
                "requires": {"tools": ["python3"], "mcp": [], "devices": [], "env": []},
                "check": {"cmd": "true", "timeout": 10},
                "provides": [], "domains": []}
    (base / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf-8")
    print(base.relative_to(REPO).as_posix())
    return 0


def cmd_tree(args) -> int:
    layout = load()
    print("skills/")
    root = REPO / "skills"
    for domain in sorted(root.iterdir()):
        if not domain.is_dir() or _ignored(domain.name):
            continue
        print(f"├── {domain.name}/")
        for child in sorted(domain.iterdir()):
            if child.is_dir() and not _ignored(child.name):
                print(f"│   ├── {child.name}/")
    print("\nknowledge/")
    for entry in sorted((REPO / "knowledge").iterdir()):
        if entry.is_dir() and not _ignored(entry.name):
            print(f"├── {entry.name}/")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    p_check = sub.add_parser("check")
    p_check.set_defaults(func=cmd_check)
    p_scaffold = sub.add_parser("scaffold")
    p_scaffold.add_argument("--domain", required=True)
    p_scaffold.add_argument("--name", required=True)
    p_scaffold.add_argument("--desc", default="")
    p_scaffold.add_argument("--kind", choices=["native", "composite", "sop"], default="native")
    p_scaffold.set_defaults(func=cmd_scaffold)
    p_tree = sub.add_parser("tree")
    p_tree.set_defaults(func=cmd_tree)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
