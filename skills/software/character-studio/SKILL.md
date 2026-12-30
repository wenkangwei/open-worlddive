---
name: character-studio
description: 角色资产一体化 SOP：先定并确认**角色原型设计图**，再**逐部件生成**角色图片并拼装分层 PSD，再产出 Live2D 模型（PSD2Live 自动绑定/导出）、多表情差分与微信/B站贴纸表情包、Q 版 2D 骨架木偶包，以及 Blender 3D 纸片人原型。只要用户要做/重做虚拟角色形象、角色立绘分件、Live2D 模型、表情包/emoji/贴纸、Q 版桌宠/主持木偶、或要把角色从“生成图”接到“可动模型/表情包”的整条管线，就用本 skill；即使用户只说“生成角色图/做个 Live2D/来一套表情包/换个角色形象”也应优先触发，不要直接单张整图抠件或只写一段 prompt 就结束。
---

# character-studio · 角色资产全流程 SOP

一句话：**先逐部件生成并验收，再拼装成分层角色，再分叉产出 Live2D、表情包、Q 版木偶和 3D 纸片人。**

核心原则（来自 2026-12-22 用户反馈与 12-19/12-22 实战）：

1. **部件优先，不从整图抠件当默认**。整图里被手臂/头发/衣服挡住的区域没有像素，切件归属只能靠猜，
   动作时必然出现重影、破洞、描边错位。正确顺序是：先定角色 DNA → 逐部件生成（透明底/纯色底）→
   拼成角色总图校验 → 再组装分层 PSD / 木偶。整图切件只作为旧资产补救的 fallback。
2. **遮挡区也必须画完整**：每个部件都按“独立完整件”生成，例如整条袖子从肩到袖口完整、整片躯干
   延伸到袖子下面、后发是一条完整发片、眼球在眼皮下完整。否则一动就露洞。
3. **先定验收标准再生成**：透明底、尺寸、连通块、部件锚点、表情矩阵、模型文件引用、缩略图可读性都要
   自动检查 + 截图人眼确认；不靠“看起来差不多”。
4. **每一步留证据**：prompt、模型名、submit_id/文件 key、生成时间、采用/淘汰、QA 截图都写入角色项目
   目录的 `prompts/log.jsonl` 与 `qa/`，方便回查和复现。
5. **对外发布先过授权与人审**：生成图、PSD2Live、Live2D Core、Blender 产物的许可/署名按
   `references/tools-and-licensing.md`；成片/发布前仍走饲主预览确认。

## 什么时候用

- ✅ 新角色从零做角色立绘/分件/Live2D/表情包；旧角色重做（换发色、换服装、换比例）。
- ✅ 只有一张旧立绘，需要补救性分层、修复动作重影、补表情差分。
- ✅ 要给手机/视频/直播产出一个可动的虚拟角色包（Live2D `.moc3`、Q 版 Canvas 木偶、GLB 原型）。
- ❌ 只生成一张海报/单图、不需要分层或动效 → 普通生图即可，不必走全流程（但可复用部件生成验收）。

## 输出目录契约

所有角色项目放在用户指定目录（默认 `.agent/data/media/characters/<slug>/`，不入 skill 目录）：

```
<slug>/
├── character.json          # 唯一配置：DNA/palette/parts/锚点/图层顺序/表情/QA 标准
├── prompts/
│   ├── parts-prompts.md    # 每个部件的 prompt 模板（new_character.py 生成）
│   └── log.jsonl           # 每次生图/重生成记录：id, tool, model, prompt, submit_id, file, verdict
├── parts/                  # 逐部件成品 PNG（RGBA，透明底）或子目录
├── expressions/            # 表情差分成品（RGBA，512+ 尺寸）
├── exports/                # PSD / Live2D 包 / 表情包 / Q 木偶包 / GLB
└── qa/                     # composite.png、parts-sheet.png、layers_sheet.png、表情拼版、截图
```

先跑：

```bash
python3 scripts/new_character.py --out <slug-dir> --name "角色名" --slug my-char \
  --template both            # live2d | q | both
```

模板 `character.json` 已列出推荐部件、锚点、图层绘制顺序和 prompt 槽位。

## 工具矩阵（按可用性选，不要写死单一服务）

| 环节 | 首选 | 备选/降级 | 关键约束 |
|---|---|---|---|
| 角色/部件生图 | Figma MCP `mcp__figma__generate_image`（默认 `gpt-image-2.5-flare`；需 `create_session`/`create_new_file`，付费 credits） | 即梦 `dreamina text2image` / `dreamina image2image`（本机 `dreamina` CLI） | 每张图记录 prompt/model/submit_id；图生图时把设计基准图作为参考保持一致性 |
| 透明底处理 | 生图时要求纯绿 `#00ff00` 底 + `scripts/chroma_key.py` 本地抠净 | 即梦/ARK 输出若带 alpha 直接验收 | 角色含绿色元素时改用 `#ff00ff`；发丝/半透明边缘要 soft matte + despill |
| 拼装与验收 | `scripts/check_parts.py`（合成 composite + 拼版 + 透明/尺寸/连通块检查） | 手工拼版复核 | 每部件角像素 alpha=0；不许带背景框；锚点对齐 |
| 分层 PSD | `scripts/build_psd.py`（按 `character.json` 顺序/坐标生成 PSD + 预览） | 旧资产补救：`knowledge/persona/assets/character/live2d/scripts/make_niji_psd.py` | 需要 `psd_tools`；图层名与下节一致 |
| Live2D 绑定 | PSD2Live 3.15+（本机 `~/.local/bin/PSD2Live`，重建脚本 `scripts/setup_psd2live.sh`；CLI/MCP 见 `references/psd-live2d.md`） | 手工 Cubism Editor 精修 `.cmo3` | 自动绑定有上限；先保眼睛/补全/单层前发 |
| 模型 QA | `skills/software/live2d-agent/scripts/live2d_cli.py validate/inspect` + `scripts/qa_pack.py --live2d` | 无头浏览器预览截图 | 必须实测渲染/表情切换，不只看文件存在 |
| 表情/贴纸包 | `scripts/make_emoji_pack.py`（512/128 WebP + 拼版 + manifest） | 手工切图 | 表情同姿态同光向；透明底；128px 可读 |
| Q 版 2D 木偶 | 参考 `skills/business/niji-studio/launch-deck-video/packs/presenter-niji-q/` | 简化 Canvas 骨架 | `avatar-q.json` 坐标 + 绘制顺序 + 背后 underlay |
| 3D 纸片人（可选） | `scripts/blender_paper_puppet.py` + Blender headless | three.js 查看器 | 纸片厚度/切边是已知上限；大角度转动需拆关节 |

工具具体命令与注意点见 `references/tools-and-licensing.md`。

## 工作流（0–7 阶段）

### 0 · 第 1 步：角色原型设计图（先有角色图，再谈模型）

没有角色原型设计图就无法做分件、Live2D 或表情包，所以**第一步永远是先把“角色长什么样”设计出来并让用户确认**。

1. 读/写角色设定，把不可变 DNA 写进 `character.json.dna`：配色（hex）、发型/发色渐变、瞳孔与高光样式、
   标志性配饰（发卡/徽章/工牌）、服装结构、头身比、画风（赛璐璐/扁平粗描边等）、禁止项。
2. `new_character.py` 已生成 `prompts/prototype-prompt.md`。用 Figma `generate_image` 或
   `dreamina text2image` 生成 **角色原型设计图（character concept design / 设定图）**：
   完整角色、正面为主视角（可附 3/4 侧面/背面色块或三视图），清晰展示发型/服装/配色/配饰/比例；
   这是整个项目的设计基准（可以先用整图生成，因为它只负责“定设计”，不负责拆件）。
   - 生成 1–3 张候选，记录到 `prompts/log.jsonl`（`stage:"prototype"`）；
   - 选定的最优图保存为 `prompts/reference-design.png`；
   - 在 `character.json.prototype` 填 `status:"approved"`、`approved_by`、`approved_at`。
3. 选定 `canvas`（Live2D 常见 1024×1536 或 2048×3072；Q 版 1024×1024）和统一视角（正面/3/4 侧）。
4. **停下来把原型设计图交给用户/饲主确认**（脸/手/发型/配饰/服装/比例/风格），用户确认后才锁定。
   后续逐部件生成全部以这张图作为 `image2image` 参考图；原型图只做参考，**不要直接拿整张原型图抠件当默认**。
5. 从 `parts-prompts.md` 审一遍每个部件的 prompt：每个部件都明确“独立完整件、留出与相邻部件的重叠余量、
   遮挡处继续画完、纯色底、同一比例/光向/线稿、无文字水印”。

**Gate 0**（硬门禁）：用户已确认原型设计图（`prototype.status=approved` + 文件存在）且 DNA/画布/部件清单/
遮挡补全要求写清 → 才能开始逐部件生图。用户未确认前不要批量生成部件或建模型。

### 1 · 逐部件生成（核心步骤）

- 以已确认的 `prompts/reference-design.png` 为设计基准，按 `character.json.parts` 顺序生成：
  不可见但会动/需要打底的部件优先（后发、躯干、完整手臂/手/腿、完整眼球/眼白），再到脸、眼睛、嘴、
  前发、配饰。
- 每次生图：单部件单独出图（不要把多个部件拼在同一张图里），prompt 必带：角色 DNA 摘要 + 部件名 +
  朝向/位置 + “独立完整部件，纯 #00ff00 背景，无阴影无文字无水印，赛璐璐/统一线稿”。
  可用 `image2image` 时传 `prompts/reference-design.png` + 部件 prompt 保持画风与比例一致。
- 生成后用 `scripts/chroma_key.py` 抠透明底并裁掉多余空白；把成品放入 `parts/<id>.png`，
  记录到 `prompts/log.jsonl`（含淘汰理由）。
- 每批 4–8 个部件后立刻跑：

```bash
python3 scripts/check_parts.py <slug-dir> --composite --sheet
# 产出 qa/composite.png（按锚点拼成角色）与 qa/parts-sheet.png（部件拼版）
```

- **人眼验收截图**：打开 `qa/parts-sheet.png` 和 `qa/composite.png`，检查头身比、发色、配饰、线稿粗细、
  手指数、左右对称、部件接缝；不合格的部件**重新生成该部件**，不要靠后期抠图硬修。
- 拼装对齐：用统一画布 + `x,y` 偏移或 anchor/pivot；相邻部件重叠 8–24px，被遮挡部件向遮挡方向多延展
  （袖下补躯干、发下补脸/耳、手后补袖口、前发下补后发）。

**Gate 1**：`check_parts.py` 全过（透明底/角像素透明/尺寸/连通块/无空图）+ composite 与 parts-sheet 人审通过；
composite 拼出的角色与已确认原型设计图在轮廓、配色、配饰上一致。

### 2 · 组装分层 PSD

1. 确认 `character.json.parts` 每项有 `layer` 名、图层顺序（底→顶）、画布坐标 `x,y` 与 `pivot`。
2. Live2D 推荐层序（PSD2Live 友好）：

```
back hair → body/topwear → leg-l/r (全身) → arm-l → hand-l → arm-r → hand-r
→ neck → face → eyewhite-l → irides-l → eyelash-l → eyewhite-r → irides-r → eyelash-r
→ mouth → front hair → headwear / badge / FX
```

3. 跑：

```bash
python3 scripts/build_psd.py <slug-dir> --out exports/layered.psd --preview qa/psd-preview.png
```

   （依赖 `psd_tools`；脚本输出每层 bbox 与残差覆盖提示，**底板不能有透明洞**：躯干/后发/脸要在被遮挡区补满。）
4. 若部件来自旧整图且无法重生成，才允许 fallback：用现有切件脚本（如 `launch-deck-video/scripts/rebuild_q_parts.py`
   与 `fix_q_*.py`）并必须做单关节/极限姿势连通块验收 + 截图检查（见 `references/psd-live2d.md` 踩坑清单）。

**Gate 2**：PSD 层名/顺序符合规范；composite 与角色总图一致；静止与极限姿态无透明洞、无重影像素。

### 3 · Live2D 模型（PSD2Live）

1. 检查 `PSD2Live` 可用（`which PSD2Live || bash scripts/setup_psd2live.sh`；上游
   `github.com/tsunehimatoi/psd2live` release 3.15.0，持久目录 `~/.local/share/psd2live-3.15.0/`；
   不要放 `/tmp`，此前就丢过一次）。不可用且装不上则如实说明并给手工 Cubism 路线。
2. headless 绑定与导出：

```bash
PSD2Live --input exports/layered.psd --output exports/v1-rig --atlas 2048 --mesh-spacing 32
PSD2Live export exports/layered.psd --target moc3 --output exports/live2d --name <slug>
PSD2Live export exports/layered.psd --target web  --output exports/web  --name <slug>
PSD2Live export exports/layered.psd --target gif  --output exports/preview --name <slug> --set size=512
```

   也可用 PSD2Live MCP（`PSD2Live mcp --profile core --runtime-file ~/.psd2live/mcp-runtime.json`）：
   `project_import_psd` → `modifier_stack` / `modifier_enable` → `view_check_coverage` /
   `view_render_poses` → `project_export_target`（详见 `references/psd-live2d.md`）。
3. 保守 preset（实战默认）：`headStrength/bodyStrength=0.55`、`frontHair/backHair=OFF`、`eyeJelly=false`、
   `featureDisplacement=false`；先保“能干净动”，再逐项开效果。
4. 用 `scripts/qa_pack.py --live2d <model3.json>` + `skills/software/live2d-agent/scripts/live2d_cli.py validate`
   检查引用/贴图/表情/动作，再开无头浏览器预览截图逐表情、逐动作姿态验收。
5. 导出物归档 `exports/live2d/`（`.moc3/.model3.json/.physics3.json/exp3/motion/textures`）与 `exports/web/`
   （`p2l.js/p2l_runtime.wasm/<slug>.p2lrt/player.html`）；手机接入沿用 App `assets/characters/` 离线 WebView 多角色方案（`models/<slug>.p2lrt` + `player.html?model=<slug>`）。

**Gate 3**：模型文件引用全存在；`model3.json` 校验通过；7 表情 + 动作/口型预览截图无撕裂/无露底；
包体积记录（Web p2lrt 通常 10–20MB，标准模型包 3–5MB）。

### 4 · 表情差分与表情包/贴纸

1. 表情差分来源二选一：
   - 已有分层眼睛/嘴部件：只替换/变形 `eyewhite/irides/eyelash/mouth/眉毛` 层，保持同一脸型与光向；
   - 逐表情生成：同一 `image2image` 基准脸 + 只改表情的 prompt（严格锁定发型/服装/角度，别让 AI 改脸型）。
2. 建议最小表情集：`default/smile/happy/wink/shy/thinking/surprised/sleepy/pout/sad`（按角色需要增减）。
   每个表情输出 RGBA 透明底 1024 或 512，命名 `expressions/<id>.png`，登记到 `character.json.expressions`。
3. 一键打包 512/128 WebP + 拼版 + manifest：

```bash
python3 scripts/make_emoji_pack.py <slug-dir> --out exports/emoji-pack --sizes 512,128
python3 scripts/qa_pack.py --emoji exports/emoji-pack
```

4. 验收：`exports/emoji-pack/contact-sheet.png` 人眼看表情是否可区分、128px 是否可读、有无脏边；
   manifest 记录每状态文件与尺寸。

**Gate 4**：表情矩阵完整、透明边干净、128px 可读、manifest/拼版通过 QA。

### 5 · Q 版 2D 骨架木偶包（可选）

当需要全身多动作（挥手/小跳/跳舞/打瞌睡）且 Live2D 半身不够时：

1. 部件清单（推荐）：`hair`、`hair_front`、`torso`、`arm_l`、`arm_r`、`hand_l`、`hand_r`、`leg_l`、`leg_r`、
   `face_default` + 眼/嘴表情层。每个部件同样要求遮挡处补全、背后 underlay 完整。
2. 参考 `skills/business/niji-studio/launch-deck-video/packs/presenter-niji-q/` 的 `avatar-q.json`
   结构（`cell/pivots/parts/face/eyes` + `avatar-q.js` 运行时与 `preview.html`）和
   `references/expression-packs.md` 的 z-order/underlay 规则。
3. 自检：静帧与原图 composite 一致；每关节 ±极限角度逐帧渲染，人物前景连通域只允许 1 个（特效除外）；
   右上臂/手等会动部件在背景层（torso/hair）不得有重复 footprint；暴露边缘要有底层渐变/描边。
4. 输出 `exports/q-puppet/`，预览页必须默认可看且改完同步到用户实际打开的预览目录（防止 `/tmp` 旧副本）。

**Gate 5**：静帧/动作截图验证通过；无重影、无洞、无孤立碎片；预览页加载最新版本。

### 6 · Blender 3D 纸片人原型（可选）

需要更强肢体三维感或做 GLB 时：

```bash
blender --background --python scripts/blender_paper_puppet.py -- \
  --meta <slug-dir>/exports/paper/parts.json --out <slug-dir>/exports/paper/character.glb
```

- `parts.json` 描述 canvas、pivots、部件 bbox/parent/depth；脚本生成 Empty 节点层级 + 贴图平面片 →
  导出 GLB，再用 three.js / 任意 glTF 查看器加载。
- 已知边界：大角度抬臂会露纸片厚度/切边；上臂/前臂、大腿/小腿要拆关节；只适合作为原型或 Q 版纸片人。
- 细节、许可和 Windows/WSL 下 Blender 路径见 `references/blender-paper3d.md`。

### 7 · 交付与留档

- [ ] `qa/` 有 composite、parts-sheet、PSD 预览、Live2D 表情/动作截图、emoji 拼版。
- [ ] `character.json` 与 `prompts/log.jsonl` 完整（每次生图可回查）。
- [ ] `qa_pack.py` 所有模式与 `live2d_cli.py validate` 通过（如产出对应包）。
- [ ] 体积/帧率/透明渲染记录；对外发布遵守 AIGC 声明与许可；成片/发布包先给用户预览确认。
- [ ] 把新踩的坑写入本 skill `experience.md`；若改 skill 立即 git commit + push。

## 参考文档（按需加载）

- `references/part-generation.md`：逐部件清单、各部件 prompt 模板、遮挡补全规则、失败重生成判断。
- `references/psd-live2d.md`：PSD 图层规范、PSD2Live CLI/MCP 绑定与 preset、常见裂纹/眼睛/头发问题修复。
- `references/expression-packs.md`：表情差分、emoji/贴纸包规格、Q 木偶配置与绘制顺序、验收脚本。
- `references/blender-paper3d.md`：Blender headless 纸片人脚本参数、节点层级、GLB 导出与限制。
- `references/tools-and-licensing.md`：Figma/Dreamina/ARK 生图命令与记录、PSD2Live/Blender 许可与素材合规。

## 快速命令卡

```bash
S=skills/software/character-studio
python3 $S/scripts/new_character.py --out /tmp/my-char --name "霓霓Niji" --slug niji --template both
# STEP 1：用 prompts/prototype-prompt.md 生成并让用户确认 prompts/reference-design.png，再往下走
python3 $S/scripts/chroma_key.py raw.png parts/front_hair.png --key "#00ff00" --soft-matte --despill
python3 $S/scripts/check_parts.py /tmp/my-char --composite --sheet
python3 $S/scripts/build_psd.py /tmp/my-char --out /tmp/my-char/exports/layered.psd
python3 $S/scripts/make_emoji_pack.py /tmp/my-char --out /tmp/my-char/exports/emoji-pack
python3 $S/scripts/qa_pack.py --emoji /tmp/my-char/exports/emoji-pack
python3 $S/scripts/qa_pack.py --live2d /tmp/my-char/exports/live2d/<slug>.model3.json
bash $S/scripts/setup_psd2live.sh   # 检查/恢复 PSD2Live 3.15.0；缺失时下载到 ~/.local/share
python3 $S/scripts/self_check.py
```
