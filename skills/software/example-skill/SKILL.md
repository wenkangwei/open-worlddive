---
name: example-skill
description: Minimal portable skill template (SKILL.md + manifest.json + scripts).
---

# Example Skill（示例模板）

> 通用可移植 skill 的最小结构示例；拷贝本目录即可在任何 harness 使用。

## 用法

```bash
python3 scripts/hello.py --name world
```

## 结构

- `SKILL.md`：说明与用法（本文件）
- `manifest.json`：名称、版本、依赖、检查命令
- `scripts/`：可执行脚本

## 约束

- 运行时不读取 `knowledge/` 或外部项目源码
- 运行数据写到 `.agent/data/skills/<同路径>/`，不写入 skill 目录
