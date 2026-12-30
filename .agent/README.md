# .agent/ · 项目内 agent 工作区

本目录是本项目**唯一**的 agent 会话与状态落点（Claude Code 的 `~/.claude/` 之外再存一份）。
目的：会话历史留在项目内，后续可直接用于训练模型、复盘或迁移到新的 agent 框架。

## 目录结构

```
.agent/
├── registry.json                  # agent 清单（id/kind/描述）
├── workspaces/                    # 多 agent 分区（companion：<workspace_id>/agents/<agent_id>/workspace/）
├── claude-code/                   # Claude Code 操作会话（Stop hook 自动导出）
│   └── <session-id>/
│       ├── transcript.jsonl       # 原始 transcript（hook 从 ~/.claude 复制）
│       ├── meta.json              # 导出时间/大小/来源
│       └── turns.jsonl            # 归一化后的 user/assistant 文本轮次
└── <agent-id>/                    # 角色/业务 agent（如 niji、bilibili-ops）
    ├── sessions/<session-id>.jsonl
    └── state.json                 # 运行状态（可选）
```

会话行格式（归一化后）：

```json
{"ts": "2026-12-12T18:40:00+08:00", "agent": "niji", "session": "20261212-184000-ab12",
 "role": "user", "content": "...", "meta": {}}
```

## 工具

```bash
# 初始化一个 agent
python3 skills/platform/agent-workspace/scripts/agent_ws.py init --id niji --kind persona --desc "霓霓角色 agent"

# 开会话 / 追加一轮
python3 skills/platform/agent-workspace/scripts/agent_ws.py start --agent niji
python3 skills/platform/agent-workspace/scripts/agent_ws.py append --agent niji \
  --session 20261212-184000-ab12 --role user --content "在吗"

# 查看
python3 .../agent_ws.py list
python3 .../agent_ws.py digest --agent niji

# Claude Code transcript → 归一化轮次（hook 已自动复制，需手动归一化）
python3 .../agent_ws.py normalize-claude

# 训练/迁移导出
python3 .../agent_ws.py export --agent niji --format chatml --out data/train-niji.jsonl
python3 .../agent_ws.py export --agent claude-code --format sharegpt
```

## 隐私与入库规则

- **原始会话默认不入 git**（见根 `.gitignore`）；只保留 README 与 registry。
- 会话里可能含 token、个人信息、平台数据：导出/共享前必须脱敏；不要提交 `.agent/*/`。
  导出默认脱敏（`--no-scrub` 可关）；归一化会剥离 harness 包裹标签。
- 训练导出文件放 `data/`（同样 gitignored），不要放 `knowledge/`。
- 运营结论仍写 `knowledge/` 与 `evidence/`；`.agent/` 只存过程数据。

## 接入约定

- **Claude Code**：项目级 Stop hook（`.claude/settings.json`）在会话结束时
  调用 `scripts/agent-ws-export.py` 复制 transcript；每次 clear/resume 也会触发，幂等覆盖。
- **角色/业务 agent**：运行时调用 `agent_ws.py append` 写轮次；状态写 `state.json`。
- **未来新框架**：优先读 `export --format chatml|sharegpt` 的产物迁移，不直接依赖本目录布局。

## 数据目录（.agent/data）

- 统一运行时数据根：`.agent/data/`（替代旧顶层 `data/`）。
- 配置：`.agent/config.json`（data_dir/sessions_dir/workspace_dir/logs_dir/retention_days/export_format 等）。
- 结构与 skills 镜像：`.agent/data/skills/<domain>/<skill>/...`；共享 runtime/logs/media 在 `.agent/data/{runtime,logs,media}`。
- 多 agent 文件工作区：`.agent/workspaces/<workspace_id>/agents/<agent_id>/workspace/`（`mcp__localfiles__workspace` 默认根）；
  phone-use RSI 数据：`.agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/{knowledge,approval.json,learning/}`。
- 覆盖：环境变量 `WB_DATA_DIR` / `WB_LOGS_DIR` / `WB_SESSIONS_DIR` 优先于 config。
- 原始数据默认 gitignored；`.agent/config.json` 与 registry/README 入库。

## 运行时 skill 数据 vs 框架 skills

- `skills/`：**唯一正式技能源码**（SKILL.md + manifest/scripts/evals/subskills），共享、git 版本化、可被 skill_index/registry 装载；
  Niji 不能直接用文件工具改它。
- `.agent/data/skills/<同路径>/`：运行数据镜像，**不是第二份 skill**；例：
  - `hardware/phone-use/agents/<workspace_id>/<agent_id>/knowledge/`：RSI 经验/草案/审批/学习事件（按 agent 分区）
  - `hardware/phone-use/notify-queue/queue.sqlite`：设备级共享队列
- `.agent/workspaces/<workspace_id>/agents/<agent_id>/workspace/`：agent 私有文件沙箱；里面写的 `SKILL.md`
  （如 Niji 的 `bilibili-benchmark/SKILL.md`）只是工作区草稿/产物，不自动进入 `skills/` 或 `phone_skill` 索引。
- 晋升路径：草案 → 人工/仓库侧审核（risk 定级、步骤校验、验证）→ `skills/hardware/phone-use/subskills/<name>/`
  （`phone_kb.py promote-draft --confirm`，记录 origin workspace/agent）→ `skill_index.py build`。
  框架 skills 与 agent 草稿默认分离，靠显式审核/合并治理，避免时间久了自动分叉污染正式技能。

## 数据契约

- 运行数据：`.agent/data/{skills,runtime,logs,media,cache,exports}`；cache 可删，exports 可迁移。
- 凭据：`.agent/secrets/`（0700，token 0600）；备份：`.agent/backups/`。
- 路径优先级：`--data-dir`/`WB_DATA_DIR` 等环境变量 > `.agent/config.json` > 默认。
- 命令：`python3 scripts/agent_data.py init|path|check|stats|backup|prune`。
- 产物生命周期：`python3 scripts/artifact_lifecycle.py scan|list|plan|prune --apply`（优先级/标签/pin、摘要→gzip 归档→删除；默认 dry-run）。
- retention：logs 30d、cache 7d、backups 30d、exports 180d、raw 150d（config 可改；media 默认 90d、attachment 365d）。
