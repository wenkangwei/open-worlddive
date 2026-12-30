---
title: 示例教训 · 自动化操作先读状态再动作
type: lesson
status: active
domain: demo
tags: [demo, lesson, automation]
updated: 2026-12-30
source: knowledge/demo/example-lesson.md
---

# 示例教训：自动化操作先读状态再动作

## 背景

在自动化脚本里连续点击或连续输入时，界面还没稳定就发出下一步，容易误点或丢字。

## 教训

1. 每次动作后先读一次界面/状态，确认变化再继续。
2. 动作失败时先回退一步重新读状态，不要连点。
3. 把关键步骤的输出留存到 `.agent/data/` 以便复查。

## 检查清单

- [ ] 是否在每步动作后做了状态校验？
- [ ] 失败时是否有重试上限与停止条件？
