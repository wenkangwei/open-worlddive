# agent-home

霓霓陪伴 agent 的独立工作目录（gateway 化 P0，2026-12-16）。

- SDK 会话 cwd 指向这里 + `setting_sources=()` → 不加载仓库任何设置/CLAUDE.md/历史
- 霓霓的世界观与行为规则由 persona-engine 渲染后经 system_prompt 注入（见 backend/agent_core.py）
- 工具仅 PocketMCP 白名单；文件工具全部禁用
