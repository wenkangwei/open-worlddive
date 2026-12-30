#!/usr/bin/env python3
"""Self check for oss-contribution: gate accepts valid proposals and rejects risky ones."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from contribution import render_pr_body, validate_proposal, validate_with_warnings  # noqa: E402

SKILL_ROOT = Path(__file__).resolve().parent.parent

SAMPLE = {
    "repo": "example/project",
    "contribution_type": "bugfix",
    "title": "Keep backslashes in unquoted prose answers",
    "problem": "Unquoted answers starting with a lowercase verb lose backslashes.",
    "value": "Users can paste Windows paths without silent corruption.",
    "change_summary": "Escape backslashes before quoting the unquoted lower-case branch.",
    "branch": "fix/answer-prose-backslashes",
    "target_branch": "main",
    "approval": {
        "user_confirmed": True,
        "change_explained": "One-line escaping fix in the prose-answer branch.",
        "value_explained": "Prevents data corruption for Windows paths and regexes.",
    },
    "upstream": {
        "docs_read": ["CONTRIBUTING.md", ".github/pull_request_template.md"],
        "duplicate_check": {
            "checked": True,
            "evidence": "gh pr list --state all --search backslash: no overlapping open PR",
        },
    },
    "reproduction": {
        "steps": ["Run the parser on: answer see C:\\\\temp\\\\new file"],
        "expected": "answer text keeps both backslashes",
        "actual": "backslash is dropped before the round-trip",
    },
    "files": ["src/project/parser.py", "tests/test_parser.py"],
    "tests": {
        "added": ["tests/test_parser.py::test_unquoted_backslashes"],
        "checks": [
            {"name": "targeted tests", "command": "pytest tests/test_parser.py", "status": "passed"},
            {
                "name": "full CI",
                "command": "make ci",
                "status": "not_run",
                "note": "not run locally; noted in the PR",
            },
        ],
    },
    "security": {
        "no_secrets": True,
        "minimal_scope": True,
        "no_destructive_changes": True,
        "fork_or_feature_branch": True,
    },
}


def main() -> int:
    checks: dict[str, bool] = {}

    checks["valid_proposal_passes"] = not validate_proposal(copy.deepcopy(SAMPLE))

    bad_approval = copy.deepcopy(SAMPLE)
    bad_approval["approval"]["user_confirmed"] = False
    checks["missing_user_approval_rejected"] = bool(validate_proposal(bad_approval))

    bad_value = copy.deepcopy(SAMPLE)
    bad_value["value"] = ""
    checks["empty_value_rejected"] = bool(validate_proposal(bad_value))

    bad_duplicate = copy.deepcopy(SAMPLE)
    bad_duplicate["upstream"]["duplicate_check"]["checked"] = False
    checks["unchecked_duplicate_rejected"] = bool(validate_proposal(bad_duplicate))

    bad_tests = copy.deepcopy(SAMPLE)
    bad_tests["tests"]["added"] = []
    checks["missing_regression_test_rejected"] = bool(validate_proposal(bad_tests))

    bad_check = copy.deepcopy(SAMPLE)
    bad_check["tests"]["checks"][0]["status"] = "failed"
    checks["failed_check_rejected"] = bool(validate_proposal(bad_check))

    bad_secret = copy.deepcopy(SAMPLE)
    bad_secret["files"] = [".env"]
    checks["secret_file_rejected"] = bool(validate_proposal(bad_secret))

    bad_branch = copy.deepcopy(SAMPLE)
    bad_branch["branch"] = "main"
    checks["main_branch_rejected"] = bool(validate_proposal(bad_branch))

    quest_sample = copy.deepcopy(SAMPLE)
    quest_sample["community_task"] = {
        "url": "https://github.com/org/community/issues/123",
        "workflow_read": True,
        "claim_command": "/claim https://github.com/owner/repo/pull/456",
        "note": "maintainer runs /complete after merge",
    }
    checks["community_task_proposal_passes"] = not validate_proposal(quest_sample)

    bad_quest = copy.deepcopy(quest_sample)
    bad_quest["community_task"]["workflow_read"] = False
    checks["unread_community_task_rejected"] = bool(validate_proposal(bad_quest))

    bad_quest_url = copy.deepcopy(quest_sample)
    bad_quest_url["community_task"]["url"] = "not-a-url"
    checks["invalid_community_task_url_rejected"] = bool(validate_proposal(bad_quest_url))

    errors, warnings = validate_with_warnings(copy.deepcopy(SAMPLE))
    checks["not_run_has_warning"] = not errors and not warnings

    body = render_pr_body(quest_sample)
    checks["pr_body_sections"] = all(
        section in body
        for section in ("## What and why", "## Related work", "## How it was tested", "## Checklist")
    )
    checks["pr_body_includes_community_task"] = (
        "- Community task: https://github.com/org/community/issues/123" in body
    )
    checks["pr_body_marks_unrun_unchecked"] = "- [ ] `make ci`" in body
    checks["pr_body_marks_passed_checked"] = "- [x] `pytest tests/test_parser.py`" in body

    manifest = json.loads((SKILL_ROOT / "manifest.json").read_text(encoding="utf-8"))
    checks["manifest_valid"] = (
        manifest.get("name") == "oss-contribution"
        and manifest.get("kind") == "native"
        and manifest.get("domain") == "software"
        and manifest.get("check", {}).get("cmd") == "python3 scripts/self_check.py"
        and "python3" in manifest.get("requires", {}).get("tools", [])
    )
    skill_md = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
    checks["skill_frontmatter"] = (
        skill_md.startswith("---\nname: oss-contribution\n")
        and "description:" in skill_md.split("---", 2)[1]
        and ("approval" in skill_md.lower() or "确认" in skill_md)
    )
    checks["references_present"] = (SKILL_ROOT / "references" / "playbook.md").is_file()

    with tempfile.TemporaryDirectory() as tmp:
        proposal_path = Path(tmp) / "proposal.json"
        proposal_path.write_text(json.dumps(SAMPLE), encoding="utf-8")
        script = Path(__file__).resolve().parent / "contribution.py"
        check_run = subprocess.run(
            [sys.executable, str(script), "check", "--file", str(proposal_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        body_run = subprocess.run(
            [sys.executable, str(script), "pr-body", "--file", str(proposal_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        checks["cli_check_passes"] = check_run.returncode == 0 and json.loads(check_run.stdout)[
            "passed"
        ]
        checks["cli_pr_body_passes"] = body_run.returncode == 0 and "## Checklist" in body_run.stdout

        bad_path = Path(tmp) / "bad.json"
        bad_path.write_text(json.dumps(bad_approval), encoding="utf-8")
        bad_run = subprocess.run(
            [sys.executable, str(script), "check", "--file", str(bad_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        checks["cli_rejects_bad_proposal"] = bad_run.returncode == 1 and not json.loads(
            bad_run.stdout
        )["passed"]

    passed = all(checks.values())
    print(json.dumps({"passed": passed, "checks": checks}, ensure_ascii=False))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
