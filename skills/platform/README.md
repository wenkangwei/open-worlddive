# platform/ · 平台框架

与项目平台框架搭建相关的 skill（不是具体业务）：

| skill | 作用 |
|---|---|
| `a2a-world-agent` | Open Worlddive 世界接入/控制 CLI |
| `agent-workspace` | 项目内 agent 会话/训练导出 workspace（`.agent/`） |
| `project-lifecycle` | 项目治理（PMO）：生命周期/门禁/组合/周报 |
| `self-evolve` | 技能自进化闭环：collect→distill→evaluate→merge |
| `universe-forge` | Open Worlddive 实体生成器：org/character/item/event/story/资产 |

运行数据不在这里：`.agent/data/skills/platform/<skill>/`；agent 会话在 `.agent/`。
