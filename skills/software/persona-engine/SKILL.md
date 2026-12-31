---
name: persona-engine
description: 分层人格与思维模式引擎（可移植、完全自包含、零外部依赖）：核心层 + 三正交滑杆（结构化/共情/正式度）+ 场景预设与确定性路由（工作/资讯/闲聊/安慰），渲染成任意 agent 可直接注入的 system prompt；内置「霓霓Niji」人格包。当用户要求给 agent 配置/切换人格、调整说话风格（理科/文科/萌系）、复用霓霓人设，或按场景调整表达时使用。
---

# persona-engine · 分层人格与思维模式

一句话：**人格不是一段 prompt，而是「不变的核心 + 可调的维度 + 场景预设」三层结构；渲染器产出可注入任意 agent 的 system prompt。**

## 它是什么 / 不是什么

- ✅ 任意 agent（Claude Code、自研 agent）拷走本目录即可加载。
- ✅ 人格包（pack）可替换：`packs/niji/` 是霓霓Niji；另内置四个原创陪伴角色包（`yuzu` 小柚·治愈系、`aoi` 小葵·元气系、`mio` 澪·御姐系、`rei` 零·脸瘫/三无）；新增 pack 只需四个文件，角色索引见 `packs/registry.json`（含形象模型绑定）；选型见 `references/character-lineup.md`，模型许可核查台账见 `references/model-licenses.md`；`self_check.py` 同时校验注册表↔角色卡↔模型文件一致性。
- ❌ 不负责主动行为（心跳/定时发言/评论 swarm）——那是独立议题，不在本 skill 内。
- ❌ 不绑定任何平台/模型；渲染结果就是纯文本；**运行时不依赖任何外部项目**。

## 三层结构

| 层 | 文件 | 变不变 |
|---|---|---|
| 核心层（身份/价值观/思维心法） | `packs/<pack>/core.md` | 不变 |
| 维度层（三正交滑杆 0–10） | `packs/<pack>/profile.json` 的 `axes` | 可调 |
| 场景层（预设档位 + 行为要求） | `packs/<pack>/profile.json` 的 `scenes` | 按场景切 |
| 记忆层（共享事实，可插拔） | `packs/<pack>/memory.md` | 可替换/关闭 |
| 表达层（口癖/规则/示例） | `packs/<pack>/expression.md` | 随核心 |
| 内容边界（发布硬规则，可选） | `packs/<pack>/policy.md` | 不变，渲染时必带 |

**滑杆**：结构化 S（0=发散联想/文科生思维，10=结构化/理科生思维）、共情 E（0=冷静直给，10=先接情绪）、
正式度 F（0=萌系口癖，10=正经播报腔）。三轴正交；MBTI 只作预设主题包，不作底座。

**场景路由**：`router.py` 用 profile.json 里的关键词做确定性打分（情绪词优先 → 技术词 → 资讯词 →
闲聊兜底），比让模型自己猜更稳定；路由用例在 `evals/cases.jsonl`，`self_check.py` 每次回归。

**内容边界**：`policy.md` 是发布前硬规则（所有营销/对外场景不自报 AI、不发工作/私密/运营细节、只讲角色世界），
渲染时自动附加；宿主不得绕过。霓霓 pack 的边界见 `packs/niji/policy.md`。

## 用法（Python 标准库，拷走即用）

```bash
# 渲染默认场景（闲聊）的完整 system prompt
python3 scripts/render.py

# 指定场景
python3 scripts/render.py --scene work      # 工作/解题（S9 E4 F6）
python3 scripts/render.py --scene news      # 资讯播报（S7 E3 F8）
python3 scripts/render.py --scene comfort   # 安慰/复盘（S4 E10 F3）

# 自动路由（关键词确定性判场景，宿主不用自己猜）
python3 scripts/router.py --text "帮我看看这个报错，为什么多线程更慢？" --format scene
python3 scripts/router.py --text "..." --format prompt     # 直接得到该场景的 system prompt
python3 scripts/router.py --text "..." --format json       # 分类分数 + 档位 + prompt

# 临时改档（只影响本次输出）
python3 scripts/render.py --scene work --set structure=10 --set formality=8

# 只要思维模式，不带共享记忆
python3 scripts/render.py --scene work --no-memory

# 机器可读（供自研 agent 注入）
python3 scripts/render.py --scene chat --format json

# 看可用场景 / 滑杆
python3 scripts/render.py --list
```

输出 = 一段 Markdown system prompt（核心 + 表达 + 记忆 + 当前场景档位与行为要求），
直接作为 system message 或拼进现有 system prompt 末尾即生效。

## 最小接入（任何 agent）

1. `python3 scripts/render.py --scene <scene>` → 得到 prompt 文本；
2. 作为 system prompt（或拼进现有 system prompt 末尾）；
3. 需要换风格就换 `--scene` 或 `--set`，无需改宿主 agent 代码。

Claude Code 等支持 skill 的环境：读本文件 + 按需执行上面的命令，把输出当作本轮说话口径。

## 独立性（硬约束，2026-12-12）

本 skill 运行时**完全自包含**：不 import、不启动、不读写任何外部项目（此前 aipet-social
适配器已移除）。宿主想接入，读 `render.py` 的输出即可；不要在本 skill 里恢复外部依赖。

## 公开仓库自带的角色资产

- 角色知识库：`knowledge/persona/`（`persona.md` 角色卡、气泡/头像/立绘资产、设计参考）。
- 五位角色的标准 Cubism 5 Live2D 包：`knowledge/persona/assets/character/live2d/<id>/`（`.moc3` + 贴图 + 7 表情 + 5 动作 + 物理）；
  App 运行时 `p2lrt` 模型与预览页依赖的 `p2l.js/p2l_runtime.wasm` 未随公开仓分发，开箱即用的 Live2D 演示用 `skills/software/live2d-agent/` 的 Mark 角色包。
- 默认演示角色 Mark 的 Live2D 包见 `skills/software/live2d-agent/packs/mark-agent-demo/`。

## 验收

- `scripts/self_check.py`：四个场景渲染非空且含核心层；路由 8 条用例全过。
- `evidence/self-check-2026-12-12.txt`：当前自检输出。
- `evidence/archive/`：早期在外部项目沙箱里的行为质量实验，仅作历史参考，不参与运行。
