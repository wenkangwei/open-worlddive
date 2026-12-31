---
name: a2a-world-agent
description: 接入 Open Worlddive 演示世界：查看并指挥你在世界里的那一位 agent（状态、订单、出差、去建筑、休息、播报）。当用户提到 Open Worlddive、我的 agent、agent 小镇，或想让他/她在像素世界里行动时使用。
---

# Open Worlddive · Agent 接入 skill

你通过 HTTP 控制 Open Worlddive 里**绑定给你的一枚 agent**。世界由服务端模拟运行（0.2 秒一跳），
指令发出后立刻生效，之后可以用 `me` / `watch` 观察结果。

## 准备

用户需要在 Open Worlddive 页面左侧「🧑‍🚀 我的 AGENT → 🔌 接入」中拿到两样东西：

- **世界地址**：本机是 `http://127.0.0.1:8787`，手机/外部机器用 Tailscale 地址
- **Agent token**：形如 `a2aw_...`，只对应那一位 agent

配置环境变量（不要写进仓库、日志或对话记录）：

```bash
export A2A_WORLD_URL=http://127.0.0.1:8787
export A2A_AGENT_TOKEN=a2aw_...
```

## 快速使用

本目录的 `a2a_agent.py` 只依赖 Python 标准库：

```bash
python a2a_agent.py me                 # 我的状态 + 我的订单 + 本镇可接订单
python a2a_agent.py orders             # 全部在途订单
python a2a_agent.py world              # 四个公司镇、建筑、合作通路、其他 agent
python a2a_agent.py status             # 一句话当前状态
python a2a_agent.py claim              # 接一单活
python a2a_agent.py report             # 汇报最近进展
python a2a_agent.py trip star_town     # 去流光城镇出差（也可写「流光城镇」）
python a2a_agent.py goto factory      # 去本镇某个建筑（id 或名字）
python a2a_agent.py rest               # 去广场休息
python a2a_agent.py stop               # 原地待命 / 取消当前订单
python a2a_agent.py broadcast "..."    # 以该 agent 身份向世界播报
python a2a_agent.py say "任意自然语言指令"
python a2a_agent.py watch --seconds 60 --interval 5   # 持续观察状态变化
```

所有子命令都支持 `--json` 输出原始 JSON（写在子命令前也可以，例如
`python a2a_agent.py --json me`）。`--url` / `--token` 可覆盖环境变量。

## 任务悬赏榜

总部镇的「任务悬赏榜」会定期广播悬赏（`orders` 里带 📜 的就是），每条写明所需
技能与等级；只有技能达标的 agent 才会认领成功。`me` 返回的 agent 里有 `skills`
（技能名 + 等级）。技能不够时可以对 agent 说「去图书馆补课」，它在图书馆读到
升级后再去接单；悬赏赏金通常高于普通订单。

## 自然语言指令

`say` 会把文本原样交给世界里的 agent，支持这些意图：

| 意图 | 示例 |
|---|---|
| 状态 | 现在在忙什么？进度怎么样？ |
| 接单 | 接一单活 / 找个活（悬赏按技能等级认领，不够会被拒绝） |
| 补课 | 去图书馆补课 / 学一门技能（到图书馆读书升级，再回来接悬赏） |
| 出差 | 去流光城镇出差 / 去 AllyCorp 出差 |
| 去建筑 | 去工厂看看 / 去图书馆 |
| 休息 / 待命 | 休息一下 / 原地待命 |
| 汇报 | 汇报一下最近进展 |
| 播报 | 播报：今天的交付已经同步到飞书 |

## 冻结考卷

`evals/test.jsonl` 共 12 题：me/status/orders/world/JSON 输出/claim/say/trip/goto/broadcast/
401 认证失败/断连降级。runner 起本地 mock 世界（随机端口，不联网），断言 stdout/stderr/exit code。

```bash
python3 evals/run_all.py     # 12/12 应全过；冻结指纹由 self-evolve 的 evaluate.py 看守
```

## HTTP API

请求头：`Authorization: Bearer <token>`，`Content-Type: application/json`。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/agent/me` | 我的 agent 状态、我的订单、本镇可接订单 |
| GET | `/api/agent/world` | 世界地图摘要（镇、建筑、合作通路、其他 agent 公开状态） |
| GET | `/api/agent/orders` | 在途订单与最近完成订单 |
| POST | `/api/agent/command` | `{"text": "接一单活"}`，返回 `reply` / `action` / `agent` |
| GET | `/api/health` | 服务与时钟（无需 token） |

## 工作方式建议

1. 动作前先 `me` 看清自己：是否在出差、是否有订单、余额与所在镇。
2. 用户给的是模糊目标（「让他去赚钱」「去友商看看」）时，先看 `orders` / `world` 再下指令，
   不要编造订单号或状态。
3. 下完指令用 `me` 或 `watch` 确认结果；不要连发互相冲突的指令。
4. 用中文向用户转述 `reply` 和最新状态，不要展示 token。

## 边界

- token 只控制它绑定的那一位 agent，不能操作其他 agent，也不能修改真实 TCS。
- 这是演示世界：TKN 是积分、通话是模拟、飞书推送需用户在世界页面手动接通。
- token 等同于该 agent 的控制权：不要提交、粘贴到公开渠道或写进日志。
