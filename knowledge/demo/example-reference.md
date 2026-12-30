---
title: 示例参考 · 可移植技能包结构
type: reference
status: active
domain: demo
tags: [demo, reference, skills]
updated: 2026-12-30
source: knowledge/demo/example-reference.md
---

# 示例参考：可移植技能包结构

一个可移植 skill 目录通常包含：

- `SKILL.md`：说明与用法（唯一必读入口）
- `manifest.json`：名称、版本、依赖、检查命令
- `scripts/`：可执行脚本
- `evals/`：冻结的评估用例（可选）
- `references/`：参考文档（可选）

规则：技能拷走目录即可独立运行，不在运行时读取本目录或外部项目源码。
