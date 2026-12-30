#!/usr/bin/env python3
"""Self-check for the character-studio skill (stdlib + PIL + numpy)."""
from __future__ import annotations

import json
import py_compile
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
ERRORS: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        ERRORS.append(msg)


def run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / script), *args], text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def make_part(path: Path, size=(40, 40), color=(120, 140, 240, 255), transparent=True) -> None:
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    m = 6 if transparent else 0
    d.rectangle([m, m, size[0] - m - 1, size[1] - m - 1], fill=color)
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)


def main() -> int:
    # static assets
    check((ROOT / "SKILL.md").is_file(), "SKILL.md exists")
    skill_text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    for kw in ["逐部件生成", "PSD2Live", "表情包", "Blender", "chroma_key", "check_parts"]:
        check(kw in skill_text, f"SKILL.md mentions {kw}")
    for ref in ["part-generation.md", "psd-live2d.md", "expression-packs.md", "blender-paper3d.md", "tools-and-licensing.md"]:
        check((ROOT / "references" / ref).is_file(), f"reference exists: {ref}")
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    check(manifest.get("name") == "character-studio", "manifest name is character-studio")
    for s in ["new_character.py", "chroma_key.py", "check_parts.py", "build_psd.py",
              "make_emoji_pack.py", "qa_pack.py", "blender_paper_puppet.py", "setup_psd2live.sh"]:
        check((SCRIPTS / s).is_file(), f"script exists: {s}")
        if s.endswith(".sh"):
            continue
        try:
            py_compile.compile(str(SCRIPTS / s), doraise=True)
            check(True, f"py_compile: {s}")
        except Exception as exc:  # noqa: BLE001
            check(False, f"py_compile: {s}: {exc}")

    psd2live = shutil.which("PSD2Live")
    if psd2live:
        try:
            r = subprocess.run([psd2live, "-h"], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
            check(r.returncode == 0 and "PSD2Live" in r.stdout, "PSD2Live is runnable")
        except Exception as exc:  # noqa: BLE001
            check(False, f"PSD2Live is runnable: {exc}")
    else:
        print("SKIP PSD2Live check (not on PATH; run scripts/setup_psd2live.sh)")

    with tempfile.TemporaryDirectory(prefix="char-studio-check-") as td:
        tmp = Path(td)
        proj = tmp / "test-char"
        # 1) scaffold
        r = run("new_character.py", "--out", str(proj), "--name", "Test Niji", "--slug", "testniji",
                "--template", "q", "--canvas", "256x256")
        check(r.returncode == 0 and (proj / "character.json").is_file(), "new_character.py creates project")
        check((proj / "prompts" / "parts-prompts.md").is_file(), "parts-prompts.md generated")
        check((proj / "prompts" / "prototype-prompt.md").is_file(), "prototype-prompt.md generated")
        man = json.loads((proj / "character.json").read_text(encoding="utf-8"))
        check(man.get("prototype", {}).get("status") == "pending_design", "prototype starts pending_design")
        # 2) create synthetic parts + positions
        for i, p in enumerate(man["parts"]):
            make_part(proj / p["file"], color=(80 + i * 15 % 150, 120, 220, 255))
            p["x"] = 8 + (i % 5) * 46
            p["y"] = 8 + (i // 5) * 46
            p["pivot"] = [p["x"] + 20, p["y"] + 20]
        (proj / "character.json").write_text(json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8")
        # 3) check_parts pass
        r = run("check_parts.py", str(proj), "--composite", "--sheet", "--json")
        try:
            rep = json.loads(r.stdout)
        except Exception:
            rep = {}
        check(r.returncode == 0 and rep.get("ok") is True, "check_parts.py passes synthetic parts")
        check((proj / "qa" / "composite.png").is_file(), "composite.png generated")
        check((proj / "qa" / "parts-sheet.png").is_file(), "parts-sheet.png generated")
        # 4) opaque background detection
        bad = Image.new("RGB", (40, 40), (255, 255, 255))
        bad.save(proj / man["parts"][0]["file"])
        r = run("check_parts.py", str(proj))
        check(r.returncode != 0, "check_parts.py rejects opaque (non-RGBA) part")
        make_part(proj / man["parts"][0]["file"])
        # 5) chroma key
        raw = Image.new("RGB", (80, 80), (0, 255, 0))
        d = ImageDraw.Draw(raw)
        d.ellipse([20, 20, 60, 60], fill=(220, 80, 90))
        raw_p = tmp / "raw_green.png"; out_p = tmp / "keyed.png"
        raw.save(raw_p)
        r = run("chroma_key.py", str(raw_p), str(out_p), "--key", "#00ff00", "--soft-matte", "--despill", "--crop")
        ok = r.returncode == 0 and out_p.is_file()
        if ok:
            k = Image.open(out_p).convert("RGBA")
            karr = list(k.getdata())
            corner = k.getpixel((0, 0))
            center = k.getpixel((k.width // 2, k.height // 2))
            ok = corner[3] < 16 and center[3] > 200 and center[0] > 160
        check(ok, "chroma_key.py removes green background and keeps subject")
        # 6) expressions + emoji pack
        for i, e in enumerate(man["expressions"]):
            im = Image.new("RGBA", (96, 96), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.ellipse([12, 12, 84, 84], fill=(80 + i * 12, 120, 200, 255))
            d.rectangle([30, 36 + (i % 3) * 4, 66, 44 + (i % 3) * 4], fill=(250, 240, 200, 255))
            im.save(proj / e["file"])
        pack = proj / "exports" / "emoji-pack"
        r = run("make_emoji_pack.py", str(proj), "--out", str(pack), "--sizes", "64,32", "--webp")
        check(r.returncode == 0 and (pack / "manifest.json").is_file() and (pack / "contact-sheet.png").is_file(),
              "make_emoji_pack.py builds pack + manifest + sheet")
        r = run("qa_pack.py", "--emoji", str(pack))
        check(r.returncode == 0, "qa_pack.py --emoji passes")
        # 7) live2d package QA
        ldir = tmp / "live2d"
        ldir.mkdir()
        (ldir / "char.moc3").write_bytes(b"MOC3" + b"\x04\x00\x00\x00" + b"\x00" * 32)
        make_part(ldir / "textures" / "texture_00.png", size=(16, 16), color=(200, 180, 220, 255))
        for i in range(3):
            (ldir / f"exp{i}.exp3.json").write_text("{}", encoding="utf-8")
        (ldir / "idle.motion3.json").write_text("{}", encoding="utf-8")
        model3 = {
            "Version": 3,
            "FileReferences": {
                "Moc": "char.moc3",
                "Textures": ["textures/texture_00.png"],
                "Expressions": [{"Name": f"e{i}", "File": f"exp{i}.exp3.json"} for i in range(3)],
                "Motions": {"Idle": [{"File": "idle.motion3.json"}]},
            },
        }
        (ldir / "char.model3.json").write_text(json.dumps(model3), encoding="utf-8")
        r = run("qa_pack.py", "--live2d", str(ldir / "char.model3.json"))
        check(r.returncode == 0, "qa_pack.py --live2d passes synthetic model")
        (ldir / "textures" / "texture_00.png").unlink()
        r = run("qa_pack.py", "--live2d", str(ldir / "char.model3.json"))
        check(r.returncode != 0, "qa_pack.py --live2d catches missing texture")
        # 8) Q puppet manifest QA
        pup = tmp / "puppet"; (pup / "parts").mkdir(parents=True)
        shutil.copy(proj / man["parts"][0]["file"], pup / "parts" / "torso.png")
        shutil.copy(proj / man["parts"][1]["file"], pup / "parts" / "hair.png")
        puppet = {
            "cell": {"w": 256, "h": 256},
            "pivots": {"root": [128, 250], "hips": [128, 180], "head": [128, 120]},
            "parts": {
                "torso": {"file": "parts/torso.png", "x": 60, "y": 80},
                "hair": {"file": "parts/hair.png", "x": 50, "y": 30},
            },
            "eyes": {},
        }
        (pup / "avatar-q.json").write_text(json.dumps(puppet), encoding="utf-8")
        r = run("qa_pack.py", "--puppet", str(pup / "avatar-q.json"))
        check(r.returncode == 0, "qa_pack.py --puppet passes synthetic manifest")
        # 9) build_psd if psd_tools available
        try:
            import psd_tools  # noqa: F401
            r = run("build_psd.py", str(proj), "--out", str(proj / "exports" / "test.psd"),
                    "--preview", str(proj / "qa" / "psd-preview.png"))
            check(r.returncode == 0 and (proj / "exports" / "test.psd").is_file(), "build_psd.py creates PSD")
        except Exception:
            print("SKIP build_psd.py runtime test (psd_tools not installed)")
        # 10) blender script help path (no bpy import at module top? guarded)
        # cannot import outside Blender; py_compile above is enough

    if ERRORS:
        print(f"self-check: {len(ERRORS)} failure(s)")
        return 1
    print("self-check: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
