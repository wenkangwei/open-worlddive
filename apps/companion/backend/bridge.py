#!/usr/bin/env python3
"""Niji Phone local bridge: Android-facing HTTP + SSE over Claude Code.

Endpoints:
  GET  /v1/health
  GET  /v1/skills
  GET  /v1/sessions
  GET  /v1/knowledge          （工作台正式知识库：白名单目录 Markdown 索引）
  GET  /v1/knowledge/item     （工作台知识详情：frontmatter + 正文）
  GET  /v1/knowledge/asset    （工作台知识图片资产，受控白名单）
  POST /v1/sessions              {"title": "..."}
  POST /v1/chat                  {"session_id": "...", "text": "...", "skill": "..."}
  POST /v1/chat/stream           same body, SSE response
  GET  /v1/chat/stream?session_id=&text=&skill=   (SSE convenience)
  POST /v1/cancel                {"session_id": "..."}

Auth: if NIJI_BRIDGE_TOKEN is set, require X-Niji-Token.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse
import urllib.error
import urllib.request

from claude_code_backend import ClaudeCodeBackend, Event
from skill_metrics import TurnTracker

REPO = Path(__file__).resolve().parents[3]
# STT 引擎 canonical 在 media-voice skill（技能自包含红线）；bridge 复用同源
sys.path.insert(0, str(REPO / "skills" / "software" / "media-voice" / "scripts"))
sys.path.insert(0, str(REPO / "scripts"))
import stt_engine
from proxy_env import ensure_runtime_env

_SESSION_LOCKS: dict[str, threading.Lock] = {}
_SESSION_LOCKS_GUARD = threading.Lock()


def _session_lock(sid: str) -> threading.Lock:
    """同一 Niji 会话串行化（用户气泡消息与队列任务共用一个主会话时不并发跑两个 claude -p）。"""
    with _SESSION_LOCKS_GUARD:
        lk = _SESSION_LOCKS.get(sid)
        if lk is None:
            lk = threading.Lock()
            _SESSION_LOCKS[sid] = lk
        return lk


# --- SSE 心跳 / 无响应超时 / 卡死检测（P0-1）------------------------------------
def _env_num(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


SSE_HEARTBEAT_S = _env_num("NIJI_SSE_HEARTBEAT_S", 5.0)               # 静默期心跳间隔
STREAM_IDLE_TIMEOUT_S = _env_num("NIJI_STREAM_IDLE_TIMEOUT_S", 300.0)  # 后端无事件超时（<=0 关闭）
LOCK_WAIT_TIMEOUT_S = _env_num("NIJI_LOCK_WAIT_TIMEOUT_S", 120.0)      # 同会话等锁上限（<=0 关闭）
STALL_REPORT_S = _env_num("NIJI_STALL_REPORT_S", 300.0)                # /v1/busy stalled 阈值

_ACTIVITY_LOCK = threading.Lock()
_ACTIVITY: dict[str, dict] = {}


def _activity_start(sid: str, mode: str, source: str = "", skill: str | None = None) -> None:
    now = time.time()
    with _ACTIVITY_LOCK:
        _ACTIVITY[sid] = {
            "session_id": sid, "mode": mode, "source": source or "",
            "skill": skill or "", "started_at": now, "last_event_at": now,
            "last_heartbeat_at": now, "state": "running", "error": "",
        }


def _activity_update(sid: str, **fields) -> None:
    with _ACTIVITY_LOCK:
        rec = _ACTIVITY.get(sid)
        if rec is not None:
            rec.update(fields)


def _activity_touch(sid: str) -> None:
    _activity_update(sid, last_event_at=time.time())


def _activity_heartbeat(sid: str) -> None:
    _activity_update(sid, last_heartbeat_at=time.time())


def _activity_finish(sid: str) -> None:
    with _ACTIVITY_LOCK:
        _ACTIVITY.pop(sid, None)


def _activity_snapshot() -> list[dict]:
    now = time.time()
    out: list[dict] = []
    with _ACTIVITY_LOCK:
        for rec in _ACTIVITY.values():
            item = dict(rec)
            item["elapsed_s"] = round(now - rec["started_at"], 1)
            item["last_event_age_s"] = round(now - rec["last_event_at"], 1)
            item["last_heartbeat_age_s"] = round(now - rec["last_heartbeat_at"], 1)
            out.append(item)
    return sorted(out, key=lambda x: x["started_at"])


LATENCY_LOG = REPO / ".agent" / "data" / "logs" / "latency.jsonl"
_LATENCY_LOCK = threading.Lock()


def _log_latency(kind: str, **fields) -> None:
    """轻量耗时埋点：JSONL（只记时长/长度/ID，不记消息正文/私密内容）。"""
    rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "epoch_ms": int(time.time() * 1000),
           "kind": kind, **fields}
    try:
        LATENCY_LOG.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with _LATENCY_LOCK:
            with LATENCY_LOG.open("a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        pass


# --- 断线可续：turn 执行与 HTTP 连接解耦 --------------------------------------
# 设计：每个 user turn 由独立后台线程驱动 backend.chat_stream，事件累积在 _TurnJob.events；
# HTTP SSE handler 只是「订阅者」，手机掉线不会 cancel 后台任务。手机重连后带 from=已收事件序号
# 调 /v1/chat/attach 续传；turn 完成且未被手机确认前，结果落盘到 chat_pending/ 供重启/补发。
CHAT_PENDING_DIR = REPO / ".agent" / "data" / "runtime" / "chat_pending"
TURN_KEEP_S = _env_num("NIJI_TURN_KEEP_S", 6 * 3600.0)   # 完成未确认 turn 在内存保留时长
TURN_MAX_JOBS = 40


class _TurnJob:
    def __init__(self, sid: str, turn: str, text: str, skill: str | None, source: str):
        self.sid = sid
        self.turn = turn
        self.text = text
        self.skill = skill
        self.source = source
        self.t0 = time.monotonic()
        self.created_at = time.time()
        self.events: list[dict] = []
        self.done = False
        self.acked = False
        self.started = False
        self.final_text = ""
        self.error = ""
        self.finished_at = 0.0
        self.cond = threading.Condition()
        self.metric_turn = turn or f"auto-{int(time.time() * 1000)}-{threading.get_ident()}"
        self.tracker = TurnTracker(self.metric_turn, sid, source=source,
                                   skill=skill or "", backend="?")
        self.stats = {"first_event_ms": None, "first_delta_ms": None, "spawn_ms": None,
                      "chars": 0, "tool_calls": 0, "error": "", "done_seen": False,
                      "context_reset": None, "context_resets": None,
                      "context_reset_reason": "", "notice_sent": False, "handoff_chars": None,
                      "usage": None, "total_cost_usd": None, "duration_ms": None}

    def push(self, event: dict) -> None:
        with self.cond:
            self.events.append(event)
            self.cond.notify_all()

    def finish(self, error: str = "") -> None:
        with self.cond:
            if error and not self.error:
                self.error = error
            self.done = True
            self.finished_at = time.time()
            self.cond.notify_all()
        if self.turn:
            _save_pending(self)

    def mark_acked(self) -> None:
        with self.cond:
            if self.acked:
                return
            self.acked = True
        if self.sid:
            _clear_pending(self.sid, self.turn)

    def public_info(self) -> dict:
        with self.cond:
            return {"session_id": self.sid, "turn": self.turn, "done": self.done,
                    "seq": len(self.events), "final_text": self.final_text,
                    "error": self.error, "created_at": self.created_at,
                    "finished_at": self.finished_at, "acked": self.acked}


_TURN_LOCK = threading.Lock()
_TURN_ACTIVE: dict[str, _TurnJob] = {}      # sid -> 最新 turn（运行中或已完成未确认）
_TURN_BY_ID: dict[str, _TurnJob] = {}       # turn -> job（幂等重发/按 turn 续传）


def _pending_file(sid: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", sid or "default")
    return CHAT_PENDING_DIR / f"{safe}.json"


def _save_pending(job: _TurnJob) -> None:
    try:
        CHAT_PENDING_DIR.mkdir(parents=True, exist_ok=True)
        info = job.public_info()
        info["events"] = list(job.events)
        tmp = _pending_file(job.sid).with_suffix(".tmp")
        tmp.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_pending_file(job.sid))
    except Exception:
        pass


def _clear_pending(sid: str, turn: str = "") -> None:
    try:
        f = _pending_file(sid)
        if turn and f.is_file():
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                if data.get("turn") and data.get("turn") != turn:
                    return   # 文件里是更新的 turn，别误删
            except Exception:
                pass
        if f.is_file():
            f.unlink()
    except Exception:
        pass


def _load_pending_job(sid: str, turn: str = "", turn_only: bool = False) -> _TurnJob | None:
    """内存里没有时，从 chat_pending 文件恢复（bridge 重启后仍可补发）。"""
    f = _pending_file(sid)
    if not f.is_file():
        return None
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None
    ft = str(data.get("turn") or "")
    if turn_only and turn and ft != turn:
        return None
    if turn and ft and ft != turn and not turn_only:
        return None
    job = _TurnJob(sid, ft or turn, "", None, "niji")
    job.events = list(data.get("events") or [])
    job.done = bool(data.get("done"))
    job.final_text = str(data.get("final_text") or "")
    job.error = str(data.get("error") or "")
    job.created_at = float(data.get("created_at") or time.time())
    job.finished_at = float(data.get("finished_at") or 0.0)
    return job


def _prune_jobs() -> None:
    now = time.time()
    # 已完成 turn 在内存里留 TURN_KEEP_S 供幂等重发/续传命中；pending 文件单独在 ack 时删
    stale = [t for t, j in _TURN_BY_ID.items()
             if j.done and now - j.finished_at > TURN_KEEP_S]
    for t in stale:
        _TURN_BY_ID.pop(t, None)
    if len(_TURN_BY_ID) > TURN_MAX_JOBS:
        for t in sorted(_TURN_BY_ID, key=lambda x: _TURN_BY_ID[x].created_at)[:len(_TURN_BY_ID) - TURN_MAX_JOBS]:
            _TURN_BY_ID.pop(t, None)
    for sid, j in list(_TURN_ACTIVE.items()):
        if j.done and now - j.finished_at > TURN_KEEP_S:
            _TURN_ACTIVE.pop(sid, None)


def _find_job(sid: str, turn: str = "") -> _TurnJob | None:
    _prune_jobs()
    with _TURN_LOCK:
        if turn:
            j = _TURN_BY_ID.get(turn)
            if j is not None and (not sid or j.sid == sid):
                return j
        else:
            j = _TURN_ACTIVE.get(sid)
            if j is not None:
                return j
    return _load_pending_job(sid, turn, turn_only=bool(turn))


def _launch_turn_job(backend, sid: str, text: str, skill: str | None, turn: str,
                     source: str) -> _TurnJob:
    """幂等：同一个 turn 重发（手机重连后补发/重试）直接复用已有 job，不重复跑。"""
    _prune_jobs()
    turn = (turn or "").strip()
    with _TURN_LOCK:
        if turn:
            existing = _TURN_BY_ID.get(turn)
            if existing is not None and existing.sid == sid:
                return existing
        if not turn:
            turn = f"auto-{int(time.time() * 1000)}-{threading.get_ident()}"
        job = _TurnJob(sid, turn, text, skill, source)
        job.tracker = TurnTracker(job.metric_turn, sid, source=source,
                                  skill=skill or "", backend=getattr(backend, "name", "?"))
        _TURN_ACTIVE[sid] = job
        _TURN_BY_ID[turn] = job
    t = threading.Thread(target=_run_turn_job, args=(backend, job), daemon=True,
                         name=f"turn-{turn[:12]}")
    t.start()
    return job


def _run_turn_job(backend, job: _TurnJob) -> None:
    sid, text, skill = job.sid, job.text, job.skill
    stats = job.stats
    tracker = job.tracker
    t0 = job.t0
    lk = _session_lock(sid)
    acquired = False
    lock_error = ""
    wait_t0 = time.monotonic()
    while not lk.acquire(timeout=0.5):
        if LOCK_WAIT_TIMEOUT_S > 0 and time.monotonic() - wait_t0 >= LOCK_WAIT_TIMEOUT_S:
            lock_error = f"session_busy_timeout after {round(time.monotonic() - wait_t0)}s"
            break
    else:
        acquired = True
    with job.cond:
        job.started = acquired
        job.cond.notify_all()
    if lock_error:
        # 会话忙被拒收的消息也留底，后续轮换/交接摘要能带上，用户不用靠重发
        try:
            if hasattr(backend, "note_unanswered"):
                backend.note_unanswered(sid, text)
        except Exception:
            pass
        job.push({"type": "error", "session_id": sid, "turn": job.turn,
                  "message": f"{lock_error}: 会话仍在执行"})
        stats["error"] = lock_error
        job.finish(lock_error)
        return

    async def drive() -> None:
        agen = None
        try:
            _activity_start(sid, "stream", source=job.source, skill=skill)
            try:
                agen = backend.chat_stream(sid, text, skill)
                ait = agen.__aiter__()
                while True:
                    try:
                        if STREAM_IDLE_TIMEOUT_S > 0:
                            ev = await asyncio.wait_for(ait.__anext__(), timeout=STREAM_IDLE_TIMEOUT_S)
                        else:
                            ev = await ait.__anext__()
                    except StopAsyncIteration:
                        break
                    except asyncio.TimeoutError:
                        stats["error"] = f"backend_idle_timeout after {round(STREAM_IDLE_TIMEOUT_S)}s"
                        _activity_update(sid, state="idle_timeout")
                        job.push({"type": "error", "session_id": sid, "turn": job.turn,
                                  "message": f"{stats['error']}: {round(STREAM_IDLE_TIMEOUT_S)}s 无响应，已自动取消"})
                        try:
                            await backend.cancel(sid)
                        except Exception:
                            pass
                        break
                    _activity_touch(sid)
                    now_ms = round((time.monotonic() - t0) * 1000)
                    if stats["first_event_ms"] is None:
                        stats["first_event_ms"] = now_ms
                    if ev.type == "heartbeat":
                        continue   # 连接层心跳由 SSE handler 自己发，不进事件缓冲
                    if ev.type == "timing":
                        stats["spawn_ms"] = ev.data.get("spawn_ms")
                        if "context_reset" in ev.data:
                            stats["context_reset"] = ev.data.get("context_reset")
                            stats["context_resets"] = ev.data.get("context_resets")
                            stats["context_reset_reason"] = ev.data.get("context_reset_reason") or ""
                            stats["handoff_chars"] = ev.data.get("handoff_chars")
                            if ev.data.get("context_reset") and not stats["notice_sent"]:
                                notice = str(ev.data.get("context_notice") or "").strip()
                                if notice:
                                    stats["notice_sent"] = True
                                    job.push({"type": "notice", "text": notice,
                                              "reason": stats["context_reset_reason"]})
                        continue
                    if ev.type == "notice":
                        stats["notice_sent"] = True
                    elif ev.type == "delta":
                        if stats["first_delta_ms"] is None:
                            stats["first_delta_ms"] = now_ms
                        chunk = str(ev.data.get("text") or "")
                        stats["chars"] += len(chunk)
                        job.final_text += chunk
                    elif ev.type == "tool_call":
                        stats["tool_calls"] += 1
                        tracker.on_tool_call(ev.data, now_ms)
                    elif ev.type == "tool_result":
                        tracker.on_tool_result(ev.data, now_ms)
                    elif ev.type == "done":
                        stats["done_seen"] = True
                        if isinstance(ev.data.get("usage"), dict):
                            stats["usage"] = ev.data.get("usage")
                        stats["total_cost_usd"] = ev.data.get("total_cost_usd")
                        stats["duration_ms"] = ev.data.get("duration_ms")
                        ft = ev.data.get("text")
                        if isinstance(ft, str) and ft:
                            job.final_text = ft
                    elif ev.type == "error":
                        msg = str(ev.data.get("message") or "")[:200]
                        stats["error"] = msg
                        job.error = stats["error"]
                    job.push(ev.to_dict())
            finally:
                # 仅当迭代提前中断时才真正关闭生成器（已完成轮 turn_future 已自行清理）
                if agen is not None:
                    try:
                        await agen.aclose()
                    except Exception:
                        pass
        except Exception as e:
            stats["error"] = f"{type(e).__name__}: {e}"[:200]
            job.push({"type": "error", "session_id": sid, "turn": job.turn,
                      "message": stats["error"]})

    try:
        asyncio.run(drive())
    except Exception as e:
        stats["error"] = stats["error"] or f"{type(e).__name__}: {e}"[:200]
        job.push({"type": "error", "session_id": sid, "turn": job.turn,
                  "message": stats["error"]})
    finally:
        if acquired:
            try:
                lk.release()
            except RuntimeError:
                pass
            _activity_finish(sid)
        err = stats["error"]
        if err:
            status = "timeout" if "timeout" in err else "error"
        elif stats["done_seen"]:
            status = "done"
        else:
            status = "incomplete"
        tracker.finish(status, done=stats["done_seen"], error=err,
                       duration_ms=round((time.monotonic() - t0) * 1000))
        _log_latency("chat_turn", turn=job.turn, session_id=sid, text_len=len(text or ""),
                     skill=skill or "", backend=getattr(backend, "name", "?"),
                     mode="stream", spawn_ms=stats["spawn_ms"],
                     context_reset=stats["context_reset"],
                     context_reset_reason=stats["context_reset_reason"],
                     handoff_chars=stats["handoff_chars"],
                     context_resets=stats["context_resets"],
                     first_event_ms=stats["first_event_ms"],
                     first_delta_ms=stats["first_delta_ms"],
                     done_ms=round((time.monotonic() - t0) * 1000),
                     chars=stats["chars"], tool_calls=stats["tool_calls"],
                     usage=stats["usage"], total_cost_usd=stats["total_cost_usd"],
                     sdk_duration_ms=stats["duration_ms"],
                     done=stats["done_seen"], error=stats["error"])
        job.finish(err)


INBOX_RAW = REPO / "knowledge" / "inbox" / "raw"
ADB_BIN = REPO / "vendor" / "android-platform-tools" / "platform-tools" / "adb"
# 手机地址会变（LAN DHCP 192.168.1.20→.15；Tailscale 100.64.0.1 较稳定）。
# NIJI_PHONE_ADB_SERIAL 支持逗号分隔多个串口；都失败再走 PocketMCP 截图兜底。
ADB_SERIAL_DEFAULTS = ["100.64.0.1:5555", "192.168.1.10:5555", "192.168.1.20:5555"]
POCKETMCP_KEY_FILE = REPO / ".agent" / "pocketmcp.key"
POCKETMCP_URL_DEFAULTS = [
    "http://niji-phone:8080/mcp",
    "http://mar-lx3a:8080/mcp", "http://100.64.0.1:8080/mcp",
    "http://192.168.1.10:8080/mcp", "http://192.168.1.20:8080/mcp",
]


def _adb_serials() -> list[str]:
    cands: list[str] = []
    env_raw = os.environ.get("NIJI_PHONE_ADB_SERIAL", "")
    for s in env_raw.replace(" ", ",").split(","):
        s = s.strip()
        if s and s not in cands:
            cands.append(s)
    # 已在线设备优先（watchdog 可能已连上）
    try:
        out = subprocess.run([str(ADB_BIN), "devices"], capture_output=True, text=True, timeout=8)
        for line in (out.stdout or "").splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device" and parts[0] not in cands:
                cands.append(parts[0])
    except (OSError, subprocess.TimeoutExpired):
        pass
    for s in ADB_SERIAL_DEFAULTS:
        if s not in cands:
            cands.append(s)
    return cands


def _adb_screencap() -> bytes | None:
    """adb 截当前手机屏（PNG bytes）；多串口/多网络逐试，失败 None。"""
    if not ADB_BIN.exists():
        return None
    for serial in _adb_serials():
        try:
            subprocess.run([str(ADB_BIN), "connect", serial], capture_output=True,
                           timeout=8, text=True)
            out = subprocess.run(
                [str(ADB_BIN), "-s", serial, "exec-out", "screencap", "-p"],
                capture_output=True, timeout=25,
            )
            png = out.stdout or b""
            if out.returncode == 0 and png.startswith(b"\x89PNG") and len(png) >= 1000:
                return png
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


def _pocketmcp_screencap() -> bytes | None:
    """兜底：直接调手机 PocketMCP 的 take_screenshot（Tailscale HTTP，不依赖 adb）。"""
    key = os.environ.get("POCKETMCP_KEY", "")
    if not key and POCKETMCP_KEY_FILE.exists():
        key = POCKETMCP_KEY_FILE.read_text(encoding="utf-8").strip()
    if not key:
        return None
    urls = [u.strip().rstrip("/") for u in
            os.environ.get("POCKETMCP_URL", "").split(",") if u.strip()]
    urls += POCKETMCP_URL_DEFAULTS
    payload = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "take_screenshot", "arguments": {"format": "png"}},
    }).encode("utf-8")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 绕开 http_proxy 劫持
    seen: set[str] = set()
    for url in urls:
        if url in seen:
            continue
        seen.add(url)
        req = urllib.request.Request(
            url if url.endswith("/mcp") else f"{url}/mcp", data=payload, method="POST",
            headers={"Content-Type": "application/json", "X-API-Key": key},
        )
        try:
            with opener.open(req, timeout=40) as resp:
                r = json.loads(resp.read().decode("utf-8"))
        except Exception:
            continue
        content = ((r.get("result") or {}).get("content")) or []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "image" and block.get("data"):
                try:
                    png = base64.b64decode(block["data"])
                except Exception:
                    continue
                if png.startswith(b"\x89PNG") and len(png) >= 1000:
                    return png
    return None


def _phone_screencap() -> bytes | None:
    return _adb_screencap() or _pocketmcp_screencap()


def capture_phone_screen(name: str) -> str | None:
    """截当前手机屏 → knowledge/inbox/raw/assets/<name>.png（返回仓库相对路径）。"""
    png = _phone_screencap()
    if not png:
        return None
    assets = INBOX_RAW / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    rel = f"knowledge/inbox/raw/assets/{name}.png"
    (REPO / rel).write_bytes(png)
    return rel


_shot_counter = 0


def capture_shot_now() -> str | None:
    """手机滚动采集时逐屏调用：存 assets/shot-<stamp>-<n>.png（仓库相对路径）。"""
    global _shot_counter
    _shot_counter += 1
    name = f"shot-{time.strftime('%Y%m%d-%H%M%S')}-{_shot_counter:02d}"
    return capture_phone_screen(name)


def stitch_long_screenshot(abs_paths: list[str], out_path: Path) -> bool:
    """多屏截图拼成长图（去状态栏/导航栏 + 行签名找重叠）。缺 PIL 则失败返回 False。"""
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return False
    try:
        raw_imgs = []
        for p in abs_paths:
            im = Image.open(p).convert("RGB")
            raw_imgs.append(im)
        if len(raw_imgs) < 2:
            return False
        W = min(im.width for im in raw_imgs)
        H = min(im.height for im in raw_imgs)
        if W < 100 or H < 200:
            return False
        # 固定裁掉顶部状态栏与底部导航栏（按设备分辨率比例；1080x2312 实测）
        top = int(H * 0.045)
        bottom = int(H * 0.065)
        contents = []
        for im in raw_imgs:
            if im.size != (W, H):
                im = im.resize((W, H))
            arr = np.asarray(im)[top:H - bottom, :, :]
            contents.append(arr)

        def row_sig(a: np.ndarray) -> np.ndarray:
            # 每行缩到 54 列灰度均值，抗微小压缩差
            g = a.astype(np.float32).mean(axis=2)
            cols = 54
            step = max(1, g.shape[1] // cols)
            g = g[:, :step * cols].reshape(g.shape[0], cols, step).mean(axis=2)
            return g

        result_parts = [contents[0]]
        prev_sig = row_sig(contents[0])
        for nxt in contents[1:]:
            nxt_sig = row_sig(nxt)
            hc = prev_sig.shape[0]
            strip_h = min(48, hc, nxt_sig.shape[0])
            if strip_h < 8:
                result_parts.append(nxt)
                prev_sig = row_sig(nxt)
                continue
            strip = nxt_sig[:strip_h]
            best_pos, best_diff = None, 1e9
            # 在上一张里找与下一张顶部条带最匹配的行位置
            for pos in range(0, hc - strip_h + 1, 2):
                d = float(np.abs(prev_sig[pos:pos + strip_h] - strip).mean())
                if d < best_diff:
                    best_diff, best_pos = d, pos
            if best_pos is not None and best_diff < 6.0:
                overlap = hc - best_pos
                # 重叠太短（<40 行）视为没匹配上，整屏拼接
                if overlap >= 40:
                    result_parts.append(nxt[overlap:])
                    # 拼完后的整体签名（末段用于下一次匹配）
                    tail = np.concatenate([prev_sig, row_sig(nxt[overlap:])], axis=0) if nxt[overlap:].size else prev_sig
                    prev_sig = tail[-hc:]
                    continue
            result_parts.append(nxt)
            prev_sig = nxt_sig
        full = np.concatenate(result_parts, axis=0)
        if full.shape[0] < 50:
            return False
        Image.fromarray(full).save(out_path, optimize=True)
        return out_path.exists() and out_path.stat().st_size > 1000
    except Exception:
        return False


INBOX_ORGANIZED = REPO / "knowledge/inbox/organized"
INBOX_ASSETS = INBOX_RAW / "assets"
_ASSET_PREFIX = "knowledge/inbox/raw/assets/"


def _parse_fm(md: str) -> tuple[dict, str]:
    """极简 frontmatter 解析（key: value，支持 [a, b] 标签与引号）。"""
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?", md, re.S)
    if not m:
        return {}, md
    meta: dict[str, object] = {}
    for line in m.group(1).splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        if v.startswith("[") and v.endswith("]"):
            meta[k] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip()]
        else:
            meta[k] = v
    return meta, md[m.end():]


def _norm_image(raw: object) -> str | None:
    s = str(raw or "").strip()
    if not s:
        return None
    if s.startswith("knowledge/"):
        return s if (REPO / s).exists() else None
    if s.startswith("assets/"):
        rel = "knowledge/inbox/raw/" + s
        return rel if (REPO / rel).exists() else None
    if s.startswith("raw/assets/"):
        rel = "knowledge/inbox/" + s
        return rel if (REPO / rel).exists() else None
    return s if (REPO / s).exists() else None



# --- 工作台正式知识库（canonical knowledge/，供 Niji Phone Knowledge 页展示） -----
# 与手机收藏（knowledge/inbox/）分开：只用白名单目录 + .md，禁止 path 穿越与隐藏目录。
KNOWLEDGE_DIR = REPO / "knowledge"
KNOWLEDGE_PUBLIC_ROOTS = (
    "knowledge/demo",
    "knowledge/kb",
    "knowledge/blogger",
    "knowledge/marketing",
    "knowledge/video-craft",
    "knowledge/opensource",
    "knowledge/growth",
    "knowledge/pm",
    "knowledge/persona",
    "knowledge/orgs",
)
KNOWLEDGE_ROOT_FILES = ("knowledge/README.md", "knowledge/reuse-library.md")
KNOWLEDGE_CATEGORY_LABELS = {
    "knowledge/kb/cases": "难点案例",
    "knowledge/kb": "知识库",
    "knowledge/blogger/research": "调研笔记",
    "knowledge/blogger": "博主运营",
    "knowledge/marketing": "营销运营",
    "knowledge/video-craft/prompts": "提示词库",
    "knowledge/video-craft/terms": "术语库",
    "knowledge/video-craft/research": "视频创作调研",
    "knowledge/video-craft": "视频创作",
    "knowledge/opensource": "开源社区",
    "knowledge/growth/papers": "论文笔记",
    "knowledge/growth": "个人成长",
    "knowledge/pm": "项目管理",
    "knowledge/persona": "角色设定",
    "knowledge/orgs": "世界实体",
    "knowledge/demo": "示例知识",
}
_KNOWLEDGE_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def _knowledge_category(rel: str) -> str:
    for prefix in sorted(KNOWLEDGE_CATEGORY_LABELS, key=len, reverse=True):
        if rel == prefix or rel.startswith(prefix + "/"):
            return KNOWLEDGE_CATEGORY_LABELS[prefix]
    return "基础"


def _knowledge_resolve(rel: str, *, allow_non_md: bool = False) -> Path | None:
    """校验 repo 相对路径是否在工作台知识库白名单内，返回解析后的绝对路径。"""
    rel = str(rel or "").strip().replace("\\", "/")
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        return None
    if rel in KNOWLEDGE_ROOT_FILES:
        root = KNOWLEDGE_DIR
    elif any(rel.startswith(r + "/") for r in KNOWLEDGE_PUBLIC_ROOTS):
        root = REPO / next(r for r in KNOWLEDGE_PUBLIC_ROOTS if rel.startswith(r + "/"))
    else:
        return None
    if "\\" in rel or any(part.startswith(".") for part in rel.split("/")):
        return None
    if not allow_non_md and not rel.endswith(".md"):
        return None
    try:
        cand = (REPO / rel).resolve()
        rootp = root.resolve()
    except OSError:
        return None
    if cand != rootp and rootp not in cand.parents:
        return None
    return cand


def _md_summary(text: str, limit: int = 140) -> str:
    s = re.sub(r"```.*?```", " ", text, flags=re.S)
    s = re.sub(r"!\[[^]]*\]\([^)]+\)", " ", s)
    s = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"^\s{0,3}(#{1,6}|[-*+]|\d+[.)])\s+", "", s, flags=re.M)
    s = re.sub(r"[>*_`~|]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit].strip()


def _knowledge_meta(rel: str, path: Path) -> tuple[dict, str, float] | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    meta, body = _parse_fm(text)
    if str(meta.get("app_visible", "")).lower() == "false" or str(meta.get("private", "")).lower() == "true" \
            or str(meta.get("visibility", "")).lower() == "private":
        return None
    title = str(meta.get("title") or "").strip()
    if not title:
        hm = re.search(r"^#\s+(.+?)\s*$", body, flags=re.M)
        title = hm.group(1).strip() if hm else path.stem
    raw_tags = meta.get("tags")
    if isinstance(raw_tags, list):
        tags = [str(t).strip() for t in raw_tags if str(t).strip()]
    elif raw_tags:
        tags = [t.strip() for t in re.split(r"[,，\s]+", str(raw_tags)) if t.strip()]
    else:
        tags = []
    summary = str(meta.get("summary") or meta.get("description") or "").strip() or _md_summary(body)
    mtime = path.stat().st_mtime
    date = str(meta.get("date") or meta.get("updated") or meta.get("created") or "").strip()
    if not date:
        date = time.strftime("%Y-%m-%d", time.localtime(mtime))
    item = {
        "id": rel,
        "source": "workbench",
        "title": title,
        "category": _knowledge_category(rel),
        "kind": str(meta.get("type") or "").strip(),
        "status": str(meta.get("status") or "").strip(),
        "date": date,
        "updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime)),
        "tags": tags,
        "summary": summary,
        "excerpt": summary,
        "path": rel,
        "provenance": str(meta.get("source") or "").strip(),
    }
    return item, body.strip(), mtime


def _knowledge_files() -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for rel in KNOWLEDGE_ROOT_FILES:
        p = _knowledge_resolve(rel)
        if p and p.is_file():
            out.append((rel, p)); seen.add(rel)
    for root in KNOWLEDGE_PUBLIC_ROOTS:
        d = REPO / root
        if not d.exists():
            continue
        for p in sorted(d.rglob("*.md")):
            if not p.is_file():
                continue
            rel = p.relative_to(REPO).as_posix()
            # 跳过模板/草稿/隐藏文件
            if p.name.startswith(("_", ".")) or "/." in rel:
                continue
            if rel in seen:
                continue
            rp = _knowledge_resolve(rel)
            if rp is None:
                continue
            seen.add(rel); out.append((rel, rp))
    return out


def knowledge_list(limit: int = 200, q: str = "", category: str = "") -> dict:
    items: list[dict] = []
    body_text: dict[str, str] = {}
    for rel, path in _knowledge_files():
        res = _knowledge_meta(rel, path)
        if res is None:
            continue
        meta, body, mtime = res
        meta["_mtime"] = mtime
        items.append(meta)
        body_text[rel] = body
    cats: dict[str, int] = {}
    for it in items:
        cats[it["category"]] = cats.get(it["category"], 0) + 1
    qn = (q or "").strip().lower()
    cat = (category or "").strip()
    filtered: list[dict] = []
    for it in items:
        if cat and it["category"] != cat:
            continue
        if qn:
            hay = " ".join([it["title"], " ".join(it["tags"]), it["summary"],
                            body_text.get(it["id"], "")]).lower()
            if qn not in hay:
                continue
        filtered.append(it)
    filtered.sort(key=lambda x: x.get("_mtime", 0), reverse=True)
    try:
        lim = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        lim = 200
    for it in filtered:
        it.pop("_mtime", None)
    return {"items": filtered[:lim], "total": len(filtered), "categories": cats}


def knowledge_item(rel: str) -> dict | None:
    path = _knowledge_resolve(rel)
    if path is None or not path.is_file():
        return None
    res = _knowledge_meta(rel, path)
    if res is None:
        return None
    meta, body, _ = res
    meta["body"] = body
    meta["word_count"] = len(body)
    return meta


def knowledge_asset(rel: str) -> tuple[bytes, str] | None:
    rel = str(rel or "").strip().replace("\\", "/")
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        return None
    if rel.startswith("knowledge/inbox/"):
        return None
    if any(part.startswith(".") for part in rel.split("/")):
        return None
    if not rel.startswith("knowledge/"):
        return None
    try:
        cand = (REPO / rel).resolve()
        rootp = KNOWLEDGE_DIR.resolve()
    except OSError:
        return None
    if rootp not in cand.parents:
        return None
    ctype = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
             ".webp": "image/webp", ".gif": "image/gif"}.get(cand.suffix.lower())
    if not ctype or not cand.is_file():
        return None
    try:
        if cand.stat().st_size > 8 * 1024 * 1024:
            return None
        return cand.read_bytes(), ctype
    except OSError:
        return None


def _inbox_item_meta(raw_path: Path) -> dict:
    stem = raw_path.stem
    raw_text = raw_path.read_text(encoding="utf-8", errors="replace")
    rmeta, rbody = _parse_fm(raw_text)
    note_path = INBOX_ORGANIZED / f"{stem}-note.md"
    nmeta: dict = {}
    nbody = ""
    if note_path.exists():
        nmeta, nbody = _parse_fm(note_path.read_text(encoding="utf-8", errors="replace"))
    title = str(nmeta.get("title") or rmeta.get("page_title") or "").strip()
    if not title:
        first_line = next((ln.strip() for ln in rbody.splitlines() if ln.strip() and not ln.startswith("#")), "")
        title = first_line[:60] or stem
    image = _norm_image(nmeta.get("image") or rmeta.get("image"))
    capture = "网页全文" if "## 页面全文" in rbody else ("滚动截屏" if image and "截图" in rbody else ("截图" if image else "文本"))
    excerpt = re.sub(r"\s+", " ", rbody.split("## 页面全文")[0]).strip()[:100]
    return {
        "id": stem,
        "raw_stem": stem,
        "note_stem": note_path.stem if note_path.exists() else None,
        "title": title,
        "source_app": str(rmeta.get("source_app") or nmeta.get("source") or ""),
        "collected_at": str(rmeta.get("collected_at") or nmeta.get("collected") or ""),
        "url": str(rmeta.get("url") or nmeta.get("url") or ""),
        "image": image,
        "has_image": bool(image),
        "feishu_url": str(nmeta.get("feishu_url") or ""),
        "has_note": note_path.exists(),
        "tags": nmeta.get("tags") if isinstance(nmeta.get("tags"), list) else [],
        "capture": capture,
        "excerpt": excerpt,
        "mtime": raw_path.stat().st_mtime,
    }


def inbox_list(limit: int = 100) -> list[dict]:
    if not INBOX_RAW.exists():
        return []
    paths = sorted(INBOX_RAW.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    items = []
    for p in paths[: max(1, min(limit, 300))]:
        try:
            meta = _inbox_item_meta(p)
            meta.pop("mtime", None)
            items.append(meta)
        except Exception:
            continue
    return items


def inbox_item(stem: str) -> dict | None:
    if not re.match(r"^[0-9A-Za-z一-鿿._-]+$", stem or ""):
        return None
    raw_path = INBOX_RAW / f"{stem}.md"
    if not raw_path.exists():
        return None
    meta = _inbox_item_meta(raw_path)
    raw_text = raw_path.read_text(encoding="utf-8", errors="replace")
    _, raw_body = _parse_fm(raw_text)
    note_path = INBOX_ORGANIZED / f"{stem}-note.md"
    note_body = ""
    if note_path.exists():
        _, note_body = _parse_fm(note_path.read_text(encoding="utf-8", errors="replace"))
    meta.pop("mtime", None)
    meta["raw"] = raw_body.strip()
    meta["note"] = note_body.strip()
    return meta


def _query_token(query: str) -> str | None:
    """从 URL 查询串取 token（浏览器下载 APK 场景无法带 header）。"""
    try:
        return parse_qs(query).get("token", [None])[0]
    except Exception:
        return None


def _slug(text: str, limit: int = 24) -> str:
    """标题 slug：取首个可读片段，非中英数字符折叠为 '-'。"""
    seg = re.sub(r"\s+", " ", (text or "").strip())[:limit].strip()
    slug = re.sub(r"[^0-9A-Za-z一-鿿]+", "-", seg).strip("-")
    return slug or "untitled"


def _spawn_organizer(raw_path: Path, source: str, url: str) -> None:
    """异步起一个带文件工具的 claude 整理任务：raw → knowledge/inbox/ 正式笔记。

    与对话 agent 分开（对话 agent 的文件工具全部禁用，见 claude_code_backend），
    这里显式授予 Read/Write/Glob/Grep/WebFetch，prompt 把范围锁死在 knowledge/inbox。
    """
    prompt = (
        f"读取 {raw_path}（一篇从手机收藏的原始内容），整理成一篇知识库笔记：\n"
        "1) 提炼标题、3-6 条要点、值得记住的细节；保留原文中关键数据的准确性；\n"
        "2) 若 raw 里有「## 页面全文（PC 抓取）」段落，优先基于该全文整理；"
        "若没有全文且含正文链接（url），可用 WebFetch 补抓原文全文，抓不到就基于给定文本整理；\n"
        "3) 若 raw 有 image: 字段，可用 Read 工具查看该截图（路径相对仓库根；"
        "若图片可读，在笔记里写 1-2 句画面说明；读不了就跳过，不要编造画面内容）；\n"
        f"4) 写入 {REPO}/knowledge/inbox/organized/ 目录，文件名 "
        f"{raw_path.stem}-note.md，frontmatter 含 title/source/url/collected/tags；"
        "若 raw 有 image: 字段，笔记 frontmatter 保留相同的 image 值（相对仓库根路径）；\n"
        "5) 不要改动 raw/ 下任何文件，不要写其他目录。完成后只回复最终笔记路径。"
    )
    try:
        subprocess.Popen(
            [
                "claude", "-p", prompt,
                "--allowedTools", "Read,Write,Glob,Grep,WebFetch",
                "--output-format", "text",
            ],
            cwd=str(REPO),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={**os.environ, "NO_PROXY": "127.0.0.1,localhost"},
        )
    except OSError:
        pass  # 整理失败不影响采集落盘；raw 永远在，可重跑

# --- TTS 文本清洗：agent 回复是「给人看的」，朗读要的是「给人听的」 -------------

_TTS_EMOJI = re.compile(
    "["
    "\U0001F000-\U0001FAFF"   # emoji 主区
    "\U00002600-\U000027BF"   # 杂项符号（含 ♥☆ 等）
    "\U0001F1E6-\U0001F1FF"   # 旗帜
    "\U00002B00-\U00002BFF"   # 箭头/星号补充
    "\U0000FE00-\U0000FE0F"   # 变体选择符
    "]+",
)
_TTS_RESIDUE = re.compile(r"[*#_~|>`<\[\]{}()\\/@$^=]+")
_TTS_LINK = re.compile(r"https?://\S+")
_TTS_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_TTS_BOLD = re.compile(r"\*{1,2}([^*]*)\*{1,2}")
_TTS_UNDER = re.compile(r"_{1,2}([^_]*)_{1,2}")


def tts_clean(text: str) -> str:
    """把展示型回复清洗成朗读型文本：去 markdown/emoji/符号，保留语义内容。"""
    s = re.sub(r"```.*?```", "代码部分就不念啦。", text, flags=re.S)
    s = re.sub(r"`([^`]*)`", r"\1", s)          # 行内代码保留内容
    s = _TTS_MD_LINK.sub(r"\1", s)              # [文字](链接) → 文字
    s = _TTS_LINK.sub("", s)                    # 裸链接不念
    s = re.sub(r"^\s*#{1,6}\s*", "", s, flags=re.M)      # 标题井号
    s = re.sub(r"^\s*[-*+]\s+", "", s, flags=re.M)       # 列表符号
    s = re.sub(r"^\s*\d+[.、)]\s*", "", s, flags=re.M)   # 有序列表→直接念内容
    s = _TTS_BOLD.sub(r"\1", s)
    s = _TTS_UNDER.sub(r"\1", s)
    s = s.replace("→", "，也就是，").replace("←", "，反过来，")
    s = _TTS_EMOJI.sub("", s)                   # ♪ emoji 装饰全去
    s = _TTS_RESIDUE.sub("", s)                 # 残余展示符号
    s = re.sub(r"\n{2,}", "。", s)
    s = re.sub(r"\n", "，", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip() or text.strip()


def find_piper() -> str | None:
    """cron/systemd 环境没有用户 PATH，piper 按已知路径兜底。"""
    exe = shutil.which("piper")
    if exe:
        return exe
    for cand in (
        Path.home() / ".local/bin/piper",
        Path("/usr/local/bin/piper"),
        Path("/usr/bin/piper"),
    ):
        if cand.exists():
            return str(cand)
    return None


# --- 收藏抓全文：PC 侧按 URL 抓网页正文（stdlib，无三方依赖） ---------------------

class _ArticleParser(HTMLParser):
    """从 HTML 抽 <title>/meta description/正文块（p,h1-6,li,blockquote,pre）。"""
    BLOCKS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "pre"}
    SKIP = {"script", "style", "noscript", "svg", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.meta_desc = ""
        self.blocks: list[str] = []
        self._cur: list[str] = []
        self._in_title = False
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
            return
        if self._skip:
            return
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            d = {k.lower(): (v or "") for k, v in attrs}
            key = (d.get("name") or d.get("property") or "").lower()
            if key in ("description", "og:description", "og:title") and d.get("content") and not self.meta_desc:
                self.meta_desc = d["content"].strip()
        elif tag in self.BLOCKS:
            self._flush()
        elif tag == "br":
            self._cur.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag == "title":
            self._in_title = False
        elif tag in self.BLOCKS:
            self._flush()

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title_parts.append(data)
        else:
            self._cur.append(data)

    def _flush(self):
        t = re.sub(r"[ \t\r\f\v]+", " ", "".join(self._cur))
        t = re.sub(r"\n\s*\n+", "\n", t).strip()
        if len(t) >= 20:
            self.blocks.append(t)
        self._cur = []


def _safe_public_url(url: str) -> bool:
    """只允许公网 http(s) URL（防 SSRF：公网 funnel 入口不能让 PC 去敲内网）。"""
    import ipaddress
    import socket

    try:
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            return False
        infos = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80))
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
        return True
    except Exception:
        return False


def fetch_article(url: str) -> dict | None:
    """抓 URL 网页正文：{title, description, text, chars}；失败返回 None。"""
    import urllib.request

    if not _safe_public_url(url):
        return None
    req = urllib.request.Request(url, headers={
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "identity",
    })
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=20) as resp:
            raw = resp.read(3_000_000)
            charset = resp.headers.get_content_charset() or "utf-8"
    except Exception:
        return None
    try:
        html_text = raw.decode(charset, errors="replace")
    except LookupError:
        html_text = raw.decode("utf-8", errors="replace")
    parser = _ArticleParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        pass
    parser._flush()
    title = re.sub(r"\s+", " ", "".join(parser.title_parts)).strip()[:200]
    blocks = parser.blocks
    if not blocks and parser.meta_desc:
        blocks = [parser.meta_desc]
    body = "\n".join(blocks)[:15000]
    if len(body) < 50:
        return None
    return {"title": title, "description": parser.meta_desc[:500], "text": body, "chars": len(body)}


_COSY_URL = "http://127.0.0.1:8792/v1/tts"
# 启用 vLLM 后 CosyVoice2 RTF ~0.25-0.34（13 字 3.6s / 46 字 3.3s），
# 长回复也可走克隆声线；仅超长（>300 字）降级 Piper 防止等待过久。
_COSY_MAX_CHARS = 300


def _cosy_tts(text: str) -> bytes | None:
    """走本机 CosyVoice2 声线克隆服务；不可用/失败/超长返回 None（降级 Piper）。"""
    if os.environ.get("NIJI_TTS_DISABLE_COSY") or len(text) > _COSY_MAX_CHARS:
        return None
    try:
        import urllib.request

        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({})
        )  # http_proxy 会劫持 localhost（已知坑），显式绕过
        req = urllib.request.Request(
            _COSY_URL,
            data=json.dumps({"text": text[:500]}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        # 交互语音优先：CosyVoice 被后台长任务（如视频口播）占满时不要死等，
        # 超时后由 _tts 自动降级 Piper，避免手机端等待过久导致 TTS 请求被取消/无声。
        cosy_timeout = float(os.environ.get("NIJI_COSY_TIMEOUT", "15"))
        with opener.open(req, timeout=cosy_timeout) as resp:
            if resp.status == 200:
                return resp.read()
    except Exception:
        pass
    return None


def _json(handler: BaseHTTPRequestHandler, code: int, payload: dict | list) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode()
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


class Handler(BaseHTTPRequestHandler):
    backend: ClaudeCodeBackend
    token: str | None = None

    def log_message(self, fmt, *args):
        sys.stderr.write("[bridge] " + fmt % args + "\n")

    def _auth(self) -> bool:
        if not self.token:
            return True
        return self.headers.get("X-Niji-Token") == self.token

    def _read_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode())
        except (ValueError, UnicodeDecodeError):
            return {}

    def _sse_send(self, payload) -> bool:
        """写一条 SSE data 帧；客户端断开返回 False（调用方据此停止并清理）。"""
        try:
            if isinstance(payload, str):
                line = f"data: {payload}\n\n"
            else:
                line = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
            self.wfile.write(line.encode())
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            return False

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Niji-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()

    def do_GET(self):
        # funnel/浏览器场景无法带 header：允许 ?token= 查询参数鉴权（等效 X-Niji-Token）
        u0 = urlparse(self.path)
        if not self._auth() and _query_token(u0.query) != self.token:
            _json(self, 401, {"error": "unauthorized"})
            return
        u = urlparse(self.path)
        if u.path == "/v1/screenshot":
            png = _phone_screencap()
            if not png:
                _json(self, 503, {"error": "phone screenshot failed (adb + PocketMCP both unavailable)"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(png)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(png)
            return
        if u.path == "/v1/attachment":
            from urllib.parse import unquote as _unq
            qs = parse_qs(u.query)
            rel = _unq((qs.get("path") or [""])[0])
            target = (REPO / rel).resolve()
            roots = [(REPO / ".agent/data/media/attachments").resolve(),
                     (REPO / ".agent/data/media/sketches").resolve()]
            ok = any(target == r or r in target.parents for r in roots)
            if not ok or not target.is_file():
                _json(self, 404, {"error": "attachment not found"})
                return
            import mimetypes
            ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if u.path == "/v1/update.json":
            apk = REPO / "apps/companion/pocketmcp/app/build/outputs/apk/debug/app-debug.apk"
            if not apk.exists():
                _json(self, 404, {"error": "apk not built"})
                return
            gradle = REPO / "apps/companion/pocketmcp/app/build.gradle.kts"
            try:
                g = gradle.read_text(encoding="utf-8")
                m_code = re.search(r"versionCode\s*=\s*(\d+)", g)
                m_name = re.search(r'versionName\s*=\s*"([^"]+)"', g)
                version_code = int(m_code.group(1)) if m_code else 0
                version_name = m_name.group(1) if m_name else "unknown"
            except OSError:
                version_code, version_name = 0, "unknown"
            host = self.headers.get("Host") or "127.0.0.1:8791"
            token_q = f"?token={quote(self.token)}" if self.token else ""
            _json(self, 200, {
                "versionName": version_name,
                "versionCode": version_code,
                "apkUrl": f"http://{host}/v1/apk{token_q}",
                "notes": "多角色陪伴：新增小柚/小葵/澪/零 Live2D 形象与角色切换",
            })
            return
        if u.path == "/v1/apk":
            apk = REPO / "apps/companion/pocketmcp/app/build/outputs/apk/debug/app-debug.apk"
            if not apk.exists():
                _json(self, 404, {"error": "apk not built"})
                return
            data = apk.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.android.package-archive")
            self.send_header("Content-Disposition", 'attachment; filename="niji-phone.apk"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if u.path == "/v1/world/status":
            # 手机 World tab 的只读状态：代理 PC 本地 world :8787/api/health
            try:
                import urllib.request as _ureq
                _opener = _ureq.build_opener(_ureq.ProxyHandler({}))
                with _opener.open("http://127.0.0.1:8787/api/health", timeout=3) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                _json(self, 200, data)
            except Exception as e:  # noqa: BLE001
                _json(self, 503, {"ok": False, "error": f"world unreachable: {str(e)[:120]}"})
            return
        if u.path == "/v1/characters":
            try:
                reg = json.loads((REPO / "skills/software/persona-engine/packs/registry.json").read_text(encoding="utf-8"))
                chars = reg.get("characters", [])
            except (OSError, ValueError):
                chars = []
            _json(self, 200, {"characters": chars})
        elif u.path == "/v1/health":
            _json(self, 200, self.backend.health())
        elif u.path == "/v1/skills":
            _json(self, 200, {"skills": [s.to_dict() for s in self.backend.list_skills()]})
        elif u.path == "/v1/sessions":
            _json(self, 200, {"sessions": [s.to_dict() for s in self.backend.list_sessions()]})
        elif u.path == "/v1/busy":
            streams = _activity_snapshot()
            stalled = [s["session_id"] for s in streams
                       if STALL_REPORT_S > 0 and s["last_event_age_s"] >= STALL_REPORT_S]
            _json(self, 200, {
                "sessions": self.backend.active_sessions(),
                "streams": streams,
                "stalled": stalled,
                "stalled_threshold_s": STALL_REPORT_S,
            })
        elif u.path == "/v1/chat/attach":
            q = parse_qs(u.query)
            sid = (q.get("session_id") or [""])[0]
            turn = (q.get("turn") or [""])[0] or self.headers.get("X-Niji-Turn", "")
            try:
                from_seq = int((q.get("from") or ["0"])[0])
            except ValueError:
                from_seq = 0
            self._attach(sid, turn, from_seq)
        elif u.path == "/v1/chat/pending":
            q = parse_qs(u.query)
            sid = (q.get("session_id") or [""])[0]
            _prune_jobs()
            with _TURN_LOCK:
                jobs = [j for j in _TURN_BY_ID.values()
                        if (not sid or j.sid == sid) and not j.acked]
            # 内存里没有的，再扫 pending 文件（bridge 重启场景）
            if not sid:
                try:
                    for f in sorted(CHAT_PENDING_DIR.glob("*.json")):
                        data = json.loads(f.read_text(encoding="utf-8"))
                        fsid = str(data.get("session_id") or "")
                        fturn = str(data.get("turn") or "")
                        if fsid and fturn and fturn not in _TURN_BY_ID:
                            jobs.append(_load_pending_job(fsid, fturn, turn_only=True))
                except Exception:
                    pass
            elif not jobs:
                lj = _load_pending_job(sid)
                if lj is not None:
                    jobs.append(lj)
            seen = set()
            out = []
            for j in sorted(jobs, key=lambda x: x.created_at, reverse=True):
                if j is None or j.turn in seen or j.acked:
                    continue
                seen.add(j.turn)
                out.append(j.public_info())
            _json(self, 200, {"pending": out})
        elif u.path == "/v1/knowledge":
            q = parse_qs(u.query)
            try:
                limit = int((q.get("limit") or ["200"])[0])
            except ValueError:
                limit = 200
            _json(self, 200, knowledge_list(
                limit=limit,
                q=(q.get("q") or q.get("query") or [""])[0],
                category=(q.get("category") or [""])[0],
            ))
        elif u.path == "/v1/knowledge/item":
            q = parse_qs(u.query)
            item = knowledge_item((q.get("id") or q.get("path") or [""])[0])
            if item is None:
                _json(self, 404, {"error": "not found"})
            else:
                _json(self, 200, item)
        elif u.path == "/v1/knowledge/asset":
            q = parse_qs(u.query)
            got = knowledge_asset((q.get("path") or [""])[0])
            if got is None:
                _json(self, 404, {"error": "asset not found"})
                return
            data, ctype = got
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        elif u.path == "/v1/inbox":
            q = parse_qs(u.query)
            try:
                limit = int((q.get("limit") or ["100"])[0])
            except ValueError:
                limit = 100
            _json(self, 200, {"items": inbox_list(limit)})
        elif u.path == "/v1/inbox/item":
            q = parse_qs(u.query)
            item = inbox_item((q.get("id") or [""])[0])
            if item is None:
                _json(self, 404, {"error": "not found"})
            else:
                _json(self, 200, item)
        elif u.path == "/v1/inbox/asset":
            q = parse_qs(u.query)
            rel = (q.get("path") or [""])[0].strip()
            if rel.startswith("assets/"):
                rel = "knowledge/inbox/raw/" + rel
            cand = (REPO / rel).resolve()
            assets_root = INBOX_ASSETS.resolve()
            ctype = {
                ".png": "image/png", ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg", ".webp": "image/webp",
            }.get(cand.suffix.lower())
            try:
                safe = rel.startswith(_ASSET_PREFIX) and assets_root in cand.parents
            except Exception:
                safe = False
            if not safe or not cand.exists() or not ctype:
                _json(self, 404, {"error": "asset not found"})
                return
            data = cand.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        elif u.path == "/v1/tts":
            q = parse_qs(u.query)
            text = (q.get("text") or [""])[0][:500]
            voice = (q.get("voice") or ["zh-CN-XiaoyiNeural"])[0]
            if not text.strip():
                _json(self, 400, {"error": "empty text"})
                return
            turn = self.headers.get("X-Niji-Turn", "")
            t0 = time.monotonic()
            meta: dict = {}
            clean_text = tts_clean(text)
            try:
                audio = asyncio.run(self._tts(clean_text, voice, meta))
                _log_latency("tts", turn=turn, mode="stream_get", text_len=len(text),
                             clean_len=len(clean_text), total_ms=round((time.monotonic() - t0) * 1000),
                             engine=meta.get("engine", "?"), audio_bytes=len(audio), ok=True)
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(audio)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(audio)
            except Exception as e:
                _log_latency("tts", turn=turn, mode="stream_get", text_len=len(text),
                             clean_len=len(clean_text), total_ms=round((time.monotonic() - t0) * 1000),
                             ok=False, error=str(e)[:200])
                _json(self, 500, {"error": f"tts failed: {e}"})
        elif u.path == "/v1/chat/stream":
            q = parse_qs(u.query)
            sid = (q.get("session_id") or [""])[0]
            text = (q.get("text") or [""])[0]
            skill = (q.get("skill") or [None])[0]
            turn = self.headers.get("X-Niji-Turn", "")
            source = str((q.get("source") or [""])[0] or self.headers.get("X-Niji-Source") or "niji")
            char = str((q.get("character") or [""])[0]).strip()
            if char and sid:
                setter = getattr(self.backend, "set_session_character", None)
                if setter:
                    setter(sid, char)
            self._stream(sid, text, skill, turn, source=source)
        else:
            _json(self, 404, {"error": "not found"})

    def do_POST(self):
        if not self._auth():
            _json(self, 401, {"error": "unauthorized"})
            return
        u = urlparse(self.path)
        if u.path == "/v1/timing":
            body = self._read_json()
            if isinstance(body, dict):
                _log_latency("phone_timing", turn=self.headers.get("X-Niji-Turn", ""), **body)
            _json(self, 200, {"ok": True})
            return
        if u.path == "/v1/stt":
            self._stt()
            return
        if u.path == "/v1/collect":
            self._collect_inbox()
            return
        if u.path == "/v1/shot":
            self._shot()
            return
        if u.path == "/v1/sketch":
            self._sketch()
            return
        if u.path == "/v1/upload":
            self._upload()
            return
        body = self._read_json()
        if u.path == "/v1/sessions":
            s = self.backend.create_session(str(body.get("title") or ""))
            char = str(body.get("character") or "").strip()
            if char:
                setter = getattr(self.backend, "set_session_character", None)
                if setter:
                    setter(s.id, char)
                    s = self.backend.get_session(s.id) or s
            _json(self, 200, s.to_dict())
        elif u.path == "/v1/session/character":
            sid = str(body.get("session_id") or "")
            s = self.backend.get_session(sid)
            if not s:
                _json(self, 404, {"error": "unknown session"})
                return
            setter = getattr(self.backend, "set_session_character", None)
            if setter:
                setter(sid, str(body.get("character") or "niji"))
                s = self.backend.get_session(sid) or s
            _json(self, 200, s.to_dict())
        elif u.path == "/v1/chat":
            sid = body.get("session_id") or self.backend.create_session().id
            if not self.backend.get_session(sid):
                _json(self, 404, {"error": "unknown session"})
                return
            if str(body.get("character") or "").strip():
                setter = getattr(self.backend, "set_session_character", None)
                if setter:
                    setter(sid, str(body.get("character")))
            text = str(body.get("text") or "")
            skill = body.get("skill")
            turn = self.headers.get("X-Niji-Turn", "")
            source = str(body.get("source") or self.headers.get("X-Niji-Source") or "api")
            if isinstance(body.get("tool_grants"), list):
                setter = getattr(self.backend, "set_tool_grants", None)
                if setter:
                    setter(sid, body.get("tool_grants"))
            lk = _session_lock(sid)
            lock_timeout = LOCK_WAIT_TIMEOUT_S if LOCK_WAIT_TIMEOUT_S > 0 else -1
            if not lk.acquire(timeout=lock_timeout):
                _json(self, 409, {"error": "session_busy_timeout",
                                  "message": f"session {sid} is still running"})
                return
            try:
                result = asyncio.run(self._collect(sid, text, skill, turn, source=source))
            except Exception as e:
                _json(self, 500, {"error": str(e)})
                return
            finally:
                lk.release()
            _json(self, 200, {"session_id": sid, **result})
        elif u.path == "/v1/tts":
            q = parse_qs(u.query)
            text = (q.get("text") or [""])[0][:500]
            voice = (q.get("voice") or ["zh-CN-XiaoyiNeural"])[0]
            if not text.strip():
                _json(self, 400, {"error": "empty text"})
                return
            turn = self.headers.get("X-Niji-Turn", "")
            t0 = time.monotonic()
            meta: dict = {}
            clean_text = tts_clean(text)
            try:
                audio = asyncio.run(self._tts(clean_text, voice, meta))
                _log_latency("tts", turn=turn, mode="post", text_len=len(text),
                             clean_len=len(clean_text), total_ms=round((time.monotonic() - t0) * 1000),
                             engine=meta.get("engine", "?"), audio_bytes=len(audio), ok=True)
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(audio)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(audio)
            except Exception as e:
                _log_latency("tts", turn=turn, mode="post", text_len=len(text),
                             clean_len=len(clean_text), total_ms=round((time.monotonic() - t0) * 1000),
                             ok=False, error=str(e)[:200])
                _json(self, 500, {"error": f"tts failed: {e}"})
        elif u.path == "/v1/chat/attach":
            sid = str(body.get("session_id") or "")
            turn = str(body.get("turn") or "") or self.headers.get("X-Niji-Turn", "")
            try:
                from_seq = int(body.get("from") or 0)
            except (TypeError, ValueError):
                from_seq = 0
            self._attach(sid, turn, from_seq)
        elif u.path == "/v1/chat/ack":
            sid = str(body.get("session_id") or "")
            turn = str(body.get("turn") or "") or self.headers.get("X-Niji-Turn", "")
            job = _find_job(sid, turn)
            if job is not None:
                job.mark_acked()
            _json(self, 200, {"ok": True})
        elif u.path == "/v1/chat/stream":
            sid = body.get("session_id") or self.backend.create_session().id
            if not self.backend.get_session(sid):
                _json(self, 404, {"error": "unknown session"})
                return
            if str(body.get("character") or "").strip():
                setter = getattr(self.backend, "set_session_character", None)
                if setter:
                    setter(sid, str(body.get("character")))
            turn = self.headers.get("X-Niji-Turn", "")
            source = str(body.get("source") or self.headers.get("X-Niji-Source") or "niji")
            if isinstance(body.get("tool_grants"), list):
                setter = getattr(self.backend, "set_tool_grants", None)
                if setter:
                    setter(sid, body.get("tool_grants"))
            self._stream(sid, str(body.get("text") or ""), body.get("skill"), turn, source=source)
        elif u.path == "/v1/cancel":
            sid = str(body.get("session_id") or "")
            cancel_all = bool(body.get("all"))
            targets: list[str] = []
            if cancel_all:
                try:
                    targets = list(self.backend.active_sessions())
                except Exception:
                    targets = []
            if sid and sid not in targets:
                targets.append(sid)
            elif not cancel_all and not sid:
                targets = []
            done: list[str] = []
            for target in targets:
                try:
                    if asyncio.run(self.backend.cancel(target)):
                        done.append(target)
                except Exception:
                    pass
            _json(self, 200, {"cancelled": bool(done), "sessions": done})
        else:
            _json(self, 404, {"error": "not found"})

    def _shot(self) -> None:
        """POST /v1/shot — 手机滚动采集时逐屏请求：PC adb 截当前屏存 assets。"""
        self._read_json()
        path = capture_shot_now()
        if not path:
            _json(self, 503, {"error": "adb screenshot failed"})
            return
        _json(self, 200, {"ok": True, "image": path})

    def _sketch(self) -> None:
        """POST /v1/sketch — 气泡画板草图（PNG base64）存 .agent/data/media/sketches/。"""
        body = self._read_json()
        b64 = str(body.get("image_b64") or "").strip()
        if not b64:
            _json(self, 400, {"error": "empty image"})
            return
        try:
            png = base64.b64decode(b64)
        except Exception:
            _json(self, 400, {"error": "bad base64"})
            return
        if not png.startswith(b"\x89PNG") or len(png) < 200:
            _json(self, 400, {"error": "not a valid png"})
            return
        out_dir = REPO / ".agent" / "data" / "media" / "sketches"
        out_dir.mkdir(parents=True, exist_ok=True)
        name = f"sketch-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}.png"
        out = out_dir / name
        out.write_bytes(png)
        _json(self, 200, {"ok": True, "path": str(out.relative_to(REPO))})

    def _collect_inbox(self) -> None:
        """POST /v1/collect — 手机「收藏/转发」入口：原文落盘 + 异步 agent 整理。

        body: {"text": "...", "url": "...", "source": "...",
               "screenshot": true, "images": ["knowledge/inbox/raw/assets/shot-...png", ...]}
        """
        body = self._read_json()
        text = str(body.get("text") or "").strip()
        url = str(body.get("url") or "").strip()
        source = str(body.get("source") or "unknown")
        want_shot = bool(body.get("screenshot"))
        raw_images = body.get("images") or []
        if not isinstance(raw_images, list):
            raw_images = []
        valid_images: list[str] = []
        allowed_prefix = "knowledge/inbox/raw/assets/"
        for item in raw_images:
            rel = str(item or "").strip()
            if rel.startswith(allowed_prefix) and (REPO / rel).exists():
                valid_images.append(rel)
        if not text and not url and not want_shot and not valid_images:
            _json(self, 400, {"error": "empty content"})
            return
        INBOX_RAW.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        raw_path = INBOX_RAW / f"{stamp}-{_slug(text or url or 'screenshot')}.md"
        lines = [
            "---",
            f"collected_at: {time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"source_app: {source}",
        ]
        if url:
            lines.append(f"url: {url}")
        image: str | None = None
        if len(valid_images) >= 2:
            # 滚动截屏：多张屏图拼成一张长图
            assets = INBOX_RAW / "assets"
            assets.mkdir(parents=True, exist_ok=True)
            long_name = f"{stamp}-long.png"
            long_abs = assets / long_name
            if stitch_long_screenshot([str(REPO / p) for p in valid_images], long_abs):
                image = f"{allowed_prefix}{long_name}"
            else:
                image = valid_images[0]
        elif valid_images:
            image = valid_images[0]
        elif want_shot:
            image = capture_phone_screen(stamp)
        if image:
            lines.append(f"image: {image}")
        # 有 URL：PC 直接抓网页正文（微信文章/小红书/博客等），全文进 raw 供整理
        fetched = None
        if url.startswith(("http://", "https://")):
            fetched = fetch_article(url)
            if fetched and fetched.get("title"):
                lines.append(f"page_title: {fetched['title']}")
        lines += ["---", "", text if text else f"（无文本，仅链接）{url}", ""]
        if image:
            lines += ["", f"![屏幕截图]({image})", ""]
        if fetched:
            lines += ["", "## 页面全文（PC 抓取）", f"chars: {fetched['chars']}", "", fetched["text"], ""]
        raw_path.write_text("\n".join(lines), encoding="utf-8")
        _spawn_organizer(raw_path, source, url)
        _json(self, 200, {
            "ok": True, "saved": str(raw_path.relative_to(REPO)),
            "organizing": True,
            "article_fetched": bool(fetched),
            "image": image,
            "screens": len(valid_images),
        })

    def _upload(self) -> None:
        """POST /v1/upload — 通用附件上传（二进制 body），存 .agent/data/media/attachments/。

        headers: X-File-Name（URL 编码原文件名）、X-File-Mime；返回仓库相对路径。
        """
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            _json(self, 400, {"error": "empty body"})
            return
        if length > 300 * 1024 * 1024:
            _json(self, 413, {"error": "file too large (>300MB)"})
            return
        data = self.rfile.read(length)
        if not data:
            _json(self, 400, {"error": "empty body"})
            return
        from urllib.parse import unquote
        raw_name = unquote(self.headers.get("X-File-Name") or "file")
        mime = self.headers.get("X-File-Mime") or "application/octet-stream"
        base_name = Path(raw_name).name
        safe = re.sub(r"[^0-9A-Za-z一-鿿._-]+", "_", base_name).strip("._") or "file"
        safe = safe[:80]
        out_dir = REPO / ".agent" / "data" / "media" / "attachments"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = out_dir / f"{stamp}-{safe}"
        n = 1
        while target.exists():
            target = out_dir / f"{stamp}-{n}-{safe}"
            n += 1
        target.write_bytes(data)
        kind = "image" if mime.startswith("image/") else ("video" if mime.startswith("video/") else "file")
        _json(self, 200, {
            "ok": True,
            "path": str(target.relative_to(REPO)),
            "name": base_name or safe,
            "mime": mime,
            "kind": kind,
            "size": len(data),
        })

    def _stt(self) -> None:
        """POST /v1/stt — body 为原始 16-bit PCM WAV 或 {"audio_b64": "..."}。"""
        if not stt_engine.available():
            _json(self, 503, {"error": "stt model not installed (sense-voice)"})
            return
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        if ctype == "application/json":
            try:
                payload = json.loads(raw.decode("utf-8")) if raw else {}
                raw = base64.b64decode(payload.get("audio_b64") or "")
            except (ValueError, UnicodeDecodeError):
                _json(self, 400, {"error": "bad json body"})
                return
        if len(raw) <= 44:
            _json(self, 400, {"error": "empty audio"})
            return
        fd, path = tempfile.mkstemp(prefix="niji_stt_", suffix=".wav")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
            import time
            t0 = time.monotonic()
            text = stt_engine.transcribe_wav(path)
            _json(self, 200, {
                "text": text,
                "engine": "sense-voice",
                "seconds": round(time.monotonic() - t0, 2),
            })
        except Exception as e:
            _json(self, 500, {"error": f"stt failed: {e}"})
        finally:
            Path(path).unlink(missing_ok=True)

    async def _tts(self, text: str, voice: str, meta: dict | None = None) -> bytes:
        """CosyVoice2 克隆声线 first；Piper 兜底；edge-tts 最后。"""
        audio = _cosy_tts(text)
        if audio:
            if meta is not None:
                meta["engine"] = "cosyvoice"
            return audio
        model = os.environ.get(
            "NIJI_PIPER_MODEL",
            str(Path.home() / ".local/share/piper/voices/zh_CN-huayan-medium.onnx"),
        )
        piper = find_piper()
        if Path(model).exists() and piper:
            fd, path = tempfile.mkstemp(prefix="niji_tts_", suffix=".wav")
            os.close(fd)
            try:
                subprocess.run(
                    [piper, "-m", model, "-f", path],
                    input=text.encode("utf-8"), check=True,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=30,
                )
                if meta is not None:
                    meta["engine"] = "piper"
                return Path(path).read_bytes()
            finally:
                Path(path).unlink(missing_ok=True)
        import edge_tts
        comm = edge_tts.Communicate(text, voice)
        chunks: list[bytes] = []
        async for chunk in comm.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                chunks.append(chunk["data"])
        if meta is not None:
            meta["engine"] = "edge"
        return b"".join(chunks)

    async def _collect(self, sid: str, text: str, skill: str | None, turn: str = "",
                       source: str = "api") -> dict:
        content = []
        done = None
        t0 = time.monotonic()
        metric_turn = turn or f"auto-{int(time.time() * 1000)}-{threading.get_ident()}"
        tracker = TurnTracker(metric_turn, sid, source=source,
                              skill=skill or "", backend=getattr(self.backend, "name", "?"))
        first_delta_ms = None
        spawn_ms = None
        context_reset = None
        context_reset_reason = ""
        context_resets = None
        handoff_chars = None
        notice = ""
        usage = None
        total_cost_usd = None
        tool_calls = 0
        error = ""
        _activity_start(sid, "sync", source=source, skill=skill)
        try:
            agen = self.backend.chat_stream(sid, text, skill)
            ait = agen.__aiter__()
            while True:
                try:
                    if STREAM_IDLE_TIMEOUT_S > 0:
                        ev = await asyncio.wait_for(ait.__anext__(),
                                                    timeout=STREAM_IDLE_TIMEOUT_S)
                    else:
                        ev = await ait.__anext__()
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError:
                    error = f"backend_idle_timeout after {round(STREAM_IDLE_TIMEOUT_S)}s"
                    _activity_update(sid, state="idle_timeout")
                    try:
                        await self.backend.cancel(sid)
                    except Exception:
                        pass
                    try:
                        await agen.aclose()
                    except Exception:
                        pass
                    break
                _activity_touch(sid)
                if ev.type == "heartbeat":
                    continue
                now_ms = round((time.monotonic() - t0) * 1000)
                if ev.type == "notice":
                    text = str(ev.data.get("text") or "").strip()
                    if text:
                        notice = text
                elif ev.type == "timing":
                    spawn_ms = ev.data.get("spawn_ms")
                    if "context_reset" in ev.data:
                        context_reset = ev.data.get("context_reset")
                        context_resets = ev.data.get("context_resets")
                        context_reset_reason = ev.data.get("context_reset_reason") or ""
                        handoff_chars = ev.data.get("handoff_chars")
                        if context_reset and not notice:
                            notice = str(ev.data.get("context_notice") or "").strip()
                elif ev.type == "delta":
                    if first_delta_ms is None:
                        first_delta_ms = now_ms
                    content.append(str(ev.data.get("text") or ""))
                elif ev.type == "tool_call":
                    tool_calls += 1
                    tracker.on_tool_call(ev.data, now_ms)
                elif ev.type == "tool_result":
                    tracker.on_tool_result(ev.data, now_ms)
                elif ev.type == "done":
                    done = ev.data
                    if isinstance(ev.data.get("usage"), dict):
                        usage = ev.data.get("usage")
                    total_cost_usd = ev.data.get("total_cost_usd")
                elif ev.type == "error":
                    error = str(ev.data.get("message") or "")[:200]
        except Exception as e:
            error = f"{type(e).__name__}: {e}"[:200]
            raise
        finally:
            _activity_finish(sid)
            if error:
                status = "timeout" if "timeout" in error else "error"
            else:
                status = "done" if done is not None else "incomplete"
            tracker.finish(status, done=done is not None, error=error,
                           duration_ms=round((time.monotonic() - t0) * 1000))
            _log_latency("chat_turn", turn=turn, session_id=sid, text_len=len(text or ""),
                         skill=skill or "", backend=getattr(self.backend, "name", "?"),
                         mode="sync", spawn_ms=spawn_ms, context_reset=context_reset,
                         context_reset_reason=context_reset_reason,
                         handoff_chars=handoff_chars,
                         context_resets=context_resets, first_delta_ms=first_delta_ms,
                         done_ms=round((time.monotonic() - t0) * 1000),
                         chars=len("".join(content)), tool_calls=tool_calls,
                         usage=usage, total_cost_usd=total_cost_usd, error=error)
        out = {"text": "".join(content), "done": done}
        if error:
            out["error"] = error
        if notice:
            out["notice"] = notice
        if context_reset:
            out["context_reset"] = True
            out["context_reset_reason"] = context_reset_reason
        return out

    def _sse_open(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

    def _serve_job(self, job: _TurnJob, from_seq: int = 0) -> None:
        """SSE 订阅一个后台 turn：从 from_seq 续传并跟随到结束。
        客户端断开只退出本 handler，不取消后台任务；重连后 /v1/chat/attach 可继续收。"""
        self._sse_open()
        cursor = max(0, int(from_seq or 0))
        try:
            while True:
                with job.cond:
                    if cursor >= len(job.events) and not job.done:
                        job.cond.wait(timeout=max(SSE_HEARTBEAT_S, 0.1))
                    pending = job.events[cursor:]
                    done = job.done
                    total = len(job.events)
                for ev in pending:
                    if not self._sse_send(ev):
                        return   # 手机掉线：后台 turn 继续跑
                    cursor += 1
                if pending:
                    continue
                if done and cursor >= total:
                    if self._sse_send("[DONE]"):
                        job.mark_acked()
                    return
                hb = {"type": "heartbeat", "elapsed_ms": round((time.monotonic() - job.t0) * 1000),
                      "session_id": job.sid, "turn": job.turn, "seq": cursor}
                if not job.started:
                    hb["phase"] = "waiting_lock"
                if not self._sse_send(hb):
                    return
        except (BrokenPipeError, ConnectionResetError, OSError):
            return
        finally:
            self.close_connection = True

    def _stream(self, sid: str, text: str, skill: str | None, turn: str = "",
                source: str = "niji") -> None:
        # 幂等：同 turn 重发/重连复用已有后台 job；不同 turn 才新开任务
        job = _launch_turn_job(self.backend, sid, text, skill, turn, source)
        self._serve_job(job, 0)

    def _attach(self, sid: str, turn: str, from_seq: int) -> None:
        job = _find_job(sid, turn)
        if job is None:
            _json(self, 404, {"error": "no_active_turn", "session_id": sid, "turn": turn})
            return
        self._serve_job(job, from_seq)

class BridgeHTTPServer(ThreadingHTTPServer):
    """daemon_threads=True：退出时不被卡住的流式 handler 线程拖住进程（避免 SIGTERM 后假死/端口关闭）。"""
    daemon_threads = True
    allow_reuse_address = True


def main() -> int:
    # 统一运行环境：注入 ~/.claude/settings.json 的 ANTHROPIC_*（cron 拉起时没有），
    # 清掉嵌套 Claude 标记，代理固定指向 WSL 本地中继（自动探测上游/故障切换）
    ensure_runtime_env(REPO)
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8791)
    args = ap.parse_args()
    kind = os.environ.get("NIJI_AGENT_BACKEND", "claude_code").strip().lower()
    backend = None
    if kind in ("claude_sdk", "sdk", "persistent"):
        try:
            from persistent_claude_backend import PersistentClaudeBackend
            backend = PersistentClaudeBackend(REPO, cwd=REPO)
            print("bridge: backend=claude_sdk (persistent Claude Agent SDK)", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"bridge: claude_sdk unavailable ({e}); fallback to claude -p", flush=True)
    if backend is None:
        backend = ClaudeCodeBackend(REPO, cwd=REPO)
        print("bridge: backend=claude_code (claude -p)", flush=True)
    Handler.backend = backend
    Handler.token = os.environ.get("NIJI_BRIDGE_TOKEN") or None

    def _on_signal(signum, _frame):
        try:
            backend.shutdown()
        except Exception:
            pass
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    srv = BridgeHTTPServer((args.host, args.port), Handler)
    srv.daemon_threads = True
    print(f"bridge: http://{args.host}:{args.port}  (token={'yes' if Handler.token else 'no'})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
