#!/usr/bin/env python3
"""MCP stdio 桥：把 feishu-kb 暴露成 MCP 工具给 agent 调用（手机/飞书/常驻 SDK）。

工具（server 名 feishukb，Claude 侧名字 mcp__feishukb__<tool>）：
  list_spaces  list_nodes  read_node  search  create_doc  append_doc  move_node

协议：MCP over stdio（JSON-RPC 2.0，一行一条消息），与 pocketmcp_mcp.py 同款。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feishu_kb

PROTOCOL = "2024-11-05"

TOOLS = [
    {
        "name": "list_spaces",
        "description": "列出飞书知识库空间（space_id + 名称）",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_nodes",
        "description": "列出知识库某节点下的子节点（缺省 space_id 用默认知识库，缺省 parent 为顶层）",
        "inputSchema": {"type": "object", "properties": {
            "space_id": {"type": "string", "description": "知识库 space_id（可省略）"},
            "parent_node_token": {"type": "string", "description": "父节点 token（可省略=顶层）"},
        }},
    },
    {
        "name": "read_node",
        "description": "读取飞书知识库节点/文档正文（传 node_token 或 docx 文档 id）",
        "inputSchema": {"type": "object", "properties": {
            "node_token": {"type": "string", "description": "wiki 节点 token 或 docx document_id"},
        }, "required": ["node_token"]},
    },
    {
        "name": "search",
        "description": "在飞书知识库中按标题关键词搜索节点",
        "inputSchema": {"type": "object", "properties": {
            "keyword": {"type": "string", "description": "标题关键词"},
            "space_id": {"type": "string", "description": "限定知识库（可省略=搜全部可访问）"},
        }, "required": ["keyword"]},
    },
    {
        "name": "create_doc",
        "description": "在飞书知识库新建文档（markdown 内容会转成飞书文档块）",
        "inputSchema": {"type": "object", "properties": {
            "title": {"type": "string", "description": "文档标题"},
            "content": {"type": "string", "description": "markdown 正文"},
            "space_id": {"type": "string", "description": "知识库 space_id（可省略=默认）"},
            "parent_node_token": {"type": "string", "description": "父节点（可省略=顶层）"},
        }, "required": ["title", "content"]},
    },
    {
        "name": "append_doc",
        "description": "向已有飞书知识库文档末尾追加 markdown 内容",
        "inputSchema": {"type": "object", "properties": {
            "node_token": {"type": "string", "description": "wiki 节点 token 或 docx document_id"},
            "content": {"type": "string", "description": "追加的 markdown 内容"},
        }, "required": ["node_token", "content"]},
    },
    {
        "name": "move_node",
        "description": "把飞书知识库节点移动到指定父节点下（整理分类目录用）",
        "inputSchema": {"type": "object", "properties": {
            "node_token": {"type": "string", "description": "要移动的节点 token"},
            "target_parent_token": {"type": "string", "description": "目标父节点 token"},
            "space_id": {"type": "string", "description": "知识库 space_id（可省略）"},
        }, "required": ["node_token", "target_parent_token"]},
    },
    {
        "name": "append_image",
        "description": "向已有飞书知识库文档末尾插入一张图片（本地 PNG/JPG 路径 → 上传并插入 image block）",
        "inputSchema": {"type": "object", "properties": {
            "node_token": {"type": "string", "description": "wiki 节点 token 或 docx document_id"},
            "image_path": {"type": "string", "description": "图片路径（绝对路径，或相对仓库根/知识库目录）"},
        }, "required": ["node_token", "image_path"]},
    },
]


def reply(message: dict) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def call_tool(name: str, args: dict) -> str:
    if name == "list_spaces":
        items = feishu_kb.list_spaces()
        return json.dumps(items, ensure_ascii=False)
    if name == "list_nodes":
        nodes = feishu_kb.list_nodes(args.get("space_id"), args.get("parent_node_token"))
        return json.dumps(nodes, ensure_ascii=False)
    if name == "read_node":
        info = feishu_kb.read_node(str(args.get("node_token") or ""))
        return json.dumps(info, ensure_ascii=False)
    if name == "search":
        hits = feishu_kb.search_nodes(str(args.get("keyword") or ""), args.get("space_id"))
        return json.dumps(hits, ensure_ascii=False)
    if name == "create_doc":
        info = feishu_kb.create_doc(
            str(args.get("title") or "未命名"),
            str(args.get("content") or ""),
            args.get("space_id"), args.get("parent_node_token"),
        )
        return json.dumps(info, ensure_ascii=False)
    if name == "append_doc":
        info = feishu_kb.append_doc(str(args.get("node_token") or ""), str(args.get("content") or ""))
        return json.dumps(info, ensure_ascii=False)
    if name == "append_image":
        info = feishu_kb.append_image_to_node(
            str(args.get("node_token") or ""), str(args.get("image_path") or ""))
        return json.dumps(info, ensure_ascii=False)
    if name == "move_node":
        info = feishu_kb.move_node(
            str(args.get("node_token") or ""),
            str(args.get("target_parent_token") or ""),
            args.get("space_id"),
        )
        return json.dumps(info, ensure_ascii=False)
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
            "serverInfo": {"name": "feishu-kb", "version": "0.1.0"},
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
        reply({"jsonrpc": "2.0", "id": request_id,
               "result": {"tools": TOOLS}})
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
        except Exception as e:
            reply({"jsonrpc": "2.0", "id": request_id, "result": {
                "content": [{"type": "text", "text": f"feishu-kb error: {e}"}],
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
