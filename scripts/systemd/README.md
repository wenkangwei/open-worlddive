# systemd 用户级定时器（启用前须用户点头——系统层变更，宪章红线）

> **2026-12-26 实况**：WSL 里 `/run/user/1000` 被 WSLg tmpfs 覆盖挂载，`systemctl --user` 连不上，
> 因此三件事已改用**用户 crontab**（饲主批准）落地：
> - `5 * * * *` `scripts/wb loop tick`（flock）
> - `30 3 * * *` `scripts/agent-data-maint.sh`（flock；首次启用前 `plan` 显示 due=0 无清理）
- `* * * * *` `scripts/business_line_schedule.py tick`（业务线定时：按注册表 schedule 启动 SOP + Niji 对话框提醒；flock；日志 `.agent/data/logs/business-schedule.log`）
>   - 含趋势日报 09:10（2026-12-26 饲主批准统一走 SOP 引擎，旧的 `10 9 * * *` trend-daily 行已移除；脚本 `scripts/trend-daily-tick.sh` 仅留作手工兜底）
>
> 本目录 systemd 单元作为将来非 WSL 环境的备份方案保留。

## 启用步骤（WSL 需 systemd 已开启：`ps -p 1 -o comm=` 显示 systemd；否则先在 /etc/wsl.conf 开 systemd 后 `wsl --shutdown` 重启）

```bash
mkdir -p ~/.config/systemd/user
cp trend-daily.service trend-daily.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now trend-daily.timer   # 启用并立即激活
systemctl --user list-timers | grep trend         # 查看下次触发
journalctl --user -u trend-daily.service -n 20    # 查看运行日志
```

## 行为

- 每日 09:10 由 `business_line_schedule.py tick` 经 gateway `POST /api/sops/sop-trend-daily/runs` 启动（n1 采集 + n2 预筛由引擎执行并记账，停在 n3 等 agent 评分；前端可看进度/历史；`trend-daily-tick.sh` 仅留作手工兜底）
- `Persistent=true`：错过（关机）会在下次开机补跑一次
- 评分（n3）是 agent 节点：数据备好后由会话内评分出刊，**不自动发**
- 日志：.agent/data/skills/business/trend-research/daily-research/tick.log

## wb loop tick（self-evolve 进化心跳，每小时）

单元 `wb-loop-tick.service` + `wb-loop-tick.timer`（同上须用户点头后才 enable）：

```bash
cp wb-loop-tick.service wb-loop-tick.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now wb-loop-tick.timer
systemctl --user list-timers | grep loop-tick
```

- 调 `scripts/wb loop tick`（= `PYTHONPATH=runtime/src python3 -m workbench.cli loop tick`），
  走 SOP 引擎跑 `sop-evolve-tick`：n1 collect（trace→EV 草稿）+ n2 distill（gene 候选提案），
  运行记账进 `.agent/data/runtime/sop.sqlite`（与 gateway 同源）
- 只采集/蒸馏（只读提案），不合入；合入仍走 evaluate + merge 门禁
- 手动跑：`scripts/wb loop tick [--json]`

## agent 数据维护（backup + prune，每日 03:30）

单元 `agent-data-maint.service` + `agent-data-maint.timer`（同上须用户点头后才 enable）：

```bash
cp agent-data-maint.service agent-data-maint.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now agent-data-maint.timer
systemctl --user list-timers | grep agent-data-maint
```

- 调 `scripts/agent-data-maint.sh`：`agent_data.py backup`（data 打包，排除 cache/secrets）+
  `artifact_lifecycle.py scan && artifact_lifecycle.py prune --apply`（登记→摘要→归档→删除；
  保留天数读 `.agent/config.json` 的 `retention`：logs30/cache7/backups30/exports180/raw150，
  media90/attachment365；knowledge/ 与源码 skills/ 永不清理）
- `Persistent=true`：关机错过会在下次开机补跑一次；日志 `.agent/data/logs/agent-data-maint.log`

## 常驻自动修复 daemon（P0-2，由 cron watchdog 看护）

- 手动启动：`nohup /usr/bin/python3 scripts/system_repair.py daemon --interval 8 >> .agent/data/logs/system-repair-daemon.log 2>&1 &`
- `scripts/niji-bridge-watchdog.sh`（cron 每 2 分钟）会检查并拉起它（watchdog-of-watchdog）
- 审计日志：`.agent/data/logs/system-repair.log`；待人工确认事件：`.agent/data/incidents/pending/`
- 人工决定：飞书回复 `同意 <id>` / `拒绝 <id>` / `稍后 <id>`，或 `scripts/wb repair approve|reject|snooze <id>`；
  `scripts/wb repair list|status` 查看；`scripts/wb repair apk-incident --reason "..."` 生成 APK 人工升级事件。

## 后续（运维待办）

- gateway 常驻（supervisor/systemd）后，可改为 timer 调 `POST /api/sops/sop-trend-daily/runs` 走 SOP 引擎记账

## 常驻服务（gateway / world，同样是系统层变更，启用须用户点头）

```bash
cp agent-workbench-gateway.service agent-workbench-world.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now agent-workbench-gateway.service agent-workbench-world.service
systemctl --user status agent-workbench-gateway.service agent-workbench-world.service
```

- 端口：gateway `127.0.0.1:8790`，world `0.0.0.0:8787`；健康检查 `/api/health`
- 手动后台：`scripts/start-all.sh`（PID 文件 `.agent/data/*.pid`，日志 `.agent/data/logs/`）；`scripts/stop-all.sh`
- 前台调试：`scripts/start-gateway.sh --foreground` / `scripts/start-world.sh --foreground`
- 单元重启策略：`Restart=on-failure`；日志也可看 `journalctl --user -u agent-workbench-gateway -n 50`
