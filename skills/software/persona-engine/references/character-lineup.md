# 陪伴角色阵容与形象绑定（2026-12-27）

> 状态：人格包与 Live2D 形象均已就绪（`status: avatar_ready`）；声线克隆待做（`voice.status: pending`）。
> 模型许可核查结论与证据见 `references/model-licenses.md`。

## 1. 角色阵容（原创人设，灵感来自日本动漫常见萌属性，不借用任何既有 IP）

| id | 名字 | 原型 | 一句话 | 默认滑杆（闲聊） | 形象模型 |
|---|---|---|---|---|---|
| `yuzu` | 小柚 Yuzu | 治愈系（癒し系） | 像午后热可可一样的倾听者 | S2 E10 F2 | `models/yuzu.p2lrt`（原创：奶金长发+黄蝴蝶结+米白开衫） |
| `aoi` | 小葵 Aoi | 元气系（元気系） | 永远满格电的向日葵搭档 | S3 E8 F1 | `models/aoi.p2lrt`（原创：橙发侧马尾+向日葵发卡+橙红卫衣） |
| `mio` | 澪 Mio | 御姐系（お姉さん系） | 端着红茶的从容姐姐，毒舌但可靠 | S6 E7 F4 | `models/mio.p2lrt`（2026-12-28 全身版：即梦逐部件+补生成下半身 → 全身 Live2D，黑紫长发+细框眼镜+酒红针织裙+高跟鞋） |
| `rei` | 零 Rei | 脸瘫系（クーデレ・三無） | 面无表情的冷面吐槽机，其实很在意你 | S5 E4 F5 | `models/rei.p2lrt`（2026-12-28 v2：即梦全身原型 → Live2D 全身模型，银灰短波波头+蓝发夹+深蓝灰长外套+猫徽章+百褶裙+短靴） |
| `niji` | 霓霓 Niji | 元气见习生（现有角色） | 工作台宇宙的 AI 见习生 | S3 E9 F2 | `models/niji.p2lrt`（私有仓内 H1 概念图管线） |

每个角色目录包含：`core.md`、`expression.md`、`memory.md`、`policy.md`、`profile.json`、`character.json`。
渲染与场景路由：`python3 scripts/render.py --pack <id> --scene <scene>`；`scripts/self_check.py` 回归全部 pack 并校验角色注册表与模型绑定。

## 2. 模型许可核查（2026-12-27，详见 `references/model-licenses.md`）

- Gemini 娘：免费商用但未明确授予再分发权，且是既有 IP 形象 → 不采用、不打包。
- public_live2d（Weave Cast）：索引称 MIT，但仓库 404 已失效 → 不可获取。
- ENRAI 遠雷円：禁止「生成AIへの利用・学習」，许可非标准 → 不采用。
- Unmerge BOOTH 练习模型：CC0 1.0 合格，但仅 1 个角色且下载页拦截 → 留作备选。
- Live2D 官方样例：禁止再分发原始模型文件 → 排除。
- **最终方案**：四位新角色用项目原创的代码生成美术（`knowledge/persona/assets/character/live2d/scripts/make_cast_art.py`），
  逐层 SVG → 分层 PSD → PSD2Live 3.15.0 → Cubism `.moc3` 包 + `.p2lrt`；无第三方美术许可负担，可随项目开源。

## 3. 已实现接入

1. **模型资产**：App 共用播放器 `assets/characters/{player.html,p2l.js,p2l_runtime.wasm}` + `models/<id>.p2lrt`
   （niji 14.2MB；四位新角色各约 1.1–1.5MB）。
2. **手机端切换**：交互模式顶部「角色：<名字> ⇄」标签，或模式菜单（↑）→「切换角色」，可选 5 个角色；
   切换后重新加载对应 Live2D 模型、更新气泡/头像图标，并开启该角色的独立对话会话。
3. **后端人格**：`/v1/sessions`、`/v1/chat*` 支持 `character` 字段；`ClaudeCodeBackend` 按 `Session.character`
   渲染 `packs/<id>` 人格（缓存按 pack 分开），角色切换时清掉旧 harness 上下文；`GET /v1/characters` 返回注册表。
4. **兜底**：WebView 失败时按 `res/drawable-nodpi/<id>_live2d_<mood>.png` 静态图兜底；
   `avatar.status` 未就绪的角色回退默认角色。
