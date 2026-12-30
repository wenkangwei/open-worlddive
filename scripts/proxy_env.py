#!/usr/bin/env python3
"""进程启动时统一把代理环境变量规范为实测可用值（优先本地中继 proxy_relay）。

所有会出网的长驻/批处理进程（bridge、飞书通道、SOP worker 等）都调用这里，
不再信任自己继承到的 http_proxy（cron/daemon/手动 shell 的 env 各不相同且会过期）。
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

PROXY_KEYS = ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")
# 本机 + Tailscale tailnet（PC 100.64.0.3 / 手机系统 100.64.0.1 / 手机内嵌 tsnet 100.64.0.2）
# + MagicDNS 名称/域 + 手机 LAN 地址：这些地址永远不走 HTTP 代理
NO_PROXY_ITEMS = (
    "localhost", "127.0.0.1", "::1",
    "100.64.0.3", "100.64.0.1", "100.64.0.2",
    "niji-phone", "mar-lx3a", ".example.ts.net", ".ts.net",
    "192.168.1.10", "192.168.1.20",
)
_LOCAL_NO_PROXY = NO_PROXY_ITEMS


def load_claude_settings_env(path: str | Path | None = None) -> dict[str, str]:
    """读取 ~/.claude/settings.json 的 env（ANTHROPIC_* 等）——只读，不打印内容。

    cron/daemon 拉起的 bridge/飞书进程拿不到用户 shell env；Claude SDK 的
    setting_sources=() 又不会自动加载用户 settings 的 env，所以必须显式注入。
    """
    p = Path(path) if path else (Path.home() / ".claude" / "settings.json")
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    env = cfg.get("env")
    if not isinstance(env, dict):
        return {}
    return {str(k): str(v) for k, v in env.items() if isinstance(v, (str, int, float))}


def strip_nested_claude_env() -> None:
    """去掉从 Claude Code 会话继承的嵌套标记，避免子进程 claude 行为异常。"""
    for k in list(os.environ):
        if k.startswith("CLAUDE") or k in ("AI_AGENT", "CLAUDECODE"):
            os.environ.pop(k, None)


def ensure_runtime_env(root: str | Path | None = None, timeout: float = 15.0) -> str:
    """长驻进程启动时统一环境：清嵌套标记 → 注入用户 settings 的 ANTHROPIC env → 规范代理。"""
    strip_nested_claude_env()
    for k, v in load_claude_settings_env().items():
        os.environ[k] = v
    return ensure_proxy_env(root, timeout)


def ensure_proxy_env(root: str | Path | None = None, timeout: float = 15.0) -> str:
    """调用 wsl_proxy_pick.sh（会确保中继已启动），把结果写入 os.environ。

    返回值：选中的代理 URL；无可用代理时为空串（此时代理变量被清空，走直连）。
    """
    repo = Path(root) if root else Path(__file__).resolve().parents[1]
    picker = repo / "scripts" / "wsl_proxy_pick.sh"
    picked = ""
    if picker.is_file():
        try:
            cp = subprocess.run(["bash", str(picker)], capture_output=True,
                                text=True, timeout=timeout)
            out = (cp.stdout or "").strip()
            picked = out.splitlines()[0].strip() if out else ""
        except Exception:  # noqa: BLE001
            picked = ""
    if picked.startswith("http"):
        for k in PROXY_KEYS:
            os.environ[k] = picked
    else:
        for k in PROXY_KEYS:
            os.environ.pop(k, None)
    # 本地/Tailscale 地址永远绕过代理
    no_proxy = os.environ.get("NO_PROXY", "")
    items = [x.strip() for x in no_proxy.split(",") if x.strip()]
    extra = list(NO_PROXY_ITEMS)
    changed = False
    for item in extra:
        if item not in items:
            items.append(item)
            changed = True
    if changed or not no_proxy:
        no_proxy = ",".join(items)
        os.environ["NO_PROXY"] = no_proxy
    os.environ["no_proxy"] = os.environ["NO_PROXY"]
    return picked


def normalize_env_dict(env: dict[str, str], picked: str) -> dict[str, str]:
    """把字典形式 env 的代理变量覆盖为 picked；picked 为空则清空。"""
    if picked.startswith("http"):
        for k in PROXY_KEYS:
            env[k] = picked
    else:
        for k in PROXY_KEYS:
            env.pop(k, None)
    return env
