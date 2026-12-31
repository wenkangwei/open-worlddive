#!/usr/bin/env python3
"""Generate original cast art for the four companion characters (yuzu/aoi/mio/rei).

Artwork is generated from code (SVG paths → layered transparent PNGs → layered PSD)
so the project owns it outright and it can be redistributed with the project.

Layers (bottom → top, PSD2Live auto-rig compatible naming, same as niji):
  topwear, neck, face, eyewhite-r, irides-r, eyelash-r,
  eyewhite-l, irides-l, eyelash-l, mouth, front hair, headwear

Usage:
  python3 make_cast_art.py --out .agent/data/media/characters/cast [--only yuzu]
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer

W, H = 1024, 1536
LAYER_ORDER = [
    "topwear", "neck", "face",
    "eyewhite-r", "irides-r", "eyelash-r",
    "eyewhite-l", "irides-l", "eyelash-l",
    "mouth", "front hair", "headwear",
]


def _rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _hex(r, g, b) -> str:
    return "#%02x%02x%02x" % (max(0, min(255, round(r))), max(0, min(255, round(g))), max(0, min(255, round(b))))


def shade(color: str, f: float) -> str:
    """f<0 darken towards black, f>0 lighten towards white."""
    r, g, b = _rgb(color)
    t = 0 if f < 0 else 255
    k = abs(f)
    return _hex(r + (t - r) * k, g + (t - g) * k, b + (t - b) * k)


def mix(a: str, b: str, k: float) -> str:
    ar, ag, ab = _rgb(a)
    br, bg, bb = _rgb(b)
    return _hex(ar + (br - ar) * k, ag + (bg - ag) * k, ab + (bb - ab) * k)


# ---------------------------------------------------------------- character specs
COMMON = {
    "skin": "#ffe8dc",
    "skin_shade": "#f2c6b4",
    "outline": "#3a2f3f",
}

CAST = {
    "yuzu": {
        "name": "小柚", "pal": {
            "hair": "#f2d7b6", "hair_shade": "#d7b088", "hair_light": "#fff1da",
            "eyes": "#9bbf8a", "eyes_light": "#cfe8c2", "eyes_dark": "#5b7f4e",
            "outfit": "#fff6e5", "outfit_shade": "#ead8bc", "accent": "#ffd166",
            "accent_dark": "#d9a53a", "blush": "#ff9d94", "lip": "#a8505c",
            "outline": "#6b5140", "hair_outline": "#7a5c45",
        },
        "hair_style": "yuzu", "eye": {"rx": 47, "ry": 52, "iris": 31, "cy": 462, "lift": 26},
        "mouth": {"rx": 27, "ry": 15, "dy": 0},
        "brow": "soft",
    },
    "aoi": {
        "name": "小葵", "pal": {
            "hair": "#ffb066", "hair_shade": "#e58d45", "hair_light": "#ffd8a8",
            "eyes": "#ff8c42", "eyes_light": "#ffd0a1", "eyes_dark": "#bf5a1b",
            "outfit": "#ff7a59", "outfit_shade": "#dc5438", "accent": "#ffd23f",
            "accent_dark": "#d9a31f", "blush": "#ff8c7a", "lip": "#b14b45",
            "outline": "#5a3324", "hair_outline": "#8a4a26",
        },
        "hair_style": "aoi", "eye": {"rx": 49, "ry": 54, "iris": 33, "cy": 460, "lift": 30},
        "mouth": {"rx": 33, "ry": 21, "dy": 2},
        "brow": "bright",
    },
    "mio": {
        "name": "澪", "pal": {
            "hair": "#2b2530", "hair_shade": "#1a1620", "hair_light": "#54485f",
            "eyes": "#6f4a8e", "eyes_light": "#b493cf", "eyes_dark": "#3c2452",
            "outfit": "#7a2438", "outfit_shade": "#571628", "accent": "#8e2f45",
            "accent_dark": "#5e1a2c", "gold": "#d9a24a", "gold_light": "#f4d18b",
            "blush": "#e88a8a", "lip": "#8f3340",
            "outline": "#1a1420", "hair_outline": "#120e18",
        },
        "hair_style": "mio", "eye": {"rx": 47, "ry": 39, "iris": 28, "cy": 462, "lift": 20},
        "mouth": {"rx": 26, "ry": 12, "dy": 4},
        "brow": "slim",
    },
    "rei": {
        "name": "零", "pal": {
            "hair": "#dfe3ea", "hair_shade": "#b3bccb", "hair_light": "#f7f9fc",
            "eyes": "#9fb4c7", "eyes_light": "#d7e4ef", "eyes_dark": "#5f7285",
            "outfit": "#3a3f4b", "outfit_shade": "#262a34", "accent": "#8fa3bf",
            "accent_dark": "#5c6f8a", "blush": "#e9b7b7", "lip": "#7c6a70",
            "outline": "#252b36", "hair_outline": "#4b5566",
        },
        "hair_style": "rei", "eye": {"rx": 46, "ry": 32, "iris": 25, "cy": 464, "lift": 12},
        "mouth": {"rx": 20, "ry": 8, "dy": 4},
        "brow": "flat",
    },
}

for _id, _s in CAST.items():
    _s["pal"].update(COMMON)


def _svg(inner: str, defs: str = "") -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}"><defs>{defs}</defs>{inner}</svg>'
    )


# ---------------------------------------------------------------- face
def face_svg(s: dict) -> str:
    p = s["pal"]
    defs = (
        f'<linearGradient id="skin" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{shade(p["skin"], .12)}"/>'
        f'<stop offset=".72" stop-color="{p["skin"]}"/>'
        f'<stop offset="1" stop-color="{shade(p["skin"], -.06)}"/></linearGradient>'
    )
    g = []
    # ears (behind face)
    for cx in (344, 680):
        g.append(f'<ellipse cx="{cx}" cy="470" rx="27" ry="46" fill="{p["skin"]}" stroke="{p["outline"]}" stroke-width="4"/>')
        ex = cx - 9 if cx < 512 else cx + 9
        g.append(f'<path d="M {ex} 446 q {8 if cx < 512 else -8} 24 0 46" fill="none" stroke="{p["skin_shade"]}" stroke-width="5" stroke-linecap="round"/>')
    # face shape
    g.append(
        f'<path d="M 352 330 C 348 228 418 168 512 168 C 606 168 676 228 672 330 '
        f'C 670 424 656 504 620 566 C 592 616 552 650 512 650 '
        f'C 472 650 432 616 404 566 C 368 504 354 424 352 330 Z" '
        f'fill="url(#skin)" stroke="{p["outline"]}" stroke-width="5"/>'
    )
    # blush
    for cx in (410, 614):
        g.append(f'<ellipse cx="{cx}" cy="556" rx="38" ry="17" fill="{p["blush"]}" opacity=".42"/>')
        for dx in (-16, 0, 16):
            g.append(f'<path d="M {cx + dx - 5} 560 l 8 -10" stroke="{shade(p["blush"], -.18)}" stroke-width="3.5" opacity=".55" stroke-linecap="round"/>')
    # nose
    g.append(f'<path d="M 506 534 q 6 6 12 0" fill="none" stroke="{shade(p["skin"], -.25)}" stroke-width="4" stroke-linecap="round"/>')
    # eyebrows
    b = s["brow"]
    col = shade(p["hair"], -.35)
    if b == "soft":
        g.append(f'<path d="M 392 386 Q 438 364 484 380" fill="none" stroke="{col}" stroke-width="7" stroke-linecap="round"/>')
        g.append(f'<path d="M 540 380 Q 586 364 632 386" fill="none" stroke="{col}" stroke-width="7" stroke-linecap="round"/>')
    elif b == "bright":
        g.append(f'<path d="M 388 376 Q 438 348 488 368" fill="none" stroke="{col}" stroke-width="8" stroke-linecap="round"/>')
        g.append(f'<path d="M 536 368 Q 586 348 636 376" fill="none" stroke="{col}" stroke-width="8" stroke-linecap="round"/>')
    elif b == "slim":
        g.append(f'<path d="M 390 384 Q 438 370 488 380" fill="none" stroke="{col}" stroke-width="5.5" stroke-linecap="round"/>')
        g.append(f'<path d="M 536 380 Q 586 370 634 384" fill="none" stroke="{col}" stroke-width="5.5" stroke-linecap="round"/>')
    else:  # flat
        g.append(f'<path d="M 390 392 L 488 386" fill="none" stroke="{col}" stroke-width="7" stroke-linecap="round"/>')
        g.append(f'<path d="M 536 386 L 634 392" fill="none" stroke="{col}" stroke-width="7" stroke-linecap="round"/>')
    return _svg("".join(g), defs)


# ---------------------------------------------------------------- eyes
def eye_svg(s: dict, side: str, part: str) -> str:
    """part: eyewhite | irides | eyelash. side r = viewer-left, l = viewer-right."""
    p = s["pal"]
    e = s["eye"]
    cx = 436 if side == "r" else 588
    cy = e["cy"]
    sx = 1 if side == "r" else -1  # local -x = outer corner
    rx, ry, r = e["rx"], e["ry"], e["iris"]
    g = []
    if part == "eyewhite":
        defs = (
            f'<linearGradient id="scl" x1="0" y1="0" x2="0" y2="1">'
            f'<stop offset="0" stop-color="#e6ddea"/><stop offset=".45" stop-color="#fffaf6"/>'
            f'<stop offset="1" stop-color="#fffdfb"/></linearGradient>'
        )
        g.append(f'<ellipse cx="0" cy="0" rx="{rx}" ry="{ry}" fill="url(#scl)"/>')
        return _svg(f'<g transform="translate({cx},{cy}) scale({sx},1)">{"".join(g)}</g>', defs)
    if part == "irides":
        defs = (
            f'<radialGradient id="iris" cx="50%" cy="42%" r="62%">'
            f'<stop offset="0" stop-color="{p["eyes_light"]}"/>'
            f'<stop offset=".55" stop-color="{p["eyes"]}"/>'
            f'<stop offset="1" stop-color="{p["eyes_dark"]}"/></radialGradient>'
        )
        iy = 4
        g.append(f'<circle cx="0" cy="{iy}" r="{r}" fill="url(#iris)" stroke="{p["eyes_dark"]}" stroke-width="3.5"/>')
        g.append(f'<ellipse cx="0" cy="{iy + 1}" rx="{r * .40:.1f}" ry="{r * .52:.1f}" fill="{shade(p["eyes_dark"], -.35)}"/>')
        # lower reflected light arc
        g.append(
            f'<path d="M {-r * .56:.1f} {iy + r * .52:.1f} Q 0 {iy + r * .88:.1f} {r * .56:.1f} {iy + r * .52:.1f}" '
            f'fill="none" stroke="{p["eyes_light"]}" stroke-width="{max(3, r * .14):.1f}" stroke-linecap="round" opacity=".85"/>'
        )
        # highlights (big + small pixel-like)
        g.append(f'<circle cx="{-r * .34:.1f}" cy="{iy - r * .38:.1f}" r="{r * .30:.1f}" fill="#ffffff"/>')
        g.append(f'<circle cx="{r * .36:.1f}" cy="{iy + r * .40:.1f}" r="{r * .15:.1f}" fill="{p["eyes_light"]}" opacity=".95"/>')
        # top lash shadow on iris
        g.append(
            f'<path d="M {-r * .92:.1f} {iy - r * .30:.1f} Q 0 {iy - r * 1.05:.1f} {r * .92:.1f} {iy - r * .30:.1f}" '
            f'fill="none" stroke="{p["eyes_dark"]}" stroke-width="{max(4, r * .2):.1f}" opacity=".35"/>'
        )
        return _svg(f'<g transform="translate({cx},{cy}) scale({sx},1)">{"".join(g)}</g>', defs)
    # eyelash
    lift = e["lift"]
    lash = p["hair_outline"] if s["hair_style"] == "rei" else p["outline"]
    top_peak = -ry - lift
    inner_low = -ry * 1.08
    d = (
        f"M {-rx - 8} 2 "
        f"C {-rx - 6} {top_peak - 10:.1f}, {-rx * .45:.1f} {top_peak:.1f}, 0 {top_peak:.1f} "
        f"C {rx * .55:.1f} {top_peak:.1f}, {rx * .92:.1f} {-ry * .9:.1f}, {rx:.1f} {-ry * .45:.1f} "
        f"C {rx * .82:.1f} {inner_low - 8:.1f}, {rx * .45:.1f} {inner_low:.1f}, 0 {inner_low:.1f} "
        f"C {-rx * .5:.1f} {inner_low:.1f}, {-rx * .86:.1f} {-ry * .85:.1f}, {-rx - 8} 2 Z"
    )
    g.append(f'<path d="{d}" fill="{lash}"/>')
    # outer flick
    flick = 10 if s["hair_style"] != "mio" else 18
    g.append(
        f'<path d="M {-rx - 8} 4 Q {-rx - 18} {-flick} {-rx - 14 - flick} {-flick - 10} '
        f'Q {-rx - 8} {-flick} {-rx + 2} -2 Z" fill="{lash}"/>'
    )
    # lower lash line
    op = ".5" if s["hair_style"] in ("yuzu", "aoi") else ".35"
    g.append(
        f'<path d="M {-rx * .62:.1f} {ry * .92:.1f} Q 0 {ry * 1.12:.1f} {rx * .58:.1f} {ry * .92:.1f}" '
        f'fill="none" stroke="{lash}" stroke-width="3.5" stroke-linecap="round" opacity="{op}"/>'
    )
    # eyelid crease
    if s["hair_style"] in ("yuzu", "aoi"):
        g.append(
            f'<path d="M {-rx * .72:.1f} {top_peak - 14:.1f} Q 0 {top_peak - 28:.1f} {rx * .66:.1f} {top_peak - 16:.1f}" '
            f'fill="none" stroke="{p["outline"]}" stroke-width="3.2" stroke-linecap="round" opacity=".3"/>'
        )
    if s["hair_style"] == "mio":
        # long outer lashes
        g.append(f'<path d="M {-rx - 10} 0 q -12 10 -14 24" fill="none" stroke="{lash}" stroke-width="4" stroke-linecap="round"/>')
        g.append(f'<path d="M {-rx - 4} 12 q -10 10 -11 22" fill="none" stroke="{lash}" stroke-width="3.2" stroke-linecap="round"/>')
    return _svg(f'<g transform="translate({cx},{cy}) scale({sx},1)">{"".join(g)}</g>')


# ---------------------------------------------------------------- mouth
def mouth_svg(s: dict) -> str:
    p = s["pal"]
    m = s["mouth"]
    cx, cy = 512 + (6 if s["hair_style"] == "mio" else 0), 582 + m["dy"]
    rx, ry = m["rx"], m["ry"]
    g = [
        f'<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{ry}" fill="#7c3340" stroke="{p["lip"]}" stroke-width="4"/>',
        f'<ellipse cx="{cx}" cy="{cy + ry * .55:.1f}" rx="{rx * .62:.1f}" ry="{ry * .5:.1f}" fill="#e98b96"/>',
        f'<ellipse cx="{cx}" cy="{cy - ry * .68:.1f}" rx="{rx * .58:.1f}" ry="{ry * .28:.1f}" fill="#fff8f4"/>',
    ]
    if s["hair_style"] == "mio":
        # subtle smirk corner
        g.append(f'<path d="M {cx + rx - 4} {cy - 4} q 10 -2 14 -8" fill="none" stroke="{p["lip"]}" stroke-width="4" stroke-linecap="round"/>')
    return _svg("".join(g))


# ---------------------------------------------------------------- neck
def neck_svg(s: dict) -> str:
    p = s["pal"]
    g = [
        f'<path d="M 458 538 L 566 538 C 566 608 572 660 584 704 L 440 704 C 452 660 458 608 458 538 Z" '
        f'fill="{p["skin"]}" stroke="{p["outline"]}" stroke-width="4.5"/>',
        f'<path d="M 462 542 C 464 596 472 636 486 666 C 504 652 520 652 538 666 C 552 636 560 596 562 542 Z" '
        f'fill="{p["skin_shade"]}" opacity=".6"/>',
    ]
    return _svg("".join(g))


# ---------------------------------------------------------------- topwear
def topwear_svg(s: dict) -> str:
    p = s["pal"]
    style = s["hair_style"]
    ol = p["outline"]
    defs = (
        f'<linearGradient id="cloth" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{shade(p["outfit"], .06)}"/>'
        f'<stop offset=".7" stop-color="{p["outfit"]}"/>'
        f'<stop offset="1" stop-color="{shade(p["outfit"], -.08)}"/></linearGradient>'
    )
    g = []
    torso = (
        "M 512 690 C 430 690 352 712 300 754 C 240 798 210 882 198 984 "
        "L 172 1536 L 852 1536 L 826 984 C 814 882 784 798 724 754 "
        "C 672 712 594 690 512 690 Z"
    )
    g.append(f'<path d="{torso}" fill="url(#cloth)" stroke="{ol}" stroke-width="5.5"/>')
    # side shading
    g.append(
        f'<path d="M 724 754 C 784 798 814 882 826 984 L 852 1536 L 760 1536 L 742 1000 '
        f'C 734 890 706 808 660 756 Z" fill="{p["outfit_shade"]}" opacity=".55"/>'
    )
    # sleeves seams + cuffs + hands
    g.append(f'<path d="M 330 770 C 270 830 246 1000 228 1250" fill="none" stroke="{p["outfit_shade"]}" stroke-width="6" opacity=".8"/>')
    g.append(f'<path d="M 694 770 C 754 830 778 1000 796 1250" fill="none" stroke="{p["outfit_shade"]}" stroke-width="6" opacity=".8"/>')
    for hx in (232, 792):
        g.append(f'<ellipse cx="{hx}" cy="1340" rx="56" ry="70" fill="{p["skin"]}" stroke="{ol}" stroke-width="4.5"/>')
        g.append(f'<path d="M {hx - 34} 1300 q 34 -18 68 0" fill="none" stroke="{ol}" stroke-width="4" opacity=".7"/>')
        g.append(
            f'<rect x="{hx - 64}" y="1226" width="128" height="46" rx="18" fill="{p["outfit_shade"]}" stroke="{ol}" stroke-width="4.5"/>'
        )

    if style == "yuzu":
        # cardigan opening + white blouse + yellow bow
        g.append(f'<path d="M 512 840 L 512 1536 L 468 1536 L 468 900 Z" fill="#fffdf8" stroke="{ol}" stroke-width="4"/>')
        g.append(f'<path d="M 512 840 L 512 1536 L 556 1536 L 556 900 Z" fill="#fffdf8" stroke="{ol}" stroke-width="4"/>')
        # collar
        g.append(f'<path d="M 448 712 L 404 790 L 478 850 L 512 780 Z" fill="#fffdf8" stroke="{ol}" stroke-width="4.5"/>')
        g.append(f'<path d="M 576 712 L 620 790 L 546 850 L 512 780 Z" fill="#fffdf8" stroke="{ol}" stroke-width="4.5"/>')
        # yellow bow
        bow = p["accent"]
        g.append(f'<path d="M 512 818 C 470 786 428 790 424 824 C 422 856 466 868 512 846 Z" fill="{bow}" stroke="{ol}" stroke-width="4"/>')
        g.append(f'<path d="M 512 818 C 554 786 596 790 600 824 C 602 856 558 868 512 846 Z" fill="{bow}" stroke="{ol}" stroke-width="4"/>')
        g.append(f'<path d="M 500 846 L 470 930 L 502 920 L 512 858 Z" fill="{p["accent_dark"]}" stroke="{ol}" stroke-width="3.5"/>')
        g.append(f'<path d="M 524 846 L 554 930 L 522 920 L 512 858 Z" fill="{p["accent_dark"]}" stroke="{ol}" stroke-width="3.5"/>')
        g.append(f'<circle cx="512" cy="834" r="20" fill="{shade(bow, .15)}" stroke="{ol}" stroke-width="4"/>')
        # cardigan buttons
        for by in (980, 1080, 1180):
            g.append(f'<circle cx="588" cy="{by}" r="11" fill="{p["accent_dark"]}" stroke="{ol}" stroke-width="3"/>')
        # cardigan hem detail
        g.append(f'<path d="M 470 1300 L 556 1300" stroke="{p["outfit_shade"]}" stroke-width="6"/>')

    elif style == "aoi":
        # hoodie hood/collar
        g.append(
            f'<path d="M 400 700 C 420 760 460 790 512 790 C 564 790 604 760 624 700 '
            f'C 580 724 540 738 512 738 C 484 738 444 724 400 700 Z" '
            f'fill="{p["outfit_shade"]}" stroke="{ol}" stroke-width="4.5"/>'
        )
        # hood strings
        for sx0 in (462, 562):
            g.append(f'<path d="M {sx0} 766 L {sx0} 968" stroke="{p["accent"]}" stroke-width="10" stroke-linecap="round"/>')
            g.append(f'<path d="M {sx0} 766 L {sx0} 968" stroke="{ol}" stroke-width="3" opacity=".55"/>')
            g.append(f'<rect x="{sx0 - 10}" y="958" width="20" height="26" rx="8" fill="{p["accent_dark"]}" stroke="{ol}" stroke-width="3"/>')
        # pocket
        g.append(
            f'<path d="M 390 1130 L 634 1130 L 662 1320 L 362 1320 Z" fill="{shade(p["outfit"], -.06)}" '
            f'stroke="{ol}" stroke-width="4.5" stroke-linejoin="round"/>'
        )
        # sun emblem on chest
        g.append(f'<circle cx="654" cy="930" r="34" fill="{p["accent"]}" stroke="{ol}" stroke-width="4"/>')
        for i in range(8):
            a = i * math.pi / 4
            x1, y1 = 654 + math.cos(a) * 44, 930 + math.sin(a) * 44
            x2, y2 = 654 + math.cos(a) * 60, 930 + math.sin(a) * 60
            g.append(f'<path d="M {x1:.1f} {y1:.1f} L {x2:.1f} {y2:.1f}" stroke="{p["accent_dark"]}" stroke-width="6" stroke-linecap="round"/>')
        # zipper
        g.append(f'<path d="M 512 790 L 512 1536" stroke="{ol}" stroke-width="4" stroke-dasharray="12 8"/>')
        g.append(f'<circle cx="512" cy="860" r="10" fill="{p["accent"]}" stroke="{ol}" stroke-width="3"/>')

    elif style == "mio":
        # blazer shirt V + lapels + crimson ribbon + gold brooch
        g.append(f'<path d="M 448 720 L 512 940 L 576 720 Z" fill="#fbf7f2" stroke="{ol}" stroke-width="4.5"/>')
        g.append(f'<path d="M 448 720 L 404 792 L 474 930 L 512 820 Z" fill="{p["outfit_shade"]}" stroke="{ol}" stroke-width="4.5"/>')
        g.append(f'<path d="M 576 720 L 620 792 L 550 930 L 512 820 Z" fill="{p["outfit_shade"]}" stroke="{ol}" stroke-width="4.5"/>')
        # ribbon tie
        acc = p["accent"]
        g.append(f'<path d="M 512 840 C 474 806 432 810 428 844 C 426 874 470 886 512 866 Z" fill="{acc}" stroke="{ol}" stroke-width="4"/>')
        g.append(f'<path d="M 512 840 C 550 806 592 810 596 844 C 598 874 554 886 512 866 Z" fill="{acc}" stroke="{ol}" stroke-width="4"/>')
        g.append(f'<path d="M 500 866 L 478 978 L 512 956 L 512 876 Z" fill="{p["accent_dark"]}" stroke="{ol}" stroke-width="3.5"/>')
        g.append(f'<path d="M 524 866 L 546 978 L 512 956 L 512 876 Z" fill="{p["accent_dark"]}" stroke="{ol}" stroke-width="3.5"/>')
        g.append(f'<circle cx="512" cy="852" r="19" fill="{p["gold"]}" stroke="{ol}" stroke-width="4"/>')
        g.append(f'<circle cx="506" cy="846" r="6" fill="{p["gold_light"]}"/>')
        # gold buttons
        for by in (1010, 1120, 1230):
            g.append(f'<circle cx="580" cy="{by}" r="10" fill="{p["gold"]}" stroke="{ol}" stroke-width="3"/>')
        # waist seam
        g.append(f'<path d="M 330 1290 C 430 1320 594 1320 694 1290" fill="none" stroke="{p["outfit_shade"]}" stroke-width="7" opacity=".9"/>')
        g.append(f'<path d="M 340 1300 C 440 1330 584 1330 684 1300" fill="none" stroke="{p["gold"]}" stroke-width="3.5" opacity=".8"/>')

    else:  # rei
        # turtleneck high collar + pale shoulder cape lining + cat pin
        g.append(
            f'<path d="M 430 680 C 430 636 594 636 594 680 L 602 768 C 560 792 464 792 422 768 Z" '
            f'fill="{p["outfit_shade"]}" stroke="{ol}" stroke-width="4.5"/>'
        )
        g.append(f'<path d="M 436 712 C 482 736 542 736 588 712" fill="none" stroke="{p["accent_dark"]}" stroke-width="5" opacity=".8"/>')
        # pale cape/hood lining on shoulders
        g.append(
            f'<path d="M 330 752 C 374 720 440 700 512 700 C 584 700 650 720 694 752 '
            f'C 640 800 580 822 512 822 C 444 822 384 800 330 752 Z" '
            f'fill="{p["accent"]}" stroke="{ol}" stroke-width="4.5" opacity=".92"/>'
        )
        g.append(f'<path d="M 512 700 L 512 822" stroke="{ol}" stroke-width="3.5" opacity=".55"/>')
        # zip line
        g.append(f'<path d="M 512 822 L 512 1536" stroke="{p["accent_dark"]}" stroke-width="5" stroke-dasharray="14 9"/>')
        # cat pin
        g.append(f'<circle cx="620" cy="950" r="36" fill="{p["accent_dark"]}" stroke="{ol}" stroke-width="4"/>')
        g.append(f'<path d="M 602 944 l -4 -18 l 16 8 Z" fill="{p["accent"]}" stroke="{ol}" stroke-width="3"/>')
        g.append(f'<path d="M 638 944 l 4 -18 l -16 8 Z" fill="{p["accent"]}" stroke="{ol}" stroke-width="3"/>')
        g.append(f'<circle cx="608" cy="950" r="4" fill="#f7f9fc"/><circle cx="632" cy="950" r="4" fill="#f7f9fc"/>')
        # hem band
        g.append(f'<path d="M 300 1400 L 724 1400" stroke="{p["outfit_shade"]}" stroke-width="8"/>')
    return _svg("".join(g), defs)


# ---------------------------------------------------------------- hair

# inner cut-out for back hair so it never covers the face/body (front hair layer sits above face)

_YUZU_BACK = ("M 512 44 C 316 44 186 176 174 404 C 166 560 138 820 146 1030 "
              "C 150 1112 226 1152 276 1112 C 300 1100 340 1130 400 1140 L 624 1140 "
              "C 684 1130 724 1100 748 1112 C 798 1152 874 1112 878 1030 "
              "C 886 820 858 560 850 404 C 838 176 708 44 512 44 Z")
_AOI_BACK = ("M 512 40 C 300 40 176 180 170 420 C 168 540 176 650 214 706 "
             "C 270 764 400 782 512 782 C 624 782 754 764 810 706 C 848 650 856 540 854 420 "
             "C 848 180 724 40 512 40 Z")
_MIO_BACK = ("M 512 44 C 316 44 186 176 174 404 C 164 600 150 880 160 1080 "
             "C 164 1160 210 1200 252 1160 C 280 1140 330 1168 400 1176 L 624 1176 "
             "C 694 1168 744 1140 772 1160 C 814 1200 860 1160 864 1080 "
             "C 874 880 860 600 850 404 C 838 176 708 44 512 44 Z")
_REI_BACK = ("M 512 40 C 296 40 176 180 170 420 C 168 540 172 650 188 700 "
             "L 220 724 L 804 724 L 836 700 C 852 650 856 540 854 420 "
             "C 848 180 728 40 512 40 Z")

BACK_WINDOW_LONG = " M 360 136 C 404 114 620 114 664 136 L 664 1100 L 360 1100 Z"
BACK_WINDOW_BOB = " M 360 136 C 404 114 620 114 664 136 L 664 760 L 360 760 Z"

def _hair_shade_highlights(p: dict, base_sw: float = 6) -> str:
    return ""


def hair_back_and_front(s: dict) -> str:
    p = s["pal"]
    style = s["hair_style"]
    ho = p["outline"]
    houtline = p["hair_outline"]
    defs = (
        f'<linearGradient id="hairg" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{shade(p["hair"], .10)}"/>'
        f'<stop offset=".55" stop-color="{p["hair"]}"/>'
        f'<stop offset="1" stop-color="{shade(p["hair"], -.10)}"/></linearGradient>'
    )
    g = []

    if style == "yuzu":
        # back hair (long, wavy ends)
        g.append(
            f'<path d="{_YUZU_BACK}{BACK_WINDOW_LONG}" fill="url(#hairg)" fill-rule="evenodd"/>'
            f'<path d="{_YUZU_BACK}" fill="none" stroke="{houtline}" stroke-width="6"/>'
        )
        # side ponytail (viewer right)
        g.append(
            f'<path d="M 792 250 C 900 236 968 350 958 500 C 950 632 902 770 860 892 '
            f'C 838 954 790 962 780 898 C 798 770 802 620 794 500 C 790 416 780 326 792 250 Z" '
            f'fill="url(#hairg)" stroke="{houtline}" stroke-width="6"/>'
        )
        g.append(f'<path d="M 840 430 C 878 520 872 680 826 850" fill="none" stroke="{p["hair_shade"]}" stroke-width="6" opacity=".55"/>')
        g.append(f'<path d="M 890 420 C 922 530 910 690 868 840" fill="none" stroke="{p["hair_light"]}" stroke-width="9" opacity=".5"/>')
        # scrunchie
        g.append(f'<ellipse cx="812" cy="318" rx="52" ry="30" fill="{p["accent"]}" stroke="{ho}" stroke-width="5" transform="rotate(-18 812 318)"/>')
        g.append(f'<path d="M 788 310 q 24 14 48 2" fill="none" stroke="{p["accent_dark"]}" stroke-width="5" opacity=".7"/>')
        # shading on back hair
        g.append(f'<path d="M 220 620 C 200 800 190 940 200 1040 C 214 1080 246 1090 258 1040 C 246 900 250 760 268 640 Z" fill="{p["hair_shade"]}" opacity=".5"/>')
        g.append(f'<path d="M 804 640 C 774 760 778 900 766 1040 C 778 1090 810 1080 824 1040 C 834 940 824 800 804 640 Z" fill="{p["hair_shade"]}" opacity=".5" transform="translate(0,0)"/>')
        # bangs
        g.append(
            f'<path d="M 512 44 C 330 44 220 170 206 390 C 202 442 226 464 260 440 '
            f'C 286 422 306 374 324 336 C 330 390 352 422 386 424 '
            f'C 412 398 426 352 440 320 C 454 370 478 400 512 404 '
            f'C 546 400 570 370 584 320 C 598 352 612 398 638 424 '
            f'C 672 422 694 390 700 336 C 718 374 738 422 764 440 '
            f'C 798 464 822 442 818 390 C 804 170 694 44 512 44 Z" '
            f'fill="url(#hairg)" stroke="{houtline}" stroke-width="6"/>'
        )
        # side locks
        g.append(
            f'<path d="M 234 330 C 206 440 198 560 236 652 C 256 700 304 704 320 656 '
            f'C 302 566 304 456 332 360 Z" fill="url(#hairg)" stroke="{houtline}" stroke-width="5.5"/>'
        )
        g.append(
            f'<path d="M 790 330 C 818 440 826 560 788 652 C 768 700 720 704 704 656 '
            f'C 722 566 720 456 692 360 Z" fill="url(#hairg)" stroke="{houtline}" stroke-width="5.5"/>'
        )
        # highlight
        g.append(f'<path d="M 292 212 C 366 112 470 82 590 96" fill="none" stroke="{p["hair_light"]}" stroke-width="26" stroke-linecap="round" opacity=".6"/>')
        g.append(f'<path d="M 520 100 C 590 104 648 128 696 168" fill="none" stroke="{p["hair_light"]}" stroke-width="14" stroke-linecap="round" opacity=".5"/>')
        g.append(f'<path d="M 386 250 C 384 300 388 344 398 380" fill="none" stroke="{p["hair_shade"]}" stroke-width="4" opacity=".6"/>')
        g.append(f'<path d="M 640 250 C 642 300 638 344 628 380" fill="none" stroke="{p["hair_shade"]}" stroke-width="4" opacity=".6"/>')

    elif style == "aoi":
        # back bob
        g.append(
            f'<path d="{_AOI_BACK}{BACK_WINDOW_BOB}" fill="url(#hairg)" fill-rule="evenodd"/>'
            f'<path d="{_AOI_BACK}" fill="none" stroke="{houtline}" stroke-width="6"/>'
        )
        # side ponytail (viewer left)
        g.append(
            f'<path d="M 196 248 C 100 238 38 350 46 500 C 52 642 100 802 150 922 '
            f'C 176 982 228 982 238 916 C 214 770 206 620 212 490 C 216 400 226 320 196 248 Z" '
            f'fill="url(#hairg)" stroke="{houtline}" stroke-width="6"/>'
        )
        g.append(f'<path d="M 120 430 C 96 540 112 700 164 860" fill="none" stroke="{p["hair_light"]}" stroke-width="9" opacity=".5"/>')
        g.append(f'<path d="M 168 420 C 150 560 164 720 200 860" fill="none" stroke="{p["hair_shade"]}" stroke-width="6" opacity=".55"/>')
        # scrunchie (sunflower yellow)
        g.append(f'<ellipse cx="196" cy="304" rx="52" ry="30" fill="{p["accent"]}" stroke="{ho}" stroke-width="5" transform="rotate(22 196 304)"/>')
        g.append(f'<path d="M 170 300 q 26 14 52 4" fill="none" stroke="{p["accent_dark"]}" stroke-width="5" opacity=".7"/>')
        # ahoge
        g.append(f'<path d="M 520 66 C 540 18 604 0 648 22 C 606 28 568 54 552 88 Z" fill="{p["hair"]}" stroke="{houtline}" stroke-width="5"/>')
        # shade
        g.append(f'<path d="M 700 640 C 760 610 800 540 812 450 C 820 560 800 680 744 716 C 714 736 690 700 700 640 Z" fill="{p["hair_shade"]}" opacity=".45"/>')
        # bangs (energetic swept)
        g.append(
            f'<path d="M 512 40 C 310 40 196 170 184 400 C 180 448 208 470 240 442 '
            f'C 262 422 276 382 292 350 C 300 404 324 434 360 434 '
            f'C 388 406 398 354 414 318 C 432 374 458 412 498 418 '
            f'C 524 398 544 352 560 306 C 580 358 606 406 646 432 '
            f'C 676 416 694 374 704 320 C 724 358 748 416 780 442 '
            f'C 812 462 836 438 832 392 C 818 166 700 40 512 40 Z" '
            f'fill="url(#hairg)" stroke="{houtline}" stroke-width="6"/>'
        )
        # side locks
        g.append(
            f'<path d="M 206 350 C 184 470 184 590 222 664 C 244 702 296 698 306 650 '
            f'C 284 566 288 452 306 366 Z" fill="url(#hairg)" stroke="{houtline}" stroke-width="5.5"/>'
        )
        g.append(
            f'<path d="M 818 350 C 840 470 840 590 802 664 C 780 702 728 698 718 650 '
            f'C 740 566 736 452 718 366 Z" fill="url(#hairg)" stroke="{houtline}" stroke-width="5.5"/>'
        )
        # highlights
        g.append(f'<path d="M 280 220 C 356 122 466 86 590 100" fill="none" stroke="{p["hair_light"]}" stroke-width="26" stroke-linecap="round" opacity=".62"/>')
        g.append(f'<path d="M 548 96 C 616 102 668 130 706 172" fill="none" stroke="{p["hair_light"]}" stroke-width="13" stroke-linecap="round" opacity=".5"/>')
        g.append(f'<path d="M 386 260 C 382 310 386 356 398 392" fill="none" stroke="{p["hair_shade"]}" stroke-width="4" opacity=".55"/>')
        g.append(f'<path d="M 640 260 C 642 310 636 350 626 384" fill="none" stroke="{p["hair_shade"]}" stroke-width="4" opacity=".55"/>')

    elif style == "mio":
        # long straight back hair
        g.append(
            f'<path d="{_MIO_BACK}{BACK_WINDOW_LONG}" fill="url(#hairg)" fill-rule="evenodd"/>'
            f'<path d="{_MIO_BACK}" fill="none" stroke="{houtline}" stroke-width="6"/>'
        )
        # hair sheen on back hair
        g.append(f'<path d="M 204 600 C 188 800 184 980 198 1100 C 220 1100 240 1060 240 1000 C 228 860 232 720 246 610 Z" fill="{p["hair_shade"]}" opacity=".7"/>')
        g.append(f'<path d="M 820 600 C 836 800 840 980 826 1100 C 804 1100 784 1060 784 1000 C 796 860 792 720 778 610 Z" fill="{p["hair_shade"]}" opacity=".7"/>')
        # long side locks in front
        g.append(
            f'<path d="M 196 344 C 168 520 164 720 190 902 C 202 994 246 1014 270 962 '
            f'C 264 802 268 580 302 420 Z" fill="url(#hairg)" stroke="{houtline}" stroke-width="5.5"/>'
        )
        g.append(
            f'<path d="M 828 344 C 856 520 860 720 834 902 C 822 994 778 1014 754 962 '
            f'C 760 802 756 580 722 420 Z" fill="url(#hairg)" stroke="{houtline}" stroke-width="5.5"/>'
        )
        # center-parted bangs (two long curtains)
        g.append(
            f'<path d="M 512 48 C 344 48 214 158 196 388 C 190 476 222 562 290 628 '
            f'C 320 656 352 642 358 606 C 330 528 326 430 352 356 C 380 292 440 262 512 256 Z" '
            f'fill="url(#hairg)" stroke="{houtline}" stroke-width="6"/>'
        )
        g.append(
            f'<path d="M 512 48 C 680 48 810 158 828 388 C 834 476 802 562 734 628 '
            f'C 704 656 672 642 666 606 C 694 528 698 430 672 356 C 644 292 584 262 512 256 Z" '
            f'fill="url(#hairg)" stroke="{houtline}" stroke-width="6"/>'
        )
        # part line
        g.append(f'<path d="M 512 56 L 512 150" stroke="{p["hair_shade"]}" stroke-width="5" opacity=".8"/>')
        # sheen highlights
        g.append(f'<path d="M 270 250 C 340 134 450 86 500 96" fill="none" stroke="{p["hair_light"]}" stroke-width="16" stroke-linecap="round" opacity=".55"/>')
        g.append(f'<path d="M 524 96 C 580 86 690 134 754 250" fill="none" stroke="{p["hair_light"]}" stroke-width="16" stroke-linecap="round" opacity=".55"/>')
        g.append(f'<path d="M 300 330 C 276 420 276 520 300 594" fill="none" stroke="{p["hair_shade"]}" stroke-width="5" opacity=".7"/>')
        g.append(f'<path d="M 724 330 C 748 420 748 520 724 594" fill="none" stroke="{p["hair_shade"]}" stroke-width="5" opacity=".7"/>')

    else:  # rei
        # bob with blunt ends
        g.append(
            f'<path d="{_REI_BACK}{BACK_WINDOW_BOB}" fill="url(#hairg)" fill-rule="evenodd"/>'
            f'<path d="{_REI_BACK}" fill="none" stroke="{houtline}" stroke-width="6"/>'
        )
        g.append(f'<path d="M 720 620 C 776 590 812 520 822 440 C 830 560 806 668 748 704 C 716 724 700 676 720 620 Z" fill="{p["hair_shade"]}" opacity=".55"/>')
        # blunt bangs
        g.append(
            f'<path d="M 512 40 C 306 40 190 168 182 368 C 260 380 360 384 512 384 '
            f'C 664 384 764 380 842 368 C 834 168 718 40 512 40 Z" '
            f'fill="url(#hairg)" stroke="{houtline}" stroke-width="6"/>'
        )
        # strand separations on bangs
        for bx in (300, 390, 470, 554, 634, 716):
            g.append(f'<path d="M {bx} 300 C {bx - 4} 330 {bx - 4} 356 {bx} 380" fill="none" stroke="{p["hair_shade"]}" stroke-width="4" opacity=".8"/>')
        # side locks (blunt)
        g.append(
            f'<path d="M 182 340 C 168 460 168 580 186 670 L 254 678 C 238 580 240 450 254 352 Z" '
            f'fill="url(#hairg)" stroke="{houtline}" stroke-width="5.5"/>'
        )
        g.append(
            f'<path d="M 842 340 C 856 460 856 580 838 670 L 770 678 C 786 580 784 450 770 352 Z" '
            f'fill="url(#hairg)" stroke="{houtline}" stroke-width="5.5"/>'
        )
        # highlight band (flat, cool)
        g.append(f'<path d="M 286 214 C 360 124 470 92 592 104" fill="none" stroke="{p["hair_light"]}" stroke-width="22" stroke-linecap="round" opacity=".8"/>')
        g.append(f'<path d="M 552 102 C 618 108 668 134 706 172" fill="none" stroke="{p["hair_light"]}" stroke-width="11" stroke-linecap="round" opacity=".65"/>')
        g.append(f'<path d="M 226 430 C 218 520 222 600 236 656" fill="none" stroke="{p["hair_shade"]}" stroke-width="5" opacity=".7"/>')
        g.append(f'<path d="M 798 430 C 806 520 802 600 788 656" fill="none" stroke="{p["hair_shade"]}" stroke-width="5" opacity=".7"/>')
    return _svg("".join(g), defs)


# ---------------------------------------------------------------- headwear
def headwear_svg(s: dict) -> str:
    p = s["pal"]
    ho = p["outline"]
    style = s["hair_style"]
    g = []
    if style == "yuzu":
        # yellow ribbon bow + leaf clip on viewer right
        cx, cy = 706, 232
        g.append(f'<path d="M {cx} {cy} C {cx - 44} {cy - 36} {cx - 86} {cy - 28} {cx - 88} {cy + 8} C {cx - 90} {cy + 42} {cx - 46} {cy + 48} {cx} {cy + 26} Z" fill="{p["accent"]}" stroke="{ho}" stroke-width="4.5"/>')
        g.append(f'<path d="M {cx} {cy} C {cx + 44} {cy - 36} {cx + 86} {cy - 28} {cx + 88} {cy + 8} C {cx + 90} {cy + 42} {cx + 46} {cy + 48} {cx} {cy + 26} Z" fill="{p["accent"]}" stroke="{ho}" stroke-width="4.5"/>')
        g.append(f'<circle cx="{cx}" cy="{cy + 14}" r="19" fill="{shade(p["accent"], .18)}" stroke="{ho}" stroke-width="4.5"/>')
        g.append(f'<path d="M {cx + 64} {cy + 26} q 26 10 34 38 q -28 -6 -42 -24 Z" fill="{p["eyes"]}" stroke="{ho}" stroke-width="4"/>')
        g.append(f'<path d="M {cx + 60} {cy + 30} l 28 24" stroke="{ho}" stroke-width="3" opacity=".5"/>')
    elif style == "aoi":
        # sunflower hairpin on viewer left
        cx, cy = 300, 250
        for i in range(12):
            a = i * math.pi / 6
            px, py = cx + math.cos(a) * 42, cy + math.sin(a) * 42
            g.append(
                f'<ellipse cx="{px:.1f}" cy="{py:.1f}" rx="18" ry="30" fill="{p["accent"]}" '
                f'stroke="{ho}" stroke-width="4" transform="rotate({math.degrees(a) + 90:.0f} {px:.1f} {py:.1f})"/>'
            )
        g.append(f'<circle cx="{cx}" cy="{cy}" r="32" fill="{shade(p["accent_dark"], -.12)}" stroke="{ho}" stroke-width="4.5"/>')
        g.append(f'<circle cx="{cx - 8}" cy="{cy - 8}" r="9" fill="{shade(p["accent"], .3)}" opacity=".8"/>')
    elif style == "mio":
        # crimson ribbon + gold pin on viewer right
        cx, cy = 712, 224
        g.append(f'<path d="M {cx} {cy} C {cx - 46} {cy - 40} {cx - 92} {cy - 34} {cx - 94} {cy + 4} C {cx - 96} {cy + 40} {cx - 48} {cy + 48} {cx} {cy + 24} Z" fill="{p["accent"]}" stroke="{ho}" stroke-width="4.5"/>')
        g.append(f'<path d="M {cx} {cy} C {cx + 46} {cy - 40} {cx + 92} {cy - 34} {cx + 94} {cy + 4} C {cx + 96} {cy + 40} {cx + 48} {cy + 48} {cx} {cy + 24} Z" fill="{p["accent"]}" stroke="{ho}" stroke-width="4.5"/>')
        g.append(f'<path d="M {cx - 84} {cy + 4} q 40 -16 80 6 M {cx + 84} {cy + 4} q -40 -16 -80 6" fill="none" stroke="{ho}" stroke-width="3" opacity=".45"/>')
        g.append(f'<circle cx="{cx}" cy="{cy + 12}" r="18" fill="{p["gold"]}" stroke="{ho}" stroke-width="4.5"/>')
        g.append(f'<circle cx="{cx - 6}" cy="{cy + 6}" r="5" fill="{p["gold_light"]}"/>')
    else:
        # geometric hairpin on viewer left + small dangle
        cx, cy = 292, 266
        g.append(f'<rect x="{cx - 62}" y="{cy - 12}" width="124" height="20" rx="10" fill="{p["accent"]}" stroke="{ho}" stroke-width="4" transform="rotate(-24 {cx} {cy})"/>')
        g.append(f'<rect x="{cx - 54}" y="{cy + 6}" width="100" height="16" rx="8" fill="{p["accent_dark"]}" stroke="{ho}" stroke-width="4" transform="rotate(18 {cx} {cy})"/>')
        g.append(f'<circle cx="{cx + 36}" cy="{cy - 22}" r="9" fill="{p["hair_light"]}" stroke="{ho}" stroke-width="3.5"/>')
        g.append(f'<path d="M {cx + 52} {cy + 14} l 10 44 l 12 -38 Z" fill="{p["accent"]}" stroke="{ho}" stroke-width="4"/>')
    return _svg("".join(g))


def layer_svgs(s: dict) -> dict[str, str]:
    out = {
        "topwear": topwear_svg(s),
        "neck": neck_svg(s),
        "face": face_svg(s),
        "mouth": mouth_svg(s),
        "front hair": hair_back_and_front(s),
        "headwear": headwear_svg(s),
    }
    for side in ("r", "l"):
        out[f"eyewhite-{side}"] = eye_svg(s, side, "eyewhite")
        out[f"irides-{side}"] = eye_svg(s, side, "irides")
        out[f"eyelash-{side}"] = eye_svg(s, side, "eyelash")
    return out


# ---------------------------------------------------------------- render
def render_layers(specs: list[dict], out_root: Path, ascii_preview: bool = False):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
        for s in specs:
            cid = s["id"]
            odir = out_root / cid
            (odir / "layers").mkdir(parents=True, exist_ok=True)
            svgs = layer_svgs(s)
            imgs = {}
            for name in LAYER_ORDER:
                page.set_content(
                    '<html><body style="margin:0;background:transparent">' + svgs[name] + "</body></html>"
                )
                png = page.screenshot(omit_background=True)
                p = odir / "layers" / (name.replace(" ", "_") + ".png")
                p.write_bytes(png)
                imgs[name] = Image.open(p).convert("RGBA")
            # composite
            comp = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            for name in LAYER_ORDER:
                comp.alpha_composite(imgs[name])
            comp.save(odir / "composite.png")
            # PSD
            psd = PSDImage.new("RGBA", (W, H), color=(0, 0, 0, 0))
            for name in LAYER_ORDER:
                psd.append(PixelLayer.frompil(imgs[name], psd, name=name))
            psd_path = odir / f"{cid}.psd"
            psd.save(psd_path)
            # layers contact sheet
            thumbs = []
            for name in LAYER_ORDER:
                im = imgs[name]
                bg = Image.new("RGBA", im.size, (35, 38, 50, 255))
                bg.alpha_composite(im)
                bg.thumbnail((200, 300))
                tile = Image.new("RGBA", (220, 340), (22, 25, 35, 255))
                tile.paste(bg, ((220 - bg.width) // 2, 10))
                ImageDraw.Draw(tile).text((8, 320), name, fill=(230, 235, 255, 255))
                thumbs.append(tile)
            cols = 4
            rows = (len(thumbs) + cols - 1) // cols
            sheet = Image.new("RGBA", (220 * cols, 340 * rows), (12, 14, 20, 255))
            for i, t in enumerate(thumbs):
                sheet.paste(t, ((i % cols) * 220, (i // cols) * 340))
            sheet.save(odir / "layers_sheet.png")
            print(f"[{cid}] psd={psd_path} composite={odir/'composite.png'}")
            if ascii_preview:
                prev = Image.new("RGBA", comp.size, (245, 245, 250, 255))
                prev.alpha_composite(comp)
                prev = prev.convert("L").resize((52, 40))
                chars = " .:-=+*#%@"
                print(f"--- {cid} preview ---")
                for y in range(40):
                    print("".join(chars[min(9, int(prev.getpixel((x, y)) / 256 * 10))] for x in range(52)))
        browser.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=".agent/data/media/characters/cast")
    ap.add_argument("--only", default="", help="comma list of ids")
    ap.add_argument("--preview", action="store_true")
    args = ap.parse_args()
    out_root = Path(args.out)
    if not out_root.is_absolute():
        out_root = Path.cwd() / out_root
    only = [x.strip() for x in args.only.split(",") if x.strip()]
    specs = []
    for cid, s in CAST.items():
        if only and cid not in only:
            continue
        specs.append({"id": cid, **s})
    render_layers(specs, out_root, ascii_preview=args.preview)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
