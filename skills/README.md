# skills/ · 技能域索引

> 必读规范：根 `DIRECTORY.md`；机器校验：`layout.json` + `python3 scripts/layout.py check`。

| 域 | 模型 | 说明 |
|---|---|---|
| `business/` | 两层：`<domain>/<sop-skill>/` | 业务域（公司/业务）下的 SOP skill 集合 |
| `platform/` | 一层：`<skill>/` | 平台框架：world/agent/治理/进化/世界引擎 |
| `software/` | 一层：`<skill>/` | 通用软件/agent 能力 |
| `hardware/` | 一层：`<skill>/` | 设备能力 |

## 一个 skill 目录里有什么

允许：`SKILL.md`、`manifest.json`、`scripts/`、`evals/`、`evidence/`、`references/`、
`packs/`、`experience.md`、`subskills/`。
禁止：`data/`、`logs/`、`*.sqlite`、`*.log`、`sessions/`、`runs/`。

## 新建

```bash
python3 scripts/layout.py check
python3 scripts/layout.py scaffold --domain platform --name my-skill --desc "..."
python3 scripts/layout.py check
```

业务域示例：`--domain business/niji-studio --name character-creation --kind sop`
