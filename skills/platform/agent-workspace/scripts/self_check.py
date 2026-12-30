#!/usr/bin/env python3
"""Self check: init -> start -> append -> export, plus Claude transcript normalisation."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_ws import (append_turn, build_export, collect_records, ensure_agent,  # noqa: E402
                      normalize_claude, scrub_text, start_session)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / ".agent"
        ensure_agent(root, "niji", "persona", "test")
        session = start_session(root, "niji")
        append_turn(root, "niji", session, "user", "在吗")
        append_turn(root, "niji", session, "assistant", "在的！")
        records = collect_records(root, "niji")
        chatml = build_export(records, "chatml").strip()
        sharegpt = build_export(records, "sharegpt").strip()

        claude_dir = root / "claude-code" / "sid-1"
        claude_dir.mkdir(parents=True)
        transcript = claude_dir / "transcript.jsonl"
        transcript.write_text(
            '{"type":"user","message":{"role":"user","content":[{"type":"text","text":"你好"}]}}\n'
            '{"type":"user","message":{"role":"user","content":[{"type":"text","text":"<command-name>/clear</command-name>"}]}}\n'
            '{"type":"assistant","message":{"role":"assistant","content":[{"type":"text","text":"嗨"}]}}\n'
            '{"type":"assistant","message":{"role":"assistant","content":[{"type":"tool_use","name":"x"}]}}\n',
            encoding="utf-8")
        normalized = normalize_claude(root, "sid-1")
        claude_records = collect_records(root, "claude-code")

        checks = {
            "turns": len(records) == 2,
            "chatml": len(json.loads(chatml)["messages"]) == 2,
            "sharegpt": len(json.loads(sharegpt)["conversations"]) == 2,
            "normalize": normalized and normalized[0]["turns"] == 2,
            "claude_export": len(claude_records) == 2,
            "scrub": "REDACTED" in scrub_text("token sk-abcdefghijklmnop1234"),
        }
        passed = all(checks.values())
        print(json.dumps({"passed": passed, "checks": checks, "session": session},
                         ensure_ascii=False))
        return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
