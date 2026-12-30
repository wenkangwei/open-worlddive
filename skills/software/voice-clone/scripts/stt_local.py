#!/usr/bin/env python3
"""Local STT fallback for voice-clone (copied from media-voice/stt_engine.py; self-contained).

sherpa-onnx + SenseVoice-small (int8 ONNX).

选型（2026-12-14）：中文质量 SenseVoice-small > whisper-medium > whisper-small ≫
vosk-small（vosk-model-small-cn 用户实测效果差，只作手机端兜底）。int8 量化 +
onnxruntime CPU 推理，5 秒语音亚秒级返回；RTX 5070 (Blackwell sm_120) 在
ctranslate2/whisper 生态兼容风险高且短语音 GPU 无收益，暂不启用 GPU。

模型（机器本地资产，不进 git）：
  ~/.local/share/sherpa-onnx/sense-voice-zh/{model.int8.onnx,tokens.txt}
  来源 hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

MODEL_DIR = Path(os.environ.get(
    "NIJI_STT_MODEL_DIR",
    str(Path.home() / ".local/share/sherpa-onnx/sense-voice-zh"),
))
SAMPLE_RATE = 16000

_lock = threading.Lock()  # OfflineRecognizer.decode 串行化（bridge 是多线程 HTTP）
_recognizer = None  # type: ignore[var-annotated]  # 懒加载，首次调用后常驻


def available() -> bool:
    return (MODEL_DIR / "model.int8.onnx").exists() and (MODEL_DIR / "tokens.txt").exists()


def _get():
    global _recognizer
    if _recognizer is None:
        import sherpa_onnx
        _recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(MODEL_DIR / "model.int8.onnx"),
            tokens=str(MODEL_DIR / "tokens.txt"),
            use_itn=True,      # 数字归一化：「三点五个点」→「3.5 个点」
            num_threads=2,
        )
    return _recognizer


def transcribe_wav(path: str) -> str:
    """16-bit PCM WAV → 文本（中文为主，多语混合）。"""
    samples, sr = _read_wav(path)
    if sr != SAMPLE_RATE:
        samples = _resample(samples, sr, SAMPLE_RATE)
    rec = _get()
    with _lock:
        stream = rec.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        rec.decode_stream(stream)
    return (stream.result.text or "").strip()


def _read_wav(path: str) -> tuple[list[float], int]:
    """16-bit PCM WAV → (samples, sample_rate)。stdlib 实现（sherpa-onnx 2.0.3 移除了 read_wave）。"""
    import array
    import wave

    with wave.open(path, "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw != 2:
        raise ValueError(f"仅支持 16-bit PCM WAV（sampwidth={sw}）")
    shorts = array.array("h")
    shorts.frombytes(raw)
    if ch > 1:
        merged = (
            sum(shorts[i * ch:(i + 1) * ch]) // ch
            for i in range(len(shorts) // ch)
        )
        shorts = array.array("h", merged)
    return [s / 32768.0 for s in shorts], sr


def _resample(samples: list[float], sr: int, target: int) -> list[float]:
    """线性插值重采样；短语音够用，不引入依赖。"""
    if sr <= 0 or not samples:
        return samples
    n = round(len(samples) * target / sr)
    if n <= 0:
        return []
    ratio = len(samples) / n
    out: list[float] = []
    for i in range(n):
        pos = i * ratio
        lo = int(pos)
        hi = min(lo + 1, len(samples) - 1)
        frac = pos - lo
        out.append(samples[lo] * (1 - frac) + samples[hi] * frac)
    return out
