---
name: remote-ops
description: 飞书 owner 远程运维通道：只读查看项目/自进化状态，或经 owner 交互卡片按钮（确认/取消）或文字「确认 <token>」二次确认后触发 self-evolve ticker、提交代码修改任务、回滚提交；所有动作白名单+审计。
---

# remote-ops · 飞书远程运维（自进化/代码修改触发）

当手机 App 升级出问题/远程需要修项目时，通过**独立于手机 App 的飞书通道**让 Niji 查看状态、
触发 `auto-evolve-tick.sh` 修复代码或回滚提交。本 skill 只做受控运维，不开放任意 shell。

## 安全模型（硬约束）

1. **只对飞书 owner 会话开放**：`feishu_channel.py` 从 `.agent/secrets/feishu.json` 读取
   `owner_open_ids` / `owner_chat_ids`（也接受单数 `owner_open_id` / `owner_chat_id`）；
   未配置时仅允许**私聊 p2p 首次消息自动绑定** owner 到 `.agent/data/runtime/feishu_owner.json`。
   非 owner 消息直接被拒绝；`agent_core` 只对 owner 会话挂载 `repoops` MCP（server 名 `repoops`）。
2. **写操作二次确认**：`request_evolve` / `request_code_change` / `request_revert` 只创建待确认
   token（`.agent/data/runtime/remote_ops/pending/<token>.json`，10 分钟一次性），并向 owner 飞书会话
   发送交互卡片（确认执行/取消按钮，回调值 `{act, token}`；卡片发送失败自动退回文字提示）。owner 可在
   卡片点按钮，或兼容旧方式回复 `确认 <token>` / `取消 <token>`，由 `feishu_channel` 调
   `confirm_pending()` / `cancel_pending()` 执行。LLM 无法自行确认。
   - **token 绑定**：pending 记录动作、任务摘要（task）、过期时间（expires_at）、发起会话
     `chat_id`、操作者 `open_id`（由 MCP env `NIJI_OPS_CHAT_ID` / `NIJI_OPS_OPEN_ID` 注入），以及
     确认卡片发送后回填的 `card_message_id`。确认/取消必须同时匹配操作者、会话与卡片来源；不匹配拒绝且
     不消费（防越权/防跨会话重放）。
   - **回调鉴权**：`repo_ops.verify_card_callback()` 校验 `header.app_id == 本应用 APP_ID`（来源）、
     配置的 `verification_token`（`secrets/feishu.json` 的 `verification_token` 或 env
     `FEISHU_VERIFICATION_TOKEN`，常量时间比对 `header.token`）以及 HTTP 回调签名
     `sha256(timestamp+nonce+encrypt_key+body)`（配置 `encrypt_key` / `FEISHU_ENCRYPT_KEY`，存在
     `X-Lark-Request-*` 头时校验，伪造签名拒绝）。WS 长连接本身由 SDK 用 app_id/app_secret 鉴权；
     建议在 feishu.json 补 `verification_token`（事件订阅页获取）以获得额外 token 校验。
   - **owner 限制**：卡片回调 `is_owner_strict()` 只认已配置/已绑定 owner，不做自动绑定；非 owner 拒绝并审计。
   - **幂等防重放**：pending 以 `unlink` 原子消费 + `.agent/data/runtime/remote_ops/consumed/<token>.json`
     记录结果（confirmed / cancelled / expired）。重复点击、取消后确认、过期后点击均明确回报提示且不执行，
     并把旧卡片按钮替换为最终状态卡片（已确认/已取消/已过期，无按钮）。
   - **卡片生命周期回执**：确认后立即把卡片更新为「执行中」（蓝色，移除按钮）；`evolve_request` 由
     `evolve_runner.py` 完成后经 outbox 用 `PATCH /im/v1/messages/:message_id` 原地更新为「成功」
     （绿色）或「失败」（红色）并同时发文字回执；`revert_commit` 因可能超过回调 3s，后台线程执行后
     更新卡片为成功/失败并补文字；取消点击直接把卡片更新为「已取消」（灰色）。
   - 飞书开放平台配置：事件与回调 → 回调配置订阅 `card.action.trigger`（卡片回调）并选择长连接接收；
     未订阅时卡片仍可发送、旧文字确认仍可用。lark-oapi 1.9.0 ws 丢弃 CARD 帧（上游 issue #126/PR #177），
     `feishu_channel._patch_lark_ws_card_frames()` 将 CARD 帧改走 EVENT dispatcher 并回写响应。
3. **白名单动作**：`evolve_request`（写 `.agent/data/auto-evolve.request` + 后台跑
   `scripts/auto-evolve-tick.sh`，后者用受控 `claude -p` 实现/验证/commit/push）、
   `revert_commit`（工作区干净才 `git revert --no-edit` + push；失败自动 abort）。
4. **审计**：所有 pending/确认/拒绝/回滚/runner 完成写 `.agent/data/logs/remote-ops.log`。
5. 不提交 secrets / `.agent` 数据；不改 `evals/` 冻结考卷（由 worker prompt 红线约束）。

## 工具（MCP `repoops`）

| 工具 | 类型 | 说明 |
|---|---|---|
| `repo_status` | 只读 | git 分支/HEAD/脏树、auto-evolve last-seen/日志尾部、待办数、更新源 health |
| `evolve_status` | 只读 | 自进化 ticker 状态摘要 |
| `list_progress_todos` | 只读 | PROGRESS.md 可自动推进未勾选待办 |
| `request_evolve(task)` | 写（确认） | 提交自进化/修复任务 → 返回 `确认 <token>` 提示 |
| `request_code_change(task)` | 写（确认） | 代码修改任务（带验收标准），走同一受控 worker |
| `request_revert(sha, reason?)` | 写（确认） | 回滚指定提交 |

## 飞书使用流程

1. 私聊机器人（如「查一下自进化状态」）：owner 会话自动拥有只读 `repoops` 工具；
2. 「帮我修一下 xxx / 触发自进化做 xxx」：agent 调 `request_evolve`，飞书会话收到交互卡片
   （确认/取消按钮 + token），agent 同时回复待确认说明；
3. owner 点击卡片「确认执行」（或回复 `确认 <token>`）：`feishu_channel` 本地校验 owner + token →
   原子消费 pending → 写 request 文件 → detached `evolve_runner.py` 跑 `scripts/auto-evolve-tick.sh`
   （必要时 pull）；卡片更新为已确认状态；
4. 完成后 runner 把结果追加到 `.agent/data/runtime/feishu_outbox.jsonl`，feishu_channel 轮询
   并发回对应会话（新提交/日志尾部/失败原因）。
5. 点击卡片「取消」（或回复 `取消 <token>`）取消待确认请求，卡片更新为已取消。

## 配置 owner（推荐显式配置）

`.agent/secrets/feishu.json` 可加：
```json
{
  "owner_open_ids": ["ou_xxx"],
  "owner_chat_ids": ["oc_xxx"]
}
```
未配置时：仅 p2p 首次消息自动绑定；群聊/非首聊 owner 不开放运维工具。

## CLI（调试/自检）

```bash
python3 scripts/repo_ops.py status           # 只读状态 JSON
python3 scripts/repo_ops.py evolve-status
python3 scripts/repo_ops.py todos
python3 scripts/repo_ops.py create-pending --action evolve_request --task "修 xxx"
python3 scripts/repo_ops.py selftest         # 安全模型/签名/过期/重复/取消后确认等单测
python3 scripts/repo_ops_mcp.py              # stdio MCP（由 agent_core 挂载）
python3 ../../../apps/companion/backend/feishu_channel.py --selftest  # 卡片回调链路回归（伪造签名/越权/重放/回执）
```

## 关键文件

- `scripts/repo_ops.py`：状态查询 / pending 管理 / confirm 执行 / revert / outbox
- `scripts/repo_ops_mcp.py`：MCP stdio 桥（只给 owner 飞书会话）
- `scripts/evolve_runner.py`：后台运行 auto-evolve-tick 并写飞书回执
- `apps/companion/backend/feishu_channel.py`：owner 白名单 / 文字确认拦截 / 交互卡片发送与按钮回调
  （`on_card_action`、`_patch_lark_ws_card_frames`）/ outbox 发送
- `apps/companion/backend/agent_core.py`：仅 owner 会话挂载 `repoops` MCP
- `scripts/auto-evolve-tick.sh`：把 request 文件里的显式需求注入 prompt（最高优先级）
