#!/usr/bin/env python3
"""Self-test for bridge.py canonical knowledge API (/v1/knowledge/*)."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bridge  # noqa: E402


def main() -> int:
    checks = []

    def expect(name: str, cond: bool, detail: str = "") -> None:
        checks.append((name, bool(cond), detail))
        print(("PASS " if cond else "FAIL ") + name + (f" ({detail})" if detail else ""))

    res = bridge.knowledge_list(limit=500)
    items = res.get("items") or []
    expect("list returns items", len(items) > 0, f"total={res.get('total')}")
    expect("list excludes inbox", all(not str(it.get("id", "")).startswith("knowledge/inbox/") for it in items))
    expect("list includes curated categories", "调研笔记" in res.get("categories", {}), str(res.get("categories")))
    expect("deep video ops note listed", any(
        it.get("id") == "knowledge/blogger/research/video-channel-ops-deep-2026-12-23.md" for it in items))

    detail = bridge.knowledge_item("knowledge/blogger/research/video-channel-ops-deep-2026-12-23.md")
    expect("detail resolves", detail is not None)
    if detail:
        expect("detail strips frontmatter", not str(detail.get("body", "")).lstrip().startswith("---"))
        expect("detail has title/tags/body", bool(detail.get("title")) and len(detail.get("body", "")) > 1000,
               f"chars={len(detail.get('body', ''))}")

    sr = bridge.knowledge_list(q="视频号")
    expect("search hits video ops notes", sr.get("total", 0) >= 2, f"total={sr.get('total')}")
    cr = bridge.knowledge_list(category="难点案例")
    expect("category filter works", cr.get("total", 0) >= 1 and all(
        it.get("category") == "难点案例" for it in cr.get("items", [])), f"total={cr.get('total')}")

    bad_paths = [
        "knowledge/inbox/raw/x.md",
        "knowledge/../.agent/secrets/x.md",
        "../README.md",
        "/etc/passwd",
        "knowledge/persona/assets/avatar-v1.png",
        ".agent/README.md",
    ]
    expect("item path allowlist rejects bad paths", all(bridge.knowledge_item(b) is None for b in bad_paths))
    expect("resolve rejects bad paths", all(bridge._knowledge_resolve(b) is None for b in bad_paths))
    expect("asset rejects inbox path", bridge.knowledge_asset("knowledge/inbox/raw/assets/x.png") is None)
    expect("asset rejects traversal", bridge.knowledge_asset("knowledge/../.agent/x.png") is None)

    failed = [c for c in checks if not c[1]]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
