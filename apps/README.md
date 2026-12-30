# apps/ · 可交付产品

这里放独立 App（Android/桌面/CLI 产品），与 `skills/` 分开：

- **不是 skill**：不要求 SKILL.md/manifest；不放进 skills 域。
- **代码/资源**：App 源码、构建脚本、UI/角色资源引用。
- **运行数据**：仍走 `.agent/data/` 或 App 自身用户数据目录，不写仓库。
- **知识/规范**：设计规范、状态机、接口放 App 自己的 `docs/`/`spec/`。

当前：

| App | 状态 |
|---|---|
| `companion/` | Niji Phone P0 骨架（气泡状态机 + PC/Tailscale 连接规范） |
