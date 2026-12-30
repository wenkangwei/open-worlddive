#!/usr/bin/env python3
"""Self check: generate org + character, validate bundle, assert P0/P2 invariants."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from forge import (CONSTITUTION, apply_atmosphere, character_card_svg,  # noqa: E402
                   company_map_svg, generate_character, generate_event, generate_item,
                   generate_org, generate_story, image_prompts, org_chart_svg,
                   validate_bundle, validate_entity)


def main() -> int:
    org = generate_org(seed=7)
    char = generate_character(org=org, seed=7)
    studio = generate_org(name="霓霓工作室（内部）", template="studio", seed=7)
    item = generate_item(org=studio, seed=7)
    event = generate_event(org=studio, seed=7)
    atmosphere = apply_atmosphere(studio, event)
    studio_char = generate_character(org=studio, seed=7)
    work_story = generate_story(studio, studio_char, event, line="work", seed=7)
    gd_story = generate_story(studio, studio_char, line="guangdong", seed=7, sources=[
        {"title": "来源A", "url": "https://example.com/a"},
        {"title": "来源B", "url": "https://example.com/b"},
        {"title": "来源C", "url": "https://example.com/c"},
    ])
    story_errors = validate_bundle([studio, studio_char, event, work_story, gd_story])
    errors = validate_bundle([org, char])
    obedience = char.get("autonomy", {}).get("obedience")
    checks = {
        "constitution_exists": CONSTITUTION.exists(),
        "org_valid": not validate_entity(org),
        "character_valid": not validate_entity(char),
        "bundle_valid": not errors,
        "character_not_fully_obedient": isinstance(obedience, (int, float)) and obedience < 1.0,
        "character_has_conflict_policy": bool(char.get("conflict_policy")),
        "character_no_ai_self_report": any("不自报" in item for item in char.get("invariants", [])),
        "org_has_sops_with_skills": any(
            node.get("skill")
            for line in org.get("business_lines", [])
            for sop in line.get("sops", [])
            for node in sop.get("nodes", [])
        ),
        "provenance_present": bool(org.get("provenance", {}).get("source")
                                   and char.get("provenance", {}).get("source")),
        "studio_valid": not validate_entity(studio),
        "assets_svg": ("<svg" in character_card_svg(char)
                       and "<svg" in org_chart_svg(studio)
                       and "<svg" in company_map_svg(studio, "pixel")
                       and image_prompts(char).get("prompt", "").startswith("赛璐璐")),
        "item_valid": not validate_entity(item),
        "event_valid": not validate_entity(event),
        "atmosphere_clamped": all(0.0 <= v <= 1.0 for v in atmosphere["after"].values()),
        "story_valid": not story_errors and not validate_entity(work_story)
                       and not validate_entity(gd_story),
        "guangdong_no_experience": not any(
            "我去了" in act.get("narration", "") or "我吃了" in act.get("narration", "")
            for act in gd_story.get("acts", [])),
        "story_checklist": any("不自报" in item for item in work_story.get("checklist", [])),
    }
    passed = all(checks.values())
    print(json.dumps({"passed": passed, "checks": checks, "errors": errors},
                     ensure_ascii=False))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
