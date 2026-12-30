#!/usr/bin/env python3
"""Shared helpers for pc-use: config/permissions + file-spool RPC to Windows agent."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
STATE_DIR = REPO / ".agent" / "pc_use"
CONFIG_PATH = STATE_DIR / "config.json"
SPOOL_CACHE = STATE_DIR / "spool_path.txt"
AGENT_SCRIPT = Path(__file__).resolve().parent / "pc_agent.ps1"

CATEGORIES = ("screen", "mouse", "keyboard", "window", "launch")
DEFAULT_CONFIG = {
    "enabled": False,
    "allow": {c: True for c in CATEGORIES},
}

# Windows-side temp path (unused once resolved via powershell).
_POWERSHELL_CANDIDATES = [
    "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe",
    "powershell.exe",
]


def powershell_exe() -> str | None:
    env = os.environ.get("PC_USE_POWERSHELL", "").strip()
    if env:
        return env
    for c in _POWERSHELL_CANDIDATES:
        if os.path.exists(c):
            return c
        w = shutil.which(c)
        if w:
            return w
    return None


def win_to_wsl(path: str) -> str | None:
    p = path.strip().strip('"').replace("\\", "/")
    if len(p) >= 2 and p[1] == ":" and p[0].isalpha():
        drive = p[0].lower()
        rest = p[2:].lstrip("/")
        return f"/mnt/{drive}/{rest}".rstrip("/")
    return None


def _resolve_spool() -> Path:
    env = os.environ.get("PC_USE_SPOOL", "").strip()
    if env:
        return Path(env)
    ps = powershell_exe()
    if ps:
        try:
            out = subprocess.run(
                [ps, "-NoProfile", "-Command", "[IO.Path]::GetTempPath()"],
                capture_output=True, text=True, timeout=8,
            )
            wsl = win_to_wsl(out.stdout.strip().splitlines()[-1]) if out.stdout.strip() else None
            if wsl:
                return Path(wsl) / "niji_pc_use"
        except (OSError, subprocess.SubprocessError, IndexError):
            pass
    for base in sorted(Path("/mnt/c/Users").glob("*/AppData/Local/Temp")):
        if base.is_dir():
            return base / "niji_pc_use"
    return STATE_DIR / "spool"


def spool_dir() -> Path:
    d = _resolve_spool()
    d.mkdir(parents=True, exist_ok=True)
    return d


def spool_dir_windows() -> str:
    d = spool_dir()
    parts = d.parts
    if len(parts) >= 4 and parts[1] == "mnt" and len(parts[2]) == 1:
        return parts[2].upper() + ":\\" + "\\".join(parts[3:])
    return str(d)


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            cfg["enabled"] = bool(raw.get("enabled", False))
            allow = raw.get("allow")
            if isinstance(allow, dict):
                for c in CATEGORIES:
                    if c in allow:
                        cfg["allow"][c] = bool(allow[c])
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def agent_heartbeat_age() -> float | None:
    p = spool_dir() / "heartbeat.txt"
    try:
        return max(0.0, time.time() - p.stat().st_mtime)
    except OSError:
        return None


def clear_stop() -> None:
    try:
        (spool_dir() / "stop.flag").unlink()
    except OSError:
        pass


def write_stop() -> None:
    (spool_dir() / "stop.flag").write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")


def request(action: str, args: dict | None = None, timeout: float = 20.0) -> dict:
    """Send one action to the Windows agent and wait for its JSON result."""
    d = spool_dir()
    rid = uuid.uuid4().hex[:12]
    req = {"id": rid, "action": action, "args": args or {}, "ts": time.time()}
    tmp = d / f"req_{rid}.json.tmp"
    dst = d / f"req_{rid}.json"
    tmp.write_text(json.dumps(req, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, dst)
    res_path = d / f"res_{rid}.json"
    deadline = time.time() + timeout
    try:
        while time.time() < deadline:
            if res_path.exists():
                time.sleep(0.02)
                data = json.loads(res_path.read_text(encoding="utf-8"))
                return data
            time.sleep(0.05)
        raise TimeoutError(
            "pc-use agent 没有响应（请确认已运行 pc_ctl.py start 并在 UAC 弹窗点了「是」）"
        )
    finally:
        for p in (dst, res_path):
            try:
                p.unlink()
            except OSError:
                pass


def abort_stale_requests(max_age: float = 60.0) -> None:
    d = spool_dir()
    now = time.time()
    for f in d.glob("req_*.json"):
        try:
            if now - f.stat().st_mtime > max_age:
                f.unlink()
        except OSError:
            pass
