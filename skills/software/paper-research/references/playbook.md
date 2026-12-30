# paper-research playbook

本文件是 `SKILL.md` 的细节补充：论文筛选 rubric、检索记录、研究空白与想法形成、提案/投稿 JSON 示例、实验与写作清单、arXiv 投稿前检查。

## 1. 论文挖掘与质量 rubric

先定义检索范围，再批量筛选；不要只看标题热度。建议记录：

- 检索源：arXiv API、Semantic Scholar、OpenAlex、顶会 proceedings、ACL/OpenReview、代码仓库等。
- 查询式与时间窗：保存实际 query、过滤条件和检索日期。
- 纳入标准：任务/领域相关、有方法或评测价值、可读原文、有可核验基线。
- 排除标准：纯营销/占位论文、无原文、无法核验元数据、重复版本（保留最新或明确版本）。

质量评估（可给每条论文 1–5 分并写一句证据）：

| 维度 | 要问的问题 |
|---|---|
| 来源与评审 | venue/workshop/arXiv 状态、是否经过同行评审或公开评审 |
| 影响力 | 引用与时间是否匹配；领域内是否被后续工作对比 |
| 代码/数据 | 是否公开代码、数据、配置；是否可复现 |
| 实验严谨性 | 基线是否公平、是否调参对齐、是否有消融、方差/显著性 |
| 新颖性 | 与最近的近邻工作差异是否清楚，是否只是组合已有方法 |
| 局限与诚实性 | 是否写清失败场景、成本、适用边界、负面结果 |
| 可迁移性 | 能否迁移到当前问题；迁移需要什么额外假设 |

输出候选论文表（Markdown/JSON）：`id`、`url`、`title`、`year`、`venue`、`why_high_quality`、`relation_to_topic`、`must_read`。精读时至少看摘要、方法、实验设置、消融、局限和结论。

## 1.1 检索策略与选题记录（论文笔记默认口径）

### 选论文的默认检索策略

1. **先定方向与关键词表**：先写清这次为什么读（能力/求职/项目），再列中英关键词：方向词（如 LLM agent）× 方法词（如 prompting/tool use）× 任务词（如 agent evaluation/QA）× 评测词（benchmark/failure mode）。
2. **三个检索抓手**：
   - **经典入口**：每个方向先找 1 篇奠基/高被引论文，读 references 往前追基础范式。
   - **前沿追踪**：用 cited-by / 顶会 proceedings / arXiv 时间窗找后续改进、评测与失败分析（近 12–18 个月为主，注明时间窗）。
   - **可复现验收**：看有没有公开代码/数据/评测配置、实验是否含基线与消融、有没有写局限；没有代码的论文要标风险。
3. **查询式模板**（按实际检索源改写并保存）：
   - arXiv：`(abs:"keyword A" OR abs:"keyword B") AND (abs:"keyword C") AND cat:cs.AI`，按 submittedDate 排序并设时间窗
   - Semantic Scholar / OpenAlex：关键词 + 年份过滤 + 按引用数/相关性排序
   - 顶会/OpenReview：venue + 主题词 + 年份
4. **筛选漏斗**：初筛标题/摘要（排除不相关、无法核验元数据、纯营销、重复版本）→ rubric 打分并写证据 → 至少 2 篇候选对比并写出落选理由 → 只对入选的 1–3 篇精读正文。
5. **成长线优先级**（与工作台/求职结合）：基础范式优先 → 能直接对照工作台（SOP/知识库/评测）的方法优先 → 公开实验与失败模式分析清楚、数字可回查的优先 → 之后再扩展细分方向。

### 选题记录（每篇论文笔记必须包含此段）

```markdown
## 选题记录

- **方向与动机**：为什么在这个方向找，服务什么能力/求职目标
- **检索源**：实际用到的源（如 arXiv API、Semantic Scholar、OpenAlex、顶会 proceedings、代码仓库）
- **检索式与时间窗**：`(abs:"..." OR abs:"...") AND cat:...` · 时间窗 YYYY-MM-DD .. YYYY-MM-DD · 命中 N 篇 → 入选 K 篇
- **候选论文对比**：
  | 论文 | 出处 | 为什么进候选 | 落选/入选理由 |
  |---|---|---|---|
  | ... | arXiv:... | ... | ... |
- **入选理由**：与方向/工作台/求职的关联 + 质量证据（评审/代码/实验）
- **检索日期**：YYYY-MM-DD
- **未留档/待补**：没有就写「无」；当次没保存的检索式/候选表如实写「未留档」，不要事后补编
```

## 2. 检索记录示例

```bash
# 若宿主有 arXiv/Semantic Scholar/OpenAlex 工具或 API，按环境提供的方式调用；
# 记录实际 query、日期、过滤条件与结果数量。
```

记录格式示例：

```text
Source: arXiv API
Query: (abs:"agent harness" OR abs:"recursive self-improvement") AND cat:cs.AI
Date window: 2025-01-01 .. 2026-12-17
Hits: 23 -> shortlisted: 6
Notes: 排除纯 prompt 工程且无独立评测的条目
```

## 3. 研究空白与优化点形成

1. 建对比矩阵：论文 × 任务/数据/指标/方法机制/成本/失败模式。
2. 找信号：作者明确写出的 limitation、相互矛盾的结果、只在特定设置有效的技巧、缺失的消融或跨域评测、成本/安全/延迟未覆盖的目标。
3. 产出 3–5 个候选想法，每个写：
   - 问题与假设（可被实验证伪）
   - 具体改动/新机制
   - 为什么可能有效（机制解释或初步证据）
   - 如何验证（基线、数据、指标、消融）
   - 最近邻工作与差异
   - 资源、风险、失败判据
4. 对入选想法做 prior-art 查重：关键词检索 + 近邻论文引用网络 + 代码/issue 检索；把查询和结论写进 `novelty_evidence`。
5. 不把「组合已有模块」直接写成全新突破；若贡献是工程优化/评测/分析，就如实标注 `research_type`。

## 4. 研究提案 JSON 示例

```json
{
  "research_type": "optimization",
  "title": "Adaptive Evaluation Screening for Multi-Objective Agent RSI",
  "field": "LLM agent harness optimization",
  "research_question": "Can a cheap shared pilot screen reduce full multi-objective evaluation cost without losing Pareto frontier quality?",
  "hypothesis": "Screening candidates on a shared small subset with a calibrated gate preserves most frontier hypervolume at a fraction of evaluation cost.",
  "gap": "Existing harness RSI methods evaluate many candidates on full multi-objective suites; little is known about budget-aware screening and its failure modes.",
  "paper_mining": {
    "sources": ["arXiv", "Semantic Scholar", "OpenAlex"],
    "queries": ["\"agent harness\" AND \"recursive self-improvement\"", "\"multi-objective\" AND \"harness optimization\""],
    "selection_criteria": ["有明确基线与指标", "有代码或可复现实验设置", "包含多目标或预算相关讨论"],
    "shortlisted_papers": [
      {
        "id": "arXiv:2612.25663",
        "url": "https://arxiv.org/abs/2612.25663",
        "why_high_quality": "多基准多模型评估，含 Pareto 前沿分析与泛化实验"
      },
      {
        "id": "arXiv:2603.28052",
        "url": "https://arxiv.org/abs/2603.28052",
        "why_high_quality": "与 harness 搜索直接相关，提供可比较基线"
      },
      {
        "id": "arXiv:2507.19457",
        "url": "https://arxiv.org/abs/2507.19457",
        "why_high_quality": "优化器方法参照，实验设置清楚"
      }
    ]
  },
  "novelty_evidence": {
    "search_queries": ["budget-aware harness optimization", "pilot screening multi-objective evaluation"],
    "overlap_checked": true,
    "related_papers": [
      {
        "id": "arXiv:2612.25663",
        "url": "https://arxiv.org/abs/2612.25663",
        "relation": "研究多目标 Agent RSI 与 Pareto 导航，但侧重搜索方向而非评估筛选"
      },
      {
        "id": "arXiv:2603.28052",
        "url": "https://arxiv.org/abs/2603.28052",
        "relation": "相关 harness 搜索基线，未单独研究共享 pilot 筛选"
      }
    ],
    "summary": "近邻工作覆盖多目标搜索与 harness 优化，但预算感知的共享 pilot 筛选及其校准风险缺少系统评估。"
  },
  "method": "Propose a shared-subset screening gate with calibration checks; compare against full evaluation and random subsampling.",
  "baselines": ["full multi-objective evaluation", "random fixed-size subsampling", "single-objective greedy selection"],
  "datasets": ["four agent benchmarks used by NavRSI", "reproduction split defined before runs"],
  "metrics": ["best harness score", "Pareto hypervolume", "evaluation token cost", "false-drop rate"],
  "experiments": ["pilot: validate screening gate on 1 benchmark", "main: 4 benchmarks x matched budget", "ablation: subset size and gate threshold"],
  "expected_contribution": "A reproducible evaluation protocol and empirical analysis of budget-aware harness screening, including when it fails.",
  "risks": ["pilot subset may bias toward short tasks", "false drops on rare objectives", "benchmark leakage or overfitting"],
  "resources": {
    "compute": "estimated GPU/API cost recorded before runs",
    "time": "2 weeks pilot + 4 weeks main experiments",
    "dependencies": ["existing benchmark harness", "fixed seeds and configuration"]
  },
  "ethics": {
    "data_license_checked": true,
    "pii_handled": true,
    "no_fabrication": true,
    "disclosure_planned": true
  },
  "approval": {
    "user_confirmed": true,
    "scope_explained": "Pilot and main experiments on public benchmarks with disclosed cost; no external submission yet.",
    "value_explained": "Could reduce multi-objective evaluation cost and clarify screening failure modes."
  }
}
```

字段说明：`research_type` 取 `new_method`、`optimization`、`benchmark`、`survey`、`analysis`、`position` 之一；`approval.user_confirmed` 只能在用户明确同意本次实验/写作范围后设为 `true`。`paper_mining.shortlisted_papers` 与 `novelty_evidence.related_papers` 每条都要有可访问 URL 和具体理由/关系。

### 4.1 简报风格与长度约束

目标是让不同模型生成的 brief 都保持「结论先行、分点、短句」。脚本会把下列超长项记为 warning，极端超长记为 error：

| 字段 | 目标长度（字符） | 硬上限 |
|---|---:|---:|
| `title` | ≤160 | 220 |
| `field` | ≤120 | 200 |
| `research_question` | ≤220 | 400 |
| `hypothesis` | ≤350 | 600 |
| `gap` | ≤450 | 800 |
| `method`（总分点总长） | ≤900 | 1600 |
| `expected_contribution` | ≤300 | 500 |
| 论文 `why_high_quality` / `relation` | ≤160 | 260 |
| `novelty_evidence.summary` | ≤300 | 500 |
| `baselines` / `datasets` / `metrics` / `experiments` / `risks` 单项 | ≤160 | 260 |
| `resources.compute` / `time` | ≤200 | 320 |
| `approval.scope_explained` / `value_explained` | ≤200 | 320 |

写法要求：

- `method` 用 3–5 个短点，每点一个机制；可写成 JSON 字符串列表，脚本会渲染成 Markdown 列表。字符串形式超过 300 字符且是单段时，`check` 会提醒拆点。
- 每个点先写机制/结论，再写必要的证据数字；不要先铺背景。
- 缩写首次出现给白话解释；未验证内容标 `未验证/待验证`。
- 细节（检索日志、逐论文笔记、完整配置、失败日志）放运行数据目录并在报告中给链接，不粘贴进 brief 首屏。
- 运行 `research.py brief` 时，warning 输出到 stderr；看到 warning 先修改 JSON 再给用户回读。

## 5. 实验与证据清单

- [ ] 主要指标与成功判据在跑主实验前写明。
- [ ] 基线条件公平：同数据、同预算、同调参规则、同评测脚本。
- [ ] 记录环境、命令、配置、seed、数据版本、算力与失败日志。
- [ ] 先 pilot；pilot 失败时更新假设或停止，不硬推主实验。
- [ ] 消融覆盖关键机制；报告方差/置信区间或显著性。
- [ ] 声称逐条映射到表格/图/实验与复现命令。
- [ ] 负结果、失败案例、成本与局限如实保留。

## 6. 论文写作与引用核验

- 摘要：问题、方法、关键结果（带适用范围与限制），不写无法验证的绝对化表述。
- 引言：问题重要性、已有工作缺口、明确贡献列表。
- 相关工作：按主题分组，说明与近邻工作的具体差异；每条引用核对原文。
- 方法：假设、符号、算法/流程、复杂度或成本。
- 实验：数据、基线、指标、实现细节、主结果、消融、失败分析。
- 限制与伦理/复现声明：数据许可、隐私、模型/API 限制、AI 使用披露、代码/数据可用性。
- 图表：由脚本生成，保存源数据与生成命令；不手工修饰结果图。

## 7. 投稿前检查 JSON 示例

```json
{
  "title": "Adaptive Evaluation Screening for Multi-Objective Agent RSI",
  "abstract": "We study budget-aware screening for multi-objective harness optimization and report its benefits and failure modes on four benchmarks.",
  "venue": "arXiv cs.AI",
  "authors": ["Author A", "Author B"],
  "authors_confirmed": true,
  "arxiv_categories": ["cs.AI", "cs.LG"],
  "claims": [
    {
      "claim": "Screening reduces evaluation cost at matched budget.",
      "evidence": "Table 2 and Figure 3; scripts/eval_screening.py with fixed seeds",
      "checked": true
    }
  ],
  "citations": [
    {
      "key": "liu2026navrsi",
      "url": "https://arxiv.org/abs/2612.25663",
      "verified": true,
      "bibtex_checked": true
    }
  ],
  "citations_verified": true,
  "reproducibility": {
    "seeds_disclosed": true,
    "data_availability": "Public benchmarks with license notes in Appendix A",
    "limitations": "Screening may fail on rare objectives; tested only on four benchmarks."
  },
  "ethics": {
    "license_checked": true,
    "pii_removed": true,
    "ai_disclosure": true,
    "no_fabrication": true
  },
  "submission": {
    "user_confirmed": true,
    "venue_rules_read": true,
    "author_consent": true
  }
}
```

## 8. arXiv / venue 投稿前清单

- [ ] 已读目标 venue CFP/作者指南与 arXiv 提交流程、类别、许可证、大小与文件格式要求。
- [ ] 作者名单、顺序、单位、通讯作者与贡献声明由用户确认。
- [ ] 原创性/双投/预印本政策确认；无抄袭、无重复投稿冲突。
- [ ] 引用逐条核对原文与 BibTeX；无幻觉引用或错误作者/年份。
- [ ] 摘要/标题/类别/关键词一致；arXiv 类别符合内容。
- [ ] 图表与数字可追溯到实验脚本和日志；声称为 `checked`。
- [ ] 限制、伦理、数据/代码可用性、AI 使用披露符合 venue 要求。
- [ ] 匿名/去标识化要求（若适用）检查：无姓名、私有路径、密钥、PII。
- [ ] 源文件可编译（LaTeX/PDF）、字体与参考文献完整。
- [ ] 用户明确确认后才由用户账号上传/提交；不代点最终提交。

## 9. 常见坑

- 把搜索摘要或模型记忆当论文原文，导致标题/作者/结论错误。
- 没有检索就宣称创新；或忽略近邻工作只比较弱基线。
- 只报告成功 seed/最佳结果；没有方差、消融或失败分析。
- 数据许可证/隐私未确认就处理或发布。
- 论文声称与表格数字不一致；图中结果无法追溯。
- 未经用户确认就对外投稿、上传代码/数据或联系作者。
- 用绝对化语言（`first`、`SOTA`、`proves`）覆盖有限实验范围。
