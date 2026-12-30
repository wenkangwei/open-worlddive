# PocketMCP 防冻结方案：荣耀 PGManager 下的静音麦克风保活

> 状态：**已实现并在真机验证（2026-11-05）**
> 目标设备：HONOR REP-AN00（Android 15 / MagicOS 9）
> 实现：`app/src/main/java/com/pocketmcp/service/KeepAliveMic.kt`

---

## 1. 问题

荣耀 PGManager（进程名 `Pged`）在熄屏后从 cgroup 层冻结后台 App：`freezer:/Group_*`，TCP 端口仍监听但没有响应。PocketMCP 作为普通 sideload App，退后台约 20~60s 内必冻。

## 2. 实验结果汇总（同一台设备，逐项实测）

| 状态 | 熄屏后是否冻结 |
|---|---|
| 普通后台 App（PocketMCP / 小红书 / 知乎） | 8~60s 内冻结 |
| 屏幕录制大师（荣耀市场安装）**空闲** | 20s 内冻结 → **市场安装/认证不豁免** |
| 屏幕录制大师 **录屏中、麦克风关闭** | 20s 内冻结 → **MediaProjection 本身不豁免** |
| 屏幕录制大师 **录屏中、麦克风开启** | 3 分钟以上不冻，持 `AudioIn` 唤醒锁 |
| PocketMCP **静音麦克风录音**（当前方案） | 140s+ 不冻，MCP 持续返回 401 |

关键对照：同一个 App 只切换「麦克风开/关」，豁免与否就翻转；录屏会话在两种情况下都存在（`dumpsys media_projection` 都有 `TYPE_SCREEN_CAPTURE`）。**所以豁免来源是麦克风录音，而不是录屏、更不是应用市场认证。**

另一个数据点（此前）：B 站后台播放视频时 `cpuset:/vip` 不冻结，暂停后 ~30s 冻掉；但 PocketMCP 用静音播放（USAGE_MEDIA + 音频焦点 + mediaPlayback FGS）只多撑约 60s。媒体播放特权只对预装媒体 App 生效，普通 App 复制不了。

## 3. 机制

App 持有 `AudioRecord`（MIC）录音会话期间，audioserver（uid 1041）持有
`PARTIAL_WAKE_LOCK 'AudioIn' (WorkSource{<app uid>})`。
PGManager 对「正在录音」的进程不做冻结，且该状态没有 60s 上限——连续录屏+录音实测 5 分钟以上，PocketMCP 静音录音 10 分钟长测（每分钟采样）全程未冻结。

## 4. 实现

### 4.1 `KeepAliveMic.kt`

- `AudioRecord(MIC, 8000Hz, CHANNEL_IN_MONO, PCM_16BIT)`，缓冲区取 `max(minBuffer*2, 4096)`。
- 启动后检查 `STATE_INITIALIZED` / `RECORDSTATE_RECORDING`，失败则释放并返回 false。
- 工作线程循环 `read()` 后直接丢弃采样，**不落盘、不编码、不上传**。
- `stop()` 释放录音，`onDestroy` 与服务停止时调用。

### 4.2 `McpServerService.kt`

- `startKeepAlive()`：开关关闭 → 停止；`RECORD_AUDIO` 未授权 → 只更新通知提示授权；否则先 `startForeground()` 确保 FGS 带 `microphone` 类型（Android 14+ 后台录音要求），再启动 `KeepAliveMic`。
- `foregroundServiceTypes()`：`dataSync | microphone`（`RECORD_AUDIO` 已授权时），保留 `location`。
- 已移除 MediaProjection 相关类型与代码（`KeepAliveProjection.kt` 已删除）。

### 4.3 `MainActivity.kt`

- 启动服务前检查 `RECORD_AUDIO`；未授权则弹系统麦克风权限（`RequestPermission`），授权回调后继续启动。
- Settings 页「Background Keep-Alive」开关：开启时若未授权则请求权限；服务运行中切换会发送 `ACTION_START_KEEPALIVE` / `ACTION_STOP_KEEPALIVE`。
- 通知文案：`Background keep-alive needs microphone permission — open PocketMCP to authorize`。

### 4.4 Manifest

- `McpServerService`：`foregroundServiceType="dataSync|microphone|location"`。
- 权限：`RECORD_AUDIO`（运行时）、`FOREGROUND_SERVICE`、`FOREGROUND_SERVICE_MICROPHONE` 已有。

## 5. 风险与注意

1. **隐私提示**：系统状态栏会出现绿色麦克风图标，部分机型提示「正在使用麦克风」。UI 已说明「不保存任何音频」。
2. **无真实音频采集**：采样丢弃，不写文件；但仍属于真实录音会话（audioserver 层面），无法做到「假录音」。
3. **权限撤销**：用户在系统设置撤销麦克风权限后，保活失效（服务会提示重新授权）。
4. **与其它录音 App 并发**：Android 允许多个 App 同时录音（视机型策略），实测录屏 App 录音期间 PocketMCP 未冲突；若目标机型限制并发，需实测。
5. **耗电**：8000Hz 单声道持续录音功耗低，但 PARTIAL_WAKE_LOCK 会阻止 CPU 深睡，长时间熄屏耗电会增加。
6. **targetSdk 目前锁在 31**（实验期间定的），正式发布前应评估是否回到 34+ 并补齐 `FOREGROUND_SERVICE_MICROPHONE` 的相应要求。

## 6. 验证结果

- `dumpsys audio`：`com.pocketmcp` 的 MIC 会话 `active? true`、`silenced:false`。
- `dumpsys activity services com.pocketmcp`：`types=0x81`（dataSync | microphone）。
- `dumpsys power`：`AudioIn PARTIAL_WAKE_LOCK (uid=1041 ws=WorkSource{10183})`。
- 熄屏采样：140s 内 `freezer:/`、`cpuset:/foreground`，`curl http://<手机IP>:8080/mcp` 持续返回 401（服务在线）。
- 10 分钟长测（2026-11-05）：1~10 分钟每分钟采样，`freezer:/` 全程未冻结，MCP 端口持续响应（第 7 分钟一次瞬时 000，下一分钟恢复）。

## 7. 复现实验（换机/换系统版本时）

1. 启动保活，`adb shell dumpsys audio | grep -A3 riid` 确认本 App 的 MIC 会话存在。
2. `adb shell cat /proc/<pid>/cgroup` 看到 `freezer:/`。
3. `adb shell input keyevent 26` 熄屏，每 20s 采样 `cgroup` 与 curl MCP 端口。
4. 对照：停掉保活后同样操作，应在 60s 内看到 `freezer:/Group_*`。
