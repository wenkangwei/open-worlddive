"""Claude Code headless backend.

One `claude -p` process per turn:
  first turn: --session-id <uuid>
  later:      --resume <harness_session_id>
Streaming: --output-format stream-json --include-partial-messages --verbose

Claude Code is an external harness; this adapter is the only place that knows it.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path

from agent_backend import AgentBackend, Event, Session, Skill
from agent_memory import MemoryStore, format_memories

# ---- 工具授权分组（手机 App「工具授权」面板控制；默认全开） ----
POCKETMCP_TOOLS = [
    "mcp__pocketmcp__launch_app", "mcp__pocketmcp__list_apps",
    "mcp__pocketmcp__device_info", "mcp__pocketmcp__screen_state",
    "mcp__pocketmcp__take_screenshot", "mcp__pocketmcp__notifications",
    "mcp__pocketmcp__accessibility_control", "mcp__pocketmcp__shell",
    "mcp__pocketmcp__tap", "mcp__pocketmcp__intelligent_action",
    "mcp__pocketmcp__global_action", "mcp__pocketmcp__bubble_expression",
    "mcp__pocketmcp__bubble_chat", "mcp__pocketmcp__workflow_automation",
    "mcp__pocketmcp__smart_notification_manager",
    "mcp__pocketmcp__search_screen", "mcp__pocketmcp__scroll_screen",
    "mcp__pocketmcp__ocr_guide",
]
FEISHU_TOOLS = [
    "mcp__feishukb__list_spaces", "mcp__feishukb__list_nodes",
    "mcp__feishukb__read_node", "mcp__feishukb__search",
    "mcp__feishukb__create_doc", "mcp__feishukb__append_doc",
    "mcp__feishukb__append_image", "mcp__feishukb__move_node",
]
LOCALFILES_TOOLS = [
    "mcp__localfiles__read_file", "mcp__localfiles__read_image",
    "mcp__localfiles__voice_clone_setup", "mcp__localfiles__voice_clone_list",
    "mcp__localfiles__voice_clone_use", "mcp__localfiles__voice_clone_rename",
    "mcp__localfiles__voice_clone_delete", "mcp__localfiles__notify_queue",
    "mcp__localfiles__phone_skill", "mcp__localfiles__niji_proactive",
    "mcp__localfiles__memory",
]
WORKSPACE_TOOLS = ["mcp__localfiles__workspace"]
PCUSE_TOOLS = [
    "mcp__pcuse__pc_status", "mcp__pcuse__pc_screenshot", "mcp__pcuse__pc_windows",
    "mcp__pcuse__pc_focus", "mcp__pcuse__pc_launch", "mcp__pcuse__pc_move",
    "mcp__pcuse__pc_click", "mcp__pcuse__pc_drag", "mcp__pcuse__pc_scroll",
    "mcp__pcuse__pc_key", "mcp__pcuse__pc_type",
]
VOICE_CALL_TOOLS = [
    "mcp__pocketmcp__voice_record", "mcp__pocketmcp__transcribe_audio",
    "mcp__pocketmcp__call_audio", "mcp__pocketmcp__volume_control",
]
CLAUDE_BASH_TOOLS = ["Bash"]
CLAUDE_READ_TOOLS = ["Read", "Glob", "Grep"]
CLAUDE_WRITE_TOOLS = ["Write", "Edit"]
CLAUDE_SKILL_TOOLS = ["Skill"]
BUILTIN_RESEARCH_TOOLS = ["WebSearch", "WebFetch", "Agent", "Task"]
TOOL_GROUPS = {
    "web_search": ["WebSearch"],
    "web_fetch": ["WebFetch"],
    "agent": ["Agent", "Task"],
    "pocketmcp": POCKETMCP_TOOLS,
    "feishu": FEISHU_TOOLS,
    "localfiles": LOCALFILES_TOOLS,
    "workspace": WORKSPACE_TOOLS,
    # Windows 电脑控制（受 .agent/pc_use/config.json 权限闸门独立门控）
    "pcuse": PCUSE_TOOLS,
    # 实验性通话语音桥（高隐私/高权限，默认关闭，手机前端工具授权手动开启）
    "voice_call": VOICE_CALL_TOOLS,
    # Claude Code 原生工具/技能（高权限，默认关闭，仅前端用户手动开启）
    "claude_bash": CLAUDE_BASH_TOOLS,
    "claude_read": CLAUDE_READ_TOOLS,
    "claude_write": CLAUDE_WRITE_TOOLS,
    "claude_skills": CLAUDE_SKILL_TOOLS,
}
DEFAULT_ON_TOOL_GRANTS = [
    "web_search", "web_fetch", "agent", "pocketmcp", "feishu", "localfiles", "workspace",
    "pcuse",
]
# 兼容旧名：None=默认开启集合（不含原生高权限组）
DEFAULT_TOOL_GRANTS = DEFAULT_ON_TOOL_GRANTS
DEFAULT_ALLOWED_TOOLS = (BUILTIN_RESEARCH_TOOLS + POCKETMCP_TOOLS + FEISHU_TOOLS
                         + LOCALFILES_TOOLS + WORKSPACE_TOOLS + PCUSE_TOOLS)


def _ts() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _frontmatter(text: str) -> dict:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    out = {}
    for ln in lines[1:]:
        if ln.strip() == "---":
            break
        if ":" in ln:
            k, _, v = ln.partition(":")
            out[k.strip()] = v.strip().strip("\"'")
    return out


class ClaudeCodeBackend(AgentBackend):
    name = "claude_code"
    capabilities = {"stream", "resume", "skills", "tools", "mcp", "vision"}

    def __init__(
        self,
        repo_root: Path,
        persona_pack: str = "niji",
        sessions_file: Path | None = None,
        cwd: Path | None = None,
        disallowed_tools: str | None = None,
        allowed_tools: str | None = None,
    ):
        self.repo = repo_root
        self.persona_pack = persona_pack
        self.cwd = cwd or repo_root
        env_sf = os.environ.get("NIJI_SESSIONS_FILE", "").strip()
        self.sessions_file = sessions_file or (Path(env_sf) if env_sf else (
            repo_root / ".agent" / "data" / "companion" / "sessions.json"))
        self.disallowed_tools = disallowed_tools or os.environ.get(
            "NIJI_DISALLOWED_TOOLS",
            "Bash,Edit,Write,Read,Glob,Grep",
        )
        # 基础 allowed（含 WebSearch/WebFetch/Agent/Task + MCP 白名单）；实际每轮再按
        # Session.tool_grants 过滤（手机 App 工具授权开关）。
        self.allowed_tools = allowed_tools or os.environ.get(
            "NIJI_ALLOWED_TOOLS", ",".join(DEFAULT_ALLOWED_TOOLS)
        )
        self._sessions: dict[str, Session] = {}
        self._procs: dict[str, asyncio.subprocess.Process] = {}
        self.characters = self._load_characters()
        self._persona_cache: dict[str, str] = {}
        # ② 主会话上下文治理：累计 N 轮后换新 harness 会话并带上最近几轮对话摘要
        # NIJI_SESSION_MAX_TURNS=0 可关闭；NIJI_SESSION_KEEP_RECENT 控制携带轮数。
        try:
            self.max_turns = int(os.environ.get("NIJI_SESSION_MAX_TURNS", "60"))
        except ValueError:
            self.max_turns = 60
        try:
            self.keep_recent = max(0, int(os.environ.get("NIJI_SESSION_KEEP_RECENT", "4")))
        except ValueError:
            self.keep_recent = 4
        try:
            self.session_max_chars = int(os.environ.get("NIJI_SESSION_MAX_CHARS", "180000"))
        except ValueError:
            self.session_max_chars = 180000
        try:
            self.session_idle_hours = float(os.environ.get("NIJI_SESSION_IDLE_HOURS", "12"))
        except ValueError:
            self.session_idle_hours = 12.0
        self.topic_switch = os.environ.get("NIJI_TOPIC_SWITCH", "1").strip().lower() not in ("0", "false", "off", "no")
        try:
            self.topic_min_turns = int(os.environ.get("NIJI_TOPIC_MIN_TURNS", "4"))
        except ValueError:
            self.topic_min_turns = 4
        try:
            self.topic_overlap = float(os.environ.get("NIJI_TOPIC_OVERLAP_THRESHOLD", "0.15"))
        except ValueError:
            self.topic_overlap = 0.15
        self.handoff_summary = os.environ.get("NIJI_HANDOFF_SUMMARY", "1").strip().lower() not in ("0", "false", "off", "no")
        try:
            self.handoff_timeout_s = float(os.environ.get("NIJI_HANDOFF_TIMEOUT_S", "25"))
        except ValueError:
            self.handoff_timeout_s = 25.0
        try:
            self.handoff_max_chars = int(os.environ.get("NIJI_HANDOFF_MAX_CHARS", "1500"))
        except ValueError:
            self.handoff_max_chars = 1500
        self._load()

    # ---------- persistence ----------

    def _load(self) -> None:
        try:
            raw = json.loads(self.sessions_file.read_text(encoding="utf-8"))
            for item in raw.get("sessions", []):
                s = Session(**item)
                self._sessions[s.id] = s
        except (OSError, ValueError, TypeError):
            pass

    def _save(self) -> None:
        self.sessions_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.sessions_file.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"sessions": [s.to_dict() for s in self._sessions.values()]},
                       ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.sessions_file)

    # ---------- contract ----------

    def health(self) -> dict:
        try:
            out = subprocess.run(["claude", "--version"], capture_output=True, text=True, timeout=10)
            version = out.stdout.strip() or out.stderr.strip()
        except (OSError, subprocess.TimeoutExpired) as e:
            return {"ok": False, "backend": self.name, "error": str(e)}
        return {
            "ok": True,
            "backend": self.name,
            "version": version,
            "capabilities": sorted(self.capabilities),
            "persona_chars": len(self._persona()),
        }

    def list_skills(self) -> list[Skill]:
        found: dict[str, Skill] = {}
        roots: list[tuple[Path, str]] = [(self.repo / "skills", "repo")]
        home = Path.home() / ".claude" / "skills"
        if home.is_dir():
            roots.append((home, "user"))
        project = self.repo / ".claude" / "skills"
        if project.is_dir():
            roots.append((project, "project"))
        for root, source in roots:
            for p in sorted(root.rglob("SKILL.md")):
                try:
                    text = p.read_text(encoding="utf-8")
                except OSError:
                    continue
                meta = _frontmatter(text)
                name = meta.get("name") or p.parent.name
                sid = p.parent.relative_to(root).as_posix() if source != "user" else f"user:{p.parent.name}"
                found[sid] = Skill(id=sid, name=name, description=meta.get("description", ""),
                                   source=source, path=str(p))
        return sorted(found.values(), key=lambda s: s.id)

    def _load_characters(self) -> dict[str, dict]:
        reg = self.repo / "skills" / "software" / "persona-engine" / "packs" / "registry.json"
        try:
            data = json.loads(reg.read_text(encoding="utf-8"))
            chars = {str(c["id"]): c for c in data.get("characters", []) if c.get("id")}
            if chars:
                return chars
        except (OSError, ValueError, TypeError):
            pass
        return {"niji": {"id": "niji", "name": "霓霓Niji"}}

    def _resolve_character(self, character: str | None) -> str:
        cid = str(character or "niji").strip().lower()
        if cid in self.characters:
            pack_dir = self.repo / "skills" / "software" / "persona-engine" / "packs" / cid
            if pack_dir.is_dir():
                return cid
        return "niji"

    def _character_label(self, cid: str) -> str:
        if cid == "niji":
            return "霓霓Niji"
        meta = self.characters.get(cid) or {}
        return str(meta.get("name") or "霓霓Niji")

    def set_session_character(self, session_id: str, character: str) -> bool:
        """切换会话的陪伴角色；角色变了就清掉旧角色的 harness 上下文（新人格从干净对话开始）。"""
        s = self._sessions.get(session_id)
        if s is None:
            return False
        cid = self._resolve_character(character)
        if getattr(s, "character", "niji") != cid:
            s.character = cid
            s.harness_session_id = None
            s.turns = 0
            s.context_chars = 0
            s.recent = []
            s.handoff = ""
            s.updated_at = _ts()
            self._save()
        return True

    def create_session(self, title: str = "", character: str = "niji") -> Session:
        sid = f"niji-{uuid.uuid4().hex[:12]}"
        now = _ts()
        s = Session(id=sid, backend=self.name, title=title or "Niji Phone", created_at=now, updated_at=now,
                    workspace_id=os.environ.get("NIJI_MEMORY_WORKSPACE_ID") or "niji",
                    agent_id=os.environ.get("NIJI_MEMORY_AGENT_ID") or "niji-phone",
                    character=self._resolve_character(character))
        self._sessions[sid] = s
        self._save()
        return s

    def list_sessions(self) -> list[Session]:
        return sorted(self._sessions.values(), key=lambda s: s.updated_at, reverse=True)

    def get_session(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def set_tool_grants(self, session_id: str, grants: list[str] | tuple[str, ...]) -> bool:
        """手机 App 下发的工具组授权（仅本机用户可改；bridge 鉴权后写入 session）。"""
        s = self._sessions.get(session_id)
        if s is None or not isinstance(grants, (list, tuple)):
            return False
        clean = [str(x).strip() for x in grants if str(x).strip() in TOOL_GROUPS]
        s.tool_grants = list(dict.fromkeys(clean))
        self._save()
        return True

    def enabled_tool_groups(self, s: Session | None) -> set[str]:
        """None=默认开启集合；显式 list（可为 []）=只开列出的组。"""
        grants = s.tool_grants if (s is not None and s.tool_grants is not None) else DEFAULT_ON_TOOL_GRANTS
        return {str(x).strip() for x in grants if str(x).strip() in TOOL_GROUPS}

    def skills_enabled(self, s: Session | None) -> bool:
        return "claude_skills" in self.enabled_tool_groups(s)

    def effective_tools(self, s: Session | None) -> tuple[str, str]:
        """按 session.tool_grants 过滤 allowed/disallowed；默认开启基础组，原生高权限组默认关闭。"""
        base_allowed = [x.strip() for x in self.allowed_tools.split(",") if x.strip()]
        base_disallowed = [x.strip() for x in self.disallowed_tools.split(",") if x.strip()]
        enabled = self.enabled_tool_groups(s)
        allowed = list(base_allowed)
        disallowed = list(base_disallowed)
        for gid, tools in TOOL_GROUPS.items():
            for tool in tools:
                if gid in enabled:
                    if tool not in allowed:
                        allowed.append(tool)
                    if tool in disallowed:
                        disallowed.remove(tool)
                else:
                    if tool in allowed:
                        allowed.remove(tool)
                    if tool not in disallowed:
                        disallowed.append(tool)
        return ",".join(dict.fromkeys(allowed)), ",".join(dict.fromkeys(disallowed))

    async def cancel(self, session_id: str) -> bool:
        p = self._procs.get(session_id)
        if p and p.returncode is None:
            p.terminate()
            return True
        return False

    def active_sessions(self) -> list[str]:
        """当前有 claude -p 回合在跑的 session id（手机/队列调度用来判断忙闲）。"""
        return [sid for sid, p in self._procs.items() if getattr(p, "returncode", None) is None]

    def shutdown(self) -> None:
        """bridge 退出时终止仍在跑的 claude -p 子进程，避免孤儿继续操作手机。"""
        for proc in list(self._procs.values()):
            try:
                proc.terminate()
            except Exception:
                pass
        self._procs.clear()

    async def chat_stream(self, session_id: str, text: str, skill: str | None = None):
        """Turn wrapper: run/checkpoint ledger + one-shot recovery + working memory."""
        s = self._sessions.get(session_id)
        if s is None:
            yield Event("error", {"message": f"unknown session: {session_id}"})
            return
        try:
            store = self._memory_store(s)
        except Exception:
            store = None
        run_id = ""
        status, error_msg, final_text = "failed", "", ""
        try:
            recovery_brief = ""
            if store is not None:
                try:
                    run = store.run_start(s.id, text, meta={"skill": skill or ""})
                    run_id = run["id"]
                    store.checkpoint_save(run_id, s.id, {
                        "phase": "start", "user_text": (text or "")[:1000],
                        "turns": s.turns, "recent": s.recent[-2:],
                    }, label="turn_start")
                    recovery_brief = store.recovery_brief(s.id)
                except Exception:
                    store, run_id, recovery_brief = None, "", ""
            async for ev in self._chat_stream_impl(session_id, text, skill,
                                                   run_id=run_id,
                                                   recovery_brief=recovery_brief,
                                                   store=store):
                if store is not None:
                    self._memory_observe(store, run_id, s, ev)
                if ev.type == "done":
                    final_text = str(ev.data.get("text") or "")
                    if ev.data.get("is_error"):
                        status, error_msg = "failed", final_text[:500] or "result error"
                    else:
                        status = "done"
                elif ev.type == "error":
                    status = "failed"
                    error_msg = str(ev.data.get("message") or "error")[:500]
                yield ev
        except asyncio.CancelledError:
            status, error_msg = "cancelled", "client_disconnected"
            raise
        except Exception as e:
            status, error_msg = "failed", f"{type(e).__name__}: {e}"[:500]
            raise
        finally:
            if status == "failed" and not error_msg:
                status, error_msg = "incomplete", "stream ended without result"
            if store is not None and run_id:
                try:
                    store.run_finish(run_id, status, error=error_msg,
                                     meta={"final_chars": len(final_text)})
                    store.checkpoint_save(run_id, s.id, {
                        "phase": "finish", "status": status,
                        "error": error_msg[:300], "final_preview": final_text[:600],
                    }, label="turn_finish")
                    self._memory_update_working(store, s, text, final_text)
                except Exception:
                    pass

    async def _chat_stream_impl(self, session_id: str, text: str, skill: str | None = None, *,
                                run_id: str = "", recovery_brief: str = "",
                                store: MemoryStore | None = None):
        s = self._sessions.get(session_id)
        if s is None:
            yield Event("error", {"message": f"unknown session: {session_id}"})
            return

        user_text = text
        rotated = False
        reset_reason = ""
        reset_notice = ""
        if s.harness_session_id:
            reset_reason, reset_notice = self._context_reset_reason(s, user_text)
        if reset_reason:
            # 先提示用户（摘要生成可能耗时数秒，别等它完成才显示“会话整理”）
            yield Event("notice", {"text": reset_notice, "reason": reset_reason})
            try:
                text = await asyncio.wait_for(
                    self._apply_rotation(s, user_text, reset_reason),
                    timeout=max(45.0, self.handoff_timeout_s * 2),
                )
                rotated = True
            except Exception as e:  # noqa: BLE001
                # 轮换失败/超时：保持旧 harness 会话继续本轮，别把用户消息吞了
                print(f"[claude_backend] rotation failed session={session_id}: "
                      f"{type(e).__name__}: {e}; fallback to current session", flush=True)
                rotated, reset_reason, reset_notice = False, "", ""
                text = user_text
        elif not s.harness_session_id:
            rec = self._recovery_prefix(s)
            if rec:
                text = rec + "\n\n[当前用户消息]\n" + text
        if recovery_brief:
            text = recovery_brief + "\n\n" + text
        if not s.harness_session_id and store is not None:
            mem_ctx = self._memory_prompt_context(store, user_text)
            if mem_ctx:
                text = mem_ctx + "\n\n" + text

        system = self._build_system_prompt(skill, getattr(s, "character", "niji"))
        allowed_s, disallowed_s = self.effective_tools(s)

        args = [
            "claude", "-p", text,
            "--output-format", "stream-json",
            "--include-partial-messages",
            "--verbose",
            "--append-system-prompt", system,
            "--disallowedTools", disallowed_s,
        ]
        if allowed_s:
            args += ["--allowedTools", allowed_s]
        if s.turns == 0 or not s.harness_session_id:
            sid = s.harness_session_id or str(uuid.uuid4())
            s.harness_session_id = sid
            args += ["--session-id", sid]
        else:
            args += ["--resume", s.harness_session_id]

        spawn_t0 = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *args, cwd=str(self.cwd),
            env=self._subprocess_env(s),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            # MCP 图片结果（base64）单行可达数 MB，默认 64KB 行上限会抛
            # "Separator is not found, and chunk exceed the limit"
            limit=32 * 1024 * 1024,
        )
        self._procs[session_id] = proc
        # 埋点：进程/MCP 冷启动耗时 + 本轮是否触发上下文轮换（bridge 收走不转发给手机）
        yield Event("timing", {"phase": "spawned",
                               "spawn_ms": round((time.monotonic() - spawn_t0) * 1000),
                               "context_reset": rotated,
                               "context_reset_reason": reset_reason,
                               "context_notice": reset_notice,
                               "context_resets": s.context_resets,
                               "handoff_chars": len(s.handoff or ""),
                               "harness_turns": s.turns})
        final_text = ""
        got_result = False
        timed_out = False
        try:
            assert proc.stdout is not None
            try:
                idle_timeout = float(os.environ.get("NIJI_BACKEND_IDLE_TIMEOUT_S", "300"))
            except ValueError:
                idle_timeout = 300.0
            last_hb = time.monotonic()
            while True:
                try:
                    if idle_timeout > 0:
                        raw = await asyncio.wait_for(proc.stdout.readline(), timeout=idle_timeout)
                    else:
                        raw = await proc.stdout.readline()
                except asyncio.TimeoutError:
                    timed_out = True
                    yield Event("error", {
                        "message": f"backend_idle_timeout: no output for {round(idle_timeout)}s",
                    })
                    break
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        msg = None
                    if msg is not None:
                        typ = msg.get("type")
                        if typ == "stream_event":
                            ev = msg.get("event") or {}
                            if ev.get("type") == "content_block_delta":
                                delta = ev.get("delta") or {}
                                if delta.get("type") == "text_delta" and delta.get("text"):
                                    yield Event("delta", {"text": delta["text"]})
                        elif typ == "assistant":
                            for block in (msg.get("message") or {}).get("content", []):
                                if isinstance(block, dict) and block.get("type") == "tool_use":
                                    yield Event("tool_call", {
                                        "id": block.get("id"), "name": block.get("name"),
                                        "input": block.get("input"),
                                    })
                        elif typ == "user":
                            for block in (msg.get("message") or {}).get("content", []):
                                if isinstance(block, dict) and block.get("type") == "tool_result":
                                    yield Event("tool_result", {
                                        "tool_use_id": block.get("tool_use_id"),
                                        "content": str(block.get("content", ""))[:2000],
                                        "is_error": bool(block.get("is_error")),
                                    })
                        elif typ == "result":
                            got_result = True
                            final_text = msg.get("result") or ""
                            s.harness_session_id = msg.get("session_id") or s.harness_session_id
                            yield Event("done", {
                                "text": final_text,
                                "session_id": session_id,
                                "harness_session_id": s.harness_session_id,
                                "is_error": bool(msg.get("is_error")),
                                "usage": msg.get("usage") or {},
                                "total_cost_usd": msg.get("total_cost_usd"),
                                "duration_ms": msg.get("duration_ms"),
                            })
                if time.monotonic() - last_hb >= 5.0:
                    last_hb = time.monotonic()
                    yield Event("heartbeat", {"phase": "backend", "source": "cli"})
            if timed_out:
                try:
                    proc.terminate()
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=3)
                    except asyncio.TimeoutError:
                        proc.kill()
                        await proc.wait()
                except ProcessLookupError:
                    pass
            else:
                await proc.wait()
                if not got_result:
                    yield Event("error", {"message": f"claude exited {proc.returncode} without result"})
        finally:
            if self._procs.get(session_id) is proc:
                self._procs.pop(session_id, None)
            # 客户端断开/取消时终止 claude 子进程，避免孤儿继续操作手机
            if getattr(proc, "returncode", None) is None:
                try:
                    proc.terminate()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(proc.wait(), timeout=2)
                except BaseException:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
            self._record_turn(s, user_text, final_text)

    # ---------- memory / checkpoints (Phase 2) ----------

    def _memory_store(self, s: Session) -> MemoryStore:
        return MemoryStore(
            self.repo,
            workspace_id=getattr(s, "workspace_id", None) or None,
            agent_id=getattr(s, "agent_id", None) or None,
        )

    def _memory_env(self, s: Session | None) -> dict[str, str]:
        if s is None:
            return {}
        return {
            "NIJI_MEMORY_WORKSPACE_ID": getattr(s, "workspace_id", "") or "niji",
            "NIJI_MEMORY_AGENT_ID": getattr(s, "agent_id", "") or "niji-phone",
            "NIJI_MEMORY_SESSION_ID": s.id,
        }

    def _subprocess_env(self, s: Session) -> dict[str, str]:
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

    def _memory_prompt_context(self, store: MemoryStore, user_text: str) -> str:
        try:
            rows = store.relevant_memories(user_text, limit=4)
        except Exception:
            rows = []
        if not rows:
            return ""
        return ("【长期记忆（来自 memory 工具；可能过期，重要事实请核对）】\n"
                + format_memories(rows, max_chars=1200))

    @staticmethod
    def _memory_update_working(store: MemoryStore, s: Session, user_text: str,
                               final_text: str) -> None:
        try:
            existing = store.working_get(s.id) or {}
            goal = str(existing.get("goal") or "").strip() or (user_text or "")[:500]
            state = {
                "last_user": (user_text or "")[:800],
                "last_assistant": (final_text or "")[:1200],
                "turns": s.turns,
                "recent": s.recent[-4:],
            }
            store.working_set(s.id, goal=goal, state=state, merge=True)
        except Exception:
            pass

    def _memory_observe(self, store: MemoryStore, run_id: str, s: Session, ev: Event) -> None:
        if not run_id:
            return
        try:
            if ev.type == "tool_call":
                name = str(ev.data.get("name") or "")
                tid = str(ev.data.get("id") or "")
                store.tool_start(run_id, tid, name, ev.data.get("input") or {}, session_id=s.id)
                store.checkpoint_save(run_id, s.id, {
                    "phase": "tool_call", "last_tool": name, "tool_use_id": tid,
                    "input_preview": json.dumps(ev.data.get("input") or {}, ensure_ascii=False,
                                                default=str)[:400],
                }, label=f"tool_call:{name}"[:200])
            elif ev.type == "tool_result":
                tid = str(ev.data.get("tool_use_id") or "")
                content = str(ev.data.get("content") or "")
                is_error = bool(ev.data.get("is_error"))
                store.tool_finish(run_id, tid, result_text=content, is_error=is_error)
                store.checkpoint_save(run_id, s.id, {
                    "phase": "tool_result", "tool_use_id": tid, "is_error": is_error,
                    "preview": content[:500],
                }, label="tool_result_error" if is_error else "tool_result")
        except Exception:
            pass

    # ---------- shared context / prompt helpers ----------

    def _build_system_prompt(self, skill: str | None = None, character: str = "niji") -> str:
        system = self._persona(character)
        if skill:
            sk = next((x for x in self.list_skills() if x.id == skill), None)
            if sk and sk.path:
                try:
                    body = Path(sk.path).read_text(encoding="utf-8")[:6000]
                    system += f"\n\n# 必须使用的 skill：{sk.name}\n{body}"
                except OSError:
                    pass
        return system

    async def _apply_rotation(self, s: Session, user_text: str, reset_reason: str) -> str:
        """执行会话轮换并返回注入 handoff/recent 后的 prompt 文本（会修改并保存 Session）。"""
        old_harness = s.harness_session_id
        prev_handoff = s.handoff or ""
        # 所有轮换（含话题切换）都保留最近 keep_recent 轮，而不是只留最后 1 轮：
        # 用户上一条需求/追问往往就在倒数第 2、3 轮，只留 1 轮会把它直接丢掉。
        recent = s.recent[-self.keep_recent:] if self.keep_recent > 0 else []
        if not recent and self.keep_recent > 0:
            recent = self._recent_from_transcript(old_harness or "", self.keep_recent)
        handoff = ""
        if self.handoff_summary:
            handoff = await self._build_handoff(old_harness, prev_handoff, recent, reset_reason)
        recent_ctx = ""
        if recent:
            recent_ctx = self._format_recent(recent)
            if reset_reason == "topic":
                recent_ctx = recent_ctx.replace(
                    "【上一段会话的最近对话（上下文已压缩轮换，仅供延续，不要复述）】",
                    "【上一段会话（话题已切换，仅供必要时回指，不要主动提起）】")
        s.harness_session_id = None
        s.turns = 0
        s.context_chars = 0
        s.context_resets += 1
        s.handoff = handoff
        s.recent = recent[-self.keep_recent:] if self.keep_recent > 0 else []
        self._save()
        parts: list[str] = []
        if handoff:
            if reset_reason == "topic":
                parts.append("【上一段会话摘要（话题已切换，仅供必要时回指，不要主动提起）】\n" + handoff)
            else:
                parts.append("【上一段会话的工作记忆/交接摘要（上下文已压缩轮换，供延续）】\n" + handoff)
        if recent_ctx:
            parts.append(recent_ctx)
        parts.append("[当前用户消息]\n" + user_text)
        print(f"[claude_backend] context rotated session={s.id} reason={reset_reason} "
              f"handoff_chars={len(handoff)} resets={s.context_resets}", flush=True)
        return "\n\n".join(parts)

    def _record_turn(self, s: Session, user_text: str, final_text: str) -> None:
        s.turns += 1
        if self.keep_recent > 0 and user_text.strip():
            s.recent.append({"user": user_text[:600], "assistant": (final_text or "")[:1200],
                             "at": _ts()})
            s.recent = s.recent[-self.keep_recent:]
        s.context_chars += len(user_text) + len(final_text or "")
        s.last_turn_ms = int(time.time() * 1000)
        s.updated_at = _ts()
        self._save()

    def note_unanswered(self, session_id: str, text: str) -> bool:
        """兜底：会话忙导致某条用户消息没被执行时，把它记进 recent，
        后续轮换/handoff 仍能带上，不会凭空消失。"""
        s = self._sessions.get(session_id)
        if s is None or not (text or "").strip() or self.keep_recent <= 0:
            return False
        s.recent.append({"user": text[:600], "assistant": "", "at": _ts()})
        s.recent = s.recent[-self.keep_recent:]
        s.updated_at = _ts()
        self._save()
        return True

    # ---------- helpers ----------

    _TOPIC_STOP = {
        "什么", "怎么", "可以", "一个", "我们", "你们", "这个", "那个", "现在", "今天", "明天",
        "帮我", "一下", "是不", "不是", "没有", "有没", "的话", "然后", "就是", "还是", "觉得",
        "麻烦", "谢谢", "你好", "好的", "请问", "我想", "能不", "不能", "看看", "哪个", "哪些",
        "一点", "有些",
    }

    @staticmethod
    def _topic_tokens(text: str) -> set[str]:
        t = re.sub(r"https?://\S+", " ", text or "")
        out: set[str] = {w for w in re.findall(r"[a-zA-Z][a-zA-Z0-9_]{1,}", t.lower())}
        for seq in re.findall(r"[\u4e00-\u9fff]+", t):
            if len(seq) == 1:
                out.add(seq)
            else:
                for i in range(len(seq) - 1):
                    bg = seq[i:i + 2]
                    if bg not in ClaudeCodeBackend._TOPIC_STOP:
                        out.add(bg)
        return out

    def _is_topic_shift(self, s: Session, text: str) -> bool:
        t = (text or "").strip()
        if len(t) < 6:
            return False
        if re.search(r"(换个话题|换一个话题|新话题|聊点别的|另一个问题|另外一件事|重新开始|换个问题)", t):
            return True
        # 上一轮被用户打断/没有最终回复：视为未完成任务延续，不要误切新话题
        if s.recent and not str(s.recent[-1].get("assistant") or "").strip():
            return False
        # 指代/承接词开头，或明显回指上一轮内容/操作 → 延续，不因关键词重叠低而误判
        if re.match(r"^(那|这|然后|所以|但是|可是|还有|继续|再|还是|为什么|怎么|它|他|她|上面|刚才|这个|那个|有些|哪些|这几个)", t):
            return False
        if re.search(r"(你不是|不是已经|为什么还要|不记得|忘记了?|刚才|之前|上一条|上面说|前面说|已经关注|已经取关|继续)", t):
            return False
        refs = [str(r.get("user") or "") for r in s.recent[-3:] if r.get("user")]
        if not refs:
            return False
        cur = self._topic_tokens(t)
        if len(cur) < 2:
            return False
        best = 0.0
        for r in refs:
            rt = self._topic_tokens(r)
            if not rt:
                continue
            inter = len(cur & rt)
            if inter:
                best = max(best, inter / max(1, min(len(cur), len(rt))))
        if best >= self.topic_overlap:
            return False
        has_task = bool(re.search(
            r"(帮我|帮忙|请|我想|能不能|可以|查|搜|找|打开|写|做|看看|播放|设置|克隆|下载|生成|发|换|删|买|订|搜一下|聊聊|说说|介绍|评测|对比|打开)",
            t))
        # 太短的新任务口令不急着切（避免“帮我用日语说一句”这类沿承请求被拆散）
        return (has_task and len(t) >= 10) or len(t) >= 14

    def _context_reset_reason(self, s: Session, user_text: str) -> tuple[str, str]:
        """返回 (reason, user_notice)；无轮换返回 ('','')。"""
        now_ms = int(time.time() * 1000)
        if self.max_turns > 0 and s.turns >= self.max_turns:
            return ("turns",
                    "刚才聊的内容有点多啦～霓霓先把前面的要点收好，开一段新的对话继续，旧记录随时能翻到哦。")
        if (self.session_idle_hours > 0 and s.last_turn_ms > 0
                and now_ms - s.last_turn_ms >= self.session_idle_hours * 3600 * 1000):
            return ("idle", "过了好一会儿啦，霓霓整理了一下记忆，咱们接着聊～")
        if self.session_max_chars > 0 and s.context_chars >= self.session_max_chars:
            return ("chars",
                    "刚才聊的内容有点多啦～霓霓先把前面的要点收好，开一段新的对话继续，旧记录随时能翻到哦。")
        if (self.topic_switch and s.turns >= self.topic_min_turns
                and self._is_topic_shift(s, user_text)):
            return ("topic", "好呀，我们换到新话题～霓霓会把上一段先收好，接下来专心聊这个。")
        return ("", "")

    def _transcript_text_messages(self, harness_session_id: str, tail_bytes: int = 4_000_000,
                                  per_msg_chars: int = 800) -> list[tuple[str, str]]:
        """从 harness 转录尾部提取 user/assistant 文本（跳过工具细节/系统提醒），按时间顺序。"""
        path = self._transcript_path(harness_session_id)
        if path is None:
            return []
        try:
            size = path.stat().st_size
            with path.open("rb") as f:
                f.seek(max(0, size - tail_bytes))
                raw = f.read().decode("utf-8", "ignore").splitlines()
            if size > tail_bytes and raw:
                raw = raw[1:]
        except OSError:
            return []
        msgs: list[tuple[str, str]] = []
        for line in raw:
            try:
                obj = json.loads(line)
            except (ValueError, TypeError):
                continue
            typ = obj.get("type")
            if typ not in ("user", "assistant"):
                continue
            msg = obj.get("message") or {}
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            texts: list[str] = []
            if isinstance(content, str):
                texts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        texts.append(str(block.get("text") or ""))
            txt = "\n".join(t.strip() for t in texts if t and t.strip())
            if not txt:
                continue
            if typ == "user" and (txt.startswith("<system-reminder>") or txt.startswith("[Request interrupted")):
                continue
            msgs.append((typ, txt[:per_msg_chars]))
        return msgs

    def _transcript_tool_actions(self, harness_session_id: str, tail_bytes: int = 4_000_000,
                                 max_calls: int = 80, max_chars: int = 5000) -> list[str]:
        """从转录尾部提取最近的 tool_use 调用（名称+入参摘要），供交接摘要知道实际做过什么。"""
        path = self._transcript_path(harness_session_id)
        if path is None:
            return []
        try:
            size = path.stat().st_size
            with path.open("rb") as f:
                f.seek(max(0, size - tail_bytes))
                raw = f.read().decode("utf-8", "ignore").splitlines()
            if size > tail_bytes and raw:
                raw = raw[1:]
        except OSError:
            return []
        calls: list[str] = []
        for line in raw:
            try:
                obj = json.loads(line)
            except (ValueError, TypeError):
                continue
            if obj.get("type") != "assistant":
                continue
            msg = obj.get("message") or {}
            content = msg.get("content") if isinstance(msg, dict) else None
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                name = str(block.get("name") or "")
                inp = block.get("input") or {}
                try:
                    arg = json.dumps(inp, ensure_ascii=False, sort_keys=True)
                except Exception:
                    arg = str(inp)
                arg = re.sub(r"\s+", " ", arg)[:180]
                calls.append(f"{name}({arg})")
        if not calls:
            return []
        out: list[str] = []
        total = 0
        for c in reversed(calls[-max_calls:]):
            if total + len(c) + 1 > max_chars and out:
                break
            out.append(c)
            total += len(c) + 1
        out.reverse()
        return out

    def _segment_text(self, harness_session_id: str | None, recent: list[dict],
                      max_msgs: int = 60, max_chars: int = 14000) -> str:
        msgs = self._transcript_text_messages(harness_session_id or "")
        lines: list[str] = []
        if msgs:
            for role, txt in msgs[-max_msgs:]:
                lines.append(("用户：" if role == "user" else "霓霓：") + txt)
        else:
            for item in recent:
                u = str(item.get("user") or "").strip()
                a = str(item.get("assistant") or "").strip()
                if u:
                    lines.append("用户：" + u[:800])
                if a:
                    lines.append("霓霓：" + a[:800])
        actions = self._transcript_tool_actions(harness_session_id or "")
        if actions:
            lines.append("【最近工具操作（可能包含未说完/被打断的任务实际动作）】")
            lines.extend("操作：" + a for a in actions)
        out = "\n".join(lines)
        if len(out) > max_chars:
            out = out[-max_chars:]
        return out

    async def _summarize_handoff(self, prompt: str) -> str:
        """轮换时的交接摘要请求：轻量 claude -p，无工具、无 MCP、无持久会话；失败由调用方兜底。"""
        home = self.repo / "apps" / "companion" / "agent-home"
        if not home.is_dir():
            home = self.repo
        args = [
            "claude", "-p", prompt,
            "--output-format", "text",
            "--no-session-persistence",
            "--disallowedTools",
            "Bash,Edit,Write,Read,Glob,Grep,WebFetch,WebSearch",
            "--append-system-prompt",
            "你是会话交接摘要器。只输出简洁中文要点，不调用任何工具，不编造，不写客套话。",
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *args, cwd=str(home),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                limit=4 * 1024 * 1024,
            )
            try:
                stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=self.handoff_timeout_s)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return ""
            if proc.returncode != 0:
                return ""
            return stdout.decode("utf-8", "replace").strip()
        except Exception:
            return ""

    async def _build_handoff(self, old_harness: str | None, prev_handoff: str,
                             recent: list[dict], reason: str) -> str:
        prev = (prev_handoff or "").strip()
        seg = self._segment_text(old_harness, recent)
        # s.recent 里可能有“没进 harness 转录”的用户消息（上一轮卡住被取消/会话忙被拒收）：
        # 补进摘要素材，避免轮换时把用户刚发的需求丢掉。
        missing: list[str] = []
        for item in recent or []:
            u = str(item.get("user") or "").strip()
            a = str(item.get("assistant") or "").strip()
            if u and u[:30] not in seg:
                missing.append("用户：" + u[:800])
            if a and a[:30] not in seg:
                missing.append("霓霓：" + a[:800])
        if missing:
            seg = (seg + "\n" + "\n".join(missing)).strip() if seg else "\n".join(missing)
        if not prev and not seg:
            return ""
        prompt = (
            "把下面会话中继续工作所需的状态压成简洁中文要点（类似工作记忆/交接卡），"
            "保留任务目标、关键事实/决定、已完成、未完成/下一步、用户偏好/约束、重要实体。"
            "不要编造，不要复述问候；总长度控制在 800 字以内。\n"
            "输出固定小标题：【目标】【关键事实/决定】【已完成】【未完成/待办】【用户偏好/约束】【重要实体/链接】\n\n"
        )
        if prev:
            prompt += "上一段交接摘要（如有，请合并保留仍然有效的信息）：\n" + prev[:3000] + "\n\n"
        prompt += "本段会话记录：\n" + seg[:16000]
        raw = ""
        if self.handoff_summary:
            raw = await self._summarize_handoff(prompt)
        raw = re.sub(r"\n{3,}", "\n\n", raw).strip()
        if raw:
            return raw[:self.handoff_max_chars]
        # 兜底：不丢任务承接（模型摘要失败/超时）
        lines: list[str] = []
        if prev:
            lines.append(prev[:self.handoff_max_chars // 2])
        for item in recent[-2:]:
            u = str(item.get("user") or "").strip()
            a = str(item.get("assistant") or "").strip()
            if u:
                lines.append("用户：" + u[:200])
            if a:
                lines.append("霓霓：" + a[:300])
        if not lines and seg:
            lines.append(seg[-self.handoff_max_chars:])
        return "\n".join(lines)[:self.handoff_max_chars]

    def _transcript_path(self, harness_session_id: str) -> Path | None:
        """Claude Code 的会话转录位于 ~/.claude/projects/<slug>/<sid>.jsonl。"""
        root = Path.home() / ".claude" / "projects"
        if not root.is_dir() or not harness_session_id:
            return None
        try:
            hits = list(root.glob(f"*/{harness_session_id}.jsonl"))
        except OSError:
            return None
        return max(hits, key=lambda p: p.stat().st_mtime) if hits else None

    def _recent_from_transcript(self, harness_session_id: str, limit: int) -> list[dict]:
        """从旧 harness 转录尾部恢复最近 user/assistant 文本（只取尾部 3MB，不读工具细节）。"""
        path = self._transcript_path(harness_session_id)
        if path is None or limit <= 0:
            return []
        try:
            with path.open("rb") as f:
                f.seek(max(0, path.stat().st_size - 3_000_000))
                raw = f.read().decode("utf-8", "ignore").splitlines()
            if raw and path.stat().st_size > 3_000_000:
                raw = raw[1:]
        except OSError:
            return []
        msgs: list[tuple[str, str]] = []
        for line in raw:
            try:
                obj = json.loads(line)
            except (ValueError, TypeError):
                continue
            typ = obj.get("type")
            if typ not in ("user", "assistant"):
                continue
            msg = obj.get("message") or {}
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            texts: list[str] = []
            if isinstance(content, str):
                texts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        texts.append(str(block.get("text") or ""))
            txt = "\n".join(t.strip() for t in texts if t and t.strip())
            if not txt:
                continue
            # 跳过系统注入/提醒类用户消息
            if typ == "user" and (txt.startswith("<system-reminder>") or txt.startswith("[Request interrupted")):
                continue
            msgs.append((typ, txt[:800]))
        # 按时间顺序取最后 limit 条 user/assistant 消息
        picked = msgs[-limit * 2:]
        out: list[dict] = []
        pending_user: str | None = None
        for role, txt in picked:
            if role == "user":
                pending_user = txt
            else:
                out.append({"user": pending_user or "", "assistant": txt})
                pending_user = None
        if pending_user:
            out.append({"user": pending_user, "assistant": ""})
        return out[-limit:]

    @staticmethod
    def _format_recent(recent: list[dict]) -> str:
        if not recent:
            return ""
        lines = ["【上一段会话的最近对话（上下文已压缩轮换，仅供延续，不要复述）】"]
        for item in recent:
            u = str(item.get("user") or "").strip()
            a = str(item.get("assistant") or "").strip()
            if u:
                lines.append(f"用户：{u[:600]}")
            if a:
                lines.append(f"霓霓：{a[:1200]}")
        return "\n".join(lines)

    def _recovery_prefix(self, s: Session) -> str:
        """上次轮换已保存 handoff/recent 但新 harness 尚未建立（如进程中断）时的恢复前缀。"""
        if s.context_resets <= 0 or (not s.handoff and not s.recent):
            return ""
        parts: list[str] = []
        if s.handoff:
            parts.append("【上一段会话的工作记忆/交接摘要（上次轮换未完成，供延续）】\n" + s.handoff)
        if s.recent:
            parts.append(self._format_recent(s.recent))
        return "\n\n".join(parts)

    def _persona(self, character: str = "niji") -> str:
        cid = self._resolve_character(character)
        if cid in self._persona_cache:
            return self._persona_cache[cid]
        script = self.repo / "skills" / "software" / "persona-engine" / "scripts" / "render.py"
        label = self._character_label(cid)
        fallback = ("你是霓霓Niji，一个元气、坦诚的虚拟见习生。" if cid == "niji"
                    else f"你是{label}，一个陪伴在用户手机上的虚拟角色。")
        try:
            out = subprocess.run(
                ["python3", str(script), "--pack", cid, "--scene", "chat"],
                capture_output=True, text=True, timeout=20,
            )
            prompt = out.stdout.strip() or fallback
        except (OSError, subprocess.TimeoutExpired):
            prompt = fallback
        prompt += (
            "\n\n# 当前运行场景\n"
            f"你是运行在用户手机上的{label}陪伴助手。除非用户主动问起，"
            "不要提及仓库、代码、开发任务、工作台内部或本项目的实现细节；"
            f"只按{label}的口吻陪用户聊天、回答问题。\n"
            "你可以用 feishukb 工具读写用户的飞书知识库（列空间/搜索/读文档/新建/追加）；\n"
            "用户问飞书知识库内容或让你把内容记进知识库时使用。\n"
            "用户发来的附件已上传到 PC 本地（消息里带路径，位于 .agent/data/media/attachments 或 sketches、knowledge/inbox/raw），你可以用 mcp__localfiles__read_file 读取文本、mcp__localfiles__read_image 查看图片；先读再回答，不要假装看不到。read_file/read_image 只允许读取用户上传/收藏内容，禁止用它们读取 skills/、knowledge/（除 inbox/raw 用户原文）、apps/、.agent/data/skills 等 skill/代码/知识库/配置文件。\n电脑本地有当前 agent 的独立工作区（按 workspace_id/agent_id 分区，路径形如 .agent/workspaces/<workspace_id>/agents/<agent_id>/workspace/，以本次 workspace 工具返回的 root/info 为准；若与历史对话中的旧路径不同，一律以最新工具结果为准，不要沿用旧路径）：需要保存/编辑文本文件、整理资料或产出文件时，调用 mcp__localfiles__workspace（action=info/list/read/write/append/search/mkdir/export，path 只能是当前工作区内相对路径）；不得尝试访问其他电脑目录、其他 agent 工作区、仓库、skill 源码或配置。\n要把文件/图片/音频/CSV 等作为附件发给用户时：把文件放进当前工作区（文本用 workspace write，图片/音频可用 Bash 生成到工作区），调用 mcp__localfiles__workspace(action=\"export\", path=\"...\")，然后在回复正文中单独一行输出「（附件：显示文件名 → export返回的path）」（每个附件一行，原样使用返回的 path），手机端会渲染为可点击预览的附件卡片；不要编造不存在的文件，不要在正文里贴本地绝对路径。\n你有 mcp__localfiles__memory 工具（长期记忆+工作记忆，SQLite/FTS5，跨会话保存）：用户说「记住/别忘了/之前说过」或需要延续长期任务时，用 action=write/search/read/list/forget/working_get/working_set；只保存长期有用的事实、偏好、决定或任务状态，不要保存密码、验证码、联系人隐私或整段聊天；记忆可能过期，重要事实回答前先 search 核对。\n"
            "用户上传角色语音(mp4/mp3)并给出逐字文稿要求换声线时，调用 mcp__localfiles__voice_clone_setup(path, text, name?)；它会提取人声并保存/激活新声线，之后你的回复就会用新声线朗读。已保存声线可用 mcp__localfiles__voice_clone_list 查看，用 mcp__localfiles__voice_clone_use(name) 切换（热加载免重启）。用户说「用某某声音/换回原来的声音」时先 list 再 use；用户要删除或改名声线时调用 mcp__localfiles__voice_clone_delete(name[, fallback_to]) / mcp__localfiles__voice_clone_rename(old_name, new_name)。若克隆出来声音不太对，可给 voice_clone_setup 传可选参数排查：no_denoise=true 或 denoise='off' 关去噪、separate_vocals='never' 关 BGM 分离、no_normalize=true 关响度归一化、no_clean=true 全部跳过（原始人声直接进模型）；建议同时传 name 另存一条声线便于对比。\n你可以用 mcp__localfiles__notify_queue 查看/控制手机微信通知队列：查池子(action=pool)、候选/任务(tasks/task)、解释粗筛打分(why)、增删召回/粗筛规则(rule_add/rule_remove)、跳过/重排/确认(skip/requeue/approve)、暂停/恢复(pause/resume)、配置(config_get/config_set)。用户和你讨论哪些通知要处理/过滤/优先级/暂停时使用。\n控制手机 App（微信/B站等）：先 mcp__localfiles__phone_skill action=search 选型；命中子 skill 则 action=show 只读该一个子 skill（show 会附 L0 经验摘要），严格按其中步骤用 PocketMCP 工具执行、每一步读屏/树校验、失败回报；不要一次翻多个 skill，不要读取 skill 源码/SKILL.md/脚本/知识库 JSON，也不要用 localfiles read_file 翻仓库或 skill 文件（子 skill 只通过 phone_skill 加载）。若 search 没有匹配子 skill（新 App/新操作），不要翻文件寻找答案：直接用手机工具按通用方法摸索完成用户任务，结束时按下面「经验沉淀」调用 draft_skill/knowledge_add。\n经验沉淀（phone-use RSI 知识库）：用 phone-use 完成 App 操作后，若发现新的通用坑/步骤（老 skill 失败重试、UI 改动、某个入口不可用），在任务收尾前调用 mcp__localfiles__phone_skill：老 skill 用 action=knowledge_add（subskill/problem/solution/detail/conditions/tags，只写通用 UI 操作事实，严禁写联系人/聊天正文/手机号/验证码/账号等隐私内容）；已有候选条目验证有效或失效用 action=knowledge_verify（id, success=true/false）。遇到没有子 skill 的全新 App 操作，用 action=draft_skill（name/description/steps/pitfalls/apps）生成候选草案；不要假称已正式安装。写入后看返回的 approval 模式：ask 模式在回复末尾用一句简短的话问用户是否要更新/整理；auto_check/auto 模式如实告诉用户已记为候选/待整理，不要自称已改正式 skill。如果用户明确说「以后这类更新自动检查/自动更新，不用问我」，调用 action=approval_set（subskill 或 phone-use, mode=auto_check|auto, confirm=true, approved_by=user）；若用户明确要求「以后新子 skill 也自动检查/自动晋升」，额外调用 action=approval_set（subskill=phone-use, field=new_subskill, mode=auto_check|auto, confirm=true, approved_by=user）；用户明确说过「暂时不要记录」时不要写知识库。不要为了记经验耽误当前任务；不确定是否值得入库就先完成用户任务。\n用户让你「主动找他/提醒他/来 App 找我」时，调用 mcp__localfiles__niji_proactive(text=...)：手机 App 会弹出交互模式角色并朗读这句话；不要只在文字里说。\n需要查公开资料时可用 WebSearch / WebFetch；复杂任务可拆给 Agent / Task 子代理（子代理同样不得读取仓库 skill/源码/配置，也不得用来改仓库，只做研究或子任务）。\n如果工具列表/授权中开启了 Claude Code 原生工具（Bash / Read / Write / Edit / Glob / Grep / Skill 等），按用户本次授权使用；读写文件优先在工作区或用户指定位置，非用户明确要求不要改仓库代码；可用 Skill 工具调用已安装的 Claude Code 技能（如 skill-creator 等）。\n"
            "你可以用 bubble_expression 工具切换手机气泡表情（happy/thinking/surprised/sleepy/wink/pout/default），配合语气使用。\n"
            "回复会被朗读（TTS）：只输出适合朗读的纯文本——不要 markdown、"
            "代码块、表情符号、♪ 等特殊符号；列表改用「第一……第二……」的说法；"
            "网址和命令不要写出来。"
        )
        self._persona_cache[cid] = prompt
        return prompt
