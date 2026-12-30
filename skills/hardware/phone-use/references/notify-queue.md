# notify-queue · 手机微信通知队列（池子 → 召回 → 粗筛 → Niji 精筛 → 处理）

> phone-use 技能子系统；PC 侧常驻 daemon 轮询手机 PocketMCP 通知，按推荐系统式分层处理，
> 支持通过和霓霓对话（localfiles MCP `notify_queue` 工具）控制各层策略。
> 数据目录：`.agent/data/skills/hardware/phone-use/notify-queue/queue.sqlite`（不进 skill 目录）。

## 架构

```
手机 NotificationListenerService（内存环形 100 条，posted/removed 都记）
  │ PocketMCP HTTP tools/call notifications(action=list)
  ▼
① Pool 消息池（SQLite pool 表，真相源）
   - 只收 ingest_packages（默认 com.tencent.mm）；fp 去重（pkg|key|title|text|post_time sha1，
     兼容旧库按 notif_key+post_time 判重）：同一会话 key 下相同文本再次出现（如重复发 hello）
     是新消息，不会因旧指纹被误丢；removed 后重新出现的新 post_time 也会正常入池
   - removed 事件只标记 pool.removed=1，不新入池（读掉/清掉通知仍保留记录）
   - 首次启动（initialized=0）：post_time 早于 lookback 的记录标 archived/baseline
   - 按 thread_key（联系人/群名小写）聚合；同会话多条消息合并摘要
  ▼
② Recall 召回（policy.recall_and_coarse）
   - pool.state='pooled' 的全部未处理项；超 top_k 的留在池子下轮再召回
  ▼
③ Coarse 粗筛 + 排序（确定性规则打分，可解释；零 token）
   - base=10；规则见下表；reject 规则直接 filtered_out 并记录原因
   - 通过 threshold（默认 10）按 score 降序取 top_k → tasks(status=pending_triage)
   - 同会话已有 pending_triage/queued/deferred 任务时合并进已有任务（防碎片化）
  ▼
④ Niji 精筛（pipeline.triage，需 agent_enabled=1）
   - 把 top-K 摘要交给 bridge 上 Niji 专用会话，输出 JSON：
     [{id, decision: select|defer|skip, reason}]
   - select → queued；skip → skipped；defer → deferred
   - 模型回复解析失败/不可用 → 兜底按粗筛分 select top_k 其余 defer
  ▼
⑤ Worker 串行处理（pipeline.run_worker，需 agent_enabled=1）
   - **不再起独立 subagent**：任务转发给 **Niji Work 专用工作会话**（`niji_work_session_id`，bridge
     `/v1/chat` title=`Niji Work`；独立于手机端用户聊天的 Niji 主会话，避免堵用户实时聊天；
     `worker_session_max_turns=20` 达轮数自动轮换），并注入 `skill=business/niji-studio/inbox-reply` SOP；
     Niji 再用 `mcp__localfiles__phone_skill` 选/读 phone-use 子 skill 操作手机。
   - 单一驾驶员：`driver_lease` 表（owner=niji-main）；工作会话 `/v1/busy` 忙时任务保持 queued 下轮再试；
     bridge 对同一 session 加锁串行；飞书/其他会话已收权（不再有 pocketmcp 控制工具，只读队列）。
   - **状态可见**：`bubble_status_enabled=1` 联动气泡表情（thinking/happy/pout/default）；
     `bubble_status_messages=1` 把「【队列】收到…处理中/已处理」写入手机 App ChatHub 消息日志；
     `quick_ack_enabled=1` 让 Niji 对多步任务先给联系人发一句简短确认。
   - 每次取 worker_batch（默认 1）条 queued，逐条交给 Niji 处理并回写 JSON：
     {status: done|needs_user|skipped, reply_sent, draft, summary}
   - 默认 auto_reply_enabled=0：只能生成草稿（needs_user），不得代发微信；
     开启后对命中 auto_reply_contact 规则的联系人允许自动回复；auto_reply_all=1 时不限白名单
  ▼
⑥ 对话控制（localfiles MCP `notify_queue` 工具 / CLI）
```

## 规则（rules 表）

| kind | 作用 | target | 默认权重/效果 |
|---|---|---|---|
| `include_contact` | 联系人/群名包含 target → 加分 | 名称片段 | +30 |
| `exclude_contact` | 名称包含 → 直接过滤 | 名称片段 | reject |
| `include_keyword` | 标题或消息含 target → 加分 | 关键词 | +10 |
| `exclude_keyword` | 含 target → 直接过滤 | 关键词 | reject |
| `mention_only` | target 匹配会话时（空=全部），消息须含 mention_markers，否则过滤；命中 +15；`mention_only_exempt` 中的联系人/群免此限制 | 群名片段/空 | reject 或 +15 |
| `quiet_hours` | 时段内扣分（跨午夜支持） | `23:00-08:00` | 默认 -20（`quiet_hours_penalty`）；白名单 +30 可抵消继续放行 |
| `auto_reply_contact` | worker 策略：该联系人允许自动回复（还需 `auto_reply_enabled=1`） | 名称片段 | — |

另：同会话一轮多条消息有 burst 加分 `min(n-1,5)*2`；over-threshold 但超出 top_k 的留在池子。

## 配置（settings 表，`config get/set`）

| key | 默认 | 说明 |
|---|---|---|
| `filter_enabled` | `1` | **置 0 = 关闭粗筛+精筛（直通模式）**：入池后按会话合并直接 `queued` 给 Niji worker；`pipeline.poll` 走 `policy.direct_enqueue`，`triage` 自动跳过，已有 `pending_triage` 任务会被提升为 `queued` |
| `agent_enabled` | `0` | **默认关**：daemon 只做入池/召回/粗筛；置 1 才让 Niji 精筛/处理 |
| `fine_filter_enabled` | `1` | 是否调用 Niji 精筛（`filter_enabled=0` 时无效） |
| `auto_reply_enabled` | `0` | 是否允许自动发微信（配合 `auto_reply_contact` 或 `auto_reply_all`） |
| `auto_reply_all` | `0` | `1` = 不要求 `auto_reply_contact` 白名单，所有任务允许自动回复（仍需 `auto_reply_enabled=1`） |
| `home_after_worker` | `1` | worker 处理完由 pipeline 调手机 `global_action(home)` 回桌面：微信留前台时新消息不弹系统通知，会断掉持续对话 |
| `paused` | `0` | 暂停 triage/worker（poll 仍继续入池） |
| `threshold` | `10` | 粗筛通过阈值 |
| `top_k` | `5` | 每轮最多进精筛的会话数 |
| `worker_batch` | `1` | 每轮 worker 最多处理数（1~5，串行） |
| `worker_timeout_s` | `240` | 单次 worker agent 调用超时（原 420，缩短防止相机页类卡死）；超时调 bridge `/v1/cancel` 并记 failed |
| `niji_main_session_id` | 空 | 手机端 Niji 主会话 id（用户聊天；队列不再占用它） |
| `niji_work_session_id` | 空 | 队列专用 Niji Work 会话 id（自动创建/轮换，独立于用户聊天） |
| `worker_session_max_turns` | `20` | Niji Work 会话累计轮数达到后自动轮换新会话 |
| `bubble_status_messages` | `1` | 队列开始/结束状态写入手机 App ChatHub 消息记录 |
| `quick_ack_enabled` | `1` | 多步任务先给联系人发一句简短确认 |
| `driver_lease_ttl_s` | `600` | 手机控制租约过期秒数（`driver_lease` 表，owner=niji-main） |
| `bubble_status_enabled` | `1` | worker 状态联动手机气泡表情：开始/排队 `thinking`，done `happy`，failed `pout`，其余 `default` |
| `ingest_packages` | `com.tencent.mm` | 收哪些包；`*` 全收 |
| `initial_lookback_s` | `300` | 首次启动只把最近 N 秒入池为 pooled |
| `mention_markers` | `@,[有人@我],有人@我` | @ 判定标记（逗号分隔，子串匹配；可改为账号昵称避免误匹配 @别人） |
| `mention_only_exempt` | 空 | 逗号分隔联系人/群名片段：命中者不受 mention_only 限制（如私聊白名单 Alex） |
| `quiet_hours_penalty` | `-20` | 静默时段扣分 |
| `summary_max_chars` | `800` | 任务摘要上限 |
| `bridge_url` | `http://127.0.0.1:8791` | Niji bridge（env `NIJI_BRIDGE_URL` 优先） |
| `agent_session_triage` / `agent_session_worker` | 空 | 自动创建的专用会话 id（bridge 重启后丢会自动重建） |
| `agent_session_max_calls` | `20` | 同一专用会话累计调用 N 次后自动轮换新建（`0`=不轮换），防上下文膨胀 |
| `agent_session_triage_calls` / `agent_session_worker_calls` | `0` | 当前专用会话已调用次数（自动维护） |

## CLI（`scripts/notify_queue/cli.py`，全局 `--db` 可覆盖库路径）

```bash
Q="python3 skills/hardware/phone-use/scripts/notify_queue/cli.py"
$Q poll                              # 拉一次手机通知 → 入池 → 召回+粗筛
$Q status                            # 池子/任务/规则/配置/最近事件
$Q pool --state pooled --query Alex   # 查消息池
$Q tasks --status pending_triage     # 查候选任务
$Q task 3                            # 任务详情（含消息条目）
$Q why 3                             # 粗筛打分解释（命中哪些规则、加减分）
$Q threads                           # 会话索引（待办视角：状态/摘要/消息数/未完成数）
$Q thread wechat:alex                 # 会话详情（摘要/长期记忆/最近消息）
$Q prune --dry-run                   # 过期清理预演（不实际删除；默认不自动运行）
$Q rules
$Q rule-add --kind include_contact --target Alex
$Q rule-add --kind mention_only --target 项目群
$Q rule-add --kind quiet_hours --target 23:00-08:00
$Q rule-remove --id 4
$Q skip 3 --reason "我自己回"        # 跳过
$Q approve 3                         # 手动选中 → queued
$Q defer 3 --reason "晚点再看"
$Q requeue 3                         # 回到 pending_triage 重新精筛
$Q config set agent_enabled 1        # 开启 Niji 精筛/处理
$Q config set filter_enabled 0       # 关闭粗筛+精筛：入池直接 queued 给 Niji
$Q config set auto_reply_enabled 1   # 开启自动回复（配合 auto_reply_contact 或 auto_reply_all=1）
$Q session-reset --kind all          # 重置 Niji 专用会话（triage/worker/all；下次调用新建）
$Q pause / $Q resume
$Q triage --force / $Q run --force   # 临时强制调用（忽略 agent_enabled/paused）
$Q once                              # poll +（启用时）triage + run
$Q daemon --interval 8               # 常驻轮询（watchdog 看护；文件锁防重）
$Q proactive --text "来找你啦～" --source proactive   # 主动消息：触发手机交互角色（亮屏未锁）
```

## 手机侧对话控制（localfiles MCP `notify_queue`）

`apps/companion/backend/local_files_mcp.py` 暴露 `mcp__localfiles__notify_queue`（已加入
claude_code_backend / agent_core 白名单），参数 `action` + id/kind/target/weight/limit/query/state/status/reason/key/value。
霓霓聊天时可直接：
- 「队列里有什么」→ `status` / `pool` / `tasks`
- 「这个群以后只 @我 才提醒」→ `rule_add kind=mention_only target=群名`
- 「XX 加白名单 / 把 XX 群忽略」→ `rule_add include_contact / exclude_contact`
- 「晚上 11 点后别处理」→ `rule_add kind=quiet_hours target=23:00-08:00`
- 「这条跳过/重要先看/重新处理」→ `skip/approve/requeue` + id
- 「暂停自动处理」→ `pause`；「开启自动精筛」→ `config_set agent_enabled 1`
- 「清空精筛会话上下文」→ `session_reset`（kind=triage/worker/all）
- 「为什么这条排第一/被过滤」→ `why`

## 主动消息（proactive）与 ChatHub `source` 选项

Niji 主动找用户 = 往手机 App ChatHub 写一条 `role=agent` 的消息，手机端
`BubbleOverlayService.handleProactiveMessage()` 收到新消息后：亮屏且未锁屏时打开面板 →
切交互模式 → 角色 happy 表情 → 显示语音气泡 → TTS 朗读；熄屏/锁屏时**不会点亮或解锁**，
只留在 ChatHub 消息列表+未读红点（等用户自己打开）。

### 三种触发方式（效果一致，任选其一）

| 方式 | 调用 | 说明 |
|---|---|---|
| localfiles MCP（Niji 主会话 / 飞书会话均可） | `mcp__localfiles__niji_proactive({"text":"...","source":"proactive"})` | `source` 可选 `proactive`(默认) / `agent`，两者都触发交互角色 |
| 手机 PocketMCP 工具 | `mcp__pocketmcp__bubble_chat({"action":"reply","text":"...","source":"proactive"})` | `source` 可省略（默认 `agent`，也会触发）；建议显式写 `proactive`；只写日志请传 `queue` |
| PC CLI | `python3 skills/hardware/phone-use/scripts/notify_queue/cli.py proactive --text "..." --source proactive` | `--source` 可选 `proactive`(默认)/`agent` |

### ChatHub `source` 语义（`MessageScreen.sourceLabel` / 面板行为）

| source | 写入者 | 手机端表现 |
|---|---|---|
| `proactive` | 主动消息（`niji_proactive` / `bubble_chat` / CLI) | **触发**交互角色弹出+朗读（`agent` 同效） |
| `agent` | `bubble_chat action=reply` 默认值；needs_user 主动提醒 | **触发**交互角色弹出+朗读（等价 proactive） |
| `niji` | Niji 普通对话流式回复（`ChatHub.streamAgent`） | 正常回复，只在面板/消息页显示，不主动弹屏 |
| `queue` | notify-queue 状态日志（`_bubble_status`） | 仅写入消息记录（「【队列】收到…」等），不弹窗不朗读 |
| `system` | App 本地提示（连接异常/已停止响应） | 本地系统消息 |
| `tool`（role=steps） | 工具调用执行过程聚合 | 对话里折叠的「执行过程 · N 步」气泡 |
| `text` / `voice`（role=user） | 用户在 App/悬浮面板输入/语音 | 用户消息 |

> 注意：直接把 `bubble_chat action=reply` 当“写条日志”用而不传 `source` 会触发主动弹窗；
> 后台状态日志必须传 `source="queue"`。队列 `needs_user` 结束态故意用 `source=proactive`
> 提醒主人确认。

## 会话记忆与跨会话隔离（2026-12-19）

- 规范键 `thread_id = <app>:<thread_key>`（微信 `wechat:alex`，B站 `bilibili:<key>`）；每会话独立上下文。
- 表：`threads`（状态/摘要/last_activity_at/独立 worker 会话）、`messages`（入站/出站原文）、
  `thread_memory`（该会话长期事实/偏好）、视图 `thread_brief`（待办索引：状态/摘要/消息数/未完成数）。
- worker prompt 注入「【本会话上下文】历史摘要 + 最近 12 条消息」，**不提供其他会话正文**；
  worker 输出新增可选字段 `reply_text`（实际发送原文）、`thread_summary`（1~3 句摘要）、
  `memory_notes`（长期事实，写 `thread_memory`）；缺失时摘要用确定性规则兜底。
- 每个 thread 使用独立 bridge worker 会话（`threads.worker_session_id`，达 `agent_session_max_calls`
  自动轮换）；`session-reset --kind worker` 会清空所有 thread 会话。
- 隐私：以上均为 `.agent/data/.../queue.sqlite` 本地运行数据，不进 git / knowledge/。

## 过期清理（prune 机制已实现，默认不启动）

- 手动执行：`cli.py prune --dry-run`（只统计）/ `cli.py prune`（执行）；**未挂到 watchdog/daemon 定时**。
- 阈值（settings）：`raw_message_ttl_hours=72`、`raw_keep_last=20`、`closed_thread_ttl_days=30`、
  `task_retention_days=14`、`event_retention_days=90`、`thread_summary_max_chars=600`。
- 规则：每会话保留最近 `raw_keep_last` 条；超 TTL 旧消息删除；过期已结束会话删 thread+messages+memory；
  过期 closed tasks / pool 终态 / events 删除；活跃会话与 thread_memory 不删。
- 会话索引查看：`cli.py threads [--limit]` / `cli.py thread <thread_id> [--limit]`。

## 运行与看护

- `niji-bridge-watchdog.sh` 每 2 分钟检查并拉起 `notify_queue/cli.py daemon --interval 8`，
  日志：`.agent/data/logs/notify-queue.log`。
- **轮询与 worker 解耦**：daemon 主循环每 8s 只做 poll（+入池/直通/精筛触发判断），
  triage/worker 在后台线程执行（单并发锁）；长任务期间新微信消息仍会及时入池排队，不再断触发。
- 常驻有效轮询：默认 `agent_enabled=0`，只入池+粗筛（零 token）；配置改后可即时生效（daemon 每轮读 settings）。
- 测试：`python3 skills/hardware/phone-use/scripts/notify_queue/selftest.py`（临时库 + stub HTTP，不碰手机/不烧 token）。

## 已知边界 / 注意

- PocketMCP 通知历史只在 App 进程内存（环形 100 条，App 重启清空）；池子在 PC 落盘持久化，
  但 App 重启期间新通知可能漏采。
- 微信在前台时系统不弹通知 → 轮询看不到；需要后续/另加读屏兜底。
- 用户读掉/清除通知只产生 removed 记录，posted 记录仍在手机内存列表 → watcher 仍会召回入池；
  如需「已读就不处理」可后续加规则（当前按需求：出现过微信通知就入池）。
- 精筛/worker 用专用持久 bridge 会话；同一会话累计 `agent_session_max_calls`（默认 20）次后
  自动轮换新建，也可 `session-reset` 手动清空（事件表记 `agent_session_rotated`/`agent_session_reset`）。
- 默认禁止自动发微信（`auto_reply_enabled=0`）；开启自动回复时请配好 `auto_reply_contact`
  白名单（或显式 `auto_reply_all=1`）与限频，并遵守平台规则（不群发、不刷量）。
- **持续对话**：worker 回复完必须让微信回后台（`home_after_worker=1` 由 pipeline 确定性调用
  `global_action home`），否则微信在前台时新消息不产生通知，队列收不到下一条。更优做法是事件驱动
  （通知→入池→Niji 回复→回桌面）而不是让子代理盯屏轮询（会占住会话并持续烧 token）。

## 通话类通知策略（call_policy）

- 默认 `call_policy=needs_user`：只对**新来电/通话邀请**（`invites you to … call`、incoming call、语音/视频通话邀请）不允许静默
  `skipped`；worker 返回 `needs_user` 并通过手机 App proactive 气泡提醒用户。
- `Voice call in use` / `Video call in progress` / `Tap to continue as voice call in progress` 属于通话进行中的重复系统状态提示，
  不是新来电邀请：不会触发 proactive/确认提醒（确定性归一为 skipped），避免一次通话反复让用户确认。
- 可改为 `skip`（允许跳过）：`notify_queue {"action":"config_set","key":"call_policy","value":"skip"}`
  或 CLI `python3 scripts/notify_queue/cli.py config set call_policy skip`。

## 多 App 通道与消息过滤（MCP `notify_queue`，2026-12-20）

不再需要为每个 App 新增 message skill：通过 `mcp__localfiles__notify_queue` 对话配置通道和消息规则，
worker prompt 已改为 App-aware（来源 App 从 thread_id 推导，自动选择 `phone_skill`；无专属子 skill 时按 launch-app+通用树操作）。

### 通道管理

```json
{"action":"channels"}
{"action":"channel_add","app":"B站"}                       // 或 app="bilibili" / package_name="tv.danmaku.bili"
{"action":"channel_add","app":"知乎","auto_reply":false}
{"action":"channel_add","app":"douyin"}
{"action":"channel_disable","app":"知乎"}                   // 关闭入池（保留历史）
{"action":"channel_enable","package_name":"com.zhihu.android"}
{"action":"channel_set","app":"bilibili","enabled":true,"auto_reply":true,"label":"B站"}
```

- 已知别名：wechat/微信、bilibili/B站/哔哩哔哩、zhihu/知乎、douyin/抖音、xiaohongshu/小红书、weibo/微博、
  x/twitter/推特、linkedin/领英、facebook/fb、whatsapp、discord、xianyu/闲鱼；也可直接传 Android 包名。
- 通道表 `channels(pkg PK, app, label, enabled, auto_reply, created_at, updated_at)`；新增通道默认 `auto_reply=0`
  （微信保持旧的全局 auto_reply 兼容），需要显式 `channel_set auto_reply=true` 才允许自动回复。
- `ingest_packages` 旧配置仍兼容，修改时自动同步通道启用状态；实际入池以 `channels.enabled=1` 为准。

### 消息过滤规则（支持 `app` 作用域）

`rule_add` 新增 `app` 参数（空=所有 App），新增 `require_keyword`（target 用 `|` 分隔多个候选词）：

```json
{"action":"rule_add","app":"bilibili","kind":"require_keyword","target":"私信|回复|@我"}
{"action":"rule_add","app":"bilibili","kind":"exclude_keyword","target":"点赞|关注|推荐"}
{"action":"rule_add","app":"zhihu","kind":"require_keyword","target":"邀请回答|私信|评论"}
{"action":"rule_add","app":"douyin","kind":"exclude_keyword","target":"直播推荐|作品更新"}
{"action":"rules","app":"bilibili"}
{"action":"rule_remove","id":5}
```

- `require_keyword`：标题/摘要不含任一关键词 → `filtered_out`；
- `exclude_keyword`：含任一 → `filtered_out`；
- 其它 `include_contact/include_keyword/exclude_contact/mention_only/quiet_hours/auto_reply_contact` 也支持 `app` 筛选；
- 正常模式（`filter_enabled=1`）由 `policy.score_thread` 统一应用；直通模式（`filter_enabled=0`）入池时也会应用
  app-scoped `require_keyword`/`exclude_keyword`，其余粗筛规则不生效。
- 可选 `config_set ingest_packages` 也能切换包，但推荐用 `channel_enable/channel_disable`。
