"""Open Worlddive · 外部 agent 接入凭证。

每个世界里的 agent 各有一枚只属于自己的接入 token（演示级软隔离）：
外部 harness（Claude Code / DeepSeek / 任意能执行 shell 的 agent）装上
skill 包后，凭 token 调用 /api/agent/*，只能查看与控制自己绑定的那一位 agent。

token 落盘在 .agent/secrets/agent_tokens.json（0600，已加入 .gitignore），
不会出现在 /api/state、日志或前端静态资源里；只在「我的 AGENT → 接入」中展示。
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
from pathlib import Path

from .paths import secrets_dir

PREFIX = "a2aw_"


class AgentAccess:
    def __init__(self, root: Path, agent_ids: list[str]):
        self.path = secrets_dir(root) / "agent_tokens.json"
        self._tokens: dict[str, str] = {}
        self._load(agent_ids)

    def _load(self, agent_ids: list[str]) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            data = {k: v for k, v in raw.items() if isinstance(v, str)}
        except (OSError, ValueError):
            data = {}
        changed = False
        for aid in agent_ids:
            tok = data.get(aid)
            if not isinstance(tok, str) or not tok.startswith(PREFIX):
                data[aid] = PREFIX + secrets.token_urlsafe(24)
                changed = True
            self._tokens[aid] = data[aid]
        if changed or not self.path.exists():
            self._save(data)

    def _save(self, data: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(sorted(data.items())), ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)
        os.chmod(self.path, 0o600)

    def token_for(self, agent_id: str) -> str | None:
        return self._tokens.get(agent_id)

    def agent_for_token(self, token: str | None) -> str | None:
        if not token:
            return None
        token = token.strip()
        for aid, tok in self._tokens.items():
            if hmac.compare_digest(tok, token):
                return aid
        return None
