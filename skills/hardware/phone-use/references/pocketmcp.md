# 远程手机控制：PocketMCP（可选通道）

> 目标：不再依赖 USB/tcpip 的反复折腾。手机装一个 App，MCP server 跑在手机上，
> 电脑/agent 通过局域网或 Tailscale 直接调用工具（无障碍读屏/点击/输入）。
> **ADB 仍是默认回退通道**；PocketMCP 只是可选设备能力，不进入本仓库代码依赖。

## 为什么选它

| 项 | PocketMCP | ARC MCP（备选） | mobile-mcp（host 侧） |
|---|---|---|---|
| 控制方式 | 手机内 MCP server + 无障碍服务 | 手机内 MCP server + 无障碍 + 隧道 | 电脑 ADB 驱动 |
| 需要 USB/电脑 | 安装时一次，之后不需要 | 不需要 | 需要 ADB |
| Android 兼容 | **minSdk 26（Android 8+）**，Android 10 可用 | 未核验 | 取决于 ADB |
| 许可 | MIT | GPLv3+ | 见仓库 |
| 热度/维护 | 23★，2026-10 仍更新 | 926★，2026-12 活跃 | 11.3k★ |
| 适配本仓库 | 本地已有完整使用文档（PocketAgent 包） | 需另读文档 | 仍需 ADB |

结论：**PocketMCP 主选**，ARC MCP 作备选。ManOJ PocketAgent（5★、AGPL、Android 11+）不适用这台 Android 10。

## 安装（一次）

APK 静态检查通过后再装（minSdk 26 / 26.5MB / 包名见 badging）。用现有无线 ADB：

```bash
export ADB_BIN=~/workspace/open-worlddive/vendor/android-platform-tools/platform-tools/adb
$ADB_BIN -s 192.168.1.20:5555 install -r -t /path/to/PocketMCP-debug.apk
```

> `-t` 必须加（debug 包 test-only）；装完可能需要在手机上允许安装未知来源。

## 首次配置（手机）

1. 打开 PocketMCP → **Server** 页：确认端口 8080 → Generate Key（或已有）→ **Start Server**
2. 记下 **Local IP** 与 Endpoint：`http://<手机IP>:8080/mcp`，API Key 形如 `X-API-Key: ...`
3. **Settings** 页逐项授权：
   - 悬浮窗（气泡）
   - 无障碍服务（tap / screen_state / search_screen / 截图回退）
   - 通知使用权
   - 麦克风（可选，气泡语音）
4. 华为/荣耀：电池 → 应用启动管理 → 关闭自动管理 → 允许自启动/关联启动/后台活动

## 验证

```bash
curl -sS -m 5 http://<手机IP>:8080/health
# {"status":"ok","running":true,"port":8080,"secured":true}

curl -s -X POST http://<手机IP>:8080/mcp \
  -H 'Content-Type: application/json' -H 'X-API-Key: <KEY>' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

## 网络

- 同一局域网可直接用；跨网/出门用 **Tailscale**（手机装 Tailscale，电脑同 tailnet）。
- 不要公网裸奔；API Key 泄露就重新生成。
- 换网/IP 变化后：`curl /health` 再确认；建议路由器给手机 DHCP 静态分配。

## 安全与红线

- 这是第三方 App（MIT，源码公开），安装前看 `aapt` 权限清单；不给无关权限。
- 远程控制能力只用于本账号运营：**支付/转账、验证码、相册隐私、系统设置一律不碰**。
- 截图/读屏可能含隐私：默认不落库，人工打码后才可作证据。
- 失败回退：MCP 不通时仍走 ADB（`scripts/doctor.py` → `autoconnect.py`）。

## MCP 原生桥（Claude Code 直接调用）

仓库根 `.mcp.json`：

```json
{"mcpServers": {"pocketmcp": {
  "command": "python3",
  "args": ["skills/hardware/phone-use/scripts/pocketmcp_mcp.py"]
}}}
```

- 桥从 `.agent/pocketmcp.key` 读 Key，从 `POCKETMCP_URL`（默认
  `http://mar-lx3a:8080/mcp`）读地址；不把 secret 写进配置
- 支持 stdio JSON-RPC：`initialize` / `tools/list` / `tools/call`
- 重启 Claude Code 或 `/mcp` 批准项目 MCP 后，工具以 `mcp__pocketmcp__*` 出现

## 接入本仓库

- 不使用 PocketMCP 的源码/二进制作为仓库依赖；只通过 HTTP MCP 调用。
- 在 agent 的 MCP 配置里加：
  ```json
  {"mcpServers": {"pocketmcp": {"url": "http://<手机IP>:8080/mcp",
                                "headers": {"X-API-Key": "<KEY>"}}}}
  ```
- 本 skill 的 `SKILL.md`/`references/connection-troubleshooting.md` 保留 ADB 排障路径。

## 备选：ARC MCP

- `danielealbano/android-remote-control-mcp`（926★，GPLv3+）：App 在手机上跑 MCP server，
  无障碍控制 + 可选加密隧道 + Privacy Mode（发往 AI 前隐藏个人信息）。
- 适合不想用 Tailscale 的场景；GPL 许可与隧道依赖需先评估。
