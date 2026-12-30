# AGENTS.md — 任何 AI 进入本仓库的第一份文件（跨 harness 通用）

> 本文件是红线与启动链的仓库内说明；最高优先级规则以 `CONSTITUTION.md` 为准。

## 这是什么项目

open-worlddive（Open Worlddive / 开放世界工作台）：个人 Agent 陪伴工作台 =
**知识库规范（knowledge/ + docs/）+ 可执行代码（skills/*/scripts + runtime/）+ 实验仪器（evals/ 冻结考卷）
+ 证据链（evidence/）**。一个能感知与操作现实设备的 Agent（Niji Phone）、可移植技能包与自进化评估闭环，
以及一个任何 Agent 都能接入的虚拟世界。

## 启动链（新会话必做）

0. **必读 `CONSTITUTION.md`（世界宪章）+ `DIRECTORY.md`（目录法）**：P0 红线 + P1 方法论 +
   P2 世界规则；目录/数据/知识库的存放规则。任何 agent 进入先读；新建目录前跑
   `python3 scripts/layout.py check`，用 `scaffold` 建，不得手搓。
1. 读 `CHANGELOG.md` / `ROADMAP.md`（公开版进度与路线）
2. 按任务分流：技能线 → `skills/<domain>/<skill>/SKILL.md`；设计全文 → `docs/ARCHITECTURE.md`；
   知识库格式与示例 → `knowledge/README.md` / `knowledge/demo/`
3. 可选自检：`python3 scripts/layout.py check`、`./scripts/wb skill validate`、`./scripts/wb sop validate`

## 协作约定

1. **真实可回查**：不编造数据、成长或经历；结论必须回到 trace / EV / scoreboard / 证据。
2. **研究先行**：定义 → 拆解 → 调研 → 方案 → 执行 → 观察 → 回流 → 复盘；30 分钟卡壳就转调研。
3. **小步提交**：每个环节可回滚、可审计；行为变更在 `CHANGELOG.md` 留痕。
4. **自包含**：运行时零外部依赖；技能拷走目录即用；skill 执行时不读取 `knowledge/`。

## 红线（完整优先级见 `CONSTITUTION.md`）

- **运行时完全自包含**：外部项目只作研究与素材参考，能力必须在本仓内实现（skill）
- AIGC 标注不打折；不编造虚假人味叙事；不假互动刷量；不买粉不互赞群
- 技能零平台依赖（拷走目录即全部）；动画/证据必须绑真实 trace（假繁荣零容忍）
- 评估门禁未建好的技能，闭环只采集不合入（retained gain 铁律）；`evals/` 冻结谁也不许动
- 不公开个人隐私、凭据、私有网络配置或内部运营数据

## 外设与环境（示例，按需替换）

- 手机自动化（`skills/hardware/phone-use`）需要一台 Android 设备与 adb；地址与连接方式请通过环境变量或本地配置提供，
  不要把真实设备序列号、局域网地址或私有网络域名提交进仓库。
- 网络代理类环境变量可能劫持 localhost，调用本地 gateway 时注意绕过。
- 会话数据存放在 `.agent/`（默认 gitignored，原始会话不入 git）。

## 已知大坑速查

http_proxy 劫持 localhost · `pkill -f` 自匹配 · Edit old_string 带尾换行会吞行 ·
sqlite 跨线程要 `check_same_thread=False` · merge_scores 字段白名单（新字段不透传） ·
正则切片坐标写循环会死循环
