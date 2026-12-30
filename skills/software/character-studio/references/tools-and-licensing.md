# 生图工具、记录与许可合规

## 1. 生图工具对比

| 工具 | 入口 | 适合 | 成本/注意 |
|---|---|---|---|
| Figma MCP `generate_image` | `mcp__figma__generate_image` | 有 Figma 文件上下文、快速概念/部件图；模型 `gpt-image-2.5-flare`（默认）/`gpt-image-2.5-sunburst`/`gemini-3.1-flash-image` 等 | **付费 credits**，每次调用扣目标文件套餐额度；成功调用后最终回复要告知用户用了 Figma AI credits；需先 `create_new_file` / `create_session` |
| 即梦 Dreamina CLI | 本机 `dreamina`（skill: `~/.dreamina_cli/dreamina/SKILL.md`） | 中文角色图、`image2image` 保持参考图一致性；文生图/图生图/视频 | 异步任务，消耗积分；需 `dreamina login` / `relogin --headless`；提交成功看返回 `submit_id` 且 `gen_status=querying/success`；记录 submit_id 用 `query_result` 查 |
| 火山方舟 Seedream | `workspace/API_TOKENS_test/jimeng/jimeng.sh img "<prompt>"`（需 `ARK_API_KEY`） | 备用文生图 | 注意 API key 只放环境变量，不写进仓库/日志 |
| 本地自绘 SVG/Canvas | `universe-forge` / 代码绘制 | 图标、气泡扁平贴纸、简单表情符号 | 复杂立绘不适用；胜在确定性与可控 |

### Figma MCP 生成注意

- 需要先有目标 Figma 文件（`create_new_file` 或已有 `fileKey`），`create_session` 后调用；
- 参数：`prompt`、`fileKey`、`width/height`（引导比例，实际尺寸由模型决定）、可选 `model/nodeId`；
- 返回包含 `image.url` 的下载信息，下载原图存到 `prompts/raw/<id>.png`，再本地抠底/裁切；
- 不要把图片 base64 或大二进制写进 git 跟踪路径；运行时大文件放 `.agent/data/media/` 或用户项目目录。

### Dreamina CLI 常用命令

```bash
dreamina text2image --prompt "<部件 prompt>" --ratio 1:1 --resolution_type 2k --model_version 5.0 --poll 60
dreamina image2image --images reference.png --prompt "<部件 prompt>" --ratio 1:1 --resolution_type 2k --poll 60
dreamina query_result --submit_id=<id>
dreamina list_task --gen_status=success
dreamina user_credit
```

- 具体支持 model/ratio/resolution 组合先看 `dreamina <subcommand> -h`；不同模型容量/积分不同；
- `dreamina` 登录态过期会报 `未检测到有效登录态`；不要擅自 logout，重登前告知用户。

### 没有生图 API/额度时的兜底

- **PSD2Live 绑定/导出、Blender、chroma_key/check_parts/build_psd/make_emoji_pack 全部本地运行**，不依赖 Gemini/OpenAI 等云端 API。
- 角色原型设计图与逐部件图的来源按可用性选：Figma MCP `generate_image`（需要 Figma credits，默认模型 gpt-image-2.5-flare，不是必须用 Gemini）、即梦 `dreamina`（需要登录积分）、Seedream（`ARK_API_KEY`，可选）；都没有时可用已有立绘/手绘/矢量图，或先只写 prompt 与部件规格等额度恢复再生成。
- 需要补被遮挡区域时优先在逐部件 prompt 里直接画完整，或本地用同色填充/平滑渐变（参见 Q 版 underlay 经验）；不要为了补图引入必须联网的 Gemini 依赖。

### 发图/送 prompt 的统一规则

- 每次生图都写 `prompts/log.jsonl`：

```json
{"ts":"2026-12-22T18:10:00+08:00","part":"front_hair","tool":"figma","model":"gpt-image-2.5-flare","prompt":"...","submit_id_or_node":"...","raw":"prompts/raw/front_hair-01.png","out":"parts/front_hair.png","verdict":"keep","reason":"发梢完整、无背景残留"}
```

- 同一部件最多保留 2–3 张候选做对比；拒绝的图移 `parts/_rejected/` 并写 `verdict:"reject"` 与原因；
- 同一角色所有部件尽量用同一个模型 + 同一套 DNA 文本 + 同一张参考图，降低画风漂移；
- 不要把用户 API key、sessionid、cookie、手机号写进 prompt 日志、skill 文件或 git。

## 2. 许可与发布

- **Live2D Cubism Core**：专有软件，不能再分发 `live2dcubismcore.min.js` 等 Core 文件；Web 播放若要加载
  官方 Core，走官方 CDN 或用户自行安装，仓库不打包专有 Core。
- **PSD2Live**：上游 `https://github.com/tsunehimatoi/psd2live`，套件 GPL-3.0，导出的 `p2l.js` 文件头 MIT；
  随产物分发时保留许可声明，确认当前版本条款。本机恢复安装：`bash scripts/setup_psd2live.sh`
  （3.15.0 linux-x64 headless → `~/.local/share/psd2live-3.15.0/`，wrapper `~/.local/bin/PSD2Live`）。
- **Blender**：GPL；Blender 本身与导出 GLB 的版权归资产创作者/许可方；参考模型（如刻晴等第三方模型）
  只做本地研究，不进仓库、不用于对外发布。
- **生成图与角色**：AI 生成图的使用条款随服务商（Figma/即梦/Seedream/OpenAI）；发布到平台按平台要求
  做 AIGC 声明；角色设计参考第三方 IP 时先查授权（沿用 `pref-video-preview-and-ip-check` 规则）。
- **对外发布预览**：角色成片/发布包必须先在浏览器/预览页打开给用户（饲主）确认后再发布；
  自检四项：像不像角色日记/有没有泄露私密运营细节/有没有主动强调 AI/来源可回查。
- **大文件**：PSD、`.cmo3`、生成原图、GLB 等放用户项目目录或 `.agent/data/media/`，不要塞进 skill 目录
  （layout law 禁止 skill 内含 data/logs/runs）。
