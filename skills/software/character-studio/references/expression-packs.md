# 表情差分、表情包与 Q 版木偶包

## 1. 表情差分（Live2D / 立绘 / 头像共用）

### 最小表情集

| id | 名称 | 典型用途 |
|---|---|---|
| `default` | 默认/待机 | 待机、普通对话 |
| `smile` | 微笑 | 友好、讲解 |
| `happy` | 开心/大笑 | 兴奋、庆祝 |
| `wink` | 眨眼 | 打招呼、俏皮 |
| `shy` | 害羞 | 被夸、亲密互动 |
| `thinking` | 思考 | 讲解、工具调用中 |
| `surprised` | 惊讶 | 通知、转折 |
| `sleepy` | 困困 | 久置、打瞌睡 |
| `pout` | 鼓脸/生气 | 吐槽、被打扰 |
| `sad` | 委屈/低落 | 翻车、安慰 |

可按角色人设扩展（`laugh/angry/cry/gloomy/panic/determined/love/speechless` 等）。

### 生成方式

1. **优先从分层件合成**：已有 `eyewhite/irides/eyelash/mouth/眉毛` 层时，替换/缩放/位移这些层得到表情，
   脸型、发型、服装、光照 100% 一致；这也是 Live2D 表情（exp3）的稳定来源。
2. **图生图补表情**：用同一张 `face_default` 或半身基准图 + `image2image`，prompt 只描述表情变化并锁定：
   `保持原图脸型、五官位置、发型、服装、角度、光照、线稿与背景完全不变，只把表情改为 {表情}`；
   生成后与默认脸叠合检查眼睛/嘴巴是否漂移，漂移就淘汰重生成。
3. 每个表情输出透明底 PNG，建议 1024×1024（裁到统一画布/统一头部构图），命名 `expressions/<id>.png`，
   登记到 `character.json.expressions`（`id/label/file`）。

### 验收

- 表情矩阵拼版人审：每个表情情绪可区分、没有崩坏（多瞳、嘴歪、五官漂移）；
- 128px 缩略图仍能读出发型/配饰/表情；
- 透明边无灰边/绿边/白底。

## 2. 表情包 / 贴纸包

```bash
python3 scripts/make_emoji_pack.py <slug-dir> --out <slug-dir>/exports/emoji-pack --sizes 512,128
python3 scripts/qa_pack.py --emoji <slug-dir>/exports/emoji-pack
```

产物：

```
emoji-pack/
├── manifest.json        # style/canvas/states/sizes/webp/note；每状态对应 512 与 128 路径
├── contact-sheet.png    # 所有状态拼版（QA 用）
├── 512/<slug>-<state>.png（或按 --format 输出 webp）
├── 128/<slug>-<state>.png
└── webp/                # 若 --webp，额外输出 512/128 WebP
```

命名约定：`<slug>-<state>`，例如 `niji-happy`。平台需要 WebP 时加 `--webp`；圆角/徽章边框可在
`make_emoji_pack.py` 外部预处理后再打包（保持透明底）。

验收要点：

- `manifest.json.states` 与文件一一对应，512/128 尺寸精确；
- `contact-sheet.png` 人审通过；
- 若用于微信/B站贴纸，按平台规格再检查文件大小、数量上限与 AIGC/版权要求。

## 3. Q 版 2D 骨架木偶包

适用于需要全身动作（挥手/跑跳/跳舞/打瞌睡）的 Q 版主持人/桌宠。参考实现：
`skills/business/niji-studio/launch-deck-video/packs/presenter-niji-q/`
（`avatar-q.json`、`avatar-q.js`、`preview.html`、`parts/`）。

### 配置结构（avatar-q.json 思路）

```json
{
  "version": 1,
  "character": "角色名 (Q)",
  "source": "parts-first character-studio",
  "cell": { "w": 1024, "h": 1024 },
  "pivots": {
    "root": [512, 1018], "hips": [512, 745], "head": [520, 495],
    "arm_l": [385, 505], "arm_r": [625, 525], "hand_l": [292, 485], "hand_r": [742, 752],
    "leg_l": [440, 760], "leg_r": [565, 765]
  },
  "parts": {
    "torso": { "file": "parts/torso.png", "x": 306, "y": 445 },
    "hair": { "file": "parts/hair.png", "x": 100, "y": 12 },
    "hair_front": { "file": "parts/hair_front.png", "x": 599, "y": 478 }
  },
  "eyes": { "default": "parts/eyes_default.png", "happy": "parts/eyes_happy.png" },
  "face": { "x": 0, "y": 0, "mouth": [207, 257], "mouthTilt": -0.29 }
}
```

### 绘制顺序（底 → 顶）

```
leg_l → leg_r → body 组：
  torso → eyes/mouth/blush → hair(后发)
  → arm_l → hand_l
  → arm_r → hair_front(挡在右袖前)
  → hand_r
→ FX（爱心/星星/zzz/汗滴等，随 root）
```

### 防重影/防露洞硬规则

1. **每个会动的部件在底图层不得有重复 footprint**：如 torso 里不能烤进整条手臂/手；检查办法：
   对每对 (底层, 会动部件) 做像素 mask 交集与颜色相似度统计，交集应为 0（或仅允许被完全覆盖的接缝）。
2. **底层要有平滑 underlay**：会动部件转开后露出的区域应由后发/躯干补满；补丁不能用最近邻/镜像产生
   明显条纹/补丁色差，推荐“用周边真实发尾内部像素拟合平滑渐变 + 边界羽化 + 关闭细小透明缝”，
   或直接在部件生成阶段画完整底层。
3. **描边归属正确**：袖口/鞋/袜/下摆的描边和花纹画在对应部件层；不要让 A 部件的描边混进 B 部件。
4. **悬垂物随层**：前发束画在手臂之上但随头（hair_front），后发随头，配饰随头。

### 自动验收（写入 qa/）

- 静止渲染与 `qa/composite.png` 一致（canonical pack 坐标一致时像素差趋近 0）；
- 每个关节单独 ±极限角度（arm ±0.8rad、hand ±0.4、head ±0.2、leg ±0.4、body ±0.1）和所有动作抽帧，
  人物前景连通域只允许 1 个（FX 除外）；无透明破洞（静止不透明像素在姿态中不能无故变透明）；
- 成片或预览页必须自动打开最新目录给用户确认；改完同步预览服务实际目录并提升版本号/禁用 manifest 缓存，
  否则浏览器看不到新改动。

### 输出

```
exports/q-puppet/
├── avatar-q.json
├── avatar-q.js
├── preview.html
└── parts/*.webp
```
