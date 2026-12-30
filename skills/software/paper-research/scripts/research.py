#!/usr/bin/env python3
"""Offline compliance gates and renderers for paper research and arXiv preparation.

All checks are local and stdlib-only. Literature search, experiments, and arXiv
submission are performed by commands/accounts the workflow describes, not here.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

RESEARCH_TYPES = {"new_method", "optimization", "benchmark", "survey", "analysis", "position"}
ARXIV_CATEGORY_RE = re.compile(r"^[a-z][a-z-]*(?:\.[A-Za-z]{2,})?$")
URL_RE = re.compile(r"^https?://\S+$")

PROPOSAL_TEXT_FIELDS = (
    "title",
    "field",
    "research_question",
    "hypothesis",
    "gap",
    "expected_contribution",
)
# (warning_chars, hard_error_chars): keep briefs readable even when another model fills them.
STYLE_LIMITS = {
    "title": (160, 220),
    "field": (120, 200),
    "research_question": (220, 400),
    "hypothesis": (350, 600),
    "gap": (450, 800),
    "method": (900, 1600),
    "expected_contribution": (300, 500),
}
PAPER_REASON_LIMITS = (160, 260)
NOVELTY_SUMMARY_LIMITS = (300, 500)
LIST_ITEM_LIMITS = (160, 260)
RESOURCE_LIMITS = (200, 320)
APPROVAL_LIMITS = (200, 320)
METHOD_BULLET_MARKERS = ("-", "*", "•")


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _text_list(value: Any, *, allow_empty: bool = False) -> bool:
    return (
        isinstance(value, list)
        and (allow_empty or bool(value))
        and all(_text(item) for item in value)
    )


def _url(value: Any) -> bool:
    return _text(value) and bool(URL_RE.match(value.strip()))


def _paper_entries(value: Any, label: str, reason_field: str, errors: list[str]) -> None:
    if not isinstance(value, list) or not value:
        errors.append(f"{label} must be a non-empty list")
        return
    for index, entry in enumerate(value):
        item_label = f"{label}[{index}]"
        if not isinstance(entry, dict):
            errors.append(f"{item_label} must be an object")
            continue
        if not _text(entry.get("id")):
            errors.append(f"{item_label}.id is required")
        if not _url(entry.get("url")):
            errors.append(f"{item_label}.url must be an http(s) URL")
        if not _text(entry.get(reason_field)):
            errors.append(f"{item_label}.{reason_field} is required")


def validate_proposal(proposal: Any) -> list[str]:
    """Return blocking errors for a research proposal."""
    errors: list[str] = []
    if not isinstance(proposal, dict):
        return ["proposal must be a JSON object"]

    if proposal.get("research_type") not in RESEARCH_TYPES:
        errors.append(
            "research_type must be one of: " + ", ".join(sorted(RESEARCH_TYPES))
        )
    for field in PROPOSAL_TEXT_FIELDS:
        if not _text(proposal.get(field)):
            errors.append(f"{field} is required")
    method = proposal.get("method")
    if not (_text(method) or _text_list(method)):
        errors.append("method must be a non-empty string or list of short strings")

    mining = proposal.get("paper_mining")
    if not isinstance(mining, dict):
        errors.append("paper_mining object is required")
    else:
        for field in ("sources", "queries", "selection_criteria"):
            if not _text_list(mining.get(field)):
                errors.append(f"paper_mining.{field} must be a non-empty list of strings")
        _paper_entries(
            mining.get("shortlisted_papers"),
            "paper_mining.shortlisted_papers",
            "why_high_quality",
            errors,
        )

    novelty = proposal.get("novelty_evidence")
    if not isinstance(novelty, dict):
        errors.append("novelty_evidence object is required")
    else:
        if not _text_list(novelty.get("search_queries")):
            errors.append("novelty_evidence.search_queries must be a non-empty list of strings")
        if novelty.get("overlap_checked") is not True:
            errors.append(
                "novelty_evidence.overlap_checked must be true: search related work "
                "and record concrete differences before proposing a contribution"
            )
        _paper_entries(
            novelty.get("related_papers"),
            "novelty_evidence.related_papers",
            "relation",
            errors,
        )
        if not _text(novelty.get("summary")):
            errors.append("novelty_evidence.summary is required")

    for field in ("baselines", "datasets", "metrics", "experiments", "risks"):
        if not _text_list(proposal.get(field)):
            errors.append(f"{field} must be a non-empty list of strings")

    resources = proposal.get("resources")
    if not isinstance(resources, dict):
        errors.append("resources object is required")
    else:
        for field in ("compute", "time"):
            if not _text(resources.get(field)):
                errors.append(f"resources.{field} is required")
        deps = resources.get("dependencies")
        if not isinstance(deps, list) or not all(_text(item) for item in deps):
            errors.append("resources.dependencies must be a list of strings")

    ethics = proposal.get("ethics")
    if not isinstance(ethics, dict):
        errors.append("ethics object is required")
    else:
        for field in (
            "data_license_checked",
            "pii_handled",
            "no_fabrication",
            "disclosure_planned",
        ):
            if ethics.get(field) is not True:
                errors.append(f"ethics.{field} must be true")

    approval = proposal.get("approval")
    if not isinstance(approval, dict):
        errors.append("approval object is required")
    else:
        if approval.get("user_confirmed") is not True:
            errors.append(
                "approval.user_confirmed must be true: explain the question, method, "
                "value, cost, and risks and get explicit user approval before running "
                "expensive experiments or drafting external-facing work"
            )
        for field in ("scope_explained", "value_explained"):
            if not _text(approval.get(field)):
                errors.append(f"approval.{field} is required")

    return errors


def _length_of(value: Any) -> int:
    if isinstance(value, str):
        return len(value.strip())
    if isinstance(value, list):
        return sum(len(item.strip()) for item in value if isinstance(item, str))
    return 0


def _style_issues(proposal: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return (hard_errors, warnings) for brief readability and point-first style."""
    errors: list[str] = []
    warnings: list[str] = []

    for field, (warn_limit, hard_limit) in STYLE_LIMITS.items():
        value = proposal.get(field)
        if not (_text(value) or (field == "method" and _text_list(value))):
            continue
        length = _length_of(value)
        if length > hard_limit:
            errors.append(
                f"{field} is {length} chars (hard limit {hard_limit}); shorten it and "
                "move details to notes or an appendix"
            )
        elif length > warn_limit:
            warnings.append(
                f"{field} is {length} chars (target <= {warn_limit}); tighten it: "
                "one idea per short sentence or bullet"
            )

    method = proposal.get("method")
    if isinstance(method, str) and len(method.strip()) > 300:
        has_bullets = any(
            line.lstrip().startswith(METHOD_BULLET_MARKERS)
            or re.match(r"^\d+[.)]\s", line.lstrip())
            for line in method.splitlines()
        )
        if not has_bullets and "\n" not in method:
            warnings.append(
                "method is a long single paragraph; split it into short bullets "
                "(3-5 points, one sentence each)"
            )
    if isinstance(method, list):
        for index, item in enumerate(method):
            if isinstance(item, str) and len(item.strip()) > NOVELTY_SUMMARY_LIMITS[1]:
                errors.append(
                    f"method[{index}] is too long; split it into shorter points"
                )
            elif isinstance(item, str) and len(item.strip()) > LIST_ITEM_LIMITS[0]:
                warnings.append(
                    f"method[{index}] is longer than {LIST_ITEM_LIMITS[0]} chars; tighten it"
                )

    mining = proposal.get("paper_mining")
    if isinstance(mining, dict):
        papers = mining.get("shortlisted_papers")
        if isinstance(papers, list):
            if len(papers) < 3:
                warnings.append(
                    "fewer than 3 shortlisted papers; widen mining or justify narrow scope"
                )
            for index, paper in enumerate(papers):
                if not isinstance(paper, dict):
                    continue
                reason = paper.get("why_high_quality")
                if _text(reason):
                    length = len(reason.strip())
                    if length > PAPER_REASON_LIMITS[1]:
                        errors.append(
                            f"paper_mining.shortlisted_papers[{index}].why_high_quality "
                            f"is {length} chars (hard limit {PAPER_REASON_LIMITS[1]})"
                        )
                    elif length > PAPER_REASON_LIMITS[0]:
                        warnings.append(
                            f"paper_mining.shortlisted_papers[{index}].why_high_quality "
                            f"is {length} chars (target <= {PAPER_REASON_LIMITS[0]}); use one sentence"
                        )

    novelty = proposal.get("novelty_evidence")
    if isinstance(novelty, dict):
        related = novelty.get("related_papers")
        if isinstance(related, list):
            if len(related) < 2:
                warnings.append("fewer than 2 related papers; prior-art check may be thin")
            for index, paper in enumerate(related):
                if not isinstance(paper, dict):
                    continue
                relation = paper.get("relation")
                if _text(relation):
                    length = len(relation.strip())
                    if length > PAPER_REASON_LIMITS[1]:
                        errors.append(
                            f"novelty_evidence.related_papers[{index}].relation is "
                            f"{length} chars (hard limit {PAPER_REASON_LIMITS[1]})"
                        )
                    elif length > PAPER_REASON_LIMITS[0]:
                        warnings.append(
                            f"novelty_evidence.related_papers[{index}].relation is "
                            f"{length} chars (target <= {PAPER_REASON_LIMITS[0]}); use one sentence"
                        )
        summary = novelty.get("summary")
        if _text(summary):
            length = len(summary.strip())
            if length > NOVELTY_SUMMARY_LIMITS[1]:
                errors.append(
                    f"novelty_evidence.summary is {length} chars "
                    f"(hard limit {NOVELTY_SUMMARY_LIMITS[1]}); keep the key difference in 2-3 sentences"
                )
            elif length > NOVELTY_SUMMARY_LIMITS[0]:
                warnings.append(
                    f"novelty_evidence.summary is {length} chars "
                    f"(target <= {NOVELTY_SUMMARY_LIMITS[0]}); keep it to 2-3 short sentences"
                )

    for field in ("baselines", "datasets", "metrics", "experiments", "risks"):
        items = proposal.get(field)
        if not isinstance(items, list):
            continue
        for index, item in enumerate(items):
            if not _text(item):
                continue
            length = len(item.strip())
            if length > LIST_ITEM_LIMITS[1]:
                errors.append(
                    f"{field}[{index}] is {length} chars (hard limit {LIST_ITEM_LIMITS[1]}); "
                    "move detail to the experiment plan/notes"
                )
            elif length > LIST_ITEM_LIMITS[0]:
                warnings.append(
                    f"{field}[{index}] is {length} chars (target <= {LIST_ITEM_LIMITS[0]}); use one short line"
                )

    resources = proposal.get("resources")
    if isinstance(resources, dict):
        for field in ("compute", "time"):
            value = resources.get(field)
            if _text(value):
                length = len(value.strip())
                if length > RESOURCE_LIMITS[1]:
                    errors.append(
                        f"resources.{field} is {length} chars (hard limit {RESOURCE_LIMITS[1]})"
                    )
                elif length > RESOURCE_LIMITS[0]:
                    warnings.append(
                        f"resources.{field} is {length} chars (target <= {RESOURCE_LIMITS[0]}); "
                        "state budget and dates in one line"
                    )

    approval = proposal.get("approval")
    if isinstance(approval, dict):
        for field in ("scope_explained", "value_explained"):
            value = approval.get(field)
            if _text(value):
                length = len(value.strip())
                if length > APPROVAL_LIMITS[1]:
                    errors.append(
                        f"approval.{field} is {length} chars (hard limit {APPROVAL_LIMITS[1]})"
                    )
                elif length > APPROVAL_LIMITS[0]:
                    warnings.append(
                        f"approval.{field} is {length} chars (target <= {APPROVAL_LIMITS[0]}); "
                        "state scope/value in 1-2 short sentences"
                    )

    return errors, warnings


def validate_with_warnings(proposal: Any) -> tuple[list[str], list[str]]:
    errors = validate_proposal(proposal)
    warnings: list[str] = []
    if isinstance(proposal, dict):
        style_errors, style_warnings = _style_issues(proposal)
        errors.extend(style_errors)
        warnings.extend(style_warnings)
    return errors, warnings


def render_brief(proposal: dict[str, Any]) -> str:
    """Render a reviewable research brief from a valid proposal."""
    lines: list[str] = [f"# Research brief: {proposal['title'].strip()}", ""]
    lines.append(f"- Type: {proposal['research_type']}")
    lines.append(f"- Field: {proposal['field'].strip()}")
    lines.append(f"- User confirmed: {proposal['approval']['user_confirmed']}")
    lines.extend(["", "## Question and hypothesis", ""])
    lines.append(f"**Research question:** {proposal['research_question'].strip()}")
    lines.append("")
    lines.append(f"**Hypothesis:** {proposal['hypothesis'].strip()}")
    lines.append("")
    lines.append(f"**Gap:** {proposal['gap'].strip()}")
    lines.extend(["", "## Method and contribution", ""])
    method = proposal["method"]
    if isinstance(method, list):
        lines.extend(f"- {item.strip()}" for item in method)
    else:
        lines.append(method.strip())
    lines.append("")
    lines.append(f"**Expected contribution:** {proposal['expected_contribution'].strip()}")

    mining = proposal["paper_mining"]
    lines.extend(["", "## Paper mining", ""])
    lines.append("- Sources: " + ", ".join(item.strip() for item in mining["sources"]))
    lines.append("- Queries: " + "; ".join(item.strip() for item in mining["queries"]))
    lines.append(
        "- Selection criteria: "
        + "; ".join(item.strip() for item in mining["selection_criteria"])
    )
    lines.append("")
    lines.append("**Shortlisted papers:**")
    for paper in mining["shortlisted_papers"]:
        lines.append(
            f"- `{paper['id'].strip()}` — {paper['url'].strip()} — "
            f"{paper['why_high_quality'].strip()}"
        )

    novelty = proposal["novelty_evidence"]
    lines.extend(["", "## Novelty check", ""])
    lines.append(
        "- Search queries: " + "; ".join(item.strip() for item in novelty["search_queries"])
    )
    lines.append(f"- Overlap checked: {novelty['overlap_checked']}")
    lines.append("")
    for paper in novelty["related_papers"]:
        lines.append(
            f"- `{paper['id'].strip()}` — {paper['url'].strip()} — {paper['relation'].strip()}"
        )
    lines.append("")
    lines.append(f"**Summary:** {novelty['summary'].strip()}")

    lines.extend(["", "## Experiment plan", ""])
    for label, field in (
        ("Baselines", "baselines"),
        ("Datasets", "datasets"),
        ("Metrics", "metrics"),
        ("Experiments", "experiments"),
    ):
        lines.append(f"- {label}: " + "; ".join(item.strip() for item in proposal[field]))

    resources = proposal["resources"]
    lines.extend(["", "## Resources, risks, ethics", ""])
    lines.append(f"- Compute: {resources['compute'].strip()}")
    lines.append(f"- Time: {resources['time'].strip()}")
    deps = resources.get("dependencies") or []
    lines.append("- Dependencies: " + ("; ".join(item.strip() for item in deps) or "none"))
    lines.append("- Risks: " + "; ".join(item.strip() for item in proposal["risks"]))
    ethics = proposal["ethics"]
    lines.append(
        "- Ethics: "
        f"data_license_checked={ethics['data_license_checked']}, "
        f"pii_handled={ethics['pii_handled']}, "
        f"no_fabrication={ethics['no_fabrication']}, "
        f"disclosure_planned={ethics['disclosure_planned']}"
    )

    approval = proposal["approval"]
    lines.extend(["", "## Approval record", ""])
    lines.append(f"- Scope: {approval['scope_explained'].strip()}")
    lines.append(f"- Value: {approval['value_explained'].strip()}")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def validate_paper_checklist(checklist: Any) -> list[str]:
    """Return blocking errors for a pre-submission paper checklist."""
    errors: list[str] = []
    if not isinstance(checklist, dict):
        return ["paper checklist must be a JSON object"]

    for field in ("title", "abstract", "venue"):
        if not _text(checklist.get(field)):
            errors.append(f"{field} is required")

    if not _text_list(checklist.get("authors")):
        errors.append("authors must be a non-empty list of strings")
    if checklist.get("authors_confirmed") is not True:
        errors.append("authors_confirmed must be true before submission")

    categories = checklist.get("arxiv_categories")
    if not _text_list(categories):
        errors.append("arxiv_categories must be a non-empty list")
    elif isinstance(categories, list):
        for category in categories:
            if _text(category) and not ARXIV_CATEGORY_RE.match(category.strip()):
                errors.append(f"arxiv_categories entry looks invalid: {category}")

    claims = checklist.get("claims")
    if not isinstance(claims, list) or not claims:
        errors.append("claims must be a non-empty list")
    else:
        for index, entry in enumerate(claims):
            label = f"claims[{index}]"
            if not isinstance(entry, dict):
                errors.append(f"{label} must be an object")
                continue
            if not _text(entry.get("claim")):
                errors.append(f"{label}.claim is required")
            if not _text(entry.get("evidence")):
                errors.append(f"{label}.evidence is required")
            if entry.get("checked") is not True:
                errors.append(
                    f"{label}.checked must be true: every claim must trace to verified "
                    "results, tables, figures, or experiments"
                )

    citations = checklist.get("citations")
    if not isinstance(citations, list) or not citations:
        errors.append("citations must be a non-empty list")
    else:
        for index, entry in enumerate(citations):
            label = f"citations[{index}]"
            if not isinstance(entry, dict):
                errors.append(f"{label} must be an object")
                continue
            if not _text(entry.get("key")):
                errors.append(f"{label}.key is required")
            if not _url(entry.get("url")):
                errors.append(f"{label}.url must be an http(s) URL")
            if entry.get("verified") is not True:
                errors.append(
                    f"{label}.verified must be true: check the citation against the "
                    "original paper/metadata"
                )
    if checklist.get("citations_verified") is not True:
        errors.append("citations_verified must be true")

    reproducibility = checklist.get("reproducibility")
    if not isinstance(reproducibility, dict):
        errors.append("reproducibility object is required")
    else:
        if reproducibility.get("seeds_disclosed") is not True:
            errors.append("reproducibility.seeds_disclosed must be true")
        for field in ("data_availability", "limitations"):
            if not _text(reproducibility.get(field)):
                errors.append(f"reproducibility.{field} is required")

    ethics = checklist.get("ethics")
    if not isinstance(ethics, dict):
        errors.append("ethics object is required")
    else:
        for field in ("license_checked", "pii_removed", "ai_disclosure", "no_fabrication"):
            if ethics.get(field) is not True:
                errors.append(f"ethics.{field} must be true")

    submission = checklist.get("submission")
    if not isinstance(submission, dict):
        errors.append("submission object is required")
    else:
        for field in ("user_confirmed", "venue_rules_read", "author_consent"):
            if submission.get(field) is not True:
                errors.append(f"submission.{field} must be true")

    return errors


def validate_paper_with_warnings(checklist: Any) -> tuple[list[str], list[str]]:
    errors = validate_paper_checklist(checklist)
    warnings: list[str] = []
    if isinstance(checklist, dict):
        title = checklist.get("title")
        if _text(title) and len(title.strip()) > 200:
            warnings.append("title is longer than 200 characters; tighten it")
        abstract = checklist.get("abstract")
        if _text(abstract) and len(abstract.strip()) > 2500:
            warnings.append("abstract is longer than 2500 characters")
        citations = checklist.get("citations")
        if isinstance(citations, list) and 0 < len(citations) < 3:
            warnings.append("fewer than 3 verified citations; references may be too thin")
        claims = checklist.get("claims")
        if isinstance(claims, list) and len(claims) > 8:
            warnings.append("more than 8 claims; make sure each is distinct and evidence-backed")
    return errors, warnings


def render_checklist(checklist: dict[str, Any]) -> str:
    """Render a pre-submission checklist from a valid paper checklist."""
    lines: list[str] = [f"# Pre-submission checklist: {checklist['title'].strip()}", ""]
    lines.append(f"- Venue: {checklist['venue'].strip()}")
    lines.append("- Authors: " + ", ".join(item.strip() for item in checklist["authors"]))
    lines.append(
        "- arXiv categories: "
        + ", ".join(item.strip() for item in checklist["arxiv_categories"])
    )
    lines.append(f"- Authors confirmed: {checklist['authors_confirmed']}")
    lines.extend(["", "## Abstract", "", checklist["abstract"].strip(), ""])

    lines.extend(["## Claims and evidence", ""])
    for claim in checklist["claims"]:
        mark = "x" if claim.get("checked") is True else " "
        lines.append(
            f"- [{mark}] {claim['claim'].strip()} — evidence: {claim['evidence'].strip()}"
        )

    lines.extend(["", "## Citations", ""])
    for citation in checklist["citations"]:
        mark = "x" if citation.get("verified") is True else " "
        lines.append(
            f"- [{mark}] `{citation['key'].strip()}` — {citation['url'].strip()}"
        )
    lines.append(f"- Citations verified: {checklist['citations_verified']}")

    repro = checklist["reproducibility"]
    lines.extend(["", "## Reproducibility and limitations", ""])
    lines.append(f"- Seeds disclosed: {repro['seeds_disclosed']}")
    lines.append(f"- Data availability: {repro['data_availability'].strip()}")
    lines.append(f"- Limitations: {repro['limitations'].strip()}")

    ethics = checklist["ethics"]
    lines.extend(["", "## Ethics", ""])
    for field in ("license_checked", "pii_removed", "ai_disclosure", "no_fabrication"):
        lines.append(f"- {field}: {ethics[field]}")

    submission = checklist["submission"]
    lines.extend(["", "## Submission gate", ""])
    for field in ("user_confirmed", "venue_rules_read", "author_consent"):
        lines.append(f"- {field}: {submission[field]}")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _load_json(path: str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def cmd_check(args: argparse.Namespace) -> int:
    try:
        proposal = _load_json(args.file)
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


def cmd_brief(args: argparse.Namespace) -> int:
    try:
        proposal = _load_json(args.file)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read proposal: {exc}", file=sys.stderr)
        return 2
    errors, warnings = validate_with_warnings(proposal)
    if errors:
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        return 1
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    sys.stdout.write(render_brief(proposal))
    return 0


def cmd_paper_check(args: argparse.Namespace) -> int:
    try:
        checklist = _load_json(args.file)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read paper checklist: {exc}", file=sys.stderr)
        return 2
    errors, warnings = validate_paper_with_warnings(checklist)
    print(
        json.dumps(
            {"passed": not errors, "errors": errors, "warnings": warnings},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if not errors else 1


def cmd_checklist(args: argparse.Namespace) -> int:
    try:
        checklist = _load_json(args.file)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read paper checklist: {exc}", file=sys.stderr)
        return 2
    errors = validate_paper_checklist(checklist)
    if errors:
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        return 1
    sys.stdout.write(render_checklist(checklist))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="validate a research proposal JSON")
    check.add_argument("--file", required=True)
    check.set_defaults(func=cmd_check)
    brief = sub.add_parser("brief", help="render a research brief from a valid proposal JSON")
    brief.add_argument("--file", required=True)
    brief.set_defaults(func=cmd_brief)
    paper_check = sub.add_parser("paper-check", help="validate a paper submission checklist JSON")
    paper_check.add_argument("--file", required=True)
    paper_check.set_defaults(func=cmd_paper_check)
    checklist = sub.add_parser("checklist", help="render a checklist from a valid paper JSON")
    checklist.add_argument("--file", required=True)
    checklist.set_defaults(func=cmd_checklist)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
