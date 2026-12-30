#!/usr/bin/env python3
"""Self-check for the live2d-agent skill (Python 3.9+)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI_VENDOR = ROOT / "scripts" / "cli_anything_live2d"
CLI_ENTRY = ROOT / "scripts" / "live2d_cli.py"
MARK_DIR = ROOT / "packs" / "mark-agent-demo" / "models" / "Mark"
MARK_MODEL = MARK_DIR / "Mark.model3.json"
PHI_PACK = ROOT / "packs" / "pseudo-live2d-character"
ERRORS = []


def check(condition: bool, message: str) -> None:
    print(("PASS " if condition else "FAIL ") + message)
    if not condition:
        ERRORS.append(message)


def run_cli(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(CLI_VENDOR) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, str(CLI_ENTRY), *args],
        cwd=str(ROOT),
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def main() -> int:
    check((ROOT / "SKILL.md").is_file(), "SKILL.md exists")
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    check(manifest.get("name") == "live2d-agent", "manifest name is live2d-agent")
    check(CLI_ENTRY.is_file() and CLI_VENDOR.is_dir(), "vendored CLI entry and source exist")
    check((ROOT / "references" / "licenses" / "CLI-Anything-LICENSE.txt").is_file(), "CLI-Anything license notice exists")

    # CLI smoke checks (click is required by the vendored CLI)
    if not MARK_MODEL.is_file():
        check(False, "Mark sample model exists")
    else:
        version = run_cli("--version")
        check(version.returncode == 0 and "cli-anything-live2d" in version.stdout, "CLI --version")
        inspect = run_cli("--json", "inspect", str(MARK_MODEL))
        try:
            info = json.loads(inspect.stdout) if inspect.returncode == 0 else {}
        except Exception:
            info = {}
        check(info.get("version") == 3 and info.get("moc3") == "Mark.moc3", "CLI inspect Mark.model3.json")
        validate = run_cli("--json", "validate", str(MARK_MODEL))
        try:
            v = json.loads(validate.stdout) if validate.returncode == 0 else {}
        except Exception:
            v = {}
        check(v.get("ok") is True, "CLI validate Mark model")
        moc3 = run_cli("--json", "moc3", str(MARK_DIR / "Mark.moc3"))
        try:
            m = json.loads(moc3.stdout) if moc3.returncode == 0 else {}
        except Exception:
            m = {}
        check(m.get("valid") is True and m.get("file_size", 0) > 1000, "CLI moc3 recognizes real Mark.moc3")

    # Mark demo assets
    mark_pack = ROOT / "packs" / "mark-agent-demo"
    for rel in [
        "index.html",
        "runtime/pixi.min.js",
        "runtime/pixi-live2d-display.cubism4.min.js",
        "models/Mark/Mark.model3.json",
        "models/Mark/Mark.moc3",
        "models/Mark/Mark.2048/texture_00.png",
        "THIRD_PARTY_NOTICES.md",
    ]:
        check((mark_pack / rel).is_file(), f"Mark pack file: {rel}")

    # Cubism Core is proprietary and intentionally not committed
    check(not (mark_pack / "runtime" / "live2dcubismcore.min.js").exists(), "Mark pack does not bundle proprietary Cubism Core")

    # Pseudo-Live2D pack
    for rel in [
        "index.html",
        "background.png",
        "body.png",
        "face_skin.png",
        "face_detail.png",
        "hands.png",
        "preview.png",
        "source/char.jpg",
        "README.md",
    ]:
        check((PHI_PACK / rel).is_file(), f"Pseudo pack file: {rel}")

    if ERRORS:
        print(f"self-check: {len(ERRORS)} failure(s)")
        return 1
    print("self-check: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
