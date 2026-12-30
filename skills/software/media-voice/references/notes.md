# media-voice · 选型与坑（2026-12-15 首次实战沉淀）

## STT 选型结论（中文短语音）

SenseVoice-small（sherpa-onnx int8）> whisper-medium > whisper-small ≫ vosk-model-small-cn。
vosk 用户实测中文质量差，仅作极端离线兜底，不再部署。

## SenseVoice 模型（机器本地，不进 git）

- 位置：`~/.local/share/sherpa-onnx/sense-voice-zh/{model.int8.onnx,tokens.txt}`
- 来源：`hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17`
- sherpa-onnx 2.0.3 移除了 `read_wave`——本 skill 的 stt_engine 用 stdlib `wave` 自读，
  任意采样率线性插值重采样到 16k

## CosyVoice2 zero-shot 参考（voice-ref 产物的消费方）

- 3–30s（frontend `_extract_speech_token` 硬断言 ≤30s；<2s 克隆不稳）
- ref.txt 必须与 ref.wav 逐字对应（prompt_text ↔ 音频对齐），错字降质量
- 跨语种：日/韩/粤参考可直接合成中文（CosyVoice2 特性，实战验证过日语女声素材）
- BGM 重的素材：SenseVoice 转写会重复/错乱 → 转写质量差 = 素材脏，换干净人声段

## 坑

1. **`/tmp` 与 home 跨文件系统**：产物搬运用 `shutil.move`，`Path.rename` 会 EXDEV
2. **ffmpeg silencedetect 无输出 = 连续有声**（BGM 铺底），`--auto` 会退化为固定窗口
3. **http_proxy 劫持 localhost**：任何本机 HTTP 调用显式 `ProxyHandler({})`
4. CosyVoice2 全依赖链见 `apps/companion/backend/cosyvoice_server.py` 模块注释
   （ghfast.top 拉 tarball、matcha 子模块必须补、setuptools<81 钉死保 pkg_resources）
5. **hyperpyyaml 延迟解析**（2026-12-15 七次启动的教训）：requirements.txt 装齐 +
   `import` 直测全过都**不算**验证完——yaml 的 `!new:`/`!name:` 类是实例化时才
   pydoc.locate 的。正确姿势：`grep -oE '![a-z]+:[A-Za-z_][A-Za-z0-9_.]*' yaml |
   sort -u` 逐个 locate 预检。实测漏装链：wget→lightning→matplotlib→pyarrow→
   tokenizer(whisper)→gdown→torchcodec 一路惊喜
6. **torchaudio≥2.9 的 `load` 强制走 torchcodec**（torch 2.14 实测）：CosyVoice
   `load_wav` 虽写了 `backend='soundfile'` 也被无视。已在 vendored
   `cosyvoice/utils/file_utils.py` 打 soundfile 直读补丁（重采样仍用 torchaudio）
7. **whisper 硬导入共 3 处**（frontend/dataset.processor/tokenizer）全用 try/except
   守卫补丁绕过，等价实现/训练路径不用；CUDA onnxruntime 无 provider 时 campplus/
   speech_tokenizer 走 CPU，参考音频处理毫无压力
8. **pkill/pgrep -f 自匹配**（AGENTS.md 旧坑新形态）：agent 会话里 Bash 工具的
   harness 包装进程命令行包含你敲的命令文本——`pkill -f cosyvoice_server` 会把
   正在执行的包装 shell 自己杀掉（exit 144）；交互调用看门狗时 `pgrep -f
   'cosyvoice_server\.py'` 也会误报「进程活着」。cron 触发无此问题（cmdline 干净）；
   交互场景用锚定模式 `pgrep -f '^~+cosyvoice_server\.py'` 或直接查端口
