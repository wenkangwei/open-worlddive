"""本地语音：STT 用 mlx-whisper（Apple Silicon），TTS 用 macOS say 或 piper。

全部在本机完成，不访问外部服务。配置项：
- A2A_STT_MODEL     mlx-whisper 模型（默认 mlx-community/whisper-tiny，可换 whisper-small-mlx）
- A2A_TTS_VOICE     say 音色（默认 Tingting）
- A2A_TTS_RATE      say 语速（默认 190）
- A2A_PIPER_MODEL   可选，piper .onnx 模型路径；配置且 piper 可用时优先于 say
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path


class VoiceService:
    def __init__(self):
        self.stt_model = os.environ.get("A2A_STT_MODEL", "mlx-community/whisper-tiny")
        self.tts_voice = os.environ.get("A2A_TTS_VOICE", "Tingting")
        self.tts_rate = os.environ.get("A2A_TTS_RATE", "190")
        self.piper_model = os.environ.get("A2A_PIPER_MODEL", "")
        self._mlx = None
        self._mlx_error = ""
        self._lock = threading.Lock()

    # ------------------------------------------------------------ STT
    def _load_mlx(self):
        if self._mlx is not None:
            return self._mlx
        try:
            import mlx_whisper
        except Exception as exc:
            self._mlx_error = f"{type(exc).__name__}: {exc}"
            raise RuntimeError(f"mlx-whisper 不可用（{self._mlx_error}）")
        self._mlx = mlx_whisper
        return self._mlx

    def transcribe(self, audio_path: Path) -> dict:
        mlx = self._load_mlx()
        t0 = time.monotonic()
        with self._lock:  # MLX 推理串行化，避免并发争显存
            out = mlx.transcribe(
                str(audio_path),
                path_or_hf_repo=self.stt_model,
                language="zh",
                initial_prompt="以下是普通话对话。",
                verbose=False,
            )
        return {
            "text": (out.get("text") or "").strip(),
            "language": out.get("language") or "zh",
            "ms": int((time.monotonic() - t0) * 1000),
        }

    def warm(self) -> None:
        """后台预热模型，避免第一次说话时等 Metal 编译。"""
        try:
            import numpy as np
            mlx = self._load_mlx()
            with self._lock:
                mlx.transcribe(
                    np.zeros(8000, dtype=np.float32),
                    path_or_hf_repo=self.stt_model,
                    language="zh",
                    verbose=False,
                )
        except Exception as exc:
            self._mlx_error = f"{type(exc).__name__}: {exc}"

    # ------------------------------------------------------------ TTS
    def _piper_bin(self) -> str:
        exe = shutil.which("piper")
        if exe:
            return exe
        cand = Path(sys.executable).with_name("piper")
        return str(cand) if cand.exists() else ""

    def tts_wav(self, text: str, voice: str | None = None) -> bytes:
        text = " ".join((text or "").split())[:400]
        if not text:
            raise ValueError("text 不能为空")
        if self.piper_model and self._piper_bin():
            try:
                return self._piper(text)
            except Exception:
                pass  # piper 失败时退回系统 TTS
        return self._say(text, voice)

    def _piper(self, text: str) -> bytes:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "tts.wav"
            subprocess.run(
                [self._piper_bin(), "--model", self.piper_model, "--output_file", str(out)],
                input=text + "\n", text=True, capture_output=True, check=True, timeout=60,
            )
            return out.read_bytes()

    def _say(self, text: str, voice: str | None = None) -> bytes:
        exe = shutil.which("say")
        if not exe:
            raise RuntimeError("TTS 不可用：需要 macOS say 或配置 A2A_PIPER_MODEL")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "tts.wav"
            subprocess.run(
                [exe, "-v", voice or self.tts_voice, "-r", str(self.tts_rate),
                 "-o", str(out), "--file-format=WAVE", "--data-format=LEI16@22050", text],
                check=True, capture_output=True, timeout=60,
            )
            return out.read_bytes()

    # ------------------------------------------------------------ 状态
    def status(self) -> dict:
        try:
            self._load_mlx()
            stt_ok = bool(shutil.which("ffmpeg"))
            stt_err = "" if stt_ok else "需要 ffmpeg 解码 WebM 录音"
        except Exception as exc:
            stt_ok, stt_err = False, str(exc)
        if self.piper_model and self._piper_bin():
            tts = {"available": True, "engine": "piper", "voice": Path(self.piper_model).stem, "error": ""}
        elif shutil.which("say"):
            tts = {"available": True, "engine": "say", "voice": self.tts_voice, "error": ""}
        else:
            tts = {"available": False, "engine": "", "voice": "", "error": "需要 macOS say 或 piper"}
        return {
            "stt": {"available": stt_ok, "engine": "mlx-whisper", "model": self.stt_model,
                    "error": stt_err},
            "tts": tts,
        }
