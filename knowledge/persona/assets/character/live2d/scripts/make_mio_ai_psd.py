#!/usr/bin/env python3
"""Build a PSD2Live-friendly layered PSD from the AI-generated Mio prototype illustration.

Input: the single flat illustration (1440x2560 RGB, white background, watermark bottom-right).
Output: 12ish-layer PSD (topwear / neck / face / eyewhite-{r,l} / irides-{r,l} / eyelash-{r,l} /
mouth / glasses / front hair) + composite.png + layers_sheet.png + debug masks.

Usage: python3 make_mio_ai_psd.py [--out DIR] [--src PATH] [--debug]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer
from scipy import ndimage

ROOT = Path(__file__).resolve().parents[6]
SRC = ROOT / ".agent/data/media/characters/cast_ai/mio/prompts/raw/prototype-mio-img2img-01.png"


def clean(mask, close=0, open_=0):
    m = mask.astype(np.uint8) * 255
    if close:
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (close, close)))
    if open_:
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (open_, open_)))
    return m > 127


def dil(mask, r):
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    return cv2.dilate(mask.astype(np.uint8) * 255, k) > 127


def ero(mask, r):
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    return cv2.erode(mask.astype(np.uint8) * 255, k) > 127


def largest_comp(mask, min_area=1):
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    if n <= 1:
        return mask.copy()
    best, best_area = 0, 0
    for i in range(1, n):
        a = stats[i, cv2.CC_STAT_AREA]
        if a > best_area and a >= min_area:
            best, best_area = i, a
    return lab == best if best else np.zeros_like(mask)


def hull_mask(mask):
    pts = np.argwhere(mask)
    if len(pts) < 3:
        return mask.copy()
    hull = cv2.convexHull(pts[:, ::-1].astype(np.int32))
    m = np.zeros(mask.shape, np.uint8)
    cv2.fillConvexPoly(m, hull, 1)
    return m.astype(bool)


def fill_holes(mask, max_area=400):
    inv = ~mask
    n, lab, stats, _ = cv2.connectedComponentsWithStats(inv.astype(np.uint8), 4)
    H, W = mask.shape
    out = mask.copy()
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if area <= max_area and x > 0 and y > 0 and x + w < W and y + h < H:
            out |= (lab == i)
    return out


def nearest_fill(valid, src_rgb):
    if not valid.any():
        return src_rgb.copy()
    ind = ndimage.distance_transform_edt(~valid, return_distances=False, return_indices=True)
    return src_rgb[ind[0], ind[1]]


def smooth_fill(seed_mask, rgb, sigma=14, fallback=None):
    w = seed_mask.astype(np.float32)
    wm = cv2.GaussianBlur(w, (0, 0), sigma)
    base = np.zeros(rgb.shape, np.float32)
    for c in range(3):
        num = cv2.GaussianBlur(rgb[..., c].astype(np.float32) * w, (0, 0), sigma)
        base[..., c] = num / np.maximum(wm, 1e-6)
    if fallback is None:
        fallback = np.median(rgb[seed_mask], axis=0) if seed_mask.any() else np.array([247, 228, 214], np.float32)
    base[wm < 0.02] = fallback
    return np.clip(base, 0, 255).astype(np.uint8)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(SRC))
    ap.add_argument("--out", default="/tmp/mio_live2d/psd")
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args()
    OUT = Path(args.out)
    OUT.mkdir(parents=True, exist_ok=True)

    rgb = np.array(Image.open(args.src).convert("RGB"))
    H, W = rgb.shape[:2]
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    Hh, S, V = [hsv[..., i].astype(np.int16) for i in range(3)]
    R, G, B = [rgb[..., i].astype(np.int16) for i in range(3)]
    yy, xx = np.mgrid[0:H, 0:W]

    def ell(cx, cy, rx, ry, deg=0.0):
        t = np.deg2rad(deg)
        dx, dy = xx - cx, yy - cy
        u = dx * np.cos(t) + dy * np.sin(t)
        v = -dx * np.sin(t) + dy * np.cos(t)
        return (u / rx) ** 2 + (v / ry) ** 2 <= 1.0

    # ---------- 1) alpha: white background removal ----------
    bgc = ((V >= 220) & (S <= 22)).astype(np.uint8) * 255
    ff = np.zeros((H + 2, W + 2), np.uint8)
    for seed in [(0, 0), (W - 1, 0), (0, H - 1), (W - 1, H - 1), (W // 2, 0)]:
        if bgc[seed[1], seed[0]]:
            cv2.floodFill(bgc, ff, seed, 128)
    bg = bgc == 128
    # enclosed near-white background gaps between hair/arms (large white islands)
    white = ((V >= 222) & (S <= 22)).astype(np.uint8)
    nw, labw, statsw, _ = cv2.connectedComponentsWithStats(white, 4)
    for i in range(1, nw):
        if statsw[i, cv2.CC_STAT_AREA] >= 1400:
            bg |= (labw == i)
    alpha = ~bg
    # watermark text on white background (bottom-right): kill residual light-gray pixels
    wm_text_zone = (xx >= 1190) & (yy >= 2420)
    alpha &= ~(wm_text_zone & (S <= 32) & (V >= 150))
    alpha = largest_comp(clean(alpha, close=3), min_area=5000)
    # fill tiny interior holes caused by near-white highlights enclosed in the figure
    alpha = fill_holes(alpha, max_area=200)
    # watermark star logo straddling the right hand: restore hand silhouette under the star
    wm_star_box = (xx >= 1070) & (xx <= 1205) & (yy >= 2425) & (yy <= 2545)
    closed_a = clean(alpha, close=61)
    star_restore = closed_a & ~alpha & wm_star_box
    # only restore pixels close to the hand (connected to existing alpha within the box)
    star_restore = largest_comp(star_restore | (alpha & wm_star_box))
    star_restore = star_restore & ~alpha & wm_star_box
    alpha |= star_restore
    wm_restore_mask = star_restore.copy()

    # ---------- 2) glasses geometry (needed to exclude from hair) ----------
    LENS_L = (634, 489, 86, 66, -6)    # viewer-left lens
    LENS_R = (843, 453, 84, 57, -16)   # viewer-right lens
    IRIS = {
        "r": (636, 479, 40, 37, -8),   # viewer-left eye = character's right eye
        "l": (850, 431, 38, 38, -12),  # viewer-right eye = character's left eye
    }
    EYE_ZONE = {
        "r": (632, 481, 71, 42, -8),
        "l": (849, 432, 68, 42, -12),
    }
    iris_masks = {k: ell(*v) for k, v in IRIS.items()}
    iris_all = iris_masks["r"] | iris_masks["l"]

    def lens_r(v):
        cx, cy, rx, ry, deg = v
        t = np.deg2rad(deg)
        dx, dy = xx - cx, yy - cy
        u = dx * np.cos(t) + dy * np.sin(t)
        vv = -dx * np.sin(t) + dy * np.cos(t)
        return np.sqrt((u / rx) ** 2 + (vv / ry) ** 2)

    rl, rr = lens_r(LENS_L), lens_r(LENS_R)
    lens_ring = ((rl >= 0.89) & (rl <= 1.11)) | ((rr >= 0.89) & (rr <= 1.11))
    bridge = (xx >= 700) & (xx <= 770) & (yy >= 438) & (yy <= 478) & (np.abs(yy - (455 + 0.0008 * (xx - 735) ** 2)) < 12)
    temple_l = (xx >= 526) & (xx <= 566) & (yy >= 455) & (yy <= 500)
    temple_r = (xx >= 918) & (xx <= 970) & (yy >= 385) & (yy <= 425)
    glasses_roi = (lens_ring | bridge | temple_l | temple_r) & alpha & ~dil(iris_all, 2)
    # frame line is dark, mid saturation; keep only thin line structures (drop thick brows/lashes blobs)
    dark = (V < 185) & (S >= 18) & (S <= 180)
    dist = cv2.distanceTransform(dark.astype(np.uint8), cv2.DIST_L2, 3)
    thin = (dist > 0) & (dist <= 4.5)
    frame_raw = glasses_roi & dark & thin
    frame_mask = clean(frame_raw, close=3)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(frame_mask.astype(np.uint8), 8)
    keep = np.zeros_like(frame_mask)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= 18:
            keep |= (lab == i)
    frame_mask = keep
    # remove frame pixels from hair consideration
    frame_halo = dil(frame_mask, 2)

    # ---------- 3) skin masks ----------
    skin = alpha & (Hh >= 2) & (Hh <= 28) & (S >= 12) & (S <= 155) & (V >= 135)
    skin_clean = clean(skin, close=3)

    # ---------- 4) hair mask ----------
    hair_purple = (Hh >= 116) & (Hh <= 168) & (S >= 14) & (V >= 30)
    hair_dark = (V < 165) & (B >= 0.64 * R) & (B >= G * 1.04) & (S >= 45)
    hair_raw = alpha & (hair_purple | hair_dark) & ~iris_all & ~frame_halo
    hair_raw = clean(hair_raw, close=5)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(hair_raw.astype(np.uint8), 8)
    hair_mask = np.zeros_like(hair_raw)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= 250:
            hair_mask |= (lab == i)
    # light silver/lavender hair highlights (low saturation, near-neutral/blue-ish) around hair
    eye_zone_all = ell(*EYE_ZONE["r"]) | ell(*EYE_ZONE["l"])
    light_hl = alpha & (V >= 135) & (S <= 60) & (B >= R * 0.93) & (np.abs(R - G) <= 30) & \
               dil(hair_mask, 6) & ~iris_all & ~dil(eye_zone_all, 6) & ~frame_mask
    hair_mask |= light_hl
    # absorb adjacent dark shadow pixels (glossy gray/black hair areas) not part of red dress/skin
    near_hair = dil(hair_mask, 5)
    dark_absorb = alpha & near_hair & (V < 140) & (B >= 0.55 * R) & (S >= 30) & ~frame_halo & ~skin_clean & ~iris_all
    hair_mask |= dark_absorb
    hair_mask = fill_holes(clean(hair_mask, close=5), max_area=500)
    # enclosed brown highlight patches near the crown are hair too
    crown_holes = fill_holes(hair_mask, max_area=4000) & (yy < 520)
    hair_mask |= crown_holes
    # head region (above collar): dark non-skin, non-eye, non-frame pixels are hair
    head_zone = (yy < 560) & alpha & ~(Hh >= 2) & (Hh <= 28) if False else (yy < 560) & alpha & ~skin_clean & ~iris_all & ~frame_mask
    hair_mask |= head_zone & (V < 150) & dil(hair_mask, 12)
    hair_mask &= alpha & ~iris_all

    # ---------- 5) face region ----------
    face_box = (xx >= 520) & (xx <= 965) & (yy >= 200) & (yy <= 712)
    face_skin = skin_clean & face_box & ~mouth_guess if False else skin_clean & face_box
    # drop neck comp and hands by geometry: keep comps with centroid in face box
    n, lab, stats, cent = cv2.connectedComponentsWithStats(face_skin.astype(np.uint8), 8)
    fcomp = np.zeros_like(face_skin)
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        cx, cy = cent[i]
        if area >= 250 and y < 700 and cy < 620:
            fcomp |= (lab == i)
    # also include upper chin/jaw pixels from the neck-connected comp above jawline
    jaw = skin_clean & (xx >= 600) & (xx <= 930) & (yy >= 600) & (yy <= 706)
    face_skin_all = fcomp | jaw
    face_hull = hull_mask(face_skin_all)
    face_hull = clean(face_hull, close=9)
    # dome under bangs + ear backing
    dome = ell(752, 430, 205, 250) & hair_mask & (yy < 440)
    ear_l = ell(556, 485, 42, 64) & hair_mask
    ear_r = ell(936, 470, 38, 60) & hair_mask
    face_region = (face_hull | dome | ear_l | ear_r) & alpha
    face_region = clean(face_region, close=5)
    face_region &= alpha

    # ---------- 6) neck ----------
    neck_zone = skin_clean & (xx >= 695) & (xx <= 900) & (yy >= 660) & (yy <= 815) & ~face_region
    neck_mask = largest_comp(clean(neck_zone, close=5))
    neck_ext = neck_mask | (dil(neck_mask, 14) & face_region & (yy >= 660))
    neck_ext &= alpha

    # ---------- 7) eyes ----------
    eyes = {}
    for side in ("r", "l"):
        zc = EYE_ZONE[side]
        zone = ell(*zc) & alpha & ~frame_mask
        iris = iris_masks[side] & alpha
        # iris rgb: original purple pixels; fill occluded parts from nearest visible iris
        valid_iris = iris & ~frame_mask & ~hair_mask & (V >= 60)
        # include dark iris rim pixels too (purple-ish or dark) as valid where not frame
        valid_iris |= iris & ~frame_mask & ~hair_mask & (S >= 40) & (V < 150) & (B > R * 0.7)
        iris_rgb = nearest_fill(valid_iris, rgb)
        iris_rgb = np.where(valid_iris[..., None], rgb, iris_rgb).astype(np.uint8)
        # lash: dark pixels in zone outside iris, excluding frame
        lash = zone & ~iris & ((V < 160) | ((Hh <= 25) & (S >= 70) & (V < 205))) & ~skin_bright if False else None
        skin_bright = (Hh >= 2) & (Hh <= 28) & (S >= 20) & (S <= 110) & (V >= 185)
        lash = zone & ~iris & ~frame_mask & (
            (V < 175) & ~((Hh >= 2) & (Hh <= 28) & (S >= 25) & (S <= 110) & (V >= 135))
            | ((Hh <= 30) & (S >= 55) & (V < 225))
        ) & ~((S <= 32) & (V >= 185))
        lash = clean(lash, close=3)
        lash = lash & zone & ~iris & ~frame_mask
        # sclera: full eye ellipse (including area under iris, like niji v9) minus lash;
        # PSD2Live's eye/fitted structure expects a complete eyewhite blob, not a ring
        sclera = zone & ~lash
        sclera = clean(sclera, close=2)
        sclera = sclera & zone & alpha
        sclera_rgb = np.full((H, W, 3), 247, np.uint8)
        sclera_rgb[..., 1] = 239
        sclera_rgb[..., 2] = 238
        vis_white = sclera & (S <= 30) & (V >= 195)
        shadow = np.clip((zc[1] - yy) / zc[3], 0, 1).astype(np.float32)
        for c, base in enumerate((247, 239, 238)):
            ch = (base * (1 - 0.10 * shadow)).astype(np.uint8)
            sclera_rgb[..., c] = np.where(vis_white, rgb[..., c], ch)
        eyes[side] = dict(sclera=sclera, sclera_rgb=sclera_rgb, iris=iris, iris_rgb=iris_rgb, lash=lash, zone=zone)
        print(side, "zone", int(zone.sum()), "sclera", int(sclera.sum()), "iris", int(iris.sum()), "lash", int(lash.sum()))
    eye_all = np.zeros((H, W), bool)
    for e in eyes.values():
        eye_all |= e["sclera"] | e["iris"] | e["lash"]

    # ---------- 8) mouth ----------
    mouth_box = (xx >= 700) & (xx <= 845) & (yy >= 585) & (yy <= 650)
    skin_like = (R >= 238) & (G >= 212) & (B >= 190) & (S <= 55)
    lip_dark = (V < 200) & (R > G + 15) & (S >= 40)
    lip_pink = (S >= 48) & (R >= 200) & (G <= 205) & (R > G + 30) & (B >= 150)
    mouth_raw = alpha & mouth_box & (lip_dark | lip_pink) & ~skin_like
    mouth_raw = clean(mouth_raw, close=5, open_=1)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mouth_raw.astype(np.uint8), 8)
    mouth_mask = np.zeros_like(mouth_raw)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= 30:
            mouth_mask |= (lab == i)
    if not mouth_mask.any():
        mouth_mask = ell(765, 616, 45, 16) & alpha
    mouth_mask = clean(mouth_mask, close=5) & mouth_box & alpha
    # fill the closed-mouth crescent: for every column take the vertical span between the lip line and lower lip
    mm = mouth_mask.copy()
    ys_all = np.where(mm.any(axis=0))[0]
    for x in range(720, 822):
        col = np.where(mm[:, x])[0]
        if len(col) >= 1 and (ys_all[0] <= x <= ys_all[-1] + 6):
            y0, y1 = col.min(), col.max()
            if y1 - y0 <= 40:
                mm[y0:y1 + 1, x] = True
    mouth_mask = clean(mm, close=3) & mouth_box & alpha
    mouth_mask = fill_holes(mouth_mask, max_area=60)
    mouth_rgb = rgb.copy()

    # ---------- 9) face pixels ----------
    face_keep = face_region & alpha & ~eye_all & ~mouth_mask & ~hair_mask & ~frame_mask
    face_skin_seed = face_keep & (Hh >= 2) & (Hh <= 28) & (S >= 15) & (S <= 110) & (V >= 190)
    face_fill = smooth_fill(face_skin_seed, rgb, sigma=14, fallback=np.median(rgb[face_skin_seed], axis=0))
    face_rgb = np.where(face_keep[..., None], rgb, face_fill).astype(np.uint8)
    # glasses frame kept on face too (under glasses layer) as original pixels
    face_rgb = np.where((frame_mask & face_region & alpha)[..., None], rgb, face_rgb).astype(np.uint8)

    # ---------- 10) neck pixels ----------
    neck_skin_ok = neck_mask & (S <= 150) & (V >= 120)
    neck_fill = nearest_fill(neck_skin_ok, rgb)
    neck_rgb = np.where(neck_skin_ok[..., None], rgb, neck_fill).astype(np.uint8)

    # ---------- 11) glasses layer ----------
    glasses_mask = frame_mask & alpha
    glasses_rgb = rgb.copy()

    # ---------- 12) topwear ----------
    other = hair_mask | face_region | neck_ext | eye_all | mouth_mask | glasses_mask
    topwear_visible = alpha & ~other
    # rest: fill under hair / underlay where hair overlaps body (y > 640) and leftover gaps
    under = (hair_mask | dil(hair_mask, 3)) & alpha & ~face_region & (yy > 660)
    under |= dil(neck_mask, 6) & ~neck_mask & alpha & ~face_region
    topwear_mask = topwear_visible | under
    cloth_valid = topwear_visible & ~((Hh >= 2) & (Hh <= 28) & (S >= 10) & (S <= 140) & (V >= 150) & (yy > 2300))
    # include hands' skin as original pixels; cloth fill source excludes hand skin
    hand_zone = (yy > 2300) & (Hh >= 2) & (Hh <= 28) & (S >= 8) & (S <= 140) & (V >= 120)
    cloth_src = topwear_visible & ~hand_zone & (R > B * 1.35) & (R > G * 1.35) & (V >= 35) & \
                ~((Hh >= 15) & (Hh <= 35) & (S <= 130) & (V >= 150))
    if not cloth_src.any():
        cloth_src = topwear_visible
    tw_fill = nearest_fill(cloth_src, rgb)
    topwear_rgb = np.where(topwear_visible[..., None], rgb, tw_fill).astype(np.uint8)
    # inpaint watermark star pixels restored over the right hand (Telea inside, nearest skin at edges)
    if wm_restore_mask.any():
        src_ok = topwear_visible & (Hh >= 0) & (Hh <= 25) & (S >= 25) & (V <= 240) & ~wm_restore_mask
        skin_fill = nearest_fill(src_ok, rgb)
        hand_valid = topwear_visible & ~wm_restore_mask & ~(wm_star_box & (V >= 228) & (S <= 45))
        skin_fill2 = nearest_fill(hand_valid, rgb)
        wm_pix = wm_star_box & (wm_restore_mask | ((V >= 232) & (S <= 48)))
        topwear_rgb = np.where(wm_pix[..., None], skin_fill2, topwear_rgb)
        wm_edge = wm_pix & ero(closed_a, 5)
        if wm_edge.any():
            inp = cv2.inpaint(topwear_rgb, wm_edge.astype(np.uint8) * 255, 5, cv2.INPAINT_TELEA)
            topwear_rgb = np.where(wm_edge[..., None], inp, topwear_rgb)
    # leftover alpha pixels not assigned to any layer -> topwear
    covered = topwear_mask | face_region | neck_ext | eye_all | mouth_mask | glasses_mask | hair_mask
    missing = alpha & ~covered
    if missing.any():
        topwear_mask |= missing
        topwear_rgb = np.where(missing[..., None], rgb, topwear_rgb)

    # ---------- build PSD ----------
    psd = PSDImage.new("RGBA", (W, H), color=(0, 0, 0, 0))
    records = []

    def add_layer(name, rgb_arr, mask):
        arr = np.zeros((H, W, 4), np.uint8)
        arr[..., :3] = rgb_arr
        arr[..., 3] = np.where(mask & alpha, 255, 0).astype(np.uint8)
        psd.append(PixelLayer.frompil(Image.fromarray(arr, "RGBA"), psd, name=name))
        records.append((name, arr))

    add_layer("topwear", topwear_rgb, topwear_mask)
    add_layer("neck", neck_rgb, neck_ext)
    add_layer("face", face_rgb, face_region)
    for side in ("r", "l"):
        e = eyes[side]
        add_layer(f"eyewhite-{side}", e["sclera_rgb"], e["sclera"])
        add_layer(f"irides-{side}", e["iris_rgb"], e["iris"])
        add_layer(f"eyelash-{side}", rgb, e["lash"])
    add_layer("mouth", mouth_rgb, mouth_mask)
    add_layer("glasses", glasses_rgb, glasses_mask)
    add_layer("front hair", rgb, hair_mask)
    psd_path = OUT / "mio_ai.psd"
    psd.save(psd_path)
    print("saved", psd_path)

    comp = np.zeros((H, W, 4), np.float32)
    for name, arr in records:
        af = arr[..., 3:4].astype(np.float32) / 255.0
        comp[..., :3] = arr[..., :3] * af + comp[..., :3] * (1 - af)
        comp[..., 3:4] = af * 255 + comp[..., 3:4] * (1 - af)
    Image.fromarray(np.clip(comp, 0, 255).astype(np.uint8), "RGBA").save(OUT / "composite.png")
    for name, arr in records:
        m = arr[..., 3] > 0
        if m.any():
            ys, xs = np.where(m)
            print(f"  {name:14s} area={int(m.sum()):8d} bbox=({xs.min()},{ys.min()})-({xs.max()},{ys.max()})")
    # layer thumbs
    thumbs = []
    for name, arr in records:
        im = Image.fromarray(arr, "RGBA")
        bg = Image.new("RGBA", im.size, (40, 44, 58, 255)); bg.alpha_composite(im)
        bg.thumbnail((220, 390))
        canvas = Image.new("RGBA", (240, 430), (22, 25, 35, 255)); canvas.paste(bg, ((240 - bg.width) // 2, 16))
        ImageDraw.Draw(canvas).text((8, 408), name, fill=(230, 235, 255, 255))
        thumbs.append(canvas)
    cols = 4; rows = (len(thumbs) + cols - 1) // cols
    sheet = Image.new("RGBA", (240 * cols, 430 * rows), (12, 14, 20, 255))
    for i, t in enumerate(thumbs):
        sheet.paste(t, ((i % cols) * 240, (i // cols) * 430))
    sheet.save(OUT / "layers_sheet.png")

    if args.debug:
        # overlay masks on downscaled image
        vis = (rgb.astype(np.float32) * 0.35).astype(np.uint8)
        vis[hair_mask] = (220, 80, 240)
        vis[face_region & ~hair_mask] = (250, 220, 120)
        vis[neck_ext & ~hair_mask] = (255, 170, 90)
        vis[topwear_mask & ~hair_mask] = (200, 60, 60)
        vis[frame_mask] = (0, 255, 120)
        vis[eye_all] = (80, 200, 255)
        vis[mouth_mask] = (255, 80, 160)
        vis[~alpha] = (0, 0, 0)
        Image.fromarray(vis).resize((W // 2, H // 2)).save(OUT / "dbg_overlay.png")
        # 1:1 crops of key regions
        for nm, (x0, y0, x1, y1) in {
            "eyes": (520, 350, 980, 590),
            "mouth": (620, 540, 900, 740),
            "face": (480, 180, 1020, 860),
            "hands": (1000, 2300, 1440, 2560),
            "left_hair": (0, 1000, 420, 2200),
        }.items():
            Image.fromarray(vis[y0:y1, x0:x1]).save(OUT / f"dbg_{nm}.png")
        # layer composite on dark bg for eyes/face crop
        compim = Image.fromarray(np.clip(comp, 0, 255).astype(np.uint8), "RGBA")
        dark = Image.new("RGBA", (W, H), (30, 34, 48, 255)); dark.alpha_composite(compim)
        dark.crop((480, 180, 1020, 860)).save(OUT / "dbg_comp_face.png")
    print("done")


if __name__ == "__main__":
    main()
