---
name: media-voice
description: 媒体转语音资产工具（自包含、零平台依赖）：任意视频/音频文件（mp4/mkv/webm/mp3/m4a/flac/ogg/wav…）→ 16k 单声道 WAV 提取、窗口裁剪、SenseVoice 本地转写（中英日韩粤自动语种）、CosyVoice2 声线克隆参考音频制作（ref.wav+逐字文稿，≤30s 守卫）。当用户提到「视频转音频/提取音频/录音转文字/转写/做克隆参考/ref 音频/voice reference/媒体转语音」等时使用。
---

# media-voice · 媒体转语音资产

一句话：**任何媒体文件 → 干净的 16k 单声道语音资产（WAV / 转写文本 / 克隆参考包）**。

## 它是什么 / 不是什么

- ✅ 自包含：`scripts/` 拷走即用（ffmpeg + sherpa-onnx 是环境依赖，见下）
- ✅ STT 引擎 canonical 就在本 skill（`scripts/stt_engine.py`），bridge 等宿主从这里 import
- ✅ 零平台依赖：不依赖任何外部项目/在线 API，全程本地推理
- ❌ 不做 TTS 合成（那是 cosyvoice_server / piper 的事）；不做训练

## 依赖

| 依赖 | 用途 | 检查 |
|---|---|---|
| ffmpeg | 解封装/提取/重采样 | `ffmpeg -version` |
| sherpa-onnx (pip) | SenseVoice 本地转写 | `python3 -c "import sherpa_onnx"` |
| SenseVoice 模型 | 转写权重（`~/.local/share/sherpa-onnx/sense-voice-zh/`，见 references/notes.md） | `voice-ref`/`self-check` 会报 |

## 用法（CLI）

```bash
# 1) 提取：任意媒体 → 16k mono PCM16 WAV（可 --ss 起始秒 --t 时长秒）
python3 scripts/media_voice.py extract --input video.mp4 [--ss 3 --t 10] [--out out.wav]

# 2) 转写：音频 → 文本（多语种自动；SenseVoice）
python3 scripts/media_voice.py transcribe --input audio.wav

# 3) 克隆参考包：媒体 → {ref.wav, ref.txt}（CosyVoice2 zero-shot 直接可用）
#    --auto 自动选最长连续语音段（silencedetect），默认取整段
python3 scripts/media_voice.py voice-ref --input anime.mp4 [--auto] \
    [--out-dir ~/.local/share/cosyvoice/ref]

# 4) 自检
python3 scripts/media_voice.py self-check
```

## voice-ref 规范（对齐 CosyVoice2）

- 3–30 秒（>30s 拒绝并提示用 `--ss/--t` 或 `--auto` 裁剪；<2s 拒绝）
- ref.txt = 参考音频的**逐字文稿**（SenseVoice 自动转写；`--text` 可手动覆盖）
- BGM/噪声会影响克隆质量——素材尽量选人声干净的片段
- 跨语种克隆：日/韩/粤参考音频可直接驱动中文合成（CosyVoice2 特性）

## 复用方（谁在用）

- `apps/companion/backend/bridge.py` → `import stt_engine`（Niji Phone 语音输入 `/v1/stt`）
- `apps/companion/backend/cosyvoice_server.py` → 消费 voice-ref 产物（`~/.local/share/cosyvoice/ref/`）

## 冻结考卷

`evals/run.py`（fixtures 运行时生成，纯标准库可跑）：`python3 evals/run.py`
