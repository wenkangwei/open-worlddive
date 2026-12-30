#!/usr/bin/env python3
"""voice-clone 音频 worker（用装有 sherpa-onnx 的 Python 解释器运行）。

voice_clone.py 主程序只依赖标准库；凡需要 sherpa-onnx 的环节（GTCRN 降噪、
SenseVoice 转写）都通过本脚本在“找得到的 sherpa Python”里执行，避免默认
python3 与安装了 sherpa-onnx 的解释器不是同一个导致功能静默失效。

子命令：
  denoise     GTCRN 语音降噪（16k 单声道 PCM16 WAV → 16k 单声道 PCM16 WAV）
  transcribe  本地 SenseVoice 转写（复用同目录 stt_local.py）

自包含：仅依赖 sherpa_onnx（+ stt_local.py 所需的 SenseVoice 模型文件）。
"""
from __future__ import annotations

import argparse
import array
import json
import sys
import time
import wave
from pathlib import Path

SAMPLE_RATE = 16000


def read_wav(path: str) -> tuple[list[float], int]:
    with wave.open(path, "rb") as w:
        sr, ch, sw, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        raw = w.readframes(n)
    if sw != 2:
        raise ValueError(f"仅支持 16-bit PCM WAV（sampwidth={sw}）")
    a = array.array("h")
    a.frombytes(raw)
    if ch > 1:
        a = array.array("h", (int(sum(a[i * ch:(i + 1) * ch]) / ch) for i in range(len(a) // ch)))
    return [x / 32768.0 for x in a], sr


def write_wav(path: str, samples, sr: int) -> None:
    buf = array.array(
        "h", (int(max(-1.0, min(1.0, float(x))) * 32767) for x in samples)
    )
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(buf.tobytes())


def _rms_db(samples: list[float]) -> float:
    import math
    if not samples:
        return -120.0
    return 10.0 * math.log10(sum(x * x for x in samples) / len(samples) + 1e-12)


def cmd_denoise(args: argparse.Namespace) -> dict:
    import sherpa_onnx

    samples, sr = read_wav(args.inp)
    if sr != SAMPLE_RATE:
        raise ValueError(f"GTCRN 需要 {SAMPLE_RATE}Hz 输入，实际 {sr}Hz")
    model = Path(args.model).expanduser()
    if not model.exists():
        raise FileNotFoundError(f"GTCRN 模型不存在: {model}")
    cfg = sherpa_onnx.OfflineSpeechDenoiserConfig(
        model=sherpa_onnx.OfflineSpeechDenoiserModelConfig(
            gtcrn=sherpa_onnx.OfflineSpeechDenoiserGtcrnModelConfig(model=str(model)),
            num_threads=args.threads,
            provider="cpu",
        )
    )
    denoiser = sherpa_onnx.OfflineSpeechDenoiser(cfg)
    t0 = time.time()
    res = denoiser(samples, sr)
    out = list(res.samples)
    write_wav(args.out, out, res.sample_rate)
    return {
        "ok": True,
        "engine": "gtcrn-sherpa-onnx",
        "sherpa_onnx": getattr(sherpa_onnx, "__version__", ""),
        "sample_rate": res.sample_rate,
        "seconds": round(len(out) / max(1, res.sample_rate), 2),
        "elapsed_s": round(time.time() - t0, 2),
        "rms_in_db": round(_rms_db(samples), 1),
        "rms_out_db": round(_rms_db(out), 1),
    }


def cmd_transcribe(args: argparse.Namespace) -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import stt_local

    if not stt_local.available():
        return {"ok": False, "error": f"SenseVoice 模型缺失: {stt_local.MODEL_DIR}"}
    text = stt_local.transcribe_wav(args.wav).strip()
    return {"ok": True, "text": text}


def main() -> int:
    ap = argparse.ArgumentParser(prog="audio_worker")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("denoise")
    p.add_argument("--model", required=True, help="gtcrn_simple.onnx 路径")
    p.add_argument("--in", dest="inp", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--threads", type=int, default=4)
    p.set_defaults(func=cmd_denoise)

    p = sub.add_parser("transcribe")
    p.add_argument("--wav", required=True)
    p.set_defaults(func=cmd_transcribe)

    args = ap.parse_args()
    try:
        result = args.func(args)
    except Exception as e:  # noqa: BLE001
        result = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
