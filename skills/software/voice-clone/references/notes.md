# voice-clone · 选型与坑（2026-12-18）

## CosyVoice2 vLLM 环境（机器本地）

- 用户 conda 环境 `llm_study` 自带 vllm 0.11.2 / torch 2.9.0+cu128 / transformers 4.57.1
- 隔离 venv：`~/.local/share/cosyvoice/venv_vllm`（`--system-site-packages` 继承 llm_study，
  只装缺失小包：hyperpyyaml/wetext/librosa/soundfile/conformer/inflect/omegaconf/hydra-core/
  lightning/gdown/pyworld；stub `deepspeed` 避开 CUDA_HOME 报错）
- 本地 CosyVoice 适配 vllm 0.11.2 两处补丁（`~/.local/share/cosyvoice/CosyVoice/cosyvoice/vllm/cosyvoice2.py`）：
  1. `from typing import Optional, Union, Iterable`
  2. 增加 `embed_input_ids`（调用 `self.model.embed_input_ids`；v0.11.2 不再认 `get_input_embeddings`）
- 必须 `VLLM_ENABLE_V1_MULTIPROCESSING=0`：自定义模型注册在进程内，spawn 子进程会丢注册报
  `Model architectures ['CosyVoice2ForCausalLM'] are not supported`
- 导出权重在 `pretrained_models/CosyVoice2-0.5B/vllm/`（首次导出 ~1min；之后加载 ~25s）
- 实测 RTF 0.25~0.39（13 字 3.6~4.1s / 68 字 5.0s）；旧 PyTorch 路径 RTF~1.3

## 参考音频规范（CosyVoice2 zero-shot）

- 3–30s（frontend 硬断言 ≤30s；<2s 克隆不稳）；默认取整段；>30s 自动 silencedetect 选最长语音段 ≤12s
- ref.txt 必须与音频逐字对应（错字/漏字明显降质量）
- 16k 单声道 PCM16 WAV 即可（CosyVoice 内部会处理重采样）
- 有 BGM 时优先用人声干净片段；可选 `--separate-vocals`（demucs，需另装）

## 进程管理坑

- 不要 `pkill -f cosyvoice_server`：agent Bash 包装进程命令行可能含该文本导致自杀；
  本 skill 按 8792 端口 `ss -ltnp` 找 PID + 校验 `/proc/<pid>/cmdline` 后 kill
- 旧参考文件每次覆盖前备份 `.bak`；切换声线 = 换 ref 文件 + 重启服务（无训练）

## 人声清洁流水线（2026-12-19 对比实测后定稿）

背景：此前 setup 只做 ffmpeg 抽 16k 单声道，默认不去噪/不分离/不归一化；现有声线库参考
音频普遍很轻（mean ≈ -40dB，max ≈ -16~-22dB）。加了「分离 → 去噪 → 高通 → 选段/修剪 →
两遍 loudnorm」流水线，auto 策略避免对干净素材过度处理。

### 候选方案对比（16k 参考素材，SI-SDR vs 干净人声；信噪比约 2dB 的白噪混合）

| 方案 | 耗时(9.6s) | 含噪 SI-SDR | 干净素材 SI-SDR（副作用） | 结论 |
|---|---|---|---|---|
| 无处理（原始含噪） | — | -1.0 dB | — | 基线 |
| ffmpeg `highpass+afftdn(nr=12)` | <1s | 3.6 dB | — | 仅作兜底 |
| ffmpeg `afftdn(nr=20)` | <1s | 4.4 dB | — | 强去噪不如 GTCRN |
| demucs htdemucs（两轨） | ~12s（含加载）/GPU | 7.3 dB | 9.6 dB（corr 0.95） | BGM 必须，纯噪不如 GTCRN |
| **GTCRN（sherpa-onnx, 0.5MB）** | **0.35s CPU** | **9.3 dB** | **11.1 dB（corr 0.96）** | **默认去噪引擎** |
| DPDFNet2（sherpa-onnx, 10MB） | 0.75s CPU | 6.7 dB | -0.2 dB（安静素材被压成近乎静音） | 弃用（激进度不可控） |

- 输出电平影响 GTCRN 激进度：同一段干净语音，输入越低损越少（-20dB 增益输入 SI-SDR 16.3，
  0dB 11.1，+12dB 6.2）；所以在**归一化前**做去噪（流程顺序：分离→去噪→高通→选段→
  loudnorm），且干净素材（`snr_db ≥ 28`）直接跳过去噪。
- 自动判定指标（numpy，25ms 帧/10ms 步进）：`snr_db = p95 - p10`（说话电平与底噪差）；
  `flatness_low` = 能量最低 25% 帧的谱平坦度（白噪 ~0.5，音乐/谐波 ~0.01-0.03，静音≈0）。
  - BGM 疑似：`snr_db < 28 and flatness_low < 0.08` → 跑 demucs。为避免误杀干净人声
    （如带静音段但动态范围小的语音），分离后校验 `mean_volume(no_vocals) - mean_volume(vocals)`：
    实测干净素材 -8.4~-9.5 dB，真实伴奏（伴奏比人声低 6dB 时）+1.7 dB、更响时 +16 dB；
    `> -2 dB` 才采信 vocals，否则保留原音。
  - 去噪：当前音频（分离后重测）`snr_db < 28` 才处理。
- 响度：两遍 loudnorm `I=-20:TP=-1.5:LRA=7:linear=true`（第一遍 JSON 测量，第二遍应用），
  输出 16k 单声道 s16；失败回退未归一化转码。旧参考 mean≈-40dB → 归一化后约 -23dB RMS，
  TTS 输出音量也随参考抬升。
- 高通 `f=60` 去掉低频隆隆声（实测电话录音低于 150Hz 含明显噪声能量，且 60Hz 不影响基频）。
- demucs 输入先 ffmpeg 转 44.1k 立体声（模型原生采样率），输出 vocals 再转回 16k 单声道。
- 环境分离坑：`python3`（conda llm_study 3.13）没有 sherpa-onnx，`/usr/bin/python3`（3.10）
  才有；故去噪/转写统一走 `audio_worker.py`，由 `find_sherpa_python()` 自动找解释器
  （env `VOICE_CLONE_SHERPA_PYTHON` 可覆盖）。demucs 同理自动探测 `audio_env`。
- `clean` 子命令可只看清洁结果（写 16k WAV + 指标 JSON），不碰声线库/服务；`meta.json`
  的 `clean.stages` 记录实际生效的处理链。


## 跨语言参考音频（日语动漫声线 → 中文播报）（2026-12-19 实测修复）

- 现象：用 4.24s 日语动漫录音做参考、中文合成文本时，输出「日语和中文混合 / 说话不清、
  拖长带大段静音」（同一句 19 字输出 9.9~15.2s，ASR 首词错成「尼姑/猫や」）。
- 根因：`cosyvoice_server.py` 原先无论参考语言一律走 `inference_zero_shot`；日语 prompt_text +
  speech token 进 LLM 后让它接着说，跨语言（ja→zh）时泄漏日语语流/过渡怪。
  另：参考仅 4.24s 偏短、且 SenseVoice 自动转写不准确（"体を動かすといいやてかける から ね。"，
  Whisper 为「体動かすといいやってかけるからね」），更易不稳定。
- 修复：`cosyvoice_server.py synth()` 用 `_lang_hint()` 粗分 prompt/tts 语言（kana→ja / hangul→ko /
  CJK→zh / latin→en）；语言不同走 `model.inference_cross_lingual(text, prompt_wav,
  zero_shot_spk_id=spk_id)`（去掉 LLM 侧 prompt_text/llm_prompt_speech_token，仅用 flow/spk
  embedding 借音色）。同语言仍走 zero_shot。
- 实测（同一日语参考 + 同一 19 字中文句）：修复后 `yield speech len 4.96s`、RTF 0.79（约为 zero_shot
  的 3 倍但可接受，手机按 ≤48 字分段因此单段 <20s）、SenseVoice ASR 完全正确
  「你好呀，今天天气不错，我们出去走走吧。」。
- 使用建议：日/英等外语参考可以直接中文播报；参考音频仍建议 6~10s、直接原始音轨（不要外放再录），
  逐字文稿尽量准确（同语言克隆时必需；跨语言模式影响较小）。<5s 素材 setup 会提示偏短。

## 参考文本与日语合成（2026-12-19 晚定位，2026-12-20 补记）

- **逐字稿不可信来源**：手机面板语音输入会先用 `/v1/stt`（SenseVoice-small，中文向）转写录音，
  再作为 `--text` 传给 `voice_clone_setup`。日语动漫喊叫的转写基本是乱码（如
  `くシここにもバるまだバだ出ロ変態バ鹿しね この動画も知らない！`），导致 `ref.txt` 与音频不符。
- **现象/复现**：日语同语种合成走 `inference_zero_shot`（cached `spk2info["niji"]` 含错配
  prompt_text tokens + 参考 speech tokens）时，会出现长前导静音/低频伪影、参考文本泄漏
  （如「この動画も知らない」）、时长 4~19s 漂移、音色/性别感漂移；同一参考同一句话重复合成
  结果不稳定（vLLM `top_k=25` 无固定 seed）。
- **参考素材门槛**：4~11s、RMS −38~−46dB 的手机外放录音 + F0 550~690Hz 高音喊叫，speaker
  embedding 不稳；换 10s 正常语声 `niji-base`（F0≈278Hz）对比明显更稳。建议 6~10s 单人、
  正常语气/足够音量、无 BGM/其他角色；喊叫素材不适合零样本克隆。
- **语种路由**：`_lang_hint` 遇无假名日语（如「大変態！大変態！」）会判成 `zh` 走 cross_lingual；
  `_load_ref_if_needed` 热加载未刷新 `_state["prompt_text"]`（影响 p_lang/告警）。跨语种已走
  `inference_cross_lingual`；外语材料建议提供准确原文或统一 cross_lingual。
- **项目案例（宿主仓库，仅阅读索引，非运行依赖）**：`knowledge/kb/cases/voice-clone-stt-tts.md`。
