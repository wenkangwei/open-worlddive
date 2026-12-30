#!/usr/bin/env python3
"""Vision fallback MCP server for PocketMCP.

Turns a phone screenshot (or a local image) into UI elements / a UI tree.
Recognition goes through a configurable router instead of one hard-coded OCR
engine:

  agent    The calling agent itself. The screenshot is returned as a real MCP
           image content block, so a multimodal model can read it directly.
           Only eligible when the caller is known to support images (see
           POCKETMCP_AGENT_VISION / POCKETMCP_AGENT_MODEL).
  external Any number of HTTP OCR APIs, self-hosted or vendor-hosted. A named
           provider or the whole list can be used, with automatic failover.
  local    macOS Vision OCR (VNRecognizeTextRequest), kept as an optional last
           resort. Not portable: it only exists on macOS.
  omni     mobile-parser / OmniParser (optional, heavy install), local only.

Provider order and endpoints come from ~/.config/pocketmcp-vision/router.json
(override with POCKETMCP_VISION_CONFIG). See scripts/vision_router.example.json.

The phone screenshot is taken through PocketMCP itself (`take_screenshot`), so
this server never touches adb and never needs a device connection of its own.
With local OCR the image stays on this machine; external providers receive it.

Run over stdio (the bridge starts it):
  POCKETMCP_URL=http://<phone-ip>:8080/mcp POCKETMCP_KEY=<key> \
    ~/.cache/pocketmcp-vision/.venv/bin/python scripts/vision_mcp.py

Setup: scripts/setup_vision.sh
"""

import base64
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from xml.sax.saxutils import quoteattr

from PIL import Image
from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent

mcp = FastMCP("pocketmcp-vision")

DEFAULT_ROUTER_CONFIG = os.path.expanduser("~/.config/pocketmcp-vision/router.json")
DEFAULT_PRIORITY = ["agent", "external", "local"]

# Models known to accept image content. Anything else is treated as text-only
# unless POCKETMCP_AGENT_VISION=1 is set explicitly.
AGENT_VISION_PATTERNS = (
    "claude", "gpt-4o", "gpt-4.1", "gpt-5", "gemini", "qwen-vl", "qwen2-vl",
    "qwen2.5-vl", "qwen3-vl", "glm-4v", "internvl", "minicpm-v", "llava",
    "pixtral", "molmo", "phi-3-vision", "phi-4-multimodal", "llama-3.2-11b-vision",
    "llama-3.2-90b-vision", "mistral-small-3", "mistral-medium-3",
)
AGENT_TEXT_ONLY_PATTERNS = ("deepseek", "o1-mini", "o3-mini")


class OCRRouteError(RuntimeError):
    """All configured OCR routes failed."""


def _pocketmcp_call(name: str, arguments: dict, timeout: int = 60) -> dict:
    url = os.environ.get("POCKETMCP_URL", "")
    key = os.environ.get("POCKETMCP_KEY", "")
    if not url or not key:
        raise RuntimeError("POCKETMCP_URL / POCKETMCP_KEY are not set")
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": name, "arguments": arguments}}
    ).encode()
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json", "X-API-Key": key},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def _take_screenshot(quality: int = 80) -> Image.Image:
    res = _pocketmcp_call("take_screenshot", {"format": "jpg", "quality": quality})
    text = res["result"]["content"][0]["text"]
    payload = json.loads(text)
    if not payload.get("success"):
        raise RuntimeError(payload.get("message") or "take_screenshot failed")
    return Image.open(io.BytesIO(base64.b64decode(payload["data"]))).convert("RGB")


def _screen_state() -> dict:
    res = _pocketmcp_call("screen_state", {})
    text = res["result"]["content"][0]["text"]
    data = json.loads(text)
    if not isinstance(data, dict) or "nodes" not in data:
        message = data.get("message") if isinstance(data, dict) else "screen_state failed"
        raise RuntimeError(message or "screen_state failed")
    return data


# ---------------------------------------------------------------------------
# OCR router: agent vision → external APIs → local macOS OCR
# ---------------------------------------------------------------------------

def _deep_merge(base: dict, override: dict) -> dict:
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def _load_router_config() -> dict:
    cfg = {
        "priority": list(DEFAULT_PRIORITY),
        "agent": {"enabled": True, "capable": None},
        "providers": [],
        "local": {"enabled": True, "engine": "ocr",
                  "languages": ["zh-Hans", "en-US"], "merge_lines": True},
    }
    path = os.path.expanduser(
        os.environ.get("POCKETMCP_VISION_CONFIG", DEFAULT_ROUTER_CONFIG)
    )
    cfg["_path"] = path
    try:
        with open(path, encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict):
            _deep_merge(cfg, loaded)
        else:
            cfg["_config_error"] = "router config must be a JSON object"
    except FileNotFoundError:
        pass
    except Exception as exc:
        cfg["_config_error"] = str(exc)
    priority_env = os.environ.get("POCKETMCP_VISION_PRIORITY")
    if priority_env:
        cfg["priority"] = [p.strip() for p in priority_env.split(",") if p.strip()]
    return cfg


def _agent_capability(cfg: dict) -> tuple[bool, str]:
    """Whether the calling agent can read image content.

    The MCP server cannot ask the client for model capabilities, so this is a
    deliberate opt-in: env var first, then router.json, then a small model-name
    heuristic fed by the bridge. Unknown models are treated as text-only —
    returning an image to a text-only model is useless or an API error.
    """
    env = os.environ.get("POCKETMCP_AGENT_VISION", "").strip().lower()
    if env in {"1", "true", "yes", "on"}:
        return True, "POCKETMCP_AGENT_VISION=1"
    if env in {"0", "false", "no", "off"}:
        return False, "POCKETMCP_AGENT_VISION=0"
    configured = (cfg.get("agent") or {}).get("capable")
    if isinstance(configured, bool):
        return configured, "router.json agent.capable"
    model = (os.environ.get("POCKETMCP_AGENT_MODEL") or "").strip().lower()
    if not model:
        return False, "model unknown; set POCKETMCP_AGENT_VISION=1 for a multimodal agent"
    if any(pattern in model for pattern in AGENT_TEXT_ONLY_PATTERNS):
        return False, f"model {model} is text-only"
    if any(pattern in model for pattern in AGENT_VISION_PATTERNS):
        return True, f"model {model} looks multimodal"
    return False, f"model {model} is not in the known-vision list; set POCKETMCP_AGENT_VISION=1"


def _provider_enabled(provider: dict) -> bool:
    return bool(provider.get("enabled", True))


def _route_chain(cfg: dict, provider: str, engine: str) -> list[dict]:
    provider = (provider or "auto").strip()
    engine = (engine or "ocr").strip().lower()
    configured = [p for p in (cfg.get("providers") or [])
                  if isinstance(p, dict) and p.get("name") and _provider_enabled(p)]
    by_name = {p["name"]: p for p in configured}

    if engine == "omni" and provider in {"auto", "local"}:
        local = dict(cfg.get("local") or {})
        local.update({"name": "local_omni", "type": "local", "engine": "omni"})
        return [local]

    if provider == "auto":
        chain: list[dict] = []
        for item in cfg.get("priority") or DEFAULT_PRIORITY:
            if item == "agent":
                if (cfg.get("agent") or {}).get("enabled", True):
                    capable, _ = _agent_capability(cfg)
                    if capable:
                        chain.append({"name": "agent", "type": "agent"})
            elif item == "external":
                chain.extend(configured)
            elif item == "local":
                if (cfg.get("local") or {}).get("enabled", True):
                    chain.append({"name": "local", "type": "local"})
            elif item in by_name:
                chain.append(by_name[item])
            else:
                raise ValueError(
                    f"unknown route {item!r} in priority; configured providers: "
                    f"{', '.join(by_name) or '(none)'}"
                )
        return chain

    if provider == "agent":
        return [{"name": "agent", "type": "agent"}]
    if provider == "local":
        return [{"name": "local", "type": "local"}]
    if provider == "external":
        return list(configured)
    if provider in by_name:
        return [by_name[provider]]
    raise ValueError(
        f"unknown provider {provider!r}; configured providers: "
        f"{', '.join(by_name) or '(none)'}"
    )


def _get_path(obj, path: str):
    if not path:
        return obj
    current = obj
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            current = current[int(part)]
        else:
            return None
    return current


def _as_bbox(raw, fmt: str, width: int, height: int) -> list[int] | None:
    """Convert a provider bbox to pixel [left, top, right, bottom]."""
    if isinstance(raw, dict):
        if all(k in raw for k in ("left", "top", "right", "bottom")):
            raw = [raw["left"], raw["top"], raw["right"], raw["bottom"]]
        elif all(k in raw for k in ("x", "y", "w", "h")):
            raw = [raw["x"], raw["y"], raw["w"], raw["h"]]
            fmt = "xywh"
        else:
            return None
    if not isinstance(raw, (list, tuple)):
        return None
    try:
        values = [float(v) for v in raw]
    except (TypeError, ValueError):
        return None
    if len(values) >= 8:
        xs, ys = values[0::2], values[1::2]
        left, top, right, bottom = min(xs), min(ys), max(xs), max(ys)
    elif len(values) == 4:
        left, top, right, bottom = values
    else:
        return None

    fmt = (fmt or "ltrb").lower()
    if fmt == "auto":
        fmt = "norm_ltrb" if max(abs(v) for v in values) <= 1.5 else "ltrb"
    if fmt in {"norm_ltrb", "normalized_ltrb"}:
        left, top, right, bottom = (left * width, top * height,
                                    right * width, bottom * height)
    elif fmt in {"norm_xywh", "normalized_xywh"}:
        left, top = left * width, top * height
        right, bottom = left + right * width, top + bottom * height
    elif fmt == "xywh":
        right, bottom = left + right, top + bottom
    elif fmt not in {"ltrb", "xyxy"}:
        raise ValueError(f"unsupported bbox_format {fmt!r}")

    left = max(0, min(width - 1, round(left)))
    top = max(0, min(height - 1, round(top)))
    right = max(left + 1, min(width, round(right)))
    bottom = max(top + 1, min(height, round(bottom)))
    return [left, top, right, bottom]


ELEMENT_TYPES = {"text", "button", "tab", "input", "icon", "image"}
CLICKABLE_TYPES = {"button", "tab", "input", "icon"}


def _normalize_elements(raw_elements, width: int, height: int,
                        min_confidence: float, response: dict) -> list[dict]:
    """Normalize OCR/vision output into text or icon elements.

    An element needs a bbox plus either visible ``text`` or a semantic
    ``label``. Icon-only controls (search, add, back, pin, ...) are kept with
    text="" and label/desc set, so callers can still locate and tap them.
    """
    elements: list[dict] = []
    if not isinstance(raw_elements, list):
        return elements
    text_path = response.get("text_path", "text")
    label_path = response.get("label_path", "label")
    bbox_path = response.get("bbox_path", "bbox")
    confidence_path = response.get("confidence_path", "confidence")
    bbox_format = response.get("bbox_format", "ltrb")
    for item in raw_elements:
        if isinstance(item, str):
            text, label, raw_bbox, confidence = item, None, None, None
            role, clickable = None, None
        elif isinstance(item, dict):
            text = _get_path(item, text_path)
            if text is None:
                for key in ("text", "content", "rec_text", "word",
                            "transcription"):
                    if item.get(key) is not None:
                        text = item[key]
                        break
            label = _get_path(item, label_path)
            if label is None:
                for key in ("label", "desc", "name", "description",
                            "content_description"):
                    if item.get(key) is not None:
                        label = item[key]
                        break
            raw_bbox = _get_path(item, bbox_path)
            if raw_bbox is None:
                for key in ("bbox", "box", "rect", "bounds", "bbox_2d",
                            "coordinates", "points"):
                    if item.get(key) is not None:
                        raw_bbox = item[key]
                        break
            confidence = _get_path(item, confidence_path)
            if confidence is None:
                for key in ("confidence", "score", "rec_score", "prob"):
                    if item.get(key) is not None:
                        confidence = item[key]
                        break
            role = item.get("type")
            clickable = item.get("clickable")
        else:
            continue
        text = str(text or "").strip()
        label = str(label or "").strip()
        if not text and not label:
            continue
        try:
            confidence = None if confidence is None else round(float(confidence), 3)
        except (TypeError, ValueError):
            confidence = None
        if confidence is not None and confidence < min_confidence:
            continue
        bbox = _as_bbox(raw_bbox, bbox_format, width, height)
        if bbox is None:
            continue
        role = str(role or "").strip().lower()
        if role not in ELEMENT_TYPES:
            role = "text" if text else "icon"
        if not isinstance(clickable, bool):
            clickable = role in CLICKABLE_TYPES
        element = {
            "type": role,
            "text": text,
            "desc": label,
            "confidence": confidence,
            "bbox": bbox,
            "clickable": clickable,
        }
        elements.append(element)
    elements.sort(key=lambda e: (e["bbox"][1], e["bbox"][0]))
    return elements


def _image_b64(image: Image.Image, fmt: str = "JPEG", quality: int = 85) -> str:
    buf = io.BytesIO()
    image.save(buf, format=fmt, quality=quality, optimize=True)
    return base64.b64encode(buf.getvalue()).decode()


def _image_content(image: Image.Image) -> ImageContent:
    return ImageContent(type="image", data=_image_b64(image), mimeType="image/jpeg")


def _agent_content(image: Image.Image, payload: dict, instruction: str) -> list:
    meta = dict(payload)
    meta.update({
        "mode": "agent",
        "provider": "agent",
        "image": {"width": image.size[0], "height": image.size[1]},
        "instruction": instruction,
    })
    return [
        TextContent(type="text", text=json.dumps(meta, ensure_ascii=False)),
        _image_content(image),
    ]


def _external_headers(provider: dict) -> dict:
    headers = {"Content-Type": "application/json"}
    headers.update(provider.get("headers") or {})
    key_env = provider.get("api_key_env")
    if key_env:
        key = os.environ.get(key_env, "")
        if not key:
            raise RuntimeError(f"environment variable {key_env} is not set")
        auth_header = provider.get("auth_header", "Authorization")
        prefix = provider.get("auth_prefix", "Bearer ")
        headers[auth_header] = prefix + key
    return headers


def _http_ocr(provider: dict, image: Image.Image) -> list[dict]:
    """Generic JSON OCR API.

    Request: POST JSON with the image as base64 (field names configurable).
    Response: a list of {text, bbox, confidence} at `response.elements_path`;
    also understands PaddleOCR's rec_texts/rec_scores/rec_boxes shape.
    """
    request_cfg = provider.get("request") or {}
    response_cfg = provider.get("response") or {}
    image_field = request_cfg.get("image_field", "image_base64")
    encoding = request_cfg.get("image_encoding", "base64")
    encoded = _image_b64(image)
    if encoding == "data_uri":
        encoded = "data:image/jpeg;base64," + encoded
    payload = dict(request_cfg.get("payload") or {})
    payload[image_field] = encoded
    if request_cfg.get("format_field"):
        payload[request_cfg["format_field"]] = "jpeg"
    if request_cfg.get("width_field"):
        payload[request_cfg["width_field"]] = image.size[0]
    if request_cfg.get("height_field"):
        payload[request_cfg["height_field"]] = image.size[1]

    req = urllib.request.Request(
        provider["url"],
        data=json.dumps(payload).encode(),
        headers=_external_headers(provider),
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=float(provider.get("timeout", 30))) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"HTTP {exc.code}: {body}") from exc

    # PaddleOCR serving: [{"rec_texts": [...], "rec_scores": [...], "rec_boxes": [...]}]
    candidate = data[0] if isinstance(data, list) and data else data
    if isinstance(candidate, dict) and "rec_texts" in candidate:
        texts = candidate.get("rec_texts") or []
        scores = candidate.get("rec_scores") or []
        boxes = candidate.get("rec_boxes") or candidate.get("rec_polys") or []
        raw = [
            {"text": text,
             "confidence": scores[i] if i < len(scores) else None,
             "bbox": boxes[i] if i < len(boxes) else None}
            for i, text in enumerate(texts)
        ]
    else:
        elements_path = response_cfg.get("elements_path", "elements")
        raw = _get_path(data, elements_path)
        if raw is None:
            for fallback in ("elements", "data.elements", "result.elements",
                             "data", "result", "detections"):
                raw = _get_path(data, fallback)
                if isinstance(raw, list):
                    break
        if isinstance(raw, dict):
            raw = raw.get("elements") or raw.get("items")
    normalized = _normalize_elements(
        raw, image.size[0], image.size[1],
        float(provider.get("min_confidence", 0.0)), response_cfg,
    )
    if not normalized:
        raise RuntimeError("provider returned no usable text boxes")
    return normalized


def _extract_json(text: str):
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        start, end = text.find("["), text.rfind("]")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise


def _openai_vision_ocr(provider: dict, image: Image.Image) -> list[dict]:
    """OpenAI-compatible /chat/completions vision endpoint.

    Works with vendor multimodal APIs and self-hosted vLLM/Ollama/LM Studio
    endpoints that implement the same schema.
    """
    width, height = image.size
    default_prompt = (
        "You are an OCR/UI parser. Return ONLY a JSON object, no markdown:\n"
        '{"elements":[{"text":"visible text or empty string",'
        '"label":"semantic name for icon-only controls",'
        '"bbox":[left,top,right,bottom],"confidence":0.0,'
        '"type":"text|button|icon|input|tab","clickable":true}]}\n'
        f"The image is {width}x{height} pixels. bbox is pixel coordinates in "
        "that same image, origin top-left. Include every visible text block, "
        "button label, tab, price and input hint; keep each visual line "
        "separate; do not translate; do not invent text."
    )
    if provider.get("detect_icons", True):
        default_prompt += (
            " Also include icon-only interactive controls: add/plus, "
            "search/magnifier, back, close, more/overflow, pin, menu, "
            "bottom-tab icons and floating action buttons. For an icon with "
            "no visible text set text to \"\" and put a short semantic label "
            "in \"label\" (for example 搜索, 添加, 返回, 置顶, 更多), set "
            "type to \"icon\", clickable to true, and never invent visible "
            "text for it."
        )
    data_uri = "data:image/jpeg;base64," + _image_b64(image)
    detail = provider.get("detail", "high")
    payload = {
        "model": provider.get("model", "gpt-4o-mini"),
        "temperature": 0,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": provider.get("prompt", default_prompt)},
                {"type": "image_url",
                 "image_url": {"url": data_uri, "detail": detail}},
            ],
        }],
    }
    if provider.get("max_tokens"):
        payload["max_tokens"] = int(provider["max_tokens"])
    if provider.get("response_format", True):
        payload["response_format"] = {"type": "json_object"}
    req = urllib.request.Request(
        provider["url"],
        data=json.dumps(payload).encode(),
        headers=_external_headers(provider),
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=float(provider.get("timeout", 120))) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"HTTP {exc.code}: {body}") from exc

    message = ((data.get("choices") or [{}])[0].get("message") or {})
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content
                          if isinstance(part, dict))
    parsed = _extract_json(content or "")
    raw = parsed.get("elements") if isinstance(parsed, dict) else parsed
    response_cfg = provider.get("response") or {}
    normalized = _normalize_elements(
        raw, width, height,
        float(provider.get("min_confidence", 0.0)), response_cfg,
    )
    if not normalized:
        raise RuntimeError("vision LLM returned no usable text boxes")
    return normalized


def _local_elements(provider: dict, image: Image.Image, min_confidence: float,
                    merge_lines: bool, languages: list[str] | None) -> list[dict]:
    if sys.platform != "darwin":
        raise RuntimeError("local macOS Vision OCR is only available on macOS")
    engine = (provider.get("engine") or "ocr").lower()
    if engine == "omni":
        return _omni_elements(image, min_confidence)
    langs = provider.get("languages") or languages or ["zh-Hans", "en-US"]
    return _ocr_elements(
        image, langs, min_confidence,
        bool(provider.get("merge_lines", merge_lines)),
    )


def _run_ocr_route(image: Image.Image, provider: str = "auto",
                   engine: str = "ocr", min_confidence: float = 0.3,
                   merge_lines: bool = True, languages: list[str] | None = None,
                   allow_agent: bool = True, cfg: dict | None = None) -> dict:
    """Resolve the provider chain and return the first successful result.

    Returns {"mode": "agent", ...} when the agent itself should read the image;
    otherwise {"mode": "external"|"local", "provider": name, "elements": [...]}.
    Every failed attempt is kept in `attempts` for diagnostics.
    """
    cfg = cfg or _load_router_config()
    try:
        chain = _route_chain(cfg, provider, engine)
    except Exception as exc:
        raise OCRRouteError(str(exc)) from exc
    if not chain:
        raise OCRRouteError(json.dumps({
            "error": "no OCR route is available",
            "config_path": cfg.get("_path"),
            "hint": "add a provider to ~/.config/pocketmcp-vision/router.json "
                    "(see scripts/vision_router.example.json), or call with "
                    "provider='local' on macOS / provider='agent' for a "
                    "multimodal agent",
        }, ensure_ascii=False))

    attempts: list[dict] = []
    for route in chain:
        kind = (route.get("type") or "http").lower()
        name = route.get("name") or kind
        if kind == "agent":
            if not allow_agent:
                attempts.append({"provider": name,
                                 "error": "agent route skipped by this tool"})
                continue
            return {"mode": "agent", "provider": name, "image": image,
                    "attempts": attempts}
        try:
            if kind == "local":
                elements = _local_elements(
                    route, image, min_confidence, merge_lines, languages
                )
            elif kind == "http":
                elements = _http_ocr(route, image)
            elif kind == "openai_vision":
                elements = _openai_vision_ocr(route, image)
            else:
                raise ValueError(f"unsupported provider type {kind!r}")
            if not elements:
                raise RuntimeError("provider returned no elements")
            return {"mode": "external" if kind != "local" else "local",
                    "provider": name, "elements": elements,
                    "attempts": attempts}
        except Exception as exc:
            attempts.append({"provider": name, "error": str(exc)[:500]})
    raise OCRRouteError(json.dumps({
        "error": "all OCR routes failed",
        "config_path": cfg.get("_path"),
        "attempts": attempts,
        "hint": "check provider URLs/keys, or use provider='agent' with a "
                "multimodal model; local macOS OCR is only a last resort",
    }, ensure_ascii=False))


def _norm_text(value: str) -> str:
    return "".join(str(value or "").split()).lower()


def _box_area(box: list[int]) -> int:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def _contains(outer: list[int], inner: list[int], tol: int = 2) -> bool:
    return (outer[0] - tol <= inner[0] and outer[1] - tol <= inner[1]
            and inner[2] <= outer[2] + tol and inner[3] <= outer[3] + tol)


def _center(box: list[int]) -> list[int]:
    return [(box[0] + box[2]) // 2, (box[1] + box[3]) // 2]


def _a11y_nodes(state: dict, max_nodes: int) -> tuple[list[dict], bool]:
    nodes: list[dict] = []
    seen = set()
    raw_nodes = state.get("nodes") or []
    for index, raw in enumerate(raw_nodes[:max_nodes], start=1):
        bounds = raw.get("bounds") or {}
        box = [int(bounds.get("left", 0)), int(bounds.get("top", 0)),
               int(bounds.get("right", 0)), int(bounds.get("bottom", 0))]
        if _box_area(box) <= 0:
            continue
        text = (raw.get("text") or "").strip()
        desc = (raw.get("content_description") or "").strip()
        class_name = raw.get("class_name") or ""
        key = (tuple(box), text, desc, class_name)
        if key in seen:
            continue
        seen.add(key)
        clickable = bool(raw.get("clickable"))
        if "Button" in class_name:
            role = "button"
        elif text:
            role = "text"
        elif clickable:
            role = "button"
        else:
            role = "container"
        nodes.append({
            "id": f"n{index}",
            "type": role,
            "text": text,
            "desc": desc,
            "class": class_name,
            "clickable": clickable,
            "bounds": box,
            "center": _center(box),
            "source": "a11y",
            "children": [],
        })
    return nodes, len(raw_nodes) > max_nodes


def _build_tree(state: dict, ocr_elements: list[dict], width: int, height: int,
                max_nodes: int) -> tuple[dict, dict]:
    """Rebuild a tree from PocketMCP's flat node list + OCR leaves.

    screen_state returns no parent/child links, so nesting is inferred by
    geometric containment (smallest enclosing box is the parent). OCR blocks
    that do not duplicate an accessibility text node are attached to the
    smallest container under their center — this is what fills WeChat/WebView
    screens where the accessibility tree is nearly empty.
    """
    root = {
        "id": "root", "type": "screen", "text": "", "desc": "",
        "class": "android.view.FrameLayout", "clickable": False,
        "bounds": [0, 0, width, height], "center": [width // 2, height // 2],
        "source": "system", "children": [],
    }
    a11y, truncated = _a11y_nodes(state, max_nodes)
    placed: list[dict] = []
    parent_of: dict[str, dict] = {}
    for node in sorted(a11y, key=lambda n: (_box_area(n["bounds"]),
                                            n["bounds"][1], n["bounds"][0]),
                       reverse=True):
        best = None
        for candidate in placed:
            if (_box_area(candidate["bounds"]) > _box_area(node["bounds"])
                    and _contains(candidate["bounds"], node["bounds"])):
                if best is None or _box_area(candidate["bounds"]) < _box_area(best["bounds"]):
                    best = candidate
        parent = best or root
        parent["children"].append(node)
        parent_of[node["id"]] = parent
        placed.append(node)

    ocr_added = 0
    for index, element in enumerate(ocr_elements[:200], start=1):
        center = element.get("center") or _center(element["bbox"])
        point = [center[0], center[1], center[0] + 1, center[1] + 1]
        label = _norm_text(element.get("text") or element.get("desc") or "")
        duplicate = False
        for node in a11y:
            if not _contains(node["bounds"], point):
                continue
            node_label = _norm_text(node.get("text") or node.get("desc"))
            if node_label and (node_label == label
                               or (len(label) >= 2 and (label in node_label
                                                        or node_label in label))):
                duplicate = True
                break
        if duplicate:
            continue
        best = None
        for node in a11y:
            if _contains(node["bounds"], point):
                if best is None or _box_area(node["bounds"]) < _box_area(best["bounds"]):
                    best = node
        if best is not None and best["type"] == "text":
            best = parent_of.get(best["id"], root)
        parent = best or root
        parent["children"].append(
            _layout_leaf(element, f"o{index}", source="ocr")
        )
        ocr_added += 1

    def sort_recursive(node: dict) -> None:
        node["children"].sort(key=lambda c: (c["bounds"][1], c["bounds"][0]))
        for child in node["children"]:
            sort_recursive(child)

    def count(node: dict) -> int:
        return 1 + sum(count(child) for child in node["children"])

    def depth(node: dict) -> int:
        return 1 + max([depth(child) for child in node["children"]] or [0])

    sort_recursive(root)
    stats = {
        "foreground_package": state.get("foreground_package", ""),
        "a11y_nodes": len(a11y),
        "ocr_added": ocr_added,
        "total_nodes": count(root),
        "depth": depth(root),
        "truncated": truncated,
    }
    return root, stats


def _cluster_rows(elements: list[dict]) -> list[dict]:
    """Group OCR boxes into visual rows (same-line overlap ≥ 50%)."""
    rows: list[dict] = []
    for element in sorted(elements, key=lambda e: (e["bbox"][1], e["bbox"][0])):
        box = element["bbox"]
        height = max(1, box[3] - box[1])
        best = None
        best_overlap = 0.0
        for row in rows:
            row_box = row["bounds"]
            row_height = max(1, row_box[3] - row_box[1])
            overlap = min(row_box[3], box[3]) - max(row_box[1], box[1])
            ratio = overlap / max(1, min(height, row_height))
            if ratio >= 0.5 and ratio > best_overlap:
                best, best_overlap = row, ratio
        if best is not None:
            bounds = best["bounds"]
            best["bounds"] = [min(bounds[0], box[0]), min(bounds[1], box[1]),
                              max(bounds[2], box[2]), max(bounds[3], box[3])]
            best["items"].append(element)
        else:
            rows.append({"bounds": list(box), "items": [element]})
    rows.sort(key=lambda row: (row["bounds"][1], row["bounds"][0]))
    return rows


LEAF_CLASSES = {
    "text": ("ocr_text", "android.widget.TextView"),
    "icon": ("icon", "android.widget.ImageButton"),
    "button": ("button", "android.widget.Button"),
    "tab": ("tab", "android.widget.Button"),
    "input": ("input", "android.widget.EditText"),
    "image": ("image", "android.widget.ImageView"),
}


def _layout_leaf(element: dict, node_id: str, source: str = "ocr") -> dict:
    box = element["bbox"]
    role = str(element.get("type") or "text").lower()
    node_type, node_class = LEAF_CLASSES.get(
        role, ("ocr_text", "android.widget.TextView")
    )
    return {
        "id": node_id,
        "type": node_type,
        "text": element.get("text", ""),
        "desc": element.get("desc", ""),
        "class": node_class,
        "clickable": bool(element.get(
            "clickable", role in CLICKABLE_TYPES
        )),
        "bounds": box,
        "center": _center(box),
        "source": source,
        "confidence": element.get("confidence"),
        "children": [],
    }


def _build_ocr_tree(elements: list[dict], width: int, height: int,
                    source: str = "ocr") -> tuple[dict, dict]:
    """Build a layout tree from OCR boxes alone (no accessibility data).

    Rows are visual lines; consecutive rows are grouped into blocks when the
    vertical gap is large (status bar / title / content / tab bar). The result
    is a pseudo-tree: screen → block → row → text leaf. It has no real view
    classes or clickability, but it keeps same-line and nearby text together.
    """
    root = {
        "id": "root", "type": "screen", "text": "", "desc": "",
        "class": "android.view.FrameLayout", "clickable": False,
        "bounds": [0, 0, width, height], "center": [width // 2, height // 2],
        "source": "image", "children": [],
    }
    rows = _cluster_rows(elements)
    row_nodes: list[dict] = []
    for row_index, row in enumerate(rows, start=1):
        row_box = row["bounds"]
        children = [
            _layout_leaf(element, f"r{row_index}t{leaf_index}", source)
            for leaf_index, element in enumerate(
                sorted(row["items"], key=lambda e: e["bbox"][0]), start=1
            )
        ]
        row_nodes.append({
            "id": f"r{row_index}",
            "type": "row",
            "text": "",
            "desc": "",
            "class": "android.widget.LinearLayout",
            "clickable": False,
            "bounds": row_box,
            "center": _center(row_box),
            "source": "layout",
            "children": children,
        })

    if row_nodes:
        heights = sorted(node["bounds"][3] - node["bounds"][1] for node in row_nodes)
        median_height = heights[len(heights) // 2] or 1
        gap_threshold = max(40, int(median_height * 1.6))
        blocks: list[list[dict]] = []
        current = [row_nodes[0]]
        for previous, node in zip(row_nodes, row_nodes[1:]):
            gap = node["bounds"][1] - previous["bounds"][3]
            if gap > gap_threshold:
                blocks.append(current)
                current = []
            current.append(node)
        blocks.append(current)
    else:
        blocks = []

    for block_index, block_rows in enumerate(blocks, start=1):
        first = block_rows[0]["bounds"]
        block_box = [first[0], first[1], first[2], first[3]]
        for node in block_rows[1:]:
            box = node["bounds"]
            block_box = [min(block_box[0], box[0]), min(block_box[1], box[1]),
                         max(block_box[2], box[2]), max(block_box[3], box[3])]
        root["children"].append({
            "id": f"b{block_index}",
            "type": "block",
            "text": "",
            "desc": "",
            "class": "android.widget.FrameLayout",
            "clickable": False,
            "bounds": block_box,
            "center": _center(block_box),
            "source": "layout",
            "children": block_rows,
        })

    def count(node: dict) -> int:
        return 1 + sum(count(child) for child in node["children"])

    def depth(node: dict) -> int:
        return 1 + max([depth(child) for child in node["children"]] or [0])

    stats = {
        "elements": len(elements),
        "rows": len(row_nodes),
        "blocks": len(blocks),
        "total_nodes": count(root),
        "depth": depth(root),
        "icons": sum(1 for e in elements
                     if (e.get("type") or "") == "icon"),
        "buttons": sum(1 for e in elements
                       if (e.get("type") or "") in {"button", "tab", "input"}),
    }
    return root, stats


def _write_uitree_file(root: dict, stats: dict, fmt: str, path: str,
                       width: int, height: int, source: dict,
                       package: str = "") -> dict:
    fmt = (fmt or "json").lower()
    if fmt not in {"json", "xml"}:
        raise ValueError("fmt must be 'json' or 'xml'")
    path = os.path.abspath(os.path.expanduser(path))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if fmt == "xml":
        content = _to_uiautomator_xml(root, package)
    else:
        content = json.dumps({
            "format": "pocketmcp-uitree/1",
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "source": source,
            "screen": {"width": width, "height": height,
                       "foreground_package": package},
            "stats": stats,
            "root": root,
        }, ensure_ascii=False, indent=2)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.chmod(path, 0o600)
    payload = {"path": path, "format": fmt, "stats": stats}
    if fmt == "json" and len(content) <= 50000:
        payload["root"] = root
    return payload


def _to_uiautomator_xml(root: dict, package: str) -> str:
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<hierarchy rotation="0">']

    def emit(node: dict, depth: int, index: int) -> None:
        box = node["bounds"]
        attrs = [
            ("index", str(index)),
            ("text", node.get("text", "")),
            ("resource-id", ""),
            ("class", node.get("class") or "android.view.View"),
            ("package", package),
            ("content-desc", node.get("desc", "")),
            ("checkable", "false"),
            ("checked", "false"),
            ("clickable", "true" if node.get("clickable") else "false"),
            ("enabled", "true"),
            ("focusable", "false"),
            ("focused", "false"),
            ("scrollable", "false"),
            ("long-clickable", "false"),
            ("password", "false"),
            ("selected", "false"),
            ("bounds", f"[{box[0]},{box[1]}][{box[2]},{box[3]}]"),
            ("source", node.get("source", "")),
        ]
        if node.get("confidence") is not None:
            attrs.append(("confidence", str(node["confidence"])))
        attr_text = " ".join(f"{name}={quoteattr(str(value))}" for name, value in attrs)
        indent = "  " * depth
        lines.append(f"{indent}<node {attr_text}>")
        for child_index, child in enumerate(node["children"]):
            emit(child, depth + 1, child_index)
        lines.append(f"{indent}</node>")

    emit(root, 1, 0)
    lines.append("</hierarchy>")
    return "\n".join(lines) + "\n"


def _default_uitree_path(fmt: str) -> str:
    cache = os.path.expanduser("~/.cache/pocketmcp-vision")
    os.makedirs(cache, exist_ok=True)
    return os.path.join(cache, "uitree.xml" if fmt == "xml" else "uitree.json")


def _join_text(a: str, b: str) -> str:
    if a and b and a[-1].isalnum() and b[0].isalnum():
        return a + " " + b
    return a + b


def _merge_same_line(elements: list[dict], image_width: int) -> list[dict]:
    """Join OCR blocks that sit on the same visual line (e.g. 'YOYO建' + '议')."""
    gap_max = max(10, int(image_width * 0.012))
    out: list[dict] = []
    for el in sorted(elements, key=lambda e: (e["bbox"][1], e["bbox"][0])):
        merged = False
        for host in reversed(out[-10:]):
            h_top, h_bottom = host["bbox"][1], host["bbox"][3]
            e_top, e_bottom = el["bbox"][1], el["bbox"][3]
            overlap = min(h_bottom, e_bottom) - max(h_top, e_top)
            min_h = max(1, min(h_bottom - h_top, e_bottom - e_top))
            same_line = overlap / min_h >= 0.6
            h_gap = el["bbox"][0] - host["bbox"][2]
            if same_line and -2 <= h_gap <= gap_max:
                host["text"] = _join_text(host["text"], el["text"])
                host["bbox"] = [
                    min(host["bbox"][0], el["bbox"][0]),
                    min(host["bbox"][1], el["bbox"][1]),
                    max(host["bbox"][2], el["bbox"][2]),
                    max(host["bbox"][3], el["bbox"][3]),
                ]
                host["confidence"] = round((host["confidence"] + el["confidence"]) / 2, 2)
                merged = True
                break
        if not merged:
            out.append(el)
    return out


def _ocr_elements(image: Image.Image, languages: list[str],
                  min_confidence: float, merge_lines: bool) -> list[dict]:
    from ocrmac import ocrmac

    width, height = image.size
    blocks = ocrmac.OCR(image, language_preference=languages).recognize()
    elements: list[dict] = []
    for text, confidence, bbox in blocks:
        text = (text or "").strip()
        if not text or confidence < min_confidence:
            continue
        x, y, w, h = bbox  # normalized, origin bottom-left
        left = max(0, min(width - 1, round(x * width)))
        top = max(0, min(height - 1, round((1 - y - h) * height)))
        right = max(left + 1, min(width, round((x + w) * width)))
        bottom = max(top + 1, min(height, round((1 - y) * height)))
        elements.append({
            "type": "text",
            "text": text,
            "confidence": round(float(confidence), 2),
            "bbox": [left, top, right, bottom],
        })
    if merge_lines:
        elements = _merge_same_line(elements, width)
    return elements


def _omni_elements(image: Image.Image, min_confidence: float) -> list[dict]:
    """Optional OmniParser path. Needs `mobile-parser` installed in this venv."""
    import mobile_parser.parser as mp

    # Chinese OCR (the package hardcodes en/ja) and a larger parse resolution
    # so small Chinese labels survive downscaling.
    if not getattr(mp, "_pocketmcp_patched", False):
        original_resize = mp.OmniParserSimple._resize_for_parsing
        mp.OmniParserSimple._resize_for_parsing = staticmethod(
            lambda img, max_size=1536: original_resize(img, max_size)
        )
        mp._pocketmcp_patched = True

    parser = mp.get_parser()
    if parser._ocr_reader is None:
        import easyocr
        parser._ocr_reader = easyocr.Reader(
            ["ch_sim", "en"], gpu=(parser.device == "cuda")
        )

    result = parser.parse_image(image, box_threshold=0.05)
    elements = []
    for item in result.get("elements", []):
        if item.get("type") == "icon" and min_confidence >= 0.6:
            # OmniParser does not expose per-icon confidence; skip only when the
            # caller explicitly asks for high-confidence detections.
            continue
        left, top, right, bottom = item["bbox_pixel"]
        role = str(item.get("type") or "icon").lower()
        text = (item.get("content") or "").strip()
        desc = (item.get("description") or item.get("label") or "").strip()
        elements.append({
            "type": role if role in ELEMENT_TYPES else "icon",
            "text": text,
            "desc": desc,
            "confidence": None,
            "bbox": [int(left), int(top), int(right), int(bottom)],
            "clickable": role in CLICKABLE_TYPES,
        })
    return [e for e in elements if e["text"] or e.get("type") == "icon"]


def _finalize(image: Image.Image, elements: list[dict], engine: str,
              started: float, max_elements: int, provider: str = "",
              attempts: list[dict] | None = None) -> str:
    elements.sort(key=lambda e: (e["bbox"][1], e["bbox"][0]))
    elements = elements[:max_elements]
    for index, el in enumerate(elements, start=1):
        left, top, right, bottom = el["bbox"]
        el["id"] = index
        el["center"] = [(left + right) // 2, (top + bottom) // 2]
    payload = {
        "engine": engine,
        "provider": provider or engine,
        "image": {"width": image.size[0], "height": image.size[1]},
        "elapsed_ms": round((time.time() - started) * 1000),
        "element_count": len(elements),
        "elements": elements,
        "hint": "Tap with pocketmcp tap(x=center[0], y=center[1]); "
                "re-check with screen_state afterwards.",
    }
    if attempts:
        payload["attempts"] = attempts
    return json.dumps(payload, ensure_ascii=False)


def _error_json(exc: Exception) -> str:
    message = str(exc)
    try:
        payload = json.loads(message)
        if isinstance(payload, dict):
            return json.dumps(payload, ensure_ascii=False)
    except ValueError:
        pass
    return json.dumps({"error": message}, ensure_ascii=False)


def _local_available() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        import ocrmac  # noqa: F401
        return True
    except Exception:
        return False


@mcp.tool()
def vision_router_info() -> str:
    """Show OCR routing: agent vision, external providers, local fallback.

    Use this before blaming OCR. Returns the router config path, the priority
    order, whether the calling agent is considered multimodal (and why), every
    configured external provider (URL/type/enabled, key env name — never the
    key value), and whether local macOS OCR is usable on this machine.
    """
    cfg = _load_router_config()
    capable, reason = _agent_capability(cfg)
    providers = []
    for provider in cfg.get("providers") or []:
        if not isinstance(provider, dict):
            continue
        key_env = provider.get("api_key_env")
        providers.append({
            "name": provider.get("name"),
            "type": provider.get("type", "http"),
            "url": provider.get("url"),
            "model": provider.get("model"),
            "enabled": _provider_enabled(provider),
            "api_key_env": key_env,
            "key_configured": bool(os.environ.get(key_env)) if key_env else None,
        })
    routes: list[str] = []
    routes_error = ""
    try:
        routes = [r.get("name") or r.get("type")
                  for r in _route_chain(cfg, "auto", "ocr")]
    except Exception as exc:
        routes_error = str(exc)
    payload = {
        "config_path": cfg.get("_path"),
        "config_exists": os.path.exists(cfg.get("_path") or ""),
        "config_error": cfg.get("_config_error"),
        "priority": cfg.get("priority"),
        "auto_routes": routes,
        "routes_error": routes_error or None,
        "agent": {
            "enabled": (cfg.get("agent") or {}).get("enabled", True),
            "capable": capable,
            "reason": reason,
            "model": os.environ.get("POCKETMCP_AGENT_MODEL") or None,
            "env_override": os.environ.get("POCKETMCP_AGENT_VISION") or None,
        },
        "providers": providers,
        "local": {
            "enabled": (cfg.get("local") or {}).get("enabled", True),
            "available": _local_available(),
            "engine": (cfg.get("local") or {}).get("engine", "ocr"),
            "note": "macOS-only last resort; not portable",
        },
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


@mcp.tool()
def view_image(image_path: str):
    """Return a local image to the calling agent as MCP image content.

    Use this only when you are a multimodal model and want to inspect a
    screenshot yourself (agent-as-OCR). Text-only models cannot use it.
    The image is not parsed here; read it visually, then act with PocketMCP
    or submit extracted boxes through save_uitree.
    """
    try:
        source_path = os.path.abspath(os.path.expanduser(image_path))
        image = Image.open(source_path).convert("RGB")
        instruction = (
            "这是原图（见 image block）。如果你能看到图像：直接按视觉识别界面。"
            "除了文字，也要识别无文字的图标/按钮（加号、搜索、返回、更多、"
            "置顶、关闭、底部 tab 图标等）：text 留空，用 label 写语义名"
            "（如 搜索/添加/返回/置顶/更多），type=icon，clickable=true。"
            "需要落盘成 UI tree 时，调用 save_uitree("
            "elements=[{text,label,type,bbox,clickable}], "
            f"image_path={source_path!r})，bbox 用像素 [left,top,right,bottom]。"
            "如果你只收到 [Unsupported Image]，说明当前 agent 不是多模态模型，"
            "改用 image_to_uitree(provider='auto') 或配置外部 OCR。"
        )
        return _agent_content(
            image,
            {"tool": "view_image", "image_path": source_path},
            instruction,
        )
    except Exception as exc:
        return _error_json(exc)


@mcp.tool()
def parse_screen(engine: str = "ocr", min_confidence: float = 0.3,
                 merge_lines: bool = True, max_elements: int = 80,
                 provider: str = "auto"):
    """Capture the phone screen and return UI elements with pixel coordinates.

    Use this when screen_state returns nothing / too few nodes, when the target
    text is missing from the accessibility tree (WeChat, Flutter, WebView,
    games, Canvas), or when tap(text=...) failed.

    provider="auto" routes by priority: agent vision (if the calling model is
    multimodal) → configured external OCR URLs → local macOS OCR (last resort).
    Set provider="agent" to force the image back to yourself, a provider name
    to pin one external API, "external" for the configured list, or "local".
    engine="omni" (local mobile-parser) still works when installed.

    Normal result: JSON with elements[].text or .desc (icon label),
    .type (text/button/icon/input/tab), .clickable,
    .bbox=[left,top,right,bottom], .center=[x,y], .confidence.
    Tap via pocketmcp tap(x=center[0], y=center[1]).
    Agent route: a text instruction plus the actual screenshot as image content;
    read it visually and tap with PocketMCP. The screenshot is taken through
    PocketMCP; no adb is used.
    """
    try:
        started = time.time()
        image = _take_screenshot()
        route = _run_ocr_route(image, provider, engine, min_confidence,
                               merge_lines, None)
        if route["mode"] == "agent":
            return _agent_content(
                image,
                {"tool": "parse_screen", "foreground": "phone screenshot"},
                "这是当前手机全屏截图。你作为多模态模型直接识别文字、按钮、"
                "输入框，以及纯图标控件（加号、搜索、返回、更多、置顶、关闭、"
                "底部 tab 图标等）：图标没有可见文字时 text 留空，用 label "
                "写语义名（如 搜索/添加/返回/置顶/更多），type=icon，"
                "clickable=true。需要点击时根据截图中的像素位置调用 "
                "pocketmcp tap(x,y)，然后 screen_state 复核；不要目测完不复核"
                "就连点。需要保存树时调用 save_uitree(elements=[{text,label,"
                "type,bbox,clickable}], ...)。",
            )
        return _finalize(image, route["elements"], engine, started,
                         max_elements, route["provider"], route["attempts"])
    except Exception as exc:  # surface the reason to the agent
        return _error_json(exc)


@mcp.tool()
def parse_image(path: str, engine: str = "ocr", min_confidence: float = 0.3,
                merge_lines: bool = True, max_elements: int = 80,
                provider: str = "auto"):
    """Parse an existing local image file into UI elements (debug / offline use).

    Same routing and output schema as parse_screen: provider="auto" tries the
    agent itself (if multimodal), then external OCR APIs, then local macOS OCR.
    Elements include text and icon-only controls (type/desc/clickable).
    Coordinates are in the image's own pixel space, so only tap with them if
    that image is a full-screen capture.
    """
    try:
        started = time.time()
        image = Image.open(path).convert("RGB")
        route = _run_ocr_route(image, provider, engine, min_confidence,
                               merge_lines, None)
        if route["mode"] == "agent":
            return _agent_content(
                image,
                {"tool": "parse_image", "image_path": os.path.abspath(path)},
                "这是你要解析的图片。你作为多模态模型直接识别其中的文字、"
                "按钮和纯图标控件；无文字图标用 label 命名（如 搜索/添加/"
                "返回/更多）、text 留空、type=icon、clickable=true。"
                "需要保存时调用 save_uitree；坐标用图片自身像素。"
                "如果看不到图（[Unsupported Image]），改用 provider='local' "
                "或配置外部 OCR。",
            )
        return _finalize(image, route["elements"], engine, started,
                         max_elements, route["provider"], route["attempts"])
    except Exception as exc:
        return _error_json(exc)


@mcp.tool()
def image_to_uitree(image_path: str, save_path: str = "", fmt: str = "json",
                    engine: str = "ocr", min_confidence: float = 0.3,
                    max_elements: int = 200, provider: str = "auto"):
    """Convert a local image file into a UI tree file (no phone required).

    This is the pure-image fallback: it only uses OCR boxes, never the
    accessibility tree, so it works for screenshots copied from anywhere.
    Layout is inferred geometrically: screen → block (large vertical gaps) →
    row (visual line) → text leaf.

    provider="auto" routes by priority: agent vision → external OCR URLs →
    local macOS OCR. On the agent route this tool returns the image to you
    (the model) instead of a tree; read it, then call save_uitree with boxes.

    fmt="json" writes format "pocketmcp-uitree/1"; fmt="xml" writes a
    uiautomator-style <hierarchy>. save_path empty →
    ~/.cache/pocketmcp-vision/image-uitree.{json,xml}.
    Returns {path, format, stats} and the root inline for small JSON files.
    """
    try:
        source_path = os.path.abspath(os.path.expanduser(image_path))
        image = Image.open(source_path).convert("RGB")
        route = _run_ocr_route(image, provider, engine, min_confidence,
                               True, None)
        if route["mode"] == "agent":
            return _agent_content(
                image,
                {"tool": "image_to_uitree", "image_path": source_path,
                 "save_path": save_path, "fmt": fmt},
                "你作为多模态模型读取这张图，识别所有可见文字块、按钮、tab、"
                "输入提示，以及纯图标控件（加号、搜索、返回、更多、置顶、"
                "关闭、底部 tab 图标、悬浮按钮等）。元素格式：{text, label, "
                "type: text|button|icon|input|tab, bbox:[left,top,right,"
                "bottom], confidence, clickable}。无文字图标 text 留空、"
                "label 必填（如 搜索/添加/返回/置顶/更多）、type=icon、"
                "clickable=true；不要给图标编造可见文字。"
                "然后调用 save_uitree(elements=[...], "
                f"image_path={source_path!r}, fmt={fmt!r}"
                + (f", save_path={save_path!r}" if save_path else "")
                + ")。bbox 必须是图片像素坐标，每行文字单独一项，不要翻译。"
                "若你看不到图（[Unsupported Image]），说明不是多模态模型，"
                "改用 provider='local' 或配置外部 OCR。",
            )
        elements = route["elements"][:max_elements]
        root, stats = _build_ocr_tree(elements, *image.size)
        stats["provider"] = route["provider"]
        if route["attempts"]:
            stats["attempts"] = route["attempts"]

        if not save_path:
            cache = os.path.expanduser("~/.cache/pocketmcp-vision")
            os.makedirs(cache, exist_ok=True)
            save_path = os.path.join(
                cache, "image-uitree.xml" if fmt.lower() == "xml"
                else "image-uitree.json"
            )
        payload = _write_uitree_file(
            root, stats, fmt, save_path, image.size[0], image.size[1],
            {"kind": "image", "path": source_path,
             "provider": route["provider"], "attempts": route["attempts"]},
        )
        return json.dumps(payload, ensure_ascii=False)
    except Exception as exc:
        return _error_json(exc)


@mcp.tool()
def save_uitree(elements: list[dict], image_path: str = "", width: int = 0,
                height: int = 0, save_path: str = "", fmt: str = "json",
                bbox_format: str = "ltrb") -> str:
    """Save agent-extracted text and icon boxes as a UI tree file.

    This closes the agent-as-OCR loop: read the image yourself, then submit
    [{text?, label?, bbox:[left,top,right,bottom], confidence?, type?,
    clickable?}, ...] here. text may be empty for an icon-only control when
    label names it (搜索/添加/返回/置顶/更多). type is
    text|button|icon|input|tab|image.
    bbox_format: ltrb (default, pixels), xywh, norm_ltrb, norm_xywh.
    Image dimensions come from image_path, or pass width/height explicitly.
    Output layout is the same geometric pseudo-tree as image_to_uitree:
    screen → block → row → leaf. Leaves carry source="agent" and keep their
    type/clickable flag, so icon buttons are searchable and tappable.
    """
    try:
        source_path = ""
        if image_path:
            source_path = os.path.abspath(os.path.expanduser(image_path))
            with Image.open(source_path) as image:
                width, height = image.size
        if width <= 0 or height <= 0:
            raise ValueError("provide image_path or positive width/height")
        normalized = _normalize_elements(
            elements, width, height, 0.0, {"bbox_format": bbox_format}
        )
        if not normalized:
            raise ValueError(
                "no valid elements (need bbox plus text or label)"
            )
        root, stats = _build_ocr_tree(normalized, width, height, source="agent")
        stats["provider"] = "agent"
        if not save_path:
            cache = os.path.expanduser("~/.cache/pocketmcp-vision")
            os.makedirs(cache, exist_ok=True)
            save_path = os.path.join(
                cache, "agent-uitree.xml" if fmt.lower() == "xml"
                else "agent-uitree.json"
            )
        payload = _write_uitree_file(
            root, stats, fmt, save_path, width, height,
            {"kind": "image" if source_path else "agent",
             "path": source_path, "provider": "agent"},
        )
        return json.dumps(payload, ensure_ascii=False)
    except Exception as exc:
        return _error_json(exc)


@mcp.tool()
def dump_uitree(save_path: str = "", fmt: str = "json", include_ocr: bool = True,
                min_confidence: float = 0.3, max_nodes: int = 400,
                provider: str = "auto") -> str:
    """Dump the current screen to a UI tree file (JSON or uiautomator XML).

    The hierarchy comes from two sources: PocketMCP screen_state (flat node
    list with class/clickable/bounds, nesting rebuilt by geometric
    containment) and OCR leaves for text the accessibility tree does not
    expose. OCR follows the same router (agent vision is skipped here because
    a programmatic tree is required; external providers then local OCR).
    OCR blocks that duplicate an accessibility text node are dropped.

    Nodes carry: id, type, text, desc, class, clickable, bounds
    [left,top,right,bottom], center, source ("a11y"/"ocr"/"agent"/"system"),
    children. If all OCR routes fail but screen_state works, the tree is still
    written and stats.ocr_error explains the failure.

    fmt="json" writes format "pocketmcp-uitree/1"; fmt="xml" writes a
    uiautomator-style <hierarchy><node .../></hierarchy> document.
    save_path empty → ~/.cache/pocketmcp-vision/uitree.{json,xml}.
    """
    try:
        state = _screen_state()
        ocr_elements = []
        ocr_provider = ""
        ocr_error = ""
        if include_ocr:
            image = _take_screenshot()
            width, height = image.size
            try:
                route = _run_ocr_route(image, provider, "ocr",
                                       min_confidence, True, None,
                                       allow_agent=False)
                ocr_elements = route["elements"]
                ocr_provider = route["provider"]
            except Exception as exc:
                ocr_error = str(exc)
        else:
            rights = [int((n.get("bounds") or {}).get("right", 0))
                      for n in state.get("nodes") or []]
            bottoms = [int((n.get("bounds") or {}).get("bottom", 0))
                       for n in state.get("nodes") or []]
            width = max(rights or [0]) or 1080
            height = max(bottoms or [0]) or 2400

        root, stats = _build_tree(state, ocr_elements, width, height, max_nodes)
        stats["ocr_provider"] = ocr_provider or None
        if ocr_error:
            stats["ocr_error"] = ocr_error
        fmt = (fmt or "json").lower()
        if fmt not in {"json", "xml"}:
            raise ValueError("fmt must be 'json' or 'xml'")
        path = (os.path.abspath(os.path.expanduser(save_path)) if save_path
                else _default_uitree_path(fmt))
        payload = _write_uitree_file(
            root, stats, fmt, path, width, height,
            {"kind": "screen", "a11y": True, "ocr": include_ocr,
             "provider": ocr_provider or None},
            package=stats["foreground_package"],
        )
        return json.dumps(payload, ensure_ascii=False)
    except Exception as exc:
        return _error_json(exc)


if __name__ == "__main__":
    mcp.run()
