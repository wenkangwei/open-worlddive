---
name: hello-sop
description: Minimal SOP skill template showing the step / verify / evidence contract.
---

# Hello SOP（示例模板）

> 这是通用示例，不含任何真实业务数据。照着改成你自己的 SOP skill。

## 输入

- `topic`：本次任务主题（字符串）

## 步骤

1. **准备**：在 `.agent/data/skills/business/example/hello-sop/` 下创建本次运行目录。
2. **执行**：运行 `python3 scripts/run.py --topic "<topic>" > out.json`。
3. **验证**：检查 `out.json` 含 `topic`、`steps`、`ok` 三个字段且 `ok` 为 `true`。
4. **留证**：把 `out.json` 复制到运行目录的 `evidence/`。

## 失败处理

- 脚本退出码非 0：记录命令与 stderr，停止，不编造结果。

## 参考

- SOP 编写规范：`references/sop-writing.md`
