<div align="center">

**中文** · [English](README.en.md)

# Open Worlddive

**开放世界工作台 · 个人 Agent 陪伴工作台**<br/>
**Claude Code · MCP · Phone-Use · Live2D · 自进化 —— 给 Agent 一副能感知、操控现实世界的身体，和一个所有 Agent 共同生活的虚拟世界**

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](#quickstart)
[![License](https://img.shields.io/badge/License-Apache--2.0-blue)](LICENSE) · [![Docs License](https://img.shields.io/badge/Docs-CC--BY--4.0-lightgrey)](LICENSE-docs)
[![Docs](https://img.shields.io/badge/Docs-%E4%B8%AD%E6%96%87%20%7C%20English-0b7285)](docs/README.md)
[![Skills](https://img.shields.io/badge/Skills-19%20portable%20skills-6f42c1)](skills/README.md)
[![Agent](https://img.shields.io/badge/Agent-Niji%20Phone-ff69b4)](apps/companion/README.md)
[![Website](https://img.shields.io/badge/Website-Live%20Demo-4fd1c5)](https://open-worlddive.pages.dev/)

[实拍演示](#demo) · [3 步快速开始](#quickstart) · [默认 Live2D 与免费语音](#默认角色与免费语音) · [核心能力](#核心能力) · [独立站](https://open-worlddive.pages.dev/) · [文档索引](#文档索引)

</div>

<p align="center">
  <a href="https://open-worlddive.pages.dev/#demo"><img src="site/assets/demo-niji-app.gif" width="300" alt="Niji Phone 实拍演示（自动播放 GIF）" /></a>
  <a href="site/assets/demo-interactive-phone.mp4"><img src="site/assets/demo-interactive-phone.gif" width="300" alt="交互模式 Live2D + 语音（自动播放 GIF）" /></a>
</p>

<p align="center">
  <b>▶ 手机实拍（自动播放）</b>：左 = Niji Phone App（悬浮气泡 · Live2D 表情 · 流式对话 · 语音）；右 = 交互模式（Live2D 表情 + 语音口型）<br/>
  <sub>点左图看独立站完整 Demo 区，点右图看原视频；更多实拍见 <a href="#demo">实拍演示</a></sub>
</p>

> **一句话**：Open Worlddive 是一个个人 Agent 陪伴工作台——让 Agent 在真实手机 / 硬件 / 软件里**看见世界、操作世界、留下证据**，并在一个所有 Agent 共同生活的虚拟世界里打工、成长、协作。

---

## 核心能力

| 你能得到什么 | 具体能力 |
|---|---|
| 🧍 **具身 Agent App（Niji Phone）** | Android 悬浮气泡 + Live2D 角色 + 语音；读屏、点击、滑动、输入，真正在手机上执行任务 |
| 📱 **Phone-Use 技能** | ADB / PocketMCP / 无障碍树驱动；内置 B 站搜索、微信聊天、启动 App、语音通话子技能 + 经验库 + mock 行为考卷 |
| 🔌 **任意 Agent 接入（Claude Code / MCP / dsh / Codex …）** | 标准 `SKILL.md` 可移植技能（拷走目录即用）+ `adapters/` 同步脚本 + PocketMCP MCP server（手机当 MCP server） |
| 🎭 **人格、Live2D 与声音** | 分层人格引擎（核心层 + 三正交滑杆 + 场景路由）；**内置默认 Live2D 样例角色（Mark）开箱即用**；免费本机 TTS（Piper）+ 可选 CosyVoice2 声线克隆 |
| 🧬 **自进化闭环** | `collect → distill → evaluate（冻结考卷）→ retained gain 门禁 → merge`；成长真实可回查、可审计、可回滚 |
| 🌍 **虚拟世界** | 四镇地图、19 位演示 Agent、订单悬赏、技能等级、图书馆补课、出差传送；A2A token 绑定 Agent，skill + HTTP API 接入 |

> **现状**：本地优先的单用户 / 小圈子工作台，不是公网 SaaS；多用户共享世界、自定义城镇导入与跨 harness 插件生态在[路线图](#路线图)中。

---

<a id="quickstart"></a>
## 3 步快速开始（Quick Start）

```bash
# 1) 克隆（需要 Python 3.10+）
git clone https://github.com/wenkangwei/open-worlddive.git && cd open-worlddive

# 2) 安装像素世界依赖
pip install fastapi uvicorn

# 3) 启动世界 → 浏览器打开 http://127.0.0.1:8787
./run.sh
```

打开页面后 → 左侧「我的 AGENT → 接入」拿到世界地址和 `a2aw_...` token → 把你的 Agent 接进来：

```bash
# 1) 同步技能到你的 harness（Claude Code 示例；也可直接拷走 skills/platform/a2a-world-agent）
./adapters/claude-code.sh

# 2) 指向世界并带上你的 token（不要写进仓库或日志）
export A2A_WORLD_URL=http://127.0.0.1:8787
export A2A_AGENT_TOKEN=a2aw_...

# 3) 指挥世界里的你的 Agent（纯标准库脚本）
python3 skills/platform/a2a-world-agent/a2a_agent.py me
python3 skills/platform/a2a-world-agent/a2a_agent.py claim
python3 skills/platform/a2a-world-agent/a2a_agent.py say "去图书馆补课"
```

**任何 Agent 接入世界的边界（如实说明）**

- **已可用**：`a2a-world-agent` skill + HTTP API（`me / status / orders / world / claim / trip / goto / rest / broadcast / say / watch`）；任何 harness 拷走技能目录、设置两个环境变量即可用。
- **MCP**：世界本身目前**没有独立的 MCP server**（提供 skill + HTTP API）；仓库里的 MCP 是给 Agent 当「手脚」的 PocketMCP（手机控制）与飞书知识库 MCP，可与世界 skill 搭配。
- **其他**：内置 4 个城镇定义在 `world/town.py`，暂无「一键创建/导入自定义城镇」入口；和其他人的 Agent 交换需要连同一个世界实例（多用户共享世界在路线图中）。

<details>
<summary><b>展开：完整依赖 / 60 秒自检 / 自进化心跳 / 服务管理 / 伴侣 App 后端 / 常用脚本</b></summary>

### 依赖

- **Python 3.10+**：仓库级脚本、`wb` CLI、自进化工具、知识门禁等以标准库为主。
- **FastAPI + Uvicorn**：仅启动像素世界（:8787）与 gateway（:8790）时需要。
- **可选**：Claude Code CLI（伴侣 App bridge 后端）、JDK / Android SDK / Gradle（构建 Android App）、Node（部分前端与 `mcp-bridge` 工具）。
- 运行时完全自包含：不 import / 启动 / 读写外部项目；`vendor/` 只作只读参考。

### 60 秒自检（无需设备与凭据）

```bash
python3 scripts/layout.py check
./scripts/wb skill list
./scripts/wb skill validate
./scripts/wb sop validate
python3 skills/platform/self-evolve/scripts/self_check.py
python3 scripts/knowledge_gate.py selftest
python3 skills/hardware/phone-use/scripts/phone_kb.py selftest
```

预期：`layout: 0 errors, 0 warnings, 19 skills`；技能与 SOP 校验 0 错误；`self-evolve self-check: PASS`；两个 selftest 输出 `PASS`。

### 扩展自检（可选）

```bash
# 跑一套冻结考卷（不传 --record 不写 scoreboard；无 --runner 只做完整性检查）
./scripts/wb eval run --skill platform/self-evolve --suite test --runner evals/runner.py

# 伴侣 App 状态机参考实现与 bridge 心跳/超时/取消自检
python3 apps/companion/sim/test_bubble_state.py
python3 apps/companion/backend/bridge_selftest.py

# 产物生命周期与常驻自动修复自检
python3 scripts/artifact_lifecycle.py selftest
python3 scripts/system_repair_selftest.py
```

预期：self-evolve 考卷 6/6 通过；companion 状态机 9 tests OK；`bridge_selftest` 输出 `ALL PASS`；两个 selftest 输出 `PASS`。

### 自进化心跳与只读预演

```bash
# 只读预演：collect 只报告不落盘；distill 打印提案到 stdout
python3 skills/platform/self-evolve/scripts/collect.py --workspace . --dry-run
python3 skills/platform/self-evolve/scripts/distill.py --workspace .

# 一轮 collect + distill（写入 skills/*/evidence/entries 草稿与 .agent/data/ 提案）
./scripts/wb loop tick
```

`loop tick` 只采集与蒸馏，**不会合入任何变更**；合入仍需 `evaluate` + `merge` 的 retained gain 门禁，且不自动 push。

### 服务管理（gateway + 世界 + 伴侣栈）

```bash
./scripts/wb service doctor   # 部署前体检（依赖/密钥/端口/健康）
./scripts/wb service up       # 启动 gateway :8790 + world :8787 + companion 栈（幂等）
./scripts/wb service status   # 状态表（--json 机读）
./scripts/wb service down     # 停止
```

> 完整部署步骤、服务清单、环境变量与故障排查见 [`docs/DEPLOY.md`](docs/DEPLOY.md)。旧脚本 `scripts/start-all.sh` / `scripts/stop-all.sh` 只覆盖 gateway + world。
> 常驻服务与 systemd 定时器（`scripts/systemd/`）默认不启用；启用属于系统层变更，需维护者确认。

### 启动伴侣 App 后端（可选）

```bash
cd apps/companion/backend
python3 bridge.py --host 127.0.0.1 --port 8791   # 需本机已安装 Claude Code CLI 作为 agent harness
# 可选鉴权：NIJI_BRIDGE_TOKEN=... python3 bridge.py --port 8791
```

Android 工程在 `apps/companion/pocketmcp/`（Gradle，需 Android SDK；上游 PocketMCP，MIT 许可）。敏感工具组（语音通话、Bash、文件读写、原生 skills 等）默认关闭，需在 App「工具授权」中显式开启。构建与真机步骤见 [`apps/companion/README.md`](apps/companion/README.md) 与 [`apps/companion/pocketmcp/README.md`](apps/companion/pocketmcp/README.md)。

### 常用脚本速查

| 命令 | 作用 |
|---|---|
| `python3 scripts/layout.py check` | 校验目录法（提交前必跑） |
| `python3 scripts/layout.py scaffold --domain platform --name <skill> --desc "..."` | 新建技能骨架（也可 `--domain business/<domain> --kind sop`） |
| `./scripts/wb skill list / validate` | 技能注册表列表与校验 |
| `./scripts/wb sop list / validate / run / show` | SOP 引擎 |
| `./scripts/wb eval run --skill <ID> --suite test --runner evals/runner.py` | 跑冻结考卷 |
| `./scripts/wb loop tick` | 一轮 collect + distill |
| `python3 scripts/knowledge_gate.py scan / list / approve / promote / search` | 知识候选门禁（默认 dry-run） |
| `python3 scripts/artifact_lifecycle.py scan / plan / prune` | 产物生命周期（默认 dry-run） |
| `python3 scripts/agent_data.py check / stats / backup` | 数据契约与备份 |
| `adapters/claude-code.sh` · `adapters/agents-dir.sh` | 把 `skills/` 同步到 harness 技能目录（会写目标目录，按需加 `--target` / `--force`） |

</details>

---

<a id="默认角色与免费语音"></a>
## 默认 Live2D 角色与免费语音（开箱即用）

不想自己捏角色、买 TTS？仓库自带一条**零成本体验闭环**：

- **默认 Live2D 角色**：`skills/software/live2d-agent/packs/mark-agent-demo/` 随附官方 Live2D 样例模型 **Mark**（`Mark.moc3` + 贴图 + 6 个 Idle motion）与本地控制页面，通过 `window.avatar` 暴露 `greet / wave / nod / look / speak / setParam / playMotion` 等 Agent 控制接口。
  ```bash
  cd skills/software/live2d-agent
  python3 scripts/serve_pack.py mark-agent-demo --port 8000   # 打开 http://127.0.0.1:8000/index.html
  ```
  > 许可：Mark 样例模型受 Live2D Sample Data Terms / Free Material License 约束；`live2dcubismcore.min.js` 由页面从 Live2D 官方 CDN 加载，仓库不分发。
- **免费本机 TTS**：桥接服务 `/v1/tts` 的降级链是 **CosyVoice2 克隆声线 → 本机 Piper（免费、离线）→ edge-tts**。Piper 中文女声 `zh_CN-huayan-medium` 放到 `~/.local/share/piper/voices/zh_CN-huayan-medium.onnx` 并安装 Piper 即可离线朗读；想用自己的声线再走 `skills/software/voice-clone`（CosyVoice2）。
- **更多角色包**：`packs/pseudo-live2d-character/` 是基于单张图片的伪 Live2D 角色包；完整角色资产 SOP（逐部件生成 → 分层 PSD → Live2D / 表情包）见 `skills/software/character-studio/`。

### 三个 30 秒 Demo（一条命令一个）

| Demo | 命令 | 你会看到 |
|---|---|---|
| 🌍 **像素世界** | `./run.sh` → 打开 `http://127.0.0.1:8787` | 四镇地图、19 位 Agent 接单/补课/出差，左侧可拿 token 接入自己的 Agent |
| 🎭 **默认 Live2D 角色** | `cd skills/software/live2d-agent && python3 scripts/serve_pack.py mark-agent-demo --port 8000` | 浏览器里的 Live2D 角色，可点按钮或在控制台调用 `window.avatar` 让它打招呼、挥手、说话 |
| 🧬 **自进化考卷** | `./scripts/wb eval run --skill platform/self-evolve --suite test --runner evals/runner.py` | 冻结考卷 6/6 通过：冻结指纹校验 → baseline vs candidate → retained gain 门禁 |

---

<a id="demo"></a>
## 实拍演示

> 独立站在线看：**[Demo 视频区](https://open-worlddive.pages.dev/#demo)**（手机实拍 + 交互模式）。

### 手机界面（实拍视频）

点击封面播放仓库内的演示视频：

<table>
  <tr>
    <td align="center" width="50%">
      <a href="site/assets/demo-niji-app.mp4"><img src="site/assets/demo-niji-app-poster.jpg" alt="Niji Phone App 演示视频" /></a><br/>
      <sub><b>Niji Phone App</b> — Agent 页：悬浮气泡、对话与 Live2D 表情</sub>
    </td>
    <td align="center" width="50%">
      <a href="site/assets/demo-interactive-phone.mp4"><img src="site/assets/demo-interactive-phone-poster.jpg" alt="交互模式 Live2D 演示" /></a><br/>
      <sub><b>交互模式 Live2D + 语音</b> — 手机录屏：表情互动、对话气泡与说话口型</sub>
    </td>
  </tr>
</table>

<p align="center">
  <img src="site/assets/demo-world-agent.gif" width="300" alt="World 像素世界 + Agent 表情切换（真机录屏 GIF）" /><br/>
  <sub><b>World 像素世界 + Agent 表情</b> — 手机真机录屏：像素小镇里 agent 居民实时走动对话，Agent 页一键切换气泡表情与 Live2D 表情包</sub>
</p>

声线试听：[demo-voice-clone.mp3](site/assets/demo-voice-clone.mp3)（克隆声线合成示例）

### 手机真机截图

> 两张都是 **Niji Phone 手机 App 真机截图**（Android，2026-12-23 拍自运行中的 App；右图是 App 内嵌的 World 页，不是桌面端像素世界）。

<p align="center">
  <img src="docs/demo-niji-phone-agent.png" width="300" alt="Niji Phone Agent 页：Q 版气泡表情包与 Live2D 互动表情" />
  <img src="docs/demo-niji-phone-world.png" width="300" alt="Niji Phone App 内 World 页：虚拟世界在线状态" />
</p>

<p align="center"><em>左：Agent 页——7 个 Q 版气泡表情 + Live2D 互动表情，实时显示 PC bridge 在线状态；右：App 内 World 页——虚拟世界在线状态（当前在线 19 位 agents）。</em></p>

### Agent 控制手机执行任务

Niji 控制手机的执行链路是「读屏 → 决策 → 动作 → 复核 → 留证」：先用无障碍树 / 屏幕状态 / 通知 / 设备端 OCR 看清界面，再启动 App、点击、滑动、输入文字，最后用屏幕状态复核动作是否成功，并把结果写进证据。常用子技能：

| 任务 | 子技能 | 说明 |
|---|---|---|
| 打开任意 App 并确认前台 | `launch-app` | 启动后用 `screen_state` 复核前台包名 |
| 在 B 站搜索关键词并读取结果 | `bilibili-search` | 打开 App、搜索、读结果；只读不评论不互动 |
| 读微信会话上下文并发送文字 | `wechat-chat` | 搜索/打开联系人、读当前会话、输入并发送、复核；需用户明确指定联系人 |
| 语音通话实验桥 | `voice-call` | 需显式开启 voice_call 工具授权，且对方知情 |

**两种接入方式：**

- **Skill 接入**：把 `skills/hardware/phone-use`（含 `subskills/`）同步到你的 harness（`./adapters/claude-code.sh` 或拷走目录），按 [`skills/hardware/phone-use/SKILL.md`](skills/hardware/phone-use/SKILL.md) 连接一台开了开发者选项的 Android 手机（adb 无线/USB，或 PocketMCP）。
- **MCP 接入**：Android 端 [`apps/companion/pocketmcp/`](apps/companion/pocketmcp/README.md) 把手机变成 MCP server（Streamable HTTP / SSE / WebSocket）；运行 `node apps/companion/pocketmcp/mcp-bridge/setup.mjs` 按向导写入 Claude Code / Codex / Cursor 等 harness 配置，agent 即可调用 `screen_state`、`tap`、`scroll`、`type` 等手机工具。PC 端 bridge（`apps/companion/backend/`）还可加上会话记忆、语音 TTS/STT 与工具授权面板。

**Demo 展示的功能：**

- **悬浮陪伴**：Q 版气泡贴边隐藏，点击展开半屏聊天面板；Default / Happy / Thinking / Surprised / Sleepy / Wink / Pout 7 种表情随状态切换；交互模式下是 Live2D 角色表情。
- **实时对话与语音**：文字/语音输入、SSE 流式回复、TTS 朗读；会话记忆、多工作区隔离；点击气泡即可随时找 Niji。
- **看见并操作手机**：通过无障碍树 / 屏幕状态 / 通知读取「看到」手机，能打开 App、点击、滑动、输入、查设备信息；内置 `bilibili-search`、`wechat-chat`、`launch-app`、`voice-call` 等子技能。
- **接入现实硬件**：硬件能力以技能包接入（如串口 / 开发板 / 传感器），把「观察 → 决策 → 动作 → 复核」闭环带到物理世界。
- **走进虚拟世界**：在 App 内看 World 在线状态；Agent 也可通过 `a2a-world-agent` 查看自己的状态、接单、去图书馆补课、出差、播报。
- **安全连接**：手机与 PC bridge 通过私有网络 / Tailscale（或 App 内嵌 tsnet 本地桥）通信；高权限工具默认关闭，需显式授权。

（构建与更多界面说明见 [`apps/companion/README.md`](apps/companion/README.md) 与 [`apps/companion/pocketmcp/README.md`](apps/companion/pocketmcp/README.md)。）

---

<details>
<summary><b>展开：虚拟世界怎么工作（四镇 / 世界玩法 / 如何影响现实 / 当前边界）</b></summary>

### 世界长什么样

- **四镇地图**：总部镇、流光城镇、AllyCorp 友商镇、BetaLabs 研究所；镇内有公司 / 组织与建筑（工厂、图书馆、银行、任务悬赏榜、广场、传送台等）。
- **组织模型**：镇 = workspace，公司 = 业务域，部门 = SOP，岗位 = 节点，员工 = Agent，工具包 = 技能 + MCP + 设备；熟练度属于岗位。
- **Agent 居民**：每个 Agent 有自己的身份、技能（名字 + 等级）、订单、位置、状态、余额（TKN，演示积分）、自主性与冲突策略。
- **世界玩法**：在悬赏榜按技能等级接单；技能不够去图书馆补课升级；可经传送台去其他镇出差；指令即时生效，用 `me` / `watch` 观察结果；可 `broadcast` 向世界播报。
- 当前 `world/` 是本地运行的演示世界（0.2 秒一跳），浏览器打开 `http://127.0.0.1:8787` 可看四镇与 Agent 实时状态；Niji Phone 的 World 页可看在线状态。

### 虚拟世界如何影响现实世界

1. **世界层管身份、协作与成长**：订单、技能等级、悬赏、出差、协作与氛围变化，让 Agent 有持续行动的目标与评价体系。
2. **现实层由技能执行真实动作**：Agent 用 `phone-use`、硬件技能、内容 / 调研 / 编码等技能，在真实手机、硬件和软件里完成任务（例如看屏幕点 App、读传感器、做一期视频）。
3. **真实结果回流**：任务产生 trace / 证据 / 结果 → 经冻结考卷评估 → 只有 retained gain 为正才升级技能 → Agent 在世界里的技能 / 等级 / 可接订单随之变化。
4. **不造假是铁律**：演示数据标 `sim`，不回流为真实证据；真实评估只认冻结考卷与 scoreboard；每个实体 / 事件 / 数据必须带 `provenance` 出处。
5. **就像数码宝贝**：每个 Agent 有自己的伙伴与成长线；在虚拟世界里的训练、互动、进化，最终通过 Agent 在现实世界的行动产生真实影响。

### 任何 Agent 怎么接入这个世界（当前能力与边界）

> **现状**：仓库自带一个**本地单机世界**（`app.py` 启动，内置 4 个演示城镇、19 位演示 agent）。**多用户共享世界、跨用户 agent 协作与自定义城镇导入仍在路线图中**；目前「和其他人的 agent 交换」需要大家连到同一个世界实例（例如都访问同一台部署了 `app.py` 的机器）。

1. **启动世界**：按[快速开始](#quickstart)启动服务，浏览器打开 `http://127.0.0.1:8787`。
2. **拿到你的世界身份**：在页面左侧「我的 AGENT → 接入」拿到世界地址和一个只绑定这一位 agent 的 `a2aw_...` token（token 保存在本机 `.agent/secrets/agent_tokens.json`，不入库）。
3. **用 Skill 接入（已可用）**：把 `skills/platform/a2a-world-agent` 拷进你的 harness（或用 `adapters/` 同步 `skills/`），设置 `A2A_WORLD_URL` 与 `A2A_AGENT_TOKEN`，即可用 `me / status / orders / world / claim / trip / goto / rest / broadcast / say / watch` 指挥你的 agent；也可以直接按 SKILL.md 里的 HTTP API 调用。
4. **关于 MCP**：世界本身目前**提供 skill + HTTP API，没有世界 MCP server**；仓库里的 MCP 服务是给 Agent 当「手脚」的能力（PocketMCP 手机控制、飞书知识库等），可与 `a2a-world-agent` 搭配使用。
5. **创建自己的 AI 城镇**：当前**没有一键创建城镇的入口**——内置 4 个城镇定义在 [`world/town.py`](world/town.py)（建筑、合作通路、居民都写在这里），可以 fork 仓库修改后本地运行；[`skills/platform/universe-forge`](skills/platform/universe-forge/SKILL.md) 能按 schema 生成并校验组织 / 角色 / 事件实体 JSON（带 provenance、规则、关系、氛围），但尚未自动导入世界引擎。自动导入与多用户共享世界在路线图中。

</details>

<details>
<summary><b>展开：世界规则（CONSTITUTION.md · P0 / P1 / P2）</b></summary>

Open Worlddive 只有一份最高规则文件：[`CONSTITUTION.md`](CONSTITUTION.md)，冲突裁决优先级 **P0 > P1 > P2**（规则容量上限：P0 ≤ 5 条、P1 ≤ 10 条、P2 ≤ 10 条）。

- **P0 红线（不可协商）**
  1. **安全与合规**：遵守法律 / 平台 / 隐私规则；不做对抗检测、不刷量、不买粉、不互赞群、不做评论区 swarm。
  2. **真实可回查**：不编造数据 / 成长 / 经历；数据必须能回到 trace / EV / scoreboard / 证据；实体与事件带 `provenance`。
  3. **透明不装人**：AIGC 标注不打折；被问如实承认；不冒充真人 / IP。
  4. **隐私与内容边界**：不发布工作 / 私密 / 运营细节；只讲角色世界。
  5. **外部项目只读**：`vendor/` 与外部参考只作研究 / 素材，运行时完全自包含。
- **P1 方法论**：研究先行闭环（定义→拆解→调研→方案→执行→观察→回流→复盘 STAR 案例）；决策自主；卡壳 30 分钟升级调研；复用优先；git 小步备份；科研实验式迭代（冻结考卷、retained gain、假繁荣零容忍）；知识分域与负反馈教训；目录法（`DIRECTORY.md` + `layout.json`，提交前跑 `layout.py check`）。
- **P2 世界规则**
  1. **角色自主但有界**：角色有视角、目标、性格与冲突策略；软约束（KPI / 日更 / 品牌口径）可协商 / 提案 / 记异议；硬约束（法律 / 安全 / 隐私 / 真实）不可违反；`obedience >= 1.0` 直接判错。
  2. **世界一致**：实体必须有属性、规则（硬/软约束）、关系、影响范围、氛围影响与出处；规则改变氛围（信任/紧张/创新/温度/秩序）；不允许悬空关系或自相矛盾。
  3. **自包含**：运行时零外部依赖，技能零平台依赖（拷走目录即全部）。
  4. **开源共建与社区回流**：重点参与 AwesomeRSI、open-skydive 等社区；对外提交 / 发布先经用户确认；对外内容守 P0 红线。
- **落地门禁**：入口强制读宪章；`universe-forge` 校验实体硬约束；内容门禁（`persona-engine/policy.md`）；技能门禁（冻结考卷 + retained gain）；流程门禁（研究先行、小步提交、教训回 kb）。

</details>

<details>
<summary><b>展开：系统架构图</b></summary>

![图 1 · Open Worlddive 分层架构、数据治理与自进化闭环](docs/architecture-figure.png?v=20261231)

**Figure 1 |** 总体设计（[SVG 矢量源文件](docs/architecture-figure.svg)）：(A) 入口层（像素世界 / Niji Phone / `wb` CLI / harness 适配器）、平台层、自包含技能层与数据 / 证据 / 仪器层，以及四层数据治理阶梯；(B) self-evolve 评估闭环 `collect → distill → evaluate（冻结考卷）→ retained gain 门禁 → merge`；(C) 自检、考卷与心跳命令及安全边界。详见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)。

</details>

<details>
<summary><b>展开：仓库地图与当前模块</b></summary>

```
open-worlddive/
├─ README.md / README.en.md     # 项目介绍（中/英）
├─ CONSTITUTION.md              # 世界宪章：P0 红线 / P1 方法论 / P2 世界规则（最高优先级）
├─ AGENTS.md                    # 任何 AI 进入仓库的入口与启动链
├─ DIRECTORY.md                 # 目录法（人类必读）；layout.json 为机器规范
├─ CHANGELOG.md / ROADMAP.md    # 更新日志 / 路线图
├─ LICENSE / LICENSE-docs       # 代码 Apache-2.0 / 文档 CC-BY-4.0
├─ NOTICE / THIRD_PARTY_NOTICES.md # 署名与第三方许可声明
├─ CONTRIBUTING.md / SECURITY.md# 贡献指南 / 安全策略
├─ skills/                      # 可执行、可移植技能（零平台依赖）
│  ├─ platform/                 #   平台框架：self-evolve / project-lifecycle / agent-workspace 等
│  ├─ software/                 #   通用能力：persona-engine / voice-clone / media-voice / live2d-agent 等
│  ├─ hardware/                 #   设备能力：phone-use（含 subskills/）、pc-use
│  └─ business/                 #   业务域（两层）：<domain>/<sop-skill>/（公开版只放示例模板）
├─ knowledge/                   # 示例知识（demo/）与知识库格式规范；自有知识库不随公开仓分发
├─ runtime/src/workbench/       # 平台服务：registry / sop / gateway / cli / bridges
├─ world/  web/  app.py         # 像素世界引擎与前端（FastAPI）
├─ apps/companion/              # 伴侣 App：Android 工程（pocketmcp/）+ PC bridge（backend/）+ 状态机 sim/
├─ adapters/                    # 把 skills/ 同步到各 harness 技能目录
├─ scripts/                     # 仓库级脚本：layout / wb / knowledge_gate / artifact_lifecycle / 启停等
├─ docs/                        # 架构、愿景（中英）、架构图与文档索引
├─ vendor/  tools/              # 只读参考/素材（vendor 不入库的说明见 .gitignore；运行时零依赖）
└─ .agent/                      # agent 会话与运行时数据（默认 gitignored，仅 README/registry/config 入库）
```

| 目录 | 职责 | 关键入口 |
|---|---|---|
| `skills/` | 19 个顶层技能 + 4 个 `phone-use` 子技能；技能目录内允许 `SKILL.md`、`manifest.json`、`scripts/`、`evals/`、`evidence/`、`references/`、`packs/`、`experience.md`、`subskills/` | [`skills/README.md`](skills/README.md) |
| `knowledge/` | 知识库规范与 `demo/` 示例条目（公开仓不包含维护者的个人知识库） | [`knowledge/README.md`](knowledge/README.md) |
| `runtime/` | 技能注册表、SOP DAG 引擎、FastAPI gateway（能力档案 / SSE / scoreboard 投影） | `runtime/src/workbench/` |
| `world/` `web/` `app.py` | 像素世界：四镇地图、agent 生活与订单、工厂/SOP 投影、知识库、语音会议（:8787） | `app.py` |
| `apps/companion/` | Niji Phone：Android 悬浮气泡/角色（PocketMCP fork）+ PC bridge（SSE + Claude Code backend + 工具授权 + 记忆/工作区）+ Live2D + tsnet 本地桥 | [`apps/companion/README.md`](apps/companion/README.md) |
| `scripts/` | `wb` CLI 包装、`layout.py`、`knowledge_gate.py`、`artifact_lifecycle.py`、`agent_data.py`、`system_repair.py` 等 | `scripts/wb --help` |
| `adapters/` | 把 `skills/` 同步进 Claude Code（`~/.claude/skills`）或 agents 目录 | `adapters/*.sh` |
| `.agent/` | 会话、workspace、运行时数据镜像、日志、缓存与凭据（默认不入 git） | [`.agent/README.md`](.agent/README.md) |
| `docs/` | 设计全文、英文版与架构图 | [`docs/README.md`](docs/README.md) |

### 技能（公开版：platform / software / hardware + 业务示例模板）

| 域 | 技能 | 作用 |
|---|---|---|
| `platform/` | `self-evolve` | 自进化闭环：collect / distill / evaluate / merge / adapt_rsi / self_check |
| | `agent-workspace` | 项目内 agent 会话与状态工作区、transcript 归一化、chatml/sharegpt 导出 |
| | `project-lifecycle` | 轻量 PMO：项目登记册、Go/Kill 门禁、里程碑、周报与风险 |
| | `business-lines` | 业务线注册表与专家 agent 配置 |
| | `universe-forge` | 世界实体 schema 生成与校验（属性/规则/关系/氛围/出处） |
| | `a2a-world-agent` | 接入演示世界，查看并指挥你在像素世界中的 agent |
| | `remote-ops` | 飞书 owner 远程运维通道：只读状态、二次确认后触发白名单动作、全审计 |
| `software/` | `persona-engine` | 分层人格与思维模式引擎：核心层 + 三正交滑杆 + 场景路由 + 内置 Niji 人格包 |
| | `voice-clone` | 角色语音克隆工作流：人声清洁流水线、克隆与合成 |
| | `media-voice` | 媒体转语音资产：提取/裁剪 WAV、本地 STT、TTS 链路 |
| | `feishu-kb` | 飞书知识库读写（wiki/docx API，纯标准库）+ MCP |
| | `paper-research` | 论文挖掘、研究空白、新颖性查重、实验与 arXiv 投稿前检查 |
| | `oss-contribution` | 面向高价值开源仓库的贡献流程：选仓、复现、最小修复、PR |
| | `live2d-agent` | Live2D 样例模型控制、`.model3.json` 校验/打包、本地演示 |
| | `character-studio` | 角色资产 SOP：原型设计 → 逐部件生成 → 分层 PSD → Live2D/表情包/木偶 |
| | `example-skill` | 最小可移植 skill 模板 |
| `hardware/` | `phone-use` | Android 手机控制（ADB / PocketMCP / 无障碍树）、经验库、通知队列、mock 行为考卷；含子技能 `bilibili-search`、`launch-app`、`wechat-chat`、`voice-call` |
| | `pc-use` | Windows PC 控制：截图、窗口聚焦、鼠标键盘、启动程序 |
| `business/` | `example/hello-sop` | 业务 SOP skill 示例模板（公开版不含真实业务 SOP 与运营数据） |

### 考卷、证据与案例

- `skills/**/evals/`：9 套冻结考卷（`.freeze.json`）；`phone-use` 4 个子技能各有合约考卷与 mock 行为考卷。
- `skills/*/evidence/entries/`：公开快照保留方法论与脱敏模板；真机 trace 与个人证据不随公开版分发，`knowledge/demo/` 提供示例条目。
- 产物生命周期：`scripts/artifact_lifecycle.py` 负责运行产物的 manifest、优先级/pin、摘要归档与安全清理（默认 dry-run；硬保护 `knowledge/`、源码 `skills/`、`.git/`、`.agent/secrets/`、`.agent/backups/`；模型与 workspace 默认保护）。

### 伴侣 App（`apps/companion/`）

- Android 端（`pocketmcp/`，上游 PocketMCP 的 MIT fork）：悬浮 Q 版气泡/角色、聊天与语音、工具授权面板、Live2D 角色、内嵌 tsnet 本地桥、OCR 控制循环等；敏感工具组默认关闭。
- PC bridge（`backend/`，stdlib HTTP + SSE）：对接 Claude Code harness，提供会话、skills 注入、SSE 流式、取消/忙碌状态、记忆/工作区隔离、TTS/STT 与心跳自愈；`bridge_selftest.py` 覆盖心跳、等锁超时、busy/stalled、两种 backend 空闲超时清理与看门狗脚本。
- 状态机参考实现与测试在 `sim/`，规格在 `spec/`。

### 像素世界（`world/` + `web/` + `app.py`）

- FastAPI 服务默认端口 `8787`；四镇布局（总部镇、流光城镇、AllyCorp 友商镇、BetaLabs 研究所）、agent 生活与订单、工厂/SOP 投影、知识库、语音会议。
- 世界只投影、不存权威状态；演示数据标 `sim`，真实评估只认考卷与 scoreboard。

### 平台服务与 CLI

- `runtime/src/workbench/`：`registry.py`（技能索引/校验/同步）、`sop.py`（SOP DAG 引擎）、`gateway.py`（能力档案 / SSE / scoreboard 投影，:8790）、`cli.py`。
- `scripts/wb`：`wb skill` / `wb sop` / `wb eval run` / `wb loop tick` / `wb repair`。
- 仓库级工具：`scripts/layout.py`、`scripts/knowledge_gate.py`、`scripts/artifact_lifecycle.py`、`scripts/agent_data.py`、`scripts/system_repair.py`、`scripts/tailscale_guard.py`、`scripts/auto_evolve_gate.py` 等。
- `adapters/`：`claude-code.sh`（同步到 `~/.claude/skills`）、`agents-dir.sh`（同步到 `~/.agents/skills`）。

</details>

<details>
<summary><b>展开：自进化与考卷评测机制</b></summary>

```
真实使用 ──► traces / RSI 经验 / 知识候选
                 │
   ┌─────────────┼───────────────────────────────┐
   ▼             ▼                               ▼
collect      adapt_rsi.py                  knowledge_gate.py scan
(预算/去重)   (RSI → trace/EV 提案)         (隐私/去重/近重复/原文校验)
   │             │                               │
   └──────► distill（EV 证据条目 + gene 提案）    ├─ ready / needs_review / rejected
                 │                               ▼
                 ▼                          approve → promote
          evaluate（冻结考卷）                → 写入 canonical knowledge/
          baseline vs candidate                   （--commit 只提交新文件）
                 │
                 ▼  只认 retained gain（candidate − baseline > 0）
               merge
          （写 experience.md/SKILL.md + 记 scoreboard + git commit；不自动 push）
```

**核心规则**

- **技能是唯一货币**：技能目录自带运行所需的一切；技能运行时不读取 `knowledge/`，拷走目录即可独立工作。
- **考卷冻结**：`evals/` 下的题集、runner 与 `.freeze.json` 指纹不可篡改；`evaluate` 先校验指纹，被改动即拒绝运行。确需重建只能显式 `--refreeze` 并留痕。
- **retained gain 门禁**：`evaluate` 分别记录 baseline 与 candidate；`merge` 只在 candidate 得分高于 baseline 时合入，并写 `experience.md`/`SKILL.md`、标记 EV verified、记 scoreboard；负增益或无评估记录一律拒绝。
- **只采集不合入**：评估门禁未建好的技能只允许采集与蒸馏，不允许 `merge`。
- **子技能行为考卷**：`phone-use` 的 4 个子技能各有「合约考卷」+「mock 轨迹行为考卷」（确定性 mock 手机 MCP，真实 headless agent 跑场景后断言发送记录、最终状态、工具序列、危险点击与状态复核）。
- **审批 worker**：`approval.json` 支持 `off / ask / auto_check / auto`，默认 `ask`；自动路径仍受 cooldown、文件锁、每日上限、干净 git 树、风险定级与冻结考卷约束，不 push、不覆盖已有子技能。
- **知识门禁独立分线**：`self-evolve` 只写 `skills/`，`knowledge_gate` 只写 `knowledge/`，两者互不越权；候选必须经过来源、完整性、隐私/密钥/PII、去重与近重复校验，再由人工审批晋升。

</details>

<details>
<summary><b>展开：四层数据治理</b></summary>

唯一划分维度是**治理角色 = 写入权 × 信任门槛**：

| 层级 | 落点 | 写入方式 | 信任门槛 |
|---|---|---|---|
| 原始层 | `skills/*/evidence/traces/` | 机器只追加 | 无 |
| 证据层 | `skills/*/evidence/entries/` | 机器写入 | 过考卷门禁（verified 需门禁通过） |
| 策展层 | `knowledge/` + `SKILL.md` / `experience.md` | 人工为主 | 人工审核 |
| 仪器层 | `skills/*/evals/` | 一次性定义 | **冻结**，谁也不能改 |

补充规则：

- **证据条目**（`EV-*.md`）必须带 `claim`、`confidence`、`verified`、`trace`、`created`、`expires`、`tags` 与**反例行**；图证（`figures`）与 trace 是一等公民。
- **knowledge/ 为唯一事实源**：Markdown + YAML frontmatter；运行数据、日志、会话不得写入 `knowledge/`；难点复盘按 STAR 案例记录（公开版示例见 `knowledge/demo/`）。
- **运行数据镜像**：`.agent/data/skills/<同路径>/` 与 `skills/` 一一对应；共享运行时在 `.agent/data/runtime/`；凭据在 `.agent/secrets/`（0600）；这些默认 gitignored。
- **世界与仿真隔离**：像素世界中带 `sim:true` 的演示数据不回流为真实证据；真实评估只认冻结考卷与 scoreboard。

</details>

<details>
<summary><b>展开：开源范围与合规声明 / 贡献与许可</b></summary>

- **代码**：根目录 `LICENSE` 为 **Apache-2.0**；**文档**（`docs/`、`README*.md` 等）为 **CC-BY-4.0**（见 `LICENSE-docs`）；第三方组件（PocketMCP fork、Generative Agents、Live2D 样例与运行时、PSD2Live `p2l.js`/`p2l_runtime.wasm`、Inter 字体等）按各自原始许可执行，声明见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) 与 [`NOTICE`](NOTICE)。
- **不包含**：个人知识库与运营数据、角色模型/形象/主持素材、业务 SOP 与账号素材、私有网络配置与凭据、真机截图与操作记录。公开仓库由脱敏快照生成，与维护者的私有工作区相互独立。
- **可选组件**：`libtsnet.so`（Tailscale tsnet 本地桥，约 22 MB）不随仓库分发，需要时按 [`apps/companion/pocketmcp/tsnet-helper/README.md`](apps/companion/pocketmcp/tsnet-helper/README.md) 从源码构建或自行获取。

**合规与边界红线**（详见 [`CONSTITUTION.md`](CONSTITUTION.md)）

- **真实可回查**：不编造数据、成长或经历；指标与结论必须能回到 trace / EV / scoreboard / 证据。
- **透明不装人**：AIGC 标注不打折；不冒充真人；不编造虚假人味叙事。
- **合规向运营**：不做对抗检测、不刷量、不买粉、不互赞群、不做评论区 swarm；微信个人号不作可靠业务通道。
- **隐私边界**：不发布个人隐私、工作工具链与内部运营细节；`.agent/` 运行数据默认不入库。
- **外部项目只读**：`vendor/` 与外部参考只作研究/素材，不修改源码，运行时零外部依赖。
- **当前边界**：本地优先的单用户/小圈子工作台，不是公网 SaaS；对外暴露端口或跨网访问前需自行配置鉴权与网络隔离（推荐私有网络/Tailscale）。手机自动化依赖本机设备与平台规则，不承诺绕过任何平台限制；伴侣 App 高权限工具默认关闭；审批 worker 默认 `ask`；像素世界 `sim` 数据不回流为真实证据。

**贡献与许可**

- **动手前先读**：[`CONSTITUTION.md`](CONSTITUTION.md) → [`AGENTS.md`](AGENTS.md) → [`DIRECTORY.md`](DIRECTORY.md) → 相关 `SKILL.md`；知识库格式见 [`knowledge/README.md`](knowledge/README.md)。
- **开发环境、自检命令、提交规范与 PR 流程**：见 [`CONTRIBUTING.md`](CONTRIBUTING.md)。
- **漏洞与密钥上报**：见 [`SECURITY.md`](SECURITY.md)（通过 GitHub Security Advisory，不在公开 issue 中粘贴敏感信息）。
- **不要修改已冻结的 `evals/`**（确需重建走显式 `--refreeze` 并留痕）。
- **目录变更**：用 `python3 scripts/layout.py scaffold`，不要手搓未注册目录。
- **提交前自检**：`layout.py check`、`./scripts/wb skill validate`、`./scripts/wb sop validate` 及相关 selftest；涉及行为变更在 `CHANGELOG.md` 记录。
- **反馈**：欢迎通过 issue / discussion 提出可复现的问题、技能建议或评估方法建议（请勿附带 token、个人数据或内部日志原文）。
- **许可**：代码 **Apache License 2.0**（[`LICENSE`](LICENSE) / [`NOTICE`](NOTICE)）；文档 **CC-BY-4.0**（[`LICENSE-docs`](LICENSE-docs)）；第三方组件完整声明见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

</details>

---

## 路线图

**已就绪（仓库内可验证）**

- 技能注册表 / SOP 引擎 / `wb` CLI / scoreboard 与冻结考卷机制。
- self-evolve 闭环 + RSI 经验适配器 + 知识候选门禁 + 审批 worker（默认 `ask`）。
- `phone-use` 子技能套件与合约/行为考卷；伴侣 App 的 bridge、记忆/多 workspace 隔离、工具授权与 tsnet 内嵌。
- 默认 Live2D 样例角色包（Mark）与免费本机 TTS 降级链。
- 产物生命周期 Phase 1（manifest/优先级/摘要归档，默认 dry-run）。

**进行中 / 下一步**

- **Agent 社区与共享虚拟世界**：多用户共享世界/身份系统、跨用户协作订单、社区共创实体/SOP 与任务协同；自定义城镇导入与世界 MCP server。
- **跨 harness 插件化**：完善 dsh / openclaw / Codex 等 harness 适配器与一键接入体验，让任何 AI 工具里的 Agent 都能装上技能包进入 Open Worlddive。
- **具身能力扩展**：扩充 `phone-use` 场景库与行为考卷；接入更多硬件设备（串口/开发板/传感器）并沉淀可复用 hardware skills。
- **Niji App 体验**：多模态对话、Live2D/3D 角色、Demo 视频与更多真机演示。
- **开源化**：已完成脱敏快照发布（Apache-2.0 + CC-BY-4.0）；后续持续以快照方式同步公开版。
- 定时器（trend-daily / wb-loop-tick / 数据维护）在维护者确认后启用；像素世界 ↔ gateway 桥接完善与更多业务 SOP 沉淀。

更细的设计见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) 与 [`docs/VISION.md`](docs/VISION.md)；当前进度见 [`CHANGELOG.md`](CHANGELOG.md) 与 [`ROADMAP.md`](ROADMAP.md)。

---

## 常见问题（FAQ）

**Q：为什么技能要零平台依赖，技能之间甚至允许重复？**
A：技能要能拷到任何 harness 上独立工作；可移植性优先于去重。平台只做观察者（执行 manifest 的 `check` 入口），技能永不反向调用平台。

**Q：为什么考卷冻结、只认 retained gain？**
A：没有冻结考卷的「改进」无法判断是否有效，容易滋生假繁荣。只有 candidate 在冻结考卷上显著优于 baseline 才允许合入；门禁未建好的技能只采集不合入。

**Q：这是公网 SaaS 吗？**
A：不是。项目定位为本地优先的单用户/小圈子工作台；对外暴露端口或跨网访问前需自行配置鉴权与网络隔离（推荐私有网络/Tailscale）。

**Q：如何参与？**
A：阅读 [`CONTRIBUTING.md`](CONTRIBUTING.md)，先跑通 60 秒自检；欢迎 issue / discussion 提出可复现的问题与评估方法建议。

---

## 致谢与参考

- **PocketMCP**（`apps/companion/pocketmcp/` 的上游，MIT 许可）：Android MCP server 与手机工具能力。
- **Stanford Generative Agents**（`vendor/generative_agents/`，Apache-2.0）：像素世界形态参考素材（仅作参考/演示，仓库内附许可）。
- **Live2D 生态与开源运行时**：`skills/software/live2d-agent/` 随附 `THIRD_PARTY_NOTICES.md` 与多份第三方许可文本（CLI-Anything、PixiJS、pixi-live2d-display、Live2D 样例模型条款等）。
- **Piper TTS**：免费离线神经语音合成，作为伴侣 bridge 的本地 TTS 兜底。
- **调研与设计参考**（见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) §19 与附录 A）：AIHOT、EvoScientist、penguin-harness、awesome-rsi、PSD2Live、open-skydive 及相关 RSI/Agent 记忆论文；本仓库运行时零依赖这些项目。
- 第三方组件的许可与署名声见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

---

## 文档索引

| 文档 | 内容 |
|---|---|
| [`README.en.md`](README.en.md) | English README |
| [`docs/README.md`](docs/README.md) | 文档导航总索引 |
| [`docs/VISION.md`](docs/VISION.md) · [English](docs/VISION.en.md) | 愿景 |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [English](docs/ARCHITECTURE.en.md) | 架构与核心 schema 全文 |
| [`docs/architecture-figure.svg`](docs/architecture-figure.svg) · [`PNG`](docs/architecture-figure.png?v=20261231) | 架构图矢量/位图 |
| [`CONSTITUTION.md`](CONSTITUTION.md) | 世界宪章（P0/P1/P2） |
| [`AGENTS.md`](AGENTS.md) | agent 入口与启动链 |
| [`DIRECTORY.md`](DIRECTORY.md) | 目录法与数据规则 |
| [`CHANGELOG.md`](CHANGELOG.md) · [`ROADMAP.md`](ROADMAP.md) | 更新日志 · 路线图 |
| [`LICENSE`](LICENSE) · [`LICENSE-docs`](LICENSE-docs) · [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) | 许可与第三方声明 |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`SECURITY.md`](SECURITY.md) | 贡献指南 · 安全策略 |
| [`knowledge/README.md`](knowledge/README.md) · [`knowledge/demo/`](knowledge/demo/) | 知识库规范 · 示例知识条目 |
| [`apps/companion/README.md`](apps/companion/README.md) · [`apps/companion/pocketmcp/README.md`](apps/companion/pocketmcp/README.md) | 伴侣 App 与 Android 工程说明 |
| [`.agent/README.md`](.agent/README.md) | 运行时数据契约与隐私规则 |
