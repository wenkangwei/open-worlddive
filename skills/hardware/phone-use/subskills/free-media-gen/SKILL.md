---
name: free-media-gen
description: 用手机上的免费 AI App（已验证：腾讯元宝）生成图片或视频并保存到手机相册：微信一键登录、AI Creation 入口、提示词输入、等待生成、下载回传；用于补齐没有免费生图生视频渠道时的缺口。
apps: [yuanbao, com.tencent.hunyuan.app.chat]
aliases: [生图, 生视频, 文生图, 文生视频, 白嫖生图, 免费生图, 免费生视频, 元宝生图, 元宝生视频]
triggers: [生图, 生视频, 生成图片, 生成视频, 免费生图, 白嫖生图, 元宝画图, 手机上生图, 视频生成]
intent: [generate, media, create]
risk: medium
knowledge_in: references/pocketmcp.md + ../wechat-chat/SKILL.md
knowledge_out: .agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/knowledge/task/free-media-gen.json（candidate）
---

# free-media-gen — 免费生图 / 生视频（手机 App）

**适用**：需要生成图片或短视频、且要优先用免费额度时。当前实测可用：**腾讯元宝**（`com.tencent.hunyuan.app.chat`，微信一键登录，图片 4 张候选、视频 5 秒，生成后提示当天剩余次数）。
**前置**：PocketMCP 在线、无障碍服务可用（`mcp__pocketmcp__accessibility_control {"action":"status"}`；报 disabled 就 `disable` 再 `enable`）。

## 已验证路径（2026-12-24，HUAWEI P30 lite / Android 10）

1. **确认微信登录态可用**（元宝支持「Log In with WeChat」，替代手机号 + 验证码）。
2. **打开元宝**：`mcp__pocketmcp__launch_app {"package_name":"com.tencent.hunyuan.app.chat"}`。
   - 首次启动：隐私页点 `Agree`（无障碍节点可能 `clickable=false`，用 `screen_state` 的 bounds 中心坐标 tap，例如 1080×2312 上约 `(741,1614)`）。
   - 登录页：先点底部 `I have read and agree to` 复选框（约 `(126,2048)`），再点 `Log In with WeChat`（约 `(588,1565)`）；会自动跳到微信授权页，点 `Allow`，等 3–5 秒回到元宝首页（`Hi，<昵称>`）。
3. **进入 AI Creation**：首页底部 `AI Creation`（约 `(536,1834)`）→ 页面底部 `AI Image`（约 `(290,1996)`）或 `AI Video`（约 `(610,1996)`）。
4. **输入提示词**：进入生图/生视频页后输入框自动聚焦，用
   `mcp__pocketmcp__workflow_automation {"workflow_name":"type","steps":[{"action":"type","parameters":{"text":"<提示词>","clear_first":true}}]}`
   **提交**：点软键盘右下角「发送」键（1080×2312 上约 `(940,2098)`）。注意：输入框右侧的向上箭头按钮坐标点按在实测中无响应，键盘发送键可用。
5. **等待结果**：
   - 生图：Hy Image3.5，约 5–15 秒出 4 张候选，出现 `AI Editing` 与右下角下载图标；图片带「元宝AI生成」水印。
   - 生视频：默认 5s / Auto Ratio，进度 11%→26%→41%→完成约 30–45 秒；完成后显示「视频已生成，今天还能生成 N 个」。
6. **保存**：点结果右下角下载图标（截图坐标换算到原生坐标：原生 y ≈ 截图 y × 1.097）。若需回传 PC，用可用文件通道（ADB pull / MCP 读文件）取相册文件。
7. **汇报**：给出提示词、类型（图/视频）、耗时、保存位置、是否带水印、剩余额度（若界面显示）。

## 已验证路径二：豆包工作（com.larus.nova，飞书一键登录）

1. 登录页点「飞书账号一键登录」→ 豆包协议弹窗点「同意」→ 跳到飞书的 `Feishu Authorization` 页（自绘 WebView，无障碍树为空，需 `take_screenshot` 定位）→ 点蓝色 `Authorize`（1080×2107 截图约 `(774,1884)` 原生坐标）→ 回豆包进入「豆包工作」。
2. 豆包工作没有独立生图按钮，直接在底部输入框发自然语言：
   - 生图：「帮我生成一张图片：<提示词>」，约 13–25 秒出图（1 张），带「豆包AI生成」水印，左下角有下载按钮。
   - 视频：「帮我生成一段视频：<提示词>」→ 豆包会先列出参数（实测 seedance_2.0_fast / 5 秒 / 1:1 / 1 条）并问「确认是否生成视频？额度预估工具暂不可用，实际消耗以生成结果为准」→ 点「1 确认生成」→ 进入异步任务「已开始工作」，完成后在会话里直接交付（实测等待超过 4 分钟仍在制作中，需轮询/等通知）。
3. 输入框右侧的「发送」无障碍节点可直接点；输入方式同样是 `workflow_automation type(clear_first=true)`；输入聚焦后也可点节点 `发送`。

## 失败与回退

- 启动黑屏/停在启动图：先等 5–10 秒；`take_screenshot` 可能拍黑，但 `screen_state` 仍可读到登录/首页节点，以 `screen_state` 为准。
- `screen_state` 报 `No active window`：无障碍掉线，`accessibility_control` disable→enable 后重试。
- 登录失败/要求手机号或验证码：停下并回报用户（不要伪造手机号/验证码）。
- 豆包（`com.larus.nova`）：登录页支持手机号 / 抖音一键 / 飞书一键；飞书未登录时一键登录会停在飞书启动图，需先在手机飞书登录。登录后进入的是「豆包工作」而不是个人版豆包。
- 千问（`com.aliyun.tongyi`）：AI生图/生视频入口可见，但显示 0 积分并提示千问 Go 积分/会员、需登录，暂不作为免费主渠道。
- 达到每日额度：停止生成并告知用户，不绕过限制、不换账号批量刷。

## 边界

- 保留平台 AIGC 显式/隐式标识与水印，不裁水印、不去水印、不逆向 API。
- 单次任务建议不超过用户要求张数；日常自用，不批量生产、不生成真人明星/IP 侵权内容。
- 不点击支付/会员开通按钮；遇到付费弹窗立即停止并汇报。
