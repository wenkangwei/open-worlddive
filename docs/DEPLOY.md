# 部署与启动指南（Deployment & Startup）

> 适用：本机 / WSL / 新机器从零把 open-worlddive 跑起来。
> 统一命令入口：`./scripts/wb service <子命令>`（等价 `python3 scripts/service.py ...`）。
> 相关：`README.md`「安装与使用」、`scripts/systemd/README.md`（常驻单元备选）、
> `apps/companion/README.md`（Android App / 伴侣后端细节）。

## 1. 服务总览

| 服务 | 端口 | 健康检查 | 启动方式 | 日志（`.agent/data/logs/`） | 必需 |
|---|---|---|---|---|---|
| `gateway` | 8790 | `GET /api/health` | `scripts/start-gateway.sh` | `gateway.log` | 核心 |
| `world` | 8787 | `GET /api/health` | `scripts/start-world.sh` | `world.log` | 核心 |
| `update` | 8795 | `GET /update.json` | `apps/companion/backend/update_server.py` | `niji-update-server.log` | 核心 |
| `bridge` | 8791 | `GET /v1/health`（`X-Niji-Token`） | `apps/companion/backend/bridge.py` | `niji-bridge.log` | 核心 |
| `cosyvoice` | 8792 | `GET /health` | `skills/software/voice-clone/scripts/cosyvoice_server.py` | `cosyvoice-server.log` | 可选 |
| `feishu` | - | 进程存活 | `apps/companion/backend/feishu_channel.py` | `feishu-channel.log` | 可选 |
| `notify-queue` | - | 进程存活 | `skills/hardware/phone-use/scripts/notify_queue/cli.py daemon` | `notify-queue.log` | 可选 |
| `repair` | - | 进程存活 | `scripts/system_repair.py daemon` | `system-repair-daemon.log` | 可选（自愈） |

入口地址（默认端口）：

- 像素世界：<http://127.0.0.1:8787>
- 工作台网关：<http://127.0.0.1:8790>（`/api/health`）
- 独立站（静态托管）：<http://127.0.0.1:8795/site/>（中文 `/site/zh/`）
- 手机更新源：<http://<本机 Tailscale IP>:8795/update.json>
- 伴侣 bridge：<http://127.0.0.1:8791/v1/health>

## 2. 一键命令（CLI）

```bash
./scripts/wb service doctor          # 部署前体检：依赖 / 密钥 / 端口 / 健康 / 自动拉起
./scripts/wb service up              # 启动全部服务（= start all，幂等）
./scripts/wb service status          # 状态表（--json 机读；核心 4 服务全健康退出码 0）
./scripts/wb service restart gateway # 重启单个服务（all / core / companion / <名字>）
./scripts/wb service logs bridge -n 80 [-f]
./scripts/wb service down            # 停止全部（见 §6：cron watchdog 会重新拉起）
./scripts/wb service selftest        # 离线自检，不触碰真实服务
```

分组：

- `core` = `gateway world bridge update`
- `companion` = `update bridge cosyvoice feishu notify-queue repair`
- `all` = 全部 8 个（默认）

脚本用法：`wb service status --json` 输出 `{"ok": bool, "services": [...]}`，便于 CI / 看板消费；
`status` 退出码：核心服务全部健康为 0，否则 1。

## 3. 全新机器部署步骤

### 3.1 依赖

```bash
# 必需：Python 3.10+，gateway/world 需要 FastAPI + Uvicorn（装到 PATH 上的 python3 环境）
pip install fastapi uvicorn

# 可选：伴侣 bridge（Claude Code SDK 后端）
#   /usr/bin/python3 需要 claude_agent_sdk；PATH 里需要 claude CLI（nvm node bin）
# 可选：CosyVoice2 声线克隆（~/.local/share/cosyvoice/venv_vllm + pretrained_models/CosyVoice2-0.5B）
# 可选：Android App 构建（JDK + Android SDK + Gradle，见 apps/companion/README.md）
# 可选：静态站重建（python3 site/build.py）
```

### 3.2 密钥（不进 git）

| 文件 | 用途 | 缺失影响 |
|---|---|---|
| `.agent/secrets/niji_bridge_token` | bridge 鉴权（`X-Niji-Token`，App 侧存同值） | `bridge` 健康检查 401、App 连不上 |
| `.agent/secrets/feishu.json` | 飞书消息通道（lark-oapi 应用凭据） | `feishu` 跳过不启动 |

```bash
mkdir -p .agent/secrets && chmod 700 .agent/secrets
# 生成/写入 token（示例）
python3 -c "import secrets; print(secrets.token_urlsafe(24))" > .agent/secrets/niji_bridge_token
chmod 600 .agent/secrets/niji_bridge_token
```

### 3.3 启动与验证

```bash
python3 scripts/layout.py check      # 目录法校验（提交前必跑）
./scripts/wb service doctor          # 体检
./scripts/wb service up              # 启动
./scripts/wb service status          # 核心 4/4 正常
curl -sf --noproxy '*' http://127.0.0.1:8787/api/health
curl -sf --noproxy '*' http://127.0.0.1:8790/api/health
curl -sf --noproxy '*' http://127.0.0.1:8795/update.json
curl -sf --noproxy '*' -H "X-Niji-Token: $(cat .agent/secrets/niji_bridge_token)" \
     http://127.0.0.1:8791/v1/health
```

### 3.4 常驻与自愈（系统层变更，启用前须维护者确认）

本仓库**默认不安装**常驻单元。当前 WSL 部署以用户 crontab 落地（`scripts/systemd/README.md` 有实况）：

- `*/2 * * * *` `scripts/niji-bridge-watchdog.sh`：幂等拉起 companion 栈
  （bridge / cosyvoice / feishu / notify-queue / repair daemon / update server）+ ADB reverse；
- `* * * * *` `scripts/business_line_schedule.py tick`：业务线定时；
- `5 * * * *` `./scripts/wb loop tick`：自进化心跳（只采集+蒸馏）；
- `30 3 * * *` `scripts/agent-data-maint.sh`：数据备份与产物清理；
- `0 * * * *` `scripts/auto-evolve-tick.sh`：自动同步/评测门禁。

`repair` daemon 每 8s 巡检 bridge / 卡死会话 / Tailscale / ADB reverse / gateway / world / 僵尸进程，
审计日志 `.agent/data/logs/system-repair.log`，需人工确认的事件走 `./scripts/wb repair list`。

## 4. 环境变量

| 变量 | 默认 | 作用 |
|---|---|---|
| `WB_GATEWAY_PORT` | 8790 | gateway 端口 |
| `A2A_PORT` | 8787 | world 端口（`run.sh` 同用） |
| `NIJI_UPDATE_PORT` | 8795 | update_server 端口 |
| `NIJI_BRIDGE_URL` | `http://127.0.0.1:8791` | bridge 地址（探测用） |
| `NIJI_BRIDGE_TOKEN` | 读 secrets 文件 | bridge 鉴权 token |
| `NIJI_AGENT_BACKEND` | `claude_sdk` | bridge agent 后端 |
| `NIJI_WORLD_BASE` | `http://127.0.0.1:8787` | update_server 反代 world 用 |
| `COSYVOICE_PORT` | 8792 | 声线克隆服务端口 |
| `PYTHON` | `python3` | start-gateway/start-world 使用的解释器 |

网络注意：`http_proxy` 会劫持 localhost，所有本地探测都要 `--noproxy '*'` 或显式绕过；
bridge 子进程的代理由 `scripts/wsl_proxy_pick.sh` 实测挑选，`NO_PROXY` 含本机/Tailscale/手机地址。

## 5. 可选组件

```bash
# 独立站重建（生成 site/index.html、site/zh/index.html 等）
python3 site/build.py

# 伴侣 App 后端单独前台运行（调试）
cd apps/companion/backend && python3 bridge.py --host 127.0.0.1 --port 8791

# Android App（需 Android SDK；构建/真机步骤见 apps/companion/README.md）
```

## 6. 故障排查

| 现象 | 排查 |
|---|---|
| `service stop` 后服务又起来了 | 正常：cron watchdog（2 分钟）与 `system_repair` daemon（8s）会自愈拉起；长期停用请改 crontab / systemd |
| gateway/world 起不来 | `./scripts/wb service logs gateway -n 100`；确认 `python3 -c "import fastapi, uvicorn"` 通过 |
| bridge 健康 401 | `.agent/secrets/niji_bridge_token` 与 App 侧不一致 / 文件权限 |
| bridge 连不上 claude | 检查 `claude` CLI 在 PATH（nvm node bin）、代理可通（`bash scripts/wsl_proxy_pick.sh`） |
| cosyvoice 慢或反复重启 | 模型加载需数十秒，watchdog 日志见 `niji-bridge-watchdog.log`；缺 venv/模型时 `service start` 会跳过 |
| sqlite `database is locked`（gateway 日志偶发） | 多进程并发写 `.agent/data/runtime/sop.sqlite`，重试即可；持续出现再排查长事务 |
| 端口被占 | `./scripts/wb service doctor` 会标出 down 但端口被占用的服务；查占用：`ss -ltnp \| grep <port>` |

## 7. 旧脚本对照

| 旧命令 | CLI 等价 | 说明 |
|---|---|---|
| `./scripts/start-all.sh` | `./scripts/wb service start gateway world` | 只起 gateway + world 并健康检查 |
| `./scripts/start-gateway.sh` | `./scripts/wb service start gateway` | 幂等（pidfile + 健康等待） |
| `./scripts/start-world.sh` | `./scripts/wb service start world` | 幂等（pidfile + 健康等待） |
| `./scripts/stop-all.sh` | `./scripts/wb service stop gateway world` | pidfile 停止 |
| `./run.sh` | — | 前台调试 world（uvicorn app:app） |
| `scripts/niji-bridge-watchdog.sh` | `./scripts/wb service start companion` | watchdog 仍是常态看护入口，CLI 按其环境规则拉起单个服务 |
