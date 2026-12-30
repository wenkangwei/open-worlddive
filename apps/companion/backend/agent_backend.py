"""Backend contract for Niji Phone.

Android talks only to the bridge; each harness is an AgentBackend plugin.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import AsyncIterator, Protocol


@dataclass
class Skill:
    id: str
    name: str
    description: str = ""
    source: str = "repo"
    path: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Session:
    id: str
    backend: str
    harness_session_id: str | None = None
    title: str = ""
    turns: int = 0
    created_at: str = ""
    updated_at: str = ""
    # 上下文轮换用：最近 N 轮对话摘要（本地 runtime，不进 knowledge/git）
    recent: list[dict] = field(default_factory=list)
    context_resets: int = 0
    context_chars: int = 0
    last_turn_ms: int = 0
    # 轮换时生成的会话交接摘要（Working Memory 雏形；跨轮/跨 harness 承接任务状态）
    handoff: str = ""
    # 手机 App 工具授权开关：None=默认全开；[]=全部关闭；list=启用的工具组
    tool_grants: list[str] | None = None
    # 多 agent 隔离作用域：memory/working/checkpoint/ledger 均按 (workspace_id, agent_id) 隔离
    workspace_id: str = "niji"
    agent_id: str = "niji-phone"
    # 陪伴角色（persona-engine pack id）：niji / yuzu / aoi / mio / rei
    character: str = "niji"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Event:
    type: str
    data: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"type": self.type, **self.data}


class AgentBackend(Protocol):
    name: str
    capabilities: set[str]

    def health(self) -> dict: ...
    def list_skills(self) -> list[Skill]: ...
    def create_session(self, title: str = "") -> Session: ...
    def list_sessions(self) -> list[Session]: ...
    def get_session(self, session_id: str) -> Session | None: ...
    def chat_stream(self, session_id: str, text: str, skill: str | None = None) -> AsyncIterator[Event]: ...
    def cancel(self, session_id: str) -> bool: ...
