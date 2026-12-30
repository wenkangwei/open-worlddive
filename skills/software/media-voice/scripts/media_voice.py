#!/usr/bin/env python3
"""media-voice: 任意媒体 → 语音资产（提取 / 转写 / 克隆参考）。

子命令：
  extract     任意媒体 → 16k mono PCM16 WAV（ffmpeg）
  transcribe  WAV → 文本（SenseVoice 本地推理，多语种自动）
  voice-ref   媒体 → {ref.wav, ref.txt}，CosyVoice2 zero-shot 参考包（≤30s 守卫）
  self-check  依赖与引擎自检

纯标准库 CLI；STT 引擎从同目录 stt_engine.py 懒加载（sherpa-onnx 才被引入）。
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

SR = 16000
MAX_REF_S = 30.0   # CosyVoice2 zero-shot 参考上限（frontend 硬断言 30s）
MIN_REF_S = 2.0
DEFAULT_REF_DIR = Path.home() / ".local/share/cosyvoice/ref"


def die(msg: str, code: int = 2) -> None:
    print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    raise SystemExit(code)


def run_ffmpeg(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["ffmpeg", "-v", "error", *args],
        capture_output=True, text=True, timeout=300,
    )


def wav_info(path: Path) -> dict:
    with wave.open(str(path), "rb") as w:
        return {
            "channels": w.getnchannels(),
            "sample_width": w.getsampwidth(),
            "framerate": w.getframerate(),
            "seconds": round(w.getnframes() / w.getframerate(), 2),
        }


def cmd_extract(args: argparse.Namespace) -> dict:
    src = Path(args.input)
    if not src.exists():
        die(f"输入不存在: {src}")
    out = Path(args.out) if args.out else Path(
        tempfile.mkstemp(prefix="media_voice_", suffix=".wav")[1]
    )
    ff = ["-i", str(src)]
    if args.ss is not None:
        ff += ["-ss", str(args.ss)]
    if args.t is not None:
        ff += ["-t", str(args.t)]
    ff += ["-vn", "-ac", "1", "-ar", str(SR), "-sample_fmt", "s16", str(out), "-y"]
    proc = run_ffmpeg(ff)
    if proc.returncode != 0:
        die(f"ffmpeg 失败: {proc.stderr.strip()[:300]}")
    info = wav_info(out)
    if info["channels"] != 1 or info["framerate"] != SR:
        die(f"产物校验失败: {info}")
    return {"ok": True, "wav": str(out), **info}


def auto_window(src: Path) -> tuple[float, float]:
    """silencedetect 找最长连续语音段，取其前 12s（无静音界则取 2s 起 12s）。"""
    proc = subprocess.run(
        ["ffmpeg", "-i", str(src), "-af", "silencedetect=noise=-30dB:d=0.6", "-f", "null", "-"],
        capture_output=True, text=True, timeout=300,
    )
    log = proc.stderr
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", log)]
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(src)],
        capture_output=True, text=True, timeout=60,
    )
    try:
        dur = float(probe.stdout.strip())
    except ValueError:
        dur = 0.0
    # 语音段 = 静音段之间的缝隙
    spans: list[tuple[float, float]] = []
    prev = 0.0
    for s, e in zip(starts, ends + [dur]):
        if s - prev > 0.5:
            spans.append((prev, s))
        prev = e
    if dur - prev > 0.5:
        spans.append((prev, dur))
    if not spans:
        return (min(2.0, dur), min(12.0, dur))
    s0, s1 = max(spans, key=lambda p: p[1] - p[0])
    length = min(12.0, s1 - s0)
    return (s0, s0 + length)


def cmd_transcribe(args: argparse.Namespace) -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import stt_engine

    if not stt_engine.available():
        die("SenseVoice 模型未安装（见 references/notes.md 的模型下载）", 3)
    text = stt_engine.transcribe_wav(str(Path(args.input)))
    return {"ok": True, "text": text, "chars": len(text)}


def cmd_voice_ref(args: argparse.Namespace) -> dict:
    src = Path(args.input)
    if not src.exists():
        die(f"输入不存在: {src}")

    ss, t = args.ss, args.t
    if args.auto and ss is None:
        ss, t = auto_window(src)
        t = t - ss  # extract 的 -t 是时长
    if ss is None and t is None:
        # 未指定窗口：先看总时长，超限则自动裁前 15s 并提示
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(src)],
            capture_output=True, text=True, timeout=60,
        )
        try:
            dur = float(probe.stdout.strip())
        except ValueError:
            dur = MAX_REF_S
        if dur > MAX_REF_S:
            ss, t = 0.0, 15.0

    wav = cmd_extract(argparse.Namespace(input=str(src), ss=ss, t=t, out=None))
    out_dir = Path(args.out_dir) if args.out_dir else DEFAULT_REF_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    ref_wav, ref_txt = out_dir / "ref.wav", out_dir / "ref.txt"

    secs = wav_info(Path(wav["wav"]))["seconds"]
    if secs > MAX_REF_S:
        die(f"参考段 {secs}s 超过 {MAX_REF_S}s 上限，请用 --ss/--t 或 --auto 裁剪")
    if secs < MIN_REF_S:
        die(f"参考段 {secs}s 太短（<{MIN_REF_S}s），换更长素材或窗口")

    text = args.text
    if not text:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import stt_engine

        if not stt_engine.available():
            die("SenseVoice 模型未安装；可用 --text 手动提供逐字文稿绕过", 3)
        text = stt_engine.transcribe_wav(wav["wav"]).strip()
    if not text:
        die("转写为空：素材可能无人声；请换素材或用 --text 手动写文稿")

    shutil.move(wav["wav"], ref_wav)  # /tmp 与 home 可能跨文件系统，rename 会 EXDEV
    ref_txt.write_text(text, encoding="utf-8")
    return {
        "ok": True, "ref_wav": str(ref_wav), "ref_txt": str(ref_txt),
        "seconds": secs, "text": text, "lang_hint": "以 SenseVoice 自动语种为准",
    }


def cmd_self_check(_args: argparse.Namespace) -> dict:
    checks: dict[str, bool] = {}
    # ffmpeg
    try:
        r = subprocess.run(["ffmpeg", "-version"], capture_output=True, timeout=15)
        checks["ffmpeg"] = r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        checks["ffmpeg"] = False
    # sherpa + 模型
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import stt_engine

        checks["sherpa_onnx"] = True
        checks["sensevoice_model"] = stt_engine.available()
    except Exception:
        checks["sherpa_onnx"] = False
        checks["sensevoice_model"] = False
    # 引擎可跑：1s 正弦波转写不抛异常（正弦无语音，返回空串即正常）
    try:
        import math
        import struct

        with wave.open("/tmp/media_voice_selfcheck.wav", "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            frames = b"".join(
                struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / SR)))
                for i in range(SR)
            )
            w.writeframes(frames)
        text = stt_engine.transcribe_wav("/tmp/media_voice_selfcheck.wav")
        checks["engine_runs"] = isinstance(text, str)
    except Exception:
        checks["engine_runs"] = False
    ok = all(checks.values())
    return {"ok": ok, **checks}  # 只由 main 统一打印（曾双打印导致考卷解析失败）


def main() -> int:
    ap = argparse.ArgumentParser(prog="media_voice")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("extract")
    p.add_argument("--input", required=True)
    p.add_argument("--ss", type=float, default=None)
    p.add_argument("--t", type=float, default=None)
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("transcribe")
    p.add_argument("--input", required=True)
    p.set_defaults(func=cmd_transcribe)

    p = sub.add_parser("voice-ref")
    p.add_argument("--input", required=True)
    p.add_argument("--ss", type=float, default=None)
    p.add_argument("--t", type=float, default=None)
    p.add_argument("--auto", action="store_true", help="silencedetect 自动选最长语音段")
    p.add_argument("--out-dir", default=None)
    p.add_argument("--text", default=None, help="手动提供逐字文稿（跳过转写）")
    p.set_defaults(func=cmd_voice_ref)

    p = sub.add_parser("self-check")
    p.set_defaults(func=cmd_self_check)

    args = ap.parse_args()
    result = args.func(args)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
