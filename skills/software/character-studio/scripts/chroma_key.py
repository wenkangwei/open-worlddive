#!/usr/bin/env python3
"""Remove a flat chroma-key background (e.g. #00ff00) from a generated part image.

Usage:
  python3 scripts/chroma_key.py raw.png parts/hair.png --key "#00ff00" --tolerance 42 --soft-matte --despill --crop
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from PIL import Image


def parse_color(text: str) -> np.ndarray:
    s = text.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        raise ValueError("key color must be #RRGGBB")
    return np.array([int(s[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float32)


def main() -> int:
    ap = argparse.ArgumentParser(description="Chroma-key background removal for character parts")
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--key", default="#00ff00")
    ap.add_argument("--tolerance", type=float, default=42.0, help="per-channel-ish distance tolerance")
    ap.add_argument("--soft-matte", action="store_true", help="smooth alpha ramp at edges")
    ap.add_argument("--despill", action="store_true", help="suppress key-colour fringes on subject")
    ap.add_argument("--crop", action="store_true", help="crop to non-transparent bbox with 4px pad")
    ap.add_argument("--pad", type=int, default=4)
    args = ap.parse_args()

    src = Image.open(args.input).convert("RGBA")
    arr = np.array(src).astype(np.float32)
    rgb = arr[..., :3]
    orig_a = arr[..., 3]
    key = parse_color(args.key)
    # Euclidean distance from key colour
    dist = np.sqrt(((rgb - key[None, None, :]) ** 2).sum(axis=2))
    tol = max(1.0, args.tolerance)
    if args.soft_matte:
        lo, hi = tol * 0.45, tol * 1.35
        a = np.clip((dist - lo) / max(1e-6, hi - lo), 0.0, 1.0)
    else:
        a = (dist > tol).astype(np.float32)
    a = np.minimum(a, orig_a / 255.0)
    out_rgb = rgb.copy()
    if args.despill:
        # clamp the key-dominant channel to the max of the other two + small margin
        dom = int(np.argmax(key))
        others = [i for i in range(3) if i != dom]
        cap = np.maximum(out_rgb[..., others[0]], out_rgb[..., others[1]]) + 12.0
        fringe = (out_rgb[..., dom] > cap) & (a < 0.98)
        out_rgb[..., dom] = np.where(fringe, cap, out_rgb[..., dom])
    out = np.dstack([np.clip(out_rgb, 0, 255), np.clip(a * 255.0, 0, 255)]).astype(np.uint8)
    im = Image.fromarray(out, "RGBA")
    if args.crop:
        mask = out[..., 3] > 8
        if mask.any():
            ys, xs = np.where(mask)
            p = max(0, args.pad)
            x0, y0 = max(0, int(xs.min()) - p), max(0, int(ys.min()) - p)
            x1, y1 = min(im.width, int(xs.max()) + 1 + p), min(im.height, int(ys.max()) + 1 + p)
            im = im.crop((x0, y0, x1, y1))
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    im.save(out_path)
    a_nonzero = int((np.array(im)[..., 3] > 8).sum())
    print(f"saved {out_path} ({im.width}x{im.height}) opaque_px={a_nonzero} transparent_pct={100.0 * (1 - a_nonzero / max(1, im.width * im.height)):.1f}%")
    if a_nonzero == 0:
        print("error: result is fully transparent (check --key / --tolerance)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
