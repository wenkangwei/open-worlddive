# 项目目录法（必读）

> 与 `CONSTITUTION.md` 同级的必读文档；任何 agent 在新建目录/文件前先读本文件。
> 机器可读版本：`layout.json`；强制校验：`python3 scripts/layout.py check`。
> 最后修订：2026-12-25。

## 0. 硬规则

1. **不新增未注册目录**；新 skill/目录用 `scripts/layout.py scaffold` 生成，或先更新 `layout.json`。
2. **skill 目录不放运行数据**；数据去 `.agent/data/skills/<同路径>/` 或 `.agent/`。
3. **知识库文件是唯一事实源**；运行数据、日志、会话不进 `knowledge/`。
4. **提交前跑 `layout.py check`**；错误必须修，警告按迁移计划处理。

## 1. 顶层目录

| 目录/文件 | 存什么 |
|---|---|
| `CONSTITUTION.md` | 世界宪章（P0/P1/P2） |
| `DIRECTORY.md` | 本文件：目录法 |
| `AGENTS.md` / `CHANGELOG.md` / `ROADMAP.md` | agent 入口 / 更新日志 / 路线图 |
| `README.md` / `README.en.md` / `CONTRIBUTING.md` / `SECURITY.md` | 项目介绍（中/英）、贡献指南、安全策略 |
| `skills/` | 可执行 skill（代码/考卷/证据/参考知识） |
| `knowledge/` | 知识库规范与 `demo/` 示例条目（Markdown 为 canonical） |
| `.agent/` | agent workspace 根：会话、`.agent/data/` 运行时数据（与 skills 镜像、日志、共享 runtime） |
| `evidence/` | 根级证据链（EV/trace） |
| `apps/` | 可交付产品 App（Android/桌面；不是 skill，不塞进 skills/） |
| `runtime/` / `world/` / `web/` / `adapters/` | 工作台/世界运行时 |
| `site/` | 对外宣传独立站（双语静态页，`build.py` 生成 EN/ZH；可部署 GitHub/Cloudflare Pages） |
| `scripts/` | 仓库级脚本（layout、systemd 等） |
| `docs/` | 架构/愿景全文（中英）、文档索引、架构图 |
| `vendor/` / `tools/` | 外部依赖/工具（vendored，不改源码） |
| `LICENSE` / `LICENSE-docs` / `NOTICE` / `THIRD_PARTY_NOTICES.md` | 许可与第三方声明 |
| `site/` / `wrangler.toml` | 独立站静态页与 Cloudflare Pages 部署配置 |

## 2. skills/ 域模型

`business` 是**业务域两层**；`platform` / `software` / `hardware` 是**通用域一层**。

```
skills/
├── business/                 # 业务域（公司/业务）
│   └── <domain>/             # 业务域，如 niji-studio
│       └── <sop-skill>/      # 业务 SOP skill
├── platform/                 # 平台框架（runtime/agent/治理/进化/世界引擎）
│   └── <skill>/
├── software/                 # 通用软件/agent 能力
│   └── <skill>/
└── hardware/                 # 设备能力
    └── <skill>/
```

**平台框架归属（2026-12-13）**：
- `platform/`：`a2a-world-agent`、`agent-workspace`、`project-lifecycle`、`self-evolve`、`universe-forge`
- `software/`：`persona-engine`（通用人格/表达引擎）
- `hardware/`：`phone-use`
- `business/`：公开版只保留 1–2 个通用示例 SOP skill（不含真实业务数据），格式为 `skills/business/<domain>/<sop-skill>/`

### skill 目录内容

允许：`SKILL.md`、`manifest.json`、`scripts/`、`evals/`、`evidence/`、`references/`、
`packs/`、`experience.md`、`subskills/`（套件型 skill 的子 skill）。
**禁止**：`data/`、`logs/`、`*.sqlite`、`*.log`、`sessions/`、`runs/`。

## 3. 数据目录（与 skills 镜像）

```
.agent/data/
├── skills/
│   ├── business/<domain>/<sop-skill>/...
│   ├── platform/<skill>/...
│   ├── software/<skill>/...
│   └── hardware/<skill>/...
├── runtime/          # gateway/sop/scoreboard 等共享运行时
├── index/            # 可重建检索索引（knowledge.db 等，随时可删重建）
├── logs/
├── media/            # 大文件/成片
├── cache/            # 可重建，随时可删
└── exports/          # 训练/迁移导出
```

`.agent/secrets/`（0600）放凭据，`.agent/backups/` 放备份；两者都不进 data。

- skill 产出的运行数据（采集、日志、截图、成片、runs）→ `.agent/data/skills/<同路径>/`。
- 共享运行时（sop.sqlite/scoreboard.sqlite）→ `.agent/data/runtime/`；cache/exports 可重建/导出。
- 路径优先级：`--data-dir`/`WB_*` 环境变量 > `.agent/config.json` > `.agent/data` 默认；用 `scripts/agent_data.py` 管理。
- agent 会话/workspace → `.agent/`，不混入 data/skills。

## 4. knowledge/ 规范

- Markdown + YAML frontmatter 是唯一事实源；目录 `README.md` 作索引。
- 公开仓只包含 `knowledge/README.md`（格式与检索规范）与 `knowledge/demo/`（自制示例条目）；维护者的个人知识库不随公开仓分发。
- 若要扩展知识子目录，请同步更新 `layout.json` 与 `knowledge/README.md`。
- 知识检索与索引脚本（如 `scripts/kb_index.py`）保留在仓库中，索引库位于 `.agent/data/index/` 可随时重建。
- **knowledge 读取时机**：在启动、优化/改造 skill 前、方案拍板前、复盘/排障/对外交流时由人/agent 读取；
  运行期需要的规则在维护时蒸馏进 skill 自身文件（`SKILL.md`/`references/`/脚本/`evals/`），
  skill 执行与独立部署时不读 `knowledge/`。
- 知识 vs skill 自进化：`knowledge/` 跨技能；`skills/.../experience.md`+`evidence/`+`evals/` 是技能自进化；`.agent/data/` 是运行数据。

## 5. 公开版说明

公开仓库为脱敏快照：不含个人知识库、业务 SOP、角色素材与私有配置；`knowledge/demo/` 为示例知识条目。

## 6. 新建目录流程

```bash
python3 scripts/layout.py check
python3 scripts/layout.py scaffold --domain platform --name my-skill --desc "..."
python3 scripts/layout.py check
```

未知顶层目录、skill 内运行数据、business 层级错误 → `check` 报错；迁移遗留 → 警告。
建议接 pre-commit：`git config core.hooksPath .githooks`。
