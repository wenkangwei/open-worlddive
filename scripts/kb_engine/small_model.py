"""Optional local small-model helpers via Ollama (embeddings + rerank).

Reuses models already pulled into the local Ollama daemon (no extra Python deps):
  - embeddings: nomic-embed-text (768-dim)
  - reranking:  qwen2.5:7b-instruct (pointwise 0-3 relevance scoring)

Every call is best-effort: if Ollama is down or the model is missing, callers get
None / empty results and the lexical retrieval path keeps working unchanged.
Override via env: KB_OLLAMA_URL, KB_EMBED_MODEL, KB_RERANK_MODEL, KB_DISABLE_OLLAMA=1.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request

OLLAMA_URL = os.environ.get("KB_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
EMBED_MODEL = os.environ.get("KB_EMBED_MODEL", "nomic-embed-text:latest")
RERANK_MODEL = os.environ.get("KB_RERANK_MODEL", "qwen2.5:7b-instruct")

_MODELS_CACHE: tuple[float, set[str]] = (0.0, set())
_CACHE_TTL = 30.0


def disabled() -> bool:
    return os.environ.get("KB_DISABLE_OLLAMA", "").strip().lower() in ("1", "true", "yes", "on")


def _opener():
    # Local daemon: bypass any proxy env vars.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _request(path: str, payload: dict | None = None, timeout: float = 10.0) -> dict:
    url = f"{OLLAMA_URL}{path}"
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data is not None else "GET")
    with _opener().open(req, timeout=timeout) as r:
        return json.load(r)


def list_models(refresh: bool = False) -> set[str]:
    global _MODELS_CACHE
    now = time.time()
    if not refresh and now - _MODELS_CACHE[0] < _CACHE_TTL:
        return _MODELS_CACHE[1]
    try:
        d = _request("/api/tags", timeout=1.5)
        names = {str(m.get("name") or "") for m in (d.get("models") or [])}
        for m in d.get("models") or []:
            if m.get("model"):
                names.add(str(m["model"]))
    except Exception:
        names = set()
    _MODELS_CACHE = (now, names)
    return names


def has_model(name: str) -> bool:
    if disabled():
        return False
    names = list_models()
    base = name.split(":")[0]
    return name in names or base in names or any(n.split(":")[0] == base for n in names)


def embed(texts: list[str], model: str | None = None, timeout: float = 90.0) -> list[list[float]] | None:
    """Return one embedding vector per input, or None if Ollama/model unavailable."""
    model = model or EMBED_MODEL
    if not texts or not has_model(model):
        return None
    try:
        d = _request("/api/embed", {"model": model, "input": texts}, timeout=timeout)
        vecs = d.get("embeddings")
        if isinstance(vecs, list) and len(vecs) == len(texts):
            return vecs
    except Exception:
        return None
    return None


def generate(prompt: str, model: str | None = None, num_predict: int = 128,
             timeout: float = 120.0, fmt: str | None = None) -> str | None:
    model = model or RERANK_MODEL
    if not has_model(model):
        return None
    try:
        payload = {
            "model": model, "prompt": prompt, "stream": False,
            "options": {"temperature": 0, "num_predict": num_predict},
        }
        if fmt:
            payload["format"] = fmt
        if model.lower().startswith("qwen3") and not model.lower().startswith("qwen3-embedding"):
            payload["think"] = False  # 思考模式会拖慢/破坏 JSON 重排输出
        d = _request("/api/generate", payload, timeout=timeout)
        return str(d.get("response") or "")
    except Exception:
        return None


def rerank(query: str, candidates: list[dict], model: str | None = None,
           timeout: float = 120.0) -> list[int | None] | None:
    """Pointwise 0-3 relevance scores for candidates via the local rerank model.

    Returns one score (or None if the model skipped that candidate) per candidate,
    or None if the model/Ollama is unavailable or output cannot be parsed.
    """
    if not candidates:
        return []
    model = model or RERANK_MODEL
    if not has_model(model):
        return None
    lines = []
    for i, c in enumerate(candidates, 1):
        snippet = re.sub(r"\s+", " ", str(c.get("snippet") or ""))[:180]
        lines.append(f"{i}. 标题：{c.get('title') or ''}｜路径：{c.get('path') or ''}｜摘要：{snippet}")
    prompt = (
        "你是知识库检索重排器。对每个候选文档判断能否回答用户问题，给 0-3 分："
        "3=直接回答，2=高度相关需推断，1=沾边，0=无关。\n"
        "只输出 JSON 对象：{\"scores\":[{\"id\":1,\"score\":3}, ...]}，覆盖全部候选编号，不要解释。\n\n"
        f"问题：{query}\n\n候选：\n" + "\n".join(lines)
    )
    txt = generate(prompt, model=model, num_predict=min(32 * len(candidates) + 32, 512),
                   timeout=timeout, fmt="json")
    if not txt:
        return None
    try:
        data = json.loads(txt)
    except ValueError:
        return None
    items = data.get("scores") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    scores: dict[int, int] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            idx = int(it.get("id"))
            sc = int(it.get("score"))
        except (TypeError, ValueError):
            continue
        if 1 <= idx <= len(candidates) and 0 <= sc <= 3:
            scores[idx] = sc
    if not scores:
        return None
    return [scores.get(i) for i in range(1, len(candidates) + 1)]
