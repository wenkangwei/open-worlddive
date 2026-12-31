---
title: 陪伴角色 Live2D 模型（霓霓 + 小柚/小葵/澪/零，PSD → Cubism .moc3 + Web 运行时）
type: asset
status: active
domain: persona
tags: [persona, assets, character, live2d]
updated: 2026-12-28
source: knowledge/persona/assets/character/live2d/README.md
---

# 陪伴角色 Live2D 模型（霓霓 + 小柚/小葵/澪/零）

2026-12-19 完成：从 H1 扁平立绘自动拆层 → PSD2Live 3.15.0 自动绑定 → 真实 `.moc3` /
`.model3.json` / 7 表情 / 5 动作 / 物理，并接入手机端交互模式（离线 WebView + WebAssembly 运行时）。

## 目录

| 路径 | 内容 |
|---|---|
| `niji/` | 标准 Cubism 5 模型包：`niji.moc3`、`niji.model3.json`、`niji.physics3.json`、`niji.cdi3.json`、`niji.can3`、`niji.2048/texture_00..05.png`、5 个 motion、7 个 exp3 |
| `scripts/make_niji_psd.py` | H1 → 12 层 PSD 生成脚本（numpy / opencv / Pillow / psd_tools / scipy） |
| `yuzu/` `aoi/` `mio/` `rei/` | 四位角色的标准 Cubism 5 模型包（`yuzu/aoi` 原创 1.7–2.1MB；`mio` 2026-12-28 全身版即梦逐部件，约 4.9MB；`rei` 2026-12-28 v2 即梦全身原型，约 17MB：各含 `.moc3/.model3.json` + 贴图 + 7 表情 + 5 动作 + 物理 + `preview.png`） |
| `scripts/make_cast_art.py` | 四位新角色的项目原创代码生成美术：SVG 逐层绘制 → 12 层透明 PNG → 分层 PSD（Playwright + psd_tools） |
| `scripts/make_rei_ai_psd.py` | 零 v2：即梦全身原型 `prototype-rei-jimeng-01.png`（1440×2560 白底）→ 15 层 PSD（背景/发丝/眼层/嘴/领口补底/裙/腿鞋/顶发卡全自动拆层） |
| `scripts/make_mio_fullbody_psd.py` | 澪全身版：即梦逐部件六件（`parts_v2`）+ 新生成下半身 `07_lower_body_raw.png`（绿底裙摆+双腿+高跟鞋）→ 720×2700 画布 14 层 PSD（腿/裙/上装/脸/眼层×2/嘴/眼镜/发） |
| `scripts/make_cast_fallbacks.py` | 从真实 `p2lrt` 渲染静态兜底图（`<id>_live2d/face/bubble_*.png` → App `drawable-nodpi`）；支持 `--ids`，全身模型（rei）按头肩区域单独裁 face/bubble |
| `apps/companion/pocketmcp/app/src/main/assets/characters/` | App 离线多角色播放器：共用 `player.html?model=<id>` + `p2l.js` + `p2l_runtime.wasm`，模型在 `models/<id>.p2lrt`（niji 14.2MB，yuzu/aoi/mio 各 1.1–1.5MB，rei 16.8MB） |
| `.agent/data/media/models/niji_live2d/`（本地，不入 git） | 源 PSD（44MB）、Cubism 工程 `niji.cmo3`（28MB）、分层对照图 |

源图：`.agent/data/media/concepts/2026-12-13/niji-h1.png`（1024×1536 RGBA）。
生成器默认读这个路径，可用 `python3 make_niji_psd.py <输出目录>` 重建 PSD。

## 分层（由下到上，共 12 层，v8）

`topwear` → `neck` → `face` → `eyewhite-r` → `irides-r` → `eyelash-r` → `eyewhite-l` → `irides-l` → `eyelash-l`
→ `mouth` → `front hair` → `headwear`

v8 补全（2026-12-19）：

- **face**：保留原画可见皮肤像素（腮红、鼻影、耳朵、脸颊阴影），眼睛/嘴/刘海/发卡遮挡处用综合脸颈肤色平滑补全；
  头部轮廓再向头发下延伸 12px
- **neck**：仅保留皮肤像素（剔除下巴/发丝深色描边），向脸后/头发下延伸隐藏垫底，颜色与脸一致
- **topwear**：兜帽/袖子/胸口在头发、脖子、下巴后面全部补全；填充源只用衣物颜色（排除皮肤/棕红描边/发色），
  避免运动时露出深色条纹
- **头发**：细颜色条件 + 颈部兜帽区域多边形限制（保留亮发丝、剔除紫色兜帽布料），发卡下补发；
  自动绑定输入暂保持单层 `front hair`（试过拆 side hair-l/r + back hair，PSD2Live 自动绑定会在
  side hair root / 遮罩处产生横向接缝和矩形撕裂，因此不拆；手工拆分建议在 Cubism Editor 里做）
- **眼睛**：新增完整 `eyewhite-l/r`（可见眼白 + 虹膜下方隐藏眼白）、完整椭圆 `irides-l/r`、`eyelash-l/r`；
  PSD2Live 的 `eye_structure` 不再是空数组，`eye/fitted` 的 `eye.smile/wide/emotion/gaze-lid` 等模块
  全部启用，并新增 `sleepy` 表情（共 7 个表情：smile/sad/angry/surprised/shy/sleepy/gloom）
- **mouth**：完整张嘴口腔底 + PSD2Live 自动生成闭嘴线；`headwear` 下已有头发垫底
- **v9 追加修复**（2026-12-19）：
  - 脸层保留原画下巴轮廓线/鼻影/腮红/耳朵原像素，只对眼/嘴/刘海遮挡区做肤色填充；
    脸层向下与脖子重叠 10px，并在头发下补头部/双耳皮肤垫底（含被头发遮住的左耳），修运动时下巴/耳际露底
  - 恢复双手：原画左右下角的两只手被 `warm_any` 衣物填充逻辑误排除，v9 将手掌原像素恢复到 topwear 层
  - 预览页 `preview.html`（本目录，依赖的 `p2l.js`/`p2l_runtime.wasm`/`p2lrt` 运行时未随公开仓分发）；播放器视图缩到 0.96 不再裁掉底部手掌

PSD2Live 编辑器要点（headless MCP：`PSD2Live mcp`，343 工具）：

- `project_import_psd` 用 `modifiers: "empty"` 可导出无自动动作/表情但最干净的静态骨架；
  默认 recommended 修饰器栈（30+ 修改器：eye/fitted、mouth/fitted、face/fitted、hair chains、motion、
  physics 等）才能生成 5 段动作 + 7 表情
- `modifier_stack` / `modifier_enable` 可关单个修改器；`view_check_coverage` / `view_render_poses`
  可在编辑器内验证极值姿态；`project_export_target` 直接导出 moc3 / web / gif 等
- 自动绑定生成的 `ArtMeshMouth neutral pose` 偏差警告仍在（闭嘴线拟合导致，属正常）

## 重建命令（PSD2Live 3.15.0 完整 Linux 包）

```bash
# 1) 生成分层 PSD（在 /tmp/live2d_mcp_lab/venv_auto 等装有 psd_tools 的环境）
python3 scripts/make_niji_psd.py /tmp/niji_psd
cp /tmp/niji_psd/niji_h1_layered.psd /tmp/niji_psd/niji.psd

# 2) 自动绑定导出 Cubism 模型（输出 niji.moc3/.model3.json/... + niji.cmo3）
PSD2Live --input /tmp/niji_psd/niji.psd --output /tmp/niji_rig --atlas 2048 --mesh-spacing 32

# 3) 导出 Web 运行时（p2lrt + wasm + js）
PSD2Live export /tmp/niji_psd/niji.psd --target web --output /tmp/niji_web --name niji
# 将 p2l.js / p2l_runtime.wasm / player.html 放入 App assets/characters/，模型放 assets/characters/models/<id>.p2lrt
```

已知警告：`Generated Model: ArtMeshMouth neutral pose has notable deviation from PSD`（嘴部开合变形导致，
属预期）；`Duplicate layer names detected: irides, eyelash`（左右同名的稳定 ID 区分，无影响）。

## 四个陪伴角色模型（2026-12-27）

许可核查结论（候选开源模型全部不适用，详见 `skills/software/persona-engine/references/model-licenses.md`）后，
新角色改为项目原创代码生成美术，不引入任何第三方美术素材：

| id | 角色 | 发色/瞳色/服装 | 造型要点 |
|---|---|---|---|
| `yuzu` | 小柚 · 治愈系 | 奶金发 `#f2d7b6` / 绿瞳 `#9bbf8a` / 米白开衫 `#fff6e5` + 黄蝴蝶结 `#ffd166` | 长柔发 + 侧马尾、圆润刘海、柔和眉 |
| `aoi` | 小葵 · 元气系 | 橙发 `#ffb066` / 橙瞳 `#ff8c42` / 橙红卫衣 `#ff7a59` + 向日葵黄 `#ffd23f` | 短波波头 + 高侧马尾 + 呆毛、向日葵发卡 |
| `mio` | 澪 · 御姐系 | 黑紫发 `#2b2530` / 紫瞳 `#6f4a8e` / 酒红西装 `#7a2438` + 绯红蝴蝶结 `#8e2f45` | 长直发中分、半睁眼、金胸针 |
| `rei` | 零 · 脸瘫系 | 银灰发 `#dfe3ea` / 灰蓝瞳 `#9fb4c7` / 深蓝灰高领 `#3a3f4b` + 蓝灰发夹 `#8fa3bf` | 齐刘海短波波头、平眉半睁眼、猫猫徽章 |

重建命令（单角色约 10 秒绑定 + 2 秒导出）：

```bash
python3 scripts/make_cast_art.py --out .agent/data/media/characters/cast          # 生成 12 层 PSD
PSD2Live --input .agent/data/media/characters/cast/yuzu/yuzu.psd --atlas 1024 --mesh-spacing 32 --output /tmp/cast_rig/yuzu
PSD2Live export .agent/data/media/characters/cast/yuzu/yuzu.psd --target web --output /tmp/cast_web/yuzu --name yuzu
cp /tmp/cast_rig/yuzu/yuzu.{moc3,model3.json,physics3.json,cdi3.json,can3} /tmp/cast_rig/yuzu/yuzu.*.exp3.json /tmp/cast_rig/yuzu/yuzu.*.motion3.json knowledge/persona/assets/character/live2d/yuzu/
cp -r /tmp/cast_rig/yuzu/yuzu.2048 knowledge/persona/assets/character/live2d/yuzu/
cp /tmp/cast_web/yuzu/yuzu.p2lrt apps/companion/pocketmcp/app/src/main/assets/characters/models/
python3 scripts/make_cast_fallbacks.py                                            # 重新生成 App 静态兜底图
```

四位角色的模型与 niji 一样导出 7 表情（smile/sad/angry/surprised/shy/sleepy/gloom）和 5 动作
（Idle/Blink/Nod/Shake/Talk），共用同一个 `player.html`（`?model=<id>`）。headless Chromium 已验证 5 个模型
全部 ready、无报错、7 种情绪切换与口型正常；APK 已重新打包并校验 `assets/characters/models/*.p2lrt` 入包。

### 零 v2（2026-12-28，即梦全身原型 → 自动拆层 → PSD2Live 全身 Live2D）

- 原型：`.agent/data/media/characters/cast_ai/rei/prompts/reference-design.png`（即梦全身 1440×2560 白底，去右下角水印）；
  生成器 `scripts/make_rei_ai_psd.py`，产物 `.agent/data/media/characters/cast_ai/rei/exports/`。
- 分层（底→顶，共 15 层）：`leg-l` / `leg-r`（腿+靴）→ `bottomwear`（百褶裙）→ `topwear`（外套+衬衫+双手，发下用平滑衣料补底）
  → `neck` → `face`（完整皮肤+垫底+脸线）→ `eyewhite-r/l` → `irides-r/l` → `eyelash-r/l` → `mouth` → `front hair`（单层全部发片）
  → `headwear`（两枚蓝发卡）。
- 模型：PSD2Live 3.15.0 自动绑定（head/body strength 0.55）→ `rei.moc3/.model3.json/.cdi3.json/.can3/.physics3.json`、
  `rei.4096/texture_00..07.png`、7 表情（smile/sad/angry/surprised/shy/sleepy/gloom）+ 5 动作（Idle/Blink/Nod/Shake/Talk）；
  Web 运行时 `rei.p2lrt` 16.8MB，已换入 App `assets/characters/models/rei.p2lrt`，静态兜底 `rei_live2d/face/bubble_*.png` 已重新渲染
  （headless Chromium 8 情绪 + 5 动作 ready、无报错，7 表情像素差分全部可见；`verify_cast_player.py --ids rei` OK）。
- 全身体型：渲染铺满 9:16 视口；face/bubble 兜底按头肩单独裁切（`make_cast_fallbacks.py` 的 `FACE_BOX["rei"]`）。
- APK beta.65 已重新打包并由更新服务提供下载（notes 标注零 v2 全身模型）。

### 澪 全身版（2026-12-28，即梦逐部件 + 补生成下半身 → 全身 Live2D）

- 复用已有即梦逐部件 6 张 raw（前发/上衣/脸/眼睛/嘴/眼镜，已对齐为 `parts_v2/`），并用浏览器即梦补生成下半身部件
  `parts/raw/07_lower_body_raw.png`（酒红针织裙下摆+双腿+酒红高跟鞋，纯绿底 1440×2560）。
- 拼装 `make_mio_fullbody_psd.py`：下半身按裙摆宽度比 904/783 放大 1.155 拼到上装底部（接缝 y≈2400/5400 处上装非手部区域 160px 渐隐交叉融合，
  双腿+鞋拆 `leg-l/leg-r`、裙摆 `bottomwear`）；上装保留双手；脸/眼/嘴/眼镜/前发沿用逐部件对齐层；前发清理绿幕抠图残留的
  身体轮廓黑边弧线。画布 1440×5400 拼好后 0.5 下采样为 720×2700 PSD。
- 导出：PSD2Live 3.15.0（head/body strength 0.55）→ `mio.moc3`（`mio.4096` 3 页贴图 + 7 表情 + 5 动作 + 物理）与
  `mio.p2lrt` 4.2MB；App `models/mio.p2lrt` 与 `mio_live2d/face/bubble_*.png` 静态兜底已更新（`FACE_BOX["mio"]` 头肩裁切）；
  headless Chromium 8 情绪/口型/4 方向转头 QA 通过，`verify_cast_player.py --ids mio` OK；APK beta.66 重新打包并核对入包 md5。
- 经验见 `skills/software/character-studio/experience.md` 2026-12-28 条目。

### 零 v2 头颈分离修复（2026-12-28 晚，App beta.67）

- 现象（饲主反馈）：零在待机摆动/转头时像头颈分离、头要掉下来。定位：①旧 `neck` 层被自动绑定到躯干（转头时位移 0，脸移动 35px），脖子与下巴错位；②前发下缘细发梢在 `frontHair` 物理/链式摆动下被拉成横向细条；③发梢与领口之间露底，转头时出现透明缝隙。
- 修复（`make_rei_ai_psd.py`）：`neck` 合并进 `face` 层（头+颈作为一个整体随头动）；`topwear` 在头底/颈/领口区域用领口藏青色平滑补底并闭运算封缝（盖住发梢与领口间的透空）；保留原画自然发梢形状不做平切。
- 绑定：改用 PSD2Live MCP 自定义预设 `frontHair=OFF`（关闭前发物理/链式摆动）并 `headStrength=0.55 / bodyStrength=0.55`（转头位移约减半，眼型畸变收敛）；导出 `rei.p2lrt` 16.2MB 与 `rei.moc3` 包（`rei.4096` 9 张贴图、7 表情、5 动作、物理；不再生成 `.can3`）。
- 运行时：`p2l.js` 增加 `clipNames`（`p2l_clip_name`）并在 `play()` 中按名兜底查找，`player.html` 的 `info().clips` 返回可读动作名（兼容 MCP 导出的 `modifier:...` 动作 id）。
- 验证：headless Chromium 全 32 帧待机循环无发丝横条/无透明缝，4 方向转头与 8 情绪正常，`verify_cast_player.py` 五角色全 OK；APK beta.67 重打包并核对入包 `rei.p2lrt` md5 一致，update_server 已重启。

## 手机端接入（2026-12-19；2026-12-27 多角色化）

- `InteractiveCharacterView.kt` 为 `FrameLayout` 包一个透明 `WebView`：`WebViewClient.shouldInterceptRequest`
  拦截 `https://niji.local/*` 从 `assets/characters/` 读文件（离线、无网络），加载 `player.html?model=<id>`；
  `setCharacter(id)` 切换模型并重载页面。
- `player.html` 透明背景 WebGL 渲染；暴露 `window.NijiPlayer`：`setMood(state)`、`setSpeaking(bool)`、
  `lipSync(level)`、`lookAt(x,y)`、`hitTest`；点击命中角色（`HitAreaHead/Body`）经
  `NijiHost.onCharacterTap` 回调 Kotlin `onCharacterTap`。
- 表情映射：`default`→无+Idle、`happy`/`wink`→smile（wink 加 Nod）、`thinking`→shy+斜视、
  `surprised`→surprised、`sleepy`→半闭眼+停眨眼、`pout`→angry+Shake、`sad`→sad、`gloomy`→gloom。
- 角色切换：交互模式顶部「角色：<名字> ⇄」标签 + 模式菜单（↑）「切换角色」；切换后更新模型、气泡/头像图标，
  并通过 `NijiBridge` 的 `character` 字段让后端按对应 `packs/<id>` 人格渲染（独立会话）。
- `BubbleOverlayService.speak()` 在 MediaPlayer 开始播放时 `setSpeaking(true)`，结束/出错/超时设 false，
  驱动口型开合动画；悬浮窗参数加 `FLAG_HARDWARE_ACCELERATED` 保证 WebView/WebGL 在 overlay 中可渲染。

## 已知限制 / 下一步

- **2026-12-28 零 v2 为全身单图拆层**：头肩/发丝/外套/腿靴来自同一张立绘拆层（非逐部件生成），物理转头时发梢偶有滞后/细边，
  后续如需精修可导入 `.cmo3` 在 Cubism Editor 调整网格权重；背面不可见区域未绘制。
- **2026-12-28 澪 v2 旧半身版已替换**：此前半身逐部件版（beta.63）因风格割裂被打回（beta.64），
  现按饲主要求重建为全身版（即梦六件逐部件 + 补生成下半身，beta.66）；下半身与上装接缝为渐变融合，极端扭腰时可能轻微可见。

- 自动绑定只生成基础变形；发丝在 Idle 大幅摆头时会有少量细碎漂浮（单层 front hair 被自动分段绑定），
  可在 Cubism Editor 里用 `.cmo3` 精修网格/物理或拆分前后发。
- 运行时 p2lrt 约 14.2MB（v9 模型导出，已换入 App assets 并重打 APK；headless Chromium 加载 player.html
  验证 7 表情/9 情绪与透明渲染正常，实机安装回归待做）；标准模型包仅 3.6MB，可在支持 Cubism 5 的运行时加载。
- Web 运行时来自 PSD2Live 3.15.0 导出包（`p2l.js` 文件头 MIT；PSD2Live 套件 GPL-3.0）。
- Figma 设计板（内部设计稿，未公开）中 7 个手绘 Q 版表情矢量
  已废弃，待 Starter MCP 额度恢复后清理；以本目录的真实模型为准。

## 项目案例（STAR）

- 管线背景、方案取舍（Live2D 自动绑定 vs 手工 Cubism vs Blender 3D）、踩坑与后续：
  `knowledge/kb/cases/live2d-blender-character.md`（P1-1 复盘固化终环节 / 难点案例库）。
