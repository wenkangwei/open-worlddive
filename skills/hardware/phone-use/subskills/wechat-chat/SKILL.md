---
name: wechat-chat
description: 微信聊天操作：读当前会话上下文、搜索/打开联系人会话、发送文字、发送相册图片、接受群邀请加入群聊并做树级/截图验证。
apps: [wechat, com.tencent.mm]
aliases: [微信, 回微信, 发微信, 回消息, 微信聊天, 发图, 加群, 群聊]
triggers: [微信消息, 回复联系人, 发送图片, 聊天记录, 微信未读, 加入群聊, 群邀请, 看群聊]
intent: [read, send]
risk: send
knowledge_in: .agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/knowledge/task/wechat-chat.json + common/facts.json
knowledge_out: .agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/knowledge/task/wechat-chat.json（candidate）
---

# wechat-chat — 微信聊天（读上下文 / 发文字 / 发图片）

**适用**：Niji 处理微信通知回复、看某联系人最新消息、按用户要求给某联系人发文字/图片。
**前置**：PocketMCP 在线、无障碍已开、微信已登录；操作期间遵守「一个屏幕一个驾驶员」。
**本机实测基线**：HUAWEI P30 lite（MAR-LX3A，EMUI 10 / Android 10，1080×2312），微信英文 UI，
`screen_state` 无障碍树**可读**（会话页能看到联系人名、消息文本、时间；`node_count≈30`）。

## 0. 先读屏，不要盲点

1. `mcp__pocketmcp__screen_state`（或 `screen_state`）确认 `foreground_package`；
   - 不在微信：`launch_app {"package_name":"com.tencent.mm"}`，等待 1~2s 再 `screen_state`；
   - 锁屏/无障碍不可用：先 `global_action {"action":"home"}` 或 `accessibility_control {"action":"status"}`，
     失败就回报用户，不要连续盲点。
2. 树里应能看到聊天标题（联系人名）、消息气泡文本、时间、输入框（EditText）。
   树缺失/空：用 `take_screenshot` 看图定位，仍失败重试 `screen_state` 1~2 次。
- **自绘/相机页早退**：若 `node_count < 5`（如微信相机只有 Close/Tap to take photo 几个节点），
  不要盲点/多次重试：`global_action {"action":"back"}` 退一次，仍 <5 就停止并回报 `needs_user`（说明相机/自绘页
  无障碍不可操作）。微信「拍照」类请求不要卡在相机里。

## 1. 打开目标联系人会话

- 已在目标会话（标题 = 联系人）：直接下一步。
- 不在：优先用搜索而不是滚长会话列表：
  1. `global_action {"action":"back"}` 到会话列表（或首页顶部搜索图标；
     树里找含 "Search"/搜索 的按钮，`tap {"text":"Search"}`）；
  2. 点搜索输入框 → 用 `workflow_automation` 的 `action:"type"`（`parameters.text` 直接写联系人名，
     中文可用）或聚焦后输入；
  3. 在结果中点联系人名（`tap {"text":"Alex","exact":true}`，多结果用 `occurrence`）；
  4. `screen_state` 复核标题是目标联系人。
- 每次点击后必须 `screen_state` 闭环确认，不要连点。

## 2. 读上下文

- `screen_state` 收集当前可见聊天消息文本（树里每条约一个 TextView；时间单独节点）；
  只把当前会话内容用于本任务，不与其他会话混用。
- 需要更早记录：`scroll_screen {"direction":"up"}` 少量滚动后再读；不要无限翻。

## 3. 发送文字

1. 点输入框（树里 `className` 含 `EditText` 的可点节点中心；或 `tap {"text": ...}`；
   树里是 "Hold to Talk" 时先用输入法/键盘图标切换文字输入）。
2. 输入文字（按可靠性）：
   - **首选** `mcp__pocketmcp__workflow_automation`：
     `{"workflow_name":"wechat_type","steps":[{"action":"type","parameters":{"text":"<回复原文>","clear_first":true}}]}`；
   - 兜底（PC 端或 Niji 能构造 base64 时）：`mcp__pocketmcp__shell`
     `am broadcast -a ADB_INPUT_B64 --es msg <base64(temp) + ADB_INPUT_B64?` —— 按现有 wechat-send 经验，
     **中文一律 B64 通道**，不要用 `ADB_INPUT_TEXT`/`shell input text`。
3. `screen_state` 确认输入框里出现文本且出现 `Send`/发送 按钮。
4. `tap {"text":"Send"}`（或发送按钮 bounds 中心）→ 等 1~2s → `screen_state` 复核：
   - 聊天区出现刚发的消息文本；
   - 输入框清空。
   两者同时满足才算发送成功；否则记为失败并回报，不要假报成功。

## 4. 发送图片（相册）

> 流程参照 PocketAgent phone-control `wechat-chat`，本机坐标/按钮以 `screen_state`/截图为准（**待实机完整验证**）。

1. 在聊天输入栏点 `+`/附件按钮（树里找 content_description 含 more/plus 的按钮；或截图定位）。
2. 点 `Album`/相册（菜单第一项）；进入系统相册/图片选择器。
3. 选目标图片（默认第一张 `(row1,col1)` 网格；如指定图片需按缩略图内容/截图确认）。
   选中后底部变成 `Send(1)`/发送(1)。
4. 点发送 → 等 2s → `screen_state`/截图复核聊天区出现图片气泡；不要在聊天里点红包/转账/位置。
5. 若用户只是要「把某个文件/截图发到微信」而图不在相册：先走其他上传/保存路径（如
   `take_screenshot` 存 PC 不直接相册）并告知用户限制，不要强发错图。

## 4.5 加入群聊（群邀请卡片）

1. 打开邀请人（如 Alex）的聊天会话，找到 `Group Chat Invitation` / 邀请你加入群聊 卡片。
   卡片文字节点本身不可点：用截图定位卡片区域，点卡片中心（避开卡片下方紧跟的聊天文字）。
2. 进入群资料页后可能先空白加载 1~3s，等出现群名/人数和底部绿色 `Join group` 按钮。
   - 该确认页 **`screen_state` 会报 `No active window`**（无障碍树不可用）：只用 `take_screenshot` 定位。
   - **坐标换算**：设备原生分辨率 1080×2312，而 `take_screenshot` 输出 1080×2107；
     `tap` 用的是原生坐标 → `tap_y ≈ 截图原图 y × 1.097`（x 不变）。
     例：按钮截图中心 y≈1717 → 传 `{"x":540,"y":1880}`（点 1717 本身点不动）。
3. 点 `Join group` 后按钮出现转圈即成功；等 2s 再截图：标题变为群名(人数)、进入聊天页。
   `screen_state` 此时可能仍不可用，用 `take_screenshot` 闭环确认。
4. 进群后可点右上角 `...` 看 `Chat Info`：成员列表/群公告/群人数（只读观察即可）。
   新群聊天区可能只有入群系统消息（一长串成员名），先往上滑看有没有历史消息，再决定是否汇报。
5. 边界：只接受用户/饲主明确让你加的群；进群后不主动发言、不点红包/转账/链接。

## 5. 边界与回写

- 只给用户明确指定/授权回复的联系人发消息；群聊/陌生人/公开动作按 SOP 确认。
- 不点红包、转账、位置、收藏、公众号付费等。
- 任务结束（发送/读取）后由宿主统一 `global_action {"action":"home"}` 退后台；
  如手动退出请回到桌面，避免微信留前台导致后续新消息不产生通知。
- 通用新坑用 `mcp__localfiles__phone_skill` `action=knowledge_add`（subskill=wechat-chat）写入任务知识库；已有条目验证用 `knowledge_verify`。只写通用 UI 操作事实，不写聊天原文、联系人隐私、手机号、验证码、账号。

## 写回知识库

任务收尾前，如有新的通用坑/步骤，调用 `mcp__localfiles__phone_skill`：

- 新经验：`action=knowledge_add`（`subskill=wechat-chat`, `problem`, `solution`, `detail`, `conditions`, `tags`）→ 写 candidate；
- 验证已有条目：`action=knowledge_verify`（`id`, `success=true|false`）；
- 只写通用 UI 操作事实，不写联系人/聊天正文/手机号/验证码/账号等隐私。
