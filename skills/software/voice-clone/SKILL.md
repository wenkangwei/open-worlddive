---
name: voice-clone
description: 角色语音克隆工作流（自包含、零平台依赖）：手机上传一段 mp4/mp3 角色语音 + 逐字文字 → 自动人声清洁流水线（检测到 BGM 用 demucs 分离人声、噪声明显用 GTCRN 去噪、ffmpeg 兜底、高通+响度归一化+静音修剪）→ 提取干净人声参考 ref.wav/ref.txt（16k 单声道、≤30s、自动选段）→ 用 vLLM 重启 CosyVoice2 零样本克隆服务加载新声线 → 合成一句试听并播放。当用户说「换声线/换角色声音/上传了语音和文字帮我克隆/提取录音人声并加载模型/让 TTS 用这个声音说话/试听新声线」等时使用。
---

# voice-clone · 角色语音克隆一条龙

一句话：**上传 mp4/mp3 角色语音 + 逐字文稿 → 自动清洁并提取人声参考 → 重启 CosyVoice2(vLLM) 加载声线 → 合成试听并播放。**

## 它是什么 / 不是什么

- ✅ 自包含：`scripts/` 拷走即用（依赖 ffmpeg/ffprobe + 本机 CosyVoice2 资产/venv_vllm；去噪/分离为可选增强）
- ✅ 零样本克隆：**无需训练**，3~30s 干净参考音频 + 逐字文稿即可
- ✅ **人声清洁流水线（默认 auto）**：BGM/伴奏 → demucs 人声分离（自动探测、分离后校验能量比）；噪声 → GTCRN ONNX 去噪（sherpa-onnx，模型仅 0.5MB）/ ffmpeg `afftdn` 兜底；始终高通 + 两遍 loudnorm（-20 LUFS）+ 首尾静音修剪；质量指标写入结果与 `meta.json`
- ✅ 自带 `cosyvoice_server.py`（canonical 服务，vLLM 加速 RTF≈0.25）
- ✅ `audio_worker.py` + `stt_local.py`：在所有可用的 sherpa-onnx Python 里执行 GTCRN 去噪 / SenseVoice 转写（有 `--text` 时优先用用户提供的文字）
- ❌ 不训练模型；不做视频剪辑

## 依赖与安装（给新机器 / 新 agent）

> 完整版本锁、模型下载来源、本地源码补丁与踩坑 → **[`references/requirements.md`](references/requirements.md)**
> Python 依赖清单：`scripts/requirements-base.txt` + `scripts/requirements-vllm.txt`

### 一句话依赖总览

| 类别 | 依赖 | 版本 / 位置（2026-12-19 实测） |
|---|---|---|
| 系统 | python3、ffmpeg（需 `afftdn`/`highpass`/`loudnorm`/`silencedetect` 过滤器）、ffprobe、numpy | ffmpeg 6.x；numpy 系统 python 需可 import（供 auto 噪声判定） |
| 人声分离 | 可选 demucs 4.0.1（htdemucs） | 已装在 conda `audio_env`（torch 2.8）；自动探测常见 env/`which`，或 `VOICE_CLONE_DEMUCS_BIN`/`VOICE_CLONE_DEMUCS_PYTHON` |
| 人声去噪 | 可选 sherpa-onnx `OfflineSpeechDenoiser`（GTCRN） | `/usr/bin/python3` 已装 sherpa-onnx 2.0.3；模型 `~/.local/share/sherpa-onnx/speech-enhancement/gtcrn_simple.onnx`（535KB）；可 env `VOICE_CLONE_SHERPA_PYTHON` 指定 python |
| GPU | NVIDIA CUDA ≥6GB（建议 8GB） | 实测 RTX 5070 Laptop 8GB（CUDA 12.8，WSL2） |
| 基础 Python 栈 | torch 2.9.0+cu128、torchaudio 2.9.0+cu128、**vllm 0.11.2**、transformers 4.57.1、numpy 2.5.5、onnxruntime 1.27.0、diffusers 0.35.2 | `scripts/requirements-base.txt`；可复用已有环境（如 conda `llm_study`） |
| CosyVoice 附加包 | HyperPyYAML 1.2.3、wetext 0.2.1、conformer 0.3.2、inflect 7.6.0、librosa 1.1.0、soundfile 0.14.0、pyworld 0.3.5、omegaconf 2.3.1、hydra-core 1.3.8、pytorch-lightning 2.6.6、lightning 2.6.6、gdown 7.0.0 等 | `scripts/requirements-vllm.txt`（装在隔离 venv 里） |
| 运行 venv | `~/.local/share/cosyvoice/venv_vllm/bin/python` | Python 3.13.9 `--system-site-packages` 继承基础栈；无则回落旧 venv |
| 模型：CosyVoice 源码 | `~/.local/share/cosyvoice/CosyVoice/` + `third_party/Matcha-TTS` 子模块 | GitHub `FunAudioLLM/CosyVoice`；需 2 处 vllm 0.11.2 补丁（见 requirements.md） |
| 模型：CosyVoice2-0.5B | `~/.local/share/cosyvoice/pretrained_models/CosyVoice2-0.5B/`（含 `vllm/` 706MB 导出权重） | ModelScope/HF `iic/CosyVoice2-0.5B`，原始 ~5.3GB，总 ~6.0GB |
| 模型：SenseVoice-small | `~/.local/share/sherpa-onnx/sense-voice-zh/{model.int8.onnx,tokens.txt}`（~229MB） | 仅未给 `--text` 时自动转写用；sherpa-onnx==2.0.3 |
| 模型：GTCRN 去噪 | `~/.local/share/sherpa-onnx/speech-enhancement/gtcrn_simple.onnx`（535KB） | sherpa-onnx release `speech-enhancement-models`；可选，缺失自动回退 ffmpeg `afftdn` |
| 运行数据 | `ref/` 当前声线、`voices/<name>/` 声线库、`~/.cache/voice-clone/` 试听与日志 | 机器本地，不入 git |
| 必须环境变量 | `VLLM_ENABLE_V1_MULTIPROCESSING=0` | 否则自定义 CosyVoice2ForCausalLM 注册在子进程丢失（脚本已自动设置） |

### 新机器最短安装步骤

```bash
# 1) 已有 vllm 0.11.x/torch 2.9+cu128/transformers 4.57.1 环境（如 llm_study）：
python -m venv --system-site-packages ~/.local/share/cosyvoice/venv_vllm
~/.local/share/cosyvoice/venv_vllm/bin/pip install -r scripts/requirements-vllm.txt
#    （若没有基础栈，先 pip install -r scripts/requirements-base.txt 到该 venv）
# 2) 准备 CosyVoice 源码（含 Matcha-TTS 子模块）+ CosyVoice2-0.5B 权重到 ~/.local/share/cosyvoice/
#    并按 references/requirements.md 打 vllm 0.11.2 补丁；首次启动自动导出 vllm/ 权重
# 3) 系统 python3: pip install sherpa-onnx==2.0.3 numpy（转写/GTCRN 去噪需要）
# 4) 可选：下载 GTCRN 模型（见 requirements.md §3.4）；可选：conda/venv 安装 demucs（BGM 分离）
# 5) 验证
python3 scripts/voice_clone.py self-check
```

> 注意：vLLM 路径 RTF≈0.25-0.39；若 vllm 不可用会自动回退纯 PyTorch（RTF≈1.3，明显慢）。
> 一键安装脚本未提供（环境差异大），按 `references/requirements.md` 逐条执行即可。

## 用法（CLI）

```bash
# 一条龙：手机上传的文件（mp4/mp3）+ 逐字文字 → 自动清洁人声 → 重启服务 → 试听
python3 scripts/voice_clone.py setup --input /path/clip.mp4 --text "这是角色说的逐字文稿"

# 自动取手机最近上传的音频/视频（默认扫 .agent/data/media/attachments）
python3 scripts/voice_clone.py setup --latest --text "逐字文稿"

# 只清洁试听（不碰声线库/服务）：排查素材问题、对比处理前后
python3 scripts/voice_clone.py clean --input /path/clip.mp4 --out ~/.cache/voice-clone/clean.wav

# 清洁开关（默认即 auto，一般不用传）：
#   --separate-vocals auto|always|never   BGM 分离（auto=检测到连续背景伴奏才跑 demucs 并校验）
#   --denoise auto|on|off                 去噪（auto=噪声明显才处理；on=强制 GTCRN）
#   --no-normalize                        跳过响度归一化（默认 loudnorm 约 -20 LUFS）
#   --no-clean                            跳过全部清洁（分离/去噪/高通/归一化），原始人声直接进模型（调试）
python3 scripts/voice_clone.py setup --input clip.mp4 --text "..." --separate-vocals always
python3 scripts/voice_clone.py setup --input clip.mp4 --text "..." --denoise on --no-normalize
python3 scripts/voice_clone.py setup --input clip.mp4 --text "..." --no-clean --name raw-test

# 素材较长/有停顿：自动选最长连续语音段（≤12s），或手动指定窗口
python3 scripts/voice_clone.py setup --input clip.mp4 --text "..." --auto
python3 scripts/voice_clone.py setup --input clip.mp4 --text "..." --start 3 --duration 10

# 只写参考文件不重启服务 / 跳过播放 / 自定义试听句
python3 scripts/voice_clone.py setup --latest --text "..." --no-restart
python3 scripts/voice_clone.py setup --input clip.mp3 --text "..." --sample-text "大家好呀" --no-play

# 声线库：保存时为每条录音命名，之后 agent/你可随时切换（热加载免重启）
python3 scripts/voice_clone.py setup --input clip.mp4 --text "..." --name niji-original
python3 scripts/voice_clone.py list
python3 scripts/voice_clone.py use --name niji-original
python3 scripts/voice_clone.py use --name niji-original --skip-preview   # 只切换，不试听

# 声线管理：改名 / 删除（删除当前激活声线会被保护；可先 use 或 --fallback-to）
python3 scripts/voice_clone.py rename --old voice-20261218-233501 --new niji-soft
python3 scripts/voice_clone.py delete --name niji-soft
python3 scripts/voice_clone.py delete --name niji-soft --fallback-to niji-original

# 查看当前声线/服务 / 自检（optional 字段列出去噪/分离能力）
python3 scripts/voice_clone.py status
python3 scripts/voice_clone.py self-check
```

## 行为说明

1. **人声清洁流水线**（默认 auto，`clean` 子命令可单独运行；处理记录与前后指标进结果 JSON、`meta.json` 和 `notes`）：
   - 解码：任意音视频 → 16k 单声道 PCM16 WAV；用帧能量分位 + 谱平坦度估计 `snr_db` / `flatness_low`
   - BGM/伴奏分离：`auto` 时仅当 `snr_db < 28` 且低声区谱平坦度 `< 0.08`（连续背景偏音乐/谐波）才跑 demucs htdemucs 两轨分离；分离后校验「伴奏/人声能量比 > -2 dB」才采信，否则保留原音；`--separate-vocals` 单独传等价 `always`
   - 去噪：`auto` 时当前音频 `snr_db < 28` 才处理；GTCRN（sherpa-onnx，CPU 0.3~0.5s/10s）→ 不可用时 ffmpeg `highpass+afftdn` 兜底
   - 高通 `f=60`（去低频隆隆声）→ 选段/首尾静音修剪（≤30s 素材裁掉首尾静音，>30s 自动选最长语音段 ≤12s）→ 两遍 `loudnorm`（I=-20 LUFS，TP=-1.5，线性模式；失败回退未归一化）→ 校验 16k 单声道、2~30s
2. **逐字文稿**：优先 `--text`/`--text-file`；否则 SenseVoice 在**清洁后的参考音频**上自动转写；写入 `ref.txt` 必须与参考音频逐字对应
3. **声线库管理**：`list` 查看全部声线/当前激活；`use --name` 切换；`rename --old --new` 改名（同步 meta.json，当前激活会跟着改）；`delete --name` 删除（若删除当前激活声线需先 `use` 其它声线或传 `--fallback-to <name>`；删除最后一条会回退内置中文女音色）
4. **加载声线**：参考音频/文稿保存到声线库 `~/.local/share/cosyvoice/voices/<name>/` 并写入 active ref；服务已在跑时通过 mtime 检测**热加载**（`add_zero_shot_spk`，免重启）；服务没跑才用 `venv_vllm` + `VLLM_ENABLE_V1_MULTIPROCESSING=0` 启动 `cosyvoice_server.py` 并轮询 `/health`（启动约 25~60s）
5. **试听播放**：POST `/v1/tts` 合成试听句 → `~/.cache/voice-clone/preview.wav` → 依次尝试 WSL→Windows SoundPlayer / ffplay / aplay / paplay；手机气泡下一句回复也会自动用新声线
6. 旧参考文件备份为 `ref.wav.bak` / `ref.txt.bak`

## 常见问题

- **用日语/英语等外语动漫原声做参考、中文回复时**：服务端已自动走 `inference_cross_lingual`（跨语言克隆，去掉 LLM 侧参考文本/语音 token 只借音色），不会再中日混读/发糊；参考素材仍建议 6~10s 且为原始音轨（外放再录会掉音质）
- **克隆声线不对**：确认 `--text` 与录音逐字一致；先用 `clean` 子命令试听清洁后的参考；逐个关清洁步骤排查：`--denoise off`、`--separate-vocals never`、`--no-normalize`、`--no-clean`（全部跳过，原始人声直接进模型），用 `--name` 另存声线对比；BGM 重时加 `--separate-vocals always`
  - 手机侧 MCP 工具 `voice_clone_setup` 已同步透传：`denoise`(auto/on/off)、`no_denoise`、`separate_vocals`(auto/always/never)、`no_normalize`、`no_clean` 可选参数
- **克隆出来声音太小/发闷**：多半参考音频本身太轻（旧素材 mean≈-40dB）或有底噪；`clean`/`setup` 默认会把响度拉到约 -20 LUFS，核对 `clean.final` 的 `snr_db`/`rms_db`/`lufs`
- **服务起不来**：看 `~/.cache/voice-clone/cosyvoice-server.log`；确认 `venv_vllm` 存在且模型 `vllm/` 已导出
- **没声音/播放失败**：试听 WAV 仍在 `~/.cache/voice-clone/preview.wav`；手机侧下一句 TTS 会使用新声线
- **去噪/分离没生效**：跑 `self-check` 看 `optional.gtcrn_ready` / `optional.demucs`；缺失时会自动降级（ffmpeg afftdn / 跳过分离），或按 `references/requirements.md` 补装
- **vLLM 兼容坑 / 版本锁 / 模型下载 / 本地补丁**：详见 `references/requirements.md` 与 `references/notes.md`
- **项目案例（宿主仓库，仅阅读索引，非运行依赖）**：`knowledge/kb/cases/voice-clone-stt-tts.md`（STT 乱码/参考素材/串声根因与取舍）
