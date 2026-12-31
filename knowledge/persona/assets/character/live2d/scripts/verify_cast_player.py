#!/usr/bin/env python3
"""Headless-Chromium QA for the shared multi-character Live2D web player.

Serves apps/companion/pocketmcp/app/src/main/assets/characters over localhost and verifies each
character model: player ready, 7 expressions / 5 clips present, mood switches render with no
errors, and expression changes visibly alter pixels.

Usage: python3 verify_cast_player.py [--ids niji,yuzu,aoi,mio,rei]
"""
from __future__ import annotations

import argparse
import functools
import http.server
import io
import json
import socketserver
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[6]  # repo root
ASSETS = ROOT / "apps/companion/pocketmcp/app/src/main/assets/characters"
MOODS = ["default", "happy", "sleepy", "pout", "gloomy"]


class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", default="niji,yuzu,aoi,mio,rei")
    args = ap.parse_args()
    ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    srv = socketserver.TCPServer(("127.0.0.1", 0), functools.partial(H, directory=str(ASSETS)))
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    report = {}
    ok_all = True
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"])
            for cid in ids:
                pg = browser.new_page(viewport={"width": 540, "height": 960})
                pg.add_init_script(
                    "window.__ready=false; window.__errors=[]; window.NijiHost={"
                    "onReady:()=>{window.__ready=true}, onError:m=>window.__errors.push(String(m)), "
                    "onCharacterTap:()=>{}};"
                )
                pg.goto(f"http://127.0.0.1:{port}/player.html?model={cid}")
                ready = False
                for _ in range(120):
                    if pg.evaluate("window.__ready && window.NijiPlayer && window.NijiPlayer.ready"):
                        ready = True
                        break
                    time.sleep(0.1)
                info = pg.evaluate("window.NijiPlayer.info()") if ready else None
                shots = {}
                if ready:
                    for mood in MOODS:
                        pg.evaluate(f"window.NijiPlayer.setMood('{mood}')")
                        time.sleep(0.45)
                        png = pg.screenshot(omit_background=True)
                        shots[mood] = np.array(Image.open(io.BytesIO(png)).convert("RGBA")).astype(int)
                    pg.evaluate("window.NijiPlayer.setSpeaking(true)")
                    time.sleep(0.4)
                    pg.screenshot(omit_background=True)
                    pg.evaluate("window.NijiPlayer.setSpeaking(false)")
                errs = pg.evaluate("window.__errors") + [str(e) for e in []]
                coverage = {m: round(float((shots[m][..., 3] > 20).mean()), 3) for m in shots}
                diffs = {}
                if "default" in shots:
                    for m in MOODS[1:]:
                        d = np.abs(shots["default"][..., :3] - shots[m][..., :3]).mean(axis=2)
                        diffs[m] = round(float((d > 18).mean()), 3)
                expected_expr = {"smile", "sad", "angry", "surprised", "shy", "sleepy", "gloom"}
                expected_clips = {"Idle", "Blink", "Nod", "Shake", "Talk"}
                ok = (
                    ready and not errs and info is not None
                    and expected_expr.issubset(set(info.get("expressions") or []))
                    and expected_clips.issubset(set(info.get("clips") or []))
                    and all(v > 0.1 for v in coverage.values())
                    and all(v > 0.01 for v in diffs.values())
                )
                ok_all = ok_all and ok
                report[cid] = {
                    "ok": ok, "ready": ready, "errors": errs, "info": info,
                    "coverage": coverage, "mood_diff_vs_default": diffs,
                }
                print(f"{cid}: {'OK' if ok else 'FAIL'} ready={ready} errors={errs} "
                      f"cov={coverage} diff={diffs}")
                pg.close()
            browser.close()
    finally:
        srv.shutdown()
    print(json.dumps({"ok": ok_all, "models": report}, ensure_ascii=False))
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
