# 分层 PSD 与 Live2D（PSD2Live）绑定 SOP

## PSD 规范

### 推荐图层顺序（底 → 顶）

```
back hair
topwear / body
leg-l, leg-r（全身模型）
arm-l, hand-l, arm-r, hand-r
neck
face
eyewhite-l, irides-l, eyelash-l
eyewhite-r, irides-r, eyelash-r
mouth
front hair
headwear / badge / FX
```

### 每层要求

- 必须是**完整件**：被上层遮挡的区域也要有内容（脸被刘海遮住的额头、后发被身体挡住的中间、袖子盖住的
  躯干侧边、手盖住的袖口、虹膜下方的眼白、头饰下的头发垫底）。否则绑定后一有位移就露透明洞。
- 同层不能混入别的部件颜色（发色/袜色/布料/皮肤/深色描边要按归属分开）；部件交接处允许 4–10px 重叠。
- 脸/颈/手要保留原画可见像素（腮红、鼻影、轮廓线、耳朵、手掌），遮挡区用同色系平滑填充，
  不要用 GrabCut 全局重建导致挖洞。
- 自动绑定默认**单层 front hair**；拆 side hair-l/r + back hair 在 PSD2Live 里容易在发根/遮罩处产生
  横向接缝和矩形撕裂，除非手工在 Cubism Editor 修，否则先不要拆。
- 虹膜/眼白/睫毛必须是独立完整层，PSD2Live 的 `eye_structure` 才非空，`eye/fitted` 模块才能启用
  眨眼、笑眼、困倦等表情。
- mouth 层做完整口腔底与唇线，PSD2Live 会额外生成闭嘴线；mouth 与下层脸部重叠，避免张嘴时露缝。

### 生成 PSD

```bash
python3 scripts/build_psd.py <slug-dir> --out <slug-dir>/exports/layered.psd \
  --preview <slug-dir>/qa/psd-preview.png
```

- 需要 `psd_tools`（`pip install psd-tools`）。脚本按 `character.json.parts` 的 `layer` 与数组顺序
  （底→顶）建层，支持每项 `file/x/y` 或整图 `canvas` 对齐；输出 `layers_sheet` 风格的拼版便于检查。
- 如果 `character.json` 里没有 `layer` 字段，默认使用 `id` 作为层名。
- 参考实现（旧 H1 单图拆层）在 `knowledge/persona/assets/character/live2d/scripts/make_niji_psd.py`。

## PSD2Live 绑定与导出

### 工具检查与安装

上游：`https://github.com/tsunehimatoi/psd2live`（GPL-3.0；release `v3.15.0`）。

```bash
which PSD2Live || bash scripts/setup_psd2live.sh
PSD2Live -h
```

- 本机已恢复安装到持久目录 `~/.local/share/psd2live-3.15.0/PSD2Live-headless/`，
  wrapper 在 `~/.local/bin/PSD2Live` 与 `~/.local/bin/psd2live`（**不要放进 `/tmp`，会被清理**；
  之前 `/tmp/live2d_mcp_lab` 就被清掉过，所以 skill 里加了 `scripts/setup_psd2live.sh` 可重建）。
- **PSD2Live 核心（PSD 绑定、变形器/物理/表情生成、moc3/web/gif 导出）完全是本地 Java 程序，不依赖 Gemini、OpenAI 或任何生图 API，可离线运行**（已用现有 `niji.psd` 实测 `export --target gif` 成功）。
- 之前调研的 `qso/kinurig`（单张立绘 → AI 自动分层补全）才依赖 `GEMINI_API_KEY` + `gemini-nano-banana-3`，本 skill 不采用它：我们已经在第 1/2 步逐部件生成完整件，不需要 AI 拆分/补全，也就不需要 Gemini API。
- 该包是 Linux x64 headless（含 Java runtime）；完整 GUI/Windows/macOS 包在 release 页按需下载，
  WSL 跑 GUI 需 Xvfb + x11vnc/noVNC。
- 若本机没有且网络装不上：不要假装生成 `.moc3`，明确告知用户需安装 PSD2Live 3.15+ 或改用 Cubism Editor；
  仍可先交付 PSD、表情包与 Q 版木偶包。`skills/software/live2d-agent` 只做模型校验/打包/控制，
  **不生成 `.moc3`**。

### CLI 流程（PSD2Live 3.15.0 实测）

```bash
which PSD2Live || bash scripts/setup_psd2live.sh
PSD2Live targets          # 列出全部导出目标与 --set 选项
PSD2Live export --help

# 1) 自动绑定 → 可编辑工程（psd2live 项目/.cmo3/网格贴图等）
PSD2Live --input exports/layered.psd --output exports/v1-rig --atlas 2048 --mesh-spacing 32

# 2) 按目标导出（input 可为 .psd 或 .psd2live）
PSD2Live export exports/layered.psd --target moc3 --output exports/live2d --name <slug>
PSD2Live export exports/layered.psd --target web  --output exports/web  --name <slug>
# 快速展示/审阅角色模型也可直接导出 gif / webm / psd-pose / png-sequence：
PSD2Live export exports/layered.psd --target gif  --output exports/preview --name <slug> --set size=512
```

常用导出目标：`moc3`（Cubism `.moc3 + model3.json`）、`cmo3`、`web`（HTML+WASM+WebGL，含 `p2l.js`
`p2l_runtime.wasm` `<slug>.p2lrt`）、`p2lrt`、`gif`/`webm`/`mp4`/`sprite-sheet`/`png-sequence`（模型展示与
审片）、`gltf`（实验性）、`vtube-studio`、`spine`/`dragonbones`（实验性）。导出会写
`<base>.<target>.report.json` 列出降级/丢失项，必须查看。

模型包产物：`<slug>.moc3`、`<slug>.model3.json`、`<slug>.physics3.json`、`<slug>.cdi3.json`、
`<slug>.can3`、贴图 `textures/`、表情 `*.exp3.json`、动作 `motions/*.motion3.json`。
把标准模型包放 `exports/live2d/`，Web 运行时放 `exports/web/`，预览 GIF/截图放 `qa/`。

### MCP 流程

启动 headless MCP：`PSD2Live mcp --port 23871 --profile core --runtime-file ~/.psd2live/mcp-runtime.json`
（stdout 会打印 `endpoint http://127.0.0.1:<port>/mcp`、token、profile；`--store` 指定独立工作区）。

1. `project_import_psd`：导入 PSD；需要干净骨架可用 `modifiers: "empty"`，默认推荐栈（30+ 修改器）
   才能生成动作/表情/物理。
2. `modifier_stack` / `modifier_enable`：按需开关单个修改器。
3. `view_check_coverage` / `view_render_poses`：在编辑器内验证极值姿态与覆盖。
4. `project_export_target`：导出 moc3 / web / gif 等。

### 推荐 preset（v9c 实测）

- `headStrength / bodyStrength = 0.55`（转头不扯断脖子/长发）
- `frontHair / backHair = OFF`（自动物理会扯断长发）
- `eyeJelly = false`、`featureDisplacement = false`
- 目标：先“干净地动起来”，再逐步开效果；每开一项都重跑极值姿态对比。

## QA

```bash
python3 scripts/qa_pack.py --live2d exports/live2d/<slug>.model3.json
python3 ../live2d-agent/scripts/live2d_cli.py validate exports/live2d/<slug>.model3.json
```

并用无头 Chromium 打开 Web 播放页，逐项截图检查：

- 默认待机/眨眼/呼吸；7 表情逐一（smile/sad/angry/surprised/shy/sleepy/gloom）；
- 说话口型开合；动作 nod/shake/Idle；转头/身体侧倾极限；
- 背景透明（PNG 截图 alpha 非零比例合理，无黑底/白底）；
- 页面上设置 `window.READY` 时机正确，等资源加载完再渲染；Chromium WebGL 参数在 WSL 用
  `--use-gl=angle --use-angle=swiftshader --enable-unsafe-swiftshader`。

手机接入沿用现有 App 离线方案：`apps/companion/pocketmcp/app/src/main/assets/characters/`（共用 `player.html?model=<id>` + `models/<id>.p2lrt`）
（`player.html` + `p2l.js` + `p2l_runtime.wasm` + `<slug>.p2lrt`），用 `WebViewClient.shouldInterceptRequest`
拦截本地域；悬浮窗需要 `FLAG_HARDWARE_ACCELERATED`。

## 常见问题速查（来自实战复盘）

| 症状 | 根因 | 处理 |
|---|---|---|
| 眨眼变成闭眼弧线/无眼白 | 缺完整 `eyewhite-l/r` 或虹膜不完整 | 生成/重建完整眼白+椭圆虹膜+睫毛三层独立层 |
| 长发被扯断、发根横向接缝 | 拆了 side hair/back hair 自动绑定 | 自动绑定阶段保持单层 front hair；需要拆分交 Cubism 手工 |
| 抬头/转头露透明洞或碎边 | face/neck/topwear/back hair 遮挡区没补全 | 在部件生成阶段补全或按颜色平滑填充，勿用全局 GrabCut |
| 手臂/腿转动出现重影 | 底层（torso/hair）烤进了会动部件的完整副本 | 从底层按部件 footprint 挖掉，并给暴露区补平滑 underlay（见 Q 版经验） |
| 动作时露出手形状的洞/补丁 | 底层没有遮挡区像素，或补丁颜色突兀 | 逐部件生成时直接画完整底层；或拟合周边渐变+边界羽化 |
| 双手消失 | topwear 颜色筛选把皮肤色误当非布料 | 显式保留手掌原像素；填充只用衣物色 |
| 模型渲染一片空白 | WebView 缺硬件加速/GL 上下文丢失 | 加 `FLAG_HARDWARE_ACCELERATED`；Chromium 用 swiftshader 参数 |

## 视频/直播接入提示

- 视频渲染需要确定性：用 `launch-deck-video/scripts/build_avatar_pack.mjs` 把 Live2D 离线烘焙成
  确定性的 WebP 雪碧图（270×405、15fps）；不要在有状态 WebGL 视频页里直接跑 Live2D。
- Q 版木偶是纯 Canvas 2D 确定性函数，直接按 `avatar-q.json`/`avatar-q.js` 接入。
