---
title: 陪伴角色形象模型许可核查台账
type: reference
status: active
domain: persona
tags: [persona, live2d, license, cast]
updated: 2026-12-27
source: skills/software/persona-engine/references/model-licenses.md
---

# 陪伴角色形象模型许可核查台账（2026-12-27）

> 核查方式：逐个直接请求上游仓库 / 页面读取原文（GitHub API、raw 文件、BOOTH 商品页、ENRAI 官方新闻页）。
> 核查原则：**允许商用 ≠ 允许再分发模型文件**；**代码许可 ≠ 美术许可**；非标准/自定义许可、含「禁止生成式 AI 使用」条款的一律不采用。

## 结论一览

| 候选 | 来源 | 许可原文要点 | 可再分发？ | 可用于 AI 角色？ | 结论 |
|---|---|---|---|---|---|
| Gemini 娘（哈基米） | `shuangbai0702/gemini-live2d` | MODEL-USE.md：「本模型可免费商用，免授权费」；仓库无 LICENSE 文件（GitHub API `license: null`） | 未明确授权，模型文件只在 Releases 提供 | 既有 IP 形象，非本项目原创人设 | **不采用 / 不打包**（不可作为小柚·小葵·澪·零的形象；将来如作可选角色需再确认再分发条款） |
| public_live2d（Weave Cast 4 角色） | `Developerprit/public_live2d` | 搜索索引显示 MIT、代码生成美术、分层 PSD | — | — | **来源失效**：2026-12-27 直接访问仓库页与 GitHub API 均返回 404、用户仓库列表为空，当前不可获取；日后恢复可重评 |
| ENRAI 遠雷円 | booklista / enraise.net | 免费、可改変、需署名「ENRAI」；禁止「生成AIへの利用・学習」；法人商用另需许可（页面表述自相矛盾） | 未明确 | **禁止生成式 AI 利用/学习** | **不采用** |
| Unmerge 练习模型 | BOOTH `booth.pm/ja/items/9304955` | CC0 1.0：无需署名，可商用、可改変、可做 Live2D；1024×1024、23 层 PSD + 23 张透明 PNG（ZIP 约 4.1MB） | 是 | 是 | **许可合格但仅 1 个角色**；直接下载被 BOOTH 动态下载页拦截（返回 HTML）；本轮未用，留作备选素材源 |
| Live2D 官方样例（Hiyori/Mao/Mark 等） | Live2D Inc. | Free Material License / Sample Data Terms：**禁止再分发原始模型文件**；Cubism Core 为专有软件，不得随仓分发 | 否 | 否（原始模型文件） | **排除**；仓库里 Mark 仅作本地演示，Core 从官方 CDN 加载（见 live2d-agent 的 THIRD_PARTY_NOTICES） |

## 采用方案：项目原创代码生成美术

外部候选要么来源失效、要么许可与 AI 角色/再分发要求冲突，因此四位新角色的形象改为**项目自有**：

- 生成器：`knowledge/persona/assets/character/live2d/scripts/make_cast_art.py`
  - 每个角色的 12 层部件（topwear / neck / face / eyewhite-r / irides-r / eyelash-r /
    eyewhite-l / irides-l / eyelash-l / mouth / front hair / headwear）由 SVG 路径逐层绘制，
    透明底逐层截图 → `psd_tools` 合成分层 PSD → PSD2Live 3.15.0 自动绑定导出。
- 角色外观由 `packs/<id>/character.json` 的 `palette`（发色/瞳色/服装/点缀色）驱动，
  人设与配色一一对应：小柚（奶金长发+黄蝴蝶结+开衫）、小葵（橙发侧马尾+向日葵发卡+卫衣）、
  澪（黑紫长直发+酒红蝴蝶结+深红西装）、零（银灰短波波头+蓝灰发夹+深蓝灰高领）。
- 产出（可随项目一起开源，无需第三方署名）：
  - App 运行时：`apps/companion/pocketmcp/app/src/main/assets/characters/models/<id>.p2lrt`
  - 标准 Cubism 包：`knowledge/persona/assets/character/live2d/<id>/`（`.moc3` + 7 表情 + 5 动作 + 物理）
  - 静态兜底图：`apps/companion/pocketmcp/app/src/main/res/drawable-nodpi/<id>_{live2d,face,bubble}_*.png`
- 许可：项目原创（代码生成），无第三方美术素材；PSD2Live 3.15.0 导出包里的 Web 运行时
  `p2l.js` 文件头为 MIT，PSD2Live 套件本身 GPL-3.0（与现有 niji 模型说明一致）；Live2D Cubism Core 不打包。

## 维护规则

新增角色或更换模型时，必须在本台账补一行：来源 URL、许可原文关键句、是否允许再分发 / 商用 / 生成式 AI 使用、
最终结论；并在 `packs/<id>/character.json` 的 `avatar` 字段写清 `source_license` 与 `attribution`。
`scripts/self_check.py` 会检查 `avatar.status` 已就绪的角色是否填了许可且模型文件存在。
