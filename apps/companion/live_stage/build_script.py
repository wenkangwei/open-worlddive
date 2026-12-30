#!/usr/bin/env python3
"""把直播口播稿 → 克隆声线 TTS 音频 + BGM 混音 + cues.json（驱动 stage.html 自动口型/字幕/表情）。

用法：
  python3 apps/companion/live_stage/build_script.py \
      --script apps/companion/live_stage/example_script.json \
      --out-dir .agent/data/live_stage/audio

脚本 JSON 格式见 example_script.json：
  lines: [{"mood": "happy", "text": "..."}]  （顺序播放，句间留 gap 秒）
  bgm:   {"file": "bgm_placeholder.wav", "gain": 0.12, "fade_out": 1.5}（可选；路径相对 out-dir 或脚本目录）
TTS 优先本机 CosyVoice2(:8792/v1/tts 克隆声线)，失败回退 bridge(:8791/v1/tts)。
输出：out-dir/lines/line_XX.wav、out-dir/mix.wav、out-dir/cues.json（stage.html 直接读取）。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

TTS_COSY = "http://127.0.0.1:8792/v1/tts"
TTS_BRIDGE = "http://127.0.0.1:8791/v1/tts"
SR = 44100


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def tts(text: str, timeout: float = 90.0) -> bytes:
    """合成一句；CosyVoice2 克隆声线优先，失败回退 bridge /v1/tts。"""
    op = _opener()
    req = urllib.request.Request(
        TTS_COSY,
        data=json.dumps({"text": text}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with op.open(req, timeout=timeout) as resp:
            if resp.status == 200:
                return resp.read()
    except Exception as e1:  # noqa: BLE001
        last = e1
    try:
        url = TTS_BRIDGE + "?" + urllib.parse.urlencode({"text": text})
        with op.open(url, timeout=timeout) as resp:
            if resp.status == 200:
                return resp.read()
    except Exception as e2:  # noqa: BLE001
        last = e2
    raise RuntimeError(f"TTS 不可用: {last}")


def probe_duration(path: Path) -> float:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        text=True,
    ).strip()
    return float(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", required=True, help="口播稿 JSON")
    ap.add_argument("--out-dir", required=True, help="输出目录（通常 .agent/data/live_stage/audio）")
    ap.add_argument("--no-bgm", action="store_true")
    args = ap.parse_args()

    script_path = Path(args.script).resolve()
    spec = json.loads(script_path.read_text(encoding="utf-8"))
    lines = spec.get("lines") or []
    if not lines:
        print("script has no lines", file=sys.stderr)
        return 2

    out_dir = Path(args.out_dir).resolve()
    lines_dir = out_dir / "lines"
    lines_dir.mkdir(parents=True, exist_ok=True)

    gap = float(spec.get("gap", 0.45))
    intro = float(spec.get("intro_pause", 0.8))
    outro_pause = float(spec.get("outro_pause", 1.2))
    outro_mood = spec.get("outro_mood", "happy")

    # 1) 逐句 TTS
    clips: list[dict] = []
    t = intro
    for i, line in enumerate(lines):
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        wav_path = lines_dir / f"line_{i:02d}.wav"
        print(f"[tts] {i:02d} {text[:28]}", flush=True)
        wav_path.write_bytes(tts(text))
        dur = probe_duration(wav_path)
        clips.append({
            "t": round(t, 3),
            "end": round(t + dur, 3),
            "dur": dur,
            "mood": line.get("mood", "default"),
            "text": text,
            "wav": wav_path,
        })
        t = t + dur + float(line.get("gap_after", gap))
    if not clips:
        print("no non-empty lines", file=sys.stderr)
        return 2
    total = round(clips[-1]["end"] + outro_pause, 3)

    # 2) ffmpeg 混音：每句按 t 延迟 + BGM 铺底（可选）
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    for c in clips:
        cmd += ["-i", str(c["wav"])]
    bgm = None if args.no_bgm else (spec.get("bgm") or None)
    bgm_path = None
    if bgm:
        cand = Path(bgm.get("file", ""))
        if not cand.is_absolute():
            for base in (out_dir, script_path.parent):
                if (base / cand).exists():
                    cand = base / cand
                    break
        if cand.exists():
            bgm_path = cand
        else:
            print(f"[warn] bgm not found: {bgm.get('file')}，改为纯人声", flush=True)
            bgm = None
    if bgm and bgm_path:
        cmd += ["-stream_loop", "-1", "-i", str(bgm_path)]

    parts = []
    mix_inputs = []
    for i, c in enumerate(clips):
        ms = int(round(c["t"] * 1000))
        parts.append(
            f"[{i}:a]aresample={SR},aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"adelay={ms}|{ms}[l{i}]"
        )
        mix_inputs.append(f"[l{i}]")
    if bgm and bgm_path:
        gi = len(clips)
        gain = float(bgm.get("gain", 0.12))
        fade = float(bgm.get("fade_out", 1.5))
        fade = min(fade, total)
        parts.append(
            f"[{gi}:a]aresample={SR},aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"atrim=0:{total},asetpts=PTS-STARTPTS,volume={gain},"
            f"afade=t=out:st={max(0.0, total - fade)}:d={fade}[bg]"
        )
        mix_inputs.append("[bg]")
    if len(mix_inputs) > 1:
        parts.append(
            "".join(mix_inputs)
            + f"amix=inputs={len(mix_inputs)}:normalize=0:duration=longest,"
            + f"alimiter=limit=0.95,aresample={SR}[out]"
        )
    else:
        parts.append(mix_inputs[0] + f"alimiter=limit=0.95,aresample={SR}[out]")

    mix_path = out_dir / "mix.wav"
    cmd += ["-filter_complex", ";".join(parts), "-map", "[out]",
            "-c:a", "pcm_s16le", "-ar", str(SR), "-ac", "2", str(mix_path)]
    subprocess.run(cmd, check=True)

    cues = {
        "title": spec.get("title", ""),
        "audio": "audio/mix.wav",
        "duration": total,
        "lines": [
            {"t": c["t"], "end": c["end"], "mood": c["mood"], "text": c["text"]}
            for c in clips
        ],
        "outro": {"mood": outro_mood, "pause": outro_pause},
    }
    cues_path = out_dir / "cues.json"
    cues_path.write_text(json.dumps(cues, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    actual = probe_duration(mix_path)
    print(f"[ok] lines={len(clips)} duration={actual:.2f}s (cue total {total:.2f}s)")
    print(f"     mix  -> {mix_path}")
    print(f"     cues -> {cues_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
