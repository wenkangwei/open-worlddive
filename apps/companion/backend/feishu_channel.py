#!/usr/bin/env python3
"""飞书消息通道：飞书 ↔ Niji agent 双向桥（proactive P0，2026-12-16）。

独立进程（bridge 保持纯标准库；lark-oapi SDK 仅此进程引入），watchdog 看护。
- 长连接（WS）收 im.message.receive_v1，无需公网回调地址（NAT/WSL 友好）
- 每个飞书会话一个 claude 会话（多轮上下文连续），人格与手机气泡一致
- 回复走 im v1 reply（线程式）；message_id 去重防事件重推

控制台前置（一次性，open.feishu.cn → 应用）：
  1) 应用能力 → 添加「机器人」
  2) 事件与回调 → 订阅方式 → 「使用长连接接收事件」
  3) 事件订阅 → 添加「接收消息 im.message.receive_v1」
  4) 版本管理与发布 → 发布新版本
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "skills/platform/remote-ops/scripts"))
# 在导入 lark/requests 之前统一运行环境：注入 settings 的 ANTHROPIC_*（cron 拉起时没有），
# 清掉嵌套 Claude 标记，代理固定指向本地中继（避免继承过期代理）
from proxy_env import ensure_runtime_env
ensure_runtime_env(REPO)
try:
    import system_repair
except Exception:  # noqa: BLE001
    system_repair = None
try:
    import repo_ops
except Exception:  # noqa: BLE001
    repo_ops = None

import lark_oapi as lark
from lark_oapi.api.im.v1 import (
    CreateFileRequest,
    CreateFileRequestBody,
    CreateImageRequest,
    CreateImageRequestBody,
    CreateMessageRequest,
    CreateMessageRequestBody,
    PatchMessageRequest,
    PatchMessageRequestBody,
    ReplyMessageRequest,
    ReplyMessageRequestBody,
)
from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTriggerResponse

from claude_code_backend import ClaudeCodeBackend
import agent_core

SECRETS = REPO / ".agent/secrets/feishu.json"
_cfg = json.loads(SECRETS.read_text())
APP_ID, APP_SECRET = _cfg["app_id"], _cfg["app_secret"]

BACKEND = os.environ.get("NIJI_AGENT_BACKEND", "persistent")
backend = ClaudeCodeBackend(REPO, cwd=REPO)  # legacy -p 路径（降级用）
_lark_client = (
    lark.Client.builder().app_id(APP_ID).app_secret(APP_SECRET).build()
)
_handled: set[str] = set()
_dedup_lock = threading.Lock()
_chat_sessions: dict[str, str] = {}  # chat_id → bridge session id
_chat_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def log(msg: str) -> None:
    print(f"[feishu-channel] {msg}", flush=True)


def reply_text(message_id: str, text: str) -> None:
    req = (
        ReplyMessageRequest.builder()
        .message_id(message_id)
        .request_body(
            ReplyMessageRequestBody.builder()
            .content(json.dumps({"text": text[:2800]}, ensure_ascii=False))
            .msg_type("text")
            .build()
        )
        .build()
    )
    resp = _lark_client.im.v1.message.reply(req)
    if not resp.success():
        log(f"reply failed: {resp.code} {resp.msg}")


def send_chat_text(chat_id: str, text: str) -> bool:
    """主动给某飞书会话发消息（remote-ops 任务回执 / 自愈告警队列）。"""
    if not chat_id or not text:
        return False
    try:
        req = (
            CreateMessageRequest.builder()
            .receive_id_type("chat_id")
            .request_body(
                CreateMessageRequestBody.builder()
                .receive_id(chat_id)
                .msg_type("text")
                .content(json.dumps({"text": text[:2800]}, ensure_ascii=False))
                .build()
            )
            .build()
        )
        resp = _lark_client.im.v1.message.create(req)
        if not resp.success():
            log(f"send_chat failed chat={chat_id[:12]} {resp.code} {resp.msg}")
            return False
        return True
    except Exception as e:  # noqa: BLE001
        log(f"send_chat error chat={chat_id[:12]}: {e!r}")
        return False


# ---- 回复附件（agent → 飞书图片/文件；与手机气泡同一约定） ----
# agent 用 localfiles workspace(action=export) 导出文件，并在回复中单独一行写
# 「（附件：显示名 → export返回path）」；本通道把附件上传飞书并发送为 image/file 消息。
ATTACH_DIR = REPO / ".agent/data/media/attachments"
REPLY_ATT_RE = re.compile(r"^（附件：(.+?) → (.+?)）$")
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico", ".tif", ".tiff"}
IMAGE_MAX_BYTES = 10 * 1024 * 1024   # 飞书 im/v1/images 上限
FILE_MAX_BYTES = 30 * 1024 * 1024    # 飞书 im/v1/files 上限
FILE_TYPE_MAP = {
    ".mp4": "mp4", ".opus": "opus", ".pdf": "pdf",
    ".doc": "doc", ".docx": "doc", ".xls": "xls", ".xlsx": "xls",
    ".ppt": "ppt", ".pptx": "ppt",
}


def _resolve_attachment(raw_path: str) -> tuple[Path, str] | None:
    """只允许读取 export 目录内文件，防路径穿越/任意本地文件外发。"""
    try:
        p = Path(str(raw_path).strip())
        if not p.is_absolute():
            p = REPO / p
        rp = p.resolve(strict=True)
        root = ATTACH_DIR.resolve()
        rp.relative_to(root)
    except (OSError, ValueError):
        return None
    if not rp.is_file():
        return None
    size = rp.stat().st_size
    if size <= 0 or size > FILE_MAX_BYTES:
        return None
    try:
        rel = rp.relative_to(REPO).as_posix()
    except ValueError:
        rel = rp.name
    return rp, rel


def extract_reply_attachments(text: str) -> tuple[str, list[dict], list[str]]:
    """拆出回复里的附件行，返回 (正文, 合法附件列表, 被拒绝的显示名)。"""
    kept: list[str] = []
    attachments: list[dict] = []
    rejected: list[str] = []
    for line in (text or "").splitlines():
        m = REPLY_ATT_RE.match(line.strip())
        if not m:
            kept.append(line)
            continue
        raw_name, raw_path = m.group(1), m.group(2)
        name = re.sub(r"[\r\n]+", " ", raw_name).strip()[:120] or Path(raw_path).name
        resolved = _resolve_attachment(raw_path)
        if resolved is None:
            rejected.append(name)
            continue
        path_obj, rel = resolved
        attachments.append({"name": name, "path": path_obj, "rel": rel})
    clean = "\n".join(kept).strip()
    clean = re.sub(r"\n{3,}", "\n\n", clean)
    return clean, attachments, rejected


def upload_image_key(path: Path) -> str:
    """上传图片到飞书 im/v1/images，返回 image_key（失败返回空串）。"""
    try:
        with path.open("rb") as fh:
            req = (
                CreateImageRequest.builder()
                .request_body(
                    CreateImageRequestBody.builder()
                    .image_type("message")
                    .image(fh)
                    .build()
                )
                .build()
            )
            resp = _lark_client.im.v1.image.create(req)
        if not resp.success():
            log(f"upload_image failed {path.name}: {resp.code} {resp.msg}")
            return ""
        data = getattr(resp, "data", None)
        return str(getattr(data, "image_key", "") or "") if data is not None else ""
    except Exception as e:  # noqa: BLE001
        log(f"upload_image error {path.name}: {e!r}")
        return ""


def upload_file_key(path: Path, name: str = "") -> str:
    """上传文件到飞书 im/v1/files，返回 file_key（失败返回空串）。"""
    ftype = FILE_TYPE_MAP.get(path.suffix.lower(), "stream")
    display_name = name if name and "." in name else path.name
    try:
        with path.open("rb") as fh:
            req = (
                CreateFileRequest.builder()
                .request_body(
                    CreateFileRequestBody.builder()
                    .file_type(ftype)
                    .file_name(display_name)
                    .file(fh)
                    .build()
                )
                .build()
            )
            resp = _lark_client.im.v1.file.create(req)
        if not resp.success():
            log(f"upload_file failed {path.name}: {resp.code} {resp.msg}")
            return ""
        data = getattr(resp, "data", None)
        return str(getattr(data, "file_key", "") or "") if data is not None else ""
    except Exception as e:  # noqa: BLE001
        log(f"upload_file error {path.name}: {e!r}")
        return ""


def send_chat_image(chat_id: str, image_key: str) -> bool:
    if not chat_id or not image_key:
        return False
    return _send_chat_msg(chat_id, "image", {"image_key": image_key})


def send_chat_file(chat_id: str, file_key: str) -> bool:
    if not chat_id or not file_key:
        return False
    return _send_chat_msg(chat_id, "file", {"file_key": file_key})


def _send_chat_msg(chat_id: str, msg_type: str, content: dict) -> bool:
    try:
        req = (
            CreateMessageRequest.builder()
            .receive_id_type("chat_id")
            .request_body(
                CreateMessageRequestBody.builder()
                .receive_id(chat_id)
                .msg_type(msg_type)
                .content(json.dumps(content, ensure_ascii=False))
                .build()
            )
            .build()
        )
        resp = _lark_client.im.v1.message.create(req)
        if not resp.success():
            log(f"send_chat {msg_type} failed chat={chat_id[:12]} {resp.code} {resp.msg}")
            return False
        return True
    except Exception as e:  # noqa: BLE001
        log(f"send_chat {msg_type} error chat={chat_id[:12]}: {e!r}")
        return False


def send_reply_attachments(chat_id: str, attachments: list[dict]) -> tuple[int, list[str]]:
    """逐个上传并发送；返回 (成功数, 失败显示名列表)。"""
    sent = 0
    failed: list[str] = []
    for att in attachments:
        path_obj: Path = att["path"]
        name = str(att.get("name") or path_obj.name)
        is_image = (
            path_obj.suffix.lower() in IMAGE_EXTS
            and path_obj.stat().st_size <= IMAGE_MAX_BYTES
        )
        if is_image:
            key = upload_image_key(path_obj)
            ok = bool(key) and send_chat_image(chat_id, key)
        else:
            key = upload_file_key(path_obj, name)
            ok = bool(key) and send_chat_file(chat_id, key)
        if ok:
            sent += 1
        else:
            failed.append(name)
    return sent, failed


def deliver_reply(message_id: str, chat_id: str, reply: str) -> None:
    """发送 agent 回复：附件先发 image/file 消息，剩余正文走 text reply。"""
    clean, attachments, rejected = extract_reply_attachments(reply)
    failed = list(rejected)
    if attachments:
        sent, att_failed = send_reply_attachments(chat_id, attachments)
        failed.extend(att_failed)
        log(f"reply attachments sent={sent} failed={failed}")
    fail_note = f"（附件发送失败：{'、'.join(failed)}）" if failed else ""
    if clean:
        reply_text(message_id, clean + ("\n" + fail_note if fail_note else ""))
    elif not attachments and not rejected:
        reply_text(message_id, "霓霓走神了…再问一遍？")
    elif fail_note:
        reply_text(message_id, fail_note)


def _send_chat_card_raw(chat_id: str, card: dict) -> tuple[bool, str]:
    """发交互卡片，返回 (是否成功, 飞书 message_id)。"""
    if not chat_id or not isinstance(card, dict):
        return False, ""
    try:
        req = (
            CreateMessageRequest.builder()
            .receive_id_type("chat_id")
            .request_body(
                CreateMessageRequestBody.builder()
                .receive_id(chat_id)
                .msg_type("interactive")
                .content(json.dumps(card, ensure_ascii=False))
                .build()
            )
            .build()
        )
        resp = _lark_client.im.v1.message.create(req)
        if not resp.success():
            log(f"send_card failed chat={chat_id[:12]} {resp.code} {resp.msg}")
            return False, ""
        data = getattr(resp, "data", None)
        mid = str(getattr(data, "message_id", "") or "") if data is not None else ""
        return True, mid
    except Exception as e:  # noqa: BLE001
        log(f"send_card error chat={chat_id[:12]}: {e!r}")
        return False, ""


def send_chat_card(chat_id: str, card: dict) -> bool:
    """给某个飞书会话发交互卡片（msg_type=interactive）。"""
    ok, _ = _send_chat_card_raw(chat_id, card)
    return ok


def update_chat_card(message_id: str, card: dict) -> bool:
    """原地更新已发送的交互卡片（结果/取消回执；按钮随卡片替换移除，防重放）。"""
    if not message_id or not isinstance(card, dict):
        return False
    try:
        req = (
            PatchMessageRequest.builder()
            .message_id(message_id)
            .request_body(
                PatchMessageRequestBody.builder()
                .content(json.dumps(card, ensure_ascii=False))
                .build()
            )
            .build()
        )
        resp = _lark_client.im.v1.message.patch(req)
        if not resp.success():
            log(f"update_card failed message={message_id[:12]}… {resp.code} {resp.msg}")
            return False
        return True
    except Exception as e:  # noqa: BLE001
        log(f"update_card error message={message_id[:12]}…: {e!r}")
        return False


OWNER_FILE = REPO / ".agent/data/runtime/feishu_owner.json"
OUTBOX_FILE = REPO / ".agent/data/runtime/feishu_outbox.jsonl"


def _owner_config() -> tuple[set[str], set[str]]:
    """读取 secrets/feishu.json 的 owner 配置（open_id / chat_id 白名单）。"""
    open_ids: set[str] = set()
    chat_ids: set[str] = set()
    try:
        cfg = json.loads(SECRETS.read_text(encoding="utf-8"))
    except Exception:
        cfg = _cfg
    for key in ("owner_open_ids", "allowed_open_ids"):
        v = cfg.get(key)
        if isinstance(v, list):
            open_ids.update(str(x).strip() for x in v if str(x).strip())
    for key in ("owner_open_id", "allowed_open_id"):
        v = cfg.get(key)
        if isinstance(v, str) and v.strip():
            open_ids.add(v.strip())
    for key in ("owner_chat_ids", "allowed_chat_ids"):
        v = cfg.get(key)
        if isinstance(v, list):
            chat_ids.update(str(x).strip() for x in v if str(x).strip())
    for key in ("owner_chat_id", "allowed_chat_id"):
        v = cfg.get(key)
        if isinstance(v, str) and v.strip():
            chat_ids.add(v.strip())
    return open_ids, chat_ids


def _callback_security() -> tuple[str, str]:
    """读取卡片回调校验凭据：verification_token / encrypt_key（secrets 或环境变量）。"""
    try:
        cfg = json.loads(SECRETS.read_text(encoding="utf-8"))
    except Exception:
        cfg = _cfg
    vt = (
        cfg.get("verification_token")
        or cfg.get("event_verification_token")
        or cfg.get("card_verification_token")
        or os.environ.get("FEISHU_VERIFICATION_TOKEN")
        or ""
    )
    ek = (
        cfg.get("encrypt_key")
        or cfg.get("event_encrypt_key")
        or os.environ.get("FEISHU_ENCRYPT_KEY")
        or ""
    )
    return str(vt).strip(), str(ek).strip()


def _runtime_owner() -> dict:
    try:
        return json.loads(OWNER_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def resolve_owner(open_id: str, chat_id: str, chat_type: str) -> tuple[bool, bool]:
    """返回 (是否 owner, 是否已有 owner 配置/绑定)。无配置时仅 p2p 首聊自动绑定为 owner。"""
    open_ids, chat_ids = _owner_config()
    if open_ids or chat_ids:
        ok = (not open_ids or open_id in open_ids) and (not chat_ids or chat_id in chat_ids)
        return ok, True
    rt = _runtime_owner()
    if rt.get("open_id"):
        ok = open_id == rt.get("open_id") and (not rt.get("chat_id") or chat_id == rt.get("chat_id"))
        return ok, True
    if chat_type == "p2p" and open_id:
        try:
            OWNER_FILE.parent.mkdir(parents=True, exist_ok=True)
            OWNER_FILE.write_text(json.dumps({
                "open_id": open_id,
                "chat_id": chat_id,
                "bound_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "note": "auto-bound from first p2p message; override in .agent/secrets/feishu.json owner_open_id",
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        log(f"owner auto-bound p2p open_id={open_id} chat={chat_id[:12]}…")
        return True, True
    return False, False


def is_owner_strict(open_id: str, chat_id: str) -> bool:
    """卡片回调等场景的 owner 校验：只认已有配置/已绑定 owner，不做自动绑定。"""
    open_ids, chat_ids = _owner_config()
    if open_ids or chat_ids:
        if not open_id:
            return False
        if open_ids and open_id not in open_ids:
            return False
        if chat_ids and chat_id not in chat_ids:
            return False
        return True
    rt = _runtime_owner()
    if not rt.get("open_id") or open_id != rt.get("open_id"):
        return False
    rt_chat = str(rt.get("chat_id") or "")
    if rt_chat and chat_id and chat_id != rt_chat:
        return False
    return True


def outbox_loop() -> None:
    """轮询 feishu outbox（remote-ops 交互卡片/后台任务回执），发到对应 chat_id。"""
    while True:
        try:
            if OUTBOX_FILE.exists():
                lines: list[str] = []
                with OUTBOX_FILE.open("r+", encoding="utf-8") as fh:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                    raw = fh.read()
                    fh.seek(0)
                    fh.truncate()
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                lines = [ln for ln in raw.splitlines() if ln.strip()]
                for line in lines:
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue
                    cid = str(item.get("chat_id") or "").strip()
                    card = item.get("card")
                    txt = str(item.get("text") or "")
                    upd_mid = str(item.get("update_message_id") or "").strip()
                    token = str(item.get("token") or "").strip()
                    if not cid and not upd_mid:
                        continue
                    ok = False
                    if upd_mid and isinstance(card, dict):
                        ok = update_chat_card(upd_mid, card)
                    elif isinstance(card, dict) and cid:
                        ok, mid = _send_chat_card_raw(cid, card)
                        if ok and token and mid and repo_ops is not None:
                            repo_ops.record_card_message(token, mid)
                    # 更新失败/普通卡片被退回时用文字兜底；send_text=True 时同时发文字回执
                    if txt and cid and (item.get("send_text") or not ok):
                        text_ok = send_chat_text(cid, txt)
                        if not ok:
                            ok = text_ok
                    if not ok:
                        with OUTBOX_FILE.open("a", encoding="utf-8") as fh:
                            fh.write(line + "\n")
        except Exception as e:  # noqa: BLE001
            log(f"outbox loop error: {e!r}")
        time.sleep(2.0)


def get_chat_session(chat_id: str) -> str:
    with _locks_guard:
        sid = _chat_sessions.get(chat_id)
        if sid:
            return sid
    session = backend.create_session("feishu")
    with _locks_guard:
        _chat_sessions[chat_id] = session.id
    return session.id


def chat_lock(chat_id: str) -> threading.Lock:
    with _locks_guard:
        return _chat_locks.setdefault(chat_id, threading.Lock())


def _legacy_turn(chat_id: str, text: str) -> str:
    """-p 兜底：persistent 挂了自动降级（claude -p --resume 会话）。"""
    sid = get_chat_session(chat_id)
    async def collect() -> str:
        parts: list[str] = []
        async for ev in backend.chat_stream(sid, text, None):
            if ev.type == "delta":
                parts.append(str(ev.data.get("text") or ""))
        return "".join(parts)
    try:
        return asyncio.run(collect()).strip()
    except Exception as e:
        log(f"legacy turn failed: {e!r}")
        return ""


def run_turn(
    message_id: str, chat_id: str, text: str, ops_enabled: bool = False, open_id: str = ""
) -> None:
    """同会话串行执行一个回合：persistent 优先（SDK 常驻），失败降级 -p。"""
    with chat_lock(chat_id):
        reply = ""
        if BACKEND == "persistent":
            try:
                reply = agent_core.ask(
                    f"feishu-{chat_id}",
                    text,
                    timeout_s=120,
                    ops_enabled=ops_enabled,
                    ops_chat_id=chat_id,
                    ops_open_id=open_id,
                ).strip()
            except Exception as e:
                log(f"persistent turn failed → legacy: {e!r}")
        if not reply:
            reply = _legacy_turn(chat_id, text)
        deliver_reply(message_id, chat_id, reply)


def on_message(data: lark.im.v1.P2ImMessageReceiveV1) -> None:
    msg = data.event.message
    mid = msg.message_id
    with _dedup_lock:
        if mid in _handled:
            return
        _handled.add(mid)
        if len(_handled) > 5000:
            _handled.clear()
    if msg.message_type != "text":
        reply_text(mid, "霓霓现在只听得懂文字哦～")
        return
    try:
        text = json.loads(msg.content or "{}").get("text", "")
    except ValueError:
        text = ""
    text = re.sub(r"@_user_\d+", "", text).strip()  # 去 @机器人 占位
    if not text:
        reply_text(mid, "（空消息？@我 或直接私聊说点啥～）")
        return
    chat_id = msg.chat_id
    sender = getattr(data.event, "sender", None)
    sender_id = getattr(sender, "sender_id", None) if sender else None
    open_id = str(getattr(sender_id, "open_id", "") or "") if sender_id else ""
    chat_type = str(getattr(msg, "chat_type", "") or "")
    owner, owner_known = resolve_owner(open_id, chat_id, chat_type)
    if not owner and owner_known:
        log(f"deny non-owner chat={chat_id[:12]}… text={text[:30]!r}")
        threading.Thread(
            target=reply_text, args=(mid, "这个机器人是私人的，暂时没有权限哦～"), daemon=True
        ).start()
        return
    log(f"recv chat={chat_id[:12]}… owner={owner} text={text[:40]!r}")
    # 记录最近会话 chat_id，供常驻自动修复服务（不依赖 bridge）发送 incident 告警
    try:
        chat_file = REPO / ".agent/data/runtime/feishu_chat_id"
        chat_file.parent.mkdir(parents=True, exist_ok=True)
        if not chat_file.exists() or chat_file.read_text().strip() != chat_id:
            chat_file.write_text(chat_id, encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        log(f"persist chat_id failed: {e!r}")
    # remote-ops 二次确认 / 取消（本地执行，不经过 LLM）
    if repo_ops is not None:
        m_confirm = re.match(r"^(?:确认|同意|confirm)\s+([0-9a-fA-F]{6,16})\s*$", text, re.I)
        if m_confirm:
            token = m_confirm.group(1).lower()
            if not owner:
                threading.Thread(target=reply_text, args=(mid, "只有主人可以确认运维操作哦～"), daemon=True).start()
                return
            def _do_confirm() -> None:
                res = repo_ops.confirm_pending(token, open_id=open_id, chat_id=chat_id)
                reply_text(mid, res.get("message") or res.get("error") or "确认执行完成")
            threading.Thread(target=_do_confirm, daemon=True).start()
            return
        m_cancel = re.match(r"^(?:取消|cancel)\s+([0-9a-fA-F]{6,16})\s*$", text, re.I)
        if m_cancel:
            token = m_cancel.group(1).lower()
            if not owner:
                threading.Thread(target=reply_text, args=(mid, "只有主人可以取消运维操作哦～"), daemon=True).start()
                return
            res = repo_ops.cancel_pending(token, open_id=open_id, chat_id=chat_id)
            threading.Thread(
                target=reply_text,
                args=(mid, res.get("message") or res.get("error") or "已处理"),
                daemon=True,
            ).start()
            return
    # 系统修复事件人工确认：同意/拒绝/稍后 <id>（本地执行，不经过 LLM/bridge）
    if system_repair is not None:
        handled, ok, reply = system_repair.handle_human_reply(text)
        if handled:
            threading.Thread(target=reply_text, args=(mid, reply), daemon=True).start()
            return
    threading.Thread(
        target=run_turn, args=(mid, chat_id, text, owner, open_id), daemon=True
    ).start()


def _patch_lark_ws_card_frames() -> None:
    """兼容 lark-oapi 1.9.0 已知 bug（上游 issue #126 / PR #177）：
    ws 客户端对 CARD 帧直接 return 丢弃，导致卡片按钮回调无响应/超时（200340）。
    仅把 CARD 帧 header type 改写为 event，复用原有 dispatcher 与响应回写逻辑。"""
    try:
        import lark_oapi.ws.client as ws_client
        from lark_oapi.ws.const import HEADER_TYPE
        from lark_oapi.ws.enum import FrameType, MessageType
        if getattr(ws_client.Client, "_niji_card_patch", False):
            return
        orig = ws_client.Client._handle_data_frame

        async def _handle_data_frame_patched(self, frame):
            try:
                if FrameType(frame.method) == FrameType.DATA:
                    for h in frame.headers:
                        if h.key == HEADER_TYPE and h.value == MessageType.CARD.value:
                            h.value = MessageType.EVENT.value
                            break
            except Exception as e:  # noqa: BLE001
                log(f"card frame patch warn: {e!r}")
            return await orig(self, frame)

        ws_client.Client._handle_data_frame = _handle_data_frame_patched
        ws_client.Client._niji_card_patch = True
    except Exception as e:  # noqa: BLE001
        log(f"patch lark ws card frames failed: {e!r}")


def _card_action_fields(data) -> tuple[str, str, str, dict]:
    if isinstance(data, dict):
        ev = data.get("event") if isinstance(data.get("event"), dict) else data
        op = ev.get("operator") if isinstance(ev.get("operator"), dict) else {}
        ctx = ev.get("context") if isinstance(ev.get("context"), dict) else {}
        action = ev.get("action") if isinstance(ev.get("action"), dict) else {}
        open_id = str(op.get("open_id") or ev.get("open_id") or "")
        chat_id = str(ctx.get("open_chat_id") or ev.get("open_chat_id") or "")
        message_id = str(ctx.get("open_message_id") or ev.get("open_message_id") or "")
        value = action.get("value") if isinstance(action, dict) else {}
    else:
        ev = getattr(data, "event", None)
        op = getattr(ev, "operator", None) if ev else None
        ctx = getattr(ev, "context", None) if ev else None
        action = getattr(ev, "action", None) if ev else None
        open_id = str(getattr(op, "open_id", "") or "") if op else ""
        chat_id = str(getattr(ctx, "open_chat_id", "") or "") if ctx else ""
        message_id = str(getattr(ctx, "open_message_id", "") or "") if ctx else ""
        value = getattr(action, "value", None) if action else {}
    if not isinstance(value, dict):
        value = {}
    return open_id, chat_id, message_id, value


def _card_response(
    toast_type: str, content: str, card: dict | None = None
) -> P2CardActionTriggerResponse:
    payload: dict = {"toast": {"type": toast_type, "content": content[:120]}}
    if card is not None:
        payload["card"] = {"type": "raw", "data": card}
    return P2CardActionTriggerResponse(payload)


def _consumed_result_response(res: dict, token: str) -> P2CardActionTriggerResponse:
    """已消费 token 的重复/过期点击：明确提示 + 将卡片替换为最终结果态（移除按钮）。"""
    msg = res.get("error") or "该请求已处理"
    if repo_ops is None:
        return _card_response("warning", msg)
    done = repo_ops._consumed_lookup(token) or {}
    outcome = str(done.get("outcome") or "")
    label, tpl = {
        "confirmed": ("已确认", "green"),
        "cancelled": ("已取消", "grey"),
        "expired": ("已过期", "red"),
    }.get(outcome, ("已处理", "grey"))
    if done:
        card = repo_ops.build_result_card(
            str(done.get("action") or ""),
            str(done.get("task") or ""),
            token,
            label,
            str(done.get("message") or msg),
            tpl,
        )
        return _card_response("warning", msg, card)
    return _card_response("warning", msg)


def on_card_action(data) -> P2CardActionTriggerResponse:
    """飞书交互卡片按钮回调：校验回调整签/来源 + 仅 owner，confirm/cancel 复用原子幂等逻辑。"""
    try:
        open_id, chat_id, open_message_id, value = _card_action_fields(data)
        act = str(value.get("act") or "").strip().lower()
        token = str(value.get("token") or "").strip().lower()
        if repo_ops is None:
            return _card_response("error", "remote-ops 模块不可用")
        # 1) 校验飞书回调签名/验证 token/应用来源（防伪造请求）
        vt, ek = _callback_security()
        auth_ok, auth_why = repo_ops.verify_card_callback(
            data, app_id=APP_ID, verification_token=vt, encrypt_key=ek
        )
        if not auth_ok:
            repo_ops._audit(
                "card_action_denied", act=act, token=token,
                open_id=open_id, chat_id=chat_id, reason=f"callback_auth:{auth_why}",
            )
            log(f"card action auth denied reason={auth_why} open_id={open_id[:10]}…")
            return _card_response("error", "回调校验失败，已拒绝该操作")
        # 2) 仅 owner 会话可操作（严格校验，不做自动绑定）
        if not open_id or not chat_id or not is_owner_strict(open_id, chat_id):
            repo_ops._audit(
                "card_action_denied", act=act, token=token,
                open_id=open_id, chat_id=chat_id, reason="non_owner",
            )
            log(f"card action denied non-owner open_id={open_id[:10]}… chat={chat_id[:12]}…")
            return _card_response("error", "只有主人可以操作该运维确认")
        if act not in ("confirm", "cancel") or not re.match(r"^[0-9a-f]{6,16}$", token):
            return _card_response("error", "无效的卡片操作")
        log(f"card action act={act} token={token} chat={chat_id[:12]}…")
        if act == "cancel":
            pending = repo_ops.peek_pending(token) or {}
            done_meta = repo_ops._consumed_lookup(token) or {}
            res = repo_ops.cancel_pending(
                token, open_id=open_id, chat_id=chat_id, card_message_id=open_message_id
            )
            if res.get("ok"):
                card = repo_ops.build_result_card(
                    str(pending.get("action") or done_meta.get("action") or ""),
                    str(pending.get("task") or done_meta.get("task") or ""),
                    token, "已取消", res.get("message") or "已取消该待确认请求", "grey",
                )
                return _card_response("success", "已取消该运维请求", card)
            if res.get("already_processed"):
                return _consumed_result_response(res, token)
            return _card_response("error", res.get("error") or "取消失败")
        # confirm
        pending = repo_ops.peek_pending(token)
        res_preview = None
        if pending is None:
            res_preview = repo_ops.confirm_pending(
                token, open_id=open_id, chat_id=chat_id, card_message_id=open_message_id
            )
        else:
            stored_open = str(pending.get("open_id") or "")
            stored_chat = str(pending.get("chat_id") or "")
            stored_mid = str(pending.get("card_message_id") or "")
            try:
                expired = time.time() > float(pending.get("expires_at") or 0)
            except (TypeError, ValueError):
                expired = True
            mismatch = (
                (stored_open and stored_open != open_id)
                or (stored_chat and stored_chat != chat_id)
                or (stored_mid and open_message_id and stored_mid != open_message_id)
            )
            if expired or mismatch:
                res_preview = repo_ops.confirm_pending(
                    token, open_id=open_id, chat_id=chat_id, card_message_id=open_message_id
                )
        if res_preview is not None:
            res = res_preview
            if res.get("already_processed"):
                return _consumed_result_response(res, token)
            return _card_response("error", res.get("error") or "确认失败")
        action_name = str(pending.get("action") or "")
        task = str(pending.get("task") or "")
        if action_name == "revert_commit":
            # revert+push 可能超过卡片回调 3s 超时，后台执行后更新卡片并补文字回执
            def _do_revert_bg() -> None:
                r = repo_ops.confirm_pending(
                    token, open_id=open_id, chat_id=chat_id,
                    card_message_id=open_message_id,
                )
                if r.get("ok"):
                    done_card = repo_ops.build_result_card(
                        action_name, task, token, "成功",
                        r.get("message") or "回滚完成", "green",
                    )
                    if open_message_id:
                        update_chat_card(open_message_id, done_card)
                    send_chat_text(chat_id, r.get("message") or "回滚完成")
                else:
                    err = r.get("error") or "未知错误"
                    if r.get("already_processed"):
                        done = repo_ops._consumed_lookup(token) or {}
                        status = "已处理" if done.get("outcome") == "confirmed" else "已取消"
                        done_card = repo_ops.build_result_card(
                            action_name, task, token, status, err, "grey",
                        )
                        if open_message_id:
                            update_chat_card(open_message_id, done_card)
                        send_chat_text(chat_id, f"该请求已处理：{err}")
                    else:
                        fail_card = repo_ops.build_result_card(
                            action_name, task, token, "失败", err, "red",
                        )
                        if open_message_id:
                            update_chat_card(open_message_id, fail_card)
                        send_chat_text(chat_id, f"回滚确认失败：{err}")

            threading.Thread(target=_do_revert_bg, daemon=True).start()
            card = repo_ops.build_result_card(
                action_name, task, token, "执行中", "已确认，正在执行回滚…", "blue",
            )
            return _card_response("info", "已收到确认，正在回滚…", card)
        res = repo_ops.confirm_pending(
            token, open_id=open_id, chat_id=chat_id, card_message_id=open_message_id
        )
        if res.get("ok"):
            card = repo_ops.build_result_card(
                action_name, task, token, "执行中",
                res.get("message") or "已触发，执行完成后卡片会自动更新回执", "blue",
            )
            return _card_response("success", "已确认，任务执行中…", card)
        if res.get("already_processed"):
            return _consumed_result_response(res, token)
        # 执行失败（例如后台 runner 启动失败）：把卡片更新为失败回执
        fail_card = repo_ops.build_result_card(
            action_name, task, token, "失败", res.get("error") or "执行失败", "red",
        )
        return _card_response("error", res.get("error") or "执行失败", fail_card)
    except Exception as e:  # noqa: BLE001
        log(f"card action error: {e!r}")
        return _card_response("error", "卡片回调处理失败")


def selftest() -> int:
    """卡片回调回归自检：伪造签名/token、越权、来源不符、过期、重复点击、取消后确认等。"""
    global _callback_security, is_owner_strict, update_chat_card, send_chat_text
    global ATTACH_DIR, upload_image_key, upload_file_key, send_chat_image, send_chat_file, reply_text
    import tempfile
    fails = 0

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal fails
        if not cond:
            fails += 1
        print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" — {detail}" if detail and not cond else ""))

    def resp_meta(resp) -> tuple[str, str, dict]:
        t = getattr(resp, "toast", None)
        toast = str(getattr(t, "content", "") or "") if t is not None else ""
        ttype = str(getattr(t, "type", "") or "") if t is not None else ""
        c = getattr(resp, "card", None)
        data = getattr(c, "data", None) if c is not None else None
        return toast, ttype, data if isinstance(data, dict) else {}

    def card_title(card: dict) -> str:
        return str(
            ((card.get("header") or {}).get("title") or {}).get("content") or ""
        )

    def card_has_buttons(card: dict) -> bool:
        return any(el.get("tag") == "action" for el in card.get("elements", []))

    if repo_ops is None:
        print("FAIL repo_ops unavailable")
        return 1

    old_vars = {
        k: getattr(repo_ops, k)
        for k in ("PENDING_DIR", "CONSUMED_DIR", "AUDIT_LOG", "OUTBOX_FILE", "REQUEST_FILE",
                  "_spawn_evolve_runner", "_write_request_file", "_do_revert")
    }
    old_security = _callback_security
    old_owner = is_owner_strict
    old_update_card = update_chat_card
    old_send_text = send_chat_text
    old_attach = (
        ATTACH_DIR, upload_image_key, upload_file_key,
        send_chat_image, send_chat_file, reply_text,
    )

    def payload(
        token: str,
        act: str = "confirm",
        mid: str = "om_card",
        open_id: str = "ou_owner",
        chat: str = "oc_x",
        app: str = APP_ID,
        hdr_token: str = "vt",
    ) -> dict:
        return {
            "schema": "2.0",
            "header": {
                "event_id": "ev_test",
                "event_type": "card.action.trigger",
                "app_id": app,
                "token": hdr_token,
                "tenant_key": "t_test",
            },
            "event": {
                "operator": {"open_id": open_id},
                "token": token,
                "action": {"tag": "button", "value": {"act": act, "token": token}},
                "context": {"open_chat_id": chat, "open_message_id": mid},
            },
        }

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        repo_ops.PENDING_DIR = base / "pending"
        repo_ops.CONSUMED_DIR = base / "consumed"
        repo_ops.AUDIT_LOG = base / "audit.log"
        repo_ops.OUTBOX_FILE = base / "outbox.jsonl"
        repo_ops.REQUEST_FILE = base / "auto-evolve.request"
        spawn_calls: list[tuple[str, str]] = []
        records: list[tuple] = []

        def fake_write_request(token: str, text: str, chat_id: str, open_id: str) -> None:
            repo_ops.REQUEST_FILE.write_text(
                json.dumps({"token": token, "text": text}), encoding="utf-8"
            )

        def fake_spawn(chat_id: str, token: str, card_message_id: str = "") -> int:
            spawn_calls.append((token, card_message_id))
            return 4242

        repo_ops._write_request_file = fake_write_request
        repo_ops._spawn_evolve_runner = fake_spawn
        _callback_security = lambda: ("vt", "ek")
        is_owner_strict = lambda oid, cid: oid == "ou_owner" and cid == "oc_x"

        def fake_update_card(mid: str, card: dict) -> bool:
            records.append(("update_card", mid, card))
            return True

        def fake_send_text(cid: str, txt: str) -> bool:
            records.append(("text", cid, txt))
            return True

        update_chat_card = fake_update_card
        send_chat_text = fake_send_text
        try:
            p1 = repo_ops.create_pending(
                "evolve_request", "修一下测试", chat_id="oc_x", open_id="ou_owner"
            )
            t1 = p1["token"]
            repo_ops.record_card_message(t1, "om_card")
            pf = repo_ops._pending_file(t1)

            # 伪造验证 token / 应用来源 / 非 owner / 卡片来源不符：全部拒绝且不消费
            r = on_card_action(payload(t1, hdr_token="forged"))
            toast, _, _ = resp_meta(r)
            check("forged verification token rejected", "校验失败" in toast and pf.exists(), toast)

            r = on_card_action(payload(t1, app="cli_other"))
            toast, _, _ = resp_meta(r)
            check("wrong app source rejected", "校验失败" in toast and pf.exists(), toast)

            r = on_card_action(payload(t1, open_id="ou_intruder"))
            toast, _, _ = resp_meta(r)
            check("non-owner rejected", "只有主人" in toast and pf.exists(), toast)

            r = on_card_action(payload(t1, mid="om_other"))
            toast, _, _ = resp_meta(r)
            check("wrong card source rejected", "来源不匹配" in toast and pf.exists(), toast)
            check("no spawn on rejected clicks", not spawn_calls, str(spawn_calls))

            # 正常确认：执行一次，卡片更新为执行中且移除按钮
            r = on_card_action(payload(t1, mid="om_card"))
            toast, ttype, card = resp_meta(r)
            check("click confirm executes",
                  ttype == "success" and "执行中" in card_title(card)
                  and not card_has_buttons(card) and spawn_calls == [(t1, "om_card")]
                  and not pf.exists(), f"{toast} {card_title(card)} {spawn_calls}")

            # 重复点击：拒绝且不重复执行
            r = on_card_action(payload(t1, mid="om_card"))
            toast, ttype, card = resp_meta(r)
            check("duplicate click rejected",
                  ttype == "warning" and "已确认处理过" in toast
                  and "已确认" in card_title(card) and len(spawn_calls) == 1,
                  f"{toast} {card_title(card)} {spawn_calls}")

            # 确认后再点取消：拒绝
            r = on_card_action(payload(t1, act="cancel", mid="om_card"))
            toast, ttype, _ = resp_meta(r)
            check("cancel after confirm rejected",
                  ttype == "warning" and "无法取消" in toast, toast)

            # 取消流程 + 取消后确认
            p2 = repo_ops.create_pending(
                "evolve_request", "取消测试", chat_id="oc_x", open_id="ou_owner"
            )
            t2 = p2["token"]
            repo_ops.record_card_message(t2, "om_card2")
            r = on_card_action(payload(t2, act="cancel", mid="om_card2"))
            toast, ttype, card = resp_meta(r)
            check("click cancel cancels",
                  ttype == "success" and "已取消" in card_title(card)
                  and not repo_ops._pending_file(t2).exists(), f"{toast} {card_title(card)}")
            r = on_card_action(payload(t2, act="confirm", mid="om_card2"))
            toast, ttype, _ = resp_meta(r)
            check("confirm after cancel rejected",
                  ttype == "warning" and "已被取消" in toast
                  and all(tok != t2 for tok, _ in spawn_calls), toast)

            # 过期 token：拒绝；重复点击明确提示
            p3 = repo_ops.create_pending(
                "evolve_request", "过期测试", chat_id="oc_x", open_id="ou_owner"
            )
            t3 = p3["token"]
            pf3 = repo_ops._pending_file(t3)
            data = json.loads(pf3.read_text(encoding="utf-8"))
            data["expires_at"] = time.time() - 1
            pf3.write_text(json.dumps(data), encoding="utf-8")
            r = on_card_action(payload(t3))
            toast, ttype, _ = resp_meta(r)
            check("expired click rejected",
                  ttype == "error" and "过期" in toast
                  and all(tok != t3 for tok, _ in spawn_calls), toast)
            r = on_card_action(payload(t3))
            toast, ttype, _ = resp_meta(r)
            check("expired repeat click explicit",
                  ttype == "warning" and "已过期" in toast, toast)

            # revert 卡片：后台执行后更新卡片为成功回执 + 文字回执
            p4 = repo_ops.create_pending(
                "revert_commit", "回滚提交 abc1234", chat_id="oc_x", open_id="ou_owner",
                extra={"sha": "abc1234"},
            )
            t4 = p4["token"]
            repo_ops.record_card_message(t4, "om_card4")
            repo_ops._do_revert = lambda sha: {"ok": True, "message": f"已回滚 {sha}"}
            records.clear()
            r = on_card_action(payload(t4, mid="om_card4"))
            toast, ttype, card = resp_meta(r)
            check("revert click shows executing",
                  ttype == "info" and "执行中" in card_title(card), f"{toast} {card_title(card)}")
            for _ in range(50):
                if any(rec[0] == "update_card" for rec in records):
                    break
                time.sleep(0.02)
            upd = [rec for rec in records if rec[0] == "update_card"]
            txts = [rec for rec in records if rec[0] == "text"]
            check("revert completion updates card",
                  bool(upd) and "成功" in card_title(upd[-1][2]) and bool(txts),
                  str(records)[:300])

            # 回复附件：解析约定行 → 图片走 image、其他走 file；非法路径拒绝不外发
            att_dir = base / "attachments"
            att_dir.mkdir()
            img_path = att_dir / "cat.png"
            img_path.write_bytes(b"\x89PNG\r\n\x1a\nfake-png")
            csv_path = att_dir / "data.csv"
            csv_path.write_text("a,b\n1,2\n", encoding="utf-8")
            outside = base / "secret.txt"
            outside.write_text("secret", encoding="utf-8")
            ATTACH_DIR = att_dir
            att_log: list[tuple] = []
            replies: list[tuple[str, str]] = []
            upload_image_key = lambda p: (att_log.append(("up_img", p.name)) or "img_k1")
            upload_file_key = lambda p, name="": (
                att_log.append(("up_file", p.name, name)) or "file_k1"
            )
            send_chat_image = lambda cid, key: (
                att_log.append(("send_img", cid, key)) or True
            )
            send_chat_file = lambda cid, key: (
                att_log.append(("send_file", cid, key)) or True
            )
            reply_text = lambda mid, txt: replies.append((mid, txt))
            reply = (
                "给你看看\n"
                f"（附件：猫猫.png → {img_path}）\n"
                f"（附件：表格.csv → {csv_path}）\n"
                f"（附件：secret.txt → {outside}）"
            )
            clean, atts, rejected = extract_reply_attachments(reply)
            check("attachment lines parsed",
                  clean == "给你看看" and len(atts) == 2
                  and [a["name"] for a in atts] == ["猫猫.png", "表格.csv"]
                  and rejected == ["secret.txt"], f"{clean!r} {atts} {rejected}")
            check("path traversal rejected",
                  _resolve_attachment("../secrets/feishu.json") is None
                  and _resolve_attachment(str(outside)) is None
                  and _resolve_attachment(str(att_dir / "missing.png")) is None)
            att_log.clear()
            replies.clear()
            deliver_reply("om_att", "oc_att", reply)
            kinds = [rec[0] for rec in att_log]
            check("reply sends image and file",
                  kinds == ["up_img", "send_img", "up_file", "send_file"]
                  and att_log[1] == ("send_img", "oc_att", "img_k1")
                  and att_log[3] == ("send_file", "oc_att", "file_k1"),
                  str(att_log))
            check("reply text keeps failure note for rejected",
                  replies == [("om_att", "给你看看\n（附件发送失败：secret.txt）")],
                  str(replies))
            # 仅附件且发送失败：给出失败提示而非「走神」兜底
            send_chat_image = lambda cid, key: False
            replies.clear()
            deliver_reply("om_fail", "oc_fail", f"（附件：猫猫.png → {img_path}）")
            check("attachment-only failure reported",
                  len(replies) == 1 and "附件发送失败：猫猫.png" in replies[0][1]
                  and "走神" not in replies[0][1], str(replies))
            # 纯文本空回复保持原兜底
            replies.clear()
            deliver_reply("om_empty", "oc_empty", "")
            check("empty reply fallback kept",
                  replies == [("om_empty", "霓霓走神了…再问一遍？")], str(replies))
        finally:
            for k, v in old_vars.items():
                setattr(repo_ops, k, v)
            _callback_security = old_security
            is_owner_strict = old_owner
            update_chat_card = old_update_card
            send_chat_text = old_send_text
            (
                ATTACH_DIR, upload_image_key, upload_file_key,
                send_chat_image, send_chat_file, reply_text,
            ) = old_attach
    print(f"feishu card selftest: {'PASS' if fails == 0 else f'{fails} FAIL'}")
    return 1 if fails else 0


def main() -> int:
    _patch_lark_ws_card_frames()
    handler = (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(on_message)
        .register_p2_card_action_trigger(on_card_action)
        .build()
    )
    log("starting ws long-connection…")
    threading.Thread(target=outbox_loop, daemon=True, name="feishu-outbox").start()
    client = lark.ws.Client(
        APP_ID, APP_SECRET, event_handler=handler, log_level=lark.LogLevel.INFO
    )
    client.start()  # 阻塞长连接
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        raise SystemExit(selftest())
    raise SystemExit(main())
