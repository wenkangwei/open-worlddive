#!/usr/bin/env python3
"""Agent workspace data contract.

Commands:
  python3 scripts/agent_data.py init                 # create dirs + modes
  python3 scripts/agent_data.py path [--key data]    # print resolved path
  python3 scripts/agent_data.py check                # contract checks
  python3 scripts/agent_data.py stats                # sizes
  python3 scripts/agent_data.py backup [--out F]     # tar.gz data (no cache/secrets)
  python3 scripts/agent_data.py prune [--apply]      # legacy direct prune (dry-run default)
  # 建议用 scripts/artifact_lifecycle.py 做摘要→归档→删除的安全清理

Path priority:
  env (WB_DATA_DIR/WB_CACHE_DIR/...) > .agent/config.json > .agent/data defaults.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tarfile
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CONFIG = REPO / ".agent" / "config.json"

DEFAULTS = {
    "data": ".agent/data",
    "logs": ".agent/data/logs",
    "media": ".agent/data/media",
    "cache": ".agent/data/cache",
    "exports": ".agent/data/exports",
    "secrets": ".agent/secrets",
    "backups": ".agent/backups",
    "sessions": ".agent/sessions",
    "workspace": ".agent/workspace",
}
ENV = {
    "data": "WB_DATA_DIR",
    "logs": "WB_LOGS_DIR",
    "cache": "WB_CACHE_DIR",
    "exports": "WB_EXPORTS_DIR",
    "secrets": "WB_SECRETS_DIR",
    "backups": "WB_BACKUP_DIR",
    "sessions": "WB_SESSIONS_DIR",
    "workspace": "WB_WORKSPACE_DIR",
}
RETENTION_DEFAULTS = {
    "logs_days": 30,
    "cache_days": 7,
    "backups_days": 30,
    "exports_days": 180,
    "raw_days": 150,
}


def load_config() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def resolve(value: str | None, default: str) -> Path:
    path = Path(value or default)
    return path if path.is_absolute() else REPO / path


def path_for(key: str) -> Path:
    cfg = load_config()
    if key == "cache":
        value = cfg.get("cache_dir") or str(path_for("data") / "cache")
    elif key == "exports":
        value = cfg.get("exports_dir") or cfg.get("export_dir") or DEFAULTS["exports"]
    elif key == "secrets":
        value = cfg.get("secrets_dir") or DEFAULTS["secrets"]
    elif key == "backups":
        value = cfg.get("backup_dir") or DEFAULTS["backups"]
    else:
        value = cfg.get(f"{key}_dir") or DEFAULTS[key]
    env = os.environ.get(ENV.get(key, ""))
    return resolve(env or value, DEFAULTS[key])


def retention() -> dict:
    cfg = load_config().get("retention") or {}
    return {**RETENTION_DEFAULTS, **{k: v for k, v in cfg.items() if isinstance(v, int)}}


def _size(path: Path) -> tuple[int, int]:
    total = files = 0
    if not path.exists():
        return 0, 0
    for p in path.rglob("*"):
        if p.is_file():
            files += 1
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total, files


def _fmt_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def cmd_init(args) -> int:
    for key in ("data", "logs", "media", "cache", "exports", "secrets", "backups", "sessions", "workspace"):
        p = path_for(key)
        p.mkdir(parents=True, exist_ok=True)
        print(f"{key:9} {p}")
    os.chmod(path_for("secrets"), 0o700)
    return 0


def cmd_path(args) -> int:
    print(path_for(args.key))
    return 0


def cmd_check(args) -> int:
    problems, warnings = [], []
    for key in ("data", "logs", "media", "cache", "exports", "secrets", "backups"):
        p = path_for(key)
        if not p.exists():
            warnings.append(f"missing {key}: {p}")
    sec = path_for("secrets")
    if sec.exists() and (sec.stat().st_mode & 0o777) != 0o700:
        problems.append(f"secrets dir must be 0700: {sec}")
    token = sec / "agent_tokens.json"
    if token.exists() and (token.stat().st_mode & 0o777) != 0o600:
        problems.append(f"agent token must be 0600: {token}")
    for bad in path_for("data").rglob("agent_tokens*.json"):
        problems.append(f"secret in data dir: {bad}")
    try:
        out = subprocess.run(["git", "ls-files", ".agent/data"], cwd=REPO,
                             capture_output=True, text=True, timeout=10)
        if out.stdout.strip():
            problems.append("tracked files under .agent/data: " + out.stdout.strip().splitlines()[0])
    except (OSError, subprocess.TimeoutExpired):
        warnings.append("git check skipped")
    payload = {"ok": not problems, "problems": problems, "warnings": warnings,
               "paths": {k: str(path_for(k)) for k in ("data", "logs", "media", "cache", "exports", "secrets", "backups")}}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 1 if problems else 0


def cmd_stats(args) -> int:
    rows = []
    for key in ("skills", "runtime", "logs", "media", "cache", "exports"):
        p = path_for(key) if key in DEFAULTS else path_for("data") / key
        size, files = _size(p)
        rows.append({"key": key, "path": str(p), "bytes": size, "files": files})
    sec_size, sec_files = _size(path_for("secrets"))
    bak_size, bak_files = _size(path_for("backups"))
    rows += [{"key": "secrets", "path": str(path_for("secrets")), "bytes": sec_size, "files": sec_files},
             {"key": "backups", "path": str(path_for("backups")), "bytes": bak_size, "files": bak_files}]
    for r in rows:
        print(f"{r['key']:9} {_fmt_bytes(r['bytes']):>9}  {r['files']:>5} files  {r['path']}")
    return 0


def _backup_filter(tarinfo):
    parts = Path(tarinfo.name).parts
    if "cache" in parts or "secrets" in parts:
        return None
    return tarinfo


def cmd_backup(args) -> int:
    data = path_for("data")
    if not data.exists():
        print(f"data dir missing: {data}", file=sys.stderr)
        return 1
    out = Path(args.out).expanduser() if args.out else (
        path_for("backups") / f"agent-data-{datetime.now():%Y%m%d-%H%M%S}.tar.gz")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out, "w:gz") as tf:
        tf.add(CONFIG, arcname="config.json")
        tf.add(data, arcname="data", filter=_backup_filter)
    print(out)
    print(f"{_fmt_bytes(out.stat().st_size)}", file=sys.stderr)
    return 0


def _old_files(root: Path, days: int) -> list[Path]:
    if not root.exists():
        return []
    cutoff = time.time() - days * 86400
    return [p for p in root.rglob("*") if p.is_file() and p.stat().st_mtime < cutoff]


def cmd_prune(args) -> int:
    cfg = retention()
    data = path_for("data")
    targets: list[tuple[str, Path, int]] = [
        ("logs", path_for("logs"), cfg["logs_days"]),
        ("cache", path_for("cache"), cfg["cache_days"]),
        ("backups", path_for("backups"), cfg["backups_days"]),
    ]
    if args.include_exports:
        targets.append(("exports", path_for("exports"), cfg["exports_days"]))
    if args.include_raw:
        targets.append(("raw", data / "skills", cfg["raw_days"]))
    total = 0
    for name, root, days in targets:
        files = _old_files(root, days)
        # raw only applies to .../raw/ directories
        if name == "raw":
            files = [p for p in files if "raw" in p.parts]
        total += len(files)
        print(f"{name:8} older than {days}d: {len(files)} files")
        if args.apply:
            for p in files:
                try:
                    p.unlink()
                except OSError:
                    pass
    if not args.apply:
        print("dry-run; add --apply to delete", file=sys.stderr)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    for name, fn in (("init", cmd_init), ("check", cmd_check), ("stats", cmd_stats)):
        sp = sub.add_parser(name)
        sp.set_defaults(func=fn)
    sp = sub.add_parser("path")
    sp.add_argument("--key", choices=sorted(DEFAULTS), default="data")
    sp.set_defaults(func=cmd_path)
    sp = sub.add_parser("backup")
    sp.add_argument("--out")
    sp.set_defaults(func=cmd_backup)
    sp = sub.add_parser("prune")
    sp.add_argument("--apply", action="store_true")
    sp.add_argument("--include-exports", action="store_true")
    sp.add_argument("--include-raw", action="store_true")
    sp.set_defaults(func=cmd_prune)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
