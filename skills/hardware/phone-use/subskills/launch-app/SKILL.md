---
name: launch-app
description: 通用打开指定 App 并用 screen_state 复核前台包名；处理锁屏/无障碍不可用/匹配不到 App 的基础诊断。
apps: [*]
aliases: [打开App, 启动应用, 打开应用, launch]
triggers: [打开微信, 打开B站, 启动App, 前台包名]
intent: [navigation]
risk: safe
knowledge_in: .agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/knowledge/task/launch-app.json + common/facts.json
knowledge_out: .agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/knowledge/task/launch-app.json（candidate）
---

# launch-app — 打开 App + 前台校验

**适用**：任何「打开/切到某 App」任务的第一步，或需要确认当前前台是哪个 App。
**前置**：PocketMCP 在线、无障碍已开；屏幕解锁。

## 步骤

1. 调 `mcp__pocketmcp__launch_app`：
   - 已知包名优先：`{"package_name":"com.tencent.mm"}` / `{"package_name":"tv.danmaku.bili"}`；
   - 否则 `{"app_name":"微信"}`（中文名）。
2. 等 1~2s；`mcp__pocketmcp__screen_state` 检查 `foreground_package`：
   - 成功：得到是该包名（如 `com.tencent.mm` / `tv.danmaku.bili`）；
   - 返回 `screen_state_verified:false`：再等 1s 重新 `screen_state`；仍不对再重试一次 launch。
3. 失败分支：
   - 提示可启动列表为空/`total_launchable` 异常小 → 调一次 `accessibility_control {"action":"status"}` 或
     `global_action {"action":"home"}` 获取真实错误，直接回报，不要反复枚举/换包名；
   - 锁屏：提示用户解锁（不尝试破解锁屏密码/图案）；
   - 无障碍关闭：用 `accessibility_control {"action":"enable"}` 尝试开启（本机已授权 WRITE_SECURE_SETTINGS）。
4. 打开后按具体任务转对应子 skill（如 `wechat-chat`、`bilibili-search`）。

## 常用包名（本机）
- 微信 `com.tencent.mm`
- 哔哩哔哩 `tv.danmaku.bili`
- PocketMCP `com.pocketmcp`

## 写回知识库

任务收尾前，如有新的通用坑/步骤，调用 `mcp__localfiles__phone_skill`：

- 新经验：`action=knowledge_add`（`subskill=launch-app`, `problem`, `solution`, `detail`, `conditions`, `tags`）→ 写 candidate；
- 验证已有条目：`action=knowledge_verify`（`id`, `success=true|false`）；
- 只写通用 UI 操作事实，不写联系人/聊天正文/手机号/验证码/账号等隐私。
