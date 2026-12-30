#!/usr/bin/env python3
"""MCP stdio 桥：remote-ops 只对飞书 owner 会话开放（server 名 repoops）。

工具：
  repo_status            只读项目/服务/自进化状态摘要
  evolve_status          只读自进化状态摘要
  list_progress_todos    只读 PROGRESS 可自动推进待办
  request_evolve(task)   创建待确认 token 并给 owner 发交互卡片（按钮确认/取消后才执行）
  request_code_change(task) 同上（语义化别名，任务交给受控 worker 修改代码并验证提交）
  request_revert(sha)    创建回滚提交待确认 token

写工具绝不直接执行；确认由 feishu_channel 校验 owner 后调 repo_ops.confirm_pending()。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import repo_ops

PROTOCOL = "2024-11-05"
CHAT_ID = os.environ.get("NIJI_OPS_CHAT_ID", "")
OPEN_ID = os.environ.get("NIJI_OPS_OPEN_ID", "")

TOOLS = [
    {
        "name": "repo_status",
        "description": "只读查看项目 git 状态、最近提交、auto-evolve 自进化状态/日志尾部、待办数量、更新源健康状态",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "evolve_status",
        "description": "只读查看 self-evolve ticker 状态（last-seen SHA、最近动作/结果、日志尾部、待办数）",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_progress_todos",
        "description": "只读列出 PROGRESS.md 中可自动推进的未勾选待办",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "request_evolve",
        "description": "提交一个自进化/代码修改任务（写操作，需用户二次确认）。返回确认 token；"
                       "系统会向 owner 飞书会话发送确认卡片（确认/取消按钮），用户也可回复「确认 <token>」。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "要自进化/修改/修复的具体任务描述（≤4000 字）"},
            },
            "required": ["task"],
        },
    },
    {
        "name": "request_code_change",
        "description": "请求修改项目代码并验证提交（写操作，需用户二次确认：发送卡片按钮，也可回复「确认 <token>」，返回确认 token）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "代码修改需求与验收标准（≤4000 字）"},
            },
            "required": ["task"],
        },
    },
    {
        "name": "request_revert",
        "description": "请求回滚一个 git 提交（写操作，需用户二次确认，返回确认 token）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sha": {"type": "string", "description": "要回滚的 commit sha（7-40 位 hex）"},
                "reason": {"type": "string", "description": "回滚原因（可省略）"},
            },
            "required": ["sha"],
        },
    },
]


def reply(message: dict) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def call_tool(name: str, args: dict) -> str:
    if name == "repo_status":
        return json.dumps(repo_ops.repo_status(), ensure_ascii=False)
    if name == "evolve_status":
        return json.dumps(repo_ops.evolve_status(), ensure_ascii=False)
    if name == "list_progress_todos":
        return json.dumps(repo_ops.list_progress_todos(), ensure_ascii=False)
    if name in ("request_evolve", "request_code_change"):
        task = str(args.get("task") or "").strip()
        prefix = "代码修改请求（实现并验证后 commit/push）：" if name == "request_code_change" else ""
        res = repo_ops.create_pending(
            "evolve_request", prefix + task, chat_id=CHAT_ID, open_id=OPEN_ID
        )
        return json.dumps(res, ensure_ascii=False)
    if name == "request_revert":
        sha = str(args.get("sha") or "").strip()
        reason = str(args.get("reason") or "").strip()
        task = f"回滚提交 {sha}" + (f"（原因：{reason}）" if reason else "")
        res = repo_ops.create_pending(
            "revert_commit", task, chat_id=CHAT_ID, open_id=OPEN_ID, extra={"sha": sha}
        )
        return json.dumps(res, ensure_ascii=False)
    raise RuntimeError(f"unknown tool: {name}")


def handle(message: dict) -> bool:
    method = message.get("method")
    request_id = message.get("id")
    is_notification = request_id is None
    if method == "initialize":
        params = message.get("params") or {}
        reply({"jsonrpc": "2.0", "id": request_id, "result": {
            "protocolVersion": params.get("protocolVersion") or PROTOCOL,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "remote-ops", "version": "0.1.0"},
        }})
        return True
    if method in ("notifications/initialized", "notifications/cancelled"):
        return True
    if method == "ping":
        reply({"jsonrpc": "2.0", "id": request_id, "result": {}})
        return True
    if method in ("shutdown", "exit"):
        if not is_notification:
            reply({"jsonrpc": "2.0", "id": request_id, "result": None})
        return method != "exit"
    if method == "tools/list":
        reply({"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}})
        return True
    if method == "tools/call":
        params = message.get("params") or {}
        name = params.get("name") or ""
        args = params.get("arguments") or {}
        try:
            text = call_tool(name, args)
            reply({"jsonrpc": "2.0", "id": request_id, "result": {
                "content": [{"type": "text", "text": text}],
                "isError": False,
            }})
        except Exception as e:  # noqa: BLE001
            reply({"jsonrpc": "2.0", "id": request_id, "result": {
                "content": [{"type": "text", "text": f"remote-ops error: {e}"}],
                "isError": True,
            }})
        return True
    if not is_notification:
        reply({"jsonrpc": "2.0", "id": request_id,
               "error": {"code": -32601, "message": f"method not supported: {method}"}})
    return True


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not handle(message):
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
