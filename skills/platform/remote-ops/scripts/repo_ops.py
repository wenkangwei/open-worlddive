#!/usr/bin/env python3
"""remote-ops 核心库/CLI：飞书远程运维（只读状态 + 二次确认后触发自进化/回滚）。

安全模型：
  - 不开放任意 shell；只允许白名单动作 evolve_request / revert_commit
  - 写操作分两步：create_pending() 返回 token（10 分钟有效，一次性），并向 owner 飞书会话
    投递交互卡片（确认/取消按钮）；必须由 owner 点击卡片按钮或回复「确认 <token>」后由
    feishu_channel 调 confirm_pending() 执行（原子消费 + consumed 记录防重复确认）
  - 所有动作写审计日志 .agent/data/logs/remote-ops.log
  - 运行数据在 .agent/data/runtime/remote_ops/（不进 git）
  - 代码修改/自进化交给现有 auto-evolve-tick.sh（claude -p + git commit/push 流程）
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[4]
SCRIPT_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = REPO / ".agent/data/runtime"
PENDING_DIR = RUNTIME_DIR / "remote_ops" / "pending"
CONSUMED_DIR = RUNTIME_DIR / "remote_ops" / "consumed"
REQUEST_FILE = REPO / ".agent/data/auto-evolve.request"
OUTBOX_FILE = RUNTIME_DIR / "feishu_outbox.jsonl"
STATE_FILE = REPO / ".agent/data/auto-evolve.last-seen"
PROGRESS_FILE = REPO / "PROGRESS.md"
AUTO_EVOLVE_LOG = REPO / ".agent/data/logs/auto-evolve.log"
AUDIT_LOG = REPO / ".agent/data/logs/remote-ops.log"
RUNNER_LOG = REPO / ".agent/data/logs/evolve-runner.log"

PENDING_TTL_S = 600
ALLOWED_ACTIONS = ("evolve_request", "revert_commit")
_TOKEN_RE = re.compile(r"^[0-9a-f]{6,16}$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")

_UNCHECKED_RE = re.compile(r"^\s*-\s*\[\s\]\s+(.*\S)\s*$")
_NON_AUTO_TAGS = ("[manual]", "[需用户]", "[需设备]", "[no-auto]")
_NON_AUTO_KEYWORDS = (
    "需用户确认", "待用户", "用户确认", "实机回归", "实机验证", "手动安装",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _audit(event: str, **fields: Any) -> None:
    try:
        AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": _now_iso(), "event": event, **fields}
        with AUDIT_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _git(*args: str, timeout: float = 15.0) -> str:
    p = subprocess.run(
        ["git", *args], cwd=str(REPO), capture_output=True, text=True, timeout=timeout
    )
    if p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {p.stderr.strip()[:240]}")
    return p.stdout


def _http_json(url: str, timeout: float = 2.0) -> dict | None:
    try:
        req = urllib.request.Request(url)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def parse_actionable_todos(md: str) -> list[str]:
    """与 auto_evolve_gate.py 同规则：未勾选且非人工/设备依赖的待办。"""
    todos: list[str] = []
    for raw in md.splitlines():
        m = _UNCHECKED_RE.match(raw)
        if not m:
            continue
        line = re.sub(r"\s+", " ", m.group(1)).strip()
        low = line.lower()
        if any(tag in low for tag in _NON_AUTO_TAGS):
            continue
        if any(kw in line for kw in _NON_AUTO_KEYWORDS):
            continue
        if line not in todos:
            todos.append(line)
    return todos


def list_progress_todos(limit: int = 20) -> dict:
    try:
        todos = parse_actionable_todos(PROGRESS_FILE.read_text(encoding="utf-8"))
    except OSError as e:
        return {"ok": False, "error": str(e)}
    return {
        "ok": True,
        "count": len(todos),
        "items": [t[:200] for t in todos[:limit]],
    }


def repo_status() -> dict:
    try:
        branch = _git("rev-parse", "--abbrev-ref", "HEAD").strip()
        head = _git("rev-parse", "--short", "HEAD").strip()
        last_commit = _git("log", "-1", "--oneline").strip()
        dirty = [ln for ln in _git("status", "--porcelain").splitlines() if ln.strip()]
    except Exception as e:
        return {"ok": False, "error": str(e)}
    state: dict = {}
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    try:
        log_tail = AUTO_EVOLVE_LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-12:]
    except OSError:
        log_tail = []
    todos = list_progress_todos(limit=10)
    update_srv = _http_json("http://127.0.0.1:8795/health")
    return {
        "ok": True,
        "repo": str(REPO),
        "branch": branch,
        "head": head,
        "last_commit": last_commit,
        "working_tree_clean": not dirty,
        "dirty_count": len(dirty),
        "auto_evolve": {
            "last_sha": state.get("sha", "")[:12],
            "last_action": state.get("last_action", ""),
            "last_result": state.get("last_result", ""),
            "last_reason": state.get("last_reason", ""),
            "updated_at": state.get("updated_at", ""),
        },
        "auto_evolve_log_tail": log_tail,
        "actionable_todos": todos,
        "update_server": update_srv,
        "request_pending": REQUEST_FILE.exists(),
    }


def evolve_status() -> dict:
    full = repo_status()
    if not full.get("ok"):
        return full
    return {
        "ok": True,
        "head": full["head"],
        "working_tree_clean": full["working_tree_clean"],
        "auto_evolve": full["auto_evolve"],
        "auto_evolve_log_tail": full["auto_evolve_log_tail"],
        "actionable_todos_count": full["actionable_todos"].get("count", 0),
        "request_pending": full["request_pending"],
    }


def _pending_file(token: str) -> Path:
    return PENDING_DIR / f"{token}.json"


def _consumed_file(token: str) -> Path:
    return CONSUMED_DIR / f"{token}.json"


def _record_consumed(
    token: str,
    action: str,
    outcome: str,
    chat_id: str,
    message: str,
    *,
    open_id: str = "",
    task: str = "",
    card_message_id: str = "",
) -> None:
    try:
        CONSUMED_DIR.mkdir(parents=True, exist_ok=True)
        rec = {
            "token": token,
            "action": action,
            "outcome": outcome,
            "chat_id": chat_id,
            "open_id": open_id,
            "task": task[:800],
            "card_message_id": card_message_id,
            "message": message[:500],
            "ts": _now_iso(),
        }
        _consumed_file(token).write_text(
            json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass


def _consumed_lookup(token: str) -> dict | None:
    try:
        return json.loads(_consumed_file(token).read_text(encoding="utf-8"))
    except Exception:
        return None


def _consumed_error(done: dict | None) -> dict:
    """已消费 token 的统一提示（重复/过期/取消后确认均明确拒绝）。"""
    if not done:
        return {"ok": False, "error": "待确认请求不存在或已过期"}
    outcome = str(done.get("outcome") or "")
    if outcome == "confirmed":
        return {
            "ok": False,
            "already_processed": True,
            "error": "该请求已确认处理过，无需重复确认",
        }
    if outcome == "cancelled":
        return {
            "ok": False,
            "already_processed": True,
            "error": "该请求已被取消",
        }
    if outcome == "expired":
        return {
            "ok": False,
            "already_processed": True,
            "error": "该请求已过期，请重新发起",
        }
    return {"ok": False, "error": "待确认请求不存在或已过期"}


def record_card_message(token: str, message_id: str) -> bool:
    """把已发送确认卡片的 message_id 绑定回 pending（用于回调来源校验/结果卡片更新）。"""
    token = (token or "").lower()
    message_id = str(message_id or "").strip()
    if not _TOKEN_RE.match(token) or not message_id:
        return False
    path = _pending_file(token)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(payload, dict):
        return False
    payload["card_message_id"] = message_id
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
        _audit("card_message_bound", token=token, message_id=message_id)
        return True
    except Exception:
        return False


def verify_feishu_signature(
    timestamp: str,
    nonce: str,
    encrypt_key: str,
    body: bytes | str,
    signature: str,
) -> bool:
    """校验飞书开放平台回调签名：sha256(timestamp + nonce + encrypt_key + body)。"""
    if not encrypt_key or not signature or not timestamp or not nonce:
        return False
    if isinstance(body, str):
        body_bytes = body.encode("utf-8")
    else:
        body_bytes = body or b""
    expected = hashlib.sha256(
        (str(timestamp) + str(nonce) + str(encrypt_key)).encode("utf-8") + body_bytes
    ).hexdigest()
    return hmac.compare_digest(expected, str(signature))


def verify_card_callback(
    data: Any,
    *,
    app_id: str,
    verification_token: str = "",
    encrypt_key: str = "",
    signature_headers: dict[str, str] | None = None,
    raw_body: bytes | str | None = None,
) -> tuple[bool, str]:
    """校验飞书卡片回调的签名/来源/验证 token。

    - 来源：header.app_id 必须等于本应用 app_id（防其他应用/伪造请求）
    - 验证 token：配置了 verification_token 时，header.token 必须常量时间匹配
    - 签名：存在 X-Lark-Request-Timestamp/Nonce/Signature 时按飞书算法校验 encrypt_key 签名
    - WS 长连接由 SDK 用 app_id/app_secret 建链；若未配置 token/encrypt_key，仍校验 app_id 与 owner
    """
    if isinstance(data, dict):
        header = data.get("header") if isinstance(data.get("header"), dict) else {}
        event = data.get("event") if isinstance(data.get("event"), dict) else {}
    else:
        h = getattr(data, "header", None)
        header = {
            "event_type": getattr(h, "event_type", None) if h else None,
            "token": getattr(h, "token", None) if h else None,
            "app_id": getattr(h, "app_id", None) if h else None,
            "tenant_key": getattr(h, "tenant_key", None) if h else None,
        }
        ev = getattr(data, "event", None)
        event = {"token": getattr(ev, "token", None)} if ev is not None else {}
    event_type = str(header.get("event_type") or "").strip()
    if event_type and event_type not in ("card.action.trigger", "p2.card.action.trigger"):
        return False, "invalid_event_type"
    hdr_app_id = str(header.get("app_id") or "").strip()
    if app_id:
        if not hdr_app_id:
            return False, "missing_app_id"
        if not hmac.compare_digest(hdr_app_id, str(app_id)):
            return False, "app_id_mismatch"
    if signature_headers:
        lowered = {str(k).lower(): str(v) for k, v in signature_headers.items() if v is not None}
        ts = lowered.get("x-lark-request-timestamp", "")
        nonce = lowered.get("x-lark-request-nonce", "")
        sig = lowered.get("x-lark-signature", "")
        if any(k in lowered for k in ("x-lark-request-timestamp", "x-lark-request-nonce", "x-lark-signature")):
            if raw_body is None:
                return False, "missing_signature_body"
            if not verify_feishu_signature(ts, nonce, encrypt_key, raw_body, sig):
                return False, "invalid_signature"
    if verification_token:
        tok = str(header.get("token") or event.get("token") or "").strip()
        if not tok or not hmac.compare_digest(tok, str(verification_token)):
            return False, "invalid_verification_token"
    return True, "ok"


def peek_pending(token: str) -> dict | None:
    """只读查看待确认请求（不消费）；供卡片回调判断动作是否需要异步执行。"""
    token = (token or "").lower()
    if not _TOKEN_RE.match(token):
        return None
    try:
        return json.loads(_pending_file(token).read_text(encoding="utf-8"))
    except Exception:
        return None


def _action_label(action: str) -> str:
    return {
        "evolve_request": "自进化 / 代码修改",
        "revert_commit": "回滚提交",
    }.get(action, action or "未知动作")


def build_confirm_card(payload: dict) -> dict:
    """飞书交互卡片（卡片 1.0 JSON）：确认/取消按钮携带 act+token 回调值。"""
    token = str(payload.get("token") or "")
    action = str(payload.get("action") or "")
    task = str(payload.get("task") or "")
    ttl_min = max(1, PENDING_TTL_S // 60)
    return {
        "config": {"wide_screen_mode": True, "update_multi": True},
        "header": {
            "template": "orange",
            "title": {"tag": "plain_text", "content": "远程运维 · 待确认"},
        },
        "elements": [
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": (
                        f"**动作**：{_action_label(action)}\n"
                        f"**任务**：{task[:600]}\n"
                        f"**Token**：{token}（{ttl_min} 分钟内有效，一次性）\n"
                        f"点击下方按钮确认或取消；旧文字方式仍兼容：确认 {token} / 取消 {token}"
                    ),
                },
            },
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "确认执行"},
                        "type": "primary",
                        "value": {"act": "confirm", "token": token},
                    },
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "取消"},
                        "type": "default",
                        "value": {"act": "cancel", "token": token},
                    },
                ],
            },
        ],
    }


def build_result_card(
    action: str,
    task: str,
    token: str,
    status: str,
    message: str,
    template: str = "grey",
) -> dict:
    return {
        "config": {"wide_screen_mode": True, "update_multi": True},
        "header": {
            "template": template,
            "title": {"tag": "plain_text", "content": f"远程运维 · {status}"},
        },
        "elements": [
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": (
                        f"**动作**：{_action_label(action)}\n"
                        f"**任务**：{task[:600]}\n"
                        f"**Token**：{token}\n"
                        f"**结果**：{str(message)[:1200]}"
                    ),
                },
            }
        ],
    }


def _confirm_fallback_text(payload: dict) -> str:
    token = str(payload.get("token") or "")
    return (
        f"远程运维待确认：{_action_label(str(payload.get('action') or ''))}\n"
        f"任务：{str(payload.get('task') or '')[:300]}\n"
        f"回复「确认 {token}」执行，或回复「取消 {token}」取消（{PENDING_TTL_S // 60} 分钟内有效）。"
    )


def create_pending(
    action: str,
    task: str,
    chat_id: str = "",
    open_id: str = "",
    extra: dict[str, Any] | None = None,
) -> dict:
    if action not in ALLOWED_ACTIONS:
        return {"ok": False, "error": f"不允许的动作: {action}"}
    text = re.sub(r"\s+", " ", (task or "")).strip()
    if not text:
        return {"ok": False, "error": "task 不能为空"}
    if len(text) > 4000:
        return {"ok": False, "error": "task 太长（上限 4000 字）"}
    PENDING_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(PENDING_DIR, 0o700)
    except OSError:
        pass
    token = secrets.token_hex(4)
    while _pending_file(token).exists() or _consumed_file(token).exists():
        token = secrets.token_hex(4)
    now = time.time()
    payload = {
        "token": token,
        "action": action,
        "task": text,
        "chat_id": chat_id or "",
        # 操作者绑定：owner open_id；确认/取消时必须与发起人一致（防越权）
        "open_id": open_id or "",
        "created_at": _now_iso(),
        "expires_at": now + PENDING_TTL_S,
        **(extra or {}),
    }
    path = _pending_file(token)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    _audit(
        "pending_created",
        token=token,
        action=action,
        chat_id=chat_id,
        open_id=open_id,
        task=text[:200],
    )
    # 向 owner 会话投递交互卡片（经 outbox 由 feishu_channel 发送；失败时退回文字）
    if chat_id:
        append_outbox(
            chat_id,
            _confirm_fallback_text(payload),
            card=build_confirm_card(payload),
            token=token,
        )
    return {
        "ok": True,
        "token": token,
        "action": action,
        "expires_in_seconds": PENDING_TTL_S,
        "summary": text[:160],
        "instruction": (
            f"已在飞书会话发送确认卡片（确认/取消按钮，{PENDING_TTL_S // 60} 分钟内有效）；"
            f"也可回复：确认 {token}（取消回复：取消 {token}）"
        ),
    }


def cancel_pending(
    token: str,
    open_id: str = "",
    chat_id: str = "",
    card_message_id: str = "",
) -> dict:
    token = (token or "").lower()
    if not _TOKEN_RE.match(token):
        return {"ok": False, "error": "token 格式无效"}
    path = _pending_file(token)
    if not path.exists():
        done = _consumed_lookup(token)
        if done and done.get("outcome") == "confirmed":
            return {
                "ok": False,
                "already_processed": True,
                "error": "该请求已确认执行，无法取消",
            }
        return _consumed_error(done)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        path.unlink(missing_ok=True)
        return {"ok": False, "error": "待确认请求损坏"}
    stored_open = str(payload.get("open_id") or "")
    if stored_open and (not open_id or open_id != stored_open):
        _audit("cancel_denied", token=token, reason="operator_mismatch", open_id=open_id)
        return {"ok": False, "error": "操作者不匹配，仅发起确认的 owner 可取消"}
    stored_chat = str(payload.get("chat_id") or "")
    if stored_chat and chat_id != stored_chat:
        _audit("cancel_denied", token=token, reason="chat_mismatch", chat_id=chat_id)
        return {"ok": False, "error": "该请求只能在发起会话中取消"}
    stored_mid = str(payload.get("card_message_id") or "")
    if stored_mid and card_message_id and card_message_id != stored_mid:
        _audit("cancel_denied", token=token, reason="card_source_mismatch")
        return {"ok": False, "error": "卡片来源不匹配，拒绝取消"}
    try:
        expired = time.time() > float(payload.get("expires_at") or 0)
    except (TypeError, ValueError):
        expired = True
    action = str(payload.get("action") or "")
    task = str(payload.get("task") or "")
    if expired:
        path.unlink(missing_ok=True)
        _record_consumed(
            token, action, "expired", stored_chat, "待确认请求已过期",
            open_id=stored_open, task=task, card_message_id=stored_mid,
        )
        _audit("cancel_denied", token=token, reason="expired")
        return {"ok": False, "error": "待确认请求已过期"}
    try:
        path.unlink()
    except FileNotFoundError:
        return _consumed_error(_consumed_lookup(token))
    except OSError as e:
        return {"ok": False, "error": str(e)}
    _record_consumed(
        token, action, "cancelled", stored_chat, "已取消该待确认请求",
        open_id=stored_open or open_id, task=task, card_message_id=stored_mid or card_message_id,
    )
    _audit("pending_cancelled", token=token, open_id=open_id, chat_id=chat_id)
    return {"ok": True, "message": "已取消该待确认请求"}


def _write_request_file(token: str, text: str, chat_id: str, open_id: str) -> None:
    REQUEST_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "token": token,
        "text": text,
        "chat_id": chat_id,
        "open_id": open_id,
        "created_at": _now_iso(),
        "source": "feishu-remote-ops",
    }
    REQUEST_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _spawn_evolve_runner(
    chat_id: str, token: str, card_message_id: str = ""
) -> int:
    RUNNER_LOG.parent.mkdir(parents=True, exist_ok=True)
    out = RUNNER_LOG.open("ab")
    cmd = [
        sys.executable, str(SCRIPT_DIR / "evolve_runner.py"),
        "--chat-id", chat_id, "--token", token,
    ]
    if card_message_id:
        cmd += ["--card-message-id", card_message_id]
    proc = subprocess.Popen(
        cmd,
        cwd=str(REPO),
        stdout=out,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        env={**os.environ},
    )
    out.close()
    return proc.pid


def _do_revert(sha: str) -> dict:
    if not _SHA_RE.match(sha or ""):
        return {"ok": False, "error": "commit sha 格式无效"}
    try:
        if _git("status", "--porcelain").strip():
            return {"ok": False, "error": "工作区不干净，拒绝回滚"}
        _git("cat-file", "-e", f"{sha}^{{commit}}")
        out = _git("-c", "core.editor=true", "revert", "--no-edit", sha, timeout=60)
        new_head = _git("rev-parse", "--short", "HEAD").strip()
    except Exception as e:
        try:
            _git("revert", "--abort")
        except Exception:
            pass
        return {"ok": False, "error": f"revert 失败（已 abort）：{e}"}
    push_err = None
    try:
        _git("push", "origin", "main", timeout=180)
    except Exception as e:
        push_err = str(e)
    _audit("revert_done", sha=sha, new_head=new_head, push_error=push_err)
    msg = f"已回滚提交 {sha}，新 HEAD {new_head}"
    if push_err:
        msg += f"；但 push 失败：{push_err[:200]}"
    return {"ok": True, "message": msg, "head": new_head, "push_error": push_err}


def confirm_pending(
    token: str,
    open_id: str = "",
    chat_id: str = "",
    card_message_id: str = "",
) -> dict:
    token = (token or "").lower()
    if not _TOKEN_RE.match(token):
        return {"ok": False, "error": "token 格式无效"}
    path = _pending_file(token)
    if not path.exists():
        res = _consumed_error(_consumed_lookup(token))
        if "already_processed" not in res:
            _audit("confirm_denied", token=token, reason="not_found")
        else:
            _audit("confirm_denied", token=token, reason="replayed")
        return res
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        path.unlink(missing_ok=True)
        _audit("confirm_denied", token=token, reason="corrupt")
        return {"ok": False, "error": f"待确认请求损坏：{e}"}
    stored_open = str(payload.get("open_id") or "")
    if stored_open and (not open_id or open_id != stored_open):
        _audit(
            "confirm_denied", token=token, reason="operator_mismatch",
            open_id=open_id, stored_open_id=stored_open,
        )
        return {"ok": False, "error": "操作者不匹配，仅发起确认的 owner 可确认"}
    stored_chat = str(payload.get("chat_id") or "")
    if stored_chat and chat_id != stored_chat:
        _audit("confirm_denied", token=token, reason="chat_mismatch", chat_id=chat_id)
        return {"ok": False, "error": "该请求只能在发起会话中确认"}
    stored_mid = str(payload.get("card_message_id") or "")
    if stored_mid and card_message_id and card_message_id != stored_mid:
        _audit("confirm_denied", token=token, reason="card_source_mismatch")
        return {"ok": False, "error": "卡片来源不匹配，拒绝确认"}
    action = str(payload.get("action") or "")
    task = str(payload.get("task") or "")
    try:
        expired = time.time() > float(payload.get("expires_at") or 0)
    except (TypeError, ValueError):
        expired = True
    if expired:
        path.unlink(missing_ok=True)
        _record_consumed(
            token, action, "expired", stored_chat, "待确认请求已过期",
            open_id=stored_open, task=task, card_message_id=stored_mid,
        )
        _audit("confirm_denied", token=token, reason="expired")
        return {"ok": False, "error": "待确认请求已过期"}
    # 原子消费：unlink 成功者才可执行（并发/重复按钮回调幂等）
    try:
        path.unlink()
    except FileNotFoundError:
        _audit("confirm_denied", token=token, reason="duplicate_race")
        return _consumed_error(_consumed_lookup(token))
    except OSError as e:
        return {"ok": False, "error": f"消费待确认请求失败：{e}"}
    _audit("confirmed", token=token, action=action, open_id=open_id, chat_id=chat_id)
    consumed_mid = stored_mid or card_message_id

    if action == "evolve_request":
        _write_request_file(token, task, chat_id or stored_chat, open_id)
        try:
            pid = _spawn_evolve_runner(
                chat_id or stored_chat, token, card_message_id=consumed_mid
            )
        except Exception as e:
            _audit("runner_spawn_failed", token=token, error=str(e))
            msg = f"已记录请求但启动后台任务失败：{e}"
            _record_consumed(
                token, action, "confirmed", stored_chat, msg,
                open_id=stored_open or open_id, task=task, card_message_id=consumed_mid,
            )
            return {"ok": False, "error": msg}
        msg = (
            "✅ 已确认并触发自进化/代码修改后台任务（pid "
            f"{pid}），完成后会把结果发回飞书。"
        )
        _record_consumed(
            token, action, "confirmed", stored_chat, msg,
            open_id=stored_open or open_id, task=task, card_message_id=consumed_mid,
        )
        return {"ok": True, "message": msg}
    if action == "revert_commit":
        res = _do_revert(str(payload.get("sha") or ""))
        _record_consumed(
            token, action, "confirmed", stored_chat,
            str(res.get("message") or res.get("error") or ""),
            open_id=stored_open or open_id, task=task, card_message_id=consumed_mid,
        )
        return res
    _record_consumed(
        token, action, "confirmed", stored_chat, f"未知动作: {action}",
        open_id=stored_open or open_id, task=task, card_message_id=consumed_mid,
    )
    return {"ok": False, "error": f"未知动作: {action}"}


def append_outbox(
    chat_id: str,
    text: str = "",
    card: dict | None = None,
    *,
    token: str = "",
    update_message_id: str = "",
    send_text: bool = False,
) -> None:
    """追加 outbox 条目。

    - 普通（无 update_message_id）：发送新卡片或文字（卡片失败时退回文字）
    - update_message_id：更新已有卡片为结果态；send_text=True 时同时发文字回执，
      更新失败则自动退回文字
    """
    if not chat_id and not update_message_id:
        return
    if not text and not card:
        return
    try:
        OUTBOX_FILE.parent.mkdir(parents=True, exist_ok=True)
        rec: dict[str, Any] = {"ts": _now_iso(), "chat_id": chat_id}
        if text:
            rec["text"] = text[:2800]
        if card:
            rec["card"] = card
        if token:
            rec["token"] = token
        if update_message_id:
            rec["update_message_id"] = update_message_id
        if send_text:
            rec["send_text"] = True
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with OUTBOX_FILE.open("a", encoding="utf-8") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            fh.write(line)
            fh.flush()
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass


def selftest() -> int:
    global PENDING_DIR, CONSUMED_DIR, AUDIT_LOG, OUTBOX_FILE, REQUEST_FILE
    global _spawn_evolve_runner, _write_request_file
    import tempfile
    import threading
    fails = 0

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal fails
        if not cond:
            fails += 1
        print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" — {detail}" if detail and not cond else ""))

    old_pending, old_consumed = PENDING_DIR, CONSUMED_DIR
    old_audit, old_outbox, old_request = AUDIT_LOG, OUTBOX_FILE, REQUEST_FILE
    old_spawn, old_write_req = _spawn_evolve_runner, _write_request_file
    with tempfile.TemporaryDirectory() as td:
        PENDING_DIR = Path(td) / "pending"
        CONSUMED_DIR = Path(td) / "consumed"
        AUDIT_LOG = Path(td) / "audit.log"
        OUTBOX_FILE = Path(td) / "outbox.jsonl"
        REQUEST_FILE = Path(td) / "auto-evolve.request"
        spawn_calls: list[tuple[str, str]] = []

        def fake_write_request(token: str, text: str, chat_id: str, open_id: str) -> None:
            REQUEST_FILE.write_text(json.dumps({"token": token, "text": text}), encoding="utf-8")

        def fake_spawn(chat_id: str, token: str, card_message_id: str = "") -> int:
            spawn_calls.append((token, card_message_id))
            return 4242

        _write_request_file = fake_write_request
        _spawn_evolve_runner = fake_spawn
        try:
            # 1) 创建 pending：一次性 token + 交互卡片 + 文字兜底
            p = create_pending(
                "evolve_request", "修一下测试", chat_id="oc_x", open_id="ou_owner"
            )
            check("create pending", p.get("ok") and len(p.get("token", "")) == 8, str(p))
            token = p["token"]
            check("pending file stored", (PENDING_DIR / f"{token}.json").exists())
            stored = json.loads((PENDING_DIR / f"{token}.json").read_text(encoding="utf-8"))
            check(
                "token binds task/expiry/operator",
                stored.get("open_id") == "ou_owner"
                and stored.get("task") == "修一下测试"
                and float(stored.get("expires_at") or 0) > time.time(),
                str(stored),
            )
            outbox_lines = OUTBOX_FILE.read_text(encoding="utf-8").splitlines()
            queued = json.loads(outbox_lines[-1]) if outbox_lines else {}
            card = queued.get("card") or {}
            buttons = [a for el in card.get("elements", []) if el.get("tag") == "action"
                       for a in el.get("actions", [])]
            vals = {b.get("value", {}).get("act"): b.get("value", {}).get("token") for b in buttons}
            check("confirm card queued", queued.get("chat_id") == "oc_x"
                  and bool(queued.get("text")) and vals == {"confirm": token, "cancel": token},
                  str(queued)[:300])

            # 2) 操作者绑定 / 来源绑定（防越权）
            wrong_op = confirm_pending(token, open_id="ou_intruder", chat_id="oc_x")
            check("operator mismatch rejected", not wrong_op.get("ok")
                  and "操作者不匹配" in wrong_op.get("error", ""), str(wrong_op))
            check("pending untouched after operator mismatch",
                  (PENDING_DIR / f"{token}.json").exists())
            bad = confirm_pending(token, open_id="ou_owner", chat_id="oc_other")
            check("chat mismatch rejected", not bad.get("ok") and "发起会话" in bad.get("error", ""))
            check("pending untouched after mismatch", (PENDING_DIR / f"{token}.json").exists())
            mid_tok = record_card_message(token, "om_card_1")
            check("card message id bound", mid_tok)
            forged_src = confirm_pending(
                token, open_id="ou_owner", chat_id="oc_x", card_message_id="om_other"
            )
            check("card source mismatch rejected", not forged_src.get("ok")
                  and "来源不匹配" in forged_src.get("error", ""), str(forged_src))
            check("pending untouched after source mismatch",
                  (PENDING_DIR / f"{token}.json").exists())
            # 取消（绑定操作者 + 卡片来源）
            wrong_cancel = cancel_pending(token, open_id="ou_intruder", chat_id="oc_x")
            check("cancel operator mismatch rejected", not wrong_cancel.get("ok"))
            c = cancel_pending(
                token, open_id="ou_owner", chat_id="oc_x", card_message_id="om_card_1"
            )
            check("cancel pending", c.get("ok"), str(c))
            c2 = cancel_pending(token, open_id="ou_owner", chat_id="oc_x")
            check("cancel idempotent miss", not c2.get("ok") and c2.get("already_processed"))
            # 取消后确认：必须拒绝且不执行
            after_cancel = confirm_pending(token, open_id="ou_owner", chat_id="oc_x")
            check("confirm after cancel rejected", not after_cancel.get("ok")
                  and "已被取消" in after_cancel.get("error", "")
                  and not any(t == token for t, _ in spawn_calls), str(after_cancel))

            # 3) 过期 token：拒绝 + 重复点击明确提示
            pe = create_pending(
                "evolve_request", "过期测试", chat_id="oc_x", open_id="ou_owner"
            )
            ep = PENDING_DIR / f"{pe['token']}.json"
            data = json.loads(ep.read_text(encoding="utf-8"))
            data["expires_at"] = time.time() - 1
            ep.write_text(json.dumps(data), encoding="utf-8")
            exp = confirm_pending(pe["token"], open_id="ou_owner", chat_id="oc_x")
            check("expired token rejected", not exp.get("ok") and "过期" in exp.get("error", ""), str(exp))
            exp2 = confirm_pending(pe["token"], open_id="ou_owner", chat_id="oc_x")
            check("expired repeat click explicit", not exp2.get("ok")
                  and exp2.get("already_processed")
                  and "已过期" in exp2.get("error", ""), str(exp2))
            check("expired token not executed", not any(t == pe["token"] for t, _ in spawn_calls))
            # 过期后取消同样拒绝
            pec = create_pending("evolve_request", "过期取消", chat_id="oc_x", open_id="ou_owner")
            epc = PENDING_DIR / f"{pec['token']}.json"
            dc = json.loads(epc.read_text(encoding="utf-8"))
            dc["expires_at"] = time.time() - 1
            epc.write_text(json.dumps(dc), encoding="utf-8")
            ec = cancel_pending(pec["token"], open_id="ou_owner", chat_id="oc_x")
            check("expired cancel rejected", not ec.get("ok") and "过期" in ec.get("error", ""))

            # 4) 确认 + 幂等（重复确认不二次触发）+ 并发竞态
            pc = create_pending(
                "evolve_request", "并发确认", chat_id="oc_x", open_id="ou_owner"
            )
            ctok = pc["token"]
            results: list[dict] = []

            def _click() -> None:
                results.append(
                    confirm_pending(ctok, open_id="ou_owner", chat_id="oc_x")
                )

            threads = [threading.Thread(target=_click) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            oks = [r for r in results if r.get("ok")]
            check("concurrent confirm executes once",
                  len(oks) == 1 and sum(1 for t, _ in spawn_calls if t == ctok) == 1,
                  f"oks={len(oks)} spawn={spawn_calls}")
            again = confirm_pending(ctok, open_id="ou_owner", chat_id="oc_x")
            check("duplicate confirm idempotent", not again.get("ok")
                  and again.get("already_processed")
                  and sum(1 for t, _ in spawn_calls if t == ctok) == 1, str(again))
            # 重复点击取消已确认 token：明确拒绝
            cancel_confirmed = cancel_pending(ctok, open_id="ou_owner", chat_id="oc_x")
            check("cancel after confirm rejected", not cancel_confirmed.get("ok")
                  and "已确认" in cancel_confirmed.get("error", ""), str(cancel_confirmed))

            # 5) 卡片回调签名/来源校验
            body = b'{"event":{"action":{}}}'
            ts, nonce, ek = "1700000000", "n0nce", "enc_key_test"
            good_sig = hashlib.sha256(
                (ts + nonce + ek).encode("utf-8") + body
            ).hexdigest()
            check("valid feishu signature", verify_feishu_signature(ts, nonce, ek, body, good_sig))
            check("forged feishu signature rejected",
                  not verify_feishu_signature(ts, nonce, ek, body, "0" * 64))
            cb = {
                "schema": "2.0",
                "header": {
                    "event_type": "card.action.trigger",
                    "app_id": "cli_app_test",
                    "token": "verify_tok",
                },
                "event": {
                    "operator": {"open_id": "ou_owner"},
                    "action": {"value": {"act": "confirm", "token": token}},
                    "context": {"open_chat_id": "oc_x", "open_message_id": "om_card_1"},
                },
            }
            ok_cb, why = verify_card_callback(
                cb, app_id="cli_app_test", verification_token="verify_tok"
            )
            check("callback auth valid", ok_cb, why)
            forged_tok = json.loads(json.dumps(cb))
            forged_tok["header"]["token"] = "bad_tok"
            ok_cb2, why2 = verify_card_callback(
                forged_tok, app_id="cli_app_test", verification_token="verify_tok"
            )
            check("forged verification token rejected",
                  not ok_cb2 and why2 == "invalid_verification_token", why2)
            wrong_app = json.loads(json.dumps(cb))
            wrong_app["header"]["app_id"] = "cli_other"
            ok_cb3, why3 = verify_card_callback(
                wrong_app, app_id="cli_app_test", verification_token="verify_tok"
            )
            check("wrong source app rejected",
                  not ok_cb3 and why3 == "app_id_mismatch", why3)
            sig_headers = {
                "X-Lark-Request-Timestamp": ts,
                "X-Lark-Request-Nonce": nonce,
                "X-Lark-Signature": good_sig,
            }
            ok_cb4, why4 = verify_card_callback(
                cb, app_id="cli_app_test", verification_token="verify_tok",
                encrypt_key=ek, signature_headers=sig_headers, raw_body=body,
            )
            check("callback http signature valid", ok_cb4, why4)
            bad_headers = {**sig_headers, "X-Lark-Signature": "f" * 64}
            ok_cb5, why5 = verify_card_callback(
                cb, app_id="cli_app_test", verification_token="verify_tok",
                encrypt_key=ek, signature_headers=bad_headers, raw_body=body,
            )
            check("callback forged signature rejected",
                  not ok_cb5 and why5 == "invalid_signature", why5)

            # 6) 结果卡片/outbox 更新
            rc = build_result_card("evolve_request", "修一下测试", token, "执行中", "正在执行", "blue")
            check("result card builder", rc.get("header", {}).get("template") == "blue")
            append_outbox(
                "oc_x", "done", card=build_result_card(
                    "evolve_request", "修一下测试", token, "成功", "done", "green"
                ),
                update_message_id="om_card_1", token=token, send_text=True,
            )
            last = json.loads(OUTBOX_FILE.read_text(encoding="utf-8").splitlines()[-1])
            check("outbox card update entry", last.get("update_message_id") == "om_card_1"
                  and last.get("send_text") is True and isinstance(last.get("card"), dict), str(last)[:200])

            bad_action = create_pending("shell", "rm -rf /")
            check("disallowed action", not bad_action.get("ok"))
            long_task = create_pending("evolve_request", "x" * 4001)
            check("oversized task rejected", not long_task.get("ok"))
            check("todo parser skips manual", parse_actionable_todos(
                "- [ ] auto thing\n- [ ] [需用户] thing\n- [ ] 实机验证 thing\n") == ["auto thing"])
            check("sha validation", not _SHA_RE.match("not-a-sha"))
        finally:
            PENDING_DIR, CONSUMED_DIR = old_pending, old_consumed
            AUDIT_LOG, OUTBOX_FILE, REQUEST_FILE = old_audit, old_outbox, old_request
            _spawn_evolve_runner, _write_request_file = old_spawn, old_write_req
    print(f"remote-ops selftest: {'PASS' if fails == 0 else f'{fails} FAIL'}")
    return 1 if fails else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="remote-ops CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("evolve-status")
    sub.add_parser("todos")
    pc = sub.add_parser("create-pending")
    pc.add_argument("--action", required=True, choices=ALLOWED_ACTIONS)
    pc.add_argument("--task", required=True)
    pc.add_argument("--chat-id", default="")
    pc.add_argument("--open-id", default="")
    sub.add_parser("selftest")
    args = ap.parse_args(argv)
    if args.cmd == "status":
        print(json.dumps(repo_status(), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "evolve-status":
        print(json.dumps(evolve_status(), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "todos":
        print(json.dumps(list_progress_todos(), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "create-pending":
        res = create_pending(
            args.action, args.task, args.chat_id, open_id=args.open_id
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1
    if args.cmd == "selftest":
        return selftest()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
