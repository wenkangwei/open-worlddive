#!/usr/bin/env python3
"""voice-clone: 角色语音上传 → 人声参考提取 → 启动 CosyVoice2(vLLM) 克隆服务 → 合成试听。

子命令：
  setup      输入 mp4/mp3/wav + 文字 → ref.wav/ref.txt → 重启 TTS 服务 → 试听合成/播放
  list/use/rename/delete 多声线库管理（列出/切换/改名/删除）
  status     查看当前参考声线 + TTS 服务状态
  self-check 依赖/模型/服务自检

自包含：只依赖本目录 scripts/（cosyvoice_server.py / stt_local.py）+ 机器本地模型资产。
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from pathlib import Path

SR = 16000
MAX_REF_S = 30.0
MIN_REF_S = 2.0
SERVICE_PORT = 8792
DEFAULT_REF_DIR = Path.home() / ".local/share/cosyvoice/ref"
VOICES_DIR = Path.home() / ".local/share/cosyvoice/voices"
MODEL_DIR = Path.home() / ".local/share/cosyvoice/pretrained_models/CosyVoice2-0.5B"
VENV_VLLM = Path.home() / ".local/share/cosyvoice/venv_vllm/bin/python"
VENV_OLD = Path.home() / ".local/share/cosyvoice/venv/bin/python3"
CACHE_DIR = Path.home() / ".cache/voice-clone"
DEFAULT_LOG = CACHE_DIR / "cosyvoice-server.log"
DEFAULT_PREVIEW = CACHE_DIR / "preview.wav"
SERVER_SCRIPT = Path(__file__).resolve().with_name("cosyvoice_server.py")
WORKER_SCRIPT = Path(__file__).resolve().with_name("audio_worker.py")
GTCRN_MODEL = Path.home() / ".local/share/sherpa-onnx/speech-enhancement/gtcrn_simple.onnx"

# 参考音频清洁流水线参数（2026-12-19 对比实测后定值，详见 references/notes.md）
SNR_CLEAN_DB = 28.0          # p95-p10 动态范围 ≥ 此值视为人声已干净，自动跳过神经去噪
BGM_FLATNESS_MAX = 0.08      # 低声区平坦度低于此值 → 连续背景偏音乐/谐波（白噪 ~0.5）
BGM_RESIDUAL_DB = -2.0       # demucs 伴奏/人声能量比高于此值才采信分离结果
LOUDNORM_I = -20.0           # 参考音频目标响度 LUFS（业界语音参考常用 -20~-18）
LOUDNORM_TP = -1.5
LOUDNORM_LRA = 7.0

AUDIO_EXTS = {".mp4", ".mp3", ".m4a", ".wav", ".webm", ".mov", ".aac", ".flac", ".ogg", ".opus", ".3gp"}


def die(msg: str, code: int = 2) -> None:
    print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    raise SystemExit(code)


def run(cmd: list[str], timeout: int = 120, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)


def wav_info(path: Path) -> dict:
    with wave.open(str(path), "rb") as w:
        return {
            "channels": w.getnchannels(),
            "sample_width": w.getsampwidth(),
            "framerate": w.getframerate(),
            "seconds": round(w.getnframes() / max(1, w.getframerate()), 2),
        }


def probe_duration(path: Path) -> float:
    p = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)], timeout=60)
    try:
        return float(p.stdout.strip())
    except ValueError:
        return 0.0


def _probe_sherpa_python(py: str) -> dict | None:
    try:
        p = run([py, "-c",
                 "import json, sherpa_onnx as s;"
                 "print(json.dumps({'version': getattr(s, '__version__', ''),"
                 "'denoiser': hasattr(s, 'OfflineSpeechDenoiser')}))"], timeout=20)
    except Exception:
        return None
    if p.returncode != 0:
        return None
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])
    except Exception:
        return None


_SHERPA_PY_CACHE: list = []


def find_sherpa_python() -> tuple[str, dict] | None:
    """找一个能 import sherpa_onnx 的解释器（当前解释器优先；可 env 覆盖）。"""
    if _SHERPA_PY_CACHE:
        return _SHERPA_PY_CACHE[0]
    cands: list[str] = []
    env_py = os.environ.get("VOICE_CLONE_SHERPA_PYTHON")
    if env_py:
        cands.append(env_py)
    cands += [sys.executable, "/usr/bin/python3", shutil.which("python3") or ""]
    seen: set[str] = set()
    for py in cands:
        if not py or py in seen:
            continue
        seen.add(py)
        if not Path(py).exists():
            continue
        info = _probe_sherpa_python(py)
        if info is not None:
            _SHERPA_PY_CACHE.append((py, info))
            return _SHERPA_PY_CACHE[0]
    _SHERPA_PY_CACHE.append(None)
    return None


_DEMUCS_CMD_CACHE: list = []


def find_demucs_cmd() -> list[str] | None:
    """找 demucs 命令前缀（[bin] 或 [python, -m, demucs]）；找不到返回 None。"""
    if _DEMUCS_CMD_CACHE:
        return _DEMUCS_CMD_CACHE[0]
    cands: list[list[str]] = []
    env_bin = os.environ.get("VOICE_CLONE_DEMUCS_BIN")
    if env_bin:
        cands.append([env_bin])
    env_py = os.environ.get("VOICE_CLONE_DEMUCS_PYTHON")
    if env_py:
        cands.append([env_py, "-m", "demucs"])
    w = shutil.which("demucs")
    if w:
        cands.append([w])
    for pat in ("~/miniconda3/envs/*/bin/demucs",
                "~/workspace/miniconda3/envs/*/bin/demucs",
                "~/miniforge3/envs/*/bin/demucs",
                "~/.local/share/cosyvoice/venv*/bin/demucs"):
        cands += [[p] for p in sorted(glob.glob(os.path.expanduser(pat)))]
    found = None
    for cmd in cands:
        exe = cmd[0]
        if Path(exe).exists() and os.access(exe, os.X_OK):
            found = cmd
            break
        w2 = shutil.which(exe)
        if w2:
            found = [w2] + cmd[1:]
            break
    _DEMUCS_CMD_CACHE.append(found)
    return found


def _has_numpy() -> bool:
    try:
        import numpy  # noqa: F401
        return True
    except ImportError:
        return False


def analyze_audio(path: Path) -> dict:
    """16k 单声道 s16 WAV 的粗粒度质量分析（帧能量分位 + 谱平坦度）。

    snr_db = p95-p10（说话电平与底噪差距）；flatness_low = 低声帧的谱平坦度
    （白噪 ~0.5，音乐/谐波 ~0.01-0.03，数字静音接近 0）。
    """
    try:
        import numpy as np
    except ImportError:
        return {"available": False, "error": "numpy 不可用"}
    try:
        with wave.open(str(path), "rb") as w:
            sr, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
            raw = w.readframes(w.getnframes())
    except Exception as e:
        return {"available": False, "error": str(e)}
    if sw != 2 or ch != 1 or sr != SR:
        return {"available": False, "error": f"非 16k 单声道 s16 WAV: sr={sr} ch={ch} sw={sw}"}
    a = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if a.size < 400:
        return {"available": False, "error": "音频过短"}
    a = a[: sr * 300]  # 分析只看前 5 分钟，避免超长素材内存/耗时膨胀
    fl, hop = 400, 160  # 25ms 帧 / 10ms 步进
    nfr = 1 + max(0, (a.size - fl) // hop)
    frames = np.lib.stride_tricks.sliding_window_view(a, fl)[::hop][:nfr]
    energy = 10.0 * np.log10(np.mean(frames * frames, axis=1) + 1e-12)
    p10, p50, p90, p95 = (float(x) for x in np.percentile(energy, [10, 50, 90, 95]))
    mag = np.abs(np.fft.rfft(frames * np.hanning(fl), axis=1)) ** 2 + 1e-12
    flat = np.exp(np.mean(np.log(mag), axis=1)) / np.mean(mag, axis=1)
    low = energy <= np.percentile(energy, 25)
    flat_low = float(np.median(flat[low])) if low.any() else float(np.median(flat))
    rms_db = 10.0 * math.log10(float(np.mean(a * a)) + 1e-12)
    peak_db = 20.0 * math.log10(max(float(np.max(np.abs(a))), 1e-9))
    return {
        "available": True,
        "duration_s": round(a.size / sr, 2),
        "snr_db": round(p95 - p10, 1),
        "noise_floor_db": round(p10, 1),
        "p50_db": round(p50, 1),
        "p90_db": round(p90, 1),
        "p95_db": round(p95, 1),
        "flatness_low": round(flat_low, 4),
        "rms_db": round(rms_db, 1),
        "peak_db": round(peak_db, 1),
    }


def mean_volume_db(path: Path) -> float | None:
    """ffmpeg volumedetect mean_volume（相对同口径比较伴奏/人声能量比）。"""
    p = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "volumedetect",
             "-f", "null", "-"], timeout=180)
    m = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", p.stderr)
    return float(m.group(1)) if m else None


def measure_lufs(path: Path) -> float | None:
    p = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "ebur128",
             "-f", "null", "-"], timeout=120)
    found = re.findall(r"I:\s*(-?[\d.]+)\s*LUFS", p.stderr)
    return float(found[-1]) if found else None


def speech_spans(src: Path, noise: str = "-30dB", min_gap: float = 0.6,
                 min_span: float = 0.5) -> tuple[list[tuple[float, float]], float]:
    """silencedetect 切出连续语音段（返回 [(start,end)...], 总时长）。"""
    proc = run(["ffmpeg", "-i", str(src), "-af", f"silencedetect=noise={noise}:d={min_gap}",
                "-f", "null", "-"], timeout=300)
    log = proc.stderr
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", log)]
    dur = probe_duration(src)
    spans: list[tuple[float, float]] = []
    prev = 0.0
    for s, e in zip(starts, ends + [dur]):
        if s - prev > min_span:
            spans.append((prev, min(s, dur)))
        prev = min(e, dur)
    if dur - prev > min_span:
        spans.append((prev, dur))
    return spans, dur


def auto_window(src: Path, noise: str = "-30dB") -> tuple[float, float]:
    """选最长连续语音段（capped 12s）；无静音界则取前 12s。"""
    spans, dur = speech_spans(src, noise=noise)
    if not spans:
        return (min(2.0, dur), min(12.0, dur))
    s0, s1 = max(spans, key=lambda p: p[1] - p[0])
    length = min(12.0, s1 - s0)
    return (s0, s0 + length)


def extract_wav(src: Path, out_wav: Path, ss: float | None = None, t: float | None = None,
                ar: int = SR, ac: int = 1) -> None:
    ff = ["ffmpeg", "-v", "error", "-y"]
    if ss is not None:
        ff += ["-ss", f"{ss:.3f}"]
    if t is not None:
        ff += ["-t", f"{t:.3f}"]
    ff += ["-i", str(src), "-vn", "-ac", str(ac), "-ar", str(ar), "-sample_fmt", "s16", str(out_wav)]
    p = run(ff, timeout=300)
    if p.returncode != 0:
        die(f"ffmpeg 提取/转码失败: {p.stderr.strip()[:300]}")


def validate_ref_wav(out_wav: Path) -> dict:
    info = wav_info(out_wav)
    if info["channels"] != 1 or info["framerate"] != SR:
        die(f"音频产物校验失败: {info}")
    if info["seconds"] > MAX_REF_S:
        die(f"参考段 {info['seconds']}s 超过 {MAX_REF_S}s；请用 --start/--duration 或 --auto 裁剪")
    if info["seconds"] < MIN_REF_S:
        die(f"参考段 {info['seconds']}s 太短（<{MIN_REF_S}s）")
    return info


def separate_vocals(src: Path, tmpdir: Path, cmd: list[str]) -> dict:
    """demucs 两轨分离：44.1k 立体声送模型 → vocals 转回 16k 单声道；计算伴奏残余比。"""
    in_wav = tmpdir / "demucs_in.wav"
    extract_wav(src, in_wav, ar=44100, ac=2)
    out_root = tmpdir / "demucs"
    p = run(cmd + ["--two-stems=vocals", "-n", "htdemucs", "-o", str(out_root), str(in_wav)],
            timeout=900)
    if p.returncode != 0:
        die(f"demucs 失败: {(p.stderr or p.stdout).strip()[-300:]}")
    vocs = sorted(out_root.rglob("vocals.wav"))
    nos = sorted(out_root.rglob("no_vocals.wav"))
    if not vocs:
        die("demucs 未产出 vocals.wav")
    voc16 = tmpdir / "vocals16.wav"
    extract_wav(vocs[-1], voc16)
    residual = None
    if nos:
        v_db, n_db = mean_volume_db(vocs[-1]), mean_volume_db(nos[-1])
        if v_db is not None and n_db is not None:
            residual = round(n_db - v_db, 1)
    return {"vocals": voc16, "residual_db": residual, "cmd": " ".join(cmd)}


def denoise_gtcrn(wav: Path, out: Path) -> dict | None:
    """GTCRN 去噪；缺 sherpa-onnx/模型/失败时返回 None 或 ok=False（由调用方兜底）。"""
    if not GTCRN_MODEL.exists():
        return None
    sp = find_sherpa_python()
    if not sp:
        return None
    py, info = sp
    if not info.get("denoiser"):
        return None
    p = run([py, str(WORKER_SCRIPT), "denoise", "--model", str(GTCRN_MODEL),
             "--in", str(wav), "--out", str(out)], timeout=600)
    if p.returncode != 0:
        return {"ok": False, "error": (p.stderr.strip() or p.stdout.strip())[-200:]}
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])
    except Exception:
        return {"ok": False, "error": f"worker 输出无法解析: {p.stdout[:120]}"}


def denoise_ffmpeg(wav: Path, out: Path) -> dict:
    p = run(["ffmpeg", "-v", "error", "-y", "-i", str(wav),
             "-af", "highpass=f=60,afftdn=nr=12:nf=-35:tn=1",
             "-ar", str(SR), "-ac", "1", "-sample_fmt", "s16", str(out)], timeout=300)
    if p.returncode != 0:
        die(f"ffmpeg 降噪失败: {p.stderr.strip()[:200]}")
    return {"ok": True, "engine": "ffmpeg-afftdn"}


def loudnorm_to_ref(in_wav: Path, out_wav: Path) -> dict:
    """两遍 loudnorm（线性增益模式）→ 16k 单声道 s16；失败则原样转码并标记 applied=False。"""
    filt = f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA}"
    p1 = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(in_wav),
              "-af", filt + ":print_format=json", "-f", "null", "-"], timeout=120)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p1.stderr, re.S)
    measured = None
    if m:
        try:
            measured = json.loads(m.group(0))
        except Exception:
            measured = None
    p2 = None
    if measured:
        af = (f"{filt}:measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
              f":measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}"
              f":offset={measured['target_offset']}:linear=true")
        p2 = run(["ffmpeg", "-v", "error", "-y", "-i", str(in_wav), "-af", af,
                  "-ar", str(SR), "-ac", "1", "-sample_fmt", "s16", str(out_wav)], timeout=120)
    if p2 is None or p2.returncode != 0:
        p3 = run(["ffmpeg", "-v", "error", "-y", "-i", str(in_wav), "-ar", str(SR),
                  "-ac", "1", "-sample_fmt", "s16", str(out_wav)], timeout=120)
        if p3.returncode != 0:
            die(f"音频导出失败: {p3.stderr.strip()[:200]}")
        return {"applied": False, "error": (p2.stderr.strip()[:200] if p2 else "loudnorm 测量失败")}
    return {"applied": True, "target_lufs": LOUDNORM_I, "lufs": measure_lufs(out_wav),
            "peak_db": wav_peak_db(out_wav)}


def wav_peak_db(path: Path) -> float | None:
    p = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "volumedetect",
             "-f", "null", "-"], timeout=120)
    m = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", p.stderr)
    return float(m.group(1)) if m else None


def clean_chain(src: Path, tmpdir: Path, args: argparse.Namespace, notes: list[str]) -> dict:
    """解码 → (demucs 人声分离) → (GTCRN/ffmpeg 去噪) → 高通；返回处理后的 16k 单声道 WAV。

    auto 策略（阈值见文件顶部常量，依据见 references/notes.md）：
      1) 分离：动态范围小且低声区偏谐波（音乐/伴奏）时尝试 demucs；分离后用伴奏/人声
         能量比校验，不入耳则保留原音（避免对干净人声过度处理）。
      2) 去噪：当前音频 snr_db < SNR_CLEAN_DB 才去噪（GTCRN 优先，ffmpeg afftdn 兜底）。
    """
    work = tmpdir / "full16.wav"
    extract_wav(src, work)
    before = analyze_audio(work)
    stages: list[dict] = []
    if getattr(args, "no_clean", False):
        notes.append("已跳过清洁链（--no-clean，原始人声直接进模型）")
        return {"work": work, "stages": [], "before": before, "after": before}
    sep_mode = (getattr(args, "separate_vocals", None) or "auto").lower()
    den_mode = (getattr(args, "denoise", None) or "auto").lower()

    # 1) BGM / 伴奏 → 人声分离
    want_sep = sep_mode == "always"
    if sep_mode == "auto" and before.get("available"):
        if before["snr_db"] < SNR_CLEAN_DB and before["flatness_low"] < BGM_FLATNESS_MAX:
            want_sep = True
    if want_sep:
        cmd = find_demucs_cmd()
        if not cmd:
            if sep_mode == "always":
                die("未找到 demucs，无法分离人声；请安装 demucs 或设置 VOICE_CLONE_DEMUCS_BIN"
                    "（见 references/requirements.md）")
            notes.append("检测到疑似背景伴奏，但未找到 demucs，跳过人声分离")
        else:
            sep = separate_vocals(src, tmpdir, cmd)
            residual = sep["residual_db"]
            accept = sep_mode == "always" or residual is None or residual > BGM_RESIDUAL_DB
            if accept:
                work = sep["vocals"]
                stages.append({"stage": "separate_vocals", "engine": "demucs-htdemucs",
                               "residual_db": residual})
                notes.append(f"demucs 已分离人声（伴奏残余 {residual:+.1f} dB）"
                             if residual is not None else "demucs 已分离人声")
            else:
                notes.append(f"demucs 未发现显著伴奏（残余 {residual:+.1f} dB），保留原音")

    # 2) 人声去噪：用“分离后”的音频重新评估噪声水平再决定
    cur = analyze_audio(work)
    want_den = den_mode == "on"
    if den_mode == "auto":
        if not cur.get("available"):
            notes.append("缺少 numpy，跳过自动去噪判定（可用 --denoise on 强制）")
        elif cur["snr_db"] < SNR_CLEAN_DB:
            want_den = True
    if want_den:
        den_out = tmpdir / "denoised.wav"
        r = denoise_gtcrn(work, den_out)
        if r and r.get("ok"):
            work = den_out
            stages.append({"stage": "denoise", "engine": "gtcrn-sherpa-onnx"})
            notes.append("GTCRN 人声去噪")
        else:
            denoise_ffmpeg(work, den_out)
            work = den_out
            stages.append({"stage": "denoise", "engine": "ffmpeg-afftdn",
                           "gtcrn_error": (r or {}).get("error")})
            notes.append("ffmpeg afftdn 人声去噪（GTCRN 不可用）")

    # 3) 高通：始终去掉低频隆隆声/直流偏移
    hp_out = tmpdir / "highpass.wav"
    p = run(["ffmpeg", "-v", "error", "-y", "-i", str(work), "-af", "highpass=f=60",
             "-ar", str(SR), "-ac", "1", "-sample_fmt", "s16", str(hp_out)], timeout=300)
    if p.returncode == 0:
        work = hp_out
        stages.append({"stage": "highpass", "hz": 60})
    after = analyze_audio(work)
    return {"work": work, "stages": stages, "before": before, "after": after}


def choose_window(work: Path, dur: float, args: argparse.Namespace,
                  metrics: dict) -> tuple[float, float | None, bool, str]:
    """决定截取窗口；返回 (start, duration, trimmed_edge, note)。"""
    if args.start is not None or args.duration is not None:
        ss = float(args.start) if args.start is not None else 0.0
        t = float(args.duration) if args.duration is not None else max(0.0, dur - ss)
        return ss, t, False, ""
    noise = (f"{metrics['p95_db'] - 22.0:.1f}dB"
             if metrics.get("available") and "p95_db" in metrics else "-35dB")
    if args.auto or dur > MAX_REF_S:
        s0, s1 = auto_window(work, noise=noise)
        note = (f"素材 {dur:.1f}s 超过 {MAX_REF_S}s，自动选最长语音段 {s0:.1f}s+{s1 - s0:.1f}s"
                if dur > MAX_REF_S else f"自动选段 {s0:.1f}s+{s1 - s0:.1f}s")
        return s0, s1 - s0, False, note
    spans, _ = speech_spans(work, noise=noise)
    if spans:
        pad = 0.15
        s = max(0.0, spans[0][0] - pad)
        e = min(dur, spans[-1][1] + pad)
        if e - s >= MIN_REF_S + 1.0 and (s > 0.2 or dur - e > 0.2):
            removed = (dur - (e - s))
            return s, e - s, True, f"裁掉首尾静音 {removed:.2f}s（保留 {e - s:.2f}s）"
    return 0.0, dur, False, ""


def transcribe_local(wav_path: Path) -> str:
    sp = find_sherpa_python()
    if sp:
        py, _info = sp
        p = run([py, str(WORKER_SCRIPT), "transcribe", "--wav", str(wav_path)], timeout=300)
        if p.returncode == 0:
            try:
                r = json.loads(p.stdout.strip().splitlines()[-1])
                if r.get("ok"):
                    return (r.get("text") or "").strip()
            except Exception:
                pass
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import stt_local
        if stt_local.available():
            return stt_local.transcribe_wav(str(wav_path)).strip()
    except Exception:
        pass
    return ""


def normalize_text(text: str) -> str:
    lines = [ln.strip() for ln in text.replace("\r", "\n").split("\n")]
    return " ".join(x for x in lines if x).strip()


def find_input(args: argparse.Namespace) -> Path:
    if args.input:
        p = Path(args.input).expanduser()
        if not p.exists():
            die(f"输入文件不存在: {p}")
        return p
    if args.latest:
        dirs = []
        if os.environ.get("VOICE_CLONE_UPLOAD_DIR"):
            dirs.append(Path(os.environ["VOICE_CLONE_UPLOAD_DIR"]))
        repo = Path(__file__).resolve().parents[4]
        dirs.append(repo / ".agent/data/media/attachments")
        dirs.append(CACHE_DIR / "uploads")
        cands: list[Path] = []
        for d in dirs:
            if d.is_dir():
                cands += [f for f in d.iterdir()
                          if f.is_file() and f.suffix.lower() in AUDIO_EXTS]
        if not cands:
            die("没有找到最近上传的音频/视频文件；请用 --input 指定路径")
        return max(cands, key=lambda f: f.stat().st_mtime)
    die("请提供 --input <mp4|mp3|...> 或 --latest（手机最近上传）")


# ------------------------------------------------------------------ service

def http_json(url: str, payload: dict | None = None, timeout: int = 10) -> dict | None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 绕开 http_proxy 劫持 localhost
    try:
        if payload is None:
            req = urllib.request.Request(url, method="GET")
        else:
            req = urllib.request.Request(
                url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json; charset=utf-8"}, method="POST",
            )
        with opener.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def service_health(port: int = SERVICE_PORT) -> dict | None:
    return http_json(f"http://127.0.0.1:{port}/health", timeout=3)


def find_pid_on_port(port: int) -> int | None:
    try:
        p = run(["ss", "-ltnp"], timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        p = None
    if p and p.returncode == 0:
        for line in p.stdout.splitlines():
            if f":{port} " in line or line.rstrip().endswith(f":{port}"):
                m = re.search(r"pid=(\d+)", line)
                if m:
                    return int(m.group(1))
    return None


def stop_service(port: int = SERVICE_PORT) -> dict:
    pid = find_pid_on_port(port)
    if not pid:
        return {"stopped": False}
    # 只杀自己认识的 cosyvoice 服务，防止误杀其它进程
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace")
    except OSError:
        cmdline = ""
    if "cosyvoice" not in cmdline and "voice-clone" not in cmdline:
        return {"stopped": False, "warning": f"端口 {port} 被其它进程占用 pid={pid}: {cmdline[:80]}"}
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass
    for _ in range(25):
        if find_pid_on_port(port) != pid:
            return {"stopped": True, "pid": pid}
        time.sleep(0.2)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    time.sleep(0.5)
    return {"stopped": True, "pid": pid, "forced": True}


def start_service(port: int = SERVICE_PORT, timeout: int = 180) -> dict:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    pythons = [p for p in (VENV_VLLM, VENV_OLD, Path(sys.executable)) if p.exists()]
    if not pythons:
        die("找不到可用 python 解释器来启动 CosyVoice 服务")
    errors: list[str] = []
    for py in pythons:
        stop_service(port)
        log_path = DEFAULT_LOG
        log_path.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["VLLM_ENABLE_V1_MULTIPROCESSING"] = "0"
        env.setdefault("VLLM_WORKER_MULTIPROC_METHOD", "spawn")
        with open(log_path, "ab") as lf:
            proc = subprocess.Popen(
                [str(py), str(SERVER_SCRIPT), "--host", "127.0.0.1", "--port", str(port)],
                stdout=lf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                env=env, start_new_session=True,
            )
        t0 = time.time()
        health = None
        while time.time() - t0 < timeout:
            if proc.poll() is not None:
                break
            health = service_health(port)
            if health and health.get("ok"):
                break
            time.sleep(1.0)
        if health and health.get("ok"):
            return {"started": True, "pid": proc.pid, "python": str(py),
                    "port": port, "health": health,
                    "startup_seconds": round(time.time() - t0, 1), "log": str(log_path)}
        tail = ""
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-600:]
        except OSError:
            pass
        errors.append(f"{py}: exit={proc.poll()} tail={tail.strip()[-200:]}")
        try:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
        except Exception:
            pass
        stop_service(port)
    die("CosyVoice 服务启动失败：" + " | ".join(errors))


def ensure_service(port: int = SERVICE_PORT, timeout: int = 180) -> dict:
    """服务已在跑（且支持热加载）就直接复用；否则启动/重启。"""
    health = service_health(port)
    if health and health.get("ok") and health.get("hot_reload"):
        return {"started": False, "reused": True, "pid": find_pid_on_port(port),
                "port": port, "health": health}
    return start_service(port, timeout)


def slug_name(raw: str) -> str:
    name = re.sub(r"[^0-9A-Za-z一-鿿._-]+", "_", raw.strip()).strip("._-")
    return name[:48] or ("voice-" + time.strftime("%Y%m%d-%H%M%S"))


def save_voice_profile(name: str, ref_wav: Path, ref_txt: Path,
                       duration_s: float, text: str, source: str,
                       clean: dict | None = None) -> Path:
    vdir = VOICES_DIR / name
    vdir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ref_wav, vdir / "ref.wav")
    (vdir / "ref.txt").write_text(text, encoding="utf-8")
    meta = {"name": name, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "duration_s": duration_s, "text": text, "source": source}
    if clean:
        meta["clean"] = clean
    (vdir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return vdir


def synthesize(text: str, out_wav: Path, port: int = SERVICE_PORT) -> dict:
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/tts",
        data=json.dumps({"text": text}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"}, method="POST",
    )
    t0 = time.time()
    try:
        with opener.open(req, timeout=180) as resp:
            data = resp.read()
    except Exception as e:
        die(f"试听合成失败: {e}")
    if not data.startswith(b"RIFF"):
        die(f"试听产物不是 WAV: {data[:80]!r}")
    out_wav.write_bytes(data)
    info = wav_info(out_wav)
    return {"preview": str(out_wav), "seconds": info["seconds"],
            "samplerate": info["framerate"], "bytes": len(data),
            "synth_seconds": round(time.time() - t0, 2)}


def play_audio(path: Path) -> dict:
    """尽量在 PC 上播放（WSL→Windows SoundPlayer / ffplay / aplay）。"""
    attempts: list[str] = []
    # 1) WSL → Windows SoundPlayer
    ps = shutil.which("powershell.exe") or "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
    if Path(ps).exists():
        try:
            wslpath = run(["wslpath", "-w", str(path)], timeout=10).stdout.strip() if shutil.which("wslpath") else ""
            if wslpath:
                cmd = (
                    f"$src='{wslpath}';"
                    "$dst=Join-Path $env:TEMP 'voice-clone-preview.wav';"
                    "Copy-Item -LiteralPath $src -Destination $dst -Force;"
                    "(New-Object Media.SoundPlayer $dst).PlaySync()"
                )
                p = run([ps, "-NoProfile", "-Command", cmd], timeout=40)
                if p.returncode == 0:
                    return {"played": True, "via": "windows-soundplayer"}
                attempts.append(f"powershell rc={p.returncode}: {p.stderr.strip()[:100]}")
        except Exception as e:
            attempts.append(f"powershell: {e}")
    for name, cmd in (
        ("ffplay", ["ffplay", "-nodisp", "-autoexit", "-loglevel", "error", str(path)]),
        ("aplay", ["aplay", "-q", str(path)]),
        ("paplay", ["paplay", str(path)]),
    ):
        exe = shutil.which(name)
        if not exe:
            continue
        try:
            p = run([exe, *cmd[1:]], timeout=60)
            if p.returncode == 0:
                return {"played": True, "via": name}
            attempts.append(f"{name} rc={p.returncode}")
        except Exception as e:
            attempts.append(f"{name}: {e}")
    return {"played": False, "error": "；".join(attempts) or "无可用播放器（可用 --no-play 跳过）"}


# ------------------------------------------------------------------ commands

def cmd_setup(args: argparse.Namespace) -> dict:
    src = find_input(args)
    tmpdir = Path(tempfile.mkdtemp(prefix="voice_clone_"))
    notes: list[str] = []
    try:
        chain = clean_chain(src, tmpdir, args, notes)
        work = chain["work"]
        dur = probe_duration(work)
        ss, t, _trimmed, win_note = choose_window(work, dur, args, chain.get("after") or {})
        if win_note:
            notes.append(win_note)
        pre = tmpdir / "ref_pre.wav"
        extract_wav(work, pre, ss, t)
        out_tmp = tmpdir / "ref.wav"
        if getattr(args, "no_clean", False):
            shutil.copyfile(pre, out_tmp)
            norm: dict = {"applied": False, "skipped": True, "reason": "no-clean"}
        elif getattr(args, "no_normalize", False):
            shutil.copyfile(pre, out_tmp)
            norm = {"applied": False, "skipped": True}
        else:
            norm = loudnorm_to_ref(pre, out_tmp)
            if norm.get("applied"):
                notes.append(f"响度归一化 → {norm.get('lufs', '?')} LUFS（峰值 {norm.get('peak_db', '?')} dB）")
            else:
                notes.append("响度归一化失败，使用未归一化音频: " + str(norm.get("error", ""))[:120])
        info = validate_ref_wav(out_tmp)
        if info["seconds"] < 5.0:
            notes.append(f"参考音频仅 {info['seconds']}s，偏短（建议 6~10s 清晰素材）克隆稳定性可能下降")
        final_metrics = analyze_audio(out_tmp)
        clean_info = {
            "stages": chain["stages"],
            "before": chain["before"],
            "after_denoise": chain["after"],
            "window": {"start_s": round(ss, 2), "duration_s": round(t, 2)},
            "normalize": norm,
            "final": final_metrics,
        }
        text = args.text or (Path(args.text_file).expanduser().read_text(encoding="utf-8")
                             if args.text_file else "")
        if not text.strip():
            text = transcribe_local(out_tmp)
            if text:
                notes.append("文稿由本地 SenseVoice 自动转写")
        text = normalize_text(text)
        if not text:
            die("缺少逐字文稿：请用 --text/--text-file 提供，或安装 SenseVoice 模型用于自动转写")
        ref_dir = Path(args.ref_dir).expanduser() if args.ref_dir else DEFAULT_REF_DIR
        ref_dir.mkdir(parents=True, exist_ok=True)
        ref_wav, ref_txt = ref_dir / "ref.wav", ref_dir / "ref.txt"
        if ref_wav.exists():
            (ref_dir / "ref.wav.bak").write_bytes(ref_wav.read_bytes())
        if ref_txt.exists():
            (ref_dir / "ref.txt.bak").write_text(ref_txt.read_text(encoding="utf-8"), encoding="utf-8")
        shutil.copyfile(out_tmp, ref_wav)
        ref_txt.write_text(text, encoding="utf-8")
        voice_name = slug_name(args.name) if getattr(args, "name", None) else ("voice-" + time.strftime("%Y%m%d-%H%M%S"))
        save_voice_profile(voice_name, ref_wav, ref_txt, info["seconds"], text, str(src), clean_info)
        result: dict = {
            "ok": True,
            "input": str(src),
            "voice_name": voice_name,
            "voices_dir": str(VOICES_DIR),
            "ref_wav": str(ref_wav),
            "ref_txt": str(ref_txt),
            "duration_s": info["seconds"],
            "text": text,
            "clean": clean_info,
            "notes": notes,
        }
        if args.no_restart:
            result["service"] = {"restarted": False}
            return result
        svc = ensure_service(config_port(args), timeout=args.timeout)
        result["service"] = svc
        sample = args.sample_text or "你好呀，我是新加载的角色声线，这样听起来自然吗？"
        preview = synthesize(sample, Path(args.preview).expanduser() if args.preview else DEFAULT_PREVIEW,
                             port=config_port(args))
        result["preview_result"] = {"text": sample, **preview}
        if not args.no_play:
            result["play"] = play_audio(Path(preview["preview"]))
        else:
            result["play"] = {"played": False, "skipped": True}
        return result
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def cmd_clean(args: argparse.Namespace) -> dict:
    """只做清洁（分离人声/去噪/高通/响度归一化）并输出 16k 单声道 WAV，不碰声线库/服务。"""
    src = find_input(args)
    tmpdir = Path(tempfile.mkdtemp(prefix="voice_clone_clean_"))
    notes: list[str] = []
    try:
        chain = clean_chain(src, tmpdir, args, notes)
        work = chain["work"]
        out = Path(args.out).expanduser() if args.out else (CACHE_DIR / "clean.wav")
        out.parent.mkdir(parents=True, exist_ok=True)
        if getattr(args, "no_clean", False):
            shutil.copyfile(work, out)
            norm: dict = {"applied": False, "skipped": True, "reason": "no-clean"}
        elif getattr(args, "no_normalize", False):
            shutil.copyfile(work, out)
            norm = {"applied": False, "skipped": True}
        else:
            norm = loudnorm_to_ref(work, out)
            if not norm.get("applied"):
                notes.append("响度归一化失败，使用未归一化音频: " + str(norm.get("error", ""))[:120])
        info = wav_info(out)
        if info["channels"] != 1 or info["framerate"] != SR:
            die(f"音频产物校验失败: {info}")
        return {
            "ok": True,
            "input": str(src),
            "out": str(out),
            "duration_s": info["seconds"],
            "stages": chain["stages"],
            "before": chain["before"],
            "after_denoise": chain["after"],
            "normalize": norm,
            "final": analyze_audio(out),
            "notes": notes,
        }
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def config_port(args: argparse.Namespace) -> int:
    return int(getattr(args, "port", SERVICE_PORT) or SERVICE_PORT)


def cmd_status(args: argparse.Namespace) -> dict:
    ref_wav, ref_txt = DEFAULT_REF_DIR / "ref.wav", DEFAULT_REF_DIR / "ref.txt"
    info = {"ok": True, "port": config_port(args), "health": service_health(config_port(args))}
    if ref_wav.exists():
        info["ref_wav"] = str(ref_wav)
        info["duration_s"] = wav_info(ref_wav)["seconds"]
    if ref_txt.exists():
        txt = ref_txt.read_text(encoding="utf-8").strip()
        info["ref_txt"] = str(ref_txt)
        info["text"] = txt
        info["text_chars"] = len(txt)
    info["preview_exists"] = DEFAULT_PREVIEW.exists()
    return info


def cmd_list(args: argparse.Namespace) -> dict:
    import hashlib

    def md5(p: Path) -> str:
        return hashlib.md5(p.read_bytes()).hexdigest() if p.exists() else ""

    active_wav = md5(DEFAULT_REF_DIR / "ref.wav")
    active_txt = md5(DEFAULT_REF_DIR / "ref.txt")
    voices = []
    if VOICES_DIR.is_dir():
        for d in sorted(VOICES_DIR.iterdir()):
            if not d.is_dir() or not (d / "ref.wav").exists():
                continue
            meta = {}
            try:
                meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
            except Exception:
                pass
            text = (d / "ref.txt").read_text(encoding="utf-8").strip() if (d / "ref.txt").exists() else ""
            active = md5(d / "ref.wav") == active_wav and md5(d / "ref.txt") == active_txt
            voices.append({
                "name": d.name,
                "active": active,
                "duration_s": wav_info(d / "ref.wav")["seconds"],
                "chars": len(text),
                "text": text[:80],
                "created_at": meta.get("created_at", ""),
            })
    return {"ok": True, "voices_dir": str(VOICES_DIR), "voices": voices,
            "count": len(voices),
            "active": next((v["name"] for v in voices if v["active"]), None)}


def cmd_use(args: argparse.Namespace) -> dict:
    vdir = VOICES_DIR / args.name
    if not (vdir / "ref.wav").exists() or not (vdir / "ref.txt").exists():
        die(f"声线不存在: {args.name}（用 list 查看已保存声线）")
    DEFAULT_REF_DIR.mkdir(parents=True, exist_ok=True)
    ref_wav, ref_txt = DEFAULT_REF_DIR / "ref.wav", DEFAULT_REF_DIR / "ref.txt"
    if ref_wav.exists():
        (DEFAULT_REF_DIR / "ref.wav.bak").write_bytes(ref_wav.read_bytes())
    if ref_txt.exists():
        (DEFAULT_REF_DIR / "ref.txt.bak").write_text(ref_txt.read_text(encoding="utf-8"), encoding="utf-8")
    shutil.copyfile(vdir / "ref.wav", ref_wav)
    shutil.copyfile(vdir / "ref.txt", ref_txt)
    svc = ensure_service(config_port(args), timeout=args.timeout)
    text = (vdir / "ref.txt").read_text(encoding="utf-8").strip()
    result: dict = {
        "ok": True,
        "voice_name": args.name,
        "ref_wav": str(ref_wav),
        "ref_txt": str(ref_txt),
        "text": text,
        "service": svc,
    }
    if not args.skip_preview:
        sample = args.sample_text or "你好呀，我是你选中的新声线，这样听起来怎么样？"
        preview = synthesize(sample, Path(args.preview).expanduser() if args.preview else DEFAULT_PREVIEW,
                             port=config_port(args))
        result["preview_result"] = {"text": sample, **preview}
        if not args.no_play:
            result["play"] = play_audio(Path(preview["preview"]))
    return result


def _md5_file(path: Path) -> str:
    import hashlib
    return hashlib.md5(path.read_bytes()).hexdigest() if path.exists() else ""


def active_voice_name() -> str | None:
    """当前激活声线名（按 ref.wav/ref.txt 内容匹配声线库）；无匹配返回 None（内置/未保存）。"""
    aw = _md5_file(DEFAULT_REF_DIR / "ref.wav")
    at = _md5_file(DEFAULT_REF_DIR / "ref.txt")
    if not aw or not at:
        return None
    if VOICES_DIR.is_dir():
        for d in sorted(VOICES_DIR.iterdir()):
            if d.is_dir() and _md5_file(d / "ref.wav") == aw and _md5_file(d / "ref.txt") == at:
                return d.name
    return None


def _list_voice_names(exclude: str | None = None) -> list[str]:
    out = []
    if VOICES_DIR.is_dir():
        for d in sorted(VOICES_DIR.iterdir()):
            if d.is_dir() and (d / "ref.wav").exists() and (d / "ref.txt").exists() and d.name != exclude:
                out.append(d.name)
    return out


def _activate_profile(name: str) -> None:
    vdir = VOICES_DIR / name
    DEFAULT_REF_DIR.mkdir(parents=True, exist_ok=True)
    ref_wav, ref_txt = DEFAULT_REF_DIR / "ref.wav", DEFAULT_REF_DIR / "ref.txt"
    if ref_wav.exists():
        (DEFAULT_REF_DIR / "ref.wav.bak").write_bytes(ref_wav.read_bytes())
    if ref_txt.exists():
        (DEFAULT_REF_DIR / "ref.txt.bak").write_text(ref_txt.read_text(encoding="utf-8"), encoding="utf-8")
    shutil.copyfile(vdir / "ref.wav", ref_wav)
    shutil.copyfile(vdir / "ref.txt", ref_txt)


def cmd_rename(args: argparse.Namespace) -> dict:
    old = args.old.strip()
    new = slug_name(args.new)
    old_dir = VOICES_DIR / old
    if not old_dir.is_dir() or not (old_dir / "ref.wav").exists():
        die(f"声线不存在: {old}（用 list 查看已保存声线）")
    new_dir = VOICES_DIR / new
    if old_dir.name == new:
        return {"ok": True, "old_name": old, "new_name": new, "changed": False, "active": active_voice_name()}
    if new_dir.exists():
        die(f"目标声线名已存在: {new}（请换一个名字，或先删除/改名旧声线）")
    was_active = active_voice_name() == old
    used_new = new
    if len(used_new) == 0:
        die("新名称不能为空")
    os.rename(old_dir, new_dir)
    meta_path = new_dir / "meta.json"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        meta = {}
    meta["name"] = new
    meta["original_name"] = meta.get("original_name") or old
    meta["renamed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "changed": True, "old_name": old, "new_name": new,
            "was_active": was_active, "active": active_voice_name(),
            "voices": _list_voice_names()}


def cmd_delete(args: argparse.Namespace) -> dict:
    name = args.name.strip()
    vdir = VOICES_DIR / name
    if not vdir.is_dir() or not (vdir / "ref.wav").exists():
        die(f"声线不存在: {name}（用 list 查看已保存声线）")
    cur_active = active_voice_name()
    is_active = cur_active == name
    others = _list_voice_names(exclude=name)
    fallback = (getattr(args, "fallback_to", None) or "").strip()
    new_active = cur_active
    if is_active:
        if fallback:
            if fallback == name or fallback not in others:
                die(f"回退声线不存在: {fallback}（可选：{', '.join(others) if others else '无'}）")
            _activate_profile(fallback)
            new_active = fallback
        elif others:
            die(f"声线 {name} 正在使用中；请先 use 切换到其它声线，或用 --fallback-to 指定回退声线（可选：{', '.join(others)}）")
        else:
            # 删除最后一条声线：撤下 active ref，服务热加载回内置音色
            ref_wav, ref_txt = DEFAULT_REF_DIR / "ref.wav", DEFAULT_REF_DIR / "ref.txt"
            for f in (ref_wav, ref_txt):
                if f.exists():
                    (DEFAULT_REF_DIR / (f.name + ".bak")).write_bytes(f.read_bytes())
                    f.unlink()
            new_active = None
    shutil.rmtree(vdir)
    return {
        "ok": True,
        "deleted": name,
        "was_active": is_active,
        "active": new_active,
        "remaining": _list_voice_names(),
        "note": ("当前声线已回退到 " + new_active) if is_active and new_active else (
            "已删除当前声线，TTS 回退为内置中文女音色" if is_active else "已删除（非当前声线）"),
    }


def _ffmpeg_has_filter(name: str) -> bool:
    try:
        p = run(["ffmpeg", "-hide_banner", "-filters"], timeout=20)
    except Exception:
        return False
    return re.search(rf"\s{re.escape(name)}\s", p.stdout or "") is not None


def cmd_self_check(args: argparse.Namespace) -> dict:
    checks: dict[str, bool] = {}
    for tool in ("ffmpeg", "ffprobe"):
        checks[tool] = bool(shutil.which(tool))
    checks["server_script"] = SERVER_SCRIPT.exists()
    checks["worker_script"] = WORKER_SCRIPT.exists()
    checks["model_dir"] = MODEL_DIR.exists()
    checks["venv_vllm"] = VENV_VLLM.exists()
    checks["ref_dir"] = DEFAULT_REF_DIR.exists()
    health = service_health(config_port(args))
    checks["service_running"] = bool(health and health.get("ok"))
    sp = find_sherpa_python()
    demucs = find_demucs_cmd()
    optional = {
        "numpy": _has_numpy(),
        "sherpa_python": sp[0] if sp else None,
        "sherpa_denoiser": bool(sp and sp[1].get("denoiser")),
        "gtcrn_model": GTCRN_MODEL.exists(),
        "gtcrn_ready": bool(sp and sp[1].get("denoiser") and GTCRN_MODEL.exists()),
        "demucs": demucs[0] if demucs else None,
        "ffmpeg_afftdn": _ffmpeg_has_filter("afftdn"),
    }
    return {"ok": all(checks.values()), **checks, "optional": optional, "health": health}


def main() -> int:
    ap = argparse.ArgumentParser(prog="voice_clone")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("setup", help="提取人声参考 + 重启 TTS 服务 + 试听")
    p.add_argument("--input", default=None, help="音频/视频路径（mp4/mp3/wav...）")
    p.add_argument("--latest", action="store_true", help="自动取手机最近上传的音频/视频")
    p.add_argument("--text", default=None, help="角色语音的逐字文稿（推荐提供）")
    p.add_argument("--name", default=None, help="保存的声线名（默认 voice-时间戳；agent 可据此选择）")
    p.add_argument("--text-file", default=None, help="从文件读取逐字文稿")
    p.add_argument("--start", type=float, default=None, help="截取起始秒")
    p.add_argument("--duration", type=float, default=None, help="截取时长秒")
    p.add_argument("--auto", action="store_true", help="自动选最长语音段（silencedetect）")
    p.add_argument("--separate-vocals", nargs="?", const="always", default="auto",
                   choices=["auto", "always", "never"],
                   help="demucs 人声/伴奏分离：auto(默认，检测到连续背景伴奏才分离并校验)/always/never")
    p.add_argument("--denoise", choices=["auto", "on", "off"], default="auto",
                   help="人声去噪：auto(默认，噪声明显才处理；GTCRN 优先，ffmpeg afftdn 兜底)/on/off")
    p.add_argument("--no-normalize", action="store_true",
                   help="跳过响度归一化（默认两遍 loudnorm 到约 -20 LUFS）")
    p.add_argument("--no-clean", action="store_true",
                   help="跳过全部清洁处理（分离/去噪/高通/响度归一化），原始人声直接进模型（调试用）")
    p.add_argument("--ref-dir", default=None, help="参考文件目录（默认 ~/.local/share/cosyvoice/ref）")
    p.add_argument("--sample-text", default=None, help="试听合成文本")
    p.add_argument("--preview", default=None, help="试听 WAV 输出路径")
    p.add_argument("--port", type=int, default=SERVICE_PORT)
    p.add_argument("--timeout", type=int, default=180, help="服务启动等待秒数")
    p.add_argument("--no-restart", action="store_true", help="只写参考文件，不重启服务")
    p.add_argument("--no-play", action="store_true", help="跳过本地播放")
    p.set_defaults(func=cmd_setup)

    p = sub.add_parser("clean", help="只做清洁（分离人声/去噪/高通/响度归一化），输出 16k WAV 供试听/排查")
    p.add_argument("--input", default=None, help="音频/视频路径（mp4/mp3/wav...）")
    p.add_argument("--latest", action="store_true", help="自动取手机最近上传的音频/视频")
    p.add_argument("--out", default=None, help="清洁后 WAV 输出路径（默认 ~/.cache/voice-clone/clean.wav）")
    p.add_argument("--separate-vocals", nargs="?", const="always", default="auto",
                   choices=["auto", "always", "never"],
                   help="demucs 人声/伴奏分离：auto/always/never")
    p.add_argument("--denoise", choices=["auto", "on", "off"], default="auto",
                   help="人声去噪：auto/on/off")
    p.add_argument("--no-normalize", action="store_true", help="跳过响度归一化")
    p.add_argument("--no-clean", action="store_true",
                   help="跳过全部清洁处理（分离/去噪/高通/响度归一化）")
    p.set_defaults(func=cmd_clean)

    p = sub.add_parser("list", help="列出已保存声线与当前激活声线")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("use", help="切换已保存声线（服务热加载，无需重启）")
    p.add_argument("--name", required=True)
    p.add_argument("--sample-text", default=None)
    p.add_argument("--preview", default=None)
    p.add_argument("--port", type=int, default=SERVICE_PORT)
    p.add_argument("--timeout", type=int, default=180)
    p.add_argument("--no-play", action="store_true")
    p.add_argument("--skip-preview", action="store_true", help="只切换，不合成试听（下一次 TTS 自动生效）")
    p.set_defaults(func=cmd_use)

    p = sub.add_parser("rename", help="给已保存的声线改名")
    p.add_argument("--old", required=True, help="原声线名")
    p.add_argument("--new", required=True, help="新声线名")
    p.set_defaults(func=cmd_rename)

    p = sub.add_parser("delete", help="删除已保存的声线")
    p.add_argument("--name", required=True, help="要删除的声线名")
    p.add_argument("--fallback-to", default=None, help="删除当前激活声线时切换到该声线")
    p.set_defaults(func=cmd_delete)

    p = sub.add_parser("status")
    p.add_argument("--port", type=int, default=SERVICE_PORT)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("self-check")
    p.add_argument("--port", type=int, default=SERVICE_PORT)
    p.set_defaults(func=cmd_self_check)

    args = ap.parse_args()
    result = args.func(args)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
