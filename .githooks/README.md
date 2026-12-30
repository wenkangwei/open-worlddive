# Git hooks

启用（一次）：

```bash
git config core.hooksPath .githooks
```

pre-commit 会运行 `python3 scripts/layout.py check`，目录不合规拒绝提交。
