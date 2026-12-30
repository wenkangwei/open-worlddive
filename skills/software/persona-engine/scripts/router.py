#!/usr/bin/env python3
"""Deterministic scene router — keyword scoring per scene, then render.

Pure standard library. Importable:

    from router import classify
    result = classify("帮我看看这个报错", profile)

Usage:
  python3 scripts/router.py --text "帮我看看这段 Python 报错"
  python3 scripts/router.py --text "..." --format prompt    # 直接输出 system prompt
  python3 scripts/router.py --text "..." --format json      # 分类+档位+prompt
  python3 scripts/router.py --text "..." --scene work       # 强制场景
  echo "..." | python3 scripts/router.py --stdin
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from render import load_pack, render_prompt  # noqa: E402

PRIORITY = ["comfort", "work", "news", "chat"]


def classify(text: str, profile: dict) -> dict:
    text_l = text.lower()
    scores: dict[str, int] = {}
    matched: dict[str, list[str]] = {}
    for scene, meta in profile["scenes"].items():
        keywords = list(meta.get("keywords", [])) + list(meta.get("signals", []))
        hits = sorted({kw for kw in keywords if kw.lower() in text_l})
        scores[scene] = len(hits)
        matched[scene] = hits

    best = max(scores.values(), default=0)
    if best == 0:
        scene = profile.get("default", {}).get("scene", "chat")
        confidence = 0.0
    else:
        candidates = [s for s in PRIORITY if scores.get(s) == best]
        scene = candidates[0] if candidates else max(scores, key=scores.get)
        confidence = round(best / (sum(scores.values()) or 1), 2)
    return {"scene": scene, "scores": scores, "matched": matched, "confidence": confidence}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--text", default="")
    ap.add_argument("--stdin", action="store_true", help="read the text from stdin")
    ap.add_argument("--pack", default="niji")
    ap.add_argument("--scene", default="", help="force a scene instead of routing")
    ap.add_argument("--set", dest="overrides", action="append", default=[])
    ap.add_argument("--no-memory", action="store_true")
    ap.add_argument("--format", choices=["json", "prompt", "scene"], default="json")
    args = ap.parse_args()

    text = sys.stdin.read() if args.stdin else args.text
    if not text.strip():
        print("error: empty text (use --text or --stdin)", file=sys.stderr)
        return 2

    try:
        pack = load_pack(args.pack)
        profile = pack["profile"]
        result = classify(text, profile)
        scene = args.scene or result["scene"]
        overrides = {}
        for pair in args.overrides:
            key, raw = pair.split("=", 1)
            overrides[key.strip()] = int(raw)
        prompt = render_prompt(pack, scene=scene, overrides=overrides,
                               include_memory=not args.no_memory)
    except (FileNotFoundError, KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.format == "scene":
        print(scene)
        return 0
    if args.format == "prompt":
        print(prompt)
        return 0

    sliders = dict(profile["scenes"][scene]["sliders"])
    sliders.update(overrides)
    print(json.dumps({"text": text.strip(), "scene": scene, "forced": bool(args.scene),
                      "confidence": result["confidence"], "scores": result["scores"],
                      "matched": result["matched"], "sliders": sliders,
                      "system_prompt": prompt}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
