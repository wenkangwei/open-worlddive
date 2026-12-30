# pc-use 经验记录

- 2026-12-23：首次搭建。起因：WSL 直接 interop PowerShell 模拟点击直播姬（管理员程序）时输入被 UIPI 拦截，
  光标停住。改为「elevated agent + 权限闸门 MCP」，验证：pc_focus/pc_click 成功在直播姬点开「窗口捕获」浮层。
- 直播姬 8.20.0.11830 安装于 `C:\Program Files\bililive\livehime\livehime.exe`，manifest 为 requireAdministrator。
- Windows 用户 `<user>`，屏幕物理分辨率 2560×1600（系统缩放 150%）。
