---
name: business-lines
description: 业务线共享底座（标准库）：读取工作台业务线注册表，校验六条线/条线专家/工作流步骤/审批门与知识域映射，列出线与工作流，生成条线专家简报（吃专家口径与已有 canonical 知识域）。当需要查看/启动/校验一条业务线、给条线专家 agent 准备上下文、或确认哪些步骤必须停下等饲主审批时使用。
---

# business-lines · 业务线共享底座

一句话：**共享底座管注册表、校验、审批门和专家简报；不另开「业务线」知识层——每条线用 `knowledge_dirs`
直接指向已有 canonical 知识域（同一领域只有一份目录）；条线专家读专家口径 + 本线知识域；公共工具（各业务 skill）共用。**

唯一机器可读源：`knowledge/orgs/business-lines.json`；知识库全局规则见 `knowledge/README.md`。

## 它管什么

- 六条业务线：内容公司（content）、开源社区（opensource）、个人成长线（growth）、
  日常生活线（life）、世界基建（world）、硬件工坊（hardware）均已接通（`status: connected`）。
- 每条线：定位、条线专家（id/name/role/brief/spec）、`knowledge_dirs`（指向已有知识域：内容→`knowledge/blogger`+`knowledge/marketing`+`knowledge/video-craft`、开源→`knowledge/opensource`、成长→`knowledge/growth`、生活→`knowledge/life`、世界→`knowledge/world`、硬件→`knowledge/hardware`）、技能引用、工作流（trigger/run_mode/sop_id/steps）。
- 每个步骤：`skill`、`kind`（script / agent / approval）、`acceptance`；对外动作标 `approval: true`。
- 校验：缺少专家/知识域/技能、已接通线无工作流、两条线认领同一知识域、指向不存在或保留目录、
  scheduled 未绑定 SOP、对外步骤没标审批、sop_node 不在 SOP 里、id 重复等都会报错。

## 用法（stdlib，只读）

```bash
python3 scripts/business_lines.py check            # 校验注册表（提交前必跑）
python3 scripts/business_lines.py list             # 六条线一览
python3 scripts/business_lines.py show content     # 某条线的工作流与步骤
python3 scripts/business_lines.py expert content   # 条线专家简报（expert.md + 本线知识文件清单）
python3 scripts/business_lines.py --json list      # 机器可读
python3 scripts/repair_summary.py --workspace <repo>  # 系统自愈事件只读摘要（供巡检报告引用）
python3 scripts/self_check.py                      # 自检（含非法样例应报错）
```

## 跨线参考知识（knowledge_ref_lines，只读）

- 业务线可在注册表声明 `knowledge_ref_lines: ["life", "growth", ...]`，把自己要参考的其他业务线
  `knowledge_dirs` 以只读方式挂进本线知识库视图（不改变 canonical 归属，不重复认领）。
- 世界页该线「知识库文件」会合并列出本线文件与被引用线文件（带来源业务线标签）；
  `GET /api/business-lines/{line}/knowledge/file?path=...` 只对该线自身或已声明的引用文件放行。
- 当前内容公司（博主线）引用 opensource / growth / life / world / hardware 五条线，
  供选题调研与脚本创作参考素材；`sop_agent_worker` 也会把引用目录注入节点 prompt（只读素材、标明来源、禁止修改）。

## 运行三层（写进注册表，世界页展示）

1. **定时跑对内低风险**：工作流 `run_mode: scheduled` 且必须绑定 `sop_id`（如趋势日报）。
   内容线定时工作流的内部 `agent` 节点由 `scripts/sop_agent_worker.py`（cron 每 2 分钟）自动领卡并执行，
   不再停等饲主手动领卡；worker 只处理每条 SOP 最近一次运行。
2. **页面「跑一次」手动触发**：`run_mode: manual`；有 `sop_id` 的由世界页调用 gateway 开一次 run。
3. **对外动作停等审批**：发布/投稿/PR/评论/私信步骤 `kind: approval` + `approval: true`；
   任何 agent 不得跳过审批自动执行；业务线步骤卡停下显示「待饲主审批」与「通过/驳回」按钮
   （`POST /api/business-lines/{line}/workflows/{wf}/nodes/{node}/action`），批准后 worker 才执行该步。
   没有绑定 SOP 的工作流由条线专家手动执行，页面不伪造进度。

## 条线专家 agent 规范（共享底座 + 条线专家）

- 六条线各有标准专家配置：`knowledge/orgs/experts/<line>-expert.json`（schema `expert-agent-spec/v1`，含 goal / objectives / tools / inputs / workflow / outputs / standards / approval_gates / boundaries）+ 人读口径 `<line>-expert.md`；注册表 `lines[].expert` 索引 `id/name/role/brief/spec`。字段与校验规则见 `references/expert-spec.md`。
- 已接通线专家接活（`status: active`）；六条线现已全部接通，`pending` 仅保留给后续新增筹备线（`status: standby`，可生成简报但不接工作流、不预建知识域）。
- 启动时先跑 `business_lines.py expert <line>`（`--json` 给机器）：带上注册表线定义、标准专家 spec、brief 正文、本线知识域 Markdown 清单、工作流与规则。
- 知识入库：同领域只写已有 canonical 目录（不新建平行层）；每条必须标 `source` 与 `updated`；
  外部输入先经 `knowledge/inbox/raw/` → `organized/` → 归入对应知识域；跨线公共知识放 `knowledge/kb/`。
- 新线接入：先确认它属于哪个已有知识域；只有确实是新领域才在 `layout.json` 登记新目录并在注册表认领。
- 项目内会话记录用 `skills/platform/agent-workspace`；知识结论写 `knowledge/`，运行数据写 `.agent/data/`。
- 新线接入：先改注册表（status→connected + expert + knowledge_dirs + 工作流），再跑 `check` 与 `self_check.py`。

## 边界

- 本 skill 只读注册表、不做网络请求、不改运行状态；进度投影与「跑一次」由世界服务（`world/business.py`）负责。
- 不编造进度/分数/运行记录：没有运行就是「未运行」，没有绑定 SOP 就是「未绑定」。
- 知识库 Markdown 是唯一事实源；本 skill 运行期不依赖外部项目。
