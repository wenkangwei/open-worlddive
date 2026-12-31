#!/usr/bin/env python3
"""Assemble Mio full-body Live2D layered PSD from 即梦-generated parts.

Parts sources:
  - parts_v2/{front_hair,topwear,face_clean_back_uh,eyewhite-*,irides-*,eyelash-*,mouth,glasses}.png
    (assembled/aligned from 即梦逐部件 raw: 01_front_hair / 02_topwear / 03_face / 04_eyes / 05_mouth / 06_glasses)
  - parts/raw/07_lower_body_raw.png (即梦生成下半身：酒红针织裙下摆 + 双腿 + 高跟鞋，纯绿底)

Canvas: 1440x5400 assembly -> downscaled 0.5 to 720x2700 final PSD.
Layers bottom->top:
  leg-l, leg-r, bottomwear(skirt hem), topwear(upper dress+hands, bottom faded for seamless blend),
  face, eyewhite-*, irides-*, eyelash-*, mouth, glasses, front hair
"""
from __future__ import annotations
import json, os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_k, "6")
from pathlib import Path
import numpy as np
import cv2
try:
    cv2.setNumThreads(6)
except Exception:
    pass
from PIL import Image, ImageDraw
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer

ROOT = Path(__file__).resolve().parents[6]
PROJ = ROOT / ".agent/data/media/characters/cast_ai/mio"
PV = PROJ / "parts_v2"
RAW = PROJ / "parts/raw"
OUT_PARTS = PROJ / "parts_full"
EXPORTS = PROJ / "exports"
QA = PROJ / "qa"
OUT_DIR = EXPORTS / "psd_full"
for d in (OUT_PARTS, EXPORTS, QA, OUT_DIR):
    d.mkdir(parents=True, exist_ok=True)

H0, W0 = 5400, 1440
G = 0.5
H, W = int(round(H0 * G)), int(round(W0 * G))

def place(arr, x=0, y=0):
    out = np.zeros((H0, W0, 4), np.uint8)
    h, w = arr.shape[:2]
    out[y:y + h, x:x + w] = arr
    return out

# ---------- 1) lower body part (green-screen key) ----------
rgb = np.array(Image.open(RAW / "07_lower_body_raw.png").convert("RGB")).astype(np.float32)
R, Gc, B = rgb[..., 0], rgb[..., 1], rgb[..., 2]
gbg = Gc - np.maximum(R, B)
alpha = np.clip((30.0 - gbg) / 20.0, 0, 1)
rgb_d = rgb.copy()
rgb_d[..., 1] = np.minimum(rgb_d[..., 1], np.maximum(rgb_d[..., 0], rgb_d[..., 2]) + 4)
m = (alpha > 0.5).astype(np.uint8)
n, lab, stats, _ = cv2.connectedComponentsWithStats(m, 8)
main = lab == (1 + int(np.argmax(stats[1:, 4])))
alpha = np.where(main, alpha, 0.0)
# kill watermark if inside bbox but outside figure comp (already excluded by main comp)
lower = np.zeros((2560, 1440, 4), np.uint8)
lower[..., :3] = np.clip(rgb_d, 0, 255).astype(np.uint8)
lower[..., 3] = np.clip(alpha * 255, 0, 255).astype(np.uint8)
Image.fromarray(lower, "RGBA").save(OUT_PARTS / "lower_body_keyed.png")

# scale lower body to match topwear bottom width (904 / 783) and anchor seam at y=2400
KL = 904.0 / 783.0
cx_src = 724.0
tx = 719.5 - cx_src * KL
ty = 2400.0
Ml = np.array([[KL, 0, tx], [0, KL, ty]], np.float32)
pm = lower[..., :3].astype(np.float32) * (lower[..., 3:4].astype(np.float32) / 255)
pmw = cv2.warpAffine(pm, Ml, (W0, H0), flags=cv2.INTER_LINEAR)
aw = cv2.warpAffine(lower[..., 3].astype(np.float32) / 255, Ml, (W0, H0), flags=cv2.INTER_LINEAR)
lower_w = np.zeros((H0, W0, 4), np.uint8)
lower_w[..., :3] = np.clip(pmw / np.maximum(aw[..., None], 1e-4), 0, 255).astype(np.uint8)
lower_w[..., 3] = np.clip(aw * 255, 0, 255).astype(np.uint8)
yy, xx = np.mgrid[0:H0, 0:W0]
hem_y = ty + 846 * KL
cx_w = tx + cx_src * KL
skirt = lower_w.copy(); skirt[..., 3] = np.where(yy <= hem_y, lower_w[..., 3], 0)
leg_l = lower_w.copy(); leg_l[..., 3] = np.where((yy >= hem_y - 4) & (xx >= cx_w), lower_w[..., 3], 0)
leg_r = lower_w.copy(); leg_r[..., 3] = np.where((yy >= hem_y - 4) & (xx < cx_w), lower_w[..., 3], 0)

# ---------- 2) topwear with bottom fade (dress only, keep hands opaque) ----------
tw = np.array(Image.open(PV / "topwear.png").convert("RGBA")).astype(np.float32)
fade = np.clip((2559 - np.arange(2560)[:, None]) / 160.0, 0, 1)
Rr, Gg, Bb = tw[..., 0], tw[..., 1], tw[..., 2]
skin = (Rr > 150) & (Rr > Bb + 18) & (Gg > 100)
tw[..., 3] = tw[..., 3] * np.where(skin, 1.0, fade)
tw_big = place(np.clip(tw, 0, 255).astype(np.uint8))


# ---------- 3) upper layers from parts_v2 ----------
layers = [("leg-l", leg_l), ("leg-r", leg_r), ("bottomwear", skirt), ("topwear", tw_big)]
for name, src in [
    ("face", "face_clean_back_uh.png"),
    ("eyewhite-r", "eyewhite-r.png"), ("irides-r", "irides-r.png"), ("eyelash-r", "eyelash-r.png"),
    ("eyewhite-l", "eyewhite-l.png"), ("irides-l", "irides-l.png"), ("eyelash-l", "eyelash-l.png"),
    ("mouth", "mouth.png"), ("glasses", "glasses.png"), ("front hair", "front_hair.png"),
]:
    arr = np.array(Image.open(PV / src).convert("RGBA"))
    if name == "front hair":
        # remove stray near-black body-silhouette outline arcs (thin, far from colored hair fill, near body)
        big = place(arr)
        a0 = big[..., 3] > 20
        mx = big[..., :3].max(axis=2)
        zone = cv2.dilate((tw_big[..., 3] > 30).astype(np.uint8),
                          cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (141, 141))) > 0
        seed = a0 & (mx >= 60)
        dist_fill = cv2.distanceTransform((~seed).astype(np.uint8), cv2.DIST_L2, 5)
        dark = a0 & (mx < 70)
        dist_dark = cv2.distanceTransform(dark.astype(np.uint8), cv2.DIST_L2, 5)
        kill = dark & zone & (dist_fill > 10.0) & (dist_dark <= 5.0)
        big[..., 3] = np.where(kill, 0, big[..., 3])
        print("front hair outline cleaned px", int(kill.sum()))
        layers.append((name, big))
        continue
    layers.append((name, place(arr)))

# ---------- 4) downscale premultiplied and save ----------
def downscale(arr):
    a = arr[..., 3].astype(np.float32) / 255.0
    pm = arr[..., :3].astype(np.float32) * a[..., None]
    pm_s = cv2.resize(pm, (W, H), interpolation=cv2.INTER_AREA)
    a_s = cv2.resize(a, (W, H), interpolation=cv2.INTER_AREA)
    out = np.zeros((H, W, 4), np.uint8)
    out[..., :3] = np.clip(pm_s / np.maximum(a_s[..., None], 1e-4), 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(a_s * 255, 0, 255).astype(np.uint8)
    return out

final_layers = [(n, downscale(a)) for n, a in layers]

psd = PSDImage.new("RGBA", (W, H), color=(0, 0, 0, 0))
for name, arr in final_layers:
    Image.fromarray(arr, "RGBA").save(OUT_PARTS / f"{name.replace(' ', '_')}.png")
    psd.append(PixelLayer.frompil(Image.fromarray(arr, "RGBA"), psd, name=name))
psd_path = OUT_DIR / "mio_fullbody.psd"
psd.save(psd_path)
print("saved", psd_path, [n for n, _ in final_layers])

# composite preview on white + compare halves
comp = np.zeros((H, W, 4), np.float32)
for name, arr in final_layers:
    af = arr[..., 3:4].astype(np.float32) / 255.0
    comp[..., :3] = arr[..., :3].astype(np.float32) * af + comp[..., :3] * (1 - af)
    comp[..., 3:4] = af * 255 + comp[..., 3:4] * (1 - af)
comp_u8 = np.clip(comp, 0, 255).astype(np.uint8)
white = np.full((H, W, 3), 255, np.float32)
af = comp_u8[..., 3:4].astype(np.float32) / 255.0
onw = (comp_u8[..., :3].astype(np.float32) * af + white * (1 - af)).astype(np.uint8)
Image.fromarray(onw).save(QA / "fullbody_composite.png")
Image.fromarray(comp_u8, "RGBA").save(QA / "fullbody_composite_rgba.png")
# face/seam crops
Image.fromarray(onw).crop((220, 70, 520, 420)).resize((600, 700)).save(QA / "fullbody_face_zoom.png")
Image.fromarray(onw).crop((100, 1080, 620, 1400)).save(QA / "fullbody_seam_zoom.png")
# layer sheet
thumbs = []
for name, arr in final_layers:
    a = arr[..., 3:4].astype(np.float32) / 255.0
    t = (arr[..., :3].astype(np.float32) * a + 245 * (1 - a)).astype(np.uint8)
    im = Image.fromarray(t); im.thumbnail((180, 675))
    cv = Image.new("RGB", (190, 700), (235, 237, 242)); cv.paste(im, ((190 - im.width) // 2, 4))
    ImageDraw.Draw(cv).text((6, 680), name, fill=(20, 20, 30)); thumbs.append(cv)
cols = 5; rows = (len(thumbs) + cols - 1) // cols
sheet = Image.new("RGB", (190 * cols, 700 * rows), (220, 224, 230))
for i, t in enumerate(thumbs): sheet.paste(t, ((i % cols) * 190, (i // cols) * 700))
sheet.save(QA / "fullbody_layers_sheet.png")

rep = {}
for name, arr in final_layers:
    ys, xs = np.where(arr[..., 3] > 20)
    rep[name] = dict(px=int(len(xs)), bbox=[int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())] if len(xs) else None)
(QA / "fullbody_layers_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1))
print("canvas", W, H, "done")
