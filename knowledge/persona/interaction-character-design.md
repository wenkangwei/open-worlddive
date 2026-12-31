---
title: 交互模式角色设计稿（Figma）· 2026-12-19
type: design
status: active
domain: persona
tags: [persona, character, live2d, figma, design]
updated: 2026-12-19
source: knowledge/persona/interaction-character-design.md
---

# 交互模式角色设计稿（Figma）· 2026-12-19

> Figma 新文件：（内部设计稿）
> 名称：`Niji 交互角色 · 分层设定与动作设计`
> 来源参考：概念评估文件 （内部设计稿） 与本地转存
> `knowledge/persona/assets/character/niji_char_{idle,wave,think}.webp`（H1/H2/H3 正常比例半身）

## 画板结构（同一页面纵向排列，每块 1440 宽）

1. **Sec01 · Character Sheet（1440×2280）**
   - 主视觉：H1 正面半身（渐变边框），标题「霓霓 NIJI · 正常比例交互角色 · 设定与动作基准」
   - COLOR DNA：Milk White / Iris Pink / Sky Cyan / Hoodie Navy / Amber Eye / Circuit Blue / Deep Space
   - DESIGN DNA：奶白长发 + 虹彩发尾 / 琥珀瞳 + 像素高光 / 方形电路发卡 / 连帽卫衣 + 播放键徽章 + 工牌
   - POSE SHEET：H1 待机 / H2 挥手 / H3 思考 三姿态基准 + 动作参数
   - DESIGN PRINCIPLES：色彩 / 轮廓 / 表达 / 交互 四原则
2. **Sec02 · Layer Rig（1440×1840）**
   - 左：H1 分层参照；右：Z-ORDER STACK 10 个模型层 + FX 运行时层（后发/身体/双臂/脸颈/眼组/眉口/前发/发卡/徽章工牌/FX）
   - 底部：EXPORT SPEC（PNG-32 @2x、透明底、`niji_<layer>_<variant>.png`、anchor.json pivot [0.5,0.96]）、MOTION API、EXPRESSION SET
3. **Sec03 · Motion & Expressions（1440×1900）**
   - MOTION STORYBOARD：IDLE（3.6s loop）/ WAVE（2.4s hold）/ THINK（ongoing）参数与时间轴
   - EXPRESSION MATRIX：default / happy / wink / thinking / surprised / sleepy / pout 七表情矢量脸谱 + 说明
   - STATE MACHINE：IDLE → TAP/TALK → SPEAK → IDLE/SLEEPY
   - RUNTIME MAPPING（InteractiveCharacterView 当前映射）、INTERACTION RULES、ROADMAP（分层导出 → Cubism → Agent 参数 API）

## 待办 / 已知问题

- Starter 套餐 Figma MCP 工具调用达到上限（2026-12-19 00:2x），**Sec02 底部三张规范卡片与第 10 层/FX 行有重叠**，参数文字已太长压到 MODEL 标签——需额度恢复后用 `use_figma` 把 `Spec / *` 下移 192px，并把 Param 文本改短（映射表见本次会话脚本素材）。
- ✅ 2026-12-19 已落地真实模型（替代设计板方案）：H1 自动拆 10 层 PSD → PSD2Live 绑定 →
  `knowledge/persona/assets/character/live2d/niji/`（`.moc3`/`.model3.json`/6 表情/5 动作/物理）+
  手机 App 离线 WebView 运行时（`apps/companion/pocketmcp/app/src/main/assets/characters/`），
  交互模式已切换到真实 Live2D；详见 `knowledge/persona/assets/character/live2d/README.md`。
- Figma 文件里手绘 Q 版表情矢量已废弃，待额度恢复清理。
- 本次未使用 Figma AI 生成图像（仅上传现有 H1/H2/H3 资产，无 credits 消耗）。
