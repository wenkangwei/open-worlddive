"""Workspace paths: .agent/config.json + WB_DATA_DIR override."""

from __future__ import annotations

import json
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def load_config(root: Path | None = None) -> dict:
    root = root or REPO
    try:
        return json.loads((root / ".agent" / "config.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _resolve(root: Path, value: str | None) -> Path:
    if not value:
        return root / ".agent" / "data"
    path = Path(value)
    return path if path.is_absolute() else root / path


def data_dir(root: Path | None = None) -> Path:
    root = root or REPO
    env = os.environ.get("WB_DATA_DIR")
    if env:
        return _resolve(root, env)
    return _resolve(root, load_config(root).get("data_dir"))


def logs_dir(root: Path | None = None) -> Path:
    root = root or REPO
    env = os.environ.get("WB_LOGS_DIR")
    if env:
        return _resolve(root, env)
    return _resolve(root, load_config(root).get("logs_dir")) if load_config(root).get("logs_dir") else data_dir(root) / "logs"


def sessions_dir(root: Path | None = None) -> Path:
    root = root or REPO
    env = os.environ.get("WB_SESSIONS_DIR")
    if env:
        return _resolve(root, env)
    return _resolve(root, load_config(root).get("sessions_dir"))


def cache_dir(root: Path | None = None) -> Path:
    root = root or REPO
    return _resolve(root, os.environ.get("WB_CACHE_DIR") or load_config(root).get("cache_dir") or str(data_dir(root) / "cache"))


def exports_dir(root: Path | None = None) -> Path:
    root = root or REPO
    cfg = load_config(root)
    return _resolve(root, os.environ.get("WB_EXPORTS_DIR") or cfg.get("exports_dir") or cfg.get("export_dir"))


def secrets_dir(root: Path | None = None) -> Path:
    root = root or REPO
    return _resolve(root, os.environ.get("WB_SECRETS_DIR") or load_config(root).get("secrets_dir"))


def backup_dir(root: Path | None = None) -> Path:
    root = root or REPO
    return _resolve(root, os.environ.get("WB_BACKUP_DIR") or load_config(root).get("backup_dir"))
