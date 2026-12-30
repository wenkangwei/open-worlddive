# voice-clone 依赖与安装说明（2026-12-19 更新）

> 目标：新机器/新 agent 拿到本 skill 后按此文档装齐依赖即可用。
> 模型权重与参考音频**不入 git**，需按下面路径放机器本地。

## 1. 硬件 / 系统

| 项 | 要求 | 实测环境 |
|---|---|---|
| OS | Linux / WSL2（Windows 侧播放用 PowerShell） | WSL2 Ubuntu |
| GPU | NVIDIA CUDA，≥6GB 显存（建议 8GB） | RTX 5070 Laptop 8GB，CUDA 12.8 |
| 系统工具 | `python3`, `ffmpeg`, `ffprobe`, `numpy`；可选 `demucs` 可执行（BGM 分离）；可选 `sherpa-onnx`（GTCRN 去噪 + SenseVoice 转写） | ffmpeg 6.x；ffmpeg 需带 `afftdn`/`highpass`/`loudnorm`/`silencedetect` 过滤器 |
| 磁盘 | 模型+环境约 10GB（不含继承 env） | 6GB 模型 + 0.6GB venv_vllm |
| 显存/内存 | 服务常驻约 **3.5GB VRAM / 5.1GB RAM** | |

## 2. Python 环境（推荐：vLLM 路径）

CosyVoice2 有两条运行路径：

- **vLLM 路径（推荐，本 skill 默认）**：RTF 0.25~0.39；13 字 ~4s，68 字 ~5s
- Legacy PyTorch 路径（兜底）：RTF ~1.3；13 字 14~20s，仅当 vllm 不可用时自动回退

### 2.1 已验证版本（关键包）

| 包 | 版本 | 备注 |
|---|---|---|
| Python | 3.13.9 | venv_vllm（`--system-site-packages` 继承 `llm_study`） |
| torch / torchaudio | 2.9.0+cu128 | CUDA 12.8 |
| vllm | 0.11.2 | V1 引擎；需 `VLLM_ENABLE_V1_MULTIPROCESSING=0` |
| transformers | 4.57.1 | vllm 0.11.x 要求 |
| numpy | 2.5.5 | venv 内覆盖（继承环境为 2.5.0） |
| onnxruntime | 1.27.0 | campplus / speech_tokenizer |
| diffusers | 0.35.2 | |
| HyperPyYAML | 1.2.3 | CosyVoice yaml |
| wetext | 0.2.1 | 文本前端 |
| conformer / inflect | 0.3.2 / 7.6.0 | CosyVoice 依赖 |
| librosa / soundfile / pyworld | 1.1.0 / 0.14.0 / 0.3.5 | 音频处理 |
| omegaconf / hydra-core | 2.3.1 / 1.3.8 | |
| pytorch-lightning / lightning | 2.6.6 / 2.6.6 | CosyVoice flow |
| gdown | 7.0.0 | 模型下载工具 |
| sherpa-onnx（系统 python） | 2.0.3 | 本地 STT 兜底 + GTCRN 语音去噪（需 `OfflineSpeechDenoiser`） |
| numpy（跑 `voice_clone.py` 的 python） | ≥1.24（2.x 实测） | auto 噪声判定（帧能量分位 + 谱平坦度） |

完整锁版本见：
- `scripts/requirements-base.txt`（torch/vllm/transformers/numpy/onnxruntime/diffusers）
- `scripts/requirements-vllm.txt`（CosyVoice2 额外依赖，含 numba 等传递依赖）
- 旧 PyTorch 兜底 venv（可选）：Python 3.10.12 + transformers 4.51.3 + numpy 1.26.4 + torch 2.14.1+cu130 / torchaudio 2.11.1 + onnxruntime 1.23.2 + diffusers 0.29.0 + x-transformers 2.34.7 + modelscope 1.40.3；不需要 vllm

### 2.2 安装步骤

```bash
# A. 基础栈：已有 vllm 0.11.2/torch 2.9+cu128/transformers 4.57.1 环境可直接用（如 llm_study）；
#    否则新建一个 Python 3.13 环境：
python3.13 -m venv ~/.local/share/cosyvoice/venv_base
~/.local/share/cosyvoice/venv_base/bin/pip install -r scripts/requirements-base.txt

# B. 隔离 CosyVoice venv（推荐 --system-site-packages 复用基础栈，不复制几个 GB 的 torch/vllm）
#    若基础栈就在当前 python：python -m venv --system-site-packages ~/.local/share/cosyvoice/venv_vllm
~/workspace/miniconda3/envs/llm_study/bin/python -m venv --system-site-packages \
    ~/.local/share/cosyvoice/venv_vllm
~/.local/share/cosyvoice/venv_vllm/bin/pip install -r scripts/requirements-vllm.txt

# C. 若继承环境有 deepspeed 且 CUDA_HOME 缺失导致 save_pretrained 报错：
#    在 venv 内放一个 stub（或从基础 env pip uninstall deepspeed）
SP=$(~/.local/share/cosyvoice/venv_vllm/bin/python -c "import site; print(site.getsitepackages()[0])")
mkdir -p "$SP/deepspeed" && printf 'class DeepSpeedEngine:\n    pass\n' > "$SP/deepspeed/__init__.py"

# D. 系统 python3（跑 voice_clone.py / STT 兜底 / GTCRN 去噪）：
pip install sherpa-onnx==2.0.3 numpy
#    ⚠ 注意：voice_clone.py 运行的解释器不一定有 sherpa-onnx（本机默认 python3 是
#    conda llm_study 3.13，未装 sherpa；/usr/bin/python3 3.10 装有 2.0.3）。
#    脚本会自动扫描 当前解释器 → /usr/bin/python3 → PATH python3 找能 import
#    sherpa_onnx 的解释器，用 audio_worker.py 执行去噪/转写；也可显式指定：
#    export VOICE_CLONE_SHERPA_PYTHON=/usr/bin/python3
```

## 3. 模型资产（机器本地，不进 git）

### 3.1 CosyVoice 源码 + CosyVoice2-0.5B 权重

| 资产 | 路径 | 大小/来源 |
|---|---|---|
| CosyVoice 源码 | `~/.local/share/cosyvoice/CosyVoice/` | GitHub `FunAudioLLM/CosyVoice`；**必须补 `third_party/Matcha-TTS` 子模块** |
| CosyVoice2-0.5B | `~/.local/share/cosyvoice/pretrained_models/CosyVoice2-0.5B/` | ModelScope/HF `iic/CosyVoice2-0.5B`；原始约 5.3GB，含 vllm 导出后 6.0GB |
| vLLM 导出权重 | `.../CosyVoice2-0.5B/vllm/{config.json,generation_config.json,model.safetensors}` | 首次 `load_vllm=True` 启动自动从 llm.pt 导出（~1min，706MB safetensors） |

模型目录关键文件：`llm.pt`(1.9G)、`flow.pt`(430M)、`flow.cache.pt`(430M)、`hift.pt`(80M)、
`speech_tokenizer_v2.onnx` + `.batch.onnx`(各 474M)、`campplus.onnx`(27M)、
`flow.decoder.estimator.fp32.onnx`(274M)、`flow.encoder.fp16.zip`/`fp32.zip`、`cosyvoice2.yaml`、
`asset/`、`CosyVoice-BlankEN/`（Qwen2 tokenizer/config）。

**本地源码补丁（vllm 0.11.2 必需）**：
1. `CosyVoice/cosyvoice/vllm/cosyvoice2.py`
   - 顶部：`from typing import Optional, Union, Iterable`
   - 类内增加：
     ```python
     def embed_input_ids(self, input_ids: torch.Tensor) -> torch.Tensor:
         return self.model.embed_input_ids(input_ids)
     ```
     （vllm 0.11.2 不再接受只有 `get_input_embeddings` 的模型；否则报
     `This model does not support --runner generate` / `Qwen2Model has no attribute get_input_embeddings`）
2. `CosyVoice/cosyvoice/utils/file_utils.py`：torchaudio≥2.9 `load_wav` 被 torchcodec 接管，
   已打 soundfile 直读补丁（见 `media-voice/references/notes.md`）
3. 删除空的 `pretrained_models/CosyVoice2-0.5B/vllm/` 目录：`export_cosyvoice2_vllm` 见目录存在就跳过导出，
   空目录会导致 vLLM 报 `Invalid repository ID / no config.json`；删掉后重启自动重新导出。

**必须设置环境变量**：`VLLM_ENABLE_V1_MULTIPROCESSING=0`
（自定义 `CosyVoice2ForCausalLM` 注册在父进程，spawn 子进程会丢注册报
`Model architectures ['CosyVoice2ForCausalLM'] are not supported`；同时避免双倍内存/启动 OOM）。

### 3.2 SenseVoice-small（仅无 `--text` 时自动转写用）

| 资产 | 路径 | 来源 |
|---|---|---|
| SenseVoice-small int8 ONNX | `~/.local/share/sherpa-onnx/sense-voice-zh/{model.int8.onnx,tokens.txt}`（约 229MB） | hf-mirror.com `csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17` |

模型缺失时可跳过：调用 setup 时用 `--text "逐字文稿"` 显式提供文字即可。

### 3.3 demucs（可选，BGM/伴奏人声分离）

- 本机已装在 conda `audio_env`：`~/workspace/miniconda3/envs/audio_env/bin/demucs`
  （demucs 4.0.1 + torch 2.8.0+cu128 + torchaudio 2.8.0 + numpy 2.0.2）。
- 模型权重 `htdemucs` 缓存在 `~/.cache/torch/hub/checkpoints/955717e8-8726e21a.th`（84MB；
  首次运行会自动从 `dl.fbaipublicfiles.com` 下载）。
- 脚本自动发现顺序：`VOICE_CLONE_DEMUCS_BIN` → `VOICE_CLONE_DEMUCS_PYTHON`（按 `-m demucs` 调用）
  → `which demucs` → `~/miniconda3/envs/*/bin/demucs`、`~/workspace/miniconda3/envs/*/bin/demucs`、
  `~/miniforge3/envs/*/bin/demucs`、`~/.local/share/cosyvoice/venv*/bin/demucs`。
- 新机器装法（任选其一，建议独立环境避免和 venv_vllm 的 torchaudio 2.9 冲突）：
  ```bash
  # 方案 A：conda（本机实测版本）
  conda create -n audio_env python=3.9
  conda activate audio_env
  pip install torch==2.8.0 torchaudio==2.8.0 numpy==2.0.2 demucs==4.0.1
  # 方案 B：venv + pip（需自行确认 torchaudio 与 demucs 兼容）
  python3 -m venv ~/.local/share/cosyvoice/venv_demucs
  ~/.local/share/cosyvoice/venv_demucs/bin/pip install demucs
  ```
- 未安装时：`--separate-vocals always` 会明确报错；auto 模式仅跳过分离并记 note。

### 3.4 GTCRN 语音去噪模型（可选，sherpa-onnx）

| 资产 | 路径 | 来源 / 校验 |
|---|---|---|
| gtcrn_simple.onnx | `~/.local/share/sherpa-onnx/speech-enhancement/gtcrn_simple.onnx`（535KB） | GitHub `k2-fsa/sherpa-onnx` release `speech-enhancement-models`；sha256 `e77603ac0c23dac3227dd2d7135b3a585cbee2679048aecfa886657d3ae1b534` |

```bash
mkdir -p ~/.local/share/sherpa-onnx/speech-enhancement
# 直连 GitHub 被墙时用镜像（2026-12-19 实测 gh-proxy.com 可用）
curl -L -o ~/.local/share/sherpa-onnx/speech-enhancement/gtcrn_simple.onnx \
  https://gh-proxy.com/https://github.com/k2-fsa/sherpa-onnx/releases/download/speech-enhancement-models/gtcrn_simple.onnx
sha256sum ~/.local/share/sherpa-onnx/speech-enhancement/gtcrn_simple.onnx
```

模型缺失时 auto/on 去噪自动降级为 ffmpeg `highpass+afftdn`，不影响流程。

### 3.5 参考声线（运行时数据）

- 当前激活：`~/.local/share/cosyvoice/ref/{ref.wav,ref.txt}`（16k 单声道 PCM16 WAV，2~30s；旧文件自动 `.bak`）
- 多声线库：`~/.local/share/cosyvoice/voices/<name>/{ref.wav,ref.txt,meta.json}`（`meta.json` 含 `clean` 处理链与质量指标）
- 试听：`~/.cache/voice-clone/preview.wav`；服务日志：`~/.cache/voice-clone/cosyvoice-server.log`

## 4. 安装后验证

```bash
cd skills/software/voice-clone
python3 scripts/voice_clone.py self-check
# 期望：ok=true, ffmpeg/ffprobe/server_script/worker_script/model_dir/venv_vllm/ref_dir 均 true；
#       服务未启动时 service_running=false（首次 setup/use 会自动启动，约 25~60s）
#       optional：numpy/sherpa_denoiser/gtcrn_model/gtcrn_ready/demucs/ffmpeg_afftdn
#       全 true/非 null 表示清洁流水线完整可用；缺项会自动降级
python3 scripts/voice_clone.py clean --input sample.mp3 --out /tmp/clean.wav   # 只清洁试听
python3 scripts/voice_clone.py setup --input sample.mp3 --text "逐字文稿" --name demo
python3 scripts/voice_clone.py list
python3 scripts/voice_clone.py use --name demo
```

## 5. 播放依赖

- WSL：`powershell.exe`（Windows `Media.SoundPlayer.PlaySync()`，实测可用；需 `wslpath`）
- Linux 桌面：任一 `ffplay` / `aplay` / `paplay` / `pw-play`
- 都不可用：试听 WAV 仍会保存到 `~/.cache/voice-clone/preview.wav`；手机侧通过 bridge `/v1/tts` 播放新声线
