#!/usr/bin/env python3
"""Build a layered PSD from parts-first character parts + character.json.

Requires psd_tools (pip install psd-tools). Layers are appended bottom -> top in the
order listed in character.json.parts. Each part is placed at parts[].x/y on canvas.

Usage:
  python3 scripts/build_psd.py <project_dir> --out exports/layered.psd --preview qa/psd-preview.png
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image


def main() -> int:
    ap = argparse.ArgumentParser(description="Build layered PSD from parts-first character")
    ap.add_argument("project_dir")
    ap.add_argument("--manifest", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--preview", default="")
    args = ap.parse_args()

    try:
        from psd_tools import PSDImage
        from psd_tools.api.layers import PixelLayer
    except Exception as exc:  # noqa: BLE001
        print("error: psd_tools is required for build_psd.py (pip install psd-tools):", exc, file=sys.stderr)
        return 2

    proj = Path(args.project_dir).expanduser().resolve()
    mpath = Path(args.manifest) if args.manifest else proj / "character.json"
    man = json.loads(mpath.read_text(encoding="utf-8"))
    W = int(man.get("canvas", {}).get("w", 1024))
    H = int(man.get("canvas", {}).get("h", 1024))
    out_path = Path(args.out) if args.out else proj / "exports" / "layered.psd"
    if not out_path.is_absolute():
        out_path = proj / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    preview_path = Path(args.preview) if args.preview else proj / "qa" / "psd-preview.png"
    if not preview_path.is_absolute():
        preview_path = proj / preview_path

    psd = PSDImage.new("RGBA", (W, H), color=(0, 0, 0, 0))
    comp = np.zeros((H, W, 4), np.float32)
    records = []
    for p in man.get("parts", []):
        rel = p.get("file") or f"parts/{p['id']}.png"
        path = proj / rel
        if not path.exists():
            print(f"warning: missing part file, skipped: {path}", file=sys.stderr)
            continue
        im = Image.open(path).convert("RGBA")
        x, y = int(p.get("x", 0)), int(p.get("y", 0))
        layer = np.zeros((H, W, 4), np.uint8)
        # clip paste into canvas
        sx0 = max(0, -x); sy0 = max(0, -y)
        dx0 = max(0, x); dy0 = max(0, y)
        cw = min(im.width - sx0, W - dx0)
        ch = min(im.height - sy0, H - dy0)
        if cw > 0 and ch > 0:
            crop = np.array(im.crop((sx0, sy0, sx0 + cw, sy0 + ch)))
            layer[dy0:dy0 + ch, dx0:dx0 + cw] = crop
        name = p.get("layer") or p.get("id") or path.stem
        psd.append(PixelLayer.frompil(Image.fromarray(layer, "RGBA"), psd, name=name))
        a = layer[..., 3:4].astype(np.float32) / 255.0
        comp[..., :3] = layer[..., :3] * a + comp[..., :3] * (1 - a)
        comp[..., 3:4] = a * 255.0 + comp[..., 3:4] * (1 - a)
        ys, xs = np.where(layer[..., 3] > 0)
        bbox = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1] if len(xs) else None
        records.append((name, int((layer[..., 3] > 0).sum()), bbox))

    psd.save(out_path)
    preview_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.clip(comp, 0, 255).astype(np.uint8), "RGBA").save(preview_path)
    print(f"saved PSD: {out_path}  layers={len(records)}  canvas={W}x{H}")
    print(f"preview: {preview_path}")
    for name, area, bbox in records:
        print(f"  layer {name:16s} area={area:8d} bbox={bbox}")
    if any(area == 0 for _, area, _ in records):
        print("warning: some layers are empty; check parts files & x/y", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
