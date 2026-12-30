# Niji Phone · 虚拟陪伴助手（P0）

产品形态 v0：Android 单 App + PC Agent 脑 + Tailscale。

## P0 范围

- 悬浮 Q 版气泡（圆形贴纸，512/128/WebP）+ 贴边隐藏
- 点气泡 → 展开半身角色（H2/Live2D 后续）
- 文字/语音聊天；TTS 朗读
- PC Agent 连接（Tailscale；LAN 兜底）
- 人设/记忆/会话记录

**P0 不做**：屏幕共享、相机、无障碍控制、微信监听。

## 当前形态（v3，2026-12-14 实机验证）

Fork PocketMCP（`pocketmcp/`，保留全部 MCP/无障碍/通知/工具功能）：
- 悬浮球 44dp = Niji Q 版头像（7 表情随状态切换）
- 点击气泡 → **顶层底部 55% 半屏面板**（不跳 App）：拖拽把手、Niji 头像、
  对话记录、输入栏/语音；透明背景浮于所有 App 上
- `NijiBridge`：SSE 直连 PC bridge（`backend/bridge.py` → Claude Code），
  流式回复进 ChatHub；TTS 朗读；busy 90s 看门狗
- 气泡服务改**前台服务**（EMUI 后台断网 workaround；上游随 MCP Server 启动）
- 使用：Server 页 Start Server → 气泡自动出现；bridge 地址默认
  `http://100.64.0.3:8791`（`niji_bridge_url` pref 可覆盖）

## 目录

```
apps/companion/
├── README.md
├── spec/bubble-state-machine.md     # 状态/事件/资源映射
├── sim/bubble_state.py              # 可跑的 Python 参考实现
├── sim/test_bubble_state.py         # 状态机测试
├── backend/                         # PC bridge / agent 后端
└── pocketmcp/                       # 当前产品态 Android App（Niji Phone v3，fork PocketMCP）
```

> 旧的 v2 Activity 方案（`apps/companion/android/`）已清理，历史可从 git 找回。

气泡资产唯一源：`knowledge/persona/assets/bubble/`（不在 App 里重复存源文件；构建时复制）。

## 架构

```
[Android App]
  ├─ OverlayService（气泡/角色/字幕）
  ├─ BubbleStateMachine（本仓 sim 的 Kotlin 移植）
  ├─ Chat UI + STT/TTS
  └─ AgentClient（WebSocket/SSE over Tailscale）
          ⇅
[Claude Code backend]（P0，外部 harness，临时联调）
  ├─ session: --session-id / --resume
  ├─ skill: /v1/skills + SKILL.md 注入
  ├─ stream: stream-json → bridge SSE
  └─ tools: 默认禁用（P1 再接 phone-control/MCP）

[Paradise server]（fallback，能力弱，只作对照）
```

## 待定

- PocketMCP 源码路径/分支（P1 通知监听/无障碍可选模块）
- Android 壳基座：新建还是基于 Paradise android-app 适配（外部源码不改，除非用户授权）
- 展开角色：H2 分层 PSD → Live2D Cubism


## 2026-12-14 修复

- 输入栏：去掉 overlay 的 `LAYOUT_IN_SCREEN/NO_LIMITS`，IME 现在会 resize 面板；
  输入栏保持在键盘上方（实机截图验证）。
- TTS：面板顶部 🔊/🔇 开关；bridge `/v1/tts` 用本机 Piper 中文女声，
  Android 系统 TTS 仅兜底；edge-tts 被 Bing 403，不依赖。
- 工具授权：Claude Code bridge 显式允许 PocketMCP 的 launch_app/list_apps/
  device_info/screen_state/take_screenshot/notifications/accessibility_control/
  shell/tap/intelligent_action（headless 无弹窗，白名单外=拒绝）。
- `list_apps` 合并 launcher 扫描，EMUI 下第三方应用可见（B站等）。
- `launch_app` 对 catalog 漏掉的包名做直接 packageManager 探测。
- 实机验证：bridge agent 自主打开 B站成功（前台 `tv.danmaku.bili`）。


## 连接协议

```
手机 App ──HTTP POST /v1/chat/stream → bridge（SSE）
bridge ──stdio stream-json──> claude -p
claude ──MCP HTTP POST /mcp──> 手机 PocketMCP:8080
```

- 聊天回复：SSE；
- bridge 与 Claude Code：stream-json 子进程；
- 手机控制：MCP JSON-RPC HTTP（不是 SSE；MCP 也支持 SSE/WS，但当前走 POST）。
