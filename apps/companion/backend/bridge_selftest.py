#!/usr/bin/env python3
"""bridge 心跳/超时/取消/看门狗自检（stdlib-only，不依赖手机或外部服务）。

用法：python3 apps/companion/backend/bridge_selftest.py
覆盖：
  1. 后端无事件 → SSE 持续心跳 + 空闲超时自动 cancel/报错
  2. 同会话等待锁期间仍有心跳；超时返回 session_busy_timeout
  3. /v1/busy 暴露 streams 活动与 stalled 判定
  4. persistent SDK backend 空闲超时 → 强制断开 client 并释放 busy
  5. claude -p backend 空闲超时 → 终止子进程并报错
  6. scripts/bridge_watchdog_check.py 健康失败重启阈值 / 卡死 cancel / 复检重启
"""
from __future__ import annotations

import asyncio
import http.client
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
REPO = BACKEND_DIR.parents[2]
sys.path.insert(0, str(BACKEND_DIR))

import bridge  # noqa: E402
from agent_backend import Event, Session  # noqa: E402


class FakeSession:
    def __init__(self, sid: str):
        self.id = sid

    def to_dict(self) -> dict:
        return {"id": self.id}


class FakeBackend:
    name = "fake"

    def __init__(self):
        self.sessions = {"s1": FakeSession("s1")}
        self.cancelled: list[str] = []
        self.busy: set[str] = set()
        self.runs = 0
        self.mode = "hang"
        self.release = threading.Event()

    def health(self):
        return {"ok": True, "backend": "fake"}

    def list_skills(self):
        return []

    def list_sessions(self):
        return list(self.sessions.values())

    def create_session(self, title=""):
        s = FakeSession("s1")
        self.sessions["s1"] = s
        return s

    def get_session(self, sid):
        return self.sessions.get(sid)

    def active_sessions(self):
        return sorted(self.busy)

    async def cancel(self, sid):
        self.cancelled.append(sid)
        return True

    async def chat_stream(self, sid, text, skill=None):
        self.busy.add(sid)
        try:
            if self.mode == "hang":
                await asyncio.sleep(3600)
                return
            if self.mode == "delta_then_hang":
                yield Event("delta", {"text": "hi"})
                await asyncio.sleep(3600)
                return
            if self.mode == "three_deltas":
                self.runs += 1
                yield Event("delta", {"text": "a"})
                await asyncio.sleep(0.5)
                yield Event("delta", {"text": "b"})
                await asyncio.sleep(0.5)
                yield Event("done", {"text": "ab"})
                return
            if self.mode == "wait_release":
                while not self.release.is_set():
                    await asyncio.sleep(0.03)
                yield Event("delta", {"text": "ok"})
                yield Event("done", {"text": "ok"})
                return
            yield Event("delta", {"text": "hi"})
            yield Event("done", {"text": "hi"})
        finally:
            self.busy.discard(sid)


def _patch_bridge(hb=0.15, idle=0.6, lock=0.5, stall=0.1):
    saved = (bridge.SSE_HEARTBEAT_S, bridge.STREAM_IDLE_TIMEOUT_S,
             bridge.LOCK_WAIT_TIMEOUT_S, bridge.STALL_REPORT_S)
    bridge.SSE_HEARTBEAT_S = hb
    bridge.STREAM_IDLE_TIMEOUT_S = idle
    bridge.LOCK_WAIT_TIMEOUT_S = lock
    bridge.STALL_REPORT_S = stall
    return saved


def _restore_bridge(saved):
    (bridge.SSE_HEARTBEAT_S, bridge.STREAM_IDLE_TIMEOUT_S,
     bridge.LOCK_WAIT_TIMEOUT_S, bridge.STALL_REPORT_S) = saved


def _start_bridge(backend):
    handler = type("TestHandler", (bridge.Handler,), {"backend": backend, "token": None})
    srv = bridge.BridgeHTTPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, srv.server_address[1]


def _stop_bridge(srv):
    srv.shutdown()
    srv.server_close()


def _stream_events(port, body, timeout=6.0):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("POST", "/v1/chat/stream", body=json.dumps(body),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        if resp.status != 200:
            return [{"type": "_http", "status": resp.status, "body": resp.read().decode()}]
        events = []
        while True:
            line = resp.readline()
            if not line:
                break
            s = line.decode("utf-8", "replace").strip()
            if not s.startswith("data:"):
                continue
            payload = s[5:].strip()
            if payload == "[DONE]":
                break
            try:
                events.append(json.loads(payload))
            except ValueError:
                pass
        return events
    finally:
        conn.close()


def _get_json(port, path, timeout=4.0):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        return json.loads(resp.read().decode())
    finally:
        conn.close()


def _post_json(port, path, body, timeout=6.0):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("POST", path, body=json.dumps(body),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        return json.loads(resp.read().decode())
    finally:
        conn.close()


def test_heartbeat_and_idle_timeout():
    saved = _patch_bridge(hb=0.15, idle=0.55, lock=1.0, stall=10.0)
    backend = FakeBackend()
    backend.mode = "hang"
    srv, port = _start_bridge(backend)
    try:
        events = _stream_events(port, {"session_id": "s1", "text": "hi"})
        hb = [e for e in events if e.get("type") == "heartbeat"]
        errs = [e for e in events if e.get("type") == "error"
                and "backend_idle_timeout" in str(e.get("message", ""))]
        assert hb, f"expected SSE heartbeats, got {events}"
        assert errs, f"expected backend_idle_timeout error, got {events}"
        assert "s1" in backend.cancelled, f"expected backend.cancel, got {backend.cancelled}"
        busy = _get_json(port, "/v1/busy")
        assert busy["streams"] == [], f"activity should be cleaned: {busy}"
    finally:
        _stop_bridge(srv)
        _restore_bridge(saved)


def test_lock_wait_heartbeat_and_timeout():
    saved = _patch_bridge(hb=0.12, idle=5.0, lock=0.45, stall=10.0)
    backend = FakeBackend()
    backend.mode = "wait_release"
    backend.release.clear()
    srv, port = _start_bridge(backend)
    first: list[list[dict]] = []
    th = threading.Thread(target=lambda: first.append(
        _stream_events(port, {"session_id": "s1", "text": "first"}, timeout=6.0)))
    try:
        th.start()
        for _ in range(100):
            if "s1" in backend.busy:
                break
            time.sleep(0.02)
        assert "s1" in backend.busy, "first stream did not start"
        second = _stream_events(port, {"session_id": "s1", "text": "second"}, timeout=4.0)
        assert any(e.get("type") == "heartbeat" and e.get("phase") == "waiting_lock"
                   for e in second), f"expected waiting_lock heartbeat: {second}"
        assert any(e.get("type") == "error" and "session_busy_timeout" in str(e.get("message", ""))
                   for e in second), f"expected session_busy_timeout: {second}"
        backend.release.set()
        th.join(timeout=5)
        assert first and any(e.get("type") == "done" for e in first[0]), f"first failed: {first}"
    finally:
        backend.release.set()
        _stop_bridge(srv)
        _restore_bridge(saved)


def test_busy_streams_and_stalled_cancel():
    saved = _patch_bridge(hb=0.1, idle=0.7, lock=1.0, stall=0.1)
    backend = FakeBackend()
    backend.mode = "delta_then_hang"
    srv, port = _start_bridge(backend)
    result: list[list[dict]] = []
    th = threading.Thread(target=lambda: result.append(
        _stream_events(port, {"session_id": "s1", "text": "hi"}, timeout=5.0)))
    try:
        th.start()
        time.sleep(0.3)
        busy = _get_json(port, "/v1/busy")
        streams = busy.get("streams") or []
        assert streams and streams[0]["session_id"] == "s1", f"busy streams wrong: {busy}"
        assert streams[0]["last_event_age_s"] >= 0.1, f"age not tracked: {streams}"
        assert "s1" in (busy.get("stalled") or []), f"stalled missing: {busy}"
        canceled = _post_json(port, "/v1/cancel", {"session_id": "s1"})
        assert canceled.get("cancelled") is True, f"cancel failed: {canceled}"
        assert "s1" in backend.cancelled
        th.join(timeout=5)
        assert result and any(e.get("type") == "error" for e in result[0]), f"expected idle error: {result}"
    finally:
        _stop_bridge(srv)
        _restore_bridge(saved)


def test_persistent_backend_idle_timeout():
    import persistent_claude_backend as pcb

    backend = object.__new__(pcb.PersistentClaudeBackend)
    backend.repo = Path(".")
    backend._sessions = {"s1": Session(id="s1", backend="claude_sdk")}
    backend._busy = set()
    backend._state_lock = threading.Lock()
    backend._clients = {}
    backend._turn_futures = {}
    backend._record_turn = lambda *a, **k: None
    backend._memory_store = lambda s: None
    backend._recovery_prefix = lambda s: ""
    dropped: list[str] = []

    async def _force_drop_client(sid, wrap=None):
        dropped.append(sid)
        backend._clients.pop(sid, None)

    backend._force_drop_client = _force_drop_client

    class FakeClient:
        async def query(self, text):
            return None

        async def receive_messages(self):
            while True:
                await asyncio.sleep(10)
                yield object()

    async def _ensure_client(s, skill):
        return {"client": FakeClient(), "skill": "", "connect_ms": 0, "reused": False}

    backend._ensure_client = _ensure_client

    old_env = os.environ.get("NIJI_BACKEND_IDLE_TIMEOUT_S")
    os.environ["NIJI_BACKEND_IDLE_TIMEOUT_S"] = "0.2"
    try:
        async def _run():
            items = []
            await backend._run_turn("s1", "hi", None, _Q(items))
            return items
        from queue import Queue

        class _Q:
            def __init__(self, items):
                self.items = items

            def put(self, item):
                self.items.append(item)

        items = asyncio.run(_run())
        assert any(isinstance(x, Event) and x.type == "error"
                   and "backend_idle_timeout" in str(x.data.get("message", ""))
                   for x in items), f"no idle error: {items}"
        assert "s1" in dropped, f"expected force drop: {dropped}"
        assert backend.active_sessions() == [], f"busy not released: {backend._busy}"
    finally:
        if old_env is None:
            os.environ.pop("NIJI_BACKEND_IDLE_TIMEOUT_S", None)
        else:
            os.environ["NIJI_BACKEND_IDLE_TIMEOUT_S"] = old_env


def test_topic_rotation_keeps_recent_and_unanswered():
    """回归：话题轮换不再只留最后 1 轮，recent 里没进转录的消息也会进交接摘要。"""
    from claude_code_backend import ClaudeCodeBackend

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        backend = ClaudeCodeBackend(tmp, sessions_file=tmp / "sessions.json", cwd=tmp)
        async def _empty_summary(prompt):
            return ""
        backend._summarize_handoff = _empty_summary
        backend._segment_text = lambda harness, recent, **kw: ""
        s = Session(id="s1", backend="claude_code", harness_session_id="hs-old",
                    turns=6, recent=[
                        {"user": "旧需求A", "assistant": "回复A"},
                        {"user": "旧需求B", "assistant": ""},
                        {"user": "继续", "assistant": "回复继续"},
                        {"user": "我刚刚发的新需求：参考 freefall 做独立站", "assistant": ""},
                    ])
        backend._sessions["s1"] = s
        out = asyncio.run(backend._apply_rotation(s, "你看到了吗", "topic"))
        assert len(s.recent) == 4, f"topic rotation dropped recent turns: {s.recent}"
        assert any("我刚刚发的新需求" in r["user"] for r in s.recent), s.recent
        assert "我刚刚发的新需求" in out, f"requirement missing from rotated prompt: {out[:800]}"
        assert "旧需求A" in out, f"older recent turns missing from rotated prompt: {out[:800]}"
        assert s.harness_session_id is None and s.turns == 0


def test_persistent_rotation_failure_records_turn_and_releases_busy():
    """回归：轮换抛异常/超时不得吞掉用户消息，也不得把 run 卡在 running。"""
    import persistent_claude_backend as pcb
    from queue import Queue

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        backend = pcb.PersistentClaudeBackend(tmp, sessions_file=tmp / "sessions.json", cwd=tmp)
        backend._sessions["s1"] = Session(id="s1", backend="claude_sdk", harness_session_id="hs1",
                                          turns=5, recent=[{"user": "上一条", "assistant": "好的"}])
        backend._memory_store = lambda s: None
        backend._recovery_prefix = lambda s: ""
        backend._context_reset_reason = lambda s, t: ("topic", "好呀，换话题～")

        async def _boom(s, user_text, reason):
            raise RuntimeError("summarizer exploded")

        async def _ensure(s, skill):
            class FakeClient:
                async def query(self, text):
                    return None

                async def receive_messages(self):
                    while True:
                        await asyncio.sleep(10)
                        yield object()
            return {"client": FakeClient(), "skill": "", "connect_ms": 0, "reused": False}

        backend._apply_rotation = _boom
        backend._ensure_client = _ensure
        backend._drop_client = lambda sid: asyncio.sleep(0)
        old_idle = os.environ.get("NIJI_BACKEND_IDLE_TIMEOUT_S")
        os.environ["NIJI_BACKEND_IDLE_TIMEOUT_S"] = "0.2"
        try:
            q: Queue = Queue()
            asyncio.run(backend._run_turn("s1", "我刚刚发的新需求", None, q))
            items = []
            while not q.empty():
                items.append(q.get_nowait())
            s = backend._sessions["s1"]
            assert any(r.get("user") == "我刚刚发的新需求" for r in s.recent), \
                f"user message not recorded after rotation failure: {s.recent}"
            assert backend.active_sessions() == [], f"busy not released: {backend._busy}"
            assert items and items[-1] is None, f"queue not terminated: {items[-3:]}"
            assert not any(isinstance(x, Event) and x.type == "timing" and x.data.get("context_reset")
                           for x in items), f"rotation should have fallen back: {items}"
        finally:
            backend.shutdown()
            if old_idle is None:
                os.environ.pop("NIJI_BACKEND_IDLE_TIMEOUT_S", None)
            else:
                os.environ["NIJI_BACKEND_IDLE_TIMEOUT_S"] = old_idle


def test_persistent_turn_crash_surfaces_error():
    """回归：后台 turn 协程崩溃时 chat_stream 要立刻报错结束，而不是空等 300s。"""
    import persistent_claude_backend as pcb

    backend = object.__new__(pcb.PersistentClaudeBackend)
    backend._clients = {}
    backend._busy = set()
    backend._state_lock = threading.Lock()
    backend._turn_futures = {}

    async def _crash(session_id, text, skill, q):
        raise RuntimeError("boom-before-any-event")

    backend._run_turn = _crash
    loop = asyncio.new_event_loop()
    th = threading.Thread(target=loop.run_forever, daemon=True)
    th.start()
    backend._loop = loop
    try:
        async def _collect():
            return [ev async for ev in backend.chat_stream("s1", "hi")]
        t0 = time.monotonic()
        evs = asyncio.run(_collect())
        assert time.monotonic() - t0 < 3.0, "chat_stream hung on crashed turn"
        assert any(ev.type == "error" and "boom-before-any-event" in str(ev.data.get("message", ""))
                   for ev in evs), f"crash error not surfaced: {evs}"
    finally:
        loop.call_soon_threadsafe(loop.stop)
        th.join(timeout=2)


def test_claude_code_backend_idle_timeout():
    from claude_code_backend import ClaudeCodeBackend

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        fakebin = tmp / "bin"
        fakebin.mkdir()
        fake_claude = fakebin / "claude"
        fake_claude.write_text("#!/bin/sh\nexec sleep 10\n", encoding="utf-8")
        fake_claude.chmod(fake_claude.stat().st_mode | stat.S_IEXEC)
        backend = ClaudeCodeBackend(tmp, sessions_file=tmp / "sessions.json", cwd=tmp)
        backend._sessions["s1"] = Session(id="s1", backend="claude_code")
        backend._build_system_prompt = lambda skill=None, character="niji": "test"
        backend._memory_store = lambda s: None
        backend._recovery_prefix = lambda s: ""
        backend._record_turn = lambda *a, **k: None
        old_path = os.environ.get("PATH", "")
        old_idle = os.environ.get("NIJI_BACKEND_IDLE_TIMEOUT_S")
        os.environ["PATH"] = f"{fakebin}{os.pathsep}{old_path}"
        os.environ["NIJI_BACKEND_IDLE_TIMEOUT_S"] = "0.3"
        try:
            async def _run():
                return [ev async for ev in backend._chat_stream_impl("s1", "hi", None)]
            events = asyncio.run(_run())
            assert any(ev.type == "error" and "backend_idle_timeout" in str(ev.data.get("message", ""))
                       for ev in events), f"no idle error: {events}"
            assert backend._procs == {}, f"proc not cleaned: {backend._procs}"
        finally:
            os.environ["PATH"] = old_path
            if old_idle is None:
                os.environ.pop("NIJI_BACKEND_IDLE_TIMEOUT_S", None)
            else:
                os.environ["NIJI_BACKEND_IDLE_TIMEOUT_S"] = old_idle


def test_character_persona_switch():
    """多角色：每个角色独立渲染人格；切角色清掉旧 harness 上下文；未知角色回退 niji。"""
    from claude_code_backend import ClaudeCodeBackend

    repo = Path(__file__).resolve().parents[3]
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        backend = ClaudeCodeBackend(repo, sessions_file=tmp / "sessions.json", cwd=repo)
        p_yuzu = backend._persona("yuzu")
        p_mio = backend._persona("mio")
        p_niji = backend._persona("niji")
        assert "小柚" in p_yuzu and "小柚" not in p_mio, "yuzu persona leak"
        assert "霓霓" in p_niji, "niji persona missing"
        s = backend.create_session("t", character="aoi")
        assert s.character == "aoi", s.character
        s.harness_session_id = "harness-old"
        s.turns = 3
        s.recent = [{"user": "hi", "assistant": "yo"}]
        backend._save()
        assert backend.set_session_character(s.id, "rei")
        s2 = backend.get_session(s.id)
        assert s2.character == "rei"
        assert s2.harness_session_id is None and s2.turns == 0 and s2.recent == []
        assert backend._resolve_character("nope") == "niji"
        assert backend._resolve_character("../etc") == "niji"

class WatchdogFake:
    health_ok = True
    health_code = 200
    streams: list[dict] = []
    cancel_calls = 0
    lock = threading.Lock()


class WatchdogHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/v1/health":
            if WatchdogFake.health_ok:
                self._send(200, {"ok": True})
            else:
                self._send(WatchdogFake.health_code, {"ok": False})
        elif self.path == "/v1/busy":
            with WatchdogFake.lock:
                streams = list(WatchdogFake.streams)
            self._send(200, {"sessions": [], "streams": streams, "stalled": [],
                             "stalled_threshold_s": 600})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        if self.path == "/v1/cancel":
            with WatchdogFake.lock:
                WatchdogFake.cancel_calls += 1
            self._send(200, {"cancelled": True, "sessions": ["s1"]})
        else:
            self._send(404, {"error": "not found"})


def _run_watchdog_check(port, state_file):
    return subprocess.run(
        [sys.executable, str(REPO / "scripts" / "bridge_watchdog_check.py"),
         "--url", f"http://127.0.0.1:{port}", "--state", str(state_file)],
        capture_output=True, text=True, timeout=20,
    )


def test_watchdog_check_script():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), WatchdogHandler)
    srv.daemon_threads = True
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    port = srv.server_address[1]
    try:
        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "state.json"
            WatchdogFake.health_ok = False
            WatchdogFake.health_code = 401
            r0 = _run_watchdog_check(port, state_file)
            assert r0.returncode == 0 and "auth failed (HTTP 401)" in r0.stdout, r0
            WatchdogFake.health_code = 500
            r1 = _run_watchdog_check(port, state_file)
            assert r1.returncode == 0 and "health check failed (1/2)" in r1.stdout, r1
            r2 = _run_watchdog_check(port, state_file)
            assert r2.returncode == 12, r2

            WatchdogFake.health_ok = True
            WatchdogFake.streams = [{"session_id": "s1", "last_event_age_s": 700}]
            WatchdogFake.cancel_calls = 0
            r3 = _run_watchdog_check(port, state_file)
            assert r3.returncode == 0 and "cancel sent" in r3.stdout, r3
            assert WatchdogFake.cancel_calls == 1, WatchdogFake.cancel_calls
            r4 = _run_watchdog_check(port, state_file)
            assert r4.returncode == 13, r4

            WatchdogFake.streams = [{"session_id": "s1", "last_event_age_s": 5}]
            r5 = _run_watchdog_check(port, state_file)
            assert r5.returncode == 0 and r5.stdout.strip() == "", r5
    finally:
        srv.shutdown()
        srv.server_close()



def _stream_collect(port, path, body, headers=None, stop_after=None, timeout=6.0):
    """POST SSE，读最多 stop_after 个非心跳事件（None=读到 [DONE]）；返回 (status, events, saw_done)。"""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        hdrs = {"Content-Type": "application/json"}
        if headers:
            hdrs.update(headers)
        conn.request("POST", path, body=json.dumps(body), headers=hdrs)
        resp = conn.getresponse()
        if resp.status != 200:
            return resp.status, [{"type": "_http", "status": resp.status,
                                  "body": resp.read().decode()}], False
        events = []
        saw_done = False
        while True:
            line = resp.readline()
            if not line:
                break
            t = line.decode("utf-8", "replace").strip()
            if not t.startswith("data:"):
                continue
            payload = t[5:].strip()
            if payload == "[DONE]":
                saw_done = True
                break
            try:
                ev = json.loads(payload)
            except ValueError:
                continue
            if ev.get("type") == "heartbeat":
                continue
            events.append(ev)
            if stop_after is not None and len(events) >= stop_after:
                break
        return resp.status, events, saw_done
    finally:
        conn.close()


def test_disconnect_resume_and_dedupe():
    saved = _patch_bridge(hb=0.1, idle=5.0, lock=3.0, stall=10.0)
    tmp = tempfile.mkdtemp()
    old_dir = bridge.CHAT_PENDING_DIR
    bridge.CHAT_PENDING_DIR = Path(tmp)
    backend = FakeBackend()
    backend.mode = "three_deltas"
    srv, port = _start_bridge(backend)
    try:
        # 1) 收到第一个 delta 后客户端硬断（关闭连接）
        st, evs, _ = _stream_collect(port, "/v1/chat/stream",
                                     {"session_id": "s1", "text": "你是谁"},
                                     {"X-Niji-Turn": "T1"}, stop_after=1)
        assert st == 200 and evs and evs[0]["type"] == "delta" and evs[0]["text"] == "a", evs
        # 2) 断着的时候后台 turn 继续跑到底，完成后落盘 pending
        pend = []
        for _ in range(50):
            time.sleep(0.1)
            pend = _get_json(port, "/v1/chat/pending?session_id=s1").get("pending") or []
            if pend and pend[0].get("done"):
                break
        assert pend and pend[0]["done"] and pend[0]["final_text"] == "ab", f"turn did not finish offline: {pend}"
        assert pend[0]["turn"] == "T1", pend
        assert backend.runs == 1, f"backend ran {backend.runs} times"
        # 3) 重连 attach：从 seq=1 续传，拿到剩余 delta + done + [DONE]
        st2, evs2, saw_done = _stream_collect(port, "/v1/chat/attach",
                                              {"session_id": "s1", "turn": "T1", "from": 1})
        assert st2 == 200 and saw_done, (st2, evs2, saw_done)
        assert [e.get("type") for e in evs2] == ["delta", "done"], evs2
        assert evs2[0].get("text") == "b" and evs2[1].get("text") == "ab", evs2
        # 4) 收全后 pending 被确认清除
        pend2 = _get_json(port, "/v1/chat/pending?session_id=s1").get("pending") or []
        assert pend2 == [], f"pending not acked: {pend2}"
        # 5) 同一 turn 重发幂等（不重复跑）
        st3, evs3, done3 = _stream_collect(port, "/v1/chat/stream",
                                           {"session_id": "s1", "text": "你是谁"},
                                           {"X-Niji-Turn": "T1"})
        assert st3 == 200 and done3, (st3, evs3, done3)
        assert [e.get("type") for e in evs3] == ["delta", "delta", "done"], evs3
        assert backend.runs == 1, f"duplicate turn re-ran backend: {backend.runs}"
        # 6) 新 turn 跑起来时断线重连（from=0 全量续传）也正常
        st4, evs4, _ = _stream_collect(port, "/v1/chat/stream",
                                       {"session_id": "s1", "text": "again"},
                                       {"X-Niji-Turn": "T2"}, stop_after=1)
        assert st4 == 200 and backend.runs == 2, (st4, backend.runs)
        time.sleep(0.2)
        st5, evs5, saw5 = _stream_collect(port, "/v1/chat/attach",
                                          {"session_id": "s1", "turn": "T2", "from": 0})
        assert st5 == 200 and saw5, (st5, evs5)
        assert [e.get("type") for e in evs5] == ["delta", "delta", "done"], evs5
    finally:
        bridge.CHAT_PENDING_DIR = old_dir
        _stop_bridge(srv)
        _restore_bridge(saved)

def main() -> int:
    tests = [
        ("heartbeat+idle_timeout", test_heartbeat_and_idle_timeout),
        ("lock_wait_heartbeat+timeout", test_lock_wait_heartbeat_and_timeout),
        ("busy streams+stalled+cancel", test_busy_streams_and_stalled_cancel),
        ("persistent backend idle timeout", test_persistent_backend_idle_timeout),
        ("topic rotation keeps recent+unanswered", test_topic_rotation_keeps_recent_and_unanswered),
        ("persistent rotation failure records turn", test_persistent_rotation_failure_records_turn_and_releases_busy),
        ("persistent turn crash surfaces error", test_persistent_turn_crash_surfaces_error),
        ("claude -p backend idle timeout", test_claude_code_backend_idle_timeout),
        ("character persona switch", test_character_persona_switch),
        ("watchdog check script", test_watchdog_check_script),
        ("disconnect resume+dedupe", test_disconnect_resume_and_dedupe),
    ]
    failed = 0
    _saved_pending_dir = bridge.CHAT_PENDING_DIR
    bridge.CHAT_PENDING_DIR = Path(tempfile.mkdtemp(prefix="bridge-pending-"))
    for name, fn in tests:
        t0 = time.monotonic()
        try:
            fn()
            print(f"PASS {name} ({round((time.monotonic() - t0) * 1000)}ms)")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL {name}: {type(e).__name__}: {e}")
    bridge.CHAT_PENDING_DIR = _saved_pending_dir
    print("ALL PASS" if failed == 0 else f"{failed} FAILED")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
