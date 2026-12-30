---
name: bilibili-search
description: B站（哔哩哔哩）内搜索：打开 App、点搜索框、输入关键词、读取结果/推荐并汇报；只读不评论不互动。
apps: [bilibili, tv.danmaku.bili]
aliases: [B站, 哔哩哔哩, 搜索B站, 找视频, 搜电影]
triggers: [B站搜索, 哔哩哔哩, 找电影推荐, 搜视频, UP主]
intent: [read, search]
risk: read
knowledge_in: .agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/knowledge/task/bilibili-search.json + common/facts.json
knowledge_out: .agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/knowledge/task/bilibili-search.json（candidate）
---

# bilibili-search — B站搜索/只读浏览

**适用**：用户让 Niji 去 B站搜电影/视频/UP主、看推荐列表、读结果。
**实测基线**（2026-12-19，本机 P30 lite EMUI10）：`launch_app {"package_name":"tv.danmaku.bili"}` 后
`screen_state` 可读：底部 `消息,按钮`、`首页`、`我的` 等，以及视频标题/UP主/播放量文本（37+ 节点）。
**铁律**：只读；不发弹幕、不评论、不点赞、不投币、不分享、不登录/不支付。公开发布类动作必须先问用户。

## 步骤

1. `launch_app {"package_name":"tv.danmaku.bili"}`；等 2~3s；
   `screen_state` 确认 `foreground_package == "tv.danmaku.bili"`（未打开再试一次）。
2. 找搜索入口：树里找 `搜索`/`Search` 文本或 content_description；通常首页顶部有搜索按钮
   （树中可能显示 `搜索，按钮` 或 `搜索栏`），点它进入搜索页。
3. 输入关键词：
   - 点搜索输入框（EditText 节点）；
   - 用 `workflow_automation` `action:"type"` 写关键词（中文可直接）；
   - 提交：点搜索页右侧 `搜索`/确认 按钮，或输入法回车/搜索键（以树出现结果为准）。
4. 读结果：
   - `screen_state` 读取首屏结果卡片文本（标题、UP主、播放量、时长等）；
   - 需要更多：`scroll_screen {"direction":"up"}` 1~2 次后重新 `screen_state`，最多滚动 2~3 屏；
   - 只汇报树里实际出现的文本，不编造评分/排行。
5. 电影/影视频道（若用户问电影推荐）：在首页找到 `影视`/`电影` 标签并点开，再读榜单卡片；
   同样只读树中文本。
6. 读完后 `global_action {"action":"home"}` 回桌面释放屏幕。

## 失败处理 / 边界

- `screen_state` 节点不足或页面是自绘：用 `take_screenshot` 看图辅助定位，再 `tap` 坐标（点击前重新截图确认）；
  若连续 `node_count < 5` 仍无可用文本/可点控件，停止并回报 `needs_user`，不要盲点。
- 点错/弹窗：`global_action {"action":"back"}` 回退一次，重新 `screen_state`；
- 不进入付费、登录、充值页面；不点任何「发布/投币/赞赏/购买」；
- 通用新坑用 `mcp__localfiles__phone_skill` `action=knowledge_add`（subskill=bilibili-search）写入任务知识库；只写通用 UI 操作事实，不写联系人/聊天正文/验证码/账号等隐私。重大复盘再写 `knowledge/kb/cases/`。

## 写回知识库

任务收尾前，如有新的通用坑/步骤，调用 `mcp__localfiles__phone_skill`：

- 新经验：`action=knowledge_add`（`subskill=bilibili-search`, `problem`, `solution`, `detail`, `conditions`, `tags`）→ 写 candidate；
- 验证已有条目：`action=knowledge_verify`（`id`, `success=true|false`）；
- 只写通用 UI 操作事实，不写联系人/聊天正文/手机号/验证码/账号等隐私。
