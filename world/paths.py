"""World-side data paths: .agent/config.json + WB_DATA_DIR override."""

from __future__ import annotations

import json
import os
from pathlib import Path


def data_dir(root: Path) -> Path:
    env = os.environ.get("WB_DATA_DIR")
    if env:
        path = Path(env)
        return path if path.is_absolute() else root / path
    try:
        cfg = json.loads((root / ".agent" / "config.json").read_text(encoding="utf-8"))
        value = cfg.get("data_dir")
        if value:
            path = Path(value)
            return path if path.is_absolute() else root / path
    except (OSError, json.JSONDecodeError):
        pass
    return root / ".agent" / "data"


def secrets_dir(root: Path) -> Path:
    env = os.environ.get("WB_SECRETS_DIR")
    if env:
        path = Path(env)
        return path if path.is_absolute() else root / path
    try:
        cfg = json.loads((root / ".agent" / "config.json").read_text(encoding="utf-8"))
        value = cfg.get("secrets_dir")
        if value:
            path = Path(value)
            return path if path.is_absolute() else root / path
    except (OSError, json.JSONDecodeError):
        pass
    return root / ".agent" / "secrets"
