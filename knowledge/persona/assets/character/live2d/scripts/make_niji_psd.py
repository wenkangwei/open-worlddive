#!/usr/bin/env python3
"""Build the final PSD2Live-friendly 12-layer PSD from the flat H1 illustration (v9).

Improvements over v5:
- face keeps original visible skin pixels (blush, nose shading, ears) and fills occluded
  eye/mouth/bang areas with smooth skin; extended under hair
- neck cleaned to skin pixels only (removes chin/hair dark outline), extended under face/hair
- topwear filled everywhere under hair/neck/pin using cloth-only colors (no skin/brown streaks)
- hair mask rejects hoodie/hood cloth near neck via polygon + bright-hair check
- eyes split into complete eyewhite + full iris + eyelash; unlocks PSD2Live eye/fitted modules
- mouth complete open cavity; hair filled under hairpin; single front hair layer avoids
  side-hair root seams in auto-rig (split layers are better done manually in Cubism)
- v9: preserve original pixels inside face (chin outline/nose/blush/ears), extend face into
  neck overlap + head/ear skin backing under hair, restore both bottom-corner hands in topwear
Deps: numpy, opencv-python, Pillow, psd_tools, scipy.
Input: .agent/data/media/concepts/2026-12-13/niji-h1.png
"""
import os
import sys
from pathlib import Path
import numpy as np
import cv2
from PIL import Image, ImageDraw
from scipy import ndimage
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer

SRC = Path(".agent/data/media/concepts/2026-12-13/niji-h1.png")
OUT_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/live2d_mcp_lab/niji_psd_v9")
OUT_DIR.mkdir(parents=True, exist_ok=True)

rgba = np.array(Image.open(SRC).convert("RGBA"))
rgb = rgba[..., :3].copy()
a = rgba[..., 3]
H, W = a.shape
alpha = a > 24
hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
Hh, S, V = [hsv[..., i].astype(np.int16) for i in range(3)]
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
        return mask
    i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    return lab == i

def ell(cx, cy, rx, ry):
    return (((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2) <= 1.0

def poly_mask(points):
    m = np.zeros((H, W), np.uint8)
    cv2.fillPoly(m, [np.array(points, np.int32)], 1)
    return m.astype(bool)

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

# ---------- 1) skin / face / neck ----------
skin_broad = alpha & (Hh >= 3) & (Hh <= 35) & (S >= 8) & (S <= 190) & (V >= 120)
skin_main = largest_comp(clean(skin_broad, close=3))
face_pts = skin_main & (yy <= 505) & (xx >= 330) & (xx <= 715)
face_hull = hull_mask(face_pts) & (yy <= 525) & alpha
face_hull = clean(face_hull, close=9)
face_region = face_hull.copy()
# smooth skin fill seed (visible clean face skin)
face_keep = alpha & face_region & skin_broad & ~((Hh <= 12) & (S >= 60))
face_skin_seed = face_keep & (S <= 90) & (V >= 170)

# neck (original skin only; extension under face/hair added later)
neck_mask = skin_main & (yy > 492) & (yy < 700) & (xx > 380) & (xx < 640) & ~face_hull
neck_skin_ok = (V >= 150) & (S <= 130) & (Hh >= 3) & (Hh <= 35)
neck_mask = largest_comp(clean(neck_mask & neck_skin_ok, close=3, open_=2))

# ---------- 2) mouth ----------
mouth_box = (xx >= 465) & (xx <= 585) & (yy >= 405) & (yy <= 500)
red = alpha & mouth_box & (((Hh <= 12) | (Hh >= 165)) & (S >= 45) & (V >= 60)) | (alpha & mouth_box & (V < 120))
n, lab, stats, cent = cv2.connectedComponentsWithStats(red.astype(np.uint8), 8)
mouth_mask = np.zeros((H, W), bool)
for i in range(1, n):
    x, y, w, h, area = stats[i]
    cx, cy = cent[i]
    if area > 150 and 475 <= cx <= 570 and 420 <= cy <= 490:
        mouth_mask |= (lab == i)
if not mouth_mask.any():
    mouth_mask = poly_mask([(485, 432), (548, 428), (560, 445), (552, 470), (515, 478), (488, 462)])
mouth_mask = clean(mouth_mask, close=5)
contours, _ = cv2.findContours((mouth_mask.astype(np.uint8) * 255), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
if contours:
    mm = np.zeros((H, W), np.uint8)
    cv2.drawContours(mm, contours, -1, 1, thickness=cv2.FILLED)
    mouth_mask = mm.astype(bool) & mouth_box & alpha
# smooth interior mouth fill color for completeness
mouth_fill = nearest_fill((mouth_mask & (S > 25)), rgb)
mouth_rgb = np.where(mouth_mask[..., None], rgb, mouth_fill).astype(np.uint8)

# ---------- 3) hairpin ----------
pin_box = (xx >= 570) & (xx <= 700) & (yy >= 120) & (yy <= 280)
pin_seed = alpha & pin_box & (Hh >= 82) & (Hh <= 115) & (S >= 65) & (V >= 105)
pin_hull = hull_mask(pin_seed) & pin_box & alpha
pin_mask = largest_comp(clean(dil(pin_hull, 1), close=5) & pin_box & alpha)

# ---------- 4) hair (strict colors, no purple cloth) ----------
warm_skin = (Hh >= 3) & (Hh <= 35) & (S >= 18) & (V >= 120)
hair_low = (V >= 185) & (S <= 80)
hair_pink = (((Hh >= 160) | (Hh <= 8)) & (S >= 25) & (S <= 150) & (V >= 195))
hair_cyan = ((Hh >= 88) & (Hh <= 118)) & (S >= 30) & (S <= 170) & (V >= 190)
hair_base = alpha & ~warm_skin & ~pin_mask & (hair_low | hair_pink | hair_cyan)
shirt_zone = (xx >= 460) & (xx <= 575) & (yy >= 610) & (yy <= 700)
hair_base &= ~(shirt_zone & (S <= 30) & (V >= 235))
seed_zone = (yy < 380) & (xx >= 250) & (xx <= 800)
n, lab, stats, _ = cv2.connectedComponentsWithStats(hair_base.astype(np.uint8), 8)
hair_mask = np.zeros((H, W), bool)
for i in range(1, n):
    x, y, w, h, area = stats[i]
    comp = lab == i
    if area >= 300 and (comp & seed_zone).sum() > 20:
        hair_mask |= comp
hair_dark = dil(hair_mask, 2) & alpha & (V < 150) & ~warm_skin & ~pin_mask
hair_dark = clean(hair_dark, open_=1) & dil(hair_mask, 3)
hair_mask |= hair_dark
hair_mask = clean(hair_mask, close=3)
hair_main = largest_comp(hair_mask)
hair_mask = hair_main | (hair_mask & dil(hair_main, 6))
# --- remove hoodie/hood cloth misclassified as hair near neck ---
polyL = np.array([(385, 485), (485, 510), (470, 610), (445, 645), (380, 640), (355, 590), (360, 520)], np.int32)
polyR = np.array([(560, 480), (645, 470), (665, 540), (640, 640), (585, 650), (555, 590), (552, 520)], np.int32)
hood_zone = np.zeros((H, W), np.uint8)
cv2.fillPoly(hood_zone, [polyL, polyR], 1)
hood_zone = hood_zone.astype(bool)
strong_hair = ((V >= 228) & (S <= 35)) | (((Hh >= 155) | (Hh <= 10)) & (S >= 25) & (V >= 205)) | ((Hh >= 88) & (Hh <= 118) & (S >= 30) & (V >= 195))
hair_base2 = hair_mask & ~(hood_zone & ~strong_hair)
near_hair = dil(hair_base2, 4)
hair_mask = hair_base2 | (hair_mask & hood_zone & ~strong_hair & near_hair)
# fill tiny pinholes in hair alpha (keep larger gaps)
inv = ~hair_mask
n2, lab2, stats2, _ = cv2.connectedComponentsWithStats(inv.astype(np.uint8), 4)
for i in range(1, n2):
    x, y, w, h, area = stats2[i]
    if area <= 80 and x > 0 and y > 0 and x + w < W and y + h < H:
        hair_mask |= (lab2 == i)
# hair color with fill under pin
valid_hair = hair_mask & ~pin_mask
hair_rgb = rgb.copy()
if valid_hair.any():
    hair_rgb = np.where((~valid_hair & hair_mask)[..., None], nearest_fill(valid_hair, rgb), rgb).astype(np.uint8)
# also fill pin area for hair under pin
pin_in_hair = pin_mask & alpha
hair_under_pin = pin_in_hair
hair_rgb = np.where(hair_under_pin[..., None], nearest_fill(valid_hair, rgb), hair_rgb).astype(np.uint8)
front_union_hair = hair_mask | pin_in_hair

# ---------- 5) eyes ----------
eye_specs = {
    "l": dict(cx=582, cy=333, rx=56, ry=45, ip=(578, 338, 34, 32)),
    "r": dict(cx=424, cy=374, rx=57, ry=46, ip=(425, 381, 33, 31)),
}
eyes = {}
skin_like_eye = (Hh >= 3) & (Hh <= 35) & (S >= 15) & (V >= 175)
for side, sp in eye_specs.items():
    zone = ell(sp["cx"], sp["cy"], sp["rx"], sp["ry"]) & alpha & ~hair_mask
    iris_ell = ell(*sp["ip"])
    # full iris ellipse (fill under hair bangs with nearest iris color)
    iris_mask = iris_ell & alpha
    valid_iris = iris_mask & ~hair_mask
    fill_iris = nearest_fill(valid_iris, rgb) if valid_iris.any() else rgb.copy()
    iris_rgb = np.where(valid_iris[..., None], rgb, fill_iris).astype(np.uint8)
    # lash: dark pixels in eye zone outside iris ellipse
    lash_mask = zone & ~iris_ell & ((V < 170) | ((Hh <= 35) & (S >= 55) & (V < 210)))
    lash_mask = clean(lash_mask, close=2)
    # visible eye white corners (strictly non-skin bright pixels)
    white = zone & ~iris_ell & ~lash_mask & ~skin_like_eye & (V >= 150)
    white = clean(white, close=2)
    # sclera layer = visible white + full iris area (hidden behind iris at rest) so eye structure fits
    sclera_mask = (white | iris_ell) & alpha & zone & ~lash_mask
    sclera_mask = clean(sclera_mask, close=3)
    # sclera color: off-white with subtle top shadow gradient
    sclera_rgb = np.zeros((H, W, 3), np.uint8)
    sclera_rgb[..., 0] = 248
    sclera_rgb[..., 1] = 240
    sclera_rgb[..., 2] = 238
    # top shadow blend
    shadow = np.clip((sp["cy"] - yy) / sp["ry"], 0, 1).astype(np.float32)
    for c, base in enumerate((248, 240, 238)):
        sclera_rgb[..., c] = np.clip(base * (1 - 0.10 * shadow), 0, 255).astype(np.uint8)
    eyes[side] = dict(sclera=sclera_mask, sclera_rgb=sclera_rgb, iris=iris_mask, iris_rgb=iris_rgb,
                      lash=lash_mask, outer=zone)
    print(side, 'sclera', int(sclera_mask.sum()), 'iris', int(iris_mask.sum()), 'lash', int(lash_mask.sum()))

eye_all = np.zeros((H, W), bool)
for e in eyes.values():
    eye_all |= e["sclera"] | e["iris"] | e["lash"]

# ---------- 6) finalize face ----------
# head / ears backing under hair so hair motion never exposes background
head_backing = dil(face_hull, 35) & alpha & hair_mask & (yy < 565)
# visible right ear (image right) and synthetic backing behind hair/left ear
ear_box_r = (xx >= 652) & (xx <= 716) & (yy >= 280) & (yy <= 402)
ear_pixels = alpha & ear_box_r & ~hair_mask
ear_backing = alpha & (ell(684, 342, 34, 54) | ell(322, 345, 32, 50)) & hair_mask & (yy < 450)
# face above neck: also overlap into neck top with original skin to avoid hard seam
neck_overlap = dil(face_hull, 12) & alpha & skin_main & (yy >= 480) & (yy <= 575) & ~mouth_mask & ~eye_all & ~hair_mask
face_region = face_region | head_backing | ear_pixels | ear_backing | neck_overlap
# preserve original pixels inside face (including chin outline, nose, blush, ears, neck overlap);
# only fill occluded eye/mouth/under-hair regions with smooth skin
face_keep = face_region & alpha & ~eye_all & ~mouth_mask & ~hair_mask & ~pin_mask
fill_seed = (face_skin_seed & ~eye_all & ~mouth_mask & ~hair_mask) | neck_mask
_w = fill_seed.astype(np.float32)
_wm = cv2.GaussianBlur(_w, (0, 0), 16)
_base = np.zeros((H, W, 3), np.float32)
for _c in range(3):
    _num = cv2.GaussianBlur(rgb[..., _c].astype(np.float32) * _w, (0, 0), 16)
    _base[..., _c] = _num / np.maximum(_wm, 1e-6)
_med = np.median(rgb[fill_seed], axis=0) if fill_seed.any() else np.array([247, 225, 212], np.float32)
_base[_wm < 0.02] = _med
face_fill_rgb = np.clip(_base, 0, 255).astype(np.uint8)
face_rgb = np.where(face_keep[..., None], rgb, face_fill_rgb).astype(np.uint8)
# neck extension: under face and under hair (hidden at rest)
neck_mask_ext = neck_mask | (dil(neck_mask, 16) & face_region) | (dil(neck_mask, 8) & hair_mask & (yy > 480))
valid_neck = neck_mask & ~face_region & neck_skin_ok
neck_fill = nearest_fill(valid_neck, rgb) if valid_neck.any() else rgb.copy()
neck_rgb = np.where(valid_neck[..., None], rgb, neck_fill).astype(np.uint8)

# ---------- 7) topwear complete ----------
topwear_domain = alpha & (yy > 480) & ~face_region & ~neck_mask & ~pin_mask & ~mouth_mask & ~eye_all
# add collar/hood backdrop behind neck (hidden under neck) and under chin edge
topwear_domain |= (dil(neck_mask, 30) & alpha & (yy > 455) & ~face_region & ~mouth_mask)
hair_halo = dil(hair_mask, 4)
warm_any = ((Hh <= 45) | (Hh >= 160)) & (S >= 20)
skin_any = skin_broad | ((Hh >= 3) & (Hh <= 35) & (S >= 8) & (V >= 70)) | warm_any
hair_like = hair_low | hair_pink | hair_cyan | hair_mask
shirt_ok = (xx >= 455) & (xx <= 580) & (yy >= 600) & (yy <= 700) & (S <= 35) & (V >= 225)
orig_cloth = topwear_domain & ~hair_halo & ~pin_mask & ~mouth_mask & ~eye_all & ~warm_any
# fill sources: visible non-hair cloth colors (keep white shirt)
valid_cloth = orig_cloth & ~hair_like
valid_cloth |= (shirt_ok & topwear_domain & ~hair_halo)
if not valid_cloth.any():
    valid_cloth = orig_cloth
tw_fill = nearest_fill(valid_cloth, rgb)
topwear_rgb = np.where(orig_cloth[..., None], rgb, tw_fill).astype(np.uint8)
topwear_mask = topwear_domain & ~pin_mask
# restore original hands (both bottom corners) which were excluded as warm skin from cloth fill
hand_skin = alpha & (yy > 1390) & (((xx < 95) & (xx >= 0)) | ((xx > 925) & (xx <= 1023))) & skin_broad
hand_restore = clean(dil(hand_skin, 2) & alpha & (yy > 1380) & ((xx < 105) | (xx > 915)) & ~hair_mask, close=2)
topwear_rgb = np.where(hand_restore[..., None], rgb, topwear_rgb).astype(np.uint8)
topwear_mask |= hand_restore

# ---------- 8) hair (single clean layer; pin underlay included) ----------
front_hair_mask = front_union_hair
front_hair_rgb = hair_rgb.copy()
# back/side hair layers are intentionally not split in the auto-rig input: PSD2Live's
# side-hair roots caused visible seams; do that split manually in Cubism if needed.
back_mask = np.zeros((H, W), bool)
back_rgb = rgb.copy()
side_l_mask = np.zeros((H, W), bool)
side_r_mask = np.zeros((H, W), bool)
side_l_rgb = rgb.copy()
side_r_rgb = rgb.copy()

# residual coverage
covered = topwear_mask | neck_mask_ext | face_region | mouth_mask | pin_mask | eye_all
for m in (front_hair_mask, side_l_mask, side_r_mask, back_mask):
    covered |= m
missing = alpha & ~covered
if missing.any():
    # put missing pixels into topwear (hidden by other parts mostly)
    topwear_mask |= missing
    topwear_rgb = np.where(missing[..., None], rgb, topwear_rgb)
print("residual uncovered:", int((alpha & ~(topwear_mask | neck_mask_ext | face_region | mouth_mask | pin_mask | eye_all | front_hair_mask | side_l_mask | side_r_mask | back_mask)).sum()))

# ---------- build PSD ----------
psd = PSDImage.new("RGBA", (W, H), color=(0, 0, 0, 0))
layer_records = []

def add_layer(name, rgb_arr, mask):
    arr = np.zeros((H, W, 4), np.uint8)
    arr[..., :3] = rgb_arr
    arr[..., 3] = np.where(mask & alpha, a, 0).astype(np.uint8)
    psd.append(PixelLayer.frompil(Image.fromarray(arr, "RGBA"), psd, name=name))
    layer_records.append((name, arr))

# draw order bottom -> top
add_layer("topwear", topwear_rgb, topwear_mask)
add_layer("neck", neck_rgb, neck_mask_ext)
add_layer("face", face_rgb, face_region)
for side in ("r", "l"):
    e = eyes[side]
    add_layer(f"eyewhite-{side}", e["sclera_rgb"], e["sclera"])
    add_layer(f"irides-{side}", e["iris_rgb"], e["iris"])
    add_layer(f"eyelash-{side}", rgb, e["lash"])
add_layer("mouth", mouth_rgb, mouth_mask)
add_layer("front hair", front_hair_rgb, front_hair_mask)
add_layer("headwear", rgb, pin_mask)

psd_path = OUT_DIR / "niji_h1_layered.psd"
psd.save(psd_path)
print("saved", psd_path, "layers:", [n for n, _ in layer_records])

# composite
comp = np.zeros((H, W, 4), np.float32)
for name, arr in layer_records:
    af = arr[..., 3:4].astype(np.float32) / 255.0
    comp[..., :3] = arr[..., :3] * af + comp[..., :3] * (1 - af)
    comp[..., 3:4] = af * 255 + comp[..., 3:4] * (1 - af)
Image.fromarray(np.clip(comp, 0, 255).astype(np.uint8), "RGBA").save(OUT_DIR / "composite.png")
# report
for name, arr in layer_records:
    m = arr[..., 3] > 0
    if m.any():
        ys, xs = np.where(m)
        print(f"  {name:14s} area={int(m.sum()):7d} bbox=({xs.min()},{ys.min()})-({xs.max()},{ys.max()})")
# thumbs
thumbs = []
for name, arr in layer_records:
    im = Image.fromarray(arr, "RGBA")
    bg = Image.new("RGBA", im.size, (35, 38, 50, 255)); bg.alpha_composite(im)
    bg.thumbnail((220, 330))
    canvas = Image.new("RGBA", (240, 370), (22, 25, 35, 255)); canvas.paste(bg, ((240 - bg.width) // 2, 20))
    ImageDraw.Draw(canvas).text((8, 350), name, fill=(230, 235, 255, 255))
    thumbs.append(canvas)
cols = 4; rows = (len(thumbs) + cols - 1) // cols
sheet = Image.new("RGBA", (240 * cols, 370 * rows), (12, 14, 20, 255))
for i, t in enumerate(thumbs):
    sheet.paste(t, ((i % cols) * 240, (i // cols) * 370))
sheet.save(OUT_DIR / "layers_sheet.png")
print("done")
