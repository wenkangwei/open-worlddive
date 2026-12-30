---
name: pc-use
description: 控制用户 Windows 电脑（截图、窗口列表/聚焦、鼠标点击拖拽滚轮、键盘按键/输入、启动程序）。Permission-gated MCP（server=pcuse）+ 管理员权限 Windows agent（一次 UAC 授权）；用户可在 config.json / pc_ctl.py 随时关闭权限。
---

# pc-use · Windows 电脑控制（权限受控）

和 phone-use 同款思路：**MCP 工具接口**（Claude 侧 `mcp__pcuse__pc_*`）+ 独立后端 agent。
所有动作都有权限闸门，用户可随时一键关掉。

## 架构

```
Claude / MCP client
   │  stdio JSON-RPC (mcp__pcuse__pc_*)
   ▼
scripts/pc_use_mcp.py        ← 权限闸门（读 .agent/pc_use/config.json）
   │  文件队列：%TEMP%\niji_pc_use\req_<id>.json → res_<id>.json
   ▼
scripts/pc_agent.ps1         ← 以管理员身份运行的 Windows 端 agent（UAC 启动）
   │  SendInput / GDI 截图 / EnumWindows / Start-Process
   ▼
Windows 桌面（2560×1600 物理像素）
```

为什么需要管理员 agent：**直播姬等程序 manifest 是 requireAdministrator**；普通权限进程
往高权限前台窗口 SendInput 会被 UIPI 静默丢弃（表现为光标卡住/点击无效）。
高权限 agent 由 `pc_ctl.py start` 通过 UAC 启动（用户在弹窗点「是」），平时不常驻。
**没有网络端口**：仅本机临时目录文件队列，只有同一 Windows 用户可读写。

## 权限开关（用户可随时撤销）

配置文件：`.agent/pc_use/config.json`（不入库）

```json
{
  "enabled": true,
  "allow": {"screen": true, "mouse": true, "keyboard": true, "window": true, "launch": true}
}
```

```bash
CTL="python3 skills/hardware/pc-use/scripts/pc_ctl.py"
$CTL status                               # 看开关 + agent 是否在跑（只读，永远可用）
$CTL enable --categories screen,mouse     # 开启并限定类别
$CTL disable                              # 一键关闭：写 stop 信号，agent 退出，全部 pc_* 被拒
$CTL start                                # 触发 UAC 启动管理员 agent（需用户点「是」）
$CTL stop                                 # 只停 agent（不改 enabled）
$CTL doctor
```

- `enabled=false`（默认）时，除 `pc_status` 外所有工具直接返回 error，不会排队。
- `disable` 会同时写 `stop.flag`，管理员 agent 自行退出；想彻底停用 MCP 就删 `.mcp.json` 里的 `pcuse` 条目。
- `pc_type` 走剪贴板粘贴（会覆盖剪贴板），限长 4000 字。
- `pc_launch` 只执行 Start-Process；不要用来启动未知来源程序。

## MCP 工具（server `pcuse`）

| 工具 | 类别 | 说明 |
|---|---|---|
| `pc_status` | （只读） | 开关、类别、agent 心跳、屏幕尺寸 |
| `pc_screenshot` | screen | 整屏截图，返回图片 + 宽高 + 光标坐标 |
| `pc_windows` | window | 可见窗口 hwnd/title/rect/minimized + 当前前台 |
| `pc_focus` | window | 按 hwnd 把窗口切到前台（含 alt 键 trick） |
| `pc_launch` | launch | Start-Process 启动程序/文件/URL |
| `pc_move` | mouse | 移到 (x,y) |
| `pc_click` | mouse | 点击 (x,y)，button=left/right/middle，count=1/2 |
| `pc_drag` | mouse | (x1,y1) → (x2,y2) 按住拖动 |
| `pc_scroll` | mouse | 在 (x,y) 滚轮，delta ±120/格 |
| `pc_key` | keyboard | 单键/组合键：`enter` `esc` `f5` `ctrl+s` `alt+tab` 等 |
| `pc_type` | keyboard | 输入文本（中文走剪贴板粘贴） |

## 标准操作流程

1. `pc_status` → 确认 `enabled=true` 且 `agent_running=true`；没在跑就调 `pc_ctl.py start` 并请用户点 UAC「是」。
2. `pc_screenshot` 看当前屏幕（返回图片）。
3. `pc_windows` 找目标窗口 hwnd → `pc_focus` 切前台 → 再截图确认。
4. 按截图坐标系点击/输入（**坐标 = 物理像素**，本机 2560×1600，150% 缩放；截图像素直接对应坐标）。
5. 每次关键操作后再 `pc_screenshot` 验证结果；不要连续盲点。
6. 完成或用户说停 → `pc_ctl.py disable`（或 stop）。

## 坑与经验

- **WSL 调用 Windows**：powershell 在 `/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe`
  （PATH 里没有 powershell.exe）。用户临时目录通过 `[IO.Path]::GetTempPath()` 拿，当前是
  `/mnt/c/Users/<user>/AppData/Local/Temp/niji_pc_use`。
- **DPI 缩放**：非 DPI-aware 进程看到的是 1707×1067 虚拟坐标；agent 启动即 `SetProcessDPIAware()`，
  所以它和截图的坐标都是 2560×1600 物理像素。
- **UIPI**：管理员窗口（直播姬）在前台时，普通权限脚本的 SendInput/SetCursorPos 会静默失效，
  光标像被冻住。必须由管理员 agent 发输入；不要在普通进程里怀疑坐标错。
- **直播姬**：`C:\Program Files\bililive\livehime\livehime.exe`（requireAdministrator）。
  「添加素材 → 窗口」会弹出左下角的「窗口」配置浮层：先在下拉框选窗口再点「确定」。
- **PowerShell 5.1**：脚本里避免 `::new()` 等新语法；JSON 用 `ConvertTo-Json -Compress`，
  写文件用 `UTF8Encoding($false)`；`-STA` 保证剪贴板可用。
- 文件队列用 `.tmp` 写完后 `os.replace`/`Move-Item -Force` 原子改名，避免读到半个 JSON。
- 心跳 `heartbeat.txt` 每 0.8s 刷新；MCP 侧 3s 内无心跳即判定 agent 未运行，快速报错不等超时。

## 文件

- `scripts/pc_common.py` — 配置/权限、spool 路径解析、RPC
- `scripts/pc_use_mcp.py` — MCP stdio server（权限闸门 + 工具定义）
- `scripts/pc_agent.ps1` — 管理员 Windows agent（动作实现）
- `scripts/pc_ctl.py` — 开关/启动/停止 CLI
- `scripts/check.py` — 自检（layout manifest check）
