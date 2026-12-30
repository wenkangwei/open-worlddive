"""Persistent Claude Code backend via official Claude Agent SDK (ClaudeSDKClient).

与 ClaudeCodeBackend 使用同一套外层上下文策略（轮数/话题/体积/空闲轮换 + handoff 摘要 + recent），
但底层保持一个常驻的 Claude Code harness 进程（MCP 常连、无每轮 `claude -p` 冷启动）。

要求：运行 bridge 的 Python 能 import `claude_agent_sdk`（本机为 /usr/bin/python3）。
灰度开关：NIJI_AGENT_BACKEND=claude_sdk；默认仍可用 claude_code(-p) 回退。
"""
from __future__ import annotations

import asyncio
import os
import queue as thread_queue
import sys
import threading
import time
import uuid
from pathlib import Path

from agent_backend import Event, Session
from claude_code_backend import ClaudeCodeBackend

try:  # SDK 只在本后端需要；缺失时 bridge 可选择回退 -p
    from claude_agent_sdk import (
        AssistantMessage,
        ClaudeAgentOptions,
        ClaudeSDKClient,
        ResultMessage,
        StreamEvent,
        ToolResultBlock,
        ToolUseBlock,
        UserMessage,
    )
    _SDK_IMPORT_ERROR = ""
except Exception as _e:  # pragma: no cover
    ClaudeAgentOptions = None  # type: ignore
    ClaudeSDKClient = None  # type: ignore
    AssistantMessage = ResultMessage = StreamEvent = ToolResultBlock = ToolUseBlock = UserMessage = ()  # type: ignore
    _SDK_IMPORT_ERROR = f"{type(_e).__name__}: {_e}"


def _env_timeout(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


class PersistentClaudeBackend(ClaudeCodeBackend):
    name = "claude_sdk"
    capabilities = {"stream", "resume", "skills", "tools", "mcp", "vision", "persistent"}

    def __init__(self, repo_root: Path, *args, **kwargs):
        super().__init__(repo_root, *args, **kwargs)
        self._loop = asyncio.new_event_loop()
        self._loop_thread = threading.Thread(
            target=self._loop.run_forever, daemon=True, name="claude-sdk-event-loop"
        )
        self._loop_thread.start()
        self._clients: dict[str, dict] = {}
        self._busy: set[str] = set()
        self._state_lock = threading.Lock()
        self._turn_futures: dict[str, object] = {}
        self._mcp_python = sys.executable
        self.mcp_servers = {
            "pocketmcp": {
                "command": self._mcp_python,
                "args": [str(self.repo / "skills/hardware/phone-use/scripts/pocketmcp_mcp.py")],
            },
            "feishukb": {
                "command": self._mcp_python,
                "args": [str(self.repo / "skills/software/feishu-kb/scripts/feishu_kb_mcp.py")],
            },
            "localfiles": {
                "command": self._mcp_python,
                "args": [str(self.repo / "apps/companion/backend/local_files_mcp.py")],
            },
            "pcuse": {
                "command": self._mcp_python,
                "args": [str(self.repo / "skills/hardware/pc-use/scripts/pc_use_mcp.py")],
            },
        }
        self.agent_home = self.repo / "apps" / "companion" / "agent-home"
        if not self.agent_home.is_dir():
            self.agent_home = self.repo

    # ---------- contract ----------

    def health(self) -> dict:
        sdk_ok = ClaudeSDKClient is not None
        try:
            import subprocess
            out = subprocess.run(["claude", "--version"], capture_output=True, text=True, timeout=10)
            version = out.stdout.strip() or out.stderr.strip()
        except Exception as e:  # noqa: BLE001
            version = f"unavailable: {e}"
        return {
            "ok": sdk_ok,
            "backend": self.name,
            "version": version,
            "sdk": sdk_ok,
            "sdk_error": _SDK_IMPORT_ERROR,
            "persona_chars": len(self._persona()),
            "capabilities": sorted(self.capabilities),
        }

    def active_sessions(self) -> list[str]:
        with self._state_lock:
            return sorted(self._busy)

    def shutdown(self) -> None:
        """bridge 退出时断开所有常驻 SDK client（终止其 Claude Code 子进程），避免孤儿。"""
        for sid in list(self._clients):
            try:
                fut = asyncio.run_coroutine_threadsafe(self._drop_client(sid), self._loop)
                fut.result(timeout=3)
            except Exception:
                pass
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
        except Exception:
            pass

    async def cancel(self, session_id: str) -> bool:
        with self._state_lock:
            busy = session_id in self._busy
            wrap = self._clients.get(session_id)
            turn_fut = self._turn_futures.get(session_id)
        if not busy and wrap is None and turn_fut is None:
            return False

        async def _do_cancel() -> None:
            client = wrap.get("client") if wrap else None
            if client is not None:
                try:
                    await asyncio.wait_for(client.interrupt(), timeout=3)
                except Exception:
                    pass
            if turn_fut is not None and not turn_fut.done():
                await asyncio.sleep(0.5)
            if turn_fut is not None and not turn_fut.done():
                # interrupt 无效：强制断开常驻 client（杀子进程）并取消 turn，避免 _busy 永久占用
                await self._force_drop_client(session_id, wrap)
                turn_fut.cancel()

        try:
            asyncio.run_coroutine_threadsafe(_do_cancel(), self._loop).result(timeout=12)
        except Exception:
            try:
                asyncio.run_coroutine_threadsafe(self._drop_client(session_id), self._loop)
            except Exception:
                pass
        return True

    async def chat_stream(self, session_id: str, text: str, skill: str | None = None):
        """把持久事件循环里的一轮事件搬回 bridge 当前 asyncio.run 循环。"""
        if ClaudeSDKClient is None:
            yield Event("error", {"message": f"claude_agent_sdk unavailable: {_SDK_IMPORT_ERROR}"})
            return
        q: thread_queue.Queue = thread_queue.Queue()
        fut = asyncio.run_coroutine_threadsafe(
            self._run_turn(session_id, text, skill, q), self._loop
        )
        with self._state_lock:
            self._turn_futures[session_id] = fut
        try:
            while True:
                try:
                    item = q.get_nowait()
                except thread_queue.Empty:
                    # 后台 turn 异常退出时不会有人 put(None)：主动收尾并把异常抛给调用方，
                    # 避免 bridge 侧空等到 300s idle timeout。
                    if fut.done():
                        exc = None
                        try:
                            exc = fut.exception()
                        except BaseException:
                            exc = None
                        if exc is not None:
                            yield Event("error", {
                                "message": f"turn crashed: {type(exc).__name__}: {exc}"[:300],
                            })
                        break
                    await asyncio.sleep(0.02)
                    continue
                if item is None:
                    break
                yield item
        finally:
            with self._state_lock:
                if self._turn_futures.get(session_id) is fut:
                    self._turn_futures.pop(session_id, None)
            if not fut.done():
                fut.cancel()

    # ---------- persistent client internals (run on self._loop) ----------

    def _set_busy(self, session_id: str, busy: bool) -> None:
        with self._state_lock:
            if busy:
                self._busy.add(session_id)
            else:
                self._busy.discard(session_id)

    async def _disconnect_wrap(self, wrap: dict) -> None:
        client = wrap.get("client")
        wrap["client"] = None
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass

    async def _drop_client(self, session_id: str) -> None:
        wrap = self._clients.pop(session_id, None)
        if wrap is not None:
            await self._disconnect_wrap(wrap)

    async def _force_drop_client(self, session_id: str, wrap: dict | None = None) -> None:
        """中断并断开常驻 client（超时/取消/卡死恢复用）；任何异常都不能阻塞清理。"""
        client = (wrap or self._clients.get(session_id) or {}).get("client")
        if client is not None:
            try:
                await asyncio.wait_for(client.interrupt(), timeout=3)
            except Exception:
                pass
        try:
            await asyncio.wait_for(self._drop_client(session_id), timeout=10)
        except Exception:
            w = self._clients.pop(session_id, None)
            if w is not None and w.get("client") is not None:
                try:
                    await asyncio.wait_for(w["client"].disconnect(), timeout=2)
                except Exception:
                    pass

    def _env(self, s: Session | None = None) -> dict[str, str]:
        env = {**os.environ, **self._memory_env(s)}
        no_proxy = env.get("NO_PROXY", "")
        for item in ("localhost", "127.0.0.1", "::1", "100.64.0.3", "100.64.0.1",
                     "100.64.0.2", "niji-phone", "mar-lx3a", ".example.ts.net", ".ts.net",
                     "192.168.1.10", "192.168.1.20"):
            if item not in no_proxy:
                no_proxy = f"{no_proxy},{item}" if no_proxy else item
        env["NO_PROXY"] = no_proxy
        env["no_proxy"] = no_proxy
        return env

    def _options_for(self, s: Session, skill: str | None) -> "ClaudeAgentOptions":
        allowed_s, disallowed_s = self.effective_tools(s)
        allowed = [x.strip() for x in allowed_s.split(",") if x.strip()]
        disallowed = [x.strip() for x in disallowed_s.split(",") if x.strip()]
        system = self._build_system_prompt(skill)
        skills_on = self.skills_enabled(s)
        kwargs: dict = dict(
            cwd=str(self.agent_home),
            # 原生 Skill（skill-creator 等）需要 user 设置/插件发现；未开启时保持完全隔离
            setting_sources=["user"] if skills_on else (),
            skills="all" if skills_on else [],
            system_prompt={"type": "preset", "preset": "claude_code", "append": system},
            mcp_servers=self.mcp_servers,
            allowed_tools=allowed,
            disallowed_tools=disallowed,
            include_partial_messages=True,
            # SDK 默认 JSON 帧上限 1MB；截图/读大文件/工具输出容易超限 → 64MB
            max_buffer_size=64 * 1024 * 1024,
            env=self._env(s),
            load_timeout_ms=30_000,
        )
        if s.harness_session_id:
            kwargs["resume"] = s.harness_session_id
        return ClaudeAgentOptions(**kwargs)

    async def _ensure_client(self, s: Session, skill: str | None) -> dict:
        want_skill = (skill or "").strip()
        grants_sig = None if s.tool_grants is None else tuple(sorted(set(s.tool_grants)))
        wrap = self._clients.get(s.id)
        if (wrap is not None and wrap.get("skill") == want_skill
                and wrap.get("tool_grants") == grants_sig
                and wrap.get("client") is not None):
            return wrap
        if wrap is not None:
            await self._disconnect_wrap(wrap)
            self._clients.pop(s.id, None)
        t0 = time.monotonic()
        resume_id = s.harness_session_id
        connect_timeout = _env_timeout("NIJI_BACKEND_CONNECT_TIMEOUT_S", 60.0)
        client = ClaudeSDKClient(self._options_for(s, skill))
        try:
            if connect_timeout > 0:
                await asyncio.wait_for(client.connect(), timeout=connect_timeout)
            else:
                await client.connect()
        except Exception:
            try:
                await asyncio.wait_for(client.disconnect(), timeout=2)
            except Exception:
                pass
            if not resume_id:
                raise
            # resume 失败（旧会话不存在/损坏）→ 重新开一个干净会话
            print(f"[claude_backend] resume failed session={s.id} old={resume_id}; starting fresh", flush=True)
            s.harness_session_id = None
            client = ClaudeSDKClient(self._options_for(s, skill))
            if connect_timeout > 0:
                await asyncio.wait_for(client.connect(), timeout=connect_timeout)
            else:
                await client.connect()
        ms = round((time.monotonic() - t0) * 1000)
        wrap = {"client": client, "skill": want_skill, "tool_grants": grants_sig,
                "connect_ms": ms, "created_at": time.time(), "reused": False}
        self._clients[s.id] = wrap
        return wrap

    def _translate_message(self, msg) -> list[Event]:
        events: list[Event] = []
        if isinstance(msg, StreamEvent):
            ev = getattr(msg, "event", None) or {}
            if ev.get("type") == "content_block_delta":
                delta = ev.get("delta") or {}
                if delta.get("type") == "text_delta" and delta.get("text"):
                    events.append(Event("delta", {"text": delta["text"]}))
            return events
        if isinstance(msg, AssistantMessage):
            for block in getattr(msg, "content", []) or []:
                if isinstance(block, ToolUseBlock):
                    events.append(Event("tool_call", {
                        "id": getattr(block, "id", ""),
                        "name": getattr(block, "name", ""),
                        "input": getattr(block, "input", {}) or {},
                    }))
                elif isinstance(block, ToolResultBlock):
                    events.append(Event("tool_result", {
                        "tool_use_id": getattr(block, "tool_use_id", ""),
                        "content": str(getattr(block, "content", "") or "")[:2000],
                        "is_error": bool(getattr(block, "is_error", False)),
                    }))
            return events
        if isinstance(msg, UserMessage):
            content = getattr(msg, "content", None)
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, ToolResultBlock):
                        events.append(Event("tool_result", {
                            "tool_use_id": getattr(block, "tool_use_id", ""),
                            "content": str(getattr(block, "content", "") or "")[:2000],
                            "is_error": bool(getattr(block, "is_error", False)),
                        }))
            return events
        return events

    async def _run_turn(self, session_id: str, text: str, skill: str | None,
                        q: thread_queue.Queue) -> None:
        s = self._sessions.get(session_id)
        if s is None:
            q.put(Event("error", {"message": f"unknown session: {session_id}"}))
            q.put(None)
            return

        user_text = text
        store = None
        run_id = ""
        status, error_msg = "failed", ""
        reset_reason, reset_notice = "", ""
        rotated = False
        final_text = ""
        streamed_parts: list[str] = []
        got_result = False
        # 整轮（含轮换/摘要/建 client）都放在 try 内：任何异常或取消都必须走 finally，
        # 把用户消息记进 recent、把 run 标成终态，绝不能静默吞掉或卡在 running。
        try:
            try:
                store = self._memory_store(s)
                run = store.run_start(s.id, text, meta={"skill": skill or ""})
                run_id = run["id"]
                store.checkpoint_save(run_id, s.id, {
                    "phase": "start", "user_text": (text or "")[:1000],
                    "turns": s.turns, "recent": s.recent[-2:],
                }, label="turn_start")
                recovery_brief = store.recovery_brief(s.id)
            except Exception:
                store, run_id, recovery_brief = None, "", ""
            if s.harness_session_id:
                reset_reason, reset_notice = self._context_reset_reason(s, user_text)
            rotated = bool(reset_reason)
            if reset_reason:
                q.put(Event("notice", {"text": reset_notice, "reason": reset_reason}))
                try:
                    text = await asyncio.wait_for(
                        self._apply_rotation(s, user_text, reset_reason),
                        timeout=max(45.0, self.handoff_timeout_s * 2),
                    )
                except Exception as e:  # noqa: BLE001
                    # 轮换失败/超时（如摘要器卡住）：放弃本次轮换，保留旧 harness 会话继续本轮，
                    # 用户消息不会因为“切话题”而丢。
                    print(f"[claude_backend] rotation failed session={session_id}: "
                          f"{type(e).__name__}: {e}; fallback to current session", flush=True)
                    rotated, reset_reason, reset_notice = False, "", ""
                    text = user_text
                else:
                    try:
                        await asyncio.wait_for(self._drop_client(session_id), timeout=15.0)
                    except Exception as e:  # noqa: BLE001
                        print(f"[claude_backend] drop_client after rotation failed session={session_id}: "
                              f"{type(e).__name__}: {e}", flush=True)
                        self._clients.pop(session_id, None)
            elif not s.harness_session_id:
                rec = self._recovery_prefix(s)
                if rec:
                    print(f"[claude_backend] recovery prefix injected session={session_id} chars={len(rec)}", flush=True)
                    text = rec + "\n\n[当前用户消息]\n" + text
            if recovery_brief:
                text = recovery_brief + "\n\n" + text
            if store is not None and not s.harness_session_id:
                mem_ctx = self._memory_prompt_context(store, user_text)
                if mem_ctx:
                    text = mem_ctx + "\n\n" + text

            self._set_busy(session_id, True)
            wrap = await self._ensure_client(s, skill)
            q.put(Event("timing", {
                "phase": "spawned",
                "spawn_ms": wrap.get("connect_ms", 0) if not wrap.get("reused") else 0,
                "context_reset": rotated,
                "context_reset_reason": reset_reason,
                "context_notice": reset_notice,
                "context_resets": s.context_resets,
                "handoff_chars": len(s.handoff or ""),
                "harness_turns": s.turns,
                "persistent": True,
            }))
            wrap["reused"] = True
            client = wrap["client"]
            query_timeout = _env_timeout("NIJI_BACKEND_QUERY_TIMEOUT_S", 60.0)
            if query_timeout > 0:
                await asyncio.wait_for(client.query(text), timeout=query_timeout)
            else:
                await client.query(text)
            idle_timeout = _env_timeout("NIJI_BACKEND_IDLE_TIMEOUT_S", 300.0)
            ait = client.receive_messages().__aiter__()
            last_hb = time.monotonic()
            while True:
                try:
                    if idle_timeout > 0:
                        msg = await asyncio.wait_for(ait.__anext__(), timeout=idle_timeout)
                    else:
                        msg = await ait.__anext__()
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError:
                    status = "failed"
                    error_msg = f"backend_idle_timeout: no message for {round(idle_timeout)}s"
                    q.put(Event("error", {"message": error_msg}))
                    await self._force_drop_client(session_id, wrap)
                    break
                for ev in self._translate_message(msg):
                    if ev.type == "delta":
                        streamed_parts.append(str(ev.data.get("text") or ""))
                    if store is not None and run_id:
                        self._memory_observe(store, run_id, s, ev)
                    q.put(ev)
                if time.monotonic() - last_hb >= 5.0:
                    # SDK 思考/长工具静默期也回传存活心跳（bridge 以真实事件做空闲超时）
                    last_hb = time.monotonic()
                    q.put(Event("heartbeat", {"phase": "backend", "source": "sdk"}))
                if isinstance(msg, ResultMessage):
                    got_result = True
                    final_text = msg.result or "".join(streamed_parts)
                    if getattr(msg, "session_id", None):
                        s.harness_session_id = msg.session_id
                    is_err = bool(getattr(msg, "is_error", False))
                    status = "failed" if is_err else "done"
                    if is_err:
                        error_msg = final_text[:500] or "result error"
                    q.put(Event("done", {
                        "text": final_text,
                        "session_id": session_id,
                        "harness_session_id": s.harness_session_id,
                        "is_error": is_err,
                        "usage": getattr(msg, "usage", None) or {},
                        "total_cost_usd": getattr(msg, "total_cost_usd", None),
                        "duration_ms": getattr(msg, "duration_ms", None),
                    }))
                    break
            if not got_result and not error_msg:
                status, error_msg = "incomplete", "stream ended without result"
        except asyncio.CancelledError:
            status, error_msg = "cancelled", "client_disconnected"
            try:
                await asyncio.wait_for(self._force_drop_client(session_id), timeout=8.0)
            except BaseException:
                pass
            raise
        except Exception as e:  # noqa: BLE001
            status, error_msg = "failed", f"{type(e).__name__}: {e}"[:400]
            print(f"[claude_backend] turn failed session={session_id}: {error_msg}", flush=True)
            try:
                q.put(Event("error", {"message": error_msg}))
            except Exception:
                pass
            try:
                await asyncio.wait_for(self._force_drop_client(session_id), timeout=8.0)
            except BaseException:
                pass
        finally:
            self._set_busy(session_id, False)
            try:
                self._record_turn(s, user_text, final_text)
            except Exception:
                pass
            if store is not None and run_id:
                try:
                    store.run_finish(run_id, status, error=error_msg,
                                     meta={"final_chars": len(final_text)})
                    store.checkpoint_save(run_id, s.id, {
                        "phase": "finish", "status": status,
                        "error": error_msg[:300], "final_preview": final_text[:600],
                    }, label="turn_finish")
                    self._memory_update_working(store, s, user_text, final_text)
                except Exception:
                    pass
            try:
                q.put(None)
            except Exception:
                pass
