---
title: knowledge · 知识库索引与规范
type: index
status: active
domain: root
tags: [knowledge, index, retrieval]
updated: 2026-12-30
source: knowledge/README.md
---

# knowledge/ · 示例知识库与规范

> 目录法见根 `DIRECTORY.md`；本文件说明公开仓库里的知识库格式与检索约定。
> 原则：**Markdown 文件是唯一事实源；SQLite 只做索引；运行数据不进 knowledge。**

## 公开版包含什么

公开仓库只随附 `knowledge/demo/` 下的**自制示例条目**，用于展示格式与检索用法。
维护者的个人知识库（学习笔记、运营记录、案例库、角色设定等）不随公开仓库分发。

```
knowledge/
├── README.md      # 本文件：格式与检索规范
└── demo/          # 示例知识条目（可照着扩展自己的知识域）
```

## 条目格式

- Markdown + YAML frontmatter；每篇一个主题，文件名用小写短横线。
- 推荐字段：`title`、`type`（lesson / case / sop / reference / index）、`status`（active / archived）、`domain`、`tags`（3–6 个）、`updated`、`source`。
- 链接使用相对路径；引用外部资料请注明出处链接。

## 检索

公开版内置轻量检索工具（stdlib + SQLite FTS5）用于演示：

```bash
python3 scripts/kb_index.py build      # 全量重建索引（写入 .agent/data/index/）
python3 scripts/kb_index.py search "关键词"
```

索引库可以随时删除重建；Markdown 始终是事实源。

## 约束

- 运行数据、日志、会话、凭据不得写入 `knowledge/`。
- 不提交含个人隐私、真实账号、私有网络信息或未授权素材的条目。
- 不编造数据或经历；没发生的事不要写进知识库。
