---
name: phone-use
description: 用 adb 控制一台 Android 手机：连接（无线配对/USB转WiFi）、截屏、UI 树解析定位、点按/滑动/输入/按键、启动应用。当用户提到手机、Android、旧手机利用、app 自动化、手机截屏点按时使用。
---

# phone-use · 安卓手机控制（adb）

一台开好了开发者选项的 Android 手机 = 手脚。所有动作走 adb（无需 root）。

## App 操作子 skill（按需加载，勿全量读）

Niji 控手机前先按任务类型选一个子 skill 再执行（微信聊天、B站搜索、打开 App…）。
加载：`mcp__localfiles__phone_skill({"action":"search","query":"微信 回消息"})` 选型 →
`{"action":"show","name":"wechat-chat"}` 读全文；CLI：`python3 scripts/skill_index.py search/show`。
新增 `subskills/<name>/SKILL.md` 后运行 `python3 scripts/skill_index.py build` 重建下方索引。

<!-- BEGIN SUB-SKILL INDEX -->
| 子 skill | 适用 | 用途 |
|---|---|---|
| `bilibili-search` | bilibili, tv.danmaku.bili | B站（哔哩哔哩）内搜索：打开 App、点搜索框、输入关键词、读取结果/推荐并汇报；只读不评论不互动。 |
| `launch-app` | * | 通用打开指定 App 并用 screen_state 复核前台包名；处理锁屏/无障碍不可用/匹配不到 App 的基础诊断。 |
| `voice-call` | wechat, com.tencent.mm | 实验性通话语音桥：用户明确要求时在微信语音/视频通话中开扬声器，循环录制对面声音→PC STT→Niji 生成回复→PC TTS 外放；需要用户开启 voice_call 工具授权，对方知情且不得静默录音。 |
| `wechat-chat` | wechat, com.tencent.mm | 微信聊天操作：读当前会话上下文、搜索/打开联系人会话、发送文字、发送相册图片、接受群邀请加入群聊并做树级/截图验证。 |

> 加载方式：`mcp__localfiles__phone_skill({"action":"search","query":"..."})` 或 `{"action":"show","name":"<子skill>"}`；CLI: `python3 scripts/skill_index.py search/show`。
<!-- END SUB-SKILL INDEX -->

## RSI 经验知识库（快循环，运行时）

手机操作的新经验按「每子 skill 一个知识库」沉淀，**运行时知识库按 workspace/agent 分区，默认在 `.agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/knowledge/`（Niji 默认 `agents/niji/niji-phone/`）**，
不写 `knowledge/`（项目知识库只放复盘 case）；正式 `SKILL.md`/`experience.md` 更新由 self-evolve 考卷门禁慢循环合入。

- **召回**：`mcp__localfiles__phone_skill` `action=show name=<subskill>` 自动附该子 skill L0 摘要；
  `action=knowledge_query query="..." [subskill=...]` / `action=knowledge_show id=...` 查细节。
- **写回**（任务收尾前，只写脱敏 UI 通用事实）：
  - 老 skill 新坑/步骤变化 → `action=knowledge_add subskill=... problem=... solution=... detail=... conditions={...} tags=[...]`；
  - 已有条目验证有效/失效 → `action=knowledge_verify id=... success=true|false`；
  - 全新 App / 无匹配子 skill → `action=draft_skill name=... description=... steps=[...] pitfalls=[...] apps=[...]`
    生成候选草案（当前 agent 分区 `.../knowledge/drafts/<name>/`，**不是正式子 skill**，需审核后再进共享 `subskills/`）。
- **晋升**：新条目一律 `candidate`；同一问题被 ≥2 次独立执行验证 → `stable`；冲突保留双方；过期用
  `python3 scripts/phone_kb.py expire <id> --reason ...`。CLI：`python3 scripts/phone_kb.py query/add/verify/...`。
- **审批分层**：`approval.json` 支持 `off / ask / auto_check / auto`（默认 `ask`；可按 subskill 覆盖，
  `knowledge` 也有独立策略：`mcp__localfiles__phone_skill action=approval_set subskill=knowledge mode=...`）；
  用户明确确认后才可调 `approval_set confirm=true`（如“以后这类自动更新不用问”）。
- **后台 worker**：`scripts/evolve_worker.py`（watchdog 每 2 分钟拉起，内部 600s cooldown + 文件锁 +
  `max_auto_updates_per_day` + 干净 git 树检查 + 不 push）：
  - `ask/off`：no-op；
  - `auto_check`：跑 RSI→self-evolve（evidence/trace + 冻结 evals + retained-gain + git commit）
    与 knowledge gate（仅 ready 零警告候选），但只自动合入 `risk=safe|read` 的 subskill；
  - `auto`：gate 通过即可自动合入（send/high 仍需过冻结 evals / 硬门禁）；
  - 新 subskill 草案：仅当 `phone-use.new_subskill` 显式设为 `auto_check/auto`（`approval_set subskill=phone-use field=new_subskill`）
    且草案已完成人工 risk 定级（`python3 scripts/phone_kb.py draft-risk <name> --risk safe|read|send`；
    `auto_check` 仅 safe/read）并通过草案独立 evals 时才自动晋升并 commit；`risk=review` 一律待人工；
  - worker 不自动 refreeze evals。
- **隐私红线**：只写通用 UI 操作事实（按钮/流程/失败特征/机型条件）；禁止写入联系人、聊天正文、
  手机号、邮箱、验证码、账号密码等隐私；工具侧会做基础脱敏与限长。
- **新子 skill 晋升**：草案经仓库 agent/self-evolve/人工审核（步骤 + risk 定级 + **独立 evals**）后运行
  `python3 scripts/phone_kb.py promote-draft <name> --risk safe|read|send --confirm`
  （要求草案已有 `evals/test.jsonl` + `evals/runner.py` 且全部通过，否则拒绝；写入
  `subskills/<name>/SKILL.md` + 复制 evals + manifest/experience 初始文件、meta 标 promoted、
  自动 `skill_index.py build` 重建索引；缺步骤/未确认/未定级/重复晋升会被拒绝，覆盖已有需 `--force`）。
- **独立 evals / self-evolve**：每个 subskill 的 `evals/` 有冻结考卷：
  - `test.jsonl` + `runner.py`：确定性合约 + experience gene 评分（部分分 + 阈值；worker 默认门禁）；
  - `behavior.jsonl` + `behavior_runner.py`：**mock 轨迹行为考卷**（`scripts/subskill_behavior_evals.py`
    + `evals/mock_phone_mcp.py`，真实 headless agent 只拿 mockphone MCP 工具跑场景，断言发送/最终状态/
    工具调用/危险点击/screen_state 闭环等；需 claude CLI，显式运行，不默认进 worker）：
    ```bash
    python3 ../../platform/self-evolve/scripts/evaluate.py --workspace . \
      --skill hardware/phone-use/subskills/<name> --suite behavior \
      --runner evals/behavior_runner.py --tag baseline --record
    ```
  评估过 merge 门禁后才写该 subskill 的 `experience.md`；merge 默认只对照 `--suite test`，behavior 结果单独评。
- **RSI → self-evolve 适配**：仓库侧运行
  `python3 ../../platform/self-evolve/scripts/adapt_rsi.py --workspace . --skill hardware/phone-use --workspace-id niji --agent-id niji-phone`
  把 stable RSI 条目导出为对应 subskill 的 trace/EV 草稿与 gene proposal（不自动改正式技能）。

## 连接（WSL2 友好：全是出站连接，不用 usbipd）

```bash
export ADB_BIN=~/workspace/open-worlddive/vendor/android-platform-tools/platform-tools/adb

# 手机端一次性：设置→关于手机→连点「版本号」7 次 → 开发者选项→「无线调试」开
python3 scripts/autoconnect.py      # 已知 IP → 网段扫描 5555 → 自动重连（推荐）
python3 scripts/device.py pair <手机IP>:<配对端口> <六位配对码>   # Android 11+，全程无 USB
python3 scripts/device.py connect <手机IP>:5555
python3 scripts/device.py status    # ✅ device = 在线；unauthorized→手机上点允许；offline→重连
python3 scripts/device.py info      # 型号/系统/电量/分辨率
```

**断线处置**：Android 10 的无线 ADB 靠 USB `tcpip 5555` 切出来，手机重启/拔线后会复位。
`autoconnect.py` 会重扫网段并重连（IP 变了也能找到）；若提示「端口未监听」，需 USB 一次性恢复
（数据线 → 通知栏选传输文件 → Windows `adb.exe tcpip 5555`）。

- 完整排障决策树：`references/connection-troubleshooting.md`
- 一键诊断：`python3 scripts/doctor.py`
- **长期免 USB 方案**：手机装 PocketMCP（MCP server + 无障碍，minSdk 26），
  见 `references/pocketmcp.md`（可选通道，ADB 仍是回退）

## PocketMCP 通道（远程/免 ADB）

手机装 PocketMCP 并 `Start Server` 后，可直接走 HTTP MCP（37 个工具：tap/screen_state/
launch_app/scroll/通知/文件等），不再依赖 USB/tcpip：

```bash
# Key 放 .agent/pocketmcp.key（gitignored），或 POCKETMCP_KEY
python3 scripts/pocketmcp.py health
python3 scripts/pocketmcp.py tools
python3 scripts/pocketmcp.py call accessibility_control --args '{"action":"status"}'
python3 scripts/pocketmcp.py call tap --args '{"x":540,"y":1200}'
```

- 默认（Tailscale）：`http://100.64.0.1:8080/mcp` 或 MagicDNS `http://mar-lx3a:8080/mcp`
  （见 `references/tailscale.md`；LAN `192.168.1.20` 仅作回退候选）
- **MCP 原生接入**：仓库根 `.mcp.json` 已配置 `pocketmcp` stdio 桥
  （`scripts/pocketmcp_mcp.py`）；重启 Claude Code 或执行 `/mcp` 批准后，
  可直接使用 `mcp__pocketmcp__*` 工具（36 个），无需再走 CLI
- 首次授权用 `provision-phone.sh`（来自 PocketAgent 仓库）：授 WRITE_SECURE_SETTINGS/
  无障碍/悬浮窗/通知/电池白名单；日常不再需要 ADB
- 多候选探测 / 工具 UI 副作用 / 低节点页早退 / 悬浮窗层级（阅读索引）：
  `knowledge/kb/cases/phone-automation-overlay.md`

## 全局设备锁（同一时间只允许一个调用方）

手机只有一块屏：硬件线真机探测、生活线读 App/群聊、内容线 B站投稿/评论区、通知队列 daemon、伴侣对话
若同时驱动 ADB 或 PocketMCP 会互相切屏/点错/打断输入。所有控制入口（`ui.py`、`pocketmcp.py`、
`pocketmcp_mcp.py`、通知队列 `pocketmcp_client`、`publishing/bili_draft.py` / `bili_publish.py`）
都已接入**跨进程全局锁** `scripts/device_lock.py`（独占 flock，进程退出自动释放）：

```bash
python3 scripts/device_lock.py status                 # 看当前谁占着手机
python3 scripts/device_lock.py run --owner my-task -- python3 scripts/ui.py dump
```

- 被占用时：CLI 返回退出码 3 并提示持有者（owner/时间/命令）；MCP `tools/call` 返回错误
  「手机被占用：…；请稍后重试」；通知队列轮询默认不等、跳过本轮；`bili_draft` / `bili_publish`
  整段持有锁（默认等 60 秒）。
- 等待时间用 `PHONE_LOCK_TIMEOUT`（秒，默认 15；0=不等）；占用者标识用 `PHONE_LOCK_OWNER`。
- 同一调用方派生出的子进程（如 `bili_draft` 再调 `ui.py`）自动嵌套放行。
- 多步手工流程（如一次投稿/一次群聊采集）建议整段用 `device_lock.py run --owner <线名>-<任务> -- <命令>`
  或在会话里先确认 `status` 空闲，避免与另一条线交错。
- 自测：`python3 scripts/device_lock.py selftest`。

Android 10 及以下无无线配对：USB 插 Windows 后用 `device.py wifi` 切 tcpip，或直接 USB（WSL2 需 usbipd-win，麻烦，优先无线）。

## 场景库（references/scenarios/）

树驱动 SOP 手册（每步以 `screen_state`/`uiautomator dump` 判据，坐标随版本漂移以 dump 为准）：

- [`scenarios/wechat-send.md`](references/scenarios/wechat-send.md)：微信发文字（已实机验证）
- [`scenarios/wechat-send-image.md`](references/scenarios/wechat-send-image.md)：微信发相册图（通用 SOP，待实机完整验证）
- [`scenarios/wechat-official-account.md`](references/scenarios/wechat-official-account.md)：公众号只读浏览（通用 SOP，待实机验证）
- [`scenarios/wechat-file-transfer.md`](references/scenarios/wechat-file-transfer.md)：文件传输助手自测/暂存（通用 SOP，待实机验证）

## 交互纪律：先看后动，步步留证

1. **先 `dump` 再点**：`python3 scripts/ui.py dump` 输出可交互元素中心坐标 JSON（text/desc/id 定位，别盲点坐标）。
2. **截图是一等公民**：`screenshot` 自动按内容哈希入 `evidence/figs/`；tap/swipe/type/key 默认动作后自动截屏留证（`--no-fig` 跳过批量场景）。
3. 每个动作留 trace → self-evolve collect 自动起草 EV（图证、badcase 等权入档）。

```bash
python3 scripts/ui.py dump | python3 -c "import json,sys; [print(e['center'], e['text'] or e['desc'] or e['id']) for e in json.load(sys.stdin) if e['clickable']][:10]"
python3 scripts/ui.py tap 540 1200        # 点按（自动截屏留证）
python3 scripts/ui.py swipe 540 1500 540 500   # 上滑
python3 scripts/ui.py type hello           # 英文/数字（空格自动转 %s）
python3 scripts/ui.py typezh 你好世界       # 中文（ADBKeyboard 广播通道，2026-12-07 已实测）
python3 scripts/ui.py key back             # back|home|recents|power|wake|sleep|volup|voldown|enter|del
python3 scripts/ui.py launch com.tencent.mm   # 包名或 组件名；apps 列三方应用
python3 scripts/ui.py screenshot           # 单独截屏入图证库
```

## 通知队列（notify-queue · PC 侧模块）

手机微信通知 → PC 轮询入**池子** → **召回** → **粗筛排序**（确定性可解释规则，零 token）
→ **Niji 精筛**（挑最重要的几条）→ **串行 worker 处理**（草稿/白名单联系人自动回复），
也可通过对话（localfiles MCP `notify_queue`）随时改规则/过滤/暂停/跳过/重查。
完整架构/规则/配置见 **[`references/notify-queue.md`](references/notify-queue.md)**。

```bash
Q="python3 scripts/notify_queue/cli.py"
$Q status | $Q pool --limit 20 | $Q tasks --status pending_triage
$Q why 3                                   # 粗筛打分解释
$Q rule-add --kind include_contact --target Alex
$Q rule-add --kind mention_only --target 项目群
$Q config set agent_enabled 1              # 默认 0：只入池/粗筛不调 Niji
$Q triage --force | $Q run --force
$Q skip 3 --reason "我自己回" | $Q approve 3 | $Q requeue 3
$Q session-reset --kind all                # 清空 Niji 专用会话上下文
$Q pause | $Q resume
python3 scripts/notify_queue/selftest.py   # 自测（stub HTTP，不碰手机/不烧 token）
```

- 数据：`.agent/data/skills/hardware/phone-use/notify-queue/queue.sqlite`；daemon 由
  `scripts/niji-bridge-watchdog.sh` 看护（日志 `.agent/data/logs/notify-queue.log`）。
- 手机侧霓霓通过 `mcp__localfiles__notify_queue` 工具控制队列（动作同 CLI 命令）。
- 会话记忆：`threads`（摘要/独立会话）+ `messages`（本地原文）+ `thread_memory`（长期事实）按
  `app:thread` 隔离；`threads / thread <id>` 查看；`prune --dry-run/prune` 是手动过期清理
  （机制已实现，**默认不自动运行**）。
- 默认 `agent_enabled=0`、`auto_reply_enabled=0`（只采集+粗筛，不自动发微信）；开启自动回复需
  配 `auto_reply_contact` 白名单（或 `auto_reply_all=1`）并注意限频/平台规则。
- **直通模式**：`config set filter_enabled 0` 关闭粗筛+精筛，通知入池后按会话合并直接 `queued`
  交给 Niji worker（`auto_reply_enabled=1` + 可选 `auto_reply_all=1` 时由 Niji 直接看上下文回复）。
  （项目背景/取舍仅作阅读索引，非运行依赖：`knowledge/kb/cases/notify-queue.md`）

### 主动消息（proactive · 让 Niji 主动找用户）

- localfiles MCP：`mcp__localfiles__niji_proactive({"text":"...","source":"proactive"})`
  （`source` 可选 `proactive` 默认 / `agent`，两者都会触发交互角色）
- 手机 MCP：`mcp__pocketmcp__bubble_chat({"action":"reply","text":"...","source":"proactive"})`
  （默认 `agent` 同样触发；只写日志不弹窗必须显式 `source:"queue"`）
- CLI：`$Q proactive --text "..." [--source proactive|agent]`
- 行为：仅在**亮屏且未锁屏**时弹出全屏交互角色+语音气泡+TTS；熄屏/锁屏不点亮不解锁，
  只留在 ChatHub 消息+红点。`source` 全表与各触发方式说明见
  [`references/notify-queue.md`](references/notify-queue.md) 的「主动消息（proactive）与 ChatHub `source` 选项」。

## 真机实录（HUAWEI P30 lite MAR-LX3A · EMUI 10 · Android 10，2026-12-07）

- **连接路径（无 root 无 usbipd）**：Windows 侧 adb.exe（WSL interop 可直接跑）做一次性
  `tcpip 5555` + 读 WiFi IP → WSL `adb connect <ip>:5555` 直连（无线授权弹窗会出现第二次，勾一律允许）。
  手机重启后 tcpip 失效：重插 USB 再跑一次 `usb2wifi.bat`（在用户 Windows platform-tools 目录）。
- **EMUI 兼容链（已踩坑，脚本已内置降级）**：`screencap -n -p` 老机不认 → 降级 `-p` → 再降级落文件 cat；
  `uiautomator dump /dev/tty` 会挂 → 降级落 `/sdcard/_wb_dump.xml` 再 cat；`input` 服务冷启动 >15s → 默认超时 30s。
- **EMUI 装应用默认 disabled**：`adb install` 成功后 `enabled=0`，须 `pm enable <pkg>` 再 `ime enable/set`。
- **中文输入已解决**：ADBKeyboard（jsdelivr CDN 可下载）+ `typezh` 广播 `ADB_INPUT_TEXT`，设置搜索框实测「你好世界 ABC123」成功。
  用户原输入法是讯飞；换回：设置→系统和更新→语言和输入法→默认输入法。

## 红线
- **不碰**：支付/转账确认页、短信验证码、相册隐私页、任何实名/金融操作——出现即停，交人。
- 手机是用户财产：破坏性操作（恢复出厂、卸载、删文件）必须先问。
- 锁屏密码/图案永不读取、永不记录。
- sim/短信/通讯录内容不进 evidence；截图里的敏感信息人工打码后才可作为图证。
- **手机截图默认不入库**（`evidence/figs/` 在技能 `.gitignore` 里）；确需入库的图证先人工打码，
  再 `git add -f`。

## 设备治理
- evidence/traces/entries 走 self-evolve 闭环（同其它技能）。
- evals/ 是冻结考卷（mock adb，考命令构造与解析，不碰真机）。
- 本技能属 hardware 能力域；`check`（manifest 声明）= adb 就绪+设备在线，世界设备厂将来投影此状态。
