#!/usr/bin/env python3
"""Render static fallback drawables for each cast character from the real p2lrt model.

Outputs (res/drawable-nodpi):
  <id>_live2d_<mood>.png  270x405 transparent full-figure render (WebView fallback)
  <id>_face_<state>.png   512x512 square face crop (panel avatar)
  <id>_bubble_<state>.png 128x128 round-ish bubble icon
Moods: default happy thinking surprised sleepy pout sad gloomy
"""
from __future__ import annotations

import functools
import http.server
import io
import socketserver
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[6]  # repo root
ASSETS = ROOT / "apps/companion/pocketmcp/app/src/main/assets/characters"
RES = ROOT / "apps/companion/pocketmcp/app/src/main/res/drawable-nodpi"
MOODS = ["default", "happy", "thinking", "surprised", "sleepy", "pout", "sad", "gloomy"]
CHARS = ["yuzu", "aoi", "mio", "rei"]
# full-body models: crop head region (relative x0,y0,x1,y1 of character bbox) for face/bubble fallbacks
FACE_BOX = {"rei": (0.20, 0.0, 0.80, 0.215), "mio": (0.24, 0.0, 0.76, 0.18)}


class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def main() -> int:
    import sys
    chars = CHARS
    if "--ids" in sys.argv:
        chars = [x.strip() for x in sys.argv[sys.argv.index("--ids") + 1].split(",") if x.strip()]
    handler = functools.partial(H, directory=str(ASSETS))
    srv = socketserver.TCPServer(("127.0.0.1", 0), handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    RES.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"])
            for cid in chars:
                pg = b.new_page(viewport={"width": 540, "height": 960}, device_scale_factor=1)
                pg.add_init_script(
                    "window.__ready=false; window.NijiHost={onReady:()=>{window.__ready=true}, "
                    "onError:()=>{}, onCharacterTap:()=>{}};"
                )
                pg.goto(f"http://127.0.0.1:{port}/player.html?model={cid}")
                ok = False
                for _ in range(100):
                    if pg.evaluate("window.__ready && window.NijiPlayer && window.NijiPlayer.ready"):
                        ok = True
                        break
                    time.sleep(0.1)
                if not ok:
                    print(f"[{cid}] FAILED to load")
                    pg.close()
                    continue
                for mood in MOODS:
                    pg.evaluate(f"window.NijiPlayer.setMood('{mood}')")
                    time.sleep(0.45)
                    png = pg.screenshot(omit_background=True)
                    im = Image.open(io.BytesIO(png)).convert("RGBA")
                    arr = np.array(im)
                    ys, xs = np.where(arr[..., 3] > 20)
                    if not len(xs):
                        print(f"[{cid}] {mood}: empty render")
                        continue
                    box = (max(0, xs.min() - 6), max(0, ys.min() - 6), min(im.width, xs.max() + 7), min(im.height, ys.max() + 7))
                    crop = im.crop(box)
                    full = Image.new("RGBA", (270, 405), (0, 0, 0, 0))
                    crop.thumbnail((270, 405), Image.LANCZOS)
                    full.alpha_composite(crop, ((270 - crop.width) // 2, (405 - crop.height) // 2))
                    full.save(RES / f"{cid}_live2d_{mood}.png")
                    # face crop = head region (custom for full-body models, else upper 58%)
                    if cid in FACE_BOX:
                        fx0, fy0, fx1, fy1 = FACE_BOX[cid]
                        face = crop.crop((int(fx0 * crop.width), int(fy0 * crop.height),
                                          int(fx1 * crop.width), int(fy1 * crop.height)))
                    else:
                        fh = int(crop.height * 0.58)
                        face = crop.crop((0, 0, crop.width, fh))
                    sq = Image.new("RGBA", (max(face.width, face.height),) * 2, (0, 0, 0, 0))
                    sq.alpha_composite(face, ((sq.width - face.width) // 2, (sq.height - face.height) // 2))
                    sq = sq.resize((512, 512), Image.LANCZOS)
                    sq.save(RES / f"{cid}_face_{mood}.png")
                    bub = sq.resize((128, 128), Image.LANCZOS)
                    bub.save(RES / f"{cid}_bubble_{mood}.png")
                print(f"[{cid}] rendered {len(MOODS)} moods")
                pg.close()
            b.close()
    finally:
        srv.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
