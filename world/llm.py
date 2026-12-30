"""OpenAI 兼容的对话后端（本地 DeepSeek harness、Ollama、vLLM 等）。

配置项（服务启动时读取，改完需重启）：
- A2A_LLM_BASE_URL   例如 http://127.0.0.1:8000/v1（配置后会议对话走 harness）
- A2A_LLM_MODEL      默认 deepseek-chat
- A2A_LLM_API_KEY    可选，Bearer token（永不回显）
- A2A_LLM_TIMEOUT    默认 25 秒
"""
from __future__ import annotations

import os

import httpx


class LlmBridge:
    def __init__(self):
        self.base_url = (os.environ.get("A2A_LLM_BASE_URL") or "").rstrip("/")
        self.model = os.environ.get("A2A_LLM_MODEL") or "deepseek-chat"
        self.timeout = float(os.environ.get("A2A_LLM_TIMEOUT") or "25")
        self._key = os.environ.get("A2A_LLM_API_KEY") or ""
        # 未显式配置 base_url 时，若环境里有 DEEPSEEK_API_KEY 则自动走 DeepSeek
        # 的 OpenAI 兼容接口（可用 A2A_LLM_DISABLE_AUTO=1 关闭）。
        if (not self.base_url and os.environ.get("A2A_LLM_DISABLE_AUTO") != "1"
                and os.environ.get("DEEPSEEK_API_KEY")):
            self.base_url = "https://api.deepseek.com/v1"
            self._key = self._key or os.environ["DEEPSEEK_API_KEY"]

    @property
    def configured(self) -> bool:
        return bool(self.base_url)

    def status(self) -> dict:
        return {
            "configured": self.configured,
            "base_url": self.base_url,
            "model": self.model,
            "api_key": bool(self._key),  # 只暴露是否配置，不回显密钥
        }

    def chat(self, messages: list[dict], max_tokens: int = 256) -> str:
        if not self.configured:
            raise RuntimeError("A2A_LLM_BASE_URL 未配置")
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.85,
            "max_tokens": max_tokens,
            "stream": False,
        }
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("harness 返回为空")
        content = ((choices[0].get("message") or {}).get("content") or "").strip()
        if not content:
            raise RuntimeError("harness 没有返回文本")
        return content
