---
title: Niji 正常比例交互角色资产（交互模式）
type: asset
status: active
domain: persona
tags: [persona, assets, character, figma]
updated: 2026-12-19
source: knowledge/persona/concept-eval-2026-12-13.md
---

# Niji 正常比例交互角色资产（交互模式）

来源：2026-12-13 角色概念评估（`knowledge/persona/concept-eval-2026-12-13.md`，设计稿未公开）中的正常比例半身 H1/H2/H3，
由 `.agent/data/media/concepts/2026-12-13/` 转存为正式资产（裁透明边 + 缩至 ≤768×1152 WebP）。

| 文件 | 原作 | 用途 |
|---|---|---|
| `niji_char_idle.webp` | H1 正面半身 | 待机 / 默认 / 困倦 / 惊讶 / 鼓脸 |
| `niji_char_wave.webp` | H2 挥手半身 | 开心 / 打招呼 / wink 互动 |
| `niji_char_think.webp` | H3 托腮半身 | 思考 / agent 执行中 |

App 端同款资源：`apps/companion/pocketmcp/app/src/main/res/drawable-nodpi/niji_char_*.webp`，
（2026-12-19 已升级）`InteractiveCharacterView` 改为真实 Live2D 模型的离线 WebView 运行时，
资产与细节见 `live2d/README.md`；原 H1/H2/H3 WebP 保留作为低配兜底/头像/立绘素材。

## Figma 交互角色设计稿（2026-12-19）

- 文件：（内部设计稿）
- 内容：角色设定板（色彩/外形 DNA/三姿态）· 分层拆解 Layer Rig（10 模型层 + FX 层、导出规范/参数映射）· 动作与表情（动作分镜、7 表情矩阵、交互状态机、Runtime 映射）
- 文字版说明见 `knowledge/persona/interaction-character-design.md`
