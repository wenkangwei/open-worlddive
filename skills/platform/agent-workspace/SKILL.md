---
name: agent-workspace
description: 项目内 agent 会话与状态工作区（./.agent/）：记录角色/业务 agent 的对话轮次、归一化 Claude Code transcript、按会话导出训练数据（jsonl/chatml/sharegpt），供复盘、训练与迁移到新 agent 框架。当需要落盘 agent 操作会话、导出对话历史、查看会话清单或迁移 agent 时使用。
---

# agent-workspace · 项目内 agent 工作区

一句话：**所有接入本项目的 agent，其会话历史落在 `./.agent/`——过程数据本地化，
训练/迁移格式标准化；知识结论仍写 `knowledge/`。**

## 目录约定（详见 `.agent/README.md`）

```
.agent/
├── registry.json
├── claude-code/<session-id>/{transcript.jsonl, meta.json, turns.jsonl}
└── <agent-id>/{sessions/<session-id>.jsonl, state.json}
```

- 原始会话 **不入 git**（根 `.gitignore` 排除 `.agent/*`，只保留 README/registry）。
- 可能含 token/PII：导出前脱敏；训练文件放 `.agent/data/`（同样 gitignored）。

## 用法（Python 标准库）

```bash
python3 scripts/agent_ws.py init --id niji --kind persona --desc "霓霓角色 agent"
python3 scripts/agent_ws.py start --agent niji
python3 scripts/agent_ws.py append --agent niji --session <sid> --role user --content "在吗"
python3 scripts/agent_ws.py append --agent niji --session <sid> --role assistant --stdin < reply.txt

python3 scripts/agent_ws.py list                 # 所有 agent 的会话清单
python3 scripts/agent_ws.py digest --agent niji  # 轮数/字符数/时间范围

python3 scripts/agent_ws.py normalize-claude     # ~/.claude transcript → turns.jsonl
python3 scripts/agent_ws.py export --agent niji --format chatml --out .agent/data/train-niji.jsonl
python3 scripts/agent_ws.py export --agent claude-code --format sharegpt
```

导出格式：`jsonl`（归一化原始行）/ `chatml`（每会话一条 messages 数组）/
`sharegpt`（human/gpt 对话对）。默认跳过 tool 轮次，`--include-tool` 可保留为 system。
归一化会剥离 harness 标签（system-reminder、command 包装等）；导出默认脱敏
（a2aw_/sk-/Bearer/显式 token 字段 → [REDACTED]），`--no-scrub` 可关闭。

## 接入方式

| agent | 写入方式 |
|---|---|
| Claude Code（本项目操作 agent） | 项目级 Stop hook 调 `scripts/agent-ws-export.py` 自动复制 transcript |
| 角色/业务 agent（niji、bilibili-ops） | 运行时调用 `agent_ws.py append`；状态写 `state.json` |
| 新框架迁移 | 读 `export --format chatml|sharegpt` 的产物，不依赖本目录布局 |

## 边界

- 不管人格内容（用 `persona-engine`）、不管平台发布（用业务 skill）。
- 不把经营结论写进 `.agent/`：结论 → `knowledge/`，证据 → `evidence/`。

## 验收

- `scripts/self_check.py`：临时工作区内完成 init→start→append→export 全链路与 Claude transcript 归一化。
