# 新手机全流程指南：PocketMCP + phone-control skill + Agent 控制

> 适用：换一台新安卓手机（以 HONOR REP-AN00 / Android 15 / MagicOS 9 为参考机型）
> 目标：手机装好 PocketMCP，电脑侧装好 phone-control skill 和对话 bridge，之后在手机气泡里发消息，由 agent 全程通过 **PocketMCP MCP 工具**操作手机。
> 版本基线：`1.0.0-beta.18`（versionCode 18）
> **安全红线（全局有效）**：任何情况下**不下单商品、不支付**，最多加入购物车；支付、删除、给他人发消息、改系统设置必须先问用户。

---

## 0. 一页清单

```
电脑端
  □ adb（platform-tools）
  □ Python 3
  □ Claude Code CLI（claude 命令，已登录）
  □ 可选：uv + scripts/setup_vision.sh（视觉兜底 MCP；不装也能跑，但微信/Flutter/WebView 这类无障碍树为空的页面会看不见）
  □ 构建时才需要：Android Studio JBR / Android SDK / JDK 21
  □ phone-control skill 目录（物理路径，记为 $SKILL_ROOT；本机示例 ~/workspace/ai_project/skills/phone-control）

手机端
  □ 装 PocketMCP APK（adb install -r -t；full 或 lite）
  □ 开悬浮窗权限
  □ 手动装官方 Shizuku App（PocketMCP 不内置、不代装）
  □ 激活 Shizuku：无线调试配对，或 USB 执行一次 start.sh（推荐，关无线调试也不掉）
  □ Settings → Shizuku → Authorize PocketMCP（重启后重新激活）
  □ 或改用无障碍：Settings → Control Channel → Accessibility，再开 PhoneAccessibilityService
  □ 可选能力按需打开：Settings → Capabilities（联系人/定位/通知/文件/相机，默认全关）
  □ 授予麦克风权限（语音 + 后台保活；lite 构建没有）
  □ MagicOS「应用启动管理」手动白名单三开关（必须手点）
  □ App 内 Settings：Background Keep-Alive（首次启动会询问，默认关）、Floating Bubble = ON
  □ Server 页：Start Server，记下 IP:8080 和 API Key
  □ 电脑和手机同网段，且电脑能 ping 通手机 IP（防 AP 客户端隔离）

电脑端接入
  □ curl /health 通过
  □ tools/list 通过
  □ bridge 先跑 --handler echo 自检
  □ 再跑默认 claude 模式，手机上发一句话收到回复
  □ （可选）气泡里输入 / 能看到 skill 列表
```

> 文中截图全部来自 HONOR REP-AN00 真机（1224×2700），路径 `docs/images/`。界面文案在 lite/full 构建里可能有差异，以真机为准。

---

## 1. 架构总览

```
┌────────────────────────── 手机（HONOR / MagicOS）──────────────────────────┐
│                                                                            │
│  PocketMCP App (com.pocketmcp)                                             │
│   ├─ Ktor MCP Server :8080   POST /mcp · GET /sse · /ws · /health          │
│   ├─ Automation（Control Channel）                                           │
│   │    ├─ Shizuku（默认）→ shell 身份跑 input / uiautomator / screencap   │
│   │    ├─ PhoneAccessibilityService → 同上的无障碍实现（可切换）           │
│   │    └─ Auto → Shizuku 就绪时用 Shizuku，否则回退无障碍                   │
│   ├─ KeepAliveMic               → 静音录音，避免后台被冻结（lite 无）       │
│   ├─ NotificationListenerService → 通知读取（需 Capabilities 打开）        │
│   └─ BubbleOverlayService       → 悬浮气泡 + 全屏透明对话页                │
│         └─ ChatHub（SharedPreferences，最多 200 条）                       │
└───────────────────────────────▲────────────────────────────────────────────┘
                                │ MCP 长轮询 bubble_chat(wait)
                                │ MCP 回复  bubble_chat(reply)
┌───────────────────────────────┴────────────────────────────────────────────┐
│ 电脑（Mac）                                                                │
│  scripts/bubble_agent_bridge.py                                            │
│    └─ claude -p（headless）                                                │
│         ├─ MCP: pocketmcp（唯一手机操作通道，无 adb）                       │
│         ├─ MCP: vision（可选，截图识别路由：agent 自身视觉 → 外部 OCR → 本地 OCR）│
│         └─ Skill: phone-control + 子 skill（知识、SOP、设备坑）             │
└────────────────────────────────────────────────────────────────────────────┘
```

**要点**

- 手机端**没有内建 agent**。对话页只是收发消息的 UI；没人跑 bridge 时，消息只会落库，不会有人回复。
- agent 的手机操作**只能**走 PocketMCP MCP；bridge **不提供 adb**，所以 agent 无法绕过 MCP 直连手机。
- bridge 给 agent 的 `Bash` 只是受限白名单（`python3`、`ffmpeg`、`ls`、`grep` 等本地 skill 脚本命令），**不含 adb**，见 §7.3。
- adb 只用于**人类**装机、升级 APK、首次调试、激活 Shizuku；不作为 agent 的操作通道。

---

## 2. 电脑端准备

### 2.1 必备

| 依赖 | 用途 | 检查 |
|---|---|---|
| `adb` | 装 APK、首次授权、激活 Shizuku、排障 | `~/Library/Android/sdk/platform-tools/adb version` |
| Python 3 | 跑 bridge | `python3 --version` |
| Claude Code CLI | bridge 默认 agent | `claude --version`（需已登录） |
| `uv`（可选） | 装 vision MCP 的 Python 环境 | `uv --version` |

adb 不在 PATH 时二选一：

```bash
brew install android-platform-tools
# 或使用 Android Studio 自带：
export PATH="$HOME/Library/Android/sdk/platform-tools:$PATH"
```

**视觉兜底（建议装）**：bridge 会自动检测 `~/.cache/pocketmcp-vision/.venv/bin/python`，存在时把 `vision` MCP 一并挂给 agent。手机侧的截图仍由 PocketMCP 提供，vision 只负责识别：

```bash
cd "$POCKETMCP_ROOT"
bash scripts/setup_vision.sh          # uv + mcp + pillow (+ macOS ocrmac)
# 需要本地 OmniParser 时：bash scripts/setup_vision.sh --omni（首次下载约 1.5GB）
```

- 不装也能跑；但微信、Flutter、WebView、游戏这类无障碍树几乎为空的页面，agent 会「看不见」。
- 路由优先级：调用方 agent 自身多模态视觉 → 外部 OCR URL（`~/.config/pocketmcp-vision/router.json`）→ 本机 OCR。
- 换 Python 路径用 `POCKETMCP_VISION_PYTHON=/path/to/python`；改完重启 bridge 生效。

### 2.2 只有改代码/编译时才需要

- Android Studio（用其 JBR 作为 JDK）：`/Applications/Android Studio.app/Contents/jbr/Contents/Home`
- Android SDK：`~/Library/Android/sdk`（`local.properties` 里 `sdk.dir` 指向它）
- Gradle Wrapper 自带（9.4.1），无需另装

### 2.3 phone-control skill

物理位置（记为 `$SKILL_ROOT`，安装时确定）：

```
$SKILL_ROOT/          # 本机示例：~/workspace/ai_project/skills/phone-control
```

`.claude/skills/phone-control` 只是指向物理目录的兼容软链（本机 `ai_project/.claude/skills/phone-control` → `../../skills/phone-control`）。**物理目录必须放在任何 `.claude/` 之外**：Claude Code 对所有 `.claude/...` 路径的写入（按 realpath 判断）一律按敏感文件硬拦截，`--add-dir` 和 allow 规则都绕不过，headless agent 的知识库回写会被全部拒绝。

从别处获取/复制后，建议同时放一份全局（所有项目可用）：

```bash
mkdir -p ~/.claude/skills
ln -s "$SKILL_ROOT" ~/.claude/skills/phone-control   # 或 cp -r "$SKILL_ROOT" ~/.claude/skills/
```

> bridge 不依赖全局安装：它会在 `~/.cache/pocketmcp-bubble-agent/.claude/skills/` 里自动创建指向**物理路径**的符号链接，并把这个物理路径同时加进 `--add-dir` 和 `Edit/Write` 白名单——这是 agent 唯一能写的地方（除 MCP 工具外的所有本机写权限）。

**渐进式发现（顶层 + 子 skill）**：bridge 不只挂载 `<skills_dir>/<name>`，还会扫描一层 `<skills_dir>/<name>/skills/<sub>`。所以 phone-control 里的 `meituan-order`、`wechat-chat`、`xiaohongshu-search` 等子 skill 会各自成为独立 skill 出现在气泡的 `/` 菜单里；重名时顶层优先。链接永远指向 realpath，bridge 启动时清理失效/越界的旧链接。

**索引自动维护**：`skills/phone-control/scripts/build_skill_index.py` 会扫描各 skill 的 frontmatter（`name` / `description` / `knowledge_in` / `knowledge_out`），自动重写 `SKILL.md` 里的 skill 索引和知识契约区块。bridge 在 skill 目录变化时自动运行它；手工运行：

```bash
python3 "$SKILL_ROOT/scripts/build_skill_index.py"
```

---

## 3. 手机端：安装 PocketMCP

### 3.1 装 APK

```bash
# 用仓库里现成的 debug 包（test-only 包必须加 -t）
adb install -r -t PocketMCP-debug.apk

# 或自己构建后安装（两个 flavor）
export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
./gradlew :app:assembleFullDebug   # full：Shizuku + 无障碍 + 可选能力
./gradlew :app:assembleLiteDebug   # lite：仅 Shizuku，无危险权限
adb install -r app/build/outputs/apk/full/debug/app-full-debug.apk
# lite 换成 app/build/outputs/apk/lite/debug/app-lite-debug.apk
```

> 没有 App 内自更新：装新版本一律由人手动执行上面两条命令。
> 新手机第一次连 adb：见 §7.1 无线调试配对（也可以先用数据线装完再配对）。
> **Shizuku 不在 APK 里**：PocketMCP 永远不自带、不代装 Shizuku。需要控制通道时，去应用商店或官方 GitHub 安装 `moe.shizuku.privileged.api`。

### 3.2 首次打开要做的事

1. 打开 PocketMCP。全新安装会直接弹出配置向导：默认 Shizuku 引导（悬浮窗 → 激活 Shizuku → 通知权限 → 启动项 → 重启策略 → 气泡 → 启动 Server）；如果先切到 Accessibility，向导会改为无障碍步骤。关掉向导后落在 **Server** 页。

   ![首次启动配置向导](../../docs/images/setup-wizard.png)

2. 确认端口（默认 `8080`）。
3. **API Key**：使用已生成的 key，或点 **Generate New Key**。key 存在 Android Keystore 加密存储里。
4. 点 **Start Server**。状态应为 Active / Listening。
5. 记下 **Local IP** 和 Endpoint（形如 `http://192.168.x.x:8080/mcp`）。

   ![Server 运行中](../../docs/images/server-active.png)

> `Local IP` 取的是第一个非回环 IPv4，同时开 Wi-Fi 和热点时可能显示的不是电脑能到达的那个地址，见 §7.8。

### 3.3 权限（Settings 页逐项检查）

| 项目 | 为什么需要 | 开启方式 |
|---|---|---|
| **悬浮窗**（SYSTEM_ALERT_WINDOW） | 气泡/对话页 | Settings 页点授权，或 `adb shell appops set com.pocketmcp SYSTEM_ALERT_WINDOW allow` |
| **Shizuku**（默认后端） | tap / screen_state / search_screen / scroll_screen / 截图 / global_action | 手动装官方 Shizuku → 无线调试激活 → App 内授权 PocketMCP；重启后重新激活 |
| **无障碍服务**（仅 Accessibility / Auto 回退） | 同上 | 设置 → 无障碍 → 已下载的应用 → PocketMCP；或见下方 adb 命令 |
| **通知使用权** | 通知类工具 | 先开 Settings → Capabilities → Notifications，再进系统通知使用权页 |
| **麦克风**（RECORD_AUDIO） | 按住说话 + 后台保活 | App 内弹窗授权 / 系统应用权限 |
| 通知权限（POST_NOTIFICATIONS） | 前台服务通知 | Android 13+ 弹窗授权 |
| 通讯录 / 定位 / 电话 / 相机 / 文件音频 | 对应工具，可选，默认关 | Settings → Capabilities 逐项打开时才申请；对应工具在此之前返回 `Tool unavailable` |

**控制后端选择**：full 构建在 Settings → Control Channel 可选 **Auto / Accessibility service / Shizuku (shell)**，默认 **Shizuku (shell)**；切到 Shizuku 时 App 会自动关闭 PocketMCP 的无障碍服务。lite 构建固定 **Shizuku only**，且不含可选能力开关。

| 选项 | 适用构建 | 说明 |
|---|---|---|
| `Shizuku (shell)` | full（默认） | 用 shell 身份跑 input/screencap，App 会自动关闭自己的无障碍服务 |
| `Auto` | full | Shizuku 就绪时用 Shizuku，否则回退无障碍（需要先开无障碍服务） |
| `Accessibility service` | full | 不需要 Shizuku；节点访问最全，但全屏读屏 |
| `Shizuku only` | lite（固定） | 只走 Shizuku；Shizuku 没就绪时屏幕类工具直接报错 |

![Settings：Control Channel 与 Shizuku](../../docs/images/settings-shizuku.png)

> 荣耀/部分国产 ROM 的反诈系统会盯着「全屏无障碍」权限。只用 Shizuku 可以避免触发提醒，这也是默认选它的原因之一。

#### 3.3.1 激活 Shizuku（默认通道）

1. **装官方 Shizuku**：应用商店或 [github.com/RikkaApps/Shizuku](https://github.com/RikkaApps/Shizuku/releases)。包名 `moe.shizuku.privileged.api`。
2. **无线调试配对激活**（每次重启手机后都要重做）：
   1. 系统设置 → 关于手机 → 连点版本号，打开开发者选项；
   2. 设置 → 系统和更新 → 开发人员选项 → **无线调试** → 开启；
   3. 点「使用配对码配对设备」，把 `IP:配对端口` 和 6 位码填进 Shizuku 的「通过无线调试启动」；
   4. 回到 Shizuku，点 **Start**，状态变为 `Shizuku is running`。
3. **USB 激活（推荐，省心）**：用数据线连接电脑后执行一次：

   ```bash
   adb shell sh /storage/emulated/0/Android/data/moe.shizuku.privileged.api/start.sh
   ```

   这样启动的 Shizuku **关掉无线调试也不会停**，一直活到下次重启；适合日常使用。重启后重跑一次即可。
4. **授权 PocketMCP**：Settings → Shizuku → **Authorize PocketMCP** → 在 Shizuku 弹窗里允许。状态区应显示已授权。
5. 回到 Settings，确认 Control Channel 选中 **Shizuku**；用 §4.3 调一次 `device_info` 或 `screen_state` 验证。

![Shizuku 无线调试启动页](../../docs/images/shizuku-home.png)

> 「无线调试」和「使用配对码配对设备」都是系统界面，按上面的文字步骤操作即可；不同 ROM 的入口名称可能略有差异。

无障碍的 adb 写法（每个系统版本都适用）：

```bash
adb shell settings put secure enabled_accessibility_services \
  com.pocketmcp/com.pocketmcp.accessibility.PhoneAccessibilityService
adb shell settings put secure accessibility_enabled 1
```

> **重装 APK 后无障碍可能被系统解绑**，请重跑上面两条，或进系统设置重新打开。

### 3.4 MagicOS 必做：应用启动管理

荣耀会从 cgroup 层冻结后台 App，普通保活手段（前台服务、WakeLock、电池白名单）都挡不住。需要：

1. 系统设置 → 电池 → **应用启动管理** → PocketMCP → 关闭「自动管理」。
2. 手动打开三个子开关（**这三个开关受签名权限保护，adb 改不了，必须手点**）：
   - 允许自启动
   - 允许关联启动
   - 允许后台活动

### 3.5 保活：Background Keep-Alive

PocketMCP 的保活方式是**保持一个静音麦克风录音会话**（8 kHz 单声道，读取后直接丢弃，不落盘、不上传）。audioserver 会持有一个 `AudioIn` 唤醒锁，MagicOS 因此不冻结进程。

- 默认关闭；首次启动会问一次，之后可用 Settings → **Background Keep-Alive** 开关（未授权会引导开麦克风权限）。
- lite 构建不支持保活（没有麦克风/前台麦克风权限）。
- 代价：状态栏出现绿色麦克风图标，耗电略增，CPU 不易深睡。
- 实测（HONOR REP-AN00）：熄屏 10 分钟 MCP 持续在线；关掉保活则 20~60s 内被冻结。

### 3.6 气泡开关

Settings → **Floating Bubble = ON**。

气泡的启动条件：**开关 ON + 悬浮窗权限 + MCP 服务在运行**。停止服务时气泡也会停止；重新 Start Server 后恢复。

---

## 4. 手机端：MCP 服务验证

### 4.1 健康检查

```bash
curl -s http://<phone-ip>:8080/health
# {"status":"ok","running":true,"port":8080,"secured":true}
```

### 4.2 工具列表

```bash
curl -s -X POST http://<phone-ip>:8080/mcp \
  -H "Content-Type: application/json" \
  -H "X-API-Key: <api-key>" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | head -c 400
```

鉴权支持三种方式：`X-API-Key: <key>`、`Authorization: Bearer <key>`、`?key=<key>`。

### 4.3 调一个工具

```bash
curl -s -X POST http://<phone-ip>:8080/mcp \
  -H "Content-Type: application/json" \
  -H "X-API-Key: <api-key>" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call",
       "params":{"name":"device_info","arguments":{}}}'
```

### 4.4 核心工具速查

| 场景 | 工具 |
|---|---|
| 看当前界面（无障碍节点 + bounds） | `screen_state` |
| 按文字/描述或坐标点击 | `tap` |
| 滚动 | `scroll_screen` |
| 在当前界面找搜索框并输入 | `search_screen` |
| 打开 App / 列出已装 App | `launch_app` / `list_apps` |
| Home / Back / Recents / 通知栏 / 锁屏 | `global_action` |
| 截图（base64） | `take_screenshot` |
| 快捷动作（打开 Wi-Fi/设置/相册等预设） | `app_actions` |
| 剪贴板设置 | `set_clipboard` |
| 通知列表 / 通知诊断 | `notifications` / `notification_diagnostic` |
| 音量 / 响铃找手机 / 闪光灯 | `volume_control` / `phone_alert` / `flashlight`（full） |
| 读文件 | `read_file`（full） |
| 手机内 shell（App 身份，受限） | `shell`（见下方说明） |
| HTTP 请求（手机网络出口） | `http_request` |
| 设备信息 | `device_info` |
| 气泡对话收发 / 执行态上报 | `bubble_chat`（`wait` / `reply` / `finalize` / `history` / `status` / `skills` / `clear`） |

> agent 侧优先用 `screen_state` 的 bounds 定位；`take_screenshot` 给模型看的是 base64 文本，模型本身「看不到图」，需要视觉识别时走 `vision` MCP 的 `parse_screen`（§2.1）。

**`shell` 是什么、不是什么**

- 实现是 `sh -c "<command>"`，以 **App 的 uid** 运行，参数有 500 字符上限、1–30s 超时、12k 输出截断，并拦截 `rm -rf`、`mkfs`、`dd if=`、`reboot`、`pm uninstall` 等破坏性命令。
- 它**不是 adb、不是 root、也不是 Shizuku 的 shell 身份**。`screencap`、`uiautomator dump`、`input` 这类需要 shell uid 的命令不能通过它执行；这些能力由 Shizuku 通道在内部完成。
- App 内没有把 Shizuku 的 shell 直接暴露成 MCP 工具；如果以后要加，应做成「默认关闭 + 显式授权 + 审计」的独立工具，而不是放开现有 `shell`。

---

## 5. 手机端：气泡对话与语音

### 5.1 交互（v18）

- **气泡**：44dp 纯图标圆球，默认靠右中，可拖动；拖到左/右边缘松手会吸附并半隐藏（约 55% 露出）。
- **轻点气泡**：短振 30ms → 弹出**全屏透明对话页**；打开期间气泡窗口被移除。
- **收起**：点空白处或按返回键；气泡回到最近的左/右边缘并半隐藏。
- **布局**：输入框贴底（自动避让键盘/手势条）；上方折叠栏「对话记录 · N / 清空 / ⌄」；历史贴着折叠栏往上堆。
- **输入行**：左侧 `＋` 选图片/视频附件（多选，单条最多 9 个），右侧按钮随内容切换——空输入 = 麦克风（按住录音、松手发送）；有文字 = 蓝色发送图标。
- **附件**：选中的图片/视频以横向缩略条显示，可逐个删除；文字可空。bridge 会把附件下载到 `~/.cache/pocketmcp-bubble-agent/attachments/`，并在 prompt 里告诉 agent 本地路径，由 agent 自己决定看视频帧还是看图。
- **`/` skill 菜单**：输入框以 `/` 开头时弹出 skill 下拉列表（名称 + 描述），可继续输入过滤；一屏 6 行、可滚动，点选后插入 `/name `。`/name` 会让 bridge **强制**加载该 skill；不带斜杠则由 agent 自动匹配。列表由 bridge 通过 `bubble_chat(action=skills)` 推送，bridge 没连时显示「skill 列表未同步」。
- **语音**：按住 → 红色 + 音量缩放 → 松手「正在识别…」 → Vosk 离线识别 → 作为用户消息发出。
- **未读**：面板收起时收到回复，气泡右上角显示红点。
- **执行进度**（v18）：面板打开时，折叠栏下方有一行状态——agent 执行中显示转圈 + 「agent 执行中 · Ns」；超过 25s 没收到心跳变橙色「Ns 无心跳 · 网络或 bridge 可能异常」；有未回复的消息时按情况显示「等待 agent 接入…」「排队中 · 上一个任务结束后执行」「agent 未连接 · 请检查 Mac 上运行的 bridge」。
- **气泡执行态**（v18）：面板收起时，agent 执行中气泡显示蓝色呼吸圆点；有未读回复显示红点。

> 气泡面板、`/` skill 菜单和附件缩略条都是屏幕上的浮层。注意：通过 MCP 调 `take_screenshot` 时，服务端会先自动收起面板再截图（见 §5.3），所以 agent 的截图里看不到面板本身；要留档面板外观，用手机自带截屏。

### 5.2 语音模型（可选）

语音识别需要离线 Vosk 中文小模型 `vosk-model-small-cn`（约 65 MB），放在：

```
/sdcard/Android/data/com.pocketmcp/files/vosk-model-small-cn
```

App 会依次查找 `filesDir/vosk-model-small-cn` 和 `getExternalFilesDir/vosk-model-small-cn`，以 `am/final.mdl` 是否存在为准。

没有模型时：文字对话完全可用，按住说话会识别为空/不可用。

### 5.3 面板与 agent 的配合（自动让位）

对话页是一个有焦点的全屏悬浮窗，会挡住 `screen_state` 和坐标点击。PocketMCP 的处理是：

- agent 调用任何屏幕类工具前（`tap`/`screen_state`/`take_screenshot`/`launch_app`/`shell` 等），服务端先**同步收起面板**，气泡回到贴边半隐藏；
- 再等 200ms 让无障碍焦点交回前台 App，然后才执行工具。

所以 agent 操作时面板会自动消失，不会出现「agent 只看到自己的聊天页」的问题；不需要用户手动关面板。

---

## 6. phone-control skill：安装与使用

### 6.1 定位

phone-control 是**知识 + SOP + adb 工具脚本**的 skill 套件：

```
phone-control/
├── SKILL.md                    # 入口：工作流、铁律、知识契约（索引区块自动生成）
├── README.md                   # 安装指南（adb、无线配对、PocketMCP 侧载）
├── skills/
│   ├── device-adapt/           # 新机型适配流程
│   ├── app-search/             # App 内搜索通用 SOP
│   ├── launch-app/             # 打开/唤起 App
│   ├── meituan-order/          # 美团外卖 SOP
│   ├── boxma-order/            # 盒马下单 SOP
│   ├── ctrip-travel/           # 携程查票/行程
│   ├── wechat-chat/            # 微信聊天/转发
│   ├── wechat-official-account/ # 公众号文章
│   ├── weixin-note-chat/       # 微信笔记/文件传输助手
│   ├── xiaohongshu-search/     # 小红书搜索
│   └── video-to-skill/         # 录屏 → 操作 SOP
├── scripts/
│   ├── setup.sh                # 找/装 adb
│   ├── device_check.sh         # 体检：息屏/锁屏/虚拟显示器
│   ├── uidump.sh               # uiautomator 读屏
│   ├── kb.py                   # 知识库查询/写入/晋升
│   ├── build_skill_index.py    # 生成 SKILL.md 索引/知识契约
│   ├── setup_vision.sh         # 视觉兜底 MCP 环境
│   ├── vision_mcp.py           # vision MCP 服务
│   ├── provision-phone.sh      # 新机批量初始化
│   └── video_to_skill.py       # 录屏抽帧/生成 skill
├── knowledge/
│   ├── device/                 # 机型档案（如 honor-rep-an00.json）
│   ├── task/                   # 各任务经验（candidate / verified）
│   └── common/                 # 跨任务事实（powershell/launch 差异等）
├── reviews/                    # 定期任务复盘
└── reference/                  # pocketmcp.md、adb 速查、设备档案、微信 UI 地图
```

> `skills/phone-control/.video_to_skill/` 是本地中间产物（抽帧视频等，约 14MB），不入库；仓库里的 `skills/video-to-skill/` 只放 SOP 和脚本。

> `reference/pocketmcp.md` 是给 agent 读的 PocketMCP 安装/使用说明。用户问「怎么装 / 开哪些权限 / 气泡没反应 / 连不上」时，agent 先读它再回答；安装/更新 App 仍由用户执行。它与本文档同源，改动时两边一起更新。

### 6.2 三种使用方式

| 方式 | 通道 | 适用 |
|---|---|---|
| **A. 作为 agent 的 skill（推荐）** | PocketMCP MCP | 手机气泡里发消息；可写 `/skill名` 强制加载，否则 agent 自动匹配 |
| **B. Claude Code 里手动调用** | 看任务；skill 默认 adb 直驱 | 开发/调试、机型适配 |
| **C. 只用知识库** | 无 | 查设备坑、查任务 SOP、写回经验 |

> **口径统一**：通过 PocketMCP agent 操作时，**一律 MCP-only**。bridge 没有 adb；Bash 白名单只用于 skill 自带的本地脚本（抽帧、读 JSON 等），不能操作手机。SKILL.md 里「adb 直驱」的部分是给开发调试和独立 skill 使用；agent 只消费其中的知识（bounds、坑、SOP），不执行 adb。

### 6.3 独立使用（开发/调试）

```bash
cd <phone-control目录>

# 0. 找 adb（新电脑第一步）
bash scripts/setup.sh

# 1. 设备体检 + 自动修复息屏/锁屏
bash scripts/device_check.sh

# 2. 读屏
bash scripts/uidump.sh | head -20

# 3. 查知识库
python3 scripts/kb.py query "中文输入"
python3 scripts/kb.py show KB-DEV-010
```

### 6.4 新机型适配

首次在新手机跑自动化前：

1. 执行 `skills/device-adapt/SKILL.md` 的适配流程（约 10 分钟）。
2. 产出 `knowledge/device/<型号>.json`（candidate 状态）和 `reference/<型号>.md`。
3. 任务 skill（美团/搜索）直接复用该设备库。

### 6.5 知识回写

执行中遇到新坑，按 candidate 写入；同一问题被 ≥2 次独立验证后再晋升：

```bash
python3 scripts/kb.py add --kind device --title "..." --detail "..."
python3 scripts/kb.py promote <id>
```

知识条目状态：`verified / candidate / unverified / expired`。**过期条目不要直接删**，标记后保留上下文。

任务失败/慢/效果差时，复盘写到 `reviews/YYYY-MM-DD-run-<起止>.md`：按事件轴拆分耗时（思考、读屏、输入、点击、等待），指出失败点和优化方案。复盘是为了改流程，不是解释「为什么没错」。

---

## 7. 电脑端：Agent 控制（bridge）

### 7.1 无线调试配对（首次，仅人类装机需要）

**先分清两套「配对」**：

| 配对 | 谁和谁配对 | 用途 | 何时需要 |
|---|---|---|---|
| adb 配对 | 电脑 adb ↔ 手机 | 装 APK、跑 adb 命令 | 第一次装机；之后可选 |
| Shizuku 配对 | 手机里的 Shizuku ↔ 手机自己的无线调试 | 拿到 shell uid，驱动 `input`/`screencap` | 每次手机重启后；见 §3.3.1 |

下面只讲 **adb 配对**；Shizuku 的配对在 Shizuku App 内完成，不需要电脑。

1. 手机：设置 → 系统和更新 → 开发人员选项 → **无线调试** → 开启。
2. 点「使用配对码配对设备」，记下 `IP:配对端口` 和 6 位码。
3. 电脑：

```bash
ADB=~/Library/Android/sdk/platform-tools/adb
$ADB pair <phone-ip>:<pair-port>
$ADB connect <phone-ip>:<debug-port>
$ADB devices
```

配对只需一次；之后断线重连直接 `adb connect`（或 mDNS 服务名）：

```bash
$ADB mdns services
$ADB connect adb-<序列号>-xxxxx._adb-tls-connect._tcp
```

注意：

- 配对端口和调试端口**每次关闭再打开无线调试都会变**，以页面当前显示的为准。
- 关掉无线调试会**同时停掉靠它激活的 Shizuku**。想两者兼得：用 USB 执行 Shizuku 的 `start.sh`（§3.3.1），之后即使关无线调试，Shizuku 仍然存活到重启。
- 配对失败（`failed to authenticate`）通常是码过期或 IP 选错（手机有 Wi-Fi/热点两个地址），重开配对页面再试。

### 7.2 启动 bridge

```bash
cd "$POCKETMCP_ROOT"          # 本机示例：~/workspace/PocketMCP；打包项目：<项目根>/PocketMCP

# 冒烟测试：只回显，不调用 agent
POCKETMCP_URL=http://<phone-ip>:8080/mcp \
POCKETMCP_KEY=<api-key> \
python3 scripts/bubble_agent_bridge.py --handler echo

# 正式：headless Claude + PocketMCP MCP + phone-control skill
# 独立安装时 skills 目录默认 ~/workspace/ai_project/.claude/skills；
# 使用打包项目时显式传 --skills-dir "$PROJECT_ROOT/skills"（内含 phone-control/SKILL.md）。
POCKETMCP_URL=http://<phone-ip>:8080/mcp \
POCKETMCP_KEY=<api-key> \
python3 scripts/bubble_agent_bridge.py --skills-dir "$PROJECT_ROOT/skills"

# 常驻（本机当前用法）：screen 会话 + 日志
screen -dmS pmcp-bridge env POCKETMCP_URL=http://<phone-ip>:8080/mcp \
  POCKETMCP_KEY=<api-key> \
  python3 scripts/bubble_agent_bridge.py --skills-dir "$PROJECT_ROOT/skills"
screen -r pmcp-bridge          # 查看；Ctrl-A D 脱离
```

> bridge 不内置手机地址，必须用 `--url` 或 `POCKETMCP_URL` 传入，例如 `http://<手机IP>:8080/mcp`。

### 7.3 bridge 做了什么

1. 读最新 `last_id`（或 `--since-id` 指定）。
2. 循环 `bubble_chat(wait, since_id, timeout_seconds=25)` 等用户消息；消息带附件时，先把 `GET /files/{id}` 下载到 `~/.cache/pocketmcp-bubble-agent/attachments/`，把本地路径写进 prompt。
3. 把**最近 12 条上下文 + 最新消息**拼成 prompt；如果用户以 `/skill名` 开头，按名字精确匹配（先看顶层 skill，再看子 skill），把该 skill 的路径和任务一起交给 agent；未知名字按普通消息处理。
4. 启动一次 `claude -p`（每个用户消息一个进程），参数：
   - `--strict-mcp-config --mcp-config <agent-cwd>/mcp.json`
     - `mcpServers.pocketmcp`：HTTP + `X-API-Key`；key 与 URL 由环境变量传入。
     - `mcpServers.vision`：仅当检测到 `~/.cache/pocketmcp-vision/.venv/bin/python` 和 `vision_mcp.py` 时加入，stdio 启动。
     - 文件权限 0600。
   - `--allowedTools Skill Read Grep Glob mcp__pocketmcp__* mcp__vision__*` 加受限 Bash：`python3`、`ffmpeg`、`ffprobe`、`mkdir`、`echo`、`ls`、`cat`、`pwd`、`head`、`tail`、`wc`、`file`、`stat`、`grep`、`rg`、`cut`、`sort`、`uniq`、`find`。
     - **没有 adb**：手机操作只能走 MCP；Bash 只服务本地 skill 脚本（读知识库、抽视频帧等）。
   - skill 物理目录另外加 `Edit(//<物理路径>/**)`、`Write(//<物理路径>/**)` 和 `--add-dir <物理路径>`：agent 唯一能写的本机文件是 phone-control 的知识库/SKILL.md。
   - `--append-system-prompt`：手机操作规则、vision 使用规则、回复规则、安全红线、经验回写规则、物理路径提示。
   - `--output-format stream-json --verbose`：解析 assistant 文本，按「阶段结果」节流后回传气泡（不是每个工具调用都刷屏）。
5. 工作目录 `~/.cache/pocketmcp-bubble-agent/`，其 `.claude/skills/` 自动链入 `--skills-dir`（默认 `~/workspace/ai_project/.claude/skills/`，打包项目里传 `$PROJECT_ROOT/skills`）下所有含 `SKILL.md` 的 skill（含一层子 skill）；链接指向 **realpath**（物理目录），已有链接指向不一致时重建，失效/越界链接删除；skill 目录变化时自动跑 `build_skill_index.py`。
6. 每条消息执行前 `bubble_chat(action=status, state=working)`，执行中每 8s 心跳一次，结束后 `state=idle`；bridge 启动时也先发一次 `idle`，清掉上次异常退出遗留的「执行中」。面板据此显示进度/超时提示。
7. bridge 启动时把 skill 列表通过 `bubble_chat(action=skills, skills=[...])` 推给手机，供 `/` 菜单使用。

### 7.4 参数

| 参数 / 环境变量 | 默认 | 说明 |
|---|---|---|
| `--url` / `POCKETMCP_URL` | 必须显式传入 | MCP 地址，如 `http://<手机IP>:8080/mcp` |
| `--key` / `POCKETMCP_KEY` | 必填 | API Key |
| `--handler` | `claude` | `echo`、`claude`、或带 `{text}` 的命令模板 |
| `--skills-dir` / `POCKETMCP_SKILLS_DIR` | `~/workspace/ai_project/.claude/skills` | skill 源目录；打包项目用 `$PROJECT_ROOT/skills` |
| `--agent-cwd` / `POCKETMCP_AGENT_CWD` | `~/.cache/pocketmcp-bubble-agent` | 临时 MCP 配置和 skill 链接 |
| `--model` / `POCKETMCP_AGENT_MODEL` | 空（跟随主配置） | 不传或传 `auto` 时跟随主 agent 当前配置（`/model` 改了立即生效，不用重启 bridge）；传了才固定 |
| `--fallback-models` / `POCKETMCP_FALLBACK_MODELS` | 空 | 模型不存在时的备用模型（逗号分隔），仅在工具调用前重试 |
| `--timeout` | `600` | 单条消息 agent 超时（秒） |
| `--since-id` | 当前最新 | 从哪条消息之后开始轮询 |

### 7.5 agent 行为约定（写在系统提示里）

- 手机操作只能走 pocketmcp MCP；**严禁 adb**，MCP 失败就报错给你，不许绕路。
- 用 `screen_state` 的 bounds 定位；无障碍树为空/节点太少（微信、Flutter、WebView、Canvas）时改用 `vision.parse_screen`，点完再 `screen_state` 复核。
- `take_screenshot` 返回 base64 文本，不要拿它「看图」；需要视觉就走 vision。
- MagicOS 弹出「『PocketMCP』想要打开『某 App』」时，用 `tap` 按**文字**点「允许」（不要用坐标）。
- 只输出阶段性结果和问题：每条 ≤3 行，不复述工具名/命令/日志/思考过程；完成时一句话说结果。
- 安全：绝不下单/支付，最多加购物车；支付、删除、给他人发消息、改系统设置先问；不要 force-stop `com.pocketmcp`，不要关保活麦克风。
- 经验回写：任务完成后把可复用经验追加到 `knowledge/task/<任务>.json`（candidate/unverified，id 取文件内最大 +1）；新任务再建 `skills/<任务>/SKILL.md`。可以直接用 Write/Edit（Bash 白名单里也能跑 `kb.py`，但不必要）；只写物理路径，不写任何 `.claude/...` 路径。详见 `knowledge/README.md`。

### 7.6 长期常驻

bridge 是普通前台进程，终端/会话结束就退出。长期使用三选一：

```bash
# A. nohup
nohup env POCKETMCP_URL=http://<phone-ip>:8080/mcp POCKETMCP_KEY=<api-key> \
  python3 scripts/bubble_agent_bridge.py >> ~/.cache/pocketmcp-bridge.log 2>&1 &

# B. tmux
tmux new -s phone-agent
# 在会话里启动 bridge，Ctrl-b d 脱离

# C. launchd（macOS，开机自启）
# 写一个 ~/Library/LaunchAgents/com.pocketmcp.bridge.plist，
# ProgramArguments 指向 python3 和 bridge 脚本，EnvironmentVariables 里放 URL/KEY。
```

注意：

- **同时只能跑一个 bridge**（两个进程会抢同一条用户消息，可能双回复）。重启前先确认旧进程已退出。
- 手机重启/Wi-Fi 换 IP 后，`POCKETMCP_URL` 要更新；bridge 对连接失败会自动 2 秒后重试，服务恢复后自动接上。

### 7.7 自检顺序

0. 电脑能 `ping` 通手机 IP（排除 AP 客户端隔离，见 §7.8）。
1. `curl /health` 通过。
2. `tools/list` 通过。
3. bridge `--handler echo`：手机发「hello」→ 收到「收到：hello」。
4. 默认 claude 模式：手机发「打开设置」→ 看是否走 MCP 打开，并在气泡里收到阶段回复。

### 7.8 网络选择：Wi-Fi、热点与客户端隔离

PocketMCP 监听 `0.0.0.0:8080`，手机只要有一个可达 IP 就能提供 MCP。App 首页的 **Local IP** 由 `resolveIpAddress()` 遍历网卡取第一个非回环 IPv4，通常取到 Wi-Fi 地址；同时开热点时手机还有热点侧地址（实测 `wlan0: 192.168.1.30` + `wlan2: 192.168.64.101`），两者可能不同。

2026-11-06 在 Honor REP-AN00 上的实测：

- 手机连 Staff-Wifi 并开热点时，`192.168.1.30` 和 `192.168.64.101` 访问 `/health` 都正常。
- 关热点、Mac 也连 Staff-Wifi（`192.168.1.31`）后：Mac ping 手机 100% 丢包，`nc` 报 `No route to host`，连网关和其他同网段设备也 ping 不通；反过来手机 ping Mac、连 Mac 端口都正常。
- 结论：Staff-Wifi 对这台 Mac 做了**单向客户端隔离/广播过滤**，不是 PocketMCP 或 8080 的问题。adb 还能用是因为复用了已建立的 TCP 会话，新建到 adb 端口同样失败。

换网络时按这个顺序判断：

```bash
# 在电脑上
curl -fsS -m 4 http://<手机IP>:8080/health
ping -c 3 <手机IP>
nc -vz -w 2 <手机IP> 8080
ipconfig getifaddr en0     # macOS；Linux 用 ip -4 addr
route -n get <手机IP>      # macOS；Linux 用 ip route get
```

- `401`：Key 错，不是网络
- `Connection refused`：IP 可达但端口没监听 → App 里 Start Server
- 请求超时：可能被系统冻结 → 检查保活和荣耀三开关
- `No route to host` / ping 100% 丢包，且网关、其他设备也 ping 不通：当前 Wi-Fi 做了客户端隔离 → 开手机热点、用 Tailscale、USB 网络共享，或请 IT 关闭 AP isolation

热点方案：电脑连手机热点，使用**热点侧地址**。App 的 Local IP 可能显示 Wi-Fi 地址；在 Mac 上用 `route -n get default` 看网关（就是手机热点侧 IP），或让 agent 通过 MCP 执行 `ip -f inet addr` 确认。

---

## 8. 开发与修改

### 8.1 构建 / 测试 / 安装

```bash
export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"

./gradlew assembleDebug          # 产物 app/build/outputs/apk/debug/app-debug.apk
./gradlew testDebugUnitTest      # JVM 单测，不需要设备
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

### 8.2 工程结构（关键部分）

```
app/src/main/java/com/pocketmcp/
├── MainActivity.kt              # Compose 入口 + 业务逻辑（启停服务、权限、气泡开关）
├── accessibility/               # PhoneAccessibilityService
├── server/McpServer.kt          # Ktor + JSON-RPC、工具注册、SCREEN_TOOLS 面板让位
├── service/McpServerService.kt  # 前台服务、保活麦克风
├── bubble/
│   ├── ChatHub.kt               # 消息存储 + 长轮询
│   ├── BubbleOverlayService.kt  # 气泡 + 全屏透明对话页
│   ├── VoiceClipRecorder.kt     # 录音 → WAV
│   └── VoskTranscriber.kt       # 离线识别
├── tools/                       # ~35 个 MCP 工具
└── ui/screens/                  # Dashboard / Logs / Tools / Settings
```

### 8.3 新增一个 MCP 工具

1. 在 `tools/` 新建 Kotlin 文件，实现 `McpToolHandler`。
2. 在 `McpServer.init` 里 `registry.register(YourTool())`。
3. 如果它读屏或驱动前台，把名字加进 `McpServer.kt` 的 `SCREEN_TOOLS`，让面板在调用前自动收起。
4. 需要 UI 可见时同步改 `ui/screens/ToolsScreen.kt`。

### 8.4 修改气泡/对话页

相关常量集中在 `BubbleOverlayService` 的 companion：

- `BUBBLE_DP = 44`：气泡直径
- `DOCK_HIDDEN_FRACTION = 0.45f`：贴边隐藏比例（55% 露出）
- `PREFS_NAME / KEY_BUBBLE_ENABLED`：气泡开关持久化

注意几处已经踩过的坑：

- 面板打开要移除气泡窗口（否则遮挡）；收起时按最近边缘重新 `addView`。
- 窗口需要 `FLAG_LAYOUT_NO_LIMITS` 才能负坐标半隐藏。
- 输入行靠 `ViewCompat` 的 IME/navigation insets 避让键盘。
- 面板是全屏有焦点窗口，会挡住无障碍，因此 `SCREEN_TOOLS` 前必须收起并等 200ms。

### 8.5 改 bridge / 换 agent

- 换模型：**不用改 bridge**——默认跟随主 agent 配置（`/model`、settings、provider），下一条消息自动生效。需要固定或兜底时才用 `--model` / `--fallback-models`（`POCKETMCP_FALLBACK_MODELS=glm-5.2,glm-5.1`）。
- 接自己的 agent：`--handler '<命令模板，用 {text}>'`，或直接改 `make_handler()`。
- 调整 agent 行为：改 `AGENT_PROMPT`（注意保持「MCP-only、无 adb、只报阶段结果、安全红线」）。
- 增加工具权限：改 `claude_command_template()` 里的 `allowed` 列表。Bash 只按命令名白名单放开，**永远不要放开 `adb`**；需要新的本地脚本命令时单独加一项，不要改成 `Bash(*)`。

### 8.6 开发 phone-control skill

- 新任务 SOP 放 `skills/<task>/SKILL.md`，声明消费/产出哪些知识。
- 设备事实和坑写进 `knowledge/`，用 `kb.py` 管理状态，不要只写在对话里。
- 新机型先跑 `device-adapt`，不要拿旧机型坐标硬套。

---

## 9. 升级、换机与日常维护

### 9.1 升级 PocketMCP

```bash
./gradlew assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

安装后依次检查：

1. Settings → Shizuku 状态；重装后若未授权，重新 **Authorize PocketMCP**。
2. 无障碍是否还绑定（重装常被解绑）→ 重跑 §3.3 的 adb 命令或手动打开。
3. 打开 App → Start Server。
4. 气泡开关是否保留（持久化在 `pocket_mcp_prefs`）；服务启动后气泡应出现。
5. bridge 无需重启：它会在连接失败后自动重试。

### 9.2 换新手机

1. 按 §2~§5 装 App、给权限、开保活和气泡。
2. 用新 IP 启动 bridge：`POCKETMCP_URL=http://<new-ip>:8080/mcp`。
3. 跑一次 `phone-control` 的 `device-adapt`，产出新机型知识库。
4. 在真机上重点复测：后台冻结（保活是否有效）、悬浮窗是否被系统隐藏、无障碍点击是否可用、MagicOS 打开 App 的确认框。

### 9.3 日常

- 手机重启后：PocketMCP 服务不会自动起（除非系统恢复），需要打开 App 点 Start Server；气泡随服务恢复。
- 换 Wi-Fi / 路由器重启：手机 IP 可能变；更新 bridge 的 URL 或改用 mDNS。
- 对话记录：SharedPreferences 明文保存最近 200 条；面板折叠栏有「清空」。

---

## 10. 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| MCP 返回 401 | API Key 错/已轮换；或 `~/.cache/pocketmcp-bubble-agent/mcp.json` 里是旧 key | App 内查看当前 key；用同样的 key 重启 bridge，它会重写 mcp.json |
| 气泡里 `/` 没有 skill 列表 | bridge 没连上或还没推送 | 看 bridge 日志是否有 `bubble_chat skills`；重启 bridge 后重开面板 |
| 附件发出后 agent 说找不到文件 | 下载失败（网络/key） | 看 bridge 日志 `attachment download failed`；重新发一次，或改用文字描述 |
| 退后台后端口能连但无响应 | 荣耀 cgroup 冻结 | 开 Background Keep-Alive（麦克风）；确认应用启动管理三开关已手点 |
| 重装后 tap/screen_state 失效 | 无障碍被解绑 | 重跑无障碍 adb 命令或系统设置重开 |
| 重启后 tap/截图报 `Tool unavailable ... Shizuku` | 未 root 的手机重启后 Shizuku 服务停止 | 打开 Shizuku 重新激活（USB `start.sh` 或无线调试），确认 PocketMCP 授权 |
| 关掉无线调试后 Shizuku 立刻停止 | 无线调试激活的 Shizuku 依附于 adb 会话 | 改用 USB 执行一次 `start.sh`；或保持无线调试开启 |
| Shizuku 显示已授权但 PocketMCP 报未授权 | 重装 APK 后签名/授权关系变化 | Settings → Shizuku → Authorize PocketMCP 重新授权 |
| 视觉识别总返回 `[Unsupported Image]` | 当前模型不支持多模态 | 换多模态模型，或配置外部 OCR（`~/.config/pocketmcp-vision/router.json`） |
| 状态栏一直有麦克风图标 | 保活录音正常运行 | 正常现象；不需要时关掉 Keep-Alive |
| 点气泡没反应 | 气泡开关关 / 服务未运行 / 无悬浮窗权限 | 三项逐一检查 |
| 面板打开后 agent 只看到聊天页 | 旧版本没有自动收起 | 升级到含 `SCREEN_TOOLS` 自动让位的版本 |
| agent 打开 App 卡住 | MagicOS 确认框 | agent 应按文字点「允许」；确认提示符仍在 |
| agent 说没有 adb / 拒绝执行命令 | 设计如此（MCP-only） | 让它改用 MCP 工具；MCP 不支持的操作会直接报错 |
| 手机发消息没回复 | bridge 没跑 / 跑在别的目录 / key 错 | 看 bridge 日志；先 `--handler echo` 自检 |
| 同一条消息收到两次回复 | 跑了两个 bridge | `ps -axo pid,args \| grep bubble_agent_bridge`，只留一个 |
| 8080 被占用 / Address already in use | 上次服务未释放端口 | App 内 Stop → Start；必要时重启手机 |
| 停止服务后气泡消失 | 设计如此 | 重新 Start Server 后气泡恢复 |
| 系统「设置」页看不到悬浮球 | MagicOS 对第三方悬浮窗的特殊处理 | 正常；离开设置页即可 |
| 中文输入乱码 | adb 注入经过中文输入法 | agent 用 `search_screen` 的 `ACTION_SET_TEXT` 写中文，不要用 adb input |
| `launch_app` 只看到一个应用 | MagicOS 包可见性限制（待查） | 用桌面搜索 + tap，或让用户手动打开 |
| `scroll_screen` 在轮播页无效 | 页面中央是横向轮播，吞纵向手势 | 换结果列表/切换 tab；或按节点 `ACTION_SCROLL_FORWARD` |
| App 的 Local IP 与热点侧地址不一致 | 手机双接口（Wi-Fi + 热点），App 取第一个非回环 IPv4 | 用电脑默认网关或 `ip -f inet addr` 确认实际可达地址，详见 §7.8 |
| 同一 Wi-Fi、电脑能上网但连不上手机 | 该 Wi-Fi 做了 AP 客户端隔离：电脑 ping 手机、网关、其他设备都失败 | 开热点、Tailscale、USB 共享，或请 IT 关 isolation；详见 §7.8 |

---

## 11. 验收清单（新手机）

```
□ /health 正常，tools/list 200
□ Settings → Shizuku 显示已授权；device_info / screen_state 能通
□ 气泡出现，点开是全屏透明页，收起后贴边半隐藏
□ 文字发送后按钮变蓝色发送图标，消息进入历史
□ ＋ 能选图片/视频，附件在对话里显示缩略条
□ 输入 / 弹出 skill 列表，能看到 phone-control 与各子 skill
□ 语音按住录音可识别（有 Vosk 模型时）
□ echo bridge：发 hello → 收到「收到：hello」
□ claude bridge：发「打开设置」→ agent 用 MCP 打开，气泡只收到阶段结果
□ agent 能自动匹配 skill；发 /wechat-chat 时强制走该 skill
□ 面板在 agent 操作时自动收起，气泡回贴边
□ MagicOS 打开 App 的确认框被 agent 按文字点「允许」
□ 无障碍树为空的页面（如微信）能用 vision.parse_screen 识别
□ 熄屏 2 分钟后 /health 仍正常（保活生效）
□ bridge 没有 adb 权限（agent 不会调用 adb）
```

---

## 附录 A：常用命令

```bash
# 服务
curl -s http://<phone-ip>:8080/health
curl -s -X POST http://<phone-ip>:8080/mcp -H "Content-Type: application/json" \
  -H "X-API-Key: <key>" -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'

# 气泡对话
curl -s -X POST http://<phone-ip>:8080/mcp -H "Content-Type: application/json" \
  -H "X-API-Key: <key>" -d '{"jsonrpc":"2.0","id":1,"method":"tools/call",
  "params":{"name":"bubble_chat","arguments":{"action":"history","limit":20}}}'

# bridge
POCKETMCP_KEY=<key> python3 scripts/bubble_agent_bridge.py --handler echo
POCKETMCP_URL=http://<phone-ip>:8080/mcp POCKETMCP_KEY=<key> \
  python3 scripts/bubble_agent_bridge.py

# 无障碍
adb shell settings put secure enabled_accessibility_services \
  com.pocketmcp/com.pocketmcp.accessibility.PhoneAccessibilityService
adb shell settings put secure accessibility_enabled 1

# 悬浮窗
adb shell appops set com.pocketmcp SYSTEM_ALERT_WINDOW allow

# 调试期保持屏幕
adb shell svc power stayon true
adb shell settings put system screen_off_timeout 1800000
```

## 附录 B：关键常量 / 文件

| 项 | 值 |
|---|---|
| 包名 | `com.pocketmcp` |
| 版本 | `1.0.0-beta.18` / versionCode 18 |
| compile / min / target SDK | 34 / 26 / 31（target 实验期锁定） |
| MCP 端口 | 8080 |
| MCP 端点 | `POST /mcp`、`GET /mcp|/sse`、`/ws`、`/health`、`/tools` |
| 无障碍服务 | `com.pocketmcp/com.pocketmcp.accessibility.PhoneAccessibilityService` |
| 气泡尺寸 / 隐藏比例 | 44dp / 45% 隐藏（55% 露出） |
| 气泡开关 | `pocket_mcp_prefs` → `pref_bubble_enabled` |
| 对话记录 | `bubble_chat_state`，最多 200 条 |
| bridge 地址 | 由 `--url` / `POCKETMCP_URL` 指定（无内置默认） |
| bridge agent 工作目录 | `~/.cache/pocketmcp-bubble-agent/` |
| bridge 附件目录 | `~/.cache/pocketmcp-bubble-agent/attachments/` |
| bridge skill 源目录 | `$PROJECT_ROOT/skills`（`$SKILL_ROOT` 为其下的 phone-control） |
| agent 可写目录 | 仅 phone-control 物理目录（`Edit/Write(//…/**)`） |
| bridge 允许的工具 | `Skill` `Read` `Grep` `Glob` `mcp__pocketmcp__*` `mcp__vision__*` + 受限 Bash（python3/ffmpeg/文件命令，无 adb） |
| bridge 超时 | `--timeout` 默认 600s；不设模型时跟随主 agent |
| vision Python | `~/.cache/pocketmcp-vision/.venv/bin/python`（`scripts/setup_vision.sh` 生成） |
| 气泡 skill 列表 | 来自 `bubble_chat(action=skills)`；输入 `/` 触发，一屏 6 行可滚动 |
| Vosk 模型 | `vosk-model-small-cn`，放 `files/vosk-model-small-cn` |

## 附录 C：文档索引

| 文档 | 内容 |
|---|---|
| `README.md` | PocketMCP 总览、安装、MCP 客户端接入、开发 |
| `KEEPALIVE_HONOR.md` | 荣耀防冻结实验与静音麦克风保活原理 |
| `docs/harness-setup.md` | 各类 AI 工具连接 PocketMCP 的配置（HTTP/stdio） |
| `docs/phone-setup-and-agent-guide.md` | **本文：新手机全流程** |
| `docs/usage-guide.md`（项目根） | 真机截图版使用指南（页面、权限、气泡、示例任务） |
| `PHONE_CONTROL_PROJECT_REPORT.md`（工作区） | 项目汇报：设计对比、踩坑、验证记录 |
| `phone-control/SKILL.md` | skill 工作流、铁律、知识契约 |
| `phone-control/README.md` | skill 安装、无线 adb 配对、新机型适配 |
