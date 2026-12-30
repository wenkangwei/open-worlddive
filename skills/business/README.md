# skills/business/ · 业务域

两层结构：`skills/business/<domain>/<sop-skill>/`（业务域 / 业务 SOP skill）。
公开仓库只放通用示例模板，**不包含**维护者的真实业务 SOP、运营数据或账号素材。

## 示例

| 路径 | 说明 |
|---|---|
| `example/hello-sop/` | 最小 SOP skill 模板：见 `SKILL.md` 与 `references/sop-writing.md` |

## 编写规范

1. 一个 SOP skill 一个目录：`SKILL.md`（步骤 + 门禁）+ `manifest.json`（`kind: "sop"`）+ 可选 `scripts/`、`evals/`、`references/`。
2. 步骤必须可回查：每一步写清输入、动作、验证方式、失败处理。
3. 输出与证据落到 `.agent/data/skills/business/<domain>/<sop-skill>/`，skill 目录内不放运行数据。
4. 新建用 `python3 scripts/layout.py scaffold --domain business/<domain> --name <skill> --desc "..." --kind sop`。
