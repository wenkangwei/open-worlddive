# 注册表字段说明（knowledge/orgs/business-lines.json）

- `lines[].id`：小写 slug（业务线标识，不对应知识库目录名）。
- `lines[].status`：`connected`（已接通，必须有 expert + 至少一个 `knowledge_dirs` + 至少一条工作流）或
  `pending`（未接入，页面标未接入，不展示进度；`knowledge_dirs` 留空、不预建目录；写 `note` 说明）。
- `lines[].expert`：`{id, name, role, brief}`；`brief` 指向 `knowledge/orgs/experts/<line>-expert.md`。
- `lines[].knowledge_dirs`：列表，指向已有 canonical 知识域（如 `["knowledge/blogger", "knowledge/marketing"]`）；
  同一目录只允许一条线认领；不得指向 `knowledge/inbox|sops|assets`。
- `lines[].skills`：本线引用的技能路径（相对 `skills/`，如 `business/niji-studio/blogger-loop`）。
- `workflows[]`：`id`（全局唯一）、`name`、`desc`、`trigger`、`run_mode`（`scheduled` 必须带 `sop_id`；
  `manual` 可不带，表示由条线专家执行）、`sop_id?`、`schedule?`、`steps[]`。
- `workflows[].schedule`（仅 `run_mode=scheduled` 可带）：`{kind: "daily"|"every_n_days", time: "HH:MM",
  runner: "sop"|"cron", days?, anchor?}`。`every_n_days` 需 `days>=1` 与起始日 `anchor`（YYYY-MM-DD，按
  日历日计算，每 `days` 天一次）；`runner=sop` 由 `scripts/business_line_schedule.py`（用户 crontab 每
  分钟）到点启动 SOP 并发 Niji 对话框提醒，`runner=cron` 只作页面展示（该工作流由独立 crontab 行执行）。
  `world/business.py` 会据此计算 `next_run` 并投影到 Niji APP 业务线页显示定时时间与下次触发时间。
- `steps[]`：`id`、`name`、`skill`、`kind`（`script`/`agent`/`approval`）、`acceptance`；
  对外动作必须是 `kind: "approval"` 且 `approval: true`；绑定 SOP 时 `sop_node` 对应
  `knowledge/sops/<sop_id>.json` 里的节点 id（世界页据此映射真实运行进度）。
