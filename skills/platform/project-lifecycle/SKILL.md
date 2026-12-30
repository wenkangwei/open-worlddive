---
name: project-lifecycle
description: 本工作台的项目治理（轻量 PMO）：把所有 agent 项目按生命周期管理——立宪、计划、执行、监控、收尾，配 Go/Kill 门禁、里程碑、风险登记、组合优先级与 WIP 上限；提供 registry 驱动的 CLI（list/show/health/report/update/gate/milestone/risk）。当用户要求立项、排期、项目周报、风险复盘、关项、看所有项目状态或做优先级取舍时使用。
---

# project-lifecycle · 项目治理（轻量 PMO）

一句话：**每个 agent 项目都必须有「目标 + 量化成功标准 + 门禁 + 证据 + 下一动作」；
组合层面按价值/紧迫度取舍，并限制并行 WIP。**

## 它管什么

- **项目登记册**：`knowledge/pm/projects.json`（本仓库所有 agent 项目的唯一清单）
- **生命周期**：`initiation → planning → execution → monitoring → closure → closed`（`on_hold` 随时可挂起）
- **阶段门禁**：G0 立宪 / G1 计划 / G2 阶段评审 / G3 验收 / G4 收尾；没过门禁不允许推进阶段
- **组合视图**：按阶段/类型/健康度汇总，WIP 超限告警
- **周报**：组合表 + 健康告警 + 风险 + 近期待办，可落盘 `knowledge/pm/reports/`

不管的事：具体怎么干活（各技能/项目自己的 SOP）；进度事实源仍是 `PROGRESS.md`，
本 skill 负责「治理层」——门禁、风险、健康、复盘，不重复记录日常进度。

## 用法（Python 标准库，拷走即用）

```bash
# 组合总览
python3 scripts/pm.py list
python3 scripts/pm.py list --stage execution

# 单项目详情（门禁/里程碑/风险/证据）
python3 scripts/pm.py show blogger-niji

# 健康检查（停滞/逾期/缺证据/高风险/门禁缺失/WIP 超限）
python3 scripts/pm.py health

# 周报（落盘到 knowledge/pm/reports/YYYY-MM-DD.md）
python3 scripts/pm.py report --out knowledge/pm/reports

# 推进阶段（自动校验门禁；未过则拒绝，--force 才可覆盖并留痕）
python3 scripts/pm.py update blogger-niji --stage monitoring --next "开始首期复盘"

# 记门禁决定（Go / Kill / Hold / Recycle）
python3 scripts/pm.py gate blogger-niji --gate G2 --status passed --evidence knowledge/blogger/progress.md

# 里程碑 / 风险
python3 scripts/pm.py milestone blogger-niji --add "B-001 首视频" --due 2027-01-10
python3 scripts/pm.py milestone blogger-niji --done M1
python3 scripts/pm.py risk blogger-niji --add "平台限流" --level high --mitigation "纯真人节奏养号"
python3 scripts/pm.py risk blogger-niji --close R1

# 新建项目（立宪必填：目标/成功标准/负责人/终止条件）
python3 scripts/pm.py new --id my-proj --name "项目名" --type project \
  --goal "一句话目标" --metric "可量化成功标准" --owner "user+ai" --kill "什么情况下终止"
```

## 生命周期与门禁（详见 references/lifecycle.md）

| 门禁 | 名称 | 必须有的交付物 | 未过的后果 |
|---|---|---|---|
| G0 | 立宪 | 目标、量化成功标准、负责人、终止条件 | 不许进入 planning |
| G1 | 计划 | 里程碑、风险登记、证据计划（技能须有冻结考卷或「只采集不合入」标注） | 不许进入 execution |
| G2 | 阶段评审 | 阶段证据、状态更新、风险复核 | 不许进入 monitoring |
| G3 | 验收 | 成功标准达成的可回查证据（EV/scoreboard/数据） | 不许进入 closure |
| G4 | 收尾 | 复盘结论、教训回写 kb、持续难点写 STAR 案例、PROGRESS 更新 | 不许 closed |

**门禁要有牙齿**：Go/Kill/Hold/Recycle 四选一；「Kill」也是合法输出——早杀烂项目比硬撑便宜。

## 组合规则

- **WIP 上限**（默认 4 个 execution）：超限先做取舍，不许无限并行。
- **优先级**：价值（对主线变现/资产的贡献）× 紧迫度（时窗/依赖）× 成本（人力/风险）；
  同等条件下，喂主线的优先。
- **类型区分**：`project`（有明确终点）／`operation`（持续运营，如日更闭环）／`program`（多项目组合，如博主项目）。
- **阻塞项**：`blocked_by` 非空的项目不进 WIP 统计，但周报必须列出等待对象。

## 与其他仪器的关系

| 仪器 | 角色 |
|---|---|
| `PROGRESS.md` | 日常进度事实源（本 skill 不复制） |
| `evals/` + scoreboard | 质量门禁与量化健康（技能类项目的 G3 证据） |
| `evidence/` | 交付物证据链（G2/G3 的验收凭据） |
| `knowledge/kb/` | 收尾教训的落点（G4 必须回写）；`knowledge/kb/cases/` = STAR 难点案例库（P1-1 复盘固化终环节） |

## 验收

- `scripts/self_check.py`：registry 可解析、ID 唯一、阶段合法、门禁结构完整；health/report 可运行。
- 初始化登记册：`knowledge/pm/projects.json`（当前所有 agent 项目的立宪信息）。
