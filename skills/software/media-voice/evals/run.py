#!/usr/bin/env python3
"""media-voice 冻结考卷 runner（6 题）。

fixtures 运行时生成（stdlib wave 合成语音段+静音段），不依赖外部素材；
本文件与 cases.jsonl 冻结，改考卷须走 self-evolve --refreeze 留痕。
"""
from __future__ import annotations

import json
import math
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
SCRIPT = SKILL / "scripts" / "media_voice.py"
SR = 16000


def make_fixture(path: str, speech_s: float, silence_s: float) -> str:
    """前 speech_s 秒「语音频段扫频」+ 后 silence_s 秒静音，16k mono PCM16。"""
    total = int((speech_s + silence_s) * SR)
    frames = bytearray()
    for i in range(total):
        t = i / SR
        if t < speech_s:
            v = int(9000 * math.sin(2 * math.pi * (220 + 80 * math.sin(2 * math.pi * 0.5 * t)) * t))
        else:
            v = 0
        frames += struct.pack("<h", v)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(bytes(frames))
    return path


def run_cli(args: list[str]) -> dict:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True, text=True, timeout=300,
    )
    try:
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        payload = {"ok": False, "raw": proc.stdout[-200:], "stderr": proc.stderr[-200:]}
    return {"code": proc.returncode, **payload}


def main() -> int:
    results = []
    tmp = tempfile.mkdtemp(prefix="media_voice_eval_")
    fx = make_fixture(f"{tmp}/fixture.wav", speech_s=8.0, silence_s=4.0)  # 12s

    # E-001 extract 默认：16k/mono/PCM16、时长≈12s
    r = run_cli(["extract", "--input", fx, "--out", f"{tmp}/e1.wav"])
    results.append(("E-001", r.get("ok") and abs(r.get("seconds", 0) - 12.0) < 0.5
                    and r.get("channels") == 1 and r.get("framerate") == SR))

    # E-002 extract 窗口裁剪：--ss 2 --t 5 → ≈5s
    r = run_cli(["extract", "--input", fx, "--ss", "2", "--t", "5", "--out", f"{tmp}/e2.wav"])
    results.append(("E-002", r.get("ok") and abs(r.get("seconds", 0) - 5.0) < 0.5))

    # E-003 extract 输入不存在 → ok=false 退出码 2
    r = run_cli(["extract", "--input", f"{tmp}/nope.mp4"])
    results.append(("E-003", not r.get("ok") and r.get("code") == 2))

    # E-004 voice-ref 超长拒绝：25s 素材无窗口 → 产物 25s > 30s? 否——25s 合法。
    # 构造 35s 素材验证守卫（>30s 且未给窗口 → 自动裁 15s；这里直接给 --ss 0 --t 35）
    fx35 = make_fixture(f"{tmp}/fixture35.wav", speech_s=20.0, silence_s=15.0)
    r = run_cli(["voice-ref", "--input", fx35, "--ss", "0", "--t", "35",
                 "--text", "测试文稿", "--out-dir", f"{tmp}/ref1"])
    results.append(("E-004", not r.get("ok") and "上限" in str(r.get("error", ""))))

    # E-005 voice-ref 正常产出：8s 语音段 + 手动文稿 → ref.wav/ref.txt 落盘
    r = run_cli(["voice-ref", "--input", fx, "--ss", "0", "--t", "8",
                 "--text", "测试文稿", "--out-dir", f"{tmp}/ref2"])
    ok = r.get("ok") and Path(r.get("ref_wav", "")).exists() \
        and Path(r.get("ref_txt", "")).read_text(encoding="utf-8") == "测试文稿"
    results.append(("E-005", ok))

    # E-006 self-check：ffmpeg 必过（CI 环境无模型时 sherpa 项允许缺，但命令可跑）
    r = run_cli(["self-check"])
    results.append(("E-006", r.get("ffmpeg") is True and "ok" in r))

    passed = sum(1 for _, ok in results if ok)
    for cid, ok in results:
        print(f"{'PASS' if ok else 'FAIL'} {cid}")
    print(f"{passed}/{len(results)}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
