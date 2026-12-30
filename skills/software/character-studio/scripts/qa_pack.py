#!/usr/bin/env python3
"""QA checks for character-studio outputs: Live2D model package, emoji pack, Q puppet manifest.

Usage:
  python3 scripts/qa_pack.py --live2d exports/live2d/niji.model3.json
  python3 scripts/qa_pack.py --emoji exports/emoji-pack
  python3 scripts/qa_pack.py --puppet exports/q-puppet/avatar-q.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image


def check_live2d(model3: Path) -> tuple[list[str], list[str], dict]:
    errors: list[str] = []
    warnings: list[str] = []
    info: dict = {"model3": str(model3)}
    if not model3.exists():
        return [f"missing model3: {model3}"], warnings, info
    try:
        man = json.loads(model3.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return [f"invalid model3 json: {exc}"], warnings, info
    base = model3.parent
    refs = man.get("FileReferences", {})
    info["version"] = man.get("Version")
    moc = refs.get("Moc")
    if moc:
        p = base / moc
        if not p.exists():
            errors.append(f"missing Moc: {moc}")
        else:
            head = p.read_bytes()[:8]
            if not head.startswith(b"MOC3"):
                errors.append(f"Moc file is not a MOC3 binary: {moc}")
            info["moc"] = moc
    else:
        errors.append("FileReferences.Moc missing")
    textures = refs.get("Textures", [])
    if not textures:
        errors.append("no Textures referenced")
    for t in textures:
        if not (base / t).exists():
            errors.append(f"missing texture: {t}")
    info["textures"] = len(textures)
    for key in ("Physics", "Pose", "DisplayInfo", "UserData"):
        if refs.get(key) and not (base / refs[key]).exists():
            errors.append(f"missing {key}: {refs[key]}")
    exprs = refs.get("Expressions", [])
    for e in exprs:
        f = e.get("File") if isinstance(e, dict) else None
        if f and not (base / f).exists():
            errors.append(f"missing expression file: {f}")
    info["expressions"] = len(exprs)
    if len(exprs) < 3:
        warnings.append(f"only {len(exprs)} expressions found (expected several moods)")
    motions = refs.get("Motions", {}) or {}
    motion_count = 0
    for group, items in motions.items():
        for it in items or []:
            f = it.get("File") if isinstance(it, dict) else None
            if f:
                motion_count += 1
                if not (base / f).exists():
                    errors.append(f"missing motion file ({group}): {f}")
    info["motions"] = motion_count
    if motion_count == 0:
        warnings.append("no motions referenced")
    return errors, warnings, info


def check_emoji(pack: Path) -> tuple[list[str], list[str], dict]:
    errors: list[str] = []
    warnings: list[str] = []
    info: dict = {"pack": str(pack)}
    mf = pack / "manifest.json"
    if not mf.exists():
        return [f"missing manifest: {mf}"], warnings, info
    man = json.loads(mf.read_text(encoding="utf-8"))
    sizes = [str(s) for s in man.get("sizes", [])]
    if not sizes:
        errors.append("manifest sizes is empty")
    state_files = man.get("state_files")
    states = man.get("states", {})
    if not states:
        errors.append("manifest states is empty")
    checked = 0
    for sid, entry in states.items():
        # legacy manifest (states -> single path) or new state_files
        files = {}
        if isinstance(state_files, dict) and sid in state_files:
            files = state_files[sid]
        elif isinstance(entry, str):
            files = {str(man.get("canvas", "512")): entry}
        if not files:
            errors.append(f"state {sid}: no files listed")
            continue
        for size_s, rel in files.items():
            p = pack / rel
            if not p.exists():
                errors.append(f"state {sid} size {size_s}: missing {rel}")
                continue
            try:
                im = Image.open(p)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"state {sid}: cannot open {rel}: {exc}")
                continue
            want = int(size_s)
            if im.size != (want, want):
                errors.append(f"state {sid}: {rel} is {im.size}, expected {(want, want)}")
            rgba = im.convert("RGBA")
            alpha = rgba.getchannel("A")
            lo, _hi = alpha.getextrema()
            if lo > 32:
                warnings.append(f"state {sid}: {rel} has no transparent pixels (opaque background?)")
            if man.get("webp_files") and sid in man["webp_files"]:
                wrel = man["webp_files"][sid].get(size_s)
                if wrel and not (pack / wrel).exists():
                    errors.append(f"state {sid} size {size_s}: missing webp {wrel}")
            checked += 1
    info["states"] = len(states)
    info["files_checked"] = checked
    if not (pack / "contact-sheet.png").exists():
        warnings.append("contact-sheet.png missing")
    return errors, warnings, info


def check_puppet(manifest_path: Path) -> tuple[list[str], list[str], dict]:
    errors: list[str] = []
    warnings: list[str] = []
    info: dict = {"manifest": str(manifest_path)}
    if not manifest_path.exists():
        return [f"missing puppet manifest: {manifest_path}"], warnings, info
    man = json.loads(manifest_path.read_text(encoding="utf-8"))
    base = manifest_path.parent
    cell = man.get("cell", {})
    cw, ch = int(cell.get("w", 0)), int(cell.get("h", 0))
    if cw <= 0 or ch <= 0:
        errors.append("cell.w/h must be positive")
    parts = man.get("parts", {})
    if not parts:
        errors.append("no parts listed")
    for name, p in parts.items():
        rel = p.get("file") if isinstance(p, dict) else None
        if not rel:
            errors.append(f"part {name}: no file")
            continue
        fp = base / rel
        if not fp.exists():
            errors.append(f"part {name}: missing {rel}")
            continue
        im = Image.open(fp).convert("RGBA")
        x, y = int(p.get("x", 0)), int(p.get("y", 0))
        if cw and ch and (x < 0 or y < 0 or x + im.width > cw + 2 or y + im.height > ch + 2):
            warnings.append(f"part {name}: bbox ({x},{y},{x + im.width},{y + im.height}) exceeds cell {cw}x{ch}")
    eyes = man.get("eyes", {})
    for name, rel in eyes.items():
        if not (base / rel).exists():
            errors.append(f"eye layer {name}: missing {rel}")
    info["parts"] = len(parts)
    info["eyes"] = len(eyes)
    if "pivots" not in man:
        warnings.append("pivots missing in puppet manifest")
    return errors, warnings, info


def main() -> int:
    ap = argparse.ArgumentParser(description="QA character-studio packs")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--live2d", help="path to <slug>.model3.json")
    g.add_argument("--emoji", help="emoji pack directory")
    g.add_argument("--puppet", help="path to avatar-q.json")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.live2d:
        errors, warnings, info = check_live2d(Path(args.live2d))
        mode = "live2d"
    elif args.emoji:
        errors, warnings, info = check_emoji(Path(args.emoji))
        mode = "emoji"
    else:
        errors, warnings, info = check_puppet(Path(args.puppet))
        mode = "puppet"
    ok = not errors and not (args.strict and warnings)
    result = {"ok": ok, "mode": mode, "info": info, "errors": errors, "warnings": warnings}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"qa {mode}: ok={ok} errors={len(errors)} warnings={len(warnings)} info={info}")
        for e in errors:
            print("ERROR", e)
        for w in warnings:
            print("WARN ", w)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
