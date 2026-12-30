# Niji Phone backend

Niji Phone App 只跟本目录的 **bridge** 说话；具体 harness 是可替换 backend。

```
Android App
  │ POST /v1/chat/stream  (JSON)
  ▼
bridge.py (stdlib HTTP + SSE)
  │ ClaudeCodeBackend
  ▼
claude -p --output-format stream-json --resume <id>
```

## 启动

```bash
cd apps/companion/backend
python3 bridge.py --host 127.0.0.1 --port 8791
# 可选鉴权
NIJI_BRIDGE_TOKEN=... python3 bridge.py --port 8791
```

## API

| Method | Path | 说明 |
|---|---|---|
| GET | `/v1/health` | backend/版本/能力 |
| GET | `/v1/skills` | 仓库 skills + `~/.claude/skills` 目录 |
| GET | `/v1/sessions` | 会话列表 |
| POST | `/v1/sessions` | `{"title":"..."}` |
| POST | `/v1/chat` | 非流式；返回最终文本 |
| POST | `/v1/chat/stream` | SSE；`delta/tool_call/tool_result/done/error` |
| GET | `/v1/chat/stream?session_id=&text=&skill=` | SSE 便捷入口 |
| POST | `/v1/cancel` | 终止当前 turn（含强制断开卡死 client / 子进程） |
| GET | `/v1/busy` | `sessions` + `streams`（活动/最近事件/心跳时间）+ `stalled` |
| POST | `/v1/timing` | 手机端耗时埋点回传（JSON；只记时长/ID，不记正文） |

会话：

```json
POST /v1/sessions -> {"id":"niji-...", "backend":"claude_code", ...}
POST /v1/chat/stream
{"session_id":"niji-...", "text":"早安", "skill":"software/persona-engine"}
```

skill 机制：backend 把选中的 `SKILL.md` 追加到 Claude Code 的 system prompt，并在 prompt 中标记“必须使用该 skill”；同时 `/v1/skills` 提供目录。

## 心跳 / 超时 / 卡死自愈（P0-1）

- SSE：`/v1/chat/stream` 先回响应头；同 session 串行锁等待期间每 `NIJI_SSE_HEARTBEAT_S`（默认 5s）
  发 `{"type":"heartbeat","phase":"waiting_lock",...}`，等锁超过 `NIJI_LOCK_WAIT_TIMEOUT_S`（默认 120s）
  返回 `error: session_busy_timeout`（非流式 `/v1/chat` 等锁超时返回 409）；静默期心跳带
  `elapsed_ms/last_event_age_s/session_id`。后端事件（delta/tool_call/tool_result/notice/heartbeat/done/error）
  才算真实活动；后端超过 `NIJI_STREAM_IDLE_TIMEOUT_S`（默认 300s）无事件 → 自动 `cancel` 并返回
  `error: backend_idle_timeout`（`<=0` 关闭）。
- 后端清理：persistent SDK 每轮有 query 超时（`NIJI_BACKEND_QUERY_TIMEOUT_S` 默认 60s）、connect 超时
  （`NIJI_BACKEND_CONNECT_TIMEOUT_S` 默认 60s）与消息空闲超时（`NIJI_BACKEND_IDLE_TIMEOUT_S` 默认 300s），
  超时/取消时 interrupt → 强制断开 client（杀子进程）并释放 busy；SDK 思考静默期发内部
  `heartbeat`。`claude -p` 按行读加空闲超时，取消/断开/超时时终止并回收 `claude` 子进程（不再留孤儿）。
- 看门狗：`scripts/bridge_watchdog_check.py` 检查 `/v1/health`（连续 2 次失败 → 重启 bridge）与
  `/v1/busy`（活跃 stream 超过 `NIJI_WATCHDOG_STUCK_TIMEOUT_S` 默认 600s → `POST /v1/cancel all=true`，
  下一轮仍未恢复 → 重启 bridge；401/403 仅记鉴权告警、不触发重启）；由 `scripts/niji-bridge-watchdog.sh`
  （cron 每 2 分钟）调用，日志写入 `.agent/data/logs/niji-bridge-watchdog.log`。
- 自检：`python3 apps/companion/backend/bridge_selftest.py`（心跳、等锁超时、busy/stalled、两种 backend
  空闲超时清理、看门狗检查脚本；不依赖手机/外部服务）。

## 已验证

- `health`：Claude Code 2.1.337，persona_chars 2674
- 多轮：同一 `session_id` 第二次自动 `--resume`，能复述上一轮
- SSE：delta + done + `[DONE]`，连接会关闭
- skill：`software/persona-engine` 注入成功
- 工具默认禁用：`NIJI_DISALLOWED_TOOLS`（默认 `Bash,Edit,Write,Read,Glob,Grep`；P0 安全）
- 可选工具组（手机 App「工具授权」面板按 session 动态开关，body `tool_grants`）：
  默认开启：`web_search`(WebSearch) / `web_fetch`(WebFetch) / `agent`(Agent,Task) / `pocketmcp`(15) /
  `feishu`(7) / `localfiles`(11，含 `memory`) / `workspace`(1)；
  默认关闭（高权限/实验）：`voice_call`(voice_record, transcribe_audio, call_audio, volume_control) /
  `claude_bash`(Bash) / `claude_read`(Read,Glob,Grep) / `claude_write`(Write,Edit) /
  `claude_skills`(Skill + persistent `skills="all"`/`setting_sources=["user"]`)。
  `Session.tool_grants=None` 用默认开启集合，`[]` 全关；persistent client 授权变化自动重连。

## 当前限制

1. **外部 harness**：Claude Code 是外部进程；P0 属临时联调，和“运行时自包含”红线冲突，后续 vendor/替换。
2. **工作目录**：当前从仓库根跑，Claude Code 会看到仓库上下文；正式版应放独立 agent workspace。
3. **工具/审批**：默认全禁；P1 再接 phone-control/MCP 和审批门。
4. **Paradise fallback**：`paradise_client.py` 仍保留；能力弱，只作为对照。


## TTS 与工具权限

- `GET /v1/tts?text=...`：本机 Piper（`zh_CN-huayan-medium`）返回 WAV；
  App 用 MediaPlayer 播放，Android TTS 兜底。
- Claude Code 需要显式 `--allowedTools` 才能调 MCP；默认白名单见
  `claude_code_backend.py`（launch_app/list_apps/screen_state/take_screenshot/
  notifications/accessibility_control/shell/tap/intelligent_action）。

## 耗时埋点（latency.jsonl）

- 位置：`.agent/data/logs/latency.jsonl`（只记时长/长度/引擎/turn id，不记消息正文/私聊内容）。
- 关联键：手机每次 turn 生成 `turnId`，在 `/v1/chat/stream` 与 `/v1/tts` 请求头带 `X-Niji-Turn`；
  手机结束朗读后 POST `/v1/timing` 同一 `turnId` 补齐客户端时间点。
- 事件类型：
  - `chat_turn`：`spawn_ms`（claude -p 进程/MCP 冷启动）、`first_event_ms`、`first_delta_ms`（TTFT）、
    `done_ms`、`chars`、`tool_calls`、`error`（`mode=stream|sync`）。
  - `tts`：`text_len/clean_len`、`total_ms`、`engine`（cosyvoice/piper/edge）、`audio_bytes`。
  - `phone_timing`：`first_delta_ms`、`done_ms`、`first_tts_chunk_ms`、`first_audio_ms`、
    `audio_done_ms`、`chunks`、`audio_completed`（以用户点击发送为 0 点）。
- 汇总查看：
  ```bash
  python3 apps/companion/backend/latency_report.py --last 10
  python3 apps/companion/backend/latency_report.py --json --last 20
  ```
- 手机端 TTS：流式回复按句末标点（≤48 字）即时切段并预取下一段音频（本地缓存文件 → MediaPlayer），
  不再等 onDone 后整段串行请求；失败/超时才回退 Android TTS。- 手机端 TTS：流式回复按句末标点（≤48 字）即时切段并预取下一段音频（本地缓存文件 → MediaPlayer），
  不再等 onDone 后整段串行请求；失败/超时才回退 Android TTS。

## Agent 工作区 / 技能数据隔离（2026-12-21）

- 文件工作区（`mcp__localfiles__workspace`）按 scope 物理分区：
  ```text
  .agent/workspaces/<workspace_id>/agents/<agent_id>/workspace/
  .agent/workspaces/<workspace_id>/agents/<agent_id>/workspace_audit.jsonl
  ```
  scope 来自 backend 注入的 `NIJI_MEMORY_WORKSPACE_ID` / `NIJI_MEMORY_AGENT_ID`（默认
  `niji/niji-phone`；飞书 `niji/feishu-niji`），MCP 子进程固定，agent 不能自行切换。
  旧 `.agent/data/companion/workspace/` 已迁移到 Niji 默认路径；`WB_NIJI_WORKSPACE` / `NIJI_AGENT_WORKSPACE`
  仅作测试/部署覆盖。
- phone-use RSI 知识库/草案/审批/学习事件也按 scope 分区：
  ```text
  .agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/{knowledge,approval.json,learning/}
  ```
  旧 `knowledge/`、`learning/` 已迁移到 `agents/niji/niji-phone/`；`notify-queue/queue.sqlite` 仍是设备级共享队列。
- 框架技能仍在共享 `skills/`（git 版本化）；agent 创建的草案在各自分区，`promote-draft` 审核后才进入
  `skills/hardware/phone-use/subskills/`，并记录 `origin_workspace_id/origin_agent_id`。

## 长期记忆 / 工作状态 / Checkpoint（Phase 2，2026-12-21）

- 存储：`.agent/data/runtime/memory/memory.sqlite`（SQLite WAL + FTS5；纯运行数据，不进 `knowledge/`/git）。
- 隔离：所有表/查询强制带 `(workspace_id, agent_id)`；bridge session 默认 `niji / niji-phone`，
  可由 `NIJI_MEMORY_WORKSPACE_ID` / `NIJI_MEMORY_AGENT_ID` 启动环境覆盖；`session_id` 再隔离工作状态、
  run/checkpoint/tool ledger。
- MCP 工具：`mcp__localfiles__memory`（归属 `localfiles` 工具组，手机端已有授权开关）：
  - `write/read/search/list/forget`：跨会话长期记忆；`write` 同 key 覆盖，支持 kind/tags/importance/pinned；
  - `working_get/working_set`：当前会话目标/状态 JSON（versioned）；
  - `recovery_status/stats`：查看最近 run / 未恢复失败 / 统计。
  - 权限隔离 scope 由 backend 注入 MCP 子进程 env（`NIJI_MEMORY_*`），agent 不能切换 workspace/agent。
- 自动观测（`ClaudeCodeBackend.chat_stream` wrapper + `PersistentClaudeBackend._run_turn`）：
  - 每轮创建 `runs`（running→done/failed/cancelled/incomplete），工具调用写 `tool_ledger`
    （tool_use_id/input_hash/side_effect/idempotency_key/result_preview），每个关键步骤写 `checkpoints`；
  - 轮末写 `working_memory`（goal + last_user/last_assistant/turns/recent）；
  - 外部失败分类（`network/timeout/rate_limit/auth/context_limit/cancelled/interrupted/external/unknown`）；
    下一次同 session 回合一次性注入“上次任务中断恢复信息”（目标、错误、checkpoint、副作用工具列表），
    要求先核对状态再继续，避免重复 tap/发送类副作用；
  - 新 harness 会话建立时注入 `pinned`/与当前用户消息相关的长期记忆（可能过期，提示核对）；
  - 记忆/观测失败自动降级，不阻断正常对话。
- 自测：`python3 apps/companion/backend/agent_memory.py selftest`（FTS 搜索、覆盖、隔离、working、
  run/checkpoint/ledger、错误分类、一次性恢复）。
- 暂未做：自动从对话抽取长期记忆（目前由 Niji 调 `memory write` 显式记录）；恢复不是自动重放工具
  调用，而是把 checkpoint/副作用列表交回给 agent 决策；暂未实现向量检索。

## 主会话上下文轮换（② 长会话）

自动上下文轮换（手机端 session id 固定不变，内部 harness 上下文窗口切换，对用户无感）：

- **轮数**：`NIJI_SESSION_MAX_TURNS=60` — 同一 bridge session 累计达到 N 轮后下一轮换新 harness `--session-id`。
- **话题/任务差异**：`NIJI_TOPIC_SWITCH=1`（默认开）、`NIJI_TOPIC_MIN_TURNS=4`、`NIJI_TOPIC_OVERLAP_THRESHOLD=0.15` —
  用户当前消息与最近 3 轮话题词重叠极低、且像新任务（或出现「换个话题」等显式切换）时，在进入本轮前切新上下文；
  指代词/短承接（那/继续/为什么…）不触发。
- **体积/空闲**：`NIJI_SESSION_MAX_CHARS=180000` 累计字符、`NIJI_SESSION_IDLE_HOURS=12` 空闲小时。
- **交接摘要（Working Memory 雏形）**：轮换时先发 `notice`，再调用一次轻量 `claude -p`（无工具/无 MCP/
  不持久化，超时 `NIJI_HANDOFF_TIMEOUT_S=25s`）把旧会话记录（已有 handoff + 旧转录尾部 user/assistant
  文本 + 最近轮次）压成固定结构交接卡（【目标】【关键事实/决定】【已完成】【未完成/待办】【用户偏好/约束】
  【重要实体/链接】，≤`NIJI_HANDOFF_MAX_CHARS=1500` 字），存 `Session.handoff` 并注入新会话；
  下次轮换把旧 handoff 一起再摘要（递归压缩，避免跨多轮断层）；摘要失败/超时自动退化到
  “旧 handoff + 最近 2 轮摘录”。`type=topic` 优先只带摘要、不带旧话题原文。
- 除交接摘要外还带 `NIJI_SESSION_KEEP_RECENT=4` 轮最近对话原文（type=topic 且无摘要时只带最后 1 轮且标注
  “话题已切换，仅供回指”，旧会话首次轮换从旧转录尾部恢复）；`NIJI_SESSION_MAX_TURNS=0` 可关闭。
- **用户提醒**：轮换时 bridge 在 SSE 中先发 `{"type":"notice","text":"…","reason":"turns|chars|topic|idle"}`；
  手机端写入 ChatHub（source=session，Message 页显示「会话整理」），如“刚才聊的内容有点多啦～…开一段新的对话继续”。
- `session.recent/context_resets/context_chars/last_turn_ms` 存于本地 `.agent/data/companion/sessions.json`
  （runtime，不进 git/knowledge）；`chat_turn` 埋点带 `context_reset/context_reset_reason/context_resets`。

## Persistent backend（Claude Agent SDK，灰度默认）

- 由 `NIJI_AGENT_BACKEND=claude_sdk` 选择 `persistent_claude_backend.py`：
  每个 bridge session 一个常驻 `ClaudeSDKClient`（底层仍 Claude Code harness），MCP 常连；
  事件映射为 `delta/tool_call/tool_result/done/notice`，支持 `interrupt` 取消、`/v1/busy`、
  跨 bridge 重启 `resume`；轮换时断开旧 client、新建 client 并注入 handoff/recent。
- 运行环境需能 import `claude_agent_sdk`（本机 `/usr/bin/python3`）；watchdog 已切到
  `/usr/bin/python3` 且默认 `NIJI_AGENT_BACKEND=claude_sdk`；临时回退：
  `NIJI_AGENT_BACKEND=claude_code` 重启 bridge 即走原 `claude -p`。
- `done` 事件带 `usage`（含 `cache_read_input_tokens`/`cache_creation_input_tokens`）与
  `total_cost_usd`；bridge 写进 `latency.jsonl`，`latency_report.py` 显示 `cache_hit_rate`。

## phone_skill RSI 知识库（快循环）

- 存储：`.agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/knowledge/`（默认 Niji 为 `agents/niji/niji-phone/`；每个 subskill 独立 `task/<subskill>.json`、
  `common/facts.json`、`device/<model>.json`、`drafts/<name>/SKILL.md`）；运行数据不进 skill 目录。
- `mcp__localfiles__phone_skill` 扩展 actions：`knowledge_query/show/add/verify`、`draft_skill`、
  `approval_get/set`（`confirm=true`）、`learning_events`；`show` 自动附该子 skill L0 摘要。
- 机制：candidate → 同一问题独立验证 ≥2 次 → stable；冲突保留；`phone_kb.py expire` 标记过期；
  审批策略 `approval.json`：`off/ask/auto_check/auto`（默认 ask，可按 subskill 覆盖）。
- 正式 `SKILL.md`/`experience.md` 更新仍走 self-evolve 慢循环（冻结考卷）；项目复盘写 `knowledge/kb/cases/`。

## skill / subskill 运行指标（skill_metrics.jsonl）

- 存储：`.agent/data/logs/skill_metrics.jsonl`（append-only 原始事件，一行一条；不记入参/回复正文）。
  `skill_tool` 记录 tool/action/ok/is_error/retry_index/duration_ms/input_hash；`skill_run` 记录 turn 汇总
  （skill/subskill/source/status/tool_calls/tool_errors/retries/duration_ms/knowledge_actions）。
- 归属：`phone_skill show name=<subskill>` 或 `knowledge_add subskill=...` 之后本 turn 的手机工具归该 subskill；
  未加载子 skill 记 `phone-use/generic`；`draft_skill` 记 `draft:<name>`。
- 报表：
  ```bash
  python3 apps/companion/backend/skill_metrics_report.py [--last N] [--subskill X] [--json] [--csv]
  ```
  输出 calls / pass% / clean% / tool_err% / retry per turn / tools per turn / avg_ms / p95_ms + tool 明细。
- 与 `scoreboard.sqlite`（离线冻结考卷 eval_run/skill_version）互补：前者是真实调用，后者是实验门禁。
