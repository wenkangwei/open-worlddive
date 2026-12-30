---
name: oss-contribution
description: 面向 GitHub 高星/高价值开源仓库的贡献流程：选仓与查重、离线复现真实 bug 或用户可见缺口、确认后最小修复+回归测试、按项目规范提交 PR 并如实记录验证范围。当用户要求挖 GitHub 高星仓库 bug/功能、给开源项目提 PR、或把一个开源贡献流程沉淀为可复用 skill 时使用。
---

# oss-contribution · 高价值开源贡献闭环

一句话：**只把「真实、可复现、对用户有价值、经用户点头」的改动送到上游；不刷星、不凑数、不隐瞒没跑的验证。**

## 它管什么

- 从 GitHub 选高星/高活跃且有明确用户价值的仓库，或从社区任务板挑未认领的贡献任务，先查重再审计。
- 从用户视角挖真实 bug 或有效功能缺口：可离线复现 → 最小修复 → 回归测试；文档/论文目录类贡献做源数据核验与回归覆盖；数据驱动仓库同步生成 README/统计等产物并校验一致。
- 在改代码和向 GitHub 提交前，先把「改什么、价值是什么、验证范围」向用户说明并取得明确同意。
- 遵守社区任务板流程（claim/link/complete 指令、标题格式、验收证据）；外部评论和完成操作以用户批准范围为准。
- 按上游规范开 PR，如实写已跑与未跑验证，不虚构影响力。
- 不做：刷星/互赞/刷评论、伪造 issue、没有复现的猜测补丁、绕过 CI/安全规则、往主分支直推。

## 铁律

1. **贡献前必须用户确认**：修改代码、提交 PR/issue 前，先回读改动清单、价值、测试范围和风险，得到用户明确同意后再继续；用户说「可以了」只代表当前这次范围，不自动覆盖下一次。
2. **先查重后动手**：查上游 issues、open/closed PR、最近提交与 CONTRIBUTING；有重叠就换问题或补足差异，不重复造轮子。
3. **一个 PR 只解决一个问题**：不夹带格式重排、无关重构或依赖升级。
4. **没有离线复现就不写补丁**：保存最小复现命令、输入、期望与实际结果，并确认基线版本确实失败。
5. **验证要如实**：记录实际跑过的命令与结果；没跑全量 CI 就明确写 `not_run` 和原因，不声称未运行的检查已通过。
6. **安全边界**：fork + 独立分支，不写上游主分支；不带密钥、运行数据、日志或私有路径；不做破坏性变更。
7. **自包含**：本技能只需要 `python3` 标准库；运行产生的证据/日志放宿主项目的 `.agent/data/skills/software/oss-contribution/`，技能目录不存运行数据。
8. **生成文件不手改**：若仓库以数据文件为真源并生成 README、索引或统计，改真源后运行仓库生成器并提交生成结果，同时跑生成一致性检查（如 `--check`）。
9. **社区任务规则优先**：参与 issue/quest 任务时先读任务正文和流程文档，遵守指定 PR 标题、claim/link/complete 格式；跨仓任务用完整 URL 关联，不要写 `Closes #NNN` 误关同号 issue；完成/结算通常由维护者执行。
10. **权限受阻不绕过**：若本地权限或分类器拦截了 GitHub 写操作（评论、PR 等），停止并给用户可直接运行的具体命令（如 `! gh ...`），不要尝试绕过。

## 工作流

### 0. 读上游规则

先读仓库根与 `.github/` 下的 `CONTRIBUTING.md`、PR/issue 模板、`CODE_OF_CONDUCT.md`、CI 配置、测试命令和依赖约束。它们决定：分支命名、提交信息格式、必须填写的 PR 小节、是否允许新依赖、必须跑哪些检查。

如果任务来自社区任务板/开源活动，还要读任务正文和它链接的流程文档，记录：任务 URL、是否已被认领、PR 标题格式、claim/link/complete 指令、要求附加的证据或清单。把这些信息写入提案的 `community_task`（若使用）。

同时确认数据真源与生成链路：哪些文件是手改源数据，哪些是 README/索引/统计等生成产物，仓库提供哪些生成与校验命令（检查 `package.json`、`Makefile`、`scripts/` 与 CI workflow）。

### 1. 选仓与选题

优先看：高星但维护活跃、issue/PR 响应正常、可本地离线构建、有明确用户痛点的仓库。高星本身不是质量证明：避开刷星/停更/不接 PR 的仓库。

对候选项做重叠检查（示例）：

```bash
gh issue list --repo owner/name --state open --search "keyword"
gh pr list --repo owner/name --state all --search "keyword" --limit 30
gh search prs --repo owner/name "keyword"
git log --oneline -20
```

记录查重证据到提案的 `upstream.duplicate_check.evidence`。优先用户可见、可验证、影响面清楚的问题；不为了凑数改拼写或制造无意义 PR。

社区任务板：优先选仍为 OPEN 且无人认领、与当前账号能力和领域匹配的任务；先读置顶工作流和已有评论，再在批准后按约定发 claim（通常带 PR URL 关联）。任务要求与仓库 CONTRIBUTING 同时适用，冲突处先问维护者。

### 2. 审计与离线复现

按用户视角审计：正确性/边界条件、错误处理、CLI 或 API 的易用性、数据丢失或破坏、文档与实现不一致、缺失的回归测试、明确可被用户感知的功能缺口。

把候选问题写成最小复现：基线 commit、精确命令/输入、期望、实际、是否已有测试编码了旧行为。复现失败就放弃或继续调查，不写猜测性补丁。

文档/论文目录类贡献没有运行时修复复现时，`reproduction` 小节填写「源数据核验步骤」：如何从原始来源核对标题/作者/日期/摘要/分类/引用关系，查重查询，以及本地回归或生成一致性检查的期望与实际结果。只收录能从原始来源和仓库数据验证的内容，不编造元数据或引用边。

### 3. 形成提案并通过审批门

用一份 JSON 记录贡献提案（字段见 `references/playbook.md`），至少包含：`repo`、`contribution_type`、`title`、`problem`、`value`、`change_summary`、`branch`/`target_branch`、`approval`、`upstream`、`reproduction`、`files`、`tests`、`security`；社区任务可加 `community_task`（任务 URL、已读流程、claim/link 指令）。

改代码和提交 GitHub 之前：

1. 跑 `python3 scripts/contribution.py check --file proposal.json`。
2. 向用户回读：要改什么、为什么有价值、改动/测试范围、风险与未验证项。
3. 得到用户明确同意后把 `approval.user_confirmed` 设为 `true`，再改代码或提交。

### 4. 实现与验证

- 从最新上游基线开独立分支；在 fork 中工作，不改上游主分支。
- 最小修复 + 能复现旧问题的回归测试；遵守仓库风格和现有测试框架。目录/数据类改动也补一条回归断言，覆盖新增条目、分类或引用关系。
- 若仓库有数据驱动的生成产物，运行仓库生成器更新 README/索引/统计，再跑仓库的一致性检查；不要只手改生成文件。
- 不引入未授权依赖、新网络端点、运行数据或密钥。
- 直接采用 CI workflow 中的检查命令；先跑定向测试，再按仓库条件跑全量测试/lint/类型检查；在 `tests.checks` 逐条记录命令、`passed`/`not_run` 和原因。失败项为 `failed`，不得提交。

### 5. 提交 PR

- 提交信息写清「为什么」；PR 标题短而具体，并遵守仓库或任务板指定格式（如 `docs(papers): ...`）。
- 用上游模板；若没有模板可用 `python3 scripts/contribution.py pr-body --file proposal.json` 生成底稿，再按上游实际模板调整；有 `community_task` 时底稿会自动附任务链接。
- PR 正文写清问题、复现或源数据核验、修复、价值、已跑检查和未跑项；同仓 issue 可用 `Closes #N`，跨仓任务必须写完整 URL，避免误关同号 issue。
- 只推自己的 fork 分支，向上游目标分支开 PR；开 PR 后在批准范围内按任务板规则发 claim/link 评论；认领评论若被本地权限拦截，给用户精确命令自行运行。
- 收到 review 后逐条回应和修订。

### 6. 跟踪与复盘

在宿主项目运行数据区记录 PR 链接、任务 URL、claim/完成状态和结论（不写进技能目录）；不伪造 star/评论/影响力数据。社区任务通常由维护者执行 `/complete` 或结算，不自行宣告完成。被拒或关闭时复盘原因，把可迁移教训写入自身经验或 references 更新。

## 工具

```bash
# 校验贡献提案（审批门、复现、查重、测试、安全边界）
python3 scripts/contribution.py check --file proposal.json

# 无上游模板时生成可审阅的 PR 正文
python3 scripts/contribution.py pr-body --file proposal.json

# 自检：有效提案通过，缺审批/缺复现/失败检查/密钥路径等被拒
python3 scripts/self_check.py
```

详细清单、提案 JSON 示例与选仓/PR 模板见 `references/playbook.md`。
