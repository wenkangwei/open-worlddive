#!/usr/bin/env python3
"""Offline compliance gate and PR-body renderer for open-source contributions.

All checks are local and stdlib-only. Network access, when needed, is done by
commands the workflow describes (gh/git), not by this helper.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

CONTRIBUTION_TYPES = {"bugfix", "feature", "docs", "tests", "perf"}
CHECK_STATUSES = {"passed", "not_run"}
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SECRET_PATH_RE = re.compile(
    r"(^|/)(\.env(\..*)?|id_rsa|id_ed25519|credentials\.json|secrets?\.(json|ya?ml))$"
)
REQUIRED_TEXT_FIELDS = ("title", "problem", "value", "change_summary", "branch", "target_branch")


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _text_list(value: Any, *, allow_empty: bool = False) -> bool:
    return (
        isinstance(value, list)
        and (allow_empty or bool(value))
        and all(_text(item) for item in value)
    )


def _validate_check(entry: Any, index: int, errors: list[str]) -> None:
    label = f"tests.checks[{index}]"
    if not isinstance(entry, dict):
        errors.append(f"{label} must be an object")
        return
    if not _text(entry.get("name")):
        errors.append(f"{label}.name is required")
    if not _text(entry.get("command")):
        errors.append(f"{label}.command is required")
    status = entry.get("status")
    if status == "failed":
        errors.append(f"{label} failed; do not submit until the failure is fixed or explained")
    elif status not in CHECK_STATUSES:
        errors.append(f"{label}.status must be passed or not_run")
    if status == "not_run" and not _text(entry.get("note")):
        errors.append(f"{label} is not_run but has no note explaining why")


def validate_proposal(proposal: Any) -> list[str]:
    """Return blocking errors. Warnings are produced by validate_with_warnings."""
    errors: list[str] = []
    if not isinstance(proposal, dict):
        return ["proposal must be a JSON object"]

    if not isinstance(proposal.get("repo"), str) or not REPO_RE.match(proposal["repo"]):
        errors.append("repo must look like owner/name")
    if proposal.get("contribution_type") not in CONTRIBUTION_TYPES:
        errors.append(
            "contribution_type must be one of: " + ", ".join(sorted(CONTRIBUTION_TYPES))
        )
    for field in REQUIRED_TEXT_FIELDS:
        if not _text(proposal.get(field)):
            errors.append(f"{field} is required")

    branch = proposal.get("branch")
    target = proposal.get("target_branch")
    if _text(branch):
        if branch in {"main", "master"}:
            errors.append("branch must be an isolated contribution branch, not main/master")
        if branch == target:
            errors.append("branch must differ from target_branch")

    approval = proposal.get("approval")
    if not isinstance(approval, dict):
        errors.append("approval object is required")
    else:
        if approval.get("user_confirmed") is not True:
            errors.append(
                "approval.user_confirmed must be true: explain the change and value and get "
                "explicit user approval before modifying code or submitting to GitHub"
            )
        for field in ("change_explained", "value_explained"):
            if not _text(approval.get(field)):
                errors.append(f"approval.{field} is required")

    upstream = proposal.get("upstream")
    if not isinstance(upstream, dict):
        errors.append("upstream object is required")
    else:
        if not _text_list(upstream.get("docs_read")):
            errors.append("upstream.docs_read must list the contributing/template docs read")
        duplicate = upstream.get("duplicate_check")
        if not isinstance(duplicate, dict):
            errors.append("upstream.duplicate_check object is required")
        else:
            if duplicate.get("checked") is not True:
                errors.append("upstream.duplicate_check.checked must be true")
            if not _text(duplicate.get("evidence")):
                errors.append(
                    "upstream.duplicate_check.evidence is required (queries and findings)"
                )

    community_task = proposal.get("community_task")
    if community_task is not None:
        if not isinstance(community_task, dict):
            errors.append("community_task must be an object when provided")
        else:
            url = community_task.get("url")
            if not _text(url) or not re.match(r"^https?://\S+$", url.strip()):
                errors.append("community_task.url must be an http(s) URL")
            if community_task.get("workflow_read") is not True:
                errors.append(
                    "community_task.workflow_read must be true: read the quest/task rules "
                    "and linked workflow before claiming or submitting"
                )
            if not _text(community_task.get("claim_command")):
                errors.append("community_task.claim_command is required when community_task is set")

    reproduction = proposal.get("reproduction")
    if not isinstance(reproduction, dict):
        errors.append("reproduction object is required")
    else:
        if not _text_list(reproduction.get("steps")):
            errors.append("reproduction.steps must be a non-empty list of strings")
        for field in ("expected", "actual"):
            if not _text(reproduction.get(field)):
                errors.append(f"reproduction.{field} is required")

    files = proposal.get("files")
    if not _text_list(files):
        errors.append("files must be a non-empty list of changed paths")
    elif isinstance(files, list):
        for path in files:
            if not _text(path):
                continue
            normalized = path.replace("\\", "/")
            if normalized.startswith("/") or ".." in normalized.split("/"):
                errors.append(f"files entry must be a repo-relative path: {path}")
            if SECRET_PATH_RE.search(normalized):
                errors.append(f"refusing secret-like path in PR file list: {path}")

    tests = proposal.get("tests")
    if not isinstance(tests, dict):
        errors.append("tests object is required")
    else:
        added = tests.get("added")
        if not isinstance(added, list) or not all(_text(item) for item in added):
            errors.append("tests.added must be a list of test names or paths")
        elif proposal.get("contribution_type") in {"bugfix", "feature", "perf"} and not added:
            errors.append("tests.added must not be empty for code changes")
        checks = tests.get("checks")
        if not isinstance(checks, list) or not checks:
            errors.append("tests.checks must be a non-empty list")
        else:
            for index, entry in enumerate(checks):
                _validate_check(entry, index, errors)
            if not any(isinstance(e, dict) and e.get("status") == "passed" for e in checks):
                errors.append("tests.checks needs at least one passed check")

    security = proposal.get("security")
    if not isinstance(security, dict):
        errors.append("security object is required")
    else:
        for field in (
            "no_secrets",
            "minimal_scope",
            "no_destructive_changes",
            "fork_or_feature_branch",
        ):
            if security.get(field) is not True:
                errors.append(f"security.{field} must be true")

    return errors


def validate_with_warnings(proposal: Any) -> tuple[list[str], list[str]]:
    errors = validate_proposal(proposal)
    warnings: list[str] = []
    if isinstance(proposal, dict):
        title = proposal.get("title")
        if _text(title) and len(title) > 100:
            warnings.append("title is longer than 100 characters; keep the PR title short")
        tests = proposal.get("tests")
        if isinstance(tests, dict) and isinstance(tests.get("checks"), list):
            passed = sum(
                1
                for c in tests["checks"]
                if isinstance(c, dict) and c.get("status") == "passed"
            )
            if passed == 0:
                warnings.append("no passed check recorded")
        approval = proposal.get("approval")
        if isinstance(approval, dict) and approval.get("user_confirmed") is True:
            pass
    return errors, warnings


def render_pr_body(proposal: dict[str, Any]) -> str:
    """Render a reviewable PR body when the upstream repo has no template."""
    lines: list[str] = []
    lines.extend(["## What and why", "", proposal["problem"].strip(), ""])
    lines.extend([f"**Why it matters:** {proposal['value'].strip()}", ""])
    lines.extend([f"**Change:** {proposal['change_summary'].strip()}", ""])

    lines.extend(["## Related work", ""])
    duplicate = proposal["upstream"]["duplicate_check"]
    lines.append(f"- Duplicate check: {duplicate['evidence'].strip()}")
    lines.append(
        "- Contributing docs read: "
        + ", ".join(item.strip() for item in proposal["upstream"]["docs_read"])
    )
    community_task = proposal.get("community_task")
    if isinstance(community_task, dict) and _text(community_task.get("url")):
        lines.append(f"- Community task: {community_task['url'].strip()}")
    lines.append("")

    reproduction = proposal["reproduction"]
    lines.extend(["## How it was tested", "", "**Reproduction (base commit):**", ""])
    for index, step in enumerate(reproduction["steps"], 1):
        lines.append(f"{index}. {step.strip()}")
    lines.extend(
        [
            "",
            f"- Expected: {reproduction['expected'].strip()}",
            f"- Actual: {reproduction['actual'].strip()}",
            "",
            "**Checks:**",
            "",
        ]
    )
    for check in proposal["tests"]["checks"]:
        mark = "x" if check["status"] == "passed" else " "
        suffix = f" — {check['status']}"
        if check.get("note"):
            suffix += f" ({check['note'].strip()})"
        lines.append(f"- [{mark}] `{check['command'].strip()}` — {check['name'].strip()}{suffix}")
    added = proposal["tests"].get("added") or []
    if added:
        lines.extend(["", "**Regression tests added:** " + ", ".join(f"`{t}`" for t in added)])
    lines.append("")

    lines.extend(["## Checklist", ""])
    lines.append("- [x] Change is minimal and scoped to one problem")
    lines.append("- [x] Regression test covers the reported behavior")
    lines.append("- [x] Only verified checks are marked passed; unrun checks are disclosed")
    lines.append("- [x] No secrets, generated runtime data, or destructive changes included")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def cmd_check(args: argparse.Namespace) -> int:
    try:
        proposal = json.loads(Path(args.file).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read proposal: {exc}", file=sys.stderr)
        return 2
    errors, warnings = validate_with_warnings(proposal)
    print(
        json.dumps(
            {"passed": not errors, "errors": errors, "warnings": warnings},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if not errors else 1


def cmd_pr_body(args: argparse.Namespace) -> int:
    try:
        proposal = json.loads(Path(args.file).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read proposal: {exc}", file=sys.stderr)
        return 2
    errors = validate_proposal(proposal)
    if errors:
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        return 1
    sys.stdout.write(render_pr_body(proposal))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="validate a contribution proposal JSON")
    check.add_argument("--file", required=True)
    check.set_defaults(func=cmd_check)
    body = sub.add_parser("pr-body", help="render a PR body from a valid proposal JSON")
    body.add_argument("--file", required=True)
    body.set_defaults(func=cmd_pr_body)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
