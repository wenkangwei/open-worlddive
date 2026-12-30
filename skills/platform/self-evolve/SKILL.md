---
name: self-evolve
description: 技能自进化闭环（RSI 即技能）。四步：collect 采集 trace 成草稿证据 → distill 蒸馏 gene 候选 → evaluate 跑冻结考卷对比基线 → merge 过 retained-gain 门禁才合入。当用户要求进化/复盘技能、跑闭环 tick、处理 badcase、查看 scoreboard、合入经验教训时使用。
---

# self-evolve · 自进化闭环

一句话治理：**人写教材和标准，机器拿教材干活、把证据写进错题本（过考卷才准写），考卷冻结谁也不许动。**

## 数据治理四层（本技能的动作边界）

| 层 | 落点 | 本技能做什么 |
|---|---|---|
| 原始层 | `skills/*/evidence/traces/` | collect 只读（只追加权在干活 agent 手里） |
| 证据层 | `skills/*/evidence/entries/` | collect 追加草稿；merge 过门禁后置 verified |
| 策展层 | `SKILL.md` / `experience.md` / manifest | merge 是唯一机器写入口（须过门禁） |
| 仪器层 | `skills/*/evals/` | evaluate 建冻结指纹并执行，永不改写 |

## 四步用法（scripts/ 仅 Python 标准库，拷走即用）

```bash
# ① 采集：trace → 未验证草稿（幂等；--prune 归档过期草稿）
python3 scripts/collect.py --workspace .

# ② 蒸馏：草稿 → gene 候选提案（只读；含 guardrail 候选与红线违规报告）
python3 scripts/distill.py --workspace . --out .agent/data/skills/platform/self-evolve/distill/d1.json

# ②b 可选：LLM 精炼 if/then（OpenAI 兼容端点；需 WB_LLM_BASE_URL/WB_LLM_API_KEY）
#     失败自动回退确定性结果并记录 llm.ok=false；--strict-llm 可改为失败退出
WB_LLM_BASE_URL=... WB_LLM_API_KEY=... WB_LLM_MODEL=... \
  python3 scripts/distill.py --workspace . --llm --out .agent/data/skills/platform/self-evolve/distill/d1.json

# ③ 评估：跑冻结考卷，先基线后候选（中间人工/agent 把候选 gene 写进该技能 experience.md，不 commit）
python3 scripts/evaluate.py --skill <ID> --runner evals/runner.py --tag baseline  --record
python3 scripts/evaluate.py --skill <ID> --runner evals/runner.py --tag candidate --record

# ④ 合入：retained-gain 门禁（candidate − baseline > 0 才收）
python3 scripts/merge.py --skill <ID> --proposal .agent/data/skills/platform/self-evolve/distill/d1.json --index 0

# ⑤ RSI 快循环适配（phone-use agent 分区 knowledge JSON → trace/EV/gene 提案）
#    只导出 trace/EV 草稿和 proposal，不自动 evaluate/merge；需人工/仓库 agent 再走 ③④
python3 scripts/adapt_rsi.py --workspace . --skill hardware/phone-use \
  --workspace-id niji --agent-id niji-phone [--include-candidates] [--dry-run]
```

- ①幂等依据：EV ID 派生自 trace 的 `ts+run_id`，重跑不重建。
- ②b 纪律：LLM **只重写提案的 if/then**，不碰 trace/证据，也不改变 evaluate/merge 门禁；
  prompt 显式禁止绝对路径/用户名/临时目录等不可迁移细节。失败回退（`llm.ok=false`），不假繁荣。
- ③runner 契约：`runner CASE.json SKILL_DIR` → stdout 末行 JSON `{"passed":bool,"score":number?,"cost":number?,"detail":str?}`，超时按 case 的 `timeout_s`。
- ④合入动作：experience.md 写入 gene（候选评估时已预注入则去重不重复追加）→ manifest 版本 bump → 源头 EV 置 verified → git commit → scoreboard 记 skill_version。
- 退出码：evaluate 2=无考卷、3=考卷被改；merge 4=门禁不满足、5=泄漏审查失败。
- **套件 subskill 也可独立接入**：`find_skill_dirs` 支持 `skills/<domain>/<skill>/subskills/<name>/`，
  每个 subskill 有 `manifest.json` + `evals/test.jsonl` + `evals/runner.py` + `experience.md`；
  用完整 ID 如 `--skill hardware/phone-use/subskills/wechat-chat` 评估/合入。
  phone-use 另有 `evals/behavior.jsonl` + `behavior_runner.py`（mockphone MCP + 真实 agent 的
  mock 轨迹行为考卷）；`evaluate.py --suite behavior` 跑行为 suite；`merge.py` 默认 `--suite test`
  只对照合约考卷，避免把不同 suite 的 baseline/candidate 混用。
- **RSI 适配器**：`adapt_rsi.py` 只做 trace/EV 草稿 + proposal 导出（幂等 run_id、脱敏、
  保留 workspace/agent 来源、按 subskill 定位目标技能），不自动改 SKILL/experience 或合入。
- **审批 worker**：`skills/hardware/phone-use/scripts/evolve_worker.py` 按 `approval.json` 的
  `auto_check/auto` 自动编排 adapt→baseline/candidate evaluate（临时注入 gene 后恢复）→merge；
  merge 会一并提交 EV/trace/freeze 文件；`ask` 默认 no-op，auto_check 仅自动合入 safe/read；
  `new_subskill` 策略需显式开启 + 草案 risk 已定级 + 独立 evals 通过才自动晋升新子 skill。

## knowledge 候选门禁（与 skills 分线，不混写）

知识候选不进 self-evolve 的 skills 考卷流程，走独立的 knowledge gate：

```bash
python3 scripts/knowledge_gate.py scan [--include-raw] [--include-memory]
python3 scripts/knowledge_gate.py list --status needs_review
python3 scripts/knowledge_gate.py approve <id> [--reviewer user] [--note ...]
python3 scripts/knowledge_gate.py promote --id <id> --apply [--commit] [--dest-dir knowledge/kb/notes]
```

- 输入：`knowledge/inbox/organized/*-note.md`（可选 raw / `.agent/data/runtime/memory` 活跃记忆）。
- 硬门禁：title/body 完整、来源/URL 合法且非内网、隐私 PII/密钥检测、对 canonical `knowledge/` 与已批准候选去重
  （精确 url/title/hash + token Jaccard ≥0.82 近重复）；
  警告项（聊天上下文/测试内容/内部路径/inbox 图片/tags 缺失/raw-only/raw_fidelity 低重合/raw url 不一致）
  需人工审阅，`--auto-approve` 只收零警告 ready。
- 检索：`python3 scripts/knowledge_gate.py search "关键词" [--limit N] [--json]` 在 canonical knowledge 内检索。
- `approve` 后 `promote --apply` 写 canonical `knowledge/`（默认 `knowledge/kb/notes/`），
  `--commit` 只 `git commit --only` 新文件（不 push）；manifest 在 `.agent/data/runtime/knowledge/knowledge_gate.sqlite`。
- 边界：knowledge gate 不写 `skills/`；self-evolve 不写 `knowledge/`。

## 门禁与红线（全部硬编码在脚本里，不靠自觉）

1. **retained gain 铁律**：candidate − baseline > min-gain（默认严格 >0），否则拒；门禁未建好的技能**只采集不合入**。
2. **考卷冻结**：首次评估对 evals/ 建 sha256 指纹（`.freeze.json`），改动即拒；`--refreeze` 显式重建且留痕。
3. **泄漏审查**：baseline 与 candidate 两次评估的 experience.md/SKILL.md 指纹至少一项不同（candidate 必须真的注入了 gene）。
4. **一轮一改**：每次 merge 恰一条 gene；`--max-genes` 编辑预算（默认 200）。
5. **防附和**：无 runner 只做完整性检查，不产生通过/分数结论；badcase 与成功证据等权入档（distill 的 guardrail-candidate）。
6. **条目必挂 trace 与图证**：trace 的 artifacts 图片按内容哈希收进 `evidence/figs/`；无 trace 的条目会被 distill 点名。

## scoreboard（`.agent/data/runtime/scoreboard.sqlite`，表结构见 ARCHITECTURE §10.6）

```bash
sqlite3 .agent/data/runtime/scoreboard.sqlite "select * from skill_version order by created desc limit 5"
sqlite3 .agent/data/runtime/scoreboard.sqlite "select id,skill,tag,passed,score,started from eval_run order by started desc limit 10"
```

## agent 纪律（先调研后动手）

- 动手改任何技能前：先 `registry list/validate` + 读该技能 SKILL.md 与 experience.md，再提假设。
- 进化一轮只验证**一个**假设、只做**一处**改动；进化集与评估集不相交（考卷永远不拿进化数据出题）。
- 失败也是成果：落成 guardrail 候选，不要丢弃反对证据。
- 本技能自身受同一闭环治理：`evals/test.jsonl` 是它自己的冻结考卷，改进自身也要走门禁。
