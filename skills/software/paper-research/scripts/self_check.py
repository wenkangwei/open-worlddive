#!/usr/bin/env python3
"""Self check for paper-research: gates accept valid proposals and reject unverified ones."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from research import (  # noqa: E402
    render_brief,
    render_checklist,
    validate_paper_checklist,
    validate_paper_with_warnings,
    validate_proposal,
    validate_with_warnings,
)

SKILL_ROOT = Path(__file__).resolve().parent.parent

SAMPLE_PROPOSAL = {
    "research_type": "optimization",
    "title": "Adaptive Evaluation Screening for Multi-Objective Agent RSI",
    "field": "LLM agent harness optimization",
    "research_question": "Can a shared pilot screen cut full multi-objective evaluation cost without losing Pareto frontier quality?",
    "hypothesis": "Screening candidates on a calibrated subset preserves most frontier quality at lower evaluation cost.",
    "gap": "Existing harness RSI methods evaluate many candidates on full suites; budget-aware screening is understudied.",
    "paper_mining": {
        "sources": ["arXiv", "Semantic Scholar", "OpenAlex"],
        "queries": [
            '"agent harness" AND "recursive self-improvement"',
            '"multi-objective" AND "harness optimization"',
        ],
        "selection_criteria": ["明确基线", "可复现设置", "多目标或预算讨论"],
        "shortlisted_papers": [
            {
                "id": "arXiv:2612.25663",
                "url": "https://arxiv.org/abs/2612.25663",
                "why_high_quality": "多基准多模型评估，含 Pareto 前沿分析",
            },
            {
                "id": "arXiv:2603.28052",
                "url": "https://arxiv.org/abs/2603.28052",
                "why_high_quality": "相关 harness 搜索基线，实验设置清楚",
            },
            {
                "id": "arXiv:2507.19457",
                "url": "https://arxiv.org/abs/2507.19457",
                "why_high_quality": "优化器方法参照，含消融",
            },
        ],
    },
    "novelty_evidence": {
        "search_queries": ["budget-aware harness optimization", "pilot screening multi-objective evaluation"],
        "overlap_checked": True,
        "related_papers": [
            {
                "id": "arXiv:2612.25663",
                "url": "https://arxiv.org/abs/2612.25663",
                "relation": "研究多目标 Agent RSI，侧重搜索方向而非评估筛选",
            },
            {
                "id": "arXiv:2603.28052",
                "url": "https://arxiv.org/abs/2603.28052",
                "relation": "相关 harness 搜索基线，未单独研究共享 pilot 筛选",
            },
        ],
        "summary": "近邻工作覆盖多目标搜索与 harness 优化，但预算感知的共享 pilot 筛选缺少系统评估。",
    },
    "method": "Add a shared-subset screening gate with calibration checks; compare against full evaluation.",
    "baselines": ["full evaluation", "random subsampling", "single-objective greedy"],
    "datasets": ["four agent benchmarks", "predefined reproduction split"],
    "metrics": ["best harness score", "Pareto hypervolume", "evaluation token cost", "false-drop rate"],
    "experiments": ["pilot on 1 benchmark", "main: 4 benchmarks at matched budget", "ablation: subset size"],
    "expected_contribution": "Reproducible screening protocol and empirical analysis including failure modes.",
    "risks": ["pilot subset bias", "false drops on rare objectives", "benchmark overfitting"],
    "resources": {
        "compute": "record GPU/API cost before runs",
        "time": "2 weeks pilot + 4 weeks main",
        "dependencies": ["benchmark harness", "fixed seeds and config"],
    },
    "ethics": {
        "data_license_checked": True,
        "pii_handled": True,
        "no_fabrication": True,
        "disclosure_planned": True,
    },
    "approval": {
        "user_confirmed": True,
        "scope_explained": "Pilot and main experiments on public benchmarks; no external submission yet.",
        "value_explained": "Could reduce evaluation cost and clarify screening failure modes.",
    },
}

SAMPLE_PAPER = {
    "title": "Adaptive Evaluation Screening for Multi-Objective Agent RSI",
    "abstract": "We study budget-aware screening for multi-objective harness optimization and report benefits and failure modes on four benchmarks.",
    "venue": "arXiv cs.AI",
    "authors": ["Author A", "Author B"],
    "authors_confirmed": True,
    "arxiv_categories": ["cs.AI", "cs.LG"],
    "claims": [
        {
            "claim": "Screening reduces evaluation cost at matched budget.",
            "evidence": "Table 2 and Figure 3; scripts/eval_screening.py with fixed seeds",
            "checked": True,
        }
    ],
    "citations": [
        {
            "key": "liu2026navrsi",
            "url": "https://arxiv.org/abs/2612.25663",
            "verified": True,
            "bibtex_checked": True,
        },
        {
            "key": "related2026harness",
            "url": "https://arxiv.org/abs/2603.28052",
            "verified": True,
            "bibtex_checked": True,
        },
        {
            "key": "optimizer2025",
            "url": "https://arxiv.org/abs/2507.19457",
            "verified": True,
            "bibtex_checked": True,
        },
    ],
    "citations_verified": True,
    "reproducibility": {
        "seeds_disclosed": True,
        "data_availability": "Public benchmarks with license notes in Appendix A",
        "limitations": "Screening may fail on rare objectives; tested only on four benchmarks.",
    },
    "ethics": {
        "license_checked": True,
        "pii_removed": True,
        "ai_disclosure": True,
        "no_fabrication": True,
    },
    "submission": {
        "user_confirmed": True,
        "venue_rules_read": True,
        "author_consent": True,
    },
}


def main() -> int:
    checks: dict[str, bool] = {}

    errors, warnings = validate_with_warnings(copy.deepcopy(SAMPLE_PROPOSAL))
    checks["valid_proposal_passes_without_warnings"] = not errors and not warnings

    bad_approval = copy.deepcopy(SAMPLE_PROPOSAL)
    bad_approval["approval"]["user_confirmed"] = False
    checks["missing_user_approval_rejected"] = bool(validate_proposal(bad_approval))

    bad_mining = copy.deepcopy(SAMPLE_PROPOSAL)
    bad_mining["paper_mining"]["shortlisted_papers"] = []
    checks["missing_paper_mining_rejected"] = bool(validate_proposal(bad_mining))

    bad_novelty = copy.deepcopy(SAMPLE_PROPOSAL)
    bad_novelty["novelty_evidence"]["overlap_checked"] = False
    checks["unchecked_novelty_rejected"] = bool(validate_proposal(bad_novelty))

    bad_url = copy.deepcopy(SAMPLE_PROPOSAL)
    bad_url["novelty_evidence"]["related_papers"][0]["url"] = "arxiv:2612.25663"
    checks["invalid_related_paper_url_rejected"] = bool(validate_proposal(bad_url))

    bad_ethics = copy.deepcopy(SAMPLE_PROPOSAL)
    bad_ethics["ethics"]["no_fabrication"] = False
    checks["missing_no_fabrication_rejected"] = bool(validate_proposal(bad_ethics))

    thin_mining = copy.deepcopy(SAMPLE_PROPOSAL)
    thin_mining["paper_mining"]["shortlisted_papers"] = thin_mining["paper_mining"]["shortlisted_papers"][:1]
    thin_errors, thin_warnings = validate_with_warnings(thin_mining)
    checks["thin_mining_warns"] = not thin_errors and bool(thin_warnings)

    paper_errors, paper_warnings = validate_paper_with_warnings(copy.deepcopy(SAMPLE_PAPER))
    checks["valid_paper_checklist_passes_without_warnings"] = not paper_errors and not paper_warnings

    bad_citation = copy.deepcopy(SAMPLE_PAPER)
    bad_citation["citations"][0]["verified"] = False
    checks["unverified_citation_rejected"] = bool(validate_paper_checklist(bad_citation))

    bad_claims_verified = copy.deepcopy(SAMPLE_PAPER)
    bad_claims_verified["citations_verified"] = False
    checks["unchecked_citations_rejected"] = bool(validate_paper_checklist(bad_claims_verified))

    bad_claim = copy.deepcopy(SAMPLE_PAPER)
    bad_claim["claims"][0]["checked"] = False
    checks["unchecked_claim_rejected"] = bool(validate_paper_checklist(bad_claim))

    bad_submission = copy.deepcopy(SAMPLE_PAPER)
    bad_submission["submission"]["user_confirmed"] = False
    checks["unconfirmed_submission_rejected"] = bool(validate_paper_checklist(bad_submission))

    bad_category = copy.deepcopy(SAMPLE_PAPER)
    bad_category["arxiv_categories"] = ["not a category"]
    checks["invalid_arxiv_category_rejected"] = bool(validate_paper_checklist(bad_category))

    bad_authors = copy.deepcopy(SAMPLE_PAPER)
    bad_authors["authors_confirmed"] = False
    checks["unconfirmed_authors_rejected"] = bool(validate_paper_checklist(bad_authors))

    brief = render_brief(SAMPLE_PROPOSAL)
    checks["brief_sections"] = all(
        section in brief
        for section in (
            "## Question and hypothesis",
            "## Method and contribution",
            "## Paper mining",
            "## Novelty check",
            "## Experiment plan",
            "## Approval record",
        )
    )
    checks["brief_includes_novelty_url"] = "https://arxiv.org/abs/2612.25663" in brief

    verbose_proposal = copy.deepcopy(SAMPLE_PROPOSAL)
    verbose_proposal["method"] = "a" * 1000
    verbose_errors, verbose_warnings = validate_with_warnings(verbose_proposal)
    checks["verbose_method_warns"] = not verbose_errors and bool(verbose_warnings)

    unbounded_proposal = copy.deepcopy(SAMPLE_PROPOSAL)
    unbounded_proposal["method"] = "a" * 1700
    checks["unbounded_method_rejected"] = bool(validate_with_warnings(unbounded_proposal))

    structured_method = copy.deepcopy(SAMPLE_PROPOSAL)
    structured_method["method"] = ["Step one.", "Step two."]
    structured_errors, structured_warnings = validate_with_warnings(structured_method)
    structured_brief = render_brief(structured_method)
    checks["structured_method_accepted"] = not structured_errors and not structured_warnings
    checks["structured_method_renders_as_bullets"] = (
        "- Step one." in structured_brief and "- Step two." in structured_brief
    )

    checklist = render_checklist(SAMPLE_PAPER)
    checks["checklist_sections"] = all(
        section in checklist
        for section in (
            "## Claims and evidence",
            "## Citations",
            "## Reproducibility and limitations",
            "## Ethics",
            "## Submission gate",
        )
    )
    checks["checklist_marks_verified_citation"] = "- [x] `liu2026navrsi`" in checklist

    manifest = json.loads((SKILL_ROOT / "manifest.json").read_text(encoding="utf-8"))
    checks["manifest_valid"] = (
        manifest.get("name") == "paper-research"
        and manifest.get("kind") == "native"
        and manifest.get("domain") == "software"
        and manifest.get("check", {}).get("cmd") == "python3 scripts/self_check.py"
        and "python3" in manifest.get("requires", {}).get("tools", [])
    )
    skill_md = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
    checks["skill_frontmatter"] = (
        skill_md.startswith("---\nname: paper-research\n")
        and "description:" in skill_md.split("---", 2)[1]
        and ("approval" in skill_md.lower() or "确认" in skill_md)
    )
    checks["references_present"] = (SKILL_ROOT / "references" / "playbook.md").is_file()

    with tempfile.TemporaryDirectory() as tmp:
        proposal_path = Path(tmp) / "proposal.json"
        proposal_path.write_text(json.dumps(SAMPLE_PROPOSAL), encoding="utf-8")
        paper_path = Path(tmp) / "paper.json"
        paper_path.write_text(json.dumps(SAMPLE_PAPER), encoding="utf-8")
        script = Path(__file__).resolve().parent / "research.py"

        check_run = subprocess.run(
            [sys.executable, str(script), "check", "--file", str(proposal_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        brief_run = subprocess.run(
            [sys.executable, str(script), "brief", "--file", str(proposal_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        paper_check_run = subprocess.run(
            [sys.executable, str(script), "paper-check", "--file", str(paper_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        checklist_run = subprocess.run(
            [sys.executable, str(script), "checklist", "--file", str(paper_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        checks["cli_check_passes"] = check_run.returncode == 0 and json.loads(
            check_run.stdout
        )["passed"]
        checks["cli_brief_passes"] = (
            brief_run.returncode == 0 and "## Approval record" in brief_run.stdout
        )
        checks["cli_paper_check_passes"] = paper_check_run.returncode == 0 and json.loads(
            paper_check_run.stdout
        )["passed"]
        checks["cli_checklist_passes"] = (
            checklist_run.returncode == 0 and "## Submission gate" in checklist_run.stdout
        )

        bad_proposal_path = Path(tmp) / "bad_proposal.json"
        bad_proposal_path.write_text(json.dumps(bad_approval), encoding="utf-8")
        bad_run = subprocess.run(
            [sys.executable, str(script), "check", "--file", str(bad_proposal_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        checks["cli_rejects_bad_proposal"] = bad_run.returncode == 1 and not json.loads(
            bad_run.stdout
        )["passed"]

        bad_paper_path = Path(tmp) / "bad_paper.json"
        bad_paper_path.write_text(json.dumps(bad_citation), encoding="utf-8")
        bad_paper_run = subprocess.run(
            [sys.executable, str(script), "paper-check", "--file", str(bad_paper_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        checks["cli_rejects_bad_paper"] = (
            bad_paper_run.returncode == 1
            and not json.loads(bad_paper_run.stdout)["passed"]
        )

    passed = all(checks.values())
    print(json.dumps({"passed": passed, "checks": checks}, ensure_ascii=False))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
