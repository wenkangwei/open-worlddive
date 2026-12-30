#!/usr/bin/env python3
"""Stop-hook exporter: copy the Claude Code transcript into ./.agent/.

Reads the hook payload from stdin (session_id / transcript_path / cwd),
copies the transcript to <project>/.agent/claude-code/<session-id>/transcript.jsonl
and writes meta.json. Idempotent; safe to run on clear/resume/compact.

Pure standard library. Exits 0 even when there is nothing to export.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path


def project_root(payload: dict) -> Path:
    """Always anchor to the project root, never a transient cwd inside a subdir."""
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env and (Path(env) / ".git").exists():
        return Path(env)
    start = Path(payload.get("cwd") or os.getcwd())
    for candidate in [start, *start.parents]:
        if (candidate / ".git").exists():
            return candidate
    return start


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        payload = {}

    transcript = payload.get("transcript_path") or ""
    session_id = payload.get("session_id") or ""
    cwd = project_root(payload)
    if not transcript or not session_id:
        return 0

    source = Path(transcript)
    if not source.is_file():
        return 0

    target_dir = Path(cwd) / ".agent" / "claude-code" / session_id
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / "transcript.jsonl"
        shutil.copyfile(source, target)
        meta = {
            "session_id": session_id,
            "source": str(source),
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "size_bytes": target.stat().st_size,
            "cwd": str(cwd),
        }
        (target_dir / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        # Never block the session on export failures.
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
