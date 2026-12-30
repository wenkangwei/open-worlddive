# 生命周期方法论（调研结论与裁剪）

> 调研日期 2026-12-12。目标不是照搬 PMBOK，而是给「一个人 + 多个 AI agent 并行做小项目」
> 裁剪出一套轻量、可执行、有牙齿的治理流程。来源见文末。

## 1. 三个业界框架取什么、弃什么

### PMBOK 7（PMI, 2021）

- **取**：项目生命周期要**按项目裁剪**（预测型/增量型/适应型）；价值交付导向；组合（portfolio）
  在项目之上做选择与优先级。
- **弃**：12 原则/8 绩效域作为教学框架太重的部分；不引入完整 49 过程。
- **关键澄清**：`启动→规划→执行→监控→收尾` 是**过程组（Process Groups）**，不是项目阶段；
  PMI 明确说过程组可重叠、可迭代。所以我们的 5 阶段是**治理检查点**，不要求瀑布式串行——
  执行中回退到计划是允许的，但每次阶段变更要留下门禁记录。

### Stage-Gate（Cooper）

- **取**：阶段之间有门禁；门禁三件套 = **交付物（deliverables）+ 判据（criteria）+ 输出
  （Go / Kill / Hold / Recycle）**；判据分 must-meet（一票否决）与 should-meet（打分排序）；
  **门禁必须有牙齿**——早杀烂项目比硬撑便宜。
- **弃**：4–6 个重阶段、跨部门并行活动的重流程；单人+agent 场景下用 5 个轻门禁足够。
- 裁剪：我们的 G0–G4 对应「立宪/计划/评审/验收/收尾」，每个门禁只问最少的问题。

### AI / 研发项目（CRISP-DM + Kanban/MLOps）

- **取**：AI 项目是**概率性交付**，不能按确定性工程排期；用 CRISP-DM 的迭代骨架
  （理解问题→数据/证据→建模/实现→评估→部署→监控）；用 Kanban 限制 WIP（ML 任务估时难，
  Scrum 的固定 Sprint 容易失真）；MLOps 的持续监控/回归对应我们的 evals + scoreboard；
  先做**可行性评估**再投入。
- **弃**：数据科学团队的重角色分工（数据工程师/MLOps 工程师等）；我们映射为
  「用户=赞助人/验收人，AI=PM+执行，子代理=贡献者」。

## 2. 裁剪后的模型

```
initiation（立项）──G0──▶ planning（计划）──G1──▶ execution（执行）
                                                        │
                                                     G2 阶段评审
                                                        ▼
                                                 monitoring（监控/运营）
                                                        │
                                                     G3 验收
                                                        ▼
                                                   closure（收尾）──G4──▶ closed
```

- `on_hold`：随时可挂起（依赖外部、优先级下调），不计入 WIP。
- 三种项目类型：
  - `project`：有明确终点（如公众号注册、视频产线）。
  - `operation`：持续运营、用监控阶段代替收尾（如 trend-research 日更、self-evolve）。
  - `program`：多项目组合（如博主项目下挂 B-001、bilibili-ops、content-pipeline）。

## 3. 门禁判据（must-meet）

| 门禁 | must-meet（缺一即 Recycle/Hold） | should-meet（打分，用于排序） |
|---|---|---|
| G0 立宪 | 目标、量化成功标准、负责人、终止条件、红线检查 | 与主线价值、时窗、成本 |
| G1 计划 | 里程碑、风险登记、证据计划；技能类须有冻结考卷或「只采集不合入」标注 | 里程碑粒度、依赖清晰度 |
| G2 阶段评审 | 阶段证据、状态更新、风险复核 | 进度偏差、质量趋势 |
| G3 验收 | 成功标准达成的可回查证据（EV/scoreboard/数据），不是自述 | 超额收益、可复用性 |
| G4 收尾 | 复盘结论、教训回写 kb、持续难点写 STAR 案例、PROGRESS 更新、资产归档 | 沉淀质量 |

门禁输出四选一：**Go / Kill / Hold / Recycle**。`Kill` 必须写原因，作为组合决策资产保留。

## 4. 与本仓库仪器的映射

| 治理概念 | 本仓库落点 |
|---|---|
| 交付物/证据 | `evidence/`（trace、EV、图证）；数字必须可回查 |
| 质量判据 | `evals/`（冻结考卷）+ `.agent/data/runtime/scoreboard.sqlite` |
| 日常进度 | `PROGRESS.md`（唯一事实源，本 skill 不复制） |
| 教训沉淀 | `knowledge/kb/README.md` 负反馈区（G4 必写）；持续技术难点/方案取舍写 `knowledge/kb/cases/`（STAR，G4 按需必写） |
| 组合登记 | `knowledge/pm/projects.json`（本 skill 的 registry） |

## 5. 健康度与组合规则

- **停滞**：`updated` 超过 `stale_days`（默认 7 天）未更新 → 告警。
- **逾期**：里程碑 `due` 已过且未完成 → 告警。
- **缺证据**：处于 execution/closure 但 `evidence` 为空 → 告警。
- **高风险**：`level=high` 且未关闭 → 告警（周报置顶）。
- **门禁缺失**：当前阶段要求的门禁未通过 → 告警。
- **WIP 上限**：执行中且未阻塞的项目 ≤ `max_active`（默认 4）。超限先取舍，不许无限并行——
  这是单人+agent 场景最容易犯的错（并行开坑、全部半成品）。
- **阻塞项**：`blocked_by` 非空不计入 WIP，但周报必须列出等待对象。

## 6. 节律

- **周报**（每周一次）：`pm.py report --out knowledge/pm/reports`——组合表 + 健康告警 + 开放风险 +
  近 14 天到期里程碑。
- **阶段评审**（G2）：每个里程碑完成或方向变化时；记录 `pm.py gate`。
- **收尾**（G4）：`pm.py update <id> --stage closure` → 复盘 → 写 kb（持续难点补 `knowledge/kb/cases/` STAR 案例）→ 更新 PROGRESS → `closed`。

## 7. 来源

- PMBOK 7 / 过程组与生命周期的区别：[PMI 项目管理知识体系指南（维基）](https://zh.wikipedia.org/wiki/%E5%B0%88%E6%A1%88%E7%AE%A1%E7%90%86%E7%9F%A5%E8%AD%98%E9%AB%94%E7%B3%BB%E6%8C%87%E5%8D%97)、[Projektron: PMI/PMBOK](https://www.projektron.de/en/bcs/project-management-methods/pmi-pmbok/)、[Tempo: Project management fundamentals](https://www.tempo.io/blog/project-management-fundamentals)
- Stage-Gate：[Cooper, The Stage-Gate System: A Roadmap From Idea to Launch](http://www.bobcooper.ca/images/files/articles/2/1-The-Stage-Gate-System-A-Roadmap-From-Idea-to-Launch.pdf)、[The Latest View on Stage-Gate](http://bobcooper.ca/images/files/articles/2/2-2-The-Latest-View-on-Stage-Gate.pdf)、[PMI: Phase-gate processes](https://www.pmi.org/learning/library/phase-gate-processes-promising-complex-547)
- AI/ML 项目生命周期：[CIRP 2025: Kanban-based ML project management](https://www.sciencedirect.com/science/article/pii/S2212827125004603)、[IEEE: MLOps bridging ML and operations](https://xplorestaging.ieee.org/ielx8/52/10777623/10623473.pdf?arnumber=10623473)、[ZenTao: AI 项目与传统项目管理的区别](https://lib.zentao.net/ai-project-management-vs-traditional-project-management)
