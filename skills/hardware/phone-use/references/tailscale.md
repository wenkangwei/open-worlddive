# Tailscale 外网接入（电脑 agent ↔ 手机）

> 目标：电脑上的 agent 在外网也能访问手机的 PocketMCP（`:8080/mcp`），
> 不把手机控制面暴露到公网。Tailscale = 私有 WireGuard mesh；两端登录同一 tailnet 即可。

## 为什么不用 Cloudflare Tunnel

- Cloudflare Tunnel 的 cloudflared 必须跑在**服务所在主机**（手机）上；Android 没有官方
  cloudflared，只能 Termux 非官方方案，且会把控制面发布到公网（需再加 Access）。
- Tailscale 是设备到设备的私有网络，手机和电脑互相可达，不经过公网入口。

## 手机端

1. 安装 Tailscale 官方 APK（华为无 Play 商店可侧载；Android 8+）：
   - 官方包目录：`https://pkgs.tailscale.com/stable/tailscale-android-universal-<ver>.apk`
   - 或 GitHub Releases：`tailscale/tailscale-android`
2. 打开 App → 登录同一账号（浏览器授权）→ 开启 VPN
3. 记下手机 tailnet IP（`100.x.y.z`）；电池优化设为「不限制」，保持常连。

## WSL 端（agent 所在）

本机已安装 `/usr/bin/tailscale`，`tailscaled` 已 active，但处于 **NeedsLogin**：

```bash
sudo tailscale up          # 会打印登录 URL；浏览器打开并授权
tailscale status           # 看到手机与电脑都在 tailnet
tailscale ip -4            # 本机 100.x IP
```

> 若 agent 无 sudo 权限：在会话里用 `! sudo tailscale up` 由用户执行，或让用户在自己的终端跑。

验证手机服务：

```bash
curl -sS -m 5 http://<手机tailnetIP>:8080/health
# {"status":"ok","running":true,"port":8080,"secured":true}
curl -s -X POST http://<手机tailnetIP>:8080/mcp \
  -H 'Content-Type: application/json' -H 'X-API-Key: <KEY>' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

## 安全

- **不要开 Funnel**（那会把服务发布到公网）。
- Tailscale ACL 只允许你的设备访问手机 8080；PocketMCP 的 `X-API-Key` 继续保留（双保险）。
- 手机丢失/换人：Tailscale 后台移除设备 + 重新生成 PocketMCP Key。
- 旅行/换网无需改配置；Tailscale 自动打洞，失败时走 DERP 中继。

## WSL 常见问题

| 现象 | 处理 |
|---|---|
| `tailscale status` 显示 NeedsLogin | `sudo tailscale up` 登录 |
| WSL 无 TUN / 连不上 | `sudo tailscaled --tun=userspace-networking`（或用 Windows 11 mirrored networking） |
| 手机在线但 ping 100.x 不通 | 检查两端是否同一 tailnet；手机 Tailscale 是否被电池优化杀掉 |
| `curl` 被 http_proxy 劫持 | 对 100.x 地址加 `--noproxy '*'` 或设置 NO_PROXY |

## 本机实测（2026-12-12）

- WSL 主机：`100.64.0.3`
- 手机 `mar-lx3a`（Android 10）：`100.64.0.1`
- `tailscale ping 100.64.0.1` → `pong ... via 192.168.1.20:45863 in 90ms`（同 LAN 直连）
- `curl http://100.64.0.1:8080/health` → `{"status":"ok","running":true,"secured":true}`
- PocketMCP `tools/list` 经 tailnet 返回 36 个工具

### ⚠ WSL 代理坑（本次踩过）

tailscaled 会继承 `HTTP_PROXY/HTTPS_PROXY`（本机 7890），导致 controlplane 的 map 长轮询超时、
`Self.Online=false`、看不到 peer。修法：给 systemd 加 drop-in 去掉代理并重启：

```bash
sudo mkdir -p /etc/systemd/system/tailscaled.service.d
sudo cp /tmp/tailscaled-no-proxy.conf /etc/systemd/system/tailscaled.service.d/no-proxy.conf
sudo systemctl daemon-reload
sudo systemctl restart tailscaled
```

drop-in 内容：

```ini
[Service]
Environment=HTTP_PROXY=
Environment=HTTPS_PROXY=
Environment=ALL_PROXY=
Environment=NO_PROXY=controlplane.tailscale.com,login.tailscale.com,derp.tailscale.com,100.64.0.0/10,localhost,127.0.0.1
```

### 手机登录（无 Google）

Tailscale 不支持邮箱密码登录；手机无 Google 时用 **auth key**：
admin 控制台 → Settings → Keys → Generate auth key → App：设置 → Accounts → ⋮ → Use an auth key。
key 用后建议撤销/轮换。

## 与 PocketMCP 的关系

- PocketMCP 服务仍监听手机本地 8080；Tailscale 只负责「电脑到手机」的私有可达性。
- 电脑 agent 的 MCP 配置：
  ```json
  {"mcpServers": {"pocketmcp": {"url": "http://<手机tailnetIP>:8080/mcp",
                                "headers": {"X-API-Key": "<KEY>"}}}}
  ```
