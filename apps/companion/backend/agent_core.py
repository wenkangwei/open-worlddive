#!/usr/bin/env python3
"""常驻 agent 核心（gateway 化 P0，2026-12-16）：SDK 长连接会话，替代逐轮 spawn。

- 每个会话一个持久 ClaudeSDKClient（进程不退、MCP 常连）→ 免 -p 每轮 ~5s 冷启动
- 完全隔离：cwd=apps/companion/agent-home + setting_sources 空（不加载仓库任何
  设置/CLAUDE.md/历史）；霓霓世界观走 system_prompt 注入（persona-engine 渲染）
- 工具：仅 PocketMCP 白名单（与 bridge 对话 agent 一致）；文件工具全部禁用
- 护栏：单轮超时 interrupt+重建；NIJI_AGENT_BACKEND=legacy 一键回退 -p
- 代理：继承进程环境（claude API 走中转需代理；NO_PROXY 已含 localhost/手机IP）
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
AGENT_HOME = REPO / "apps/companion/agent-home"
MCP_SCRIPT = REPO / "skills/hardware/phone-use/scripts/pocketmcp_mcp.py"

ALLOWED_TOOLS = [
    "WebSearch", "WebFetch", "Agent", "Task",
    # 收权（2026-12-19）：本通道（飞书 persistent agent）不再直接控制手机。
    # 手机只由手机端 Niji 主会话操控（bridge 主会话 + phone-use 子 skill）；这里只读队列/文档。
    "mcp__feishukb__list_spaces", "mcp__feishukb__list_nodes",
    "mcp__feishukb__read_node", "mcp__feishukb__search",
    "mcp__feishukb__create_doc", "mcp__feishukb__append_doc",
    "mcp__feishukb__append_image", "mcp__feishukb__move_node",
    "mcp__localfiles__read_file", "mcp__localfiles__read_image", "mcp__localfiles__workspace", "mcp__localfiles__voice_clone_setup", "mcp__localfiles__voice_clone_list", "mcp__localfiles__voice_clone_use", "mcp__localfiles__voice_clone_rename", "mcp__localfiles__voice_clone_delete", "mcp__localfiles__notify_queue", "mcp__localfiles__phone_skill", "mcp__localfiles__niji_proactive", "mcp__localfiles__memory",
]
DISALLOWED_TOOLS = ["Bash", "Edit", "Write", "Read", "Glob", "Grep"]

# 仅飞书 owner 会话挂载的远程运维工具（写操作仍须用户在飞书回复「确认 <token>」）
OPS_TOOLS = [
    "mcp__repoops__repo_status",
    "mcp__repoops__evolve_status",
    "mcp__repoops__list_progress_todos",
    "mcp__repoops__request_evolve",
    "mcp__repoops__request_code_change",
    "mcp__repoops__request_revert",
]

OPS_PROMPT = (
    "\n\n# 远程项目运维（仅 owner 飞书会话）\n"
    "你现在额外拥有 mcp__repoops__* 工具：\n"
    "- 只读：repo_status / evolve_status / list_progress_todos（可直接调用并简要汇报）；\n"
    "- 写操作：request_evolve / request_code_change / request_revert 只会创建待确认 token，不会立即执行。"
    "系统会向本飞书会话发送带「确认执行 / 取消」按钮的审核卡片；用户可点按钮，也可兼容旧方式回复「确认 <token>」"
    "（取消回复「取消 <token>」，10 分钟内有效）。调用后把 token 和摘要告诉用户即可。"
    "绝不要自己伪造确认或声称已经执行/提交，等用户确认后由通道执行并回执。\n"
    "- 只做工具允许的运维操作，不要读取或泄露 secrets、密钥或 .agent 隐私数据。\n"
)

_persona_cache: str | None = None


def _persona() -> str:
    global _persona_cache
    if _persona_cache is None:
        script = REPO / "skills" / "software" / "persona-engine" / "scripts" / "render.py"
        try:
            out = subprocess.run(
                [sys.executable, str(script), "--pack", "niji", "--scene", "chat"],
                capture_output=True, text=True, timeout=20,
            )
            _persona_cache = out.stdout.strip() or "你是霓霓Niji，元气坦诚的虚拟见习生。"
        except (OSError, subprocess.TimeoutExpired):
            _persona_cache = "你是霓霓Niji，元气坦诚的虚拟见习生。"
        _persona_cache += (
            "\n\n# 当前运行场景\n"
            "你是运行在用户手机/飞书上的霓霓陪伴助手。不要提及仓库、代码、开发任务；"
            "只按霓霓的口吻陪用户聊天、回答问题。\n"
            "你可以用 feishukb 工具读写用户的飞书知识库（列空间/搜索/读文档/新建/追加）；\n"
            "用户问飞书知识库内容或让你把内容记进知识库时使用。\n"
            "用户发来的附件已上传到 PC 本地（消息里带路径），你可以用 mcp__localfiles__read_file 读取文本、mcp__localfiles__read_image 查看图片；只允许读取用户上传/收藏内容，禁止读取 skill/代码/知识库/配置文件。\n电脑本地有当前 agent 的独立工作区（按 workspace_id/agent_id 分区，路径形如 .agent/workspaces/<workspace_id>/agents/<agent_id>/workspace/，以本次 workspace 工具返回的 root/info 为准；若与历史对话中的旧路径不同，一律以最新工具结果为准，不要沿用旧路径）：需要保存/编辑文件时用 mcp__localfiles__workspace（action=info/list/read/write/append/search/mkdir/export，仅当前工作区内相对路径）；不得访问其他电脑目录、其他 agent 工作区、仓库/skill 源码/配置。要给用户发附件时先用 workspace(action=\"export\") 导出，再单独一行写「（附件：文件名 → 返回path）」（手机端会渲染为附件卡片，飞书通道会自动上传并发送为图片/文件）。\n你有 mcp__localfiles__memory 工具（长期记忆/工作记忆，跨会话保存）：用户说「记住/之前说过」或需要延续任务时用 write/search/read/list/forget/working_get/working_set；只存长期有用事实/偏好/决定/任务状态，严禁存密码、验证码、联系人隐私或整段聊天。\n"
            "用户上传角色语音(mp4/mp3)并给出逐字文稿要求换声线时，调用 mcp__localfiles__voice_clone_setup(path, text, name?)；它会提取人声并保存/激活新声线，之后你的回复就会用新声线朗读。已保存声线可用 mcp__localfiles__voice_clone_list 查看，用 mcp__localfiles__voice_clone_use(name) 切换（热加载免重启）。用户说「用某某声音/换回原来的声音」时先 list 再 use；用户要删除或改名声线时调用 mcp__localfiles__voice_clone_delete(name[, fallback_to]) / mcp__localfiles__voice_clone_rename(old_name, new_name)。若克隆出来声音不太对，可给 voice_clone_setup 传可选参数排查：no_denoise=true 或 denoise='off' 关去噪、separate_vocals='never' 关 BGM 分离、no_normalize=true 关响度归一化、no_clean=true 全部跳过（原始人声直接进模型）；建议同时传 name 另存一条声线便于对比。\n你可以用 mcp__localfiles__notify_queue 查看/控制手机微信通知队列：查池子(action=pool)、候选/任务(tasks/task)、解释粗筛打分(why)、增删召回/粗筛规则(rule_add/rule_remove)、跳过/重排/确认(skip/requeue/approve)、暂停/恢复(pause/resume)、配置(config_get/config_set)。用户和你讨论哪些通知要处理/过滤/优先级/暂停时使用。\n手机操作由手机端 Niji 主会话执行；你在当前通道（飞书）只能通过 mcp__localfiles__notify_queue 只读查看队列/会话摘要（threads/thread/tasks），需要动手机时请让用户在手机端找 Niji 或把事项记入队列，不要尝试直接控制手机。\n用户让你「主动找他/叫 Niji 来找我」时，可以调用 mcp__localfiles__niji_proactive(text=...)：会触发手机端交互角色出现并朗读；这是唯一允许的主动提醒方式。\n需要查公开资料时可用 WebSearch / WebFetch；复杂研究任务可拆给 Agent / Task 子代理（不得读取仓库 skill/源码/配置，也不得改仓库）。\n"
            "你可以用 bubble_expression 工具切换手机气泡表情（happy/thinking/surprised/sleepy/wink/pout/default），配合语气使用。\n"
            "回复会被朗读（TTS）：只输出适合朗读的纯文本——不要 markdown、代码块、"
            "表情符号、♪ 等特殊符号；列表改用「第一……第二……」的说法；网址和命令不要写出来。"
        )
    return _persona_cache


def _options(
    ops_enabled: bool = False, ops_chat_id: str = "", ops_open_id: str = ""
) -> "ClaudeAgentOptions":
    from claude_agent_sdk import ClaudeAgentOptions

    env = {**os.environ, "NO_PROXY": os.environ.get("NO_PROXY", "") + ",localhost,127.0.0.1,100.64.0.3,100.64.0.1,100.64.0.2,niji-phone,mar-lx3a,.example.ts.net,.ts.net",
           "NIJI_MEMORY_WORKSPACE_ID": os.environ.get("NIJI_MEMORY_WORKSPACE_ID", "niji"),
           "NIJI_MEMORY_AGENT_ID": os.environ.get("NIJI_MEMORY_AGENT_ID", "feishu-niji")}
    if ops_chat_id:
        env["NIJI_OPS_CHAT_ID"] = ops_chat_id
    if ops_open_id:
        env["NIJI_OPS_OPEN_ID"] = ops_open_id
    mcp_servers = {
        "feishukb": {"command": sys.executable,
                     "args": [str(REPO / "skills/software/feishu-kb/scripts/feishu_kb_mcp.py")]},
        "localfiles": {"command": sys.executable,
                       "args": [str(REPO / "apps/companion/backend/local_files_mcp.py")]},
    }
    allowed = list(ALLOWED_TOOLS)
    system_prompt = _persona()
    if ops_enabled:
        mcp_servers["repoops"] = {
            "command": sys.executable,
            "args": [str(REPO / "skills/platform/remote-ops/scripts/repo_ops_mcp.py")],
        }
        allowed.extend(OPS_TOOLS)
        system_prompt += OPS_PROMPT
    return ClaudeAgentOptions(
        cwd=str(AGENT_HOME),
        setting_sources=(),            # 不加载任何文件系统设置/CLAUDE.md → 零仓库染污
        system_prompt=system_prompt,
        mcp_servers=mcp_servers,
        allowed_tools=allowed,
        disallowed_tools=DISALLOWED_TOOLS,
        env=env,
        include_partial_messages=True,
        max_buffer_size=64 * 1024 * 1024,
        load_timeout_ms=30_000,
    )


class _Session:
    """单个持久 SDK 会话（一个 key 一个）。非线程安全，由 Core 的锁串行化。"""

    def __init__(
        self,
        key: str,
        ops_enabled: bool = False,
        ops_chat_id: str = "",
        ops_open_id: str = "",
    ):
        self.key = key
        self.ops_enabled = ops_enabled
        self.ops_chat_id = ops_chat_id
        self.ops_open_id = ops_open_id
        self.client = None
        self.turns = 0

    async def _connect(self):
        await self._close()
        from claude_agent_sdk import ClaudeSDKClient

        self.client = ClaudeSDKClient(
            _options(self.ops_enabled, self.ops_chat_id, self.ops_open_id)
        )
        await self.client.connect()
        self._reader = asyncio.ensure_future(self._drain())  # 常驻读循环
        self.turns = 0

    async def _drain(self):
        """后台消费消息流；text 增量与结果由 ask 的 awaitable 收取。"""
        try:
            async for msg in self.client.receive_messages():
                self._last_msg = msg
                self._new_msg.set()
        except Exception as e:
            self._drain_error = e

    async def _close(self):
        c, self.client = self.client, None
        if c is None:
            return
        t = getattr(self, "_reader", None)
        if t:
            t.cancel()
        try:
            await c.disconnect()
        except Exception:
            pass

    async def ask(self, text: str, timeout_s: float = 120.0) -> str:
        from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock

        if self.client is None:
            await self._connect()
        self._last_msg = None
        self._new_msg = asyncio.Event()
        self._drain_error = None
        self._parts: list[str] = []
        started = time.monotonic()

        await self.client.query(text)

        async def wait_result() -> str:
            while True:
                await self._new_msg.wait()
                self._new_msg.clear()
                msg = self._last_msg
                self._last_msg = None
                if isinstance(msg, AssistantMessage):
                    for blk in msg.content:
                        if isinstance(blk, TextBlock):
                            self._parts.append(blk.text)
                elif isinstance(msg, ResultMessage):
                    return "".join(self._parts)

        try:
            reply = await asyncio.wait_for(wait_result(), timeout=timeout_s)
        except asyncio.TimeoutError:
            await self.client.interrupt()
            await self._close()          # 重建，下一轮干净起步
            raise TimeoutError(f"turn timeout after {time.monotonic()-started:.0f}s")
        self.turns += 1
        # 会话过长防膨胀：每 60 轮主动重建（上下文重置）
        if self.turns >= 60:
            await self._close()
        return reply.strip()


class Core:
    """同步门面：通道（线程世界）通过 ask() 调用；内部单事件循环线程。"""

    def __init__(self):
        self._sessions: dict[str, _Session] = {}
        self._lock = threading.Lock()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True,
                                        name="agent-core-loop")
        self._thread.start()

    def ask(
        self,
        key: str,
        text: str,
        timeout_s: float = 120.0,
        ops_enabled: bool = False,
        ops_chat_id: str = "",
        ops_open_id: str = "",
    ) -> str:
        session_key = f"{key}|ops" if ops_enabled else key
        with self._lock:
            sess = self._sessions.setdefault(
                session_key, _Session(session_key, ops_enabled, ops_chat_id, ops_open_id)
            )
            if ops_chat_id:
                sess.ops_chat_id = ops_chat_id
            if ops_open_id:
                sess.ops_open_id = ops_open_id
        fut = asyncio.run_coroutine_threadsafe(sess.ask(text, timeout_s), self._loop)
        return fut.result(timeout=timeout_s + 30)

    def drop(self, key: str) -> None:
        with self._lock:
            sess = self._sessions.pop(key, None)
        if sess:
            asyncio.run_coroutine_threadsafe(sess._close(), self._loop).result(timeout=10)


_core: Core | None = None
_core_lock = threading.Lock()


def get_core() -> Core:
    global _core
    with _core_lock:
        if _core is None:
            _core = Core()
        return _core


def ask(
    key: str,
    text: str,
    timeout_s: float = 120.0,
    ops_enabled: bool = False,
    ops_chat_id: str = "",
    ops_open_id: str = "",
) -> str:
    """通道入口：persistent 会话；异常上抛由调用方决定降级 -p。"""
    return get_core().ask(
        key, text, timeout_s, ops_enabled, ops_chat_id, ops_open_id
    )
