#!/usr/bin/env python3
"""Render a persona pack into an injectable system prompt.

Pure standard library. Can be used as a CLI or imported:

    from render import load_pack, render_prompt
    pack = load_pack("niji")
    prompt = render_prompt(pack, scene="work", overrides={"formality": 8})

Layers: core.md (identity/values) + expression.md (tone/rules) +
memory.md (shared facts, optional) + scene block (slider preset + behavior).

Usage:
  python3 scripts/render.py [--pack niji] [--scene work] [--set structure=9]
                            [--no-memory] [--format md|json] [--out FILE]
  python3 scripts/render.py --list
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent.parent
PACKS_DIR = SKILL_DIR / "packs"


def load_pack(name: str = "niji") -> dict[str, Any]:
    pack_dir = PACKS_DIR / name
    if not pack_dir.is_dir():
        raise FileNotFoundError(f"pack not found: {pack_dir}")
    profile = json.loads((pack_dir / "profile.json").read_text(encoding="utf-8"))
    layers = {}
    for key, filename in (("core", "core.md"), ("expression", "expression.md"),
                          ("policy", "policy.md"), ("memory", "memory.md")):
        path = pack_dir / filename
        layers[key] = path.read_text(encoding="utf-8") if path.exists() else ""
    return {"name": name, "dir": pack_dir, "profile": profile, "layers": layers}


def _anchor_text(anchors: dict[str, str], value: int) -> str:
    keys = sorted(int(k) for k in anchors)
    if value in keys:
        return anchors[str(value)]
    lower = max(k for k in keys if k < value)
    upper = min(k for k in keys if k > value)
    return (f"介于「{anchors[str(lower)]}」与「{anchors[str(upper)]}」之间")


def _scene_sliders(profile: dict[str, Any], scene: str) -> dict[str, int]:
    scenes = profile["scenes"]
    if scene not in scenes:
        raise KeyError(f"unknown scene: {scene} (available: {', '.join(scenes)})")
    return dict(scenes[scene]["sliders"])


def render_prompt(pack: dict[str, Any], scene: str | None = None,
                  overrides: dict[str, int] | None = None,
                  include_memory: bool = True) -> str:
    profile = pack["profile"]
    scene = scene or profile["default"]["scene"]
    scenes = profile["scenes"]
    if scene not in scenes:
        raise KeyError(f"unknown scene: {scene} (available: {', '.join(scenes)})")

    sliders = _scene_sliders(profile, scene)
    for axis, value in (overrides or {}).items():
        if axis not in profile["axes"]:
            raise KeyError(f"unknown slider: {axis} (available: {', '.join(profile['axes'])})")
        lo, hi = profile["axes"][axis]["range"]
        if not (lo <= value <= hi):
            raise ValueError(f"slider {axis}={value} out of range [{lo}, {hi}]")
        sliders[axis] = value

    parts = [f"# 人格设定：{profile.get('name', pack['name'])}（pack: {pack['name']} v{profile.get('version', '?')}）",
             "以下人格设定由 persona-engine 渲染；滑杆与场景可按轮切换。",
             pack["layers"]["core"].strip(),
             pack["layers"]["expression"].strip()]
    if pack["layers"].get("policy", "").strip():
        parts.append(pack["layers"]["policy"].strip())
    if include_memory and pack["layers"]["memory"].strip():
        parts.append("# 共享记忆\n" + pack["layers"]["memory"].strip())

    scene_meta = scenes[scene]
    slider_lines = []
    for axis, value in sliders.items():
        meta = profile["axes"][axis]
        slider_lines.append(f"- {meta['name']} = {value}/{meta['range'][1]}：{_anchor_text(meta['anchors'], value)}")
    scene_block = [f"## 当前场景：{scene_meta['name']}（S={sliders.get('structure')} "
                   f"E={sliders.get('empathy')} F={sliders.get('formality')}）",
                   *slider_lines,
                   f"行为要求：{scene_meta['behavior']}"]
    rules = profile.get("hard_rules") or []
    if rules:
        scene_block.append("硬规则：")
        scene_block.extend(f"- {rule}" for rule in rules)
    parts.append("\n".join(scene_block))

    return "\n\n".join(p for p in parts if p)


def _parse_overrides(pairs: list[str]) -> dict[str, int]:
    overrides: dict[str, int] = {}
    for pair in pairs:
        if "=" not in pair:
            raise ValueError(f"--set expects key=value, got: {pair}")
        key, raw = pair.split("=", 1)
        overrides[key.strip()] = int(raw)
    return overrides


def _list(pack: dict[str, Any], pack_name: str, as_json: bool) -> str:
    profile = pack["profile"]
    data = {
        "packs": sorted(p.name for p in PACKS_DIR.iterdir() if p.is_dir()),
        "current_pack": pack_name,
        "axes": {k: {"name": v["name"], "range": v["range"]} for k, v in profile["axes"].items()},
        "scenes": {k: {"name": v["name"], "sliders": v["sliders"], "signals": v["signals"]}
                   for k, v in profile["scenes"].items()},
        "default": profile["default"],
    }
    if as_json:
        return json.dumps(data, ensure_ascii=False, indent=2)
    lines = [f"packs: {', '.join(data['packs'])}", f"default scene: {profile['default']['scene']}",
             "scenes:"]
    for key, meta in profile["scenes"].items():
        s = meta["sliders"]
        lines.append(f"  {key:8s} {meta['name']}  S={s['structure']} E={s['empathy']} F={s['formality']}")
    lines.append("axes: " + ", ".join(f"{k}({v['range'][0]}–{v['range'][1]})" for k, v in profile["axes"].items()))
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", default="niji")
    ap.add_argument("--scene", default=None)
    ap.add_argument("--set", dest="overrides", action="append", default=[],
                    help="override a slider, e.g. --set structure=10 (repeatable)")
    ap.add_argument("--no-memory", action="store_true", help="omit the shared-memory layer")
    ap.add_argument("--format", choices=["md", "json"], default="md")
    ap.add_argument("--out", default="", help="write output to a file instead of stdout")
    ap.add_argument("--list", action="store_true", help="list packs/scenes/axes")
    args = ap.parse_args()

    try:
        pack = load_pack(args.pack)
        if args.list:
            output = _list(pack, args.pack, args.format == "json")
        else:
            overrides = _parse_overrides(args.overrides)
            prompt = render_prompt(pack, scene=args.scene, overrides=overrides,
                                   include_memory=not args.no_memory)
            if args.format == "json":
                scene = args.scene or pack["profile"]["default"]["scene"]
                sliders = dict(pack["profile"]["scenes"][scene]["sliders"])
                sliders.update(overrides)
                output = json.dumps({"pack": args.pack, "name": pack["profile"].get("name"),
                                     "version": pack["profile"].get("version"),
                                     "scene": scene, "sliders": sliders,
                                     "system_prompt": prompt}, ensure_ascii=False, indent=2)
            else:
                output = prompt
    except (FileNotFoundError, KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.out:
        Path(args.out).write_text(output + "\n", encoding="utf-8")
        print(str(Path(args.out)))
    else:
        print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
