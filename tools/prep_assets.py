"""Copy the generative_agents pixel-art assets used by the world renderer.

Reads (never writes) the generative_agents source tree and produces
web/assets/{tiles,sprites,chars}. Re-run after changing sprite choices.
"""
import os
import shutil
from collections import deque

from PIL import Image

GA = "/Users/<user>/workspace/generative_agents/environment/frontend_server/static_dirs/assets"
V3 = f"{GA}/the_ville/visuals/map_assets/v3"
TS = f"{GA}/the_ville/visuals/map_assets/cute_rpg_word_VXAce/tilesets"
CHARS = f"{GA}/characters/original"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = f"{ROOT}/web/assets"

TILES_OUT = f"{OUT}/tiles"
SPRITES_OUT = f"{OUT}/sprites"
CHARS_OUT = f"{OUT}/chars"


def components(img):
    w, h = img.size
    px = img.load()
    seen = bytearray(w * h)
    comps = []
    for y in range(h):
        for x in range(w):
            if px[x, y][3] > 8 and not seen[y * w + x]:
                q = deque([(x, y)])
                seen[y * w + x] = 1
                pts = []
                x0 = x1 = x
                y0 = y1 = y
                while q:
                    cx, cy = q.popleft()
                    pts.append((cx, cy))
                    x0, x1 = min(x0, cx), max(x1, cx)
                    y0, y1 = min(y0, cy), max(y1, cy)
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = cx + dx, cy + dy
                        if 0 <= nx < w and 0 <= ny < h and px[nx, ny][3] > 8 and not seen[ny * w + nx]:
                            seen[ny * w + nx] = 1
                            q.append((nx, ny))
                comps.append((pts, (x0, y0, x1 + 1, y1 + 1)))
    return comps


def clean_crop(src_path, box, name, keep=(0.1, 0.05, 0.9, 0.95), min_area=24):
    """Crop, drop neighbours' fragments whose centre falls outside `keep`."""
    im = Image.open(src_path).convert("RGBA").crop(box)
    w, h = im.size
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    op = out.load()
    bounds = None
    for pts, (x0, y0, x1, y1) in components(im):
        cx = (x0 + x1) / 2 / w
        cy = (y0 + y1) / 2 / h
        if not (keep[0] <= cx <= keep[2] and keep[1] <= cy <= keep[3]):
            if len(pts) < min_area * 8:
                continue
        for (x, y) in pts:
            op[x, y] = im.getpixel((x, y))
        if bounds is None:
            bounds = [x0, y0, x1, y1]
        else:
            bounds = [min(bounds[0], x0), min(bounds[1], y0),
                      max(bounds[2], x1), max(bounds[3], y1)]
    if bounds is None:
        raise SystemExit(f"empty sprite: {name}")
    pad = 1
    full = [max(0, bounds[0] - pad), max(0, bounds[1] - pad),
            min(w, bounds[2] + pad), min(h, bounds[3] + pad)]
    out.crop(full).save(f"{SPRITES_OUT}/{name}.png")
    print(f"  {name}: {full[2]-full[0]}x{full[3]-full[1]}")


def tint_variant(src_path, name, hue_shift=0.0, val_mul=1.0):
    import colorsys
    im = Image.open(src_path).convert("RGBA")
    px = im.load()
    for y in range(im.height):
        for x in range(im.width):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            if 0.2 <= h <= 0.5 and s > 0.15:
                h = (h + hue_shift) % 1.0
                v = min(1.0, v * val_mul)
            r2, g2, b2 = colorsys.hsv_to_rgb(h, s, v)
            px[x, y] = (round(r2 * 255), round(g2 * 255), round(b2 * 255), a)
    im.save(f"{SPRITES_OUT}/{name}.png")
    print(f"  {name}: {im.width}x{im.height}")


def main():
    os.makedirs(TILES_OUT, exist_ok=True)
    os.makedirs(SPRITES_OUT, exist_ok=True)
    os.makedirs(CHARS_OUT, exist_ok=True)

    for src, dst in [
        ("tileset-grassland-grass.png", "grass.png"),
        ("tileset-grassland-paths.png", "path.png"),
        ("tileset-grassland-water.png", "water.png"),
    ]:
        shutil.copyfile(f"{V3}/{src}", f"{TILES_OUT}/{dst}")
        print("tile sheet:", dst)

    # cobble clusters (3x2 cells of 32px) from Village_B cols 10-12, rows 0-1
    vb = Image.open(f"{TS}/CuteRPG_Village_B.png").convert("RGBA")
    cob = Image.new("RGBA", (96, 64), (0, 0, 0, 0))
    for r in range(2):
        for c in range(3):
            cob.paste(vb.crop((320 + c * 32, r * 32, 352 + c * 32, 32 + r * 32)), (c * 32, r * 32))
    cob.save(f"{TILES_OUT}/cobbles.png")
    print("tile sheet: cobbles.png")

    fb, fc = f"{TS}/CuteRPG_Field_B.png", f"{TS}/CuteRPG_Field_C.png"
    b1 = f"{TS}/CuteRPG_Houses_RPGMaker_B1.png"
    b2 = f"{TS}/CuteRPG_Houses_RPGMaker_B2.png"
    b3 = f"{TS}/CuteRPG_Houses_RPGMaker_B3.png"
    c3 = f"{TS}/CuteRPG_Houses_RPGMaker_C3.png"

    props = [
        (fb, (164, 250, 237, 319), "tree_a"),
        (fc, (34, 6, 62, 28), "rock"),
        (fc, (66, 288, 80, 306), "flower_pink"),
        (fc, (98, 288, 112, 306), "flower_purple"),
        (fc, (82, 320, 110, 336), "flower_yellow"),
    ]
    houses = [
        (b1, (2, 16, 158, 192), "house_orange_big"),
        (b2, (2, 16, 158, 192), "house_green_big"),
        (b3, (2, 16, 158, 192), "house_gray_big"),
        (b1, (162, 16, 318, 192), "house_shop"),
        (b1, (2, 208, 126, 352), "house_orange_med"),
        (b1, (130, 208, 254, 320), "house_orange_small"),
        (c3, (130, 368, 286, 512), "warehouse_a"),
        (c3, (290, 368, 446, 512), "warehouse_b"),
    ]
    print("sprites:")
    for src, box, name in props:
        clean_crop(src, box, name, keep=(0.2, 0.1, 0.8, 0.95))
    tint_variant(f"{SPRITES_OUT}/tree_a.png", "tree_b", hue_shift=-0.05, val_mul=0.9)
    for src, box, name in houses:
        clean_crop(src, box, name)

    chars = {
        "alice": "Mei_Lin",
        "bob": "Eddy_Lin",
        "admin": "Isabella_Rodriguez",
        "tangke": "Rajiv_Patel",
        "hanshu": "Adam_Smith",
        "ami": "Latoya_Williams",
        "kai": "Carlos_Gomez",
        "roy": "Ryan_Park",
        "vera": "Jane_Moreno",
        "noah": "Giorgio_Rossi",
        "luxing": "Yuriko_Yamamoto",
        "qiyao": "Arthur_Burton",
    }
    for agent, src in chars.items():
        shutil.copyfile(f"{CHARS}/{src}.png", f"{CHARS_OUT}/{agent}.png")
    print("chars:", ", ".join(sorted(chars)))


if __name__ == "__main__":
    main()
