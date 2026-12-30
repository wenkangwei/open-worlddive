#!/usr/bin/env python3
"""Validate parts-first character parts and build composite / contact sheet QA images.

Usage:
  python3 scripts/check_parts.py <project_dir> [--composite] [--sheet] [--strict] [--json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from scipy import ndimage


def analyze(path: Path) -> tuple[dict, list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    info: dict = {"file": str(path)}
    if not path.exists():
        return info, [f"missing file: {path}"], warnings
    try:
        im = Image.open(path)
    except Exception as exc:  # noqa: BLE001
        return info, [f"cannot open {path.name}: {exc}"], warnings
    info["mode"] = im.mode
    info["size"] = list(im.size)
    if im.mode != "RGBA":
        warnings.append(f"{path.name}: mode is {im.mode}, expected RGBA (transparent background required)")
    rgba = im.convert("RGBA")
    arr = np.array(rgba)
    alpha = arr[..., 3]
    opaque = alpha > 16
    info["opaque_px"] = int(opaque.sum())
    info["transparent_px"] = int((alpha <= 16).sum())
    if info["opaque_px"] == 0:
        errors.append(f"{path.name}: image is empty/fully transparent")
        return info, errors, warnings
    # corners should be transparent (margin requirement)
    corners = [int(alpha[0, 0]), int(alpha[0, -1]), int(alpha[-1, 0]), int(alpha[-1, -1])]
    info["corner_alpha"] = corners
    if max(corners) > 32:
        if info["transparent_px"] == 0:
            errors.append(f"{path.name}: opaque background (no transparent pixels; chroma-key it first)")
        else:
            warnings.append(f"{path.name}: corner alpha {corners} > 32; subject may touch edge (need margin)")
    ys, xs = np.where(opaque)
    info["bbox"] = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
    lab, n = ndimage.label(alpha > 64, np.ones((3, 3)))
    if n > 1:
        sizes = ndimage.sum(alpha > 64, lab, range(1, n + 1))
        sizes_sorted = sorted((int(s) for s in sizes), reverse=True)
        info["components"] = sizes_sorted[:8]
        minor = sum(sizes_sorted[1:])
        info["minor_components_px"] = int(minor)
        # isolated fragments are characteristic of bad cutting; fail if substantial
        if minor > max(64, int(0.03 * sizes_sorted[0])):
            warnings.append(f"{path.name}: {n} components, minor={minor}px (stray fragments?)")
    else:
        info["components"] = [int(opaque.sum())]
    return info, errors, warnings


def main() -> int:
    ap = argparse.ArgumentParser(description="Validate parts and optionally compose QA sheet/composite")
    ap.add_argument("project_dir")
    ap.add_argument("--manifest", default="")
    ap.add_argument("--composite", action="store_true", help="compose parts on canvas -> qa/composite.png")
    ap.add_argument("--sheet", action="store_true", help="build parts contact sheet -> qa/parts-sheet.png")
    ap.add_argument("--strict", action="store_true", help="treat warnings as failures")
    ap.add_argument("--json", action="store_true", help="print JSON report")
    args = ap.parse_args()

    proj = Path(args.project_dir).expanduser().resolve()
    mpath = Path(args.manifest) if args.manifest else proj / "character.json"
    if not mpath.exists():
        print(f"error: manifest not found: {mpath}", file=sys.stderr)
        return 2
    man = json.loads(mpath.read_text(encoding="utf-8"))
    base = proj
    parts = man.get("parts", [])
    if not parts:
        print("error: character.json has no parts", file=sys.stderr)
        return 2

    errors: list[str] = []
    warnings: list[str] = []
    report_parts = []
    loaded: list[tuple[dict, Image.Image]] = []
    for p in parts:
        rel = p.get("file") or f"parts/{p['id']}.png"
        path = base / rel
        info, e, w = analyze(path)
        info.update({"id": p.get("id"), "layer": p.get("layer"), "step": "part"})
        errors.extend(e)
        warnings.extend(w)
        report_parts.append(info)
        if not e and path.exists():
            loaded.append((p, Image.open(path).convert("RGBA")))

    composite_rel = None
    sheet_rel = None
    if args.composite:
        cw = int(man.get("canvas", {}).get("w", 1024))
        ch = int(man.get("canvas", {}).get("h", 1024))
        canvas = np.zeros((ch, cw, 4), np.float32)
        placed = 0
        for p, im in loaded:
            x = int(p.get("x", 0)); y = int(p.get("y", 0))
            w, h = im.size
            # clip to canvas
            x0, y0 = max(0, x), max(0, y)
            x1, y1 = min(cw, x + w), min(ch, y + h)
            if x1 <= x0 or y1 <= y0:
                warnings.append(f"part {p.get('id')} lies outside canvas at ({x},{y})")
                continue
            src = np.array(im.crop((x0 - x, y0 - y, x1 - x, y1 - y))).astype(np.float32)
            a = src[..., 3:4] / 255.0
            dst = canvas[y0:y1, x0:x1]
            dst[..., :3] = src[..., :3] * a + dst[..., :3] * (1 - a)
            dst[..., 3:4] = a * 255.0 + dst[..., 3:4] * (1 - a)
            placed += 1
        out = Image.fromarray(np.clip(canvas, 0, 255).astype(np.uint8), "RGBA")
        qa = base / "qa"; qa.mkdir(parents=True, exist_ok=True)
        comp_path = qa / "composite.png"
        out.save(comp_path)
        composite_rel = str(comp_path.relative_to(base))
        opaque = int((np.array(out)[..., 3] > 16).sum())
        if placed == 0 or opaque == 0:
            errors.append("composite is empty (no parts placed)")
        report_parts.append({"step": "composite", "file": composite_rel, "placed_parts": placed, "opaque_px": opaque})

    if args.sheet:
        qa = base / "qa"; qa.mkdir(parents=True, exist_ok=True)
        cell_w, cell_h = 180, 220
        cols = min(5, max(1, len(loaded)))
        rows = (len(loaded) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * cell_w, rows * cell_h), (26, 30, 42))
        dr = ImageDraw.Draw(sheet)
        for i, (p, im) in enumerate(loaded):
            th = im.copy(); th.thumbnail((cell_w - 16, cell_h - 40))
            x = (i % cols) * cell_w + (cell_w - th.width) // 2
            y = (i // cols) * cell_h + 8 + (cell_h - 40 - th.height) // 2
            sheet.paste(th, (x, y), th)
            label = f"{p.get('id', '?')}  {im.width}x{im.height}"
            dr.text(((i % cols) * cell_w + 6, (i // cols) * cell_h + cell_h - 22), label, fill=(230, 235, 255))
        sheet_path = qa / "parts-sheet.png"
        sheet.save(sheet_path)
        sheet_rel = str(sheet_path.relative_to(base))
        report_parts.append({"step": "sheet", "file": sheet_rel, "parts": len(loaded)})

    failed = bool(errors) or (args.strict and bool(warnings))
    result = {
        "ok": not failed,
        "project": str(proj),
        "parts_count": len(parts),
        "errors": errors,
        "warnings": warnings,
        "composite": composite_rel,
        "sheet": sheet_rel,
        "parts": report_parts,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for item in report_parts:
            if item.get("step") in ("composite", "sheet"):
                print(f"INFO {item['step']}: {item['file']}")
        print(f"parts={len(parts)} errors={len(errors)} warnings={len(warnings)} ok={result['ok']}")
        for e in errors:
            print("ERROR", e)
        for w in warnings:
            print("WARN ", w)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
