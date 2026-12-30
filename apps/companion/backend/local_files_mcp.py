#!/usr/bin/env python3
"""MCP stdio 桥：让后台对话 agent 读取 PC 本地文件与图片（附件、收藏等）。

工具（server 名 localfiles，Claude 侧名字 mcp__localfiles__<tool>）：
  read_file(path, offset?, max_chars?)  → 读取文本文件（限制在仓库内、防敏感路径）
  read_image(path)                       → 读取图片（自动缩到 ≤1568px，返回 image content block）

协议：MCP over stdio（JSON-RPC 2.0，一行一条），与 pocketmcp_mcp.py 同款。
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
PROTOCOL = "2024-11-05"
# 只允许 Niji 用 read_file/read_image 读“用户内容”（上传附件/草图/录音/收藏原文）,
# 不允许读取 skills/、knowledge/、apps/ 等内部 skill/代码/知识库文件。
USER_CONTENT_ROOTS = [
    REPO / ".agent" / "data" / "media" / "attachments",
    REPO / ".agent" / "data" / "media" / "sketches",
    REPO / ".agent" / "data" / "media" / "recordings",
    REPO / "knowledge" / "inbox" / "raw",
]
WORKSPACE_MAX_WRITE_BYTES = 262_144
WORKSPACE_MAX_READ_CHARS = 30_000
WORKSPACE_AUDIT_LOCK = threading.Lock()


def _scope_dir_name(value: object, default: str) -> str:
    """Filesystem-safe scope segment (no /, .., control chars)."""
    v = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", v):
        v = re.sub(r"[^A-Za-z0-9_-]+", "-", v).strip("-")[:64]
    return v or default


def _workspace_root() -> Path:
    """Per-agent private workspace sandbox.

    Path: .agent/workspaces/<workspace_id>/agents/<agent_id>/workspace/
    Scope comes from backend-injected env (NIJI_MEMORY_WORKSPACE_ID/AGENT_ID),
    fixed per MCP subprocess; explicit WB_NIJI_WORKSPACE / NIJI_AGENT_WORKSPACE
    is a trusted test/deployment override.
    """
    env = (os.environ.get("WB_NIJI_WORKSPACE", "").strip()
           or os.environ.get("NIJI_AGENT_WORKSPACE", "").strip())
    if env:
        root = Path(env).expanduser()
    else:
        ws = _scope_dir_name(os.environ.get("NIJI_MEMORY_WORKSPACE_ID"), "niji")
        ag = _scope_dir_name(os.environ.get("NIJI_MEMORY_AGENT_ID"), "niji-phone")
        root = REPO / ".agent" / "workspaces" / ws / "agents" / ag / "workspace"
    return root.resolve()


def _workspace_display() -> str:
    root = _workspace_root()
    try:
        rel = root.relative_to(REPO.resolve()).as_posix()
        return rel.rstrip("/") + "/"
    except ValueError:
        return str(root)


def _workspace_audit(action: str, rel: str, ok: bool, **extra) -> None:
    rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "action": action, "path": rel,
           "ok": ok, **extra}
    try:
        path = _workspace_root().parent / "workspace_audit.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with WORKSPACE_AUDIT_LOCK:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _workspace_path(raw: object, allow_empty: bool = False) -> tuple[Path | None, str, str]:
    """解析 workspace 内路径；返回 (path, rel, error)。拒绝绝对路径/../symlink 逃逸。"""
    s = str(raw or "").strip().replace("\\", "/")
    if not s:
        if allow_empty:
            return _workspace_root(), "", ""
        return None, "", "缺少 path"
    if "\x00" in s or s.startswith("/") or s.startswith("~"):
        return None, s, "path 必须是 workspace 内相对路径"
    parts = [p for p in s.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None, s, "path 不允许包含 .."
    if not parts:
        if allow_empty:
            return _workspace_root(), "", ""
        return None, "", "缺少 path"
    root = _workspace_root()
    target = root.joinpath(*parts)
    try:
        resolved = target.resolve()
    except Exception:
        return None, s, "路径解析失败"
    if resolved != root and root not in resolved.parents:
        return None, s, "路径越出 workspace 沙箱"
    rel = resolved.relative_to(root).as_posix()
    return resolved, rel, ""


def _ws_ok(payload: dict) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}], "isError": False}


def _ws_err(msg: str, **extra) -> dict:
    return {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": msg, **extra}, ensure_ascii=False)}], "isError": True}


def _call_workspace(args: dict) -> dict:
    action = str(args.get("action") or "info").strip().lower()
    root = _workspace_root()
    try:
        if action == "info":
            files = [p for p in root.rglob("*") if p.is_file()] if root.exists() else []
            total = sum(p.stat().st_size for p in files if p.is_file())
            return _ws_ok({"ok": True, "action": "info",
                           "root": _workspace_display(),
                           "exists": root.exists(), "files": len(files), "bytes": total,
                           "max_write_bytes": WORKSPACE_MAX_WRITE_BYTES,
                           "max_read_chars": WORKSPACE_MAX_READ_CHARS})
        if action == "mkdir":
            target, rel, err = _workspace_path(args.get("path"))
            if err:
                _workspace_audit("mkdir", str(args.get("path") or ""), False, error=err)
                return _ws_err(err)
            target.mkdir(parents=True, exist_ok=True)
            _workspace_audit("mkdir", rel, True)
            return _ws_ok({"ok": True, "action": "mkdir", "path": rel})
        if action == "write" or action == "append":
            target, rel, err = _workspace_path(args.get("path"))
            if err:
                _workspace_audit(action, str(args.get("path") or ""), False, error=err)
                return _ws_err(err)
            content = args.get("content")
            if content is None:
                return _ws_err("缺少 content")
            content_s = str(content)
            if "\x00" in content_s:
                return _ws_err("不支持写入二进制/NUL 内容")
            data = content_s.encode("utf-8")
            if not data:
                return _ws_err("content 不能为空")
            if len(data) > WORKSPACE_MAX_WRITE_BYTES:
                return _ws_err(f"单次写入超过上限 {WORKSPACE_MAX_WRITE_BYTES} bytes")
            if target.exists() and target.is_dir():
                return _ws_err("目标是目录，不能写入")
            target.parent.mkdir(parents=True, exist_ok=True)
            if action == "write":
                tmp = target.with_name(target.name + ".tmp")
                tmp.write_bytes(data)
                tmp.replace(target)
            else:
                if target.exists() and target.stat().st_size + len(data) > WORKSPACE_MAX_WRITE_BYTES * 4:
                    return _ws_err("append 后文件过大")
                with target.open("ab") as fh:
                    fh.write(data)
            _workspace_audit(action, rel, True, bytes=len(data))
            return _ws_ok({"ok": True, "action": action, "path": rel,
                           "bytes": len(data), "size": target.stat().st_size})
        if action == "export":
            target, rel, err = _workspace_path(args.get("path"))
            if err:
                _workspace_audit("export", str(args.get("path") or ""), False, error=err)
                return _ws_err(err)
            if not target.exists() or not target.is_file():
                return _ws_err("文件不存在")
            data = target.read_bytes()
            max_bytes = 25 * 1024 * 1024
            if len(data) > max_bytes:
                return _ws_err(f"文件过大（>{max_bytes // (1024*1024)}MB），无法导出")
            import secrets as _secrets
            out_dir = REPO / ".agent" / "data" / "media" / "attachments"
            out_dir.mkdir(parents=True, exist_ok=True)
            safe_name = re.sub(r"[^0-9A-Za-z._\-\u4e00-\u9fff]+", "_", target.name)[:80] or "file"
            stamp = time.strftime("%Y%m%d-%H%M%S")
            out_name = f"{stamp}-{int(time.time()*1000)%1000:03d}-{_secrets.token_hex(2)}-{safe_name}"
            out_path = out_dir / out_name
            out_path.write_bytes(data)
            rel_out = out_path.relative_to(REPO).as_posix()
            _workspace_audit("export", rel, True, bytes=len(data), dest=rel_out)
            return _ws_ok({"ok": True, "action": "export", "name": target.name,
                           "path": rel_out, "bytes": len(data)})
        if action == "read":
            target, rel, err = _workspace_path(args.get("path"))
            if err:
                _workspace_audit("read", str(args.get("path") or ""), False, error=err)
                return _ws_err(err)
            if not target.exists() or not target.is_file():
                return _ws_err("文件不存在")
            data = target.read_bytes()
            if b"\x00" in data[:4096]:
                return _ws_err("这是二进制文件，不支持 workspace_read")
            text = data.decode("utf-8", errors="replace")
            offset = max(0, int(args.get("offset") or 0))
            max_chars = int(args.get("max_chars") or 12_000)
            max_chars = max(1, min(max_chars, WORKSPACE_MAX_READ_CHARS))
            chunk = text[offset: offset + max_chars]
            _workspace_audit("read", rel, True, chars=len(chunk))
            return _ws_ok({"ok": True, "action": "read", "path": rel,
                           "size": len(data), "offset": offset, "total_chars": len(text),
                           "content": chunk})
        if action == "list":
            sub = str(args.get("path") or "").strip()
            target, rel, err = _workspace_path(sub, allow_empty=True)
            if err:
                return _ws_err(err)
            if not target.exists():
                return _ws_ok({"ok": True, "action": "list", "path": rel, "items": []})
            if target.is_file():
                return _ws_ok({"ok": True, "action": "list", "path": rel, "items": [
                    {"name": target.name, "type": "file", "size": target.stat().st_size}
                ]})
            limit = max(1, min(int(args.get("limit") or 100), 500))
            items = []
            for p in sorted(target.iterdir(), key=lambda q: (not q.is_dir(), q.name.lower())):
                try:
                    st = p.stat()
                except OSError:
                    continue
                items.append({"name": p.name, "type": "dir" if p.is_dir() else "file",
                              "size": st.st_size if p.is_file() else None,
                              "mtime": int(st.st_mtime)})
                if len(items) >= limit:
                    break
            return _ws_ok({"ok": True, "action": "list", "path": rel, "items": items,
                           "count": len(items)})
        if action == "search":
            query = str(args.get("query") or "").strip()
            if not query:
                return _ws_err("search 需要 query")
            sub = str(args.get("path") or "").strip()
            target, rel, err = _workspace_path(sub, allow_empty=True)
            if err:
                return _ws_err(err)
            if not target.exists():
                return _ws_ok({"ok": True, "action": "search", "query": query, "matches": []})
            limit = max(1, min(int(args.get("limit") or 20), 100))
            matches = []
            ql = query.lower()
            roots = [target] if target.is_file() else [p for p in target.rglob("*") if p.is_file()]
            for p in sorted(roots):
                if len(matches) >= limit:
                    break
                try:
                    if p.stat().st_size > 1_000_000:
                        continue
                    data = p.read_bytes()
                    if b"\x00" in data[:4096]:
                        continue
                    lines = data.decode("utf-8", errors="replace").splitlines()
                except OSError:
                    continue
                prel = p.relative_to(root).as_posix()
                for i, line in enumerate(lines, 1):
                    if ql in line.lower():
                        matches.append({"path": prel, "line": i, "text": line[:240]})
                        if len(matches) >= limit:
                            break
            return _ws_ok({"ok": True, "action": "search", "query": query,
                           "matches": matches, "count": len(matches)})
        return _ws_err(f"workspace 不支持 action={action}（可用 info/list/read/write/append/search/mkdir/export）")
    except Exception as e:
        _workspace_audit(action, str(args.get("path") or ""), False, error=str(e)[:200])
        return _ws_err(f"{type(e).__name__}: {e}"[:300])

def _call_memory(args: dict) -> dict:
    """Memory MCP action handler: long-term memory + working state + run status.

    Isolation scope is fixed by env (`NIJI_MEMORY_WORKSPACE_ID` / `_AGENT_ID`),
    set by the backend per session; the agent cannot switch workspace/agent.
    """
    try:
        from agent_memory import MemoryStore
    except Exception as e:  # pragma: no cover
        return _ws_err(f"memory 模块不可用: {e}")
    action = str(args.get("action") or "search").strip().lower()
    try:
        store = MemoryStore(REPO)
        session_id = str(args.get("session_id") or os.environ.get("NIJI_MEMORY_SESSION_ID") or "").strip()
        if action == "search":
            query = str(args.get("query") or "").strip()
            rows = store.search(query, limit=int(args.get("limit") or 5), kind=args.get("kind"))
            return _ws_ok({"ok": True, "action": "search", "query": query,
                           "workspace_id": store.workspace_id, "agent_id": store.agent_id,
                           "count": len(rows), "memories": rows})
        if action == "read":
            ref = str(args.get("id") or args.get("key") or "").strip()
            row = store.read(ref)
            if row is None:
                return _ws_err("记忆不存在", action="read", id=ref)
            return _ws_ok({"ok": True, "action": "read", "memory": row})
        if action == "write":
            content = str(args.get("content") or "").strip()
            if not content:
                return _ws_err("缺少 content", action="write")
            tags = args.get("tags")
            row = store.write(
                content,
                key=str(args.get("key") or ""),
                kind=str(args.get("kind") or "note"),
                tags=tags,
                importance=str(args.get("importance") or "normal"),
                pinned=bool(args.get("pinned")),
                source_session=session_id,
            )
            return _ws_ok({"ok": True, "action": "write", "memory": row})
        if action == "list":
            rows = store.list_memories(kind=args.get("kind"), limit=int(args.get("limit") or 50))
            return _ws_ok({"ok": True, "action": "list", "count": len(rows), "memories": rows})
        if action == "forget":
            ref = str(args.get("id") or args.get("key") or "").strip()
            ok = store.forget(ref, hard=bool(args.get("hard")))
            return _ws_ok({"ok": ok, "action": "forget", "id": ref}) if ok else _ws_err(
                "记忆不存在", action="forget", id=ref)
        if action == "working_get":
            if not session_id:
                return _ws_err("缺少 session_id", action="working_get")
            row = store.working_get(session_id)
            return _ws_ok({"ok": True, "action": "working_get", "session_id": session_id,
                           "working_memory": row})
        if action == "working_set":
            if not session_id:
                return _ws_err("缺少 session_id", action="working_set")
            state = args.get("state")
            if isinstance(state, str):
                try:
                    state = json.loads(state)
                except ValueError:
                    state = {"value": state}
            row = store.working_set(
                session_id,
                goal=args.get("goal") if args.get("goal") is not None else None,
                state=state if isinstance(state, dict) else None,
                merge=bool(args.get("merge", True)),
            )
            return _ws_ok({"ok": True, "action": "working_set", "working_memory": row})
        if action == "recovery_status":
            runs = store.runs(session_id or None, limit=int(args.get("limit") or 10))
            unrecovered = store.unrecovered_failure(session_id) if session_id else None
            return _ws_ok({"ok": True, "action": "recovery_status", "session_id": session_id,
                           "unrecovered": unrecovered, "runs": runs})
        if action == "stats":
            return _ws_ok({"ok": True, "action": "stats", **store.stats()})
        return _ws_err(f"memory 不支持 action={action}")
    except (ValueError, TypeError) as e:
        return _ws_err(f"memory 参数错误：{e}", action=action)
    except Exception as e:
        return _ws_err(f"memory 失败：{e}", action=action)


TOOLS = [
    {
        "name": "read_file",
        "description": "读取用户上传的附件/草图/收藏原文（仅 .agent/data/media/attachments|sketches|recordings、knowledge/inbox/raw 下的文件）。权限仅限用户内容；不要用它读取 skill、代码、知识库或配置；加载手机操作子 skill 请用 phone_skill(action=search/show)。",
        "inputSchema": {"type": "object", "properties": {
            "path": {"type": "string", "description": "文件路径（例如 .agent/data/media/attachments/xxx.txt）"},
            "offset": {"type": "integer", "description": "起始字符偏移（可选，默认 0）"},
            "max_chars": {"type": "integer", "description": "最多返回字符数（可选，默认 12000，上限 30000）"},
        }, "required": ["path"]},
    },
    {
        "name": "voice_clone_setup",
        "description": "角色语音克隆一条龙：从手机上传的 mp4/mp3 录音+逐字文稿提取人声参考（默认带人声清洁：demucs 分离 BGM / GTCRN 去噪 / 高通 / 响度归一化，可按参数关闭），保存/激活新声线并合成试听。仅允许读取用户上传目录（.agent/data/media/attachments 等）。克隆声音不对时可用 denoise='off'、separate_vocals='never'、no_normalize=true 或 no_clean=true 逐个排查。",
        "inputSchema": {"type": "object", "properties": {
            "path": {"type": "string", "description": "角色语音文件路径（相对仓库根，如 .agent/data/media/attachments/xxx.mp4/mp3）"},
            "text": {"type": "string", "description": "录音的逐字文稿（必须与音频逐字一致，否则克隆音色变差）"},
            "name": {"type": "string", "description": "保存声线名（可选，同名覆盖；默认 voice-时间戳）"},
            "auto": {"type": "boolean", "description": "自动选最长连续语音段（可选）"},
            "no_play": {"type": "boolean", "description": "跳过本地试听播放（可选）"},
            "denoise": {"type": "string", "enum": ["auto", "on", "off"],
                        "description": "人声去噪（可选，默认 auto=噪声明显才去噪；off=关闭去噪，保留其它步骤）"},
            "no_denoise": {"type": "boolean", "description": "关闭去噪（可选，等价 denoise='off'）"},
            "separate_vocals": {"type": "string", "enum": ["auto", "always", "never"],
                                "description": "BGM/伴奏人声分离（可选，默认 auto；never=关闭 demucs 分离）"},
            "no_normalize": {"type": "boolean", "description": "跳过响度归一化（可选；默认 loudnorm 到约 -20 LUFS）"},
            "no_clean": {"type": "boolean", "description": "跳过全部清洁处理：分离/去噪/高通/响度归一化（可选；仅保留解码与选段/静音修剪，原始人声直接进模型，调试用）"},
        }, "required": ["path", "text"]},
    },
    {
        "name": "voice_clone_list",
        "description": "列出已保存的角色声线（名称/时长/文稿摘要/是否当前激活）",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "voice_clone_use",
        "description": "切换到一个已保存的角色声线（服务热加载，免重启）；之后你的回复 TTS 会用该声线朗读",
        "inputSchema": {"type": "object", "properties": {
            "name": {"type": "string", "description": "声线名（先用 voice_clone_list 查看）"},
        }, "required": ["name"]},
    },
    {
        "name": "voice_clone_rename",
        "description": "给已保存的角色声线改名（方便记忆与后续切换）。",
        "inputSchema": {"type": "object", "properties": {
            "old_name": {"type": "string", "description": "原声线名"},
            "new_name": {"type": "string", "description": "新声线名"},
        }, "required": ["old_name", "new_name"]},
    },
    {
        "name": "voice_clone_delete",
        "description": "删除一个已保存的角色声线。若删除的是当前激活声线，需先切换到其它声线或用 fallback_to 指定回退声线。",
        "inputSchema": {"type": "object", "properties": {
            "name": {"type": "string", "description": "要删除的声线名"},
            "fallback_to": {"type": "string", "description": "可选：删除当前声线时回退到的其他声线名"},
        }, "required": ["name"]},
    },
    {
        "name": "notify_queue",
        "description": ("查看/控制手机通知队列（多 App 通道：池子→召回→粗筛→Niji 精筛→处理）。"
                        "action: status/pool/tasks/task/why/rules/rule_add/rule_remove/skip/approve/defer/requeue/"
                        "pause/resume/config_get/config_set/config_list/poll/session_reset/threads/thread/"
                        "channels/channel_add/channel_set/channel_enable/channel_disable。"
                        "通道：channel_add app='bilibili|知乎|抖音|小红书|微博|微信' 或 package_name='包名'；"
                        "channel_enable/channel_disable/channel_set 用 app/package_name；channel_set 还可设 enabled/auto_reply/label。"
                        "消息过滤：rule_add 支持 app 范围 + kind=include_contact/exclude_contact/include_keyword/"
                        "exclude_keyword/require_keyword/mention_only/quiet_hours/auto_reply_contact；"
                        "require_keyword 的 target 支持 | 分隔（如 '私信|回复|@我'），不含则 filtered_out；"
                        "exclude_keyword/require_keyword 在直通模式也生效。"
                        "用户说开启/关闭某 App 通知、只看某类消息、忽略某类消息时调用。"),
        "inputSchema": {"type": "object", "properties": {
            "action": {"type": "string", "description": "操作类型（见描述；默认 status）"},
            "id": {"type": "integer", "description": "任务/规则 id（task/why/skip/approve/defer/requeue/rule_remove 用）"},
            "kind": {"type": "string", "description": "规则类型：include_contact/exclude_contact/include_keyword/exclude_keyword/require_keyword/mention_only/quiet_hours/auto_reply_contact"},
            "target": {"type": "string", "description": "规则匹配目标（联系人/群名片段、关键词、| 分隔多词、或 quiet_hours 的 23:00-08:00）"},
            "weight": {"type": "number", "description": "规则权重（可选，默认按类型）"},
            "note": {"type": "string", "description": "规则备注（可选）"},
            "app": {"type": "string", "description": "App 别名或包名（如 bilibili/知乎/douyin/wechat/tv.danmaku.bili）"},
            "package_name": {"type": "string", "description": "Android 包名（channel_add/channel_set 可用，替代 app）"},
            "label": {"type": "string", "description": "通道显示名（可选）"},
            "enabled": {"type": "boolean", "description": "channel_set 开关（可选）"},
            "auto_reply": {"type": "boolean", "description": "channel_add/channel_set 是否允许自动回复（可选）"},
            "limit": {"type": "integer", "description": "列表条数（可选）"},
            "query": {"type": "string", "description": "pool 搜索词（可选）"},
            "state": {"type": "string", "description": "pool 状态过滤：pooled/assigned/filtered_out/archived/skipped/done/needs_user"},
            "status": {"type": "string", "description": "tasks 状态过滤：pending_triage/queued/deferred/processing/done/needs_user/skipped/failed"},
            "reason": {"type": "string", "description": "skip/defer 原因（可选）"},
            "key": {"type": "string", "description": "配置项名（config_get/config_set）"},
            "value": {"type": "string", "description": "配置值（config_set）"},
            "thread_id": {"type": "string", "description": "会话 id（thread 查询用，如 wechat:alex / bilibili:xxx）"},
        }, "required": ["action"]},
    },
    {
        "name": "phone_skill",
        "description": ("phone-use 手机操作子 skill 索引、加载与 RSI 经验库（知识/草案按当前 workspace_id/agent_id 分区）："
                        "action=index 列全部；action=search query=任务描述 返回最匹配子 skill；"
                        "action=show name=<子skill> 返回 SKILL.md 全文 + 该子 skill 的 L0 经验摘要（先 search 选型再 show 读 SOP）；"
                        "action=knowledge_query query=场景 [subskill=...] 检索经验 L0；action=knowledge_show id=... 展开 L1；"
                        "action=knowledge_add subskill/problem/solution/detail/conditions/tags 追加候选经验（通用 UI 步骤，禁止隐私内容）；"
                        "action=knowledge_verify id=... success=true/false 记录验证（成功≥2 自动晋升 stable）；"
                        "action=draft_skill name/description/steps/pitfalls/apps 为没有子 skill 的全新 App 操作生成候选草案（不直接改正式 skill）；"
                        "action=approval_get [subskill] / action=approval_set subskill/mode/confirm/approved_by/field 查看或经用户明确确认后调整自动更新策略（field=new_subskill 控制新子 skill 自动晋升）；"
                        "action=learning_events [limit] 查看最近学习事件。"),
        "inputSchema": {"type": "object", "properties": {
            "action": {"type": "string", "enum": [
                "index", "search", "show", "knowledge_query", "knowledge_show",
                "knowledge_add", "knowledge_verify", "draft_skill",
                "approval_get", "approval_set", "learning_events"
            ], "description": "操作类型（默认 index）"},
            "query": {"type": "string", "description": "search/knowledge_query 用：任务描述/场景"},
            "name": {"type": "string", "description": "show 用子 skill 名（如 wechat-chat）；draft_skill 用新 skill 名"},
            "top": {"type": "integer", "description": "search 返回条数（可选，默认 3）"},
            "subskill": {"type": "string", "description": "knowledge_*/draft/approval 用子 skill 名"},
            "id": {"type": "string", "description": "knowledge_show / knowledge_verify 用条目 id（如 KB-TAS-001）"},
            "problem": {"type": "string", "description": "knowledge_add L0 问题（一句话）"},
            "solution": {"type": "string", "description": "knowledge_add L0 方案（一句话）"},
            "detail": {"type": "string", "description": "knowledge_add L1 详情/条件/反例（可选）"},
            "conditions": {"type": "object", "description": "knowledge_add 条件（device/os/app/version/resolution 可选）"},
            "tags": {"type": "array", "items": {"type": "string"}, "description": "knowledge_add 标签（可选）"},
            "success": {"type": "boolean", "description": "knowledge_verify 用：true=有效，false=失败（默认 true）"},
            "note": {"type": "string", "description": "knowledge_verify 备注（可选）"},
            "description": {"type": "string", "description": "draft_skill 草案描述"},
            "steps": {"type": "array", "items": {"type": "string"}, "description": "draft_skill 步骤列表或换行文本"},
            "pitfalls": {"type": "array", "items": {"type": "string"}, "description": "draft_skill 失败处理/边界（可选）"},
            "apps": {"type": "array", "items": {"type": "string"}, "description": "draft_skill 适用 App（可选）"},
            "mode": {"type": "string", "enum": ["off", "ask", "auto_check", "auto"], "description": "approval_set 模式"},
            "confirm": {"type": "boolean", "description": "approval_set 必须为 true（仅用户明确确认后才可调用）"},
            "approved_by": {"type": "string", "description": "approval_set 确认人（默认 user）"},
            "field": {"type": "string", "enum": ["approval", "new_subskill"], "description": "approval_set 配置项：approval（默认）或 new_subskill（新子 skill 自动晋升策略）"},
            "limit": {"type": "integer", "description": "查询/事件条数限制（可选）"},
        }, "required": ["action"]},
    },
    {
        "name": "memory",
        "description": (
            "Niji 的跨会话长期记忆/工作记忆（SQLite+FTS5，按 workspace/agent 隔离）。"
            "用户说「记住/别忘了/之前说过」或需要跨会话延续任务时使用。"
            "action=search query=... 搜索记忆；write key? content kind? tags? importance? pinned? 保存/更新记忆"
            "（write 同 key 覆盖；只存长期有用事实/偏好/任务状态，严禁存密码/验证码/私密聊天全文）；"
            "read id/key；list；forget id/key 遗忘；working_get/working_set 读写当前会话工作状态；"
            "recovery_status 查看最近任务/失败恢复；stats 统计。"),
        "inputSchema": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["search", "read", "write", "list", "forget",
                                                  "working_get", "working_set", "recovery_status", "stats"],
                       "description": "操作类型（默认 search）"},
            "query": {"type": "string", "description": "search 用：查询词/自然语言"},
            "id": {"type": "string", "description": "read/forget 用：记忆 id（可用 key 代替）"},
            "key": {"type": "string", "description": "write/read/forget 用：稳定键名（如 pref-drink）"},
            "content": {"type": "string", "description": "write 用：记忆内容"},
            "kind": {"type": "string", "description": "write/list/search 用：note/preference/fact/task/decision 等"},
            "tags": {"type": "array", "items": {"type": "string"}, "description": "write 用：标签（可选）"},
            "importance": {"type": "string", "enum": ["low", "normal", "high", "critical"],
                           "description": "write 用：重要度（可选，默认 normal）"},
            "pinned": {"type": "boolean", "description": "write 用：固定保留（可选）"},
            "limit": {"type": "integer", "description": "返回条数（可选）"},
            "session_id": {"type": "string", "description": "working_*/recovery_status 用（可选，默认当前会话）"},
            "goal": {"type": "string", "description": "working_set 用：当前目标"},
            "state": {"type": "object", "description": "working_set 用：状态对象（如 next_steps/last_user）"},
            "merge": {"type": "boolean", "description": "working_set 是否合并旧状态（默认 true）"},
            "hard": {"type": "boolean", "description": "forget 是否物理删除（默认 false=软遗忘）"},
        }, "required": ["action"]},
    },
    {
        "name": "workspace",
        "description": ("电脑本地当前 agent 的独立工作区（按 workspace_id/agent_id 分区，通常位于 .agent/workspaces/<workspace_id>/agents/<agent_id>/workspace/；不能访问其他电脑目录、其他 agent 工作区、仓库或源码）。"
                        "action=info 查看；list path? 列目录；read path offset? max_chars? 读文本；"
                        "write path content 覆盖写文本（≤256KB）；append path content 追加；"
                        "search query path? 搜索文本；mkdir path 建目录；"
                        "export path 把工作区内文件（图片/音频/CSV 等）导出到手机可访问附件目录并返回 name/path。"
                        "路径必须是工作区内相对路径。"),
        "inputSchema": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["info", "list", "read", "write", "append", "search", "mkdir", "export"]},
            "path": {"type": "string", "description": "工作区内相对路径（如 notes/todo.md；list/info 可省略）"},
            "content": {"type": "string", "description": "write/append 的文本内容"},
            "query": {"type": "string", "description": "search 关键词"},
            "offset": {"type": "integer", "description": "read 起始字符（可选）"},
            "max_chars": {"type": "integer", "description": "read 最多字符（默认 12000，上限 30000）"},
            "limit": {"type": "integer", "description": "list/search 返回条数（可选）"},
        }, "required": ["action"]},
    },
    {
        "name": "niji_proactive",
        "description": ("让手机端 Niji 主动找用户：写入手机 App 对话并在亮屏未锁时自动弹出交互模式角色、"
                        "显示语音气泡并 TTS 朗读。用户说「主动找我/提醒我/来 App 里叫我/弹出来和我说话」时使用。"),
        "inputSchema": {"type": "object", "properties": {
            "text": {"type": "string", "description": "要对用户说的话（简短自然，适合朗读，不含 markdown）"},
            "source": {"type": "string", "enum": ["proactive", "agent"],
                       "description": "消息来源（可选，默认 proactive；两者都会触发交互角色）"},
        }, "required": ["text"]},
    },
    {
        "name": "read_image",
        "description": "读取用户上传/收藏的图片（仅 .agent/data/media/attachments|sketches|recordings、knowledge/inbox/raw 下；PNG/JPG/WebP/GIF），返回可直接查看的图片内容。不要用它读取 skill/代码/知识库图片。",
        "inputSchema": {"type": "object", "properties": {
            "path": {"type": "string", "description": "图片路径（相对仓库根或绝对路径，限仓库内）"},
        }, "required": ["path"]},
    },
]


def _safe_path(raw: str) -> Path | None:
    """解析到仓库内文件；拒绝敏感路径（secrets、key、.git、backups）。"""
    if not raw:
        return None
    p = Path(raw)
    if not p.is_absolute():
        p = REPO / p
    try:
        p = p.resolve()
    except Exception:
        return None
    root = REPO.resolve()
    if p != root and root not in p.parents:
        return None
    parts = set(p.parts)
    rel_parts = p.relative_to(root).parts if p != root else ()
    deny_names = {"secrets", "backups", "pocketmcp.key", "niji_bridge_token", ".env"}
    if ".git" in parts or any(x in deny_names for x in rel_parts):
        return None
    if p.name == "pocketmcp.key" or p.name.startswith(".env"):
        return None
    return p


def _is_user_content(p: Path) -> bool:
    try:
        target = p.resolve()
        root = REPO.resolve()
        if target == root or root not in target.parents:
            return False
        for r in USER_CONTENT_ROOTS:
            rr = r.resolve()
            if target == rr or rr in target.parents:
                return True
        return False
    except Exception:
        return False


_INTERNAL_READ_ERR = (
    "读取被拒绝：read_file/read_image 只允许读取用户上传的附件/草图/收藏原文"
    "（.agent/data/media/attachments|sketches|recordings、knowledge/inbox/raw）；"
    "不允许读取 skill、代码、知识库或配置。手机操作子 skill 请用 mcp__localfiles__phone_skill(action=search/show) 加载。"
)


def call_tool(name: str, args: dict) -> dict:
    if name == "read_file":
        p = _safe_path(str(args.get("path") or ""))
        if p is None or not p.exists() or not p.is_file():
            return {"content": [{"type": "text", "text": "文件不存在或路径不允许访问"}], "isError": True}
        if not _is_user_content(p):
            return {"content": [{"type": "text", "text": _INTERNAL_READ_ERR}], "isError": True}
        try:
            size = p.stat().st_size
            data = p.read_bytes()
            if b"\x00" in data[:4096]:
                return {"content": [{"type": "text",
                                     "text": f"这是二进制文件（{p.name}, {size} bytes），请改用 read_image 读取图片或说明文件类型。"}],
                        "isError": True}
            text = data.decode("utf-8", errors="replace")
            offset = max(0, int(args.get("offset") or 0))
            max_chars = int(args.get("max_chars") or 12000)
            max_chars = max(1, min(max_chars, 30000))
            chunk = text[offset: offset + max_chars]
            header = f"文件：{p.relative_to(REPO) if str(p).startswith(str(REPO)) else p.name} ({size} bytes)\n"
            if offset or len(text) > len(chunk):
                header += f"（字符 {offset}..{offset+len(chunk)}，共 {len(text)} 字符）\n"
            return {"content": [{"type": "text", "text": header + "-----\n" + chunk}], "isError": False}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"读取失败：{e}"}], "isError": True}

    if name == "voice_clone_setup":
        p = _safe_path(str(args.get("path") or ""))
        if p is None or not p.exists() or not p.is_file():
            return {"content": [{"type": "text", "text": "录音文件不存在或路径不允许访问"}], "isError": True}
        if not _is_user_content(p):
            return {"content": [{"type": "text", "text": "读取被拒绝：voice_clone_setup 只允许用户上传的录音文件（.agent/data/media/attachments 等）"}], "isError": True}
        text = str(args.get("text") or "").strip()
        if not text:
            return {"content": [{"type": "text", "text": "缺少逐字文稿 text"}], "isError": True}
        script = REPO / "skills/software/voice-clone/scripts/voice_clone.py"
        if not script.exists():
            return {"content": [{"type": "text", "text": "voice-clone skill 未安装"}], "isError": True}
        import subprocess
        denoise = str(args.get("denoise") or "auto").strip().lower()
        if denoise not in ("auto", "on", "off"):
            return {"content": [{"type": "text", "text": f"denoise 参数只能是 auto/on/off，收到：{denoise}"}], "isError": True}
        if args.get("no_denoise"):
            denoise = "off"
        sep = str(args.get("separate_vocals") or "auto").strip().lower()
        if sep not in ("auto", "always", "never"):
            return {"content": [{"type": "text", "text": f"separate_vocals 参数只能是 auto/always/never，收到：{sep}"}], "isError": True}
        cmd = [sys.executable, str(script), "setup", "--input", str(p), "--text", text,
               "--denoise", denoise, "--separate-vocals", sep]
        if args.get("name"):
            cmd += ["--name", str(args.get("name"))]
        if args.get("auto"):
            cmd.append("--auto")
        if args.get("no_play"):
            cmd.append("--no-play")
        if args.get("no_normalize"):
            cmd.append("--no-normalize")
        if args.get("no_clean"):
            cmd.append("--no-clean")
        try:
            cp = subprocess.run(cmd, capture_output=True, text=True, timeout=420)
            out = (cp.stdout or "").strip().splitlines()
            payload = out[-1] if out else ""
            if not payload:
                payload = json.dumps({"ok": False, "error": (cp.stderr or "voice-clone 无输出")[-400:]}, ensure_ascii=False)
            return {"content": [{"type": "text", "text": payload}], "isError": cp.returncode != 0}
        except subprocess.TimeoutExpired:
            return {"content": [{"type": "text", "text": "voice-clone 超时（420s）"}], "isError": True}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"voice-clone 执行失败：{e}"}], "isError": True}

    if name == "voice_clone_list":
        script = REPO / "skills/software/voice-clone/scripts/voice_clone.py"
        if not script.exists():
            return {"content": [{"type": "text", "text": "voice-clone skill 未安装"}], "isError": True}
        import subprocess
        try:
            cp = subprocess.run([sys.executable, str(script), "list"], capture_output=True, text=True, timeout=30)
            return {"content": [{"type": "text", "text": (cp.stdout or cp.stderr).strip()[-4000:]}], "isError": cp.returncode != 0}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"voice_clone_list 失败：{e}"}], "isError": True}

    if name == "voice_clone_use":
        script = REPO / "skills/software/voice-clone/scripts/voice_clone.py"
        if not script.exists():
            return {"content": [{"type": "text", "text": "voice-clone skill 未安装"}], "isError": True}
        voice = str(args.get("name") or "").strip()
        if not voice:
            return {"content": [{"type": "text", "text": "缺少声线名 name"}], "isError": True}
        import subprocess
        try:
            cp = subprocess.run(
                [sys.executable, str(script), "use", "--name", voice, "--skip-preview"],
                capture_output=True, text=True, timeout=220,
            )
            out = (cp.stdout or "").strip().splitlines()
            payload = out[-1] if out else json.dumps({"ok": False, "error": (cp.stderr or "")[-300:]}, ensure_ascii=False)
            return {"content": [{"type": "text", "text": payload}], "isError": cp.returncode != 0}
        except subprocess.TimeoutExpired:
            return {"content": [{"type": "text", "text": "voice_clone_use 超时"}], "isError": True}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"voice_clone_use 失败：{e}"}], "isError": True}

    if name == "voice_clone_rename":
        old_name = str(args.get("old_name") or "").strip()
        new_name = str(args.get("new_name") or "").strip()
        if not old_name or not new_name:
            return {"content": [{"type": "text", "text": "缺少 old_name 或 new_name"}], "isError": True}
        script = REPO / "skills/software/voice-clone/scripts/voice_clone.py"
        if not script.exists():
            return {"content": [{"type": "text", "text": "voice-clone skill 未安装"}], "isError": True}
        import subprocess
        try:
            cp = subprocess.run([sys.executable, str(script), "rename", "--old", old_name, "--new", new_name],
                                capture_output=True, text=True, timeout=30)
            out = (cp.stdout or "").strip().splitlines()
            payload = out[-1] if out else json.dumps({"ok": False, "error": (cp.stderr or "")[-300:]}, ensure_ascii=False)
            return {"content": [{"type": "text", "text": payload}], "isError": cp.returncode != 0}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"voice_clone_rename 失败：{e}"}], "isError": True}

    if name == "voice_clone_delete":
        voice = str(args.get("name") or "").strip()
        if not voice:
            return {"content": [{"type": "text", "text": "缺少声线名 name"}], "isError": True}
        script = REPO / "skills/software/voice-clone/scripts/voice_clone.py"
        if not script.exists():
            return {"content": [{"type": "text", "text": "voice-clone skill 未安装"}], "isError": True}
        import subprocess
        cmd = [sys.executable, str(script), "delete", "--name", voice]
        if args.get("fallback_to"):
            cmd += ["--fallback-to", str(args.get("fallback_to"))]
        try:
            cp = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            out = (cp.stdout or "").strip().splitlines()
            payload = out[-1] if out else json.dumps({"ok": False, "error": (cp.stderr or "")[-300:]}, ensure_ascii=False)
            return {"content": [{"type": "text", "text": payload}], "isError": cp.returncode != 0}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"voice_clone_delete 失败：{e}"}], "isError": True}

    if name == "notify_queue":
        script = REPO / "skills/hardware/phone-use/scripts/notify_queue/cli.py"
        if not script.exists():
            return {"content": [{"type": "text", "text": "notify-queue 模块未安装"}], "isError": True}
        action = str(args.get("action") or "status").strip().lower()
        cmd = [sys.executable, str(script)]

        def _id() -> int:
            if args.get("id") in (None, ""):
                raise ValueError("缺少 id")
            return int(args["id"])

        try:
            if action in ("status", "channels", "pause", "resume", "poll", "once"):
                cmd.append(action)
            elif action == "rules":
                cmd.append("rules")
                if args.get("app"):
                    cmd += ["--app", str(args["app"])]
            elif action == "channel_add":
                cmd.append("channel-add")
                if args.get("app"):
                    cmd += ["--app", str(args["app"])]
                if args.get("package_name"):
                    cmd += ["--package", str(args["package_name"])]
                if args.get("label"):
                    cmd += ["--label", str(args["label"])]
                if args.get("auto_reply") is True:
                    cmd.append("--auto-reply")
            elif action in ("channel_set", "channel_enable", "channel_disable"):
                cmd.append("channel-set")
                if args.get("app"):
                    cmd += ["--app", str(args["app"])]
                if args.get("package_name"):
                    cmd += ["--package", str(args["package_name"])]
                if action == "channel_enable":
                    cmd += ["--enabled", "1"]
                elif action == "channel_disable":
                    cmd += ["--enabled", "0"]
                elif args.get("enabled") is not None:
                    cmd += ["--enabled", "1" if args.get("enabled") is True else "0"]
                if args.get("auto_reply") is not None:
                    cmd += ["--auto-reply", "1" if args.get("auto_reply") is True else "0"]
                if args.get("label") is not None:
                    cmd += ["--label", str(args["label"])]
            elif action == "pool":
                cmd.append("pool")
                if args.get("state"):
                    cmd += ["--state", str(args["state"])]
                if args.get("query"):
                    cmd += ["--query", str(args["query"])]
                if args.get("limit"):
                    cmd += ["--limit", str(int(args["limit"]))]
            elif action == "tasks":
                cmd.append("tasks")
                if args.get("status"):
                    cmd += ["--status", str(args["status"])]
                if args.get("limit"):
                    cmd += ["--limit", str(int(args["limit"]))]
            elif action in ("task", "why"):
                cmd += [action, str(_id())]
            elif action in ("skip", "approve", "defer", "requeue"):
                cmd += [action, str(_id())]
                if action in ("skip", "defer") and args.get("reason"):
                    cmd += ["--reason", str(args["reason"])]
            elif action == "rule_add":
                kind = str(args.get("kind") or "").strip()
                if not kind:
                    return {"content": [{"type": "text", "text": "缺少 kind"}], "isError": True}
                cmd += ["rule-add", "--kind", kind, "--target", str(args.get("target") or "")]
                if args.get("weight") is not None:
                    cmd += ["--weight", str(args["weight"])]
                if args.get("note"):
                    cmd += ["--note", str(args["note"])]
                if args.get("app"):
                    cmd += ["--app", str(args["app"])]
            elif action == "rule_remove":
                cmd += ["rule-remove", "--id", str(_id())]
            elif action == "threads":
                cmd.append("threads")
                if args.get("limit"):
                    cmd += ["--limit", str(int(args["limit"]))]
            elif action == "thread":
                tid = str(args.get("thread_id") or args.get("id") or "").strip()
                if not tid:
                    return {"content": [{"type": "text", "text": "缺少 thread_id"}], "isError": True}
                cmd += ["thread", tid]
                if args.get("limit"):
                    cmd += ["--limit", str(int(args["limit"]))]
            elif action == "config_list":
                cmd += ["config", "list"]
            elif action == "config_get":
                key = str(args.get("key") or "").strip()
                if not key:
                    return {"content": [{"type": "text", "text": "缺少 key"}], "isError": True}
                cmd += ["config", "get", key]
            elif action == "config_set":
                key = str(args.get("key") or "").strip()
                if not key or args.get("value") is None:
                    return {"content": [{"type": "text", "text": "缺少 key 或 value"}], "isError": True}
                cmd += ["config", "set", key, str(args["value"])]
            elif action == "session_reset":
                cmd += ["session-reset", "--kind", str(args.get("kind") or "all").strip().lower()]
            else:
                return {"content": [{"type": "text", "text": f"notify_queue 不支持 action={action}"}], "isError": True}
        except (TypeError, ValueError) as e:
            return {"content": [{"type": "text", "text": f"notify_queue 参数错误：{e}"}], "isError": True}
        import subprocess
        try:
            cp = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
            out = (cp.stdout or "").strip().splitlines()
            payload = out[-1] if out else json.dumps(
                {"ok": False, "error": (cp.stderr or "notify_queue 无输出")[-400:]}, ensure_ascii=False)
            return {"content": [{"type": "text", "text": payload}], "isError": cp.returncode != 0}
        except subprocess.TimeoutExpired:
            return {"content": [{"type": "text", "text": "notify_queue 超时"}], "isError": True}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"notify_queue 失败：{e}"}], "isError": True}

    if name == "phone_skill":
        scripts_dir = REPO / "skills/hardware/phone-use/scripts"
        script = scripts_dir / "skill_index.py"
        kb_script = scripts_dir / "phone_kb.py"
        if not script.exists() or not kb_script.exists():
            return {"content": [{"type": "text", "text": "phone-use 子 skill / 知识库脚本不存在"}], "isError": True}
        import subprocess

        def _run_py(cmd: list[str], timeout: int = 20) -> tuple[int, str]:
            try:
                cp = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
                lines = (cp.stdout or "").strip().splitlines()
                text = lines[-1] if lines else json.dumps(
                    {"ok": False, "error": (cp.stderr or "脚本无输出")[-300:]}, ensure_ascii=False)
                return cp.returncode, text
            except Exception as e:  # noqa: BLE001
                return 1, json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}, ensure_ascii=False)

        action = str(args.get("action") or "index").strip().lower()
        if action in ("index", "search", "show"):
            cmd = [sys.executable, str(script), action]
            if action == "search":
                query = str(args.get("query") or "").strip()
                if not query:
                    return {"content": [{"type": "text", "text": "phone_skill search 需要 query"}], "isError": True}
                cmd.append(query)
                if args.get("top"):
                    cmd += ["--top", str(int(args["top"]))]
            elif action == "show":
                nm = str(args.get("name") or "").strip()
                if not nm:
                    return {"content": [{"type": "text", "text": "phone_skill show 需要 name"}], "isError": True}
                cmd.append(nm)
            rc, text = _run_py(cmd, timeout=20)
            if action == "show" and rc == 0:
                try:
                    payload = json.loads(text)
                    q = " ".join(str(x) for x in (args.get("subskill"), args.get("query")) if x)
                    kcmd = [sys.executable, str(kb_script), "query", q, "--subskill",
                            str(args.get("name") or ""), "--limit", "8"]
                    krc, ktext = _run_py(kcmd, timeout=15)
                    if krc == 0:
                        payload["knowledge"] = (json.loads(ktext) or {}).get("items") or []
                    else:
                        payload["knowledge"] = []
                    payload["knowledge_note"] = "L0 经验摘要（stable 优先；candidate 未验证）；用 knowledge_show 看 L1"
                    text = json.dumps(payload, ensure_ascii=False)
                except Exception:
                    pass
            return {"content": [{"type": "text", "text": text}], "isError": rc != 0}

        if action == "knowledge_query":
            cmd = [sys.executable, str(kb_script), "query", str(args.get("query") or "")]
            if args.get("subskill"):
                cmd += ["--subskill", str(args["subskill"])]
            cmd += ["--limit", str(int(args.get("limit") or 8))]
            rc, text = _run_py(cmd)
            return {"content": [{"type": "text", "text": text}], "isError": rc != 0}

        if action == "knowledge_show":
            eid = str(args.get("id") or "").strip()
            if not eid:
                return {"content": [{"type": "text", "text": "knowledge_show 需要 id"}], "isError": True}
            kcmd = [sys.executable, str(kb_script), "show", eid]
            if args.get("subskill"):
                kcmd += ["--subskill", str(args["subskill"])]
            rc, text = _run_py(kcmd)
            return {"content": [{"type": "text", "text": text}], "isError": rc != 0}

        if action == "knowledge_add":
            sub = str(args.get("subskill") or "").strip()
            problem = str(args.get("problem") or "").strip()
            solution = str(args.get("solution") or "").strip()
            if not sub or not problem or not solution:
                return {"content": [{"type": "text", "text": "knowledge_add 需要 subskill/problem/solution"}], "isError": True}
            cmd = [sys.executable, str(kb_script), "add", "--subskill", sub,
                   "--problem", problem, "--solution", solution]
            detail = str(args.get("detail") or "").strip()
            if args.get("note"):
                extra = str(args.get("note")).strip()
                detail = (detail + "\n" + extra).strip() if detail else extra
            if detail:
                cmd += ["--detail", detail]
            if args.get("conditions"):
                cmd += ["--conditions", json.dumps(args["conditions"], ensure_ascii=False)]
            tags = args.get("tags")
            if isinstance(tags, list):
                tags = ",".join(str(x) for x in tags if str(x).strip())
            if tags:
                cmd += ["--tags", str(tags)]
            rc, text = _run_py(cmd)
            return {"content": [{"type": "text", "text": text}], "isError": rc != 0}

        if action == "knowledge_verify":
            eid = str(args.get("id") or "").strip()
            if not eid:
                return {"content": [{"type": "text", "text": "knowledge_verify 需要 id"}], "isError": True}
            cmd = [sys.executable, str(kb_script), "verify", eid]
            if args.get("subskill"):
                cmd += ["--subskill", str(args["subskill"])]
            if args.get("success") is False:
                cmd.append("--fail")
            if args.get("note"):
                cmd += ["--note", str(args["note"])]
            rc, text = _run_py(cmd)
            return {"content": [{"type": "text", "text": text}], "isError": rc != 0}

        if action == "draft_skill":
            nm = str(args.get("name") or "").strip()
            desc = str(args.get("description") or "").strip()
            if not nm or not desc:
                return {"content": [{"type": "text", "text": "draft_skill 需要 name/description"}], "isError": True}
            cmd = [sys.executable, str(kb_script), "draft-skill", "--name", nm, "--description", desc]
            steps = args.get("steps")
            if steps is not None:
                cmd += ["--steps", json.dumps(steps, ensure_ascii=False) if isinstance(steps, list) else str(steps)]
            pitfalls = args.get("pitfalls")
            if pitfalls is not None:
                cmd += ["--pitfalls", json.dumps(pitfalls, ensure_ascii=False) if isinstance(pitfalls, list) else str(pitfalls)]
            apps = args.get("apps")
            if isinstance(apps, list):
                apps = ",".join(str(x) for x in apps if str(x).strip())
            if apps:
                cmd += ["--apps", str(apps)]
            rc, text = _run_py(cmd)
            return {"content": [{"type": "text", "text": text}], "isError": rc != 0}

        if action == "approval_get":
            cmd = [sys.executable, str(kb_script), "approval-get"]
            if args.get("subskill"):
                cmd += ["--subskill", str(args["subskill"])]
            rc, text = _run_py(cmd)
            return {"content": [{"type": "text", "text": text}], "isError": rc != 0}

        if action == "approval_set":
            if args.get("confirm") is not True:
                return {"content": [{"type": "text", "text": "approval_set 需要用户明确确认：confirm=true"}], "isError": True}
            mode = str(args.get("mode") or "").strip().lower()
            if mode not in ("off", "ask", "auto_check", "auto"):
                return {"content": [{"type": "text", "text": "approval_set mode 必须是 off/ask/auto_check/auto"}], "isError": True}
            sub = str(args.get("subskill") or "phone-use").strip() or "phone-use"
            approved_by = str(args.get("approved_by") or "user").strip() or "user"
            field = str(args.get("field") or "approval").strip().lower()
            if field not in ("approval", "new_subskill"):
                return {"content": [{"type": "text", "text": "approval_set field 必须是 approval 或 new_subskill"}], "isError": True}
            rc, text = _run_py([sys.executable, str(kb_script), "approval-set",
                                "--subskill", sub, "--mode", mode, "--approved-by", approved_by,
                                "--field", field])
            return {"content": [{"type": "text", "text": text}], "isError": rc != 0}

        if action == "learning_events":
            cmd = [sys.executable, str(kb_script), "events", "--limit", str(int(args.get("limit") or 20))]
            rc, text = _run_py(cmd)
            return {"content": [{"type": "text", "text": text}], "isError": rc != 0}

        return {"content": [{"type": "text", "text": f"phone_skill 不支持 action={action}"}], "isError": True}

    if name == "niji_proactive":
        text = str(args.get("text") or "").strip()
        if not text:
            return {"content": [{"type": "text", "text": "缺少 text"}], "isError": True}
        script = REPO / "skills/hardware/phone-use/scripts/notify_queue/cli.py"
        source = str(args.get("source") or "proactive").strip().lower()
        if source not in ("proactive", "agent"):
            return {"content": [{"type": "text", "text": "source 只能是 proactive 或 agent"}], "isError": True}
        import subprocess
        try:
            cp = subprocess.run([sys.executable, str(script), "proactive", "--text", text, "--source", source],
                                capture_output=True, text=True, timeout=30)
            out = (cp.stdout or "").strip().splitlines()
            payload = out[-1] if out else json.dumps(
                {"ok": False, "error": (cp.stderr or "proactive 无输出")[-300:]}, ensure_ascii=False)
            return {"content": [{"type": "text", "text": payload}], "isError": cp.returncode != 0}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"niji_proactive 失败：{e}"}], "isError": True}

    if name == "memory":
        return _call_memory(args)

    if name == "workspace":
        result = _call_workspace(args)
        try:
            payload = json.loads(result["content"][0]["text"])
            if isinstance(payload, dict) and "root" not in payload:
                payload["root"] = _workspace_display()
            result["content"][0]["text"] = json.dumps(payload, ensure_ascii=False)
        except Exception:
            pass
        return result

    if name == "read_image":
        p = _safe_path(str(args.get("path") or ""))
        if p is None or not p.exists() or not p.is_file():
            return {"content": [{"type": "text", "text": "图片不存在或路径不允许访问"}], "isError": True}
        if not _is_user_content(p):
            return {"content": [{"type": "text", "text": _INTERNAL_READ_ERR}], "isError": True}
        if p.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}:
            return {"content": [{"type": "text", "text": f"不是支持的图片格式：{p.name}"}], "isError": True}
        try:
            from PIL import Image

            im = Image.open(p)
            w, h = im.size
            max_dim = max(w, h)
            if max_dim > 1568:
                scale = 1568.0 / max_dim
                im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))))
            if im.mode in ("RGBA", "LA", "P"):
                bg = Image.new("RGB", im.size, (255, 255, 255))
                rgba = im.convert("RGBA")
                bg.paste(rgba, mask=rgba.split()[-1])
                im = bg
            else:
                im = im.convert("RGB")
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=85)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            meta = f"图片：{p.name}（原图 {w}x{h}, {p.stat().st_size} bytes）"
            return {
                "content": [
                    {"type": "text", "text": meta},
                    {"type": "image", "data": b64, "mimeType": "image/jpeg"},
                ],
                "isError": False,
            }
        except Exception as e:
            return {"content": [{"type": "text", "text": f"图片读取失败：{e}"}], "isError": True}

    return {"content": [{"type": "text", "text": f"unknown tool: {name}"}], "isError": True}


def reply(message: dict) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(message: dict) -> bool:
    method = message.get("method")
    request_id = message.get("id")
    is_notification = request_id is None
    if method == "initialize":
        params = message.get("params") or {}
        reply({"jsonrpc": "2.0", "id": request_id, "result": {
            "protocolVersion": params.get("protocolVersion") or PROTOCOL,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "local-files", "version": "0.1.0"},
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
        try:
            result = call_tool(str(params.get("name") or ""), params.get("arguments") or {})
        except Exception as e:
            result = {"content": [{"type": "text", "text": f"local-files error: {e}"}], "isError": True}
        reply({"jsonrpc": "2.0", "id": request_id, "result": result})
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
