# 条线专家标准配置（expert-agent-spec/v1）

每条业务线一个条线专家，配置分两份、由共享底座校验：

| 文件 | 作用 |
|---|---|
| `knowledge/orgs/experts/<line>-expert.json` | **标准机器配置**：goal / objectives / tools / inputs / workflow / outputs / standards / approval_gates / boundaries |
| `knowledge/orgs/experts/<line>-expert.md` | 人读工作口径（YAML frontmatter `type: expert-brief`，正文写流程与边界） |
| `knowledge/orgs/business-lines.json` 的 `lines[].expert` | 注册表索引：`id / name / role / brief / spec` |

启动条线专家前运行 `python3 scripts/business_lines.py expert <line>`：返回注册表线定义、专家 spec、brief 正文、本线知识文件清单、工作流与规则。`--json` 给机器读，默认输出人读简报。

## 字段（JSON 标准格式）

```json
{
  "schema": "expert-agent-spec/v1",
  "version": "1.0.0",
  "id": "expert-growth",
  "name": "成长线专家",
  "line": "growth",
  "status": "active",
  "updated": "2026-12-25",
  "persona": {
    "role_title": "学习教练",
    "summary": "一句话身份/人设",
    "tone": "表达口径",
    "refs": ["knowledge/orgs/experts/growth-expert.md"]
  },
  "goal": "这条线最终要达成什么（一句）",
  "objectives": ["可验收的任务目标 1", "可验收的任务目标 2"],
  "tools": {"skills": ["software/paper-research"], "devices": [], "mcp": []},
  "inputs": {"knowledge_dirs": ["knowledge/growth"], "references": ["knowledge/growth/papers/_TEMPLATE.md"], "inbox": "knowledge/inbox/organized"},
  "workflow": ["步骤 1", "步骤 2"],
  "outputs": [
    {"name": "输出物名称", "path": "落盘路径或模板", "format": "markdown|json|code", "standard": "输出格式与验收标准"}
  ],
  "standards": ["通用质量标准"],
  "approval_gates": ["必须停下等饲主审批的动作"],
  "boundaries": ["硬边界/禁止事项"],
  "handoff": {"upstream": [], "downstream": []}
}
```

## 校验规则（`business_lines.py check` / `self_check.py`）

- `schema` 必须是 `expert-agent-spec/v1`；`id` 与注册表 `expert.id` 一致，`line` 与业务线一致。
- `goal` 非空；`objectives` 是非空字符串列表；`persona.summary` 非空且 `persona.refs` 指向的文件存在。
- `tools.skills` 的每个引用都必须是存在的 skill；已接通线的 `lines[].skills` 必须全部出现在 `tools.skills`。
- `inputs.knowledge_dirs` 必须与注册表 `knowledge_dirs` 一致（未接入线为空，不预建目录）。
- `workflow` 非空；`outputs` 非空且每条都要有 `name / path / format / standard`。
- `standards`、`boundaries` 非空；含审批步骤的已接通线必须声明 `approval_gates`。
- 未接入线的专家为 `status: standby` 筹备口径：可生成简报，但不接工作流、不预建知识域。
