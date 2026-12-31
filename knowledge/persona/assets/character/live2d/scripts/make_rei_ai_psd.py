#!/usr/bin/env python3
"""Build a PSD2Live-friendly layered PSD for 零 Rei from the Jimeng full-body prototype.

Source: prototype-rei-jimeng-01.png (1440x2560, white bg, watermark bottom-right).
Layers bottom->top:
  leg-l, leg-r (leg + boot), bottomwear (skirt), topwear (coat+shirt+hands),
  neck, face, eyewhite-r, irides-r, eyelash-r, eyewhite-l, irides-l, eyelash-l,
  mouth, front hair, headwear (hairpins)
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np
import cv2
from PIL import Image, ImageDraw
from scipy import ndimage
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer

ROOT = Path(__file__).resolve().parents[6]
PROJ = ROOT / ".agent/data/media/characters/cast_ai/rei"
SRC = PROJ / "prompts/reference-design.png"
PARTS = PROJ / "parts"
EXPORTS = PROJ / "exports"
QA = PROJ / "qa"
OUT_DIR = PROJ / "exports/psd"
for d in (PARTS, EXPORTS, QA, OUT_DIR):
    d.mkdir(parents=True, exist_ok=True)

rgb = np.array(Image.open(SRC).convert("RGB"))
H, W, _ = rgb.shape
hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
Hh, S, V = [hsv[..., i].astype(np.int16) for i in range(3)]
R, G, B = [rgb[..., i].astype(np.int16) for i in range(3)]
yy, xx = np.mgrid[0:H, 0:W]

def clean(mask, close=0, open_=0):
    m = mask.astype(np.uint8) * 255
    if close:
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (close, close)))
    if open_:
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (open_, open_)))
    return m > 127

def largest_comp(mask):
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    if n <= 1:
        return mask.copy()
    i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    return lab == i

def keep_big(mask, min_area=50):
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    out = np.zeros_like(mask, bool)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= min_area:
            out |= lab == i
    return out

def fill_holes(mask, max_area=5000):
    inv = ~mask
    n, lab, stats, _ = cv2.connectedComponentsWithStats(inv.astype(np.uint8), 4)
    out = mask.copy()
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if area <= max_area and x > 0 and y > 0 and x + w < W and y + h < H:
            out |= lab == i
    return out

def ell(cx, cy, rx, ry, ang=0.0):
    t = np.deg2rad(ang)
    dx, dy = xx - cx, yy - cy
    u = dx * np.cos(t) + dy * np.sin(t)
    v = -dx * np.sin(t) + dy * np.cos(t)
    return (u / rx) ** 2 + (v / ry) ** 2 <= 1.0

def hull_mask(mask):
    pts = np.argwhere(mask)
    if len(pts) < 3:
        return mask.copy()
    hull = cv2.convexHull(pts[:, ::-1].astype(np.int32))
    m = np.zeros((H, W), np.uint8)
    cv2.fillConvexPoly(m, hull, 1)
    return m.astype(bool)

def dil(mask, r):
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    return cv2.dilate(mask.astype(np.uint8) * 255, k) > 127

def ero(mask, r):
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    return cv2.erode(mask.astype(np.uint8) * 255, k) > 127

def nearest_fill(valid, src_rgb):
    if not valid.any():
        return src_rgb.copy()
    ind = ndimage.distance_transform_edt(~valid, return_distances=False, return_indices=True)
    return src_rgb[ind[0], ind[1]]

def feather(m, sigma=0.8):
    return cv2.GaussianBlur(m.astype(np.float32), (0, 0), sigma)

# ---------- 0) background / figure / soft alpha ----------
nearwhite = (rgb.min(axis=2) >= 236) & ((rgb.max(axis=2) - rgb.min(axis=2)) <= 18)
n, lab, stats, _ = cv2.connectedComponentsWithStats(nearwhite.astype(np.uint8), 4)
border_labels = set(lab[0, :]) | set(lab[-1, :]) | set(lab[:, 0]) | set(lab[:, -1])
bg = np.isin(lab, list(border_labels))
fg0 = ~bg
n2, l2, s2, _ = cv2.connectedComponentsWithStats(fg0.astype(np.uint8), 8)
fig = l2 == (1 + int(np.argmax(s2[1:, cv2.CC_STAT_AREA])))
# soft alpha: interior=1; near figure boundary use distance from white
interior = ero(fig, 5)
bg_col = np.array([252.0, 251.0, 249.0])
dist = np.sqrt(((rgb.astype(np.float32) - bg_col) ** 2).sum(-1))
soft = np.clip((dist - 10.0) / 34.0, 0, 1)
# keep soft alpha only in a thin ring around fig boundary so light interior parts stay opaque
ring = fig & ~interior
fig_alpha = np.where(interior, 1.0, np.where(ring, np.maximum(soft, 0.0), 0.0)).astype(np.float32)
fig_alpha = np.where(dil(fig, 1) & ~fig, 0.0, fig_alpha)
# clean any soft ring pixels outside fig silhouette (halo) by clipping to dil(fig,1)
fig_alpha = cv2.GaussianBlur(fig_alpha, (0, 0), 0.6)

# ---------- 1) skin / face / neck ----------
skin = (R > B + 8) & (R > G + 3) & (V > 130) & (S >= 10) & (S <= 140)
skin_fig = skin & fig
# isolate head skin comp
head_roi = np.zeros((H, W), bool)
head_roi[230:540, 540:900] = True
sk_head = skin_fig & head_roi
er = cv2.erode(sk_head.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=1) > 0
nl, ll, sl, cl = cv2.connectedComponentsWithStats(er.astype(np.uint8), 8)
order = np.argsort(-sl[1:, cv2.CC_STAT_AREA]) + 1
face_lab, neck_lab = int(order[0]), int(order[1])
print("head skin comps:", [(int(sl[i, 4]), tuple(int(v) for v in sl[i, :4])) for i in order[:4]])
# assign every sk_head pixel to nearest eroded label (face vs neck) via distance transform
d_face = ndimage.distance_transform_edt(ll != face_lab)
d_neck = ndimage.distance_transform_edt(ll != neck_lab)
face_skin = sk_head & (d_face <= d_neck) & (yy < 500)
neck_skin = sk_head & ~face_skin & (yy >= 460) & (xx >= 640) & (xx <= 800)
face_skin = clean(face_skin, close=2)
neck_skin = clean(neck_skin, close=2)
# ears / stray exposed skin near head sides belong to face
ear_zone = head_roi & (yy >= 320) & (yy <= 470) & (((xx >= 545) & (xx <= 620)) | ((xx >= 830) & (xx <= 890)))
ears = skin_fig & ear_zone & ~face_skin & ~neck_skin
ears = clean(ears, close=2)
print("face skin px", int(face_skin.sum()), "neck px", int(neck_skin.sum()), "ears", int(ears.sum()))

# ---------- 2) face region (backing under hair, eyes, mouth) ----------
face_core = face_skin | ears
face_hull = hull_mask(face_core)
# extend backing under bangs/forehead and behind side hair, limited to head shape
head_back = dil(face_hull, 26) & fig & (yy >= 235) & (yy <= 475) & (xx >= 545) & (xx <= 890)
# keep natural head silhouette: intersect with wide head hull (face hull dilated, rounded)
head_back = clean(head_back, close=5)
face_region = (face_hull | head_back | ears) & fig
face_region &= (yy >= 230) & (yy <= 492)
# keep collar/coat pixels out of face: below y=455 only warm skin (or hidden backing strictly above collar)
navy_like = (B - R >= 10) & (S >= 22) & (V <= 170)
face_region &= ~(navy_like & (yy > 450) & ~skin)
face_region &= ~((yy > 470) & ~skin)
face_region &= ((yy <= 475) | face_skin | ears)

# ---------- 3) eyes ----------
hair_like_pre = (((V >= 120) & (S <= 58) & (np.abs(B - R) <= 22)) |
                 ((V < 120) & (S <= 55) & (np.abs(B - R) <= 15)))
iris_vis = (B - R >= 12) & (S >= 14) & (V >= 50) & (V <= 248) & fig
eye_cfg = {
    # side suffix: l = character LEFT = viewer RIGHT; r = character RIGHT = viewer LEFT
    "r": dict(cx=650.5, cy=358.0, rx=27.5, ry=17.5, icx=650.5, icy=356.0, irx=27.5, iry=22.5,
              zx=646, zy=355, zrx=56, zry=30, lx=644, ly=344, lrx=56, lry=19,
              opening=[(609,350),(618,343),(632,338),(650,336),(670,338),(684,343),(694,350),
                       (692,357),(684,367),(672,376),(656,381),(640,380),(626,373),(616,364)]),
    "l": dict(cx=791.0, cy=355.5, rx=27.5, ry=18.5, icx=791.0, icy=354.0, irx=27.5, iry=23.5,
              zx=796, zy=353, zrx=54, zry=30, lx=797, ly=343, lrx=52, lry=19,
              opening=[(755,350),(762,341),(776,335),(792,333),(812,336),(828,341),(842,350),
                       (836,357),(822,366),(808,372),(792,375),(776,372),(764,364),(756,357)]),
}
eyes = {}
for side, c in eye_cfg.items():
    zone = ell(c["zx"], c["zy"], c["zrx"], c["zry"])
    izone = ell(c["cx"], c["cy"], c["rx"] + 3, c["ry"] + 3)
    # visible iris comp containing iris center
    vis = clean(iris_vis & izone, close=2)
    vis = largest_comp(vis) if vis.any() else vis
    vis = fill_holes(vis, max_area=400)
    # full iris ellipse (hidden part under lash / lid)
    iris_full = ell(c["icx"], c["icy"], c["irx"], c["iry"]) & fig
    iris_mask = iris_full | vis
    iris_mask = clean(iris_mask, close=2)
    # iris rgb: original where visible, nearest iris color elsewhere
    valid_iris = vis
    iris_rgb = np.where(valid_iris[..., None], rgb, nearest_fill(valid_iris, rgb)).astype(np.uint8)
    # lash: dark pixels in upper lash zone, excluding iris
    lzone = ell(c["lx"], c["ly"], c["lrx"], c["lry"])
    lash_dark = (V < 168) & (S <= 85) & fig
    lash_mask = clean(lash_dark & lzone & ~iris_mask, close=2)
    # drop tiny specks, keep components >= 25 px
    lash_mask = keep_big(lash_mask, 25)
    # sclera: geometric eye-opening polygon traced from source, minus lash, plus full iris footprint
    opening_pts = c["opening"]
    om = np.zeros((H, W), np.uint8)
    cv2.fillPoly(om, [np.array(opening_pts, np.int32)], 1)
    eye_open = om.astype(bool)
    skin_strict = (R - B >= 15) & (R >= G + 5) & (V >= 150)
    sclera_real = eye_open & ~lash_mask & ~skin_strict & ~hair_like_pre & fig & (V >= 150)
    sclera_mask = (sclera_real | iris_full) & zone & ~lash_mask & fig
    sclera_mask = clean(sclera_mask, close=2)
    # color sclera: cool off-white with top shadow gradient
    sclera_rgb = np.zeros((H, W, 3), np.uint8)
    g = np.clip((c["cy"] - yy) / max(c["ry"], 1), 0, 1).astype(np.float32)
    for ch, base in enumerate((246, 247, 250)):
        sclera_rgb[..., ch] = np.clip(base * (1 - 0.09 * g), 0, 255).astype(np.uint8)
    eyes[side] = dict(sclera=sclera_mask, sclera_rgb=sclera_rgb, iris=iris_mask, iris_rgb=iris_rgb,
                      lash=lash_mask, lash_rgb=rgb)
    print(side, "iris", int(iris_mask.sum()), "sclera", int(sclera_mask.sum()), "lash", int(lash_mask.sum()),
          "iris_vis", int(vis.sum()), "bbox_vis", cv2.boundingRect(vis.astype(np.uint8)) if vis.any() else None)

eye_all = np.zeros((H, W), bool)
for e in eyes.values():
    eye_all |= e["sclera"] | e["iris"] | e["lash"]

# ---------- 4) mouth ----------
mouth_box = (xx >= 688) & (xx <= 756) & (yy >= 428) & (yy <= 452)
mouth_seed = fig & mouth_box & (V < 230) & (S >= 8) & ((R - B) >= 0)
mouth_mask = clean(mouth_seed, close=2)
mouth_mask = keep_big(mouth_mask, 8)
mouth_mask = clean(mouth_seed, close=2)
mouth_mask = keep_big(mouth_mask, 8)
mb = cv2.boundingRect(mouth_mask.astype(np.uint8)) if mouth_mask.any() else (700, 438, 36, 6)
print("mouth bbox", mb)
mouth_rgb = rgb.copy()
mouth_mask &= fig

# ---------- 5) hairpins (headwear) + hair ----------
pin_roi = (xx >= 540) & (xx <= 650) & (yy >= 200) & (yy <= 305)
pin_blue = fig & pin_roi & (B > R + 25) & (S >= 60) & (V >= 80)
pin_blue = keep_big(clean(pin_blue, close=2), 30)
# expand to capsule incl dark outline via minAreaRect per comp
n, labp, statsp, _ = cv2.connectedComponentsWithStats(pin_blue.astype(np.uint8), 8)
pin_mask = np.zeros((H, W), bool)
for i in range(1, n):
    if statsp[i, 4] < 30:
        continue
    comp = (labp == i).astype(np.uint8)
    ys, xs = np.where(labp == i)
    pts = np.stack([xs, ys], 1).astype(np.int32)
    hh, ww, ang = cv2.minAreaRect(pts)
    (cxr, cyr), (rw, rh), ang = hh, ww, ang
    box = cv2.boxPoints(((cxr, cyr), (rw + 14, rh + 14), ang)).astype(np.int32)
    m = np.zeros((H, W), np.uint8)
    cv2.fillPoly(m, [box], 1)
    pin_mask |= m.astype(bool) & fig & pin_roi
pin_mask = clean(pin_mask, close=3)
print("pin px", int(pin_mask.sum()))

# hair mask (all hair as single front hair layer)
dark_strand = (V < 120) & (S <= 55) & (np.abs(B - R) <= 15) & ~((B > R + 10) & (S >= 30))
hair_light = (V >= 120) & (S <= 58) & (np.abs(B - R) <= 22)
head_zone = fig & (yy < 535) & ~skin & ~pin_mask & ~eye_all
hair_cand = (hair_light | (dark_strand & dil(hair_light, 2))) & head_zone
# exclude face center features & neck/collar center (no hair there; avoids coat outline leaks)
hair_cand &= ~((yy > 380) & (xx > 680) & (xx < 760))
n3, l3, s3, c3 = cv2.connectedComponentsWithStats(hair_cand.astype(np.uint8), 8)
order = np.argsort(-s3[1:, 4]) + 1
main_lab = int(order[0])
hair_mask = l3 == main_lab
# attach nearby hair strand comps (tips) within 4px of main hair
near = dil(hair_mask, 4)
for j in order[1:]:
    if s3[j, 4] >= 25 and (l3 == j)[near].any():
        cm = l3 == j
        if V[cm].mean() >= 130:  # skip dark collar/zipper fragments
            hair_mask |= cm
# trim stray dark whiskers below inner hair tips near collar (x 600-680 / 760-840, y > 486)
hair_mask &= ~((yy > 486) & (((xx >= 600) & (xx <= 680)) | ((xx >= 760) & (xx <= 840))))
hair_mask = clean(hair_mask, close=3)
# fill pinholes (not pin area, not eye area)
hair_mask = fill_holes(hair_mask | pin_mask, max_area=60) & ~pin_mask
# remove hair mask pixels that are coat navy (defensive)
navy = (B - R >= 12) & (S >= 28) & (V <= 160) & fig
hair_mask &= ~(navy & (yy > 480))
# hair rgb: original; under pins fill with nearest hair color
valid_hair = hair_mask & ~pin_mask
hair_rgb = np.where(valid_hair[..., None], rgb, nearest_fill(valid_hair, rgb)).astype(np.uint8)
hair_mask_full = hair_mask | (pin_mask & (yy < 310))
# ensure pin underlay hair exists
under_pin = pin_mask & ~hair_mask
hair_mask_full |= under_pin
hair_rgb = np.where((pin_mask)[..., None] & ~hair_mask[..., None], nearest_fill(valid_hair, rgb), hair_rgb)
print("hair px", int(hair_mask_full.sum()))

# ---------- 6) face finalize ----------
# smooth skin fill model for hidden parts (fill under hair / eyes / mouth)
face_keep = face_region & fig & skin & ~eye_all & ~mouth_mask & ~pin_mask
fill_seed = face_keep & (S <= 90) & (V >= 170)
_w = fill_seed.astype(np.float32)
_wm = cv2.GaussianBlur(_w, (0, 0), 16)
_base = np.zeros((H, W, 3), np.float32)
for _c in range(3):
    _num = cv2.GaussianBlur(rgb[..., _c].astype(np.float32) * _w, (0, 0), 16)
    _base[..., _c] = _num / np.maximum(_wm, 1e-6)
_med = np.median(rgb[fill_seed], axis=0) if fill_seed.any() else np.array([245, 222, 217], np.float32)
_base[_wm < 0.02] = _med
face_fill_rgb = np.clip(_base, 0, 255).astype(np.uint8)
# face rgb: keep original visible skin pixels (nose line / cheek outline etc), replace hidden area by fill
lines_keep = (face_region & fig & ~skin & ~eye_all & ~mouth_mask & ~pin_mask & ~hair_mask_full
              & (yy >= 340) & dil(face_hull, 3) & ~navy_like)
face_keep_all = face_region & fig & ~eye_all & ~mouth_mask & ~pin_mask & ~hair_mask_full & (skin | ears | lines_keep)
face_rgb = np.where(face_keep_all[..., None], rgb, face_fill_rgb).astype(np.uint8)
# anti-alias boundary pixels blend? keep crisp masks
face_mask = face_region & fig

# ---------- 7) neck finalize ----------
neck_mask = neck_skin.copy()
# extend upward under chin and downward under collar
neck_ext = dil(neck_mask, 14) & face_region
neck_mask_ext = neck_mask | neck_ext
valid_neck = neck_mask & (S <= 120) & (V >= 150)
neck_fill = nearest_fill(valid_neck, rgb) if valid_neck.any() else rgb.copy()
neck_rgb = np.where(valid_neck[..., None], rgb, neck_fill).astype(np.uint8)
neck_mask_ext &= fig

# ---------- 8) skirt (bottomwear) ----------
# center visible strip between coat flaps + below-coat hem band
navy_body = (B - R >= 12) & (S >= 28) & (V <= 165) & fig
dark_neutral = fig & (V < 135) & (B - R <= 12)
# skirt center strip: x 674..771, y 1010..1448
strip = (xx >= 672) & (xx <= 772) & (yy >= 1008) & (yy <= 1448)
skirt_center = dark_neutral & strip
# skirt below coat hem
below = (yy > 1442) & (yy <= 1542) & (xx >= 455) & (xx <= 975) & fig & (V < 150) & ~skin & ~((B - R >= 12) & (S >= 28))
skirt = skirt_center | below
skirt = clean(skirt, close=3)
skirt = largest_comp(skirt)
skirt = fill_holes(skirt, max_area=300)
# extend skirt up under shirt/coat a little (hidden)
skirt_ext = dil(skirt, 6) & (yy >= 1000) & (yy <= 1542) & fig & ~skin
skirt_mask = (skirt | skirt_ext) & fig
skirt_rgb = np.where(skirt[..., None], rgb, nearest_fill(skirt, rgb)).astype(np.uint8)
print("skirt px", int(skirt_mask.sum()), "bbox", cv2.boundingRect(skirt.astype(np.uint8)))

# ---------- 9) legs + boots ----------
boot_zone_l = (xx >= 520) & (xx <= 700) & (yy >= 2125)
boot_zone_r = (xx >= 735) & (xx <= 920) & (yy >= 2125)
boot_l = fig & boot_zone_l & ~skin  # character left = viewer right
boot_r = fig & boot_zone_r & ~skin
# correct side mapping: character left = viewer right (x>720)
boot_char_l = fig & boot_zone_r & ~skin
boot_char_r = fig & boot_zone_l & ~skin
# whole leg silhouette below skirt (skin + boots + dark outlines), split by character side
# visible area starts below skirt hem (y >= 1500); hidden extension only inside leg columns under skirt
leg_l_core = fig & (yy >= 1510) & (xx > 720) & ~skirt_mask & ~navy_body
leg_r_core = fig & (yy >= 1510) & (xx <= 720) & ~skirt_mask & ~navy_body
leg_l_core = clean(leg_l_core, close=2)
leg_r_core = clean(leg_r_core, close=2)
# hidden extension under skirt, limited to leg columns
cols_l = (xx >= 760) & (xx <= 922)
cols_r = (xx >= 520) & (xx <= 684)
ext_l = dil(leg_l_core, 10) & (yy >= 1450) & (yy <= 1515) & cols_l & fig & ~skirt_mask & ~navy_body
ext_r = dil(leg_r_core, 10) & (yy >= 1450) & (yy <= 1515) & cols_r & fig & ~skirt_mask & ~navy_body
leg_l_mask = clean((leg_l_core | ext_l) & fig & ~skirt_mask & ~navy_body, close=2)
leg_r_mask = clean((leg_r_core | ext_r) & fig & ~skirt_mask & ~navy_body, close=2)
valid_l = leg_l_core & (skin_fig | (yy >= 2120))
valid_r = leg_r_core & (skin_fig | (yy >= 2120))
leg_l_rgb = np.where(leg_l_core[..., None], rgb, nearest_fill(valid_l, rgb)).astype(np.uint8)
leg_r_rgb = np.where(leg_r_core[..., None], rgb, nearest_fill(valid_r, rgb)).astype(np.uint8)
print("leg-l px", int(leg_l_mask.sum()), "leg-r px", int(leg_r_mask.sum()))

# ---------- 10) topwear (coat + shirt + hands + collar underlay behind head/neck) ----------
body_domain = fig & (yy >= 468) & ~skirt_mask & ~leg_l_mask & ~leg_r_mask
# visible cloth: exclude face and merged neck wedge (they belong to the face/head layer)
topwear_keep = body_domain & ~face_region & ~neck_mask_ext
topwear_keep |= (fig & (yy >= 468) & navy_like & (yy <= 1460) & ~skirt_mask & ~leg_l_mask & ~leg_r_mask & ~(face_region & skin) & ~neck_mask_ext)
# hair overlays coat -> fill coat under hair
hair_ov = hair_mask_full & topwear_keep
# collar underlay: keep solid cloth behind the whole head-bottom / neck / collar-top zone so head
# rotation never opens transparent gaps (e.g. between hair tips and collar); the head layers hide it in neutral pose
union_head = fig | hair_mask_full | face_region | neck_mask_ext | topwear_keep
underlay_zone = np.zeros((H, W), bool)
underlay_zone[430:545, 520:920] = True
underlay_core = clean(union_head & underlay_zone, close=15)
underlay_core = fill_holes(underlay_core, max_area=6000)
underlay_fill = underlay_core & ~topwear_keep & (yy >= 445)
topwear_mask = topwear_keep | underlay_fill | hair_ov
hands = skin_fig & body_domain & (yy >= 1300) & (yy <= 1500) & ((xx < 520) | (xx > 940))
valid_cloth = topwear_keep & ~hair_ov & ~pin_mask & ~hands
tw_fill = nearest_fill(valid_cloth, rgb)
topwear_rgb = np.where((topwear_keep & ~hair_ov)[..., None], rgb, tw_fill).astype(np.uint8)
# smooth cloth underlay under hair tips / neck zone (Gaussian colour model -> no spikes when head moves)
cloth_seed = topwear_keep & ~hair_ov & ~pin_mask & ~hands & ~((V >= 140) & (np.abs(B - R) <= 12))
if cloth_seed.any():
    _wc = cloth_seed.astype(np.float32)
    _wm = cv2.GaussianBlur(_wc, (0, 0), 18)
    _basec = np.zeros((H, W, 3), np.float32)
    for _ch in range(3):
        _num = cv2.GaussianBlur(rgb[..., _ch].astype(np.float32) * _wc, (0, 0), 18)
        _basec[..., _ch] = _num / np.maximum(_wm, 1e-6)
    _medc = np.median(rgb[cloth_seed], axis=0)
    _basec[_wm < 0.02] = _medc
    fillc = np.clip(_basec, 0, 255).astype(np.uint8)
    fill_mask = hair_ov | underlay_fill
    topwear_rgb = np.where(fill_mask[..., None], fillc, topwear_rgb).astype(np.uint8)
# underlay fill uses collar navy only (avoid light shirt/zipper bleeding into the gap backing)
collar_seed = topwear_keep & (yy >= 470) & (yy <= 580) & navy_like & ~hair_ov & ~pin_mask & ~hands & ~skin
if collar_seed.any():
    _wn = collar_seed.astype(np.float32)
    _wmn = cv2.GaussianBlur(_wn, (0, 0), 24)
    _nv = np.zeros((H, W, 3), np.float32)
    for _ch in range(3):
        _nv[..., _ch] = cv2.GaussianBlur(rgb[..., _ch].astype(np.float32) * _wn, (0, 0), 24) / np.maximum(_wmn, 1e-6)
    _medn = np.median(rgb[collar_seed], axis=0)
    _nv[_wmn < 0.02] = _medn
    navy_fill = np.clip(_nv, 0, 255).astype(np.uint8)
    topwear_rgb = np.where(underlay_fill[..., None], navy_fill, topwear_rgb).astype(np.uint8)
# restore original hand pixels
topwear_rgb = np.where(hands[..., None], rgb, topwear_rgb)
topwear_mask |= hands
print("topwear px", int(topwear_mask.sum()))

# ---------- 11) compose layers & PSD ----------
# Merge neck into the face layer so chin + neck deform as ONE head unit (no head/neck split).
head_mask = face_mask | neck_mask_ext
face_merged_rgb = face_rgb.copy()
neck_only = neck_mask_ext & ~face_mask
face_merged_rgb = np.where(neck_only[..., None], neck_rgb, face_merged_rgb).astype(np.uint8)
layer_list = [
    ("leg-l", leg_l_rgb, leg_l_mask, 1.0),
    ("leg-r", leg_r_rgb, leg_r_mask, 1.0),
    ("bottomwear", skirt_rgb, skirt_mask, 1.0),
    ("topwear", topwear_rgb, topwear_mask, 1.0),
    ("face", face_merged_rgb, head_mask, 1.0),
]
for side in ("r", "l"):
    e = eyes[side]
    layer_list.append((f"eyewhite-{side}", e["sclera_rgb"], e["sclera"], 1.0))
    layer_list.append((f"irides-{side}", e["iris_rgb"], e["iris"], 1.0))
    layer_list.append((f"eyelash-{side}", e["lash_rgb"], e["lash"], 1.0))
layer_list.append(("mouth", mouth_rgb, mouth_mask, 1.0))
layer_list.append(("front hair", hair_rgb, hair_mask_full, 1.0))
layer_list.append(("headwear", rgb, pin_mask, 1.0))

# check residual coverage
cover = np.zeros((H, W), bool)
for _, _, m, _ in layer_list:
    cover |= m
resid = fig & ~cover
print("residual uncovered px", int(resid.sum()))

psd = PSDImage.new("RGBA", (W, H), color=(0, 0, 0, 0))
comps = []
for name, lrgb, mask, _ in layer_list:
    a = np.where(mask, np.round(fig_alpha * 255), 0).astype(np.uint8)
    arr = np.zeros((H, W, 4), np.uint8)
    arr[..., :3] = lrgb
    arr[..., 3] = a
    Image.fromarray(arr, "RGBA").save(PARTS / f"{name}.png")
    psd.append(PixelLayer.frompil(Image.fromarray(arr, "RGBA"), psd, name=name))
    comps.append((name, arr))
psd_path = OUT_DIR / "rei_layered.psd"
psd.save(psd_path)
print("saved", psd_path, "layers", [t[0] for t in layer_list])

# composite preview on white
comp = np.zeros((H, W, 4), np.float32)
for name, arr in comps:
    af = arr[..., 3:4].astype(np.float32) / 255.0
    comp[..., :3] = arr[..., :3].astype(np.float32) * af + comp[..., :3] * (1 - af)
    comp[..., 3:4] = af * 255 + comp[..., 3:4] * (1 - af)
comp_u8 = np.clip(comp, 0, 255).astype(np.uint8)
white = np.full((H, W, 3), 255, np.float32)
af = comp_u8[..., 3:4].astype(np.float32) / 255.0
comp_on_white = (comp_u8[..., :3].astype(np.float32) * af + white * (1 - af)).astype(np.uint8)
Image.fromarray(comp_on_white).save(QA / "composite.png")
# side-by-side compare
sbs = Image.new("RGB", (W, H // 2))
sbs.paste(Image.fromarray(rgb).resize((W // 2, H // 2)), (0, 0))
sbs.paste(Image.fromarray(comp_on_white).resize((W // 2, H // 2)), (W // 2, 0))
sbs.save(QA / "compare_ref_vs_composite.png")
# face zoom compare
cf = Image.new("RGB", (760, 420))
cf.paste(Image.fromarray(rgb).crop((520, 260, 900, 530)), (0, 0))
cf.paste(Image.fromarray(comp_on_white).crop((520, 260, 900, 530)), (380, 0))
cf.save(QA / "compare_face.png")
# layers sheet
thumbs = []
for name, lrgb, mask, _ in layer_list:
    a = np.where(mask, fig_alpha, 0.0)
    bgc = np.full((H, W, 3), 245, np.float32)
    t = (lrgb.astype(np.float32) * a[..., None] + bgc * (1 - a[..., None])).astype(np.uint8)
    im = Image.fromarray(t)
    im.thumbnail((220, 390))
    canvas = Image.new("RGB", (240, 420), (230, 232, 238))
    canvas.paste(im, ((240 - im.width) // 2, 6))
    ImageDraw.Draw(canvas).text((6, 400), name, fill=(20, 20, 30))
    thumbs.append(canvas)
cols = 5
rows = (len(thumbs) + cols - 1) // cols
sheet = Image.new("RGB", (240 * cols, 420 * rows), (210, 214, 222))
for i, t in enumerate(thumbs):
    sheet.paste(t, ((i % cols) * 240, (i // cols) * 420))
sheet.save(QA / "layers_sheet.png")
# coverage report per layer
rep = {}
for name, lrgb, mask, _ in layer_list:
    if mask.any():
        ys, xs = np.where(mask)
        rep[name] = dict(px=int(mask.sum()), bbox=[int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())])
(QA / "layers_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1))
print("done")
