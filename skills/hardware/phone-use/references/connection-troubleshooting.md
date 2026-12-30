# 手机连接排障 Checklist（ADB 无线）

> 症状 → 判定 → 动作。先跑 `python3 scripts/doctor.py`，它会自动做下面大部分检查并给下一步。
> 目标：5 分钟内定位是「手机没开」「密钥没授权」「端口没监听」还是「USB 链路没通」。

## 0. 先看状态

```bash
export ADB_BIN=~/workspace/open-worlddive/vendor/android-platform-tools/platform-tools/adb
$ADB_BIN devices -l
```

| 状态 | 含义 | 跳到 |
|---|---|---|
| `device` | 在线 | ✅ 直接跑 `scripts/device.py info` |
| `unauthorized` | 电脑密钥未被手机信任 | §2 |
| `offline` | 连接会话失效 | §3 |
| 空 / `connection refused` | 手机 5555 没监听 | §4 |
| 空 + Windows 也看不到设备 | USB 链路/线/口 | §5 |

## 1. 一键诊断

```bash
cd skills/hardware/phone-use
python3 scripts/doctor.py            # 在线/未授权/离线/端口未监听 全判断
python3 scripts/autoconnect.py       # 已知 IP → 全网段扫 5555 → 自动重连
```

## 2. unauthorized（密钥未授权）

1. 解锁手机，等「允许 USB 调试」弹窗 → 勾**一律允许** → 允许。
2. 没弹窗：开发者选项 → **撤销 USB 调试授权** → 拔插/重连，等弹窗。
3. 还不行：`$ADB_BIN kill-server` 后重连（同一把 `~/.android/adbkey`）。
4. 仍不行：开发者选项里打开「仅充电时允许 ADB 调试」（华为常见）。

## 3. offline（会话失效）

```bash
$ADB_BIN disconnect 192.168.1.20:5555
$ADB_BIN kill-server
$ADB_BIN start-server
$ADB_BIN connect 192.168.1.20:5555
```

仍 offline：手机端关/开一次「USB 调试」或重启手机；再走 §4。

## 4. connection refused（5555 没监听）

Android 10 没有常驻「无线调试」；5555 是 USB `tcpip` 切出来的，**手机重启/拔线后会复位**。

1. 数据线连电脑，手机通知栏选「传输文件/MTP」
2. Windows 侧（platform-tools）：
   ```
   adb.exe devices                 # 必须能看到手机
   adb.exe tcpip 5555
   adb.exe shell ip -f inet addr show wlan0    # 取当前 IP
   ```
3. 回 WSL：`python3 scripts/autoconnect.py`（会扫描网段，IP 变了也能找到）

> 如果 `adb.exe devices` 也是空的，先解决 §5，不要继续。

## 5. Windows 看不到 USB 设备

判据：设备管理器没有 HUAWEI/Android；`Get-PnpDevice | ? InstanceId -match 'VID_12D1'` 为空。

- 换**数据线**（很多线只供电）；换主机**后置** USB 口（不走 HUB/前面板）
- 手机通知栏必须有「USB 连接方式」；没有就是线/口问题
- 华为开发者选项里打开「允许 HiSuite 通过 HDB 连接设备」
- 手机 USB 口清灰/换方向插

## 6. IP 变了

`autoconnect.py` 会扫 `192.168.1.0/24` 的 5555。跨网段/换 WiFi 时用 `--subnet` 指定。

## 7. 多套 adb server 冲突

Windows 与 WSL 各有一个 adb server，互不相通是正常的；但同一侧不要混用不同版本 adb。
统一用 `ADB_BIN`，排障时 `kill-server` 再 `start-server`。

## 8. 15 分钟仍不通 → 换通道

- **PocketMCP（推荐长期方案）**：手机装 App，无障碍服务直接控制，MCP server 跑在手机上，
  不依赖 ADB/USB；见 `references/pocketmcp.md`（待装）
- 备选：ARC MCP（Android 远程控制 MCP，GPLv3，自带隧道）

## 快速恢复（复制即用）

```bash
# WSL
export ADB_BIN=~/workspace/open-worlddive/vendor/android-platform-tools/platform-tools/adb
$ADB_BIN disconnect 192.168.1.20:5555; $ADB_BIN kill-server; $ADB_BIN start-server
$ADB_BIN connect 192.168.1.20:5555
cd skills/hardware/phone-use && python3 scripts/doctor.py
```
