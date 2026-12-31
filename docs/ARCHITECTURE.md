# Open Worlddive：自进化 Agent 工作台 · 方案与架构

> 语言：**中文** · [English](ARCHITECTURE.en.md)

版本 v0.6（草案）· 2026-12-06 · 作者：wwk 与 Claude Code 共同调研整理

> v0.6 变更：新增数据模型三节——⑨ 组织模型（城镇=workspace，公司=业务域，部门=SOP，岗位=节点，员工=agent，工具包=技能+MCP+设备；熟练属于岗位）；⑩ 核心数据 schema（evidence/gene/rubric/考题/SOP/trace/manifest/scoreboard 全字段）；⑪ 业务域与类目（三轴分离、准入制、受控词表+蒸馏）。manifest.json 增 mcp 依赖字段。

## 1. 目标与一句话定位

跨 harness（Claude Code / dsh / openclaw / Codex / …）即插即用的标准技能集合 + 知识库 + 数据闭环，让 agent 越用越强；**Open Worlddive 像素世界是它的脸面**（可视化管理面 + 多 agent 协作界面）。

**一句话：runtime 管"变强"，世界管"看见与协作"，技能（SKILL.md）是贯穿一切的通用货币。**

## 2. 最高设计原则：技能零平台依赖

**任何技能拷贝到任何 agent 上即可独立工作；对本平台框架不存在任何必要依赖。**

- 硬件技能自带连接代码；进化记忆（经验/badcase/trace/考卷）全在技能目录内
- self-evolve 只需要 git + python3 标准库 + 一个能跑脚本的 harness
- 解耦的是平台，携带的是规范（标准技能包格式）；技能间允许重复，可移植性 > 去重
- 平台对技能只做**观察者**（执行 manifest 的 `check` 入口）；技能永不反向调用平台

可移植三单元：单技能目录（技能+全部记忆+考卷）｜self-evolve（进化能力）｜knowledge/（跨技能公共知识）。

## 3. 数据治理维度（唯一划分维度）

**按治理角色分层 = 写入权 × 信任门槛**（业界同构：medallion 分层、MLops held-out、ISO 质量体系、agent 记忆系统）：

| 治理角色 | 落点 | 写入权 | 信任门槛 | 业界对应 |
|---|---|---|---|---|
| 原始层 | skills/*/evidence/traces/ | 机器只追加 | 无 | bronze/raw |
| 证据层 | skills/*/evidence/entries/ | 机器写入 | eval 门禁 | Mem0/EvoScientist 记忆 |
| 策展层 | knowledge/{kb,rubrics,sops,taxonomy,domains} + SKILL.md | 人工为主 | 人工审核 | gold/curated、wiki、ISO 质量标准 |
| 仪器层 | skills/*/evals/ | 一次性定义 | **冻结** | held-out test、benchmark |

治理规则一句话：**人写教材和标准，机器拿教材干活、把证据写进错题本（过考卷才准写），考卷冻结谁也不许动。**

## 4. 现有资产各就各位

| 资产 | 现状 | 角色 | 接入方式 |
|---|---|---|---|
| **runtime**（`runtime/src/workbench/`） | 技能注册表 / SOP DAG / gateway / CLI | 运行时核心（本体） | 本体 |
| **世界层**（`world/` `web/` `app.py`） | FastAPI+Canvas；四镇地图、工厂=五工位 DAG、工坊/图书馆/银行/悬赏榜、语音 | **世界层**：可视化 + 协作界面，只投影不存状态 | 只依赖 gateway HTTP API |
| **Niji Phone**（`apps/companion/`） | Android 悬浮气泡/角色 + PC bridge + 硬件技能 | 具身伴侣 App | `phone-use` 等 skill |
| **computer use**（harness 内置） | 现成 | 不自研不包装 | manifest 声明 |
| **remotion**（开源） | React 编程式视频引擎 | media 类技能执行引擎 | 技能脚本依赖（可选） |
| **AIHOT**（KKKKhazix/AIHOT） | 采集→两次独立评分→聚簇→成刊；SelectBench | **趋势研究闭环骨架参考** | 换信源与标准 |
| **EvoScientist** | 链接知识图谱 + autoskills + Evolution Manager | 证据层形态参考（图证记忆）；闭环即技能先例 | 形态借鉴 |

## 5. 设备观：设备厂

**旧手机/树莓派是连接并影响现实世界的工具厂。** agent 安装硬件技能（自带连接代码）即领工具，去观察与执行，观察数据回流入技能 evidence/（含图证）。世界"设备厂"显示可用工具 = 平台执行 manifest `check` 入口（观察者）。领用登记、归还 TKN 结算；树莓派只做工具端（SSH 网关），不装 runtime。

## 6. 总体架构

```
┌─────────────────────────── 产品入口层 ────────────────────────────┐
│  像素世界(浏览器/手机·Tailscale)     harness 技能         wb CLI    │
│  看/点/审批/协作(脸面)           agent 干活(手脚)      运维入口      │
└──────────┬───────────────────────┬──────────────────┬────────────┘
           │ REST+SSE 投影/指令      │ SKILL.md          │
┌──────────▼───────────────────────▼──────────────────▼────────────┐
│              runtime 服务平台（Python/FastAPI，仅三件）             │
│    registry(技能索引/同步/check探测)  SOP引擎(DAG调度+事件)          │
│    gateway(能力档案/SSE 事件流 —— 世界唯一数据出口)                  │
└──────┬────────────────────────┬───────────────────────┬──────────┘
       │ adapters                │ bridges                │
┌──────▼──────────┐   ┌─────────▼──────────────┐   ┌──────▼───────────┐
│ Claude Code     │   │ TCS（任务权威·只读→双向）│   │ 技能自含连接代码    │
│ dsh / openclaw  │   │ 飞书（消息通道）         │   │  手机（adb）       │
│ Codex           │   │ AIHOT（信源流水线参考）   │   │  树莓派（SSH）     │
└─────────────────┘   └────────────────────────┘   └──────────────────┘
数据：技能包自含记忆（experience/evidence/evals） · knowledge/ 跨技能共享 · data/scoreboard
```

## 7. 目录架构（monorepo）

```
agent-workbench/
├─ ARCHITECTURE.md  VISION.md  README.md
├─ runtime/                        # 仅服务平台（Python/FastAPI）
│  └─ src/workbench/
│     ├─ registry.py               #   技能索引 + manifest 校验 + adapters 同步 + check 探测
│     ├─ sop.py                    #   SOP DAG 引擎（读 knowledge/sops/*.json）
│     ├─ gateway.py                #   FastAPI：能力档案 / SOP 执行 / SSE（世界唯一出口）
│     └─ bridges/                  #   tcs.py · feishu.py · aihot.py
├─ skills/                         # 全部自包含，零平台依赖（内部结构见 §8）
│  ├─ hardware/                    #   phone-use（含 adb）· raspberrypi-use（含 SSH）
│  ├─ software/                    #   self-evolve · trend-research · team-collab
│  │                               #   · comms-feishu · video-editing
│  └─ business/                    #   content-marketing · film-editing · account-marketing · finance
├─ knowledge/                      # 跨技能共享知识库（策展层，人工为主）
│  ├─ kb/                          #   教材：公共事实与方法
│  ├─ rubrics/                     #   共享评估标准（知识）
│  ├─ sops/                        #   业务 SOP = DAG spec（JSON）
│  ├─ domains.yaml                 #   业务域注册表（§11）
│  └─ taxonomy/vocab.yaml          #   受控词表（§11）
├─ adapters/                       #   claude-code/ · agents-dir/ · dsh/ · codex/
├─ apps/
│  └─ world/                       #   Open Worlddive（git submodule）
├─ data/                           #   scoreboard.sqlite · ledger.sqlite · tokens（0600）
└─ docs/
```

## 8. 技能包格式（标准 SKILL.md 向下兼容扩展）

```
skills/<group>/<name>/
├─ SKILL.md          # 方法论本体（进化产物，版本化；含「先调研后动手」纪律段）
├─ experience.md     # 已验证 gene 列表（"会了什么"）
├─ references/       # 沉淀的模板/案例
├─ scripts/          # 可执行脚本；硬件技能的连接代码在此
├─ manifest.json     # 依赖声明（tools/mcp/devices/env）+ check 入口（可选）
├─ evals/            # 冻结考卷：train.jsonl + test.jsonl + judge.py
└─ evidence/         # 进化原始记录
   ├─ entries/       #   证据条目（成功经验 + badcase，带图证/trace/置信度）
   └─ traces/        #   使用记录 jsonl（append-only）
```

## 9. 组织模型：城镇即 workspace（世界↔现实映射）

**静态组织架构 + 动态干活**两层；坑（岗位）固定，萝卜（agent）可换：

| 世界实体 | 数据实体 | 说明 |
|---|---|---|
| 城镇 | workspace | 用户空间：成员、权限、账本 |
| 公司 | 业务域 domain | owns：SOP、rubric、指标、账本账户 |
| 部门 | SOP 工作流 | 一条业务线（DAG spec） |
| 岗位/工位 | SOP 节点（station） | 能力需求：skill+action+toolbelt+验收 |
| 员工 | agent 上工（assignment/node_run） | agent_identity = harness + token + 能力档案 |
| 工具与手册 | 技能包 + MCP 插件 + 软硬件设备 | 手册=SKILL.md，工具=scripts/mcp/设备 |
| 订单/悬赏 | job / bounty | 悬赏=公开招募的 job，技能门槛=任职资格 |
| 图书馆 | knowledge/kb+sops | — |
| 档案馆 | evidence（含图证） | — |
| 研究所 | scoreboard + rubrics | 分数曲线 |
| 设备厂 | 硬件技能 + check 状态 | — |

**熟练属于岗位，不属于员工**：进化记忆写在技能包里，新 agent 接手岗位即继承全部经验（新员工秒变熟练工）；员工流失不损失组织记忆。技能等级门槛=岗位任职资格，跨镇顶班=外包。

**权威分离**：每个世界实体要么携带 runtime 真实 ID（投影），要么标 `sim:true`（居民闲逛/想法气泡等纯演示）——sim 数据永不回流为真（"假繁荣零容忍"的 schema 执行）。

## 10. 核心数据 schema

字段设计四刻意点：**枚举优先**（闭环按字段分流）· **claim 紧凑+正文叙述分离**（机器读 frontmatter，人读正文）· **反例字段强制**（防附和落进 schema）· **ID 前缀分域**（EV/G/T/RUB/SOP）。

### 10.1 证据条目 `evidence/entries/EV-*.md`（闭环原子）

```markdown
---
id: EV-20261206-143012-face-cover
skill: video-editing
domain: content-marketing            # 必填枚举（业务域）
platform: douyin                      # 可选受控枚举
stage: 制作                           # 可选受控枚举
kind: success | badcase | guardrail-candidate | observation
claim: 封面用人脸+大字，完播率更高       # 一句话结论（gene 候选）
confidence: 0.6
verified: false                       # 过 test 门禁后置 true
trace: traces/2026-12-06-143012.jsonl # 必填溯源
figures: [figs/001-cover-compare.png] # 图证本体（一等公民）
created: 2026-12-06T14:30:12+08:00
expires: 2027-03-06                   # Pruner 依据，默认 90 天
tags: [封面]                          # 自由主题标签（受蒸馏治理）
---
现象→数据→结论（含适用边界）→
反例：未观察到反例；横屏场景未测试      # ★必须写，没有就写"未观察到"
```

### 10.2 gene（experience.md 条目）

```markdown
- id: G-003
  if: 任务含"封面"且 platform ∈ [douyin, xhs]
  then: 使用人脸+大字模板（references/cover-face.md）
  because: EV-20261206-143012-face-cover     # 出处必填，无出处 gene 不存在
  added_in: v2
```

### 10.3 rubric（knowledge/rubrics/*.md，评估标准=知识）

```yaml
id: RUB-video-editing-completion
skill: video-editing
metric: completion_rate
target: "≥ baseline + 5%"           # 合入门禁线
judge: scripts/judge.py#completion  # 可执行判分器引用
```

### 10.4 考题（skills/*/evals/test.jsonl 每行，仪器层）

```json
{"id":"T-001","input":{"brief":"45s 抖音竖屏","assets":["a.mp4"]},
 "expect":{"min_completion_rate":0.6,"must_contain":["hook<3s"]},"timeout_s":300}
```

### 10.5 SOP spec（knowledge/sops/*.json，含岗位工具包）

```json
{"id":"SOP-content-marketing-weekly","domain":"content-marketing","name":"周更视频产线",
 "schedule":"mon 09:00","budget_tkn":50,
 "nodes":[
   {"id":"n1","station":{"skill":"trend-research","action":"collect_week",
     "toolbelt":{"mcp":["feishu-mcp"],"tools":[],"devices":[]}},
    "acceptance":"产出 ≥20 条候选"},
   {"id":"n2","station":{"skill":"video-editing","action":"edit",
     "toolbelt":{"mcp":[],"tools":["remotion"],"devices":[]}},
    "deps":["n1"],"acceptance":"过 RUB-ctr 判分"}]}
```

### 10.6 其余小模型

- trace 行：`{ts, skill, action, harness, run_id, sop_run?, outcome: done|fail, tokens, summary, artifacts[]}`
- manifest.json：`{name, version, requires:{tools, mcp, devices, env}, check:{cmd,timeout}, provides[], domains[]}`
- scoreboard.sqlite：`skill_version(skill, version, commit, test_score, cost, eval_run, created)` + `eval_run(id, skill, started, passed)`
- ledger.sqlite（TKN 账本，只追加）：`{ts, from, to, amount, reason, ref_id}`

## 11. 业务域与类目（三轴分离，防类目爆炸）

| 轴 | 是什么 | 数量 | 治理 |
|---|---|---|---|
| 能力域 | 技能自然属性（hardware/software/business 目录） | 固定 3 | 目录结构 |
| 业务域 | 生意上下文（=世界建筑）：拥有 SOP/rubric/指标/账本 | 封顶 ≤9，起步 4 | 准入制+退役制 |
| 类目 | 知识检索维度 | 不建树，建"面" | 受控词表+蒸馏 |

**业务域准入四件**：≥2 个具体 SOP 规划 + 1 个 rubric + 专属指标 + 与现有域不重叠说明。退役：90 天无 sop_run 转 dormant（建筑变灰）。技能与域**多对多引用**（manifest.domains），不复制。

**类目 = 3 固定面 + 1 自由标签**：domain（引 domains.yaml）、platform（≤20 受控值）、stage（流程阶段固定 5 个：采集/制作/分发/运营/复盘）、tags（自由主题）。组合过滤替代树查找。

**防不可控四机制**：① 新域/新面=显式配置变更（人工审）② 封顶（域≤9、面≤20、活跃标签≤50）③ 蒸馏（Pruner 并冷门标签进别名表）④ 世界可视化（域数=建筑数，类目规模=看得见的城市规划）。

## 12. 进化机制：两段式记忆 + self-evolve 闭环

### 12.1 两段式记忆

| | 第一段：即时草稿 | 第二段：门禁进化 |
|---|---|---|
| 触发 | 每次任务结束立刻 | self-evolve 定期（`wb loop tick`） |
| 做什么 | trace → 追加草稿条目（unverified+置信度） | 审草稿 → 蒸馏 gene → **evals/test 验证：带/不带 gene 对比，分高才收** |
| 写到哪 | evidence/entries/（只追加） | experience.md + 必要时改 SKILL.md → commit 新版本 → scoreboard |
| 护栏 | 只追加、置信度、数量上限、Pruner | 考卷冻结、一轮一改、泄漏审查 |

**记住 = 注入**：技能触发时 SKILL.md + experience.md 进 context；多了按任务检索 top-k。**badcase 三步**：记 failure 条目（图证+trace）→ guardrail gene → 重大固化 SKILL.md。

### 12.2 self-evolve 四步（RSI 即技能）

`collect → distill（含图证候选）→ evaluate（跑 evals/test 对比基线）→ merge（过 retained-gain 门禁才 commit + 记 scoreboard）`

防线：一轮一假设一处改动 · 编辑预算上限 · 泄漏审查 · 条目必挂 trace 与图证 · 进化集与评估集不相交 · Pruner · 失败落成 guardrail · 防附和（失败与反对证据等权入档）· git 回滚。证据分级：task < **retained（合入只认）** < improver gain。门禁未建只采集不合入。

## 13. 首个闭环业务工作流：trend-research

流水线（AIHOT 六步骨架）：`采集 → 判重/预筛 → 两次独立评分 → 聚簇/排序 → 成刊(日报) → 消费 → 证据回流`

信源：GitHub trending、awesome-* diff、高星开发者、公众号/X、HN/V2EX。产出①工具机会分析；②**合规向**运营风控知识库（不做对抗检测）。成刊：日报推飞书 + RSS/llms.txt。自我闭环：精选命中率为评估指标，SelectBench 式校准。

## 14. 产品形态

1. **像素世界（主入口）**：镇=workspace；工厂=真实 SOP 动画；研究所=分数曲线；档案馆=证据图证；设备厂=工具；悬赏榜/审批/语音会议。
2. **harness 技能（手脚）**：adapters 同步，即插即用。
3. **`wb` CLI**：skill list|sync · sop run · eval run · loop tick。
4. **设备节点**：手机/树莓派=设备厂工具。

目标用户：阶段 1-2 单人；阶段 3 小圈子（Tailscale）；公网 SaaS 不在范围。

## 15. Agent 自知纪律（写进 SKILL.md 模板与开发守则）

啰嗦→输出预算制｜表层理解→复述需求、歧义先问｜没调研就跑→先查证后动手（SKILL.md 必填「调研步骤」）｜附和→反例优先、冲突明说（sycophancy 68% 实验佐证）｜幻觉→引用可验证来源、不确定标"未验证"、门禁即防线。

## 16. 开发与迭代原则

技能零平台依赖（最高）｜runtime 唯一权威、假繁荣零容忍｜门禁不开不回写｜纵向切片优先｜一轮一改｜接优于建｜先定义失败再上线｜数据即代码｜安全分级（公网前真鉴权、运营合规向）｜每阶段有退役条件｜自知纪律优先。

## 17. 实施路线

- **阶段 0**：monorepo init；合并两份 Open Worlddive 检出；submodule 挂载。
- **阶段 1**：registry + adapters(claude-code/agents-dir) + self-evolve；切片 trend-research 全链（先 GitHub trending + awesome diff）。
- **阶段 2**：gateway + 工坊/图书馆/工厂/设备厂桥接（单用户单镇）；phone-use 并行。
- **阶段 3**：分镇注册、真鉴权、能力目录、审批、TKN 结算真实化、增量推送；TCS 双向；四公司镇演示数据迁移为 domains.yaml 首个真实负载。
- **阶段 4**：研究所/档案馆建筑、scoreboard 上墙、RSI 算法（default+ACE 起步）。
- **硬件线**（与阶段 2 并行）：phone-use → 树莓派 SSH。

## 18. 风险与边界

范围爆炸｜假繁荣（动画不绑 trace 即停用）｜性能（多用户前状态分片+增量推送）｜权限（公网前真鉴权）｜素材版权（generative_agents 仅限演示）｜RSI 防线不齐不上线｜封号风险不可清零（合规向只降概率，微信个人号不作可靠通道）。

## 19. 参考

- AIHOT：github.com/KKKKhazix/AIHOT
- EvoScientist：github.com/EvoScientist/EvoScientist
- penguin-harness：github.com/Prism-Shadow/penguin-harness（RSI 参考；跑分官方自述未复现）
- awesome-rsi：github.com/lobehub/awesome-rsi
- 关键论文：RRSI(2609.24972) · SkillOpt(2605.23904) · ACE(2510.04618) · AWM(2409.07429) · SKILL-KD(2607.28048) · ModularRSI(2609.14857) · Feedback-Free 退化(2611.25534) · Strategy Genes(2604.15097) · SEABench(2609.35596) · Persistent Sycophancy(2607.10526)

## 附录 A：复用仓库清单（2026-12-06 经 GitHub API 逐个验证星数）

**自有实现（本仓库内）**：世界层（`world/` `web/`）· runtime（`runtime/`）· Niji Phone 与 `phone-use` 技能 · remotion 等可选 media 引擎。

**fork 改造（唯一建议真 fork）**：KKKKhazix/AIHOT 11.9k★ → trend-research 发动机（提示词已外置于 industry/prompts/，换信源+换精选标准即可）。

**形态参考（读思路，不拉代码）**：anthropics/skills 204.9k★（技能格式范本+现成技能种子库）· obra/superpowers 333.6k★（技能组织与方法论）· Tencent/WeKnora 38.9k★（检索层，非事实来源）· mem0ai/mem0 70.1k★（记忆提取/遗忘策略）· EvoScientist 5.2k★（图证记忆/autoskills）· penguin-harness 3.4k★（RSI 算法）· The-Pocket/PocketFlow 11.4k★（极简 DAG 参照）· promptfoo 28.1k★（评测形态）。

**直接依赖（pip/npm 级）**：remotion-dev/remotion 77.9k★ · browser-use/browser-use 122.9k★ · Genymobile/scrcpy 156.7k★ · larksuite/oapi-sdk-python 577★ · harry0703/MoneyPrinterTurbo 147.8k★（content-marketing 参考/脚本复用）。

**阶段 3 备用**：google/A2A 26.8k★（跨 harness 协作协议）。**待深查**（phone GUI 智能层）：nanoMuse 3.9k★ · pierridotite/mobile-agent-testers 3.8k★ · Core-Mate/OpenGUI 1.8k★。

**原则性排除**：Airflow/LangChain/Coze 等重框架（违反 runtime 仅三件原则）。**收编纪律**：采纳前查 license（优先 Apache/MIT）。
