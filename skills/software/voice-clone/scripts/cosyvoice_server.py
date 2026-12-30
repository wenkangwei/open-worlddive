#!/usr/bin/env python3
"""Niji TTS server: CosyVoice2 zero-shot 声线克隆（loopback :8792）。

bridge /v1/tts 优先转发本服务（克隆声线），失败降级 Piper。
选型（2026-12-15，用户拍板）：CosyVoice2（阿里 FunAudioLLM）零样本克隆，
3-10 秒参考音频即可；GPU 优先（RTX 5070 sm_120 / torch cu128），CPU 兜底。

参考音频（授权素材，机器本地不入 git）：
  ~/.local/share/cosyvoice/ref/ref.wav  干净语音 5~15s（16bit PCM）
  ~/.local/share/cosyvoice/ref/ref.txt  逐字文稿
无参考时用内置音色「中文女」保证服务可用。

运行环境：~/.local/share/cosyvoice/venv（独立 venv，torch 等 2GB+ 不污染系统）
  资产：~/.local/share/cosyvoice/{CosyVoice(源码), pretrained_models/, venv/}
"""
from __future__ import annotations

import os

# vLLM V1 引擎关多进程：自定义 CosyVoice2ForCausalLM 注册在进程内，spawn 子进程会丢失
os.environ.setdefault("VLLM_ENABLE_V1_MULTIPROCESSING", "0")

import argparse
import io
import json
import re
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import torch

COSY_DIR = Path.home() / ".local/share/cosyvoice"
sys.path.insert(0, str(COSY_DIR / "CosyVoice"))
sys.path.insert(0, str(COSY_DIR / "CosyVoice/third_party/Matcha-TTS"))  # matcha 子模块
MODEL_DIR = COSY_DIR / "pretrained_models/CosyVoice2-0.5B"
REF_WAV = COSY_DIR / "ref/ref.wav"
REF_TXT = COSY_DIR / "ref/ref.txt"
SAMPLE_RATE = 24000  # CosyVoice2 输出采样率

_state = {"model": None, "prompt_text": None, "prompt_wav": None, "spk_id": "", "ref_sig": None}
_synth_lock = threading.Lock()


def load_model() -> None:
    from cosyvoice.cli.cosyvoice import CosyVoice2

    device = "cuda" if torch.cuda.is_available() else "cpu"
    use_vllm = False
    if device == "cuda":
        try:
            from vllm import ModelRegistry
            from cosyvoice.vllm.cosyvoice2 import CosyVoice2ForCausalLM
            ModelRegistry.register_model("CosyVoice2ForCausalLM", CosyVoice2ForCausalLM)
            use_vllm = True
        except Exception as e:
            print(f"[cosyvoice] vllm unavailable, fallback PyTorch: {e}", flush=True)
    model = CosyVoice2(
        str(MODEL_DIR), load_jit=False, load_trt=False, load_vllm=use_vllm,
        fp16=(device == "cuda"),
    )
    _state["model"] = model
    _load_ref_if_needed(force=True)
    mode = "zero-shot(参考音频)" if _state["prompt_wav"] else "内置音色(中文女)"
    print(f"[cosyvoice] ready: device={device}, mode={mode}, vllm={use_vllm}", flush=True)


def _ref_signature():
    try:
        return (REF_WAV.stat().st_mtime_ns, REF_WAV.stat().st_size,
                REF_TXT.stat().st_mtime_ns, REF_TXT.stat().st_size)
    except OSError:
        return None


def _load_ref_if_needed(force: bool = False) -> None:
    """参考文件变了就热加载（add_zero_shot_spk），无需重启服务/重载 vLLM。"""
    sig = _ref_signature()
    if not force and sig == _state.get("ref_sig"):
        return
    model = _state["model"]
    if sig is None:
        _state.update({"prompt_text": None, "prompt_wav": None, "spk_id": "", "ref_sig": None})
        return
    try:
        text = REF_TXT.read_text(encoding="utf-8").strip()
        if not text:
            return
        if force or _state.get("prompt_wav") != str(REF_WAV):
            _state["prompt_text"] = text
            _state["prompt_wav"] = str(REF_WAV)
        model.add_zero_shot_spk(text, str(REF_WAV), "niji")
        _state["spk_id"] = "niji"
        _state["ref_sig"] = sig
        print(f"[cosyvoice] ref loaded/reloaded sig={sig[0]}", flush=True)
    except Exception as e:
        print(f"[cosyvoice] add_zero_shot_spk failed: {e}", flush=True)


def _lang_hint(text: str) -> str:
    """粗分语言：ja（假名）> ko > zh（汉字）> en；空串=未知。"""
    t = text or ""
    if re.search(r"[\u3040-\u30ff]", t):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", t):
        return "ko"
    if re.search(r"[\u4e00-\u9fff]", t):
        return "zh"
    if re.search(r"[A-Za-z]", t):
        return "en"
    return ""


def synth(text: str) -> bytes:
    model = _state["model"]
    with _synth_lock:
        _load_ref_if_needed()
        if _state["prompt_wav"]:
            p_lang = _lang_hint(_state.get("prompt_text") or "")
            t_lang = _lang_hint(text)
            cross = bool(p_lang and t_lang and p_lang != t_lang)
            if cross:
                # 跨语言克隆（如日语参考音频 → 中文播报）：用 cross_lingual 去掉 LLM 侧的
                # 参考文本/语音 token，只用 flow/embedding 借音色，避免中日混合/口语不清。
                print(f"[cosyvoice] synth cross_lingual prompt={p_lang} tts={t_lang} text={text[:30]}", flush=True)
                results = model.inference_cross_lingual(
                    text, _state["prompt_wav"], zero_shot_spk_id=_state["spk_id"], stream=False,
                )
            else:
                results = model.inference_zero_shot(
                    text, _state["prompt_text"], _state["prompt_wav"],
                    zero_shot_spk_id=_state["spk_id"], stream=False,
                )
        else:
            results = model.inference_sft(text, "中文女", stream=False)
    pieces = [r["tts_speech"].squeeze(0).float().cpu().numpy() for r in results]
    audio = np.concatenate(pieces) if pieces else np.zeros(1, dtype=np.float32)
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)
    return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("[cosyvoice] " + fmt % args + "\n")

    def do_GET(self):
        if self.path in ("/health", "/"):
            body = json.dumps({
                "ok": _state["model"] is not None,
                "mode": "zero-shot" if _state["prompt_wav"] else "builtin",
                "device": "cuda" if torch.cuda.is_available() else "cpu",
                "hot_reload": True,
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path != "/v1/tts":
            self.send_response(404)
            self.end_headers()
            return
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            text = str(json.loads(raw.decode()).get("text") or "").strip()[:500]
        except (ValueError, UnicodeDecodeError):
            self.send_response(400)
            self.end_headers()
            return
        if not text:
            self.send_response(400)
            self.end_headers()
            return
        try:
            audio = synth(text)
        except Exception as e:
            body = json.dumps({"error": str(e)}).encode()
            self.send_response(500)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(audio)))
        self.end_headers()
        self.wfile.write(audio)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8792)
    args = ap.parse_args()
    load_model()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    srv.daemon_threads = True
    print(f"[cosyvoice] serving http://{args.host}:{args.port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
