# Niji Phone · UI 改版设计原型（2026-12-17）

打开原型：`apps/companion/spec/ui-redesign/prototype.html`（单文件可交互，Chromium 直接打开；页面内可点击切换底栏分页、知识库卡片详情、+ 工具托盘、画板手绘、↑ 模式选择）。

## 一、术语纠正（把口语描述翻译成设计术语）

| 你的描述 | 专业术语（中 / 英） | 说明 |
|---|---|---|
| 气泡对话的输入栏 | **输入栏 / 作曲家组件** · Composer / Input bar | AI 产品里聊天输入区通常叫 *composer*（含输入框 + 发送/附件/模式等 action 的整体） |
| 椭圆输入框 | **胶囊输入框** · Capsule / Pill composer | 单一连续圆角容器（radius = 高度/2），而不是多个独立圆角按钮拼起来 |
| 发送按钮在右角落、边界和输入框同色看不出边界只能看到 icon | **幽灵图标按钮 / 无边界内嵌操作** · Ghost icon button / chromeless embedded trailing action | 无独立背景/描边，只显示 icon；触控热区仍要 ≥44dp，按压时给 ripple 反馈 |
| 加号点击后在输入框底层展开小工具箱、把输入框顶上去不遮挡 | **内联上推式工具托盘** · Inline expanding action tray / push-up docked panel（区别于 bottom sheet overlay） | *bottom sheet* 是浮层覆盖在内容上；你要的是参与布局流、把输入栏向上顶起的 push-up 展开面板 |
| 工具箱里的功能插件（画板等） | **插件托盘 / 工具坞** · Plugin tray / tool dock | 可扩展的网格 tile：画板、相册、文件、+ 添加插件 |
| 画板插件、手指随手画 | **手写画布 / 白板草稿插件** · Sketch pad plugin / freehand ink canvas | 用 Canvas 记录笔迹 stroke；完成后以 **附件 Chip（attachment chip）** 挂在输入栏上方，可与文字/语音合并发送 |
| 输入框左角落向上箭头，点击弹出 agent 交互模式 | **模式切换器 / 模式选择器** · Mode switcher / mode picker（bottom sheet / action sheet） | 触发控件可叫 mode trigger；持续状态切换可用 segmented control |
| 对话模式 | **对话模式** · Conversation mode / chat mode | 当前气泡聊天形态 |
| 交互模式：AI 控制 Live2D 数字人一直动，背景还是手机背景，输入框不显示，点击才显示 | **数字人陪伴模式** · Interactive avatar mode / Live2D companion mode · *tap-to-reveal composer* | 全屏透明叠加层（transparent overlay）+ 常驻角色（persistent avatar）；输入栏默认隐藏，底部热区点击后 **tap-to-reveal** 唤起；角色持续待机动画可用 **ambient/idle animation / procedural motion** 描述 |
| 底栏新增 message 入口 | **底部导航栏** · Bottom navigation bar（bottom nav） | 底栏 4 项：Server · Message · Tools · Settings |
| Message 里的顶栏分页 | **顶部标签栏** · Top tab bar / segmented control | 3 个分页：日志 / 知识库 / 对话历史 |
| 知识库卡片列表 → 点击进详情 | **卡片信息流 + 详情页** · Card feed + master-detail detail view | 卡片列点进去看原文与飞书笔记；详情内容用 segmented tabs 切换 |
| 对话历史 | **对话历史 / 聊天记录** · Chat history / conversation log | 直接复用气泡 ChatHub 历史 |

## 二、组件规格（确认后按此实现）

### A. PocketMCP App（Jetpack Compose，`ui/` + `MainActivity`）
- `NavPage`：`Server, Message, Tools, Settings`（Logs 从底栏移除）。
- `MessageScreen`：顶部分段控件 `日志 | 知识库 | 对话历史`（默认落在知识库）。
  - 日志：**完全复用现有 `LogsScreen` 页面内容不变**（Logs 标题 / N events / Clear / Runtime 代码块 / All·Errors·Tools·Requests 分段筛选 / Events 列表），仅入口从底栏移到 Message 顶栏。
  - 知识库：数据来自 PC bridge 新接口（待实现）：
    - `GET /v1/inbox`：列出 `knowledge/inbox/organized/*.md` 与 raw 配对（title / source_app / collected_at / url / image / tags / feishu_url / capture_mode）
    - `GET /v1/inbox/item?id=...`：返回 raw 原文 + organized 飞书笔记 + feishu_url（可选缓存飞书 raw_content）
    - 图片：`/v1/inbox/asset?path=...`（token 鉴权，路径白名单 `knowledge/inbox/raw/assets/`）
    - 卡片：缩略图（image 首图/滚动长图）、标题、来源、时间、抓取方式（滚动截屏 N 屏/网页全文/文本）、标签、已入飞书徽标
    - 详情页：顶栏返回 + 标题 + 「原文 / 飞书笔记」切换 + 图片 + 「在飞书打开」链接
  - 对话历史：读取 ChatHub 持久化历史（当前 `bubble_chat_state.xml`），按用户/霓霓气泡渲染，显示来源（文本/语音/工具/收藏）。

### B. 气泡面板输入栏（`BubbleOverlayService` Android View 体系）
- 胶囊容器（单背景，radius 26dp，深色玻璃）；内部顺序：
  `↑ 模式按钮 | EditText 自适应 | 发送/录音图标（ghost，随内容 morph） | ＋ 插件按钮（ghost）`
- **发送/录音按钮保留原 app 逻辑**：输入框为空时显示麦克风（按住录音），有文字时自动 morph 为发送按钮；画板附件不改变此规则（空文字仍是录音，语音可与附件合并发送）。
- ghost 按钮：`background = Color.TRANSPARENT`，仅 icon + 按压态；点击热区 40dp。
- `＋`：展开/收起 `tray`（在 `inputRow` 下方、同一 LinearLayout 内，push-up 顶起输入栏）；按钮旋转 45°。
- 插件托盘：`画板 / 相册 / 文件 / 添加插件`；画板 tile → 展开内嵌 Canvas（手绘、清空、完成并附加）→ 生成附件 chip 显示在输入栏上方 → 发送时与文字/语音一并传给桥（新字段 `attachment`/上传）。
- `↑`：底部弹出模式 sheet：`对话模式 / 交互模式`。
- 对话模式顶部：保留 **Q 版角色头像**（随对话状态变化表情：thinking / happy 等，原有 `setExpression` 逻辑）；头像下方为对话列表，带箭头可展开/收起（collapse/expand）；**收起时头像仍常驻并继续展示表情变化**，输入栏固定在面板底部。
- 交互模式：隐藏对话流与输入栏，显示全屏透明 Live2D 角色层（背景仍是手机桌面/其他 App）；底部保留隐形热区，点击后临时显示输入栏（tap-to-reveal），有「收起输入栏」按钮；可通过模式选择切回对话模式。
- **对话模式保留全部原有 Q 版功能**：悬浮 Q 版气泡（拖动 / 贴边半隐藏 / 拖拽交互）、7 套表情（thinking→happy→surprised→default 生命周期 + agent 的 `bubble_expression` MCP 工具控制）、气泡面板头像表情；本次只在对话模式之外新增「交互模式」分支。

### C. 技术接入点
- 知识库列表/详情接口加在 `apps/companion/backend/bridge.py`（复用现有 token 鉴权、SSE/HTTP 候选地址）。
- 收藏列表本地数据在 PC `knowledge/inbox/`（不入 git；App 经 bridge 访问）。
- 画板附件：气泡 `collect` 之外新增聊天附件上传接口（如 `POST /v1/upload` 或 chat/stream 增加附件字段），由 bridge 转存临时文件并拼入 claude 输入/多模态流程（依赖待办 #9 的多模态能力）。
- 交互模式角色层：Live2D 模型渲染可复用远端新增的 `skills/software/live2d-agent` 能力（待结合该 skill 确认接入方式）。

## 三、原型截图
渲染检查截图保存在 `/tmp/proto_*.png`（main / detail / canvas / sent / modes / interact），可用 Chromium 重新打开 HTML 交互体验。
