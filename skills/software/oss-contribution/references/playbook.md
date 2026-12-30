# oss-contribution playbook

本文件是 `SKILL.md` 的细节补充：选仓信号、审计角度、提案 JSON 示例、PR 模板与常见坑。

## 1. 选仓信号

正向信号：

- 星数高且近期有合并活动，维护者会回 issue/PR。
- 有可离线运行的测试/构建入口（`pytest`、`go test`、`npm test`、`make test` 等）。
- 问题域与用户直接相关：数据正确性、导出/解析、CLI/API 行为、安全边界、可访问性、明确缺少的能力。
- 有清晰的 CONTRIBUTING / PR 模板 / 依赖策略。

风险信号：

- 长期停更、大量无人处理 PR、星数异常但缺少真实使用面。
- 必须先申请私人数据、破解或规避授权才能复现。
- 仓库禁止外部贡献或需要签署无法完成的 CLA（先告知用户）。

## 1.1 社区任务板/开源活动任务

适用场景：GitHub issue 任务板、开源社区积分任务、维护者发布的 `[Task]`/quest issue。

先读：

- 任务正文、置顶评论与它链接的工作流/贡献榜说明。
- 任务状态（是否 OPEN、是否已有别人 claim）、目标仓库、PR 标题格式。
- claim/link/complete 指令（常见：`/claim`、`/claim <PR URL>`、`/unclaim`、`/complete @user <PR URL>`）。
- 任务要求的附加证据（检查清单、论文链接、分类表、截图等）。

操作顺序：

1. 查重并确认任务仍未认领；把任务 URL 与查询结论写入提案。
2. 按用户批准的贡献范围完成代码/数据与 PR。
3. 开 PR 后按任务规则发 `/claim <PR URL>` 或要求的两步评论；认领与完成评论都是对外可见操作，未获批准不要发。
4. 任务完成/积分结算一般由维护者执行 `/complete`，不要自行宣告完成。
5. 若本地权限分类器拦截评论或 PR 操作，停止并给用户精确命令（如 `! gh issue comment ...`），说明用途，不绕过。

## 1.2 文档/目录/论文收录类贡献

没有运行时 bug 可复现时，把 `reproduction` 当成「源数据核验」：

- 从原始来源（论文 arXiv/PDF/官方页面、项目文档、API 响应）核对标题、作者、日期、摘要、机构、版本。
- 说明查重范围（目录数据、issues、open/closed PRs）与结果。
- 分类/标签严格按仓库现有词表或 taxonomy 维度，并在代码/数据旁记录依据章节。
- 引用关系只添加能从原始来源确认、且目标已在目录中的条目。
- 补一条回归测试或校验断言覆盖新增数据；若仓库数据驱动生成 README/统计，运行生成器并跑 `--check`。

## 1.3 数据驱动仓库的生成产物

- 先找出真源（如 `site/src/data/*.js`）和生成器（如 `scripts/generate-*.mjs`）。
- 只改真源；运行生成器更新 README/索引/计数，并把源文件与生成文件一起提交。
- 从 CI workflow 复制精确检查命令，逐条记录；生成一致性检查（`--check`/`verify`）必须通过。

## 2. 查重清单

```bash
gh issue list --repo owner/name --state open --search "keyword"
gh pr list --repo owner/name --state all --search "keyword" --limit 30
gh search issues --repo owner/name "keyword"
gh search prs --repo owner/name "keyword"
git log --oneline -30
```

把实际查询和结论写入 `upstream.duplicate_check.evidence`；即使用关键词没找到重叠，也要说明查过哪些状态和范围。

## 3. 审计角度（用户视角）

- **正确性**：边界输入、空值、编码、转义、路径、舍入、时区、并发。
- **数据安全**：用户输入是否被静默破坏、是否可能覆盖/丢失文件、是否有注入。
- **CLI/API 体验**：错误信息是否可行动、默认值是否安全、输出是否可被解析。
- **功能缺口**：已有能力的不完整分支、文档承诺但未实现的行为、明显阻碍流程的缺失功能。
- **回归风险**：改动是否影响既有约定；测试是否覆盖失败路径。

避免：纯格式改动、无用户影响的内部重命名、为凑数新增无需求功能、依赖升级大杂烩。

## 4. 贡献提案 JSON 示例

```json
{
  "repo": "owner/name",
  "contribution_type": "bugfix",
  "title": "Keep backslashes in unquoted prose answers",
  "problem": "Unquoted lowercase prose answers lose backslashes before quoting.",
  "value": "Users can paste Windows paths or regexes without silent corruption.",
  "change_summary": "Escape backslashes before quote escaping in the lowercase answer branch.",
  "branch": "fix/answer-prose-backslashes",
  "target_branch": "main",
  "approval": {
    "user_confirmed": true,
    "change_explained": "One-line escaping fix in src/parser.py.",
    "value_explained": "Prevents silent data corruption for Windows paths."
  },
  "upstream": {
    "docs_read": ["CONTRIBUTING.md", ".github/pull_request_template.md"],
    "duplicate_check": {
      "checked": true,
      "evidence": "gh pr list --state all --search backslash: no overlapping PR"
    }
  },
  "reproduction": {
    "steps": ["Run parser on: answer see C:\\temp\\new file"],
    "expected": "answer text keeps both backslashes",
    "actual": "backslash is dropped"
  },
  "files": ["src/parser.py", "tests/test_parser.py"],
  "tests": {
    "added": ["tests/test_parser.py::test_unquoted_backslashes"],
    "checks": [
      {
        "name": "targeted tests",
        "command": "pytest tests/test_parser.py",
        "status": "passed"
      },
      {
        "name": "full CI",
        "command": "make ci",
        "status": "not_run",
        "note": "not run locally; disclosed in the PR"
      }
    ]
  },
  "security": {
    "no_secrets": true,
    "minimal_scope": true,
    "no_destructive_changes": true,
    "fork_or_feature_branch": true
  }
}
```

社区任务在提案中增加可选对象：

```json
{
  "community_task": {
    "url": "https://github.com/org/community/issues/123",
    "workflow_read": true,
    "claim_command": "/claim https://github.com/owner/repo/pull/456",
    "note": "maintainer runs /complete after merge"
  }
}
```

说明：`approval.user_confirmed` 只能在用户明确同意本次贡献范围后设为 `true`；`files` 为仓库相对路径；非文档类改动要求至少一条新增回归测试；`status` 只能是 `passed` 或 `not_run`，`not_run` 必须写 `note`。文档/目录类贡献的 `reproduction` 填写源数据核验步骤与结果；`community_task` 若提供，必须包含任务 URL、已读流程确认与 claim 指令。

## 5. PR 正文模板（上游无模板时的底稿）

```markdown
## What and why
<问题是什么、用户遇到什么>

**Why it matters:** <用户价值>

**Change:** <最小改动>

## Related work
- Duplicate check: <查询与结论>
- Contributing docs read: <CONTRIBUTING.md, PR 模板>
- Community task: <任务 URL（如有）>

## How it was tested
**Reproduction (base commit):**
1. <最小复现步骤>

- Expected: <期望>
- Actual: <实际>

**Checks:**
- [x] `<command>` — <名称> — passed
- [ ] `<command>` — <名称> — not_run（原因）

## Checklist
- [x] Change is minimal and scoped to one problem
- [x] Regression test covers the reported behavior
- [x] Unrun checks are disclosed
- [x] No secrets, runtime data, or destructive changes
```

上游仓库有 `.github/pull_request_template.md` 时必须按其小节填写，不要机械套用底稿。

## 6. 验证与透明度

- 至少记录：定向测试命令与结果；如未跑全量测试/lint/CI，写明原因。
- 任何检查失败都先修复或撤回，不将 `failed` 作为 `passed` 提交。
- 不宣称未运行的结果；不伪造 PR 反馈或社区影响力。
- 用户同意前不改代码、不 push、不开 PR/issue；同意后也只在本次范围内操作。
- 跨仓任务链接只用完整 URL，不要写 `Closes #N`（会指向当前仓库的同号 issue）。
- 社区任务认领/完成评论若被权限拦截，给用户精确的 `! gh ...` 命令并暂停该步；不要用其他工具规避本地权限决策。
