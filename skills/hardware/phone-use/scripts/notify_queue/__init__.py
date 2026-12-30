"""notify-queue: 手机通知池子 / 召回 / 粗筛 / Niji 精筛 / 串行处理（phone-use 子系统）。

模块划分：
  store.py            SQLite 存储（pool / tasks / rules / settings / events）
  pocketmcp_client.py 读手机 PocketMCP 通知（stdlib HTTP JSON-RPC）
  policy.py           召回 + 粗筛打分（确定性可解释规则）
  agent.py            调 PC bridge（Niji 精筛与处理），解析 JSON 决策
  pipeline.py         poll / triage / run / once
  cli.py              命令行入口（本地 agent 与手机侧 localfiles MCP 共用）
  selftest.py         自测（临时 DB + 本地 stub HTTP，不碰手机/不烧 token）
"""
