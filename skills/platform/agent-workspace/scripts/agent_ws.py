#!/usr/bin/env python3
"""Project-local agent workspace CLI (./.agent).

Records role/business agent turns, normalises Claude Code transcripts, and
exports training/migration data. Pure standard library.

Layout:
  .agent/registry.json
  .agent/claude-code/<session>/{transcript.jsonl,meta.json,turns.jsonl}
  .agent/<agent>/sessions/<session>.jsonl
  .agent/<agent>/state.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_ROOT = REPO_ROOT / ".agent"
ROLES = ["user", "assistant", "system", "tool"]
EXPORT_FORMATS = ["jsonl", "chatml", "sharegpt"]

# Harness wrappers that should not leak into training data.
_HARNESS_TAGS = [
    r"<system-reminder>.*?</system-reminder>",
    r"<local-command-caveat>.*?</local-command-caveat>",
    r"<local-command-stdout>.*?</local-command-stdout>",
    r"<command-name>.*?</command-name>",
    r"<command-message>.*?</command-message>",
    r"<command-args>.*?</command-args>",
]

# Common secret shapes; export scrubs them by default.
_SCRUB_PATTERNS = [
    (r"a2aw_[A-Za-z0-9_-]{8,}", "[REDACTED_TOKEN]"),
    (r"sk-[A-Za-z0-9_-]{16,}", "[REDACTED_KEY]"),
    (r"(?i)\bBearer\s+[A-Za-z0-9._-]{16,}", "Bearer [REDACTED]"),
    (r"(?i)\b(api[_-]?key|token|secret|password)\b\s*[:=]\s*[\"']?[^\s\"']{8,}",
     r"\1: [REDACTED]"),
]


def clean_text(text: str) -> str:
    for pattern in _HARNESS_TAGS:
        text = re.sub(pattern, "", text, flags=re.S | re.I)
    return text.strip()


def scrub_text(text: str) -> str:
    for pattern, replacement in _SCRUB_PATTERNS:
        text = re.sub(pattern, replacement, text)
    return text


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def ws_root() -> Path:
    return Path(os.environ.get("AGENT_WS_DIR") or DEFAULT_ROOT)


def load_registry(root: Path) -> dict:
    path = root / "registry.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"version": 1, "updated": now_iso()[:10], "agents": []}


def save_registry(root: Path, registry: dict) -> None:
    root.mkdir(parents=True, exist_ok=True)
    registry["updated"] = now_iso()[:10]
    (root / "registry.json").write_text(
        json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def ensure_agent(root: Path, agent_id: str, kind: str = "custom", desc: str = "") -> dict:
    registry = load_registry(root)
    for agent in registry["agents"]:
        if agent["id"] == agent_id:
            return agent
    agent = {"id": agent_id, "kind": kind, "desc": desc, "enabled": True}
    registry["agents"].append(agent)
    save_registry(root, registry)
    return agent


def session_path(root: Path, agent_id: str, session: str) -> Path:
    return root / agent_id / "sessions" / f"{session}.jsonl"


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def append_turn(root: Path, agent_id: str, session: str, role: str,
                content: str, meta: dict | None = None) -> dict:
    if role not in ROLES:
        raise ValueError(f"invalid role: {role} (available: {', '.join(ROLES)})")
    ensure_agent(root, agent_id)
    path = session_path(root, agent_id, session)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"ts": now_iso(), "agent": agent_id, "session": session,
              "role": role, "content": content, "meta": meta or {}}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def start_session(root: Path, agent_id: str) -> str:
    ensure_agent(root, agent_id)
    session = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
    path = session_path(root, agent_id, session)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return session


def parse_claude_transcript(path: Path, session: str) -> list[dict]:
    records = []
    for entry in read_jsonl(path):
        kind = entry.get("type")
        if kind not in ("user", "assistant"):
            continue
        message = entry.get("message") or {}
        role = message.get("role") or kind
        content = message.get("content")
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            parts = []
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    parts.append(block.get("text", ""))
                elif isinstance(block, str):
                    parts.append(block)
            text = "\n".join(part for part in parts if part and part.strip())
        else:
            text = ""
        text = clean_text(text)
        if text:
            records.append({"ts": entry.get("timestamp", ""), "agent": "claude-code",
                            "session": session, "role": role,
                            "content": text, "meta": {}})
    return records


def normalize_claude(root: Path, session: str | None = None) -> list[dict]:
    base = root / "claude-code"
    results = []
    if not base.is_dir():
        return results
    for session_dir in sorted(base.iterdir()):
        if not session_dir.is_dir():
            continue
        if session and session_dir.name != session:
            continue
        transcript = session_dir / "transcript.jsonl"
        if not transcript.exists():
            continue
        records = parse_claude_transcript(transcript, session_dir.name)
        turns = session_dir / "turns.jsonl"
        with turns.open("w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        results.append({"session": session_dir.name, "turns": len(records)})
    return results


def collect_records(root: Path, agent_id: str, session: str | None = None,
                    include_tool: bool = False) -> list[dict]:
    records = []
    if agent_id == "claude-code":
        base = root / "claude-code"
        if base.is_dir():
            for session_dir in sorted(base.iterdir()):
                if not session_dir.is_dir() or (session and session_dir.name != session):
                    continue
                turns = session_dir / "turns.jsonl"
                if turns.exists():
                    records.extend(read_jsonl(turns))
                else:
                    transcript = session_dir / "transcript.jsonl"
                    if transcript.exists():
                        records.extend(parse_claude_transcript(transcript, session_dir.name))
    else:
        sessions_dir = root / agent_id / "sessions"
        if sessions_dir.is_dir():
            for path in sorted(sessions_dir.glob("*.jsonl")):
                if session and path.stem != session:
                    continue
                records.extend(read_jsonl(path))
    if not include_tool:
        records = [record for record in records if record.get("role") != "tool"]
    return records


def group_sessions(records: list[dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for record in records:
        grouped.setdefault(record.get("session", "unknown"), []).append(record)
    for rows in grouped.values():
        rows.sort(key=lambda row: row.get("ts", ""))
    return grouped


def build_export(records: list[dict], fmt: str) -> str:
    lines = []
    if fmt == "jsonl":
        for record in records:
            lines.append(json.dumps(record, ensure_ascii=False))
        return "\n".join(lines) + ("\n" if lines else "")
    for session, rows in group_sessions(records).items():
        if fmt == "chatml":
            messages = []
            for row in rows:
                role = "system" if row.get("role") == "tool" else row.get("role", "user")
                messages.append({"role": role, "content": row.get("content", "")})
            lines.append(json.dumps({"messages": messages}, ensure_ascii=False))
        else:  # sharegpt
            mapping = {"user": "human", "assistant": "gpt", "system": "system", "tool": "system"}
            conversations = [{"from": mapping.get(row.get("role"), "human"),
                              "value": row.get("content", "")} for row in rows]
            lines.append(json.dumps({"conversations": conversations,
                                     "session": session}, ensure_ascii=False))
    return "\n".join(lines) + ("\n" if lines else "")


def cmd_init(root: Path, args) -> int:
    agent = ensure_agent(root, args.id, args.kind, args.desc)
    (root / args.id / "sessions").mkdir(parents=True, exist_ok=True)
    print(json.dumps(agent, ensure_ascii=False))
    return 0


def cmd_start(root: Path, args) -> int:
    print(start_session(root, args.agent))
    return 0


def cmd_append(root: Path, args) -> int:
    content = sys.stdin.read() if args.stdin else args.content
    if not content.strip():
        print("error: empty content", file=sys.stderr)
        return 2
    meta = {}
    for pair in args.meta or []:
        if "=" in pair:
            key, value = pair.split("=", 1)
            meta[key] = value
    record = append_turn(root, args.agent, args.session, args.role, content, meta)
    print(json.dumps(record, ensure_ascii=False))
    return 0


def cmd_list(root: Path, args) -> int:
    registry = load_registry(root)
    print("| agent | kind | sessions | turns | last |")
    print("|---|---|---|---|---|")
    for agent in registry["agents"]:
        agent_id = agent["id"]
        if args.agent and agent_id != args.agent:
            continue
        sessions, turns, last = 0, 0, ""
        if agent_id == "claude-code":
            base = root / "claude-code"
            if base.is_dir():
                for session_dir in base.iterdir():
                    if not session_dir.is_dir():
                        continue
                    sessions += 1
                    turns_file = session_dir / "turns.jsonl"
                    if turns_file.exists():
                        turns += len(read_jsonl(turns_file))
                    transcript = session_dir / "transcript.jsonl"
                    if transcript.exists():
                        stamp = datetime.fromtimestamp(transcript.stat().st_mtime).isoformat(timespec="seconds")
                        last = max(last, stamp)
        else:
            sessions_dir = root / agent_id / "sessions"
            if sessions_dir.is_dir():
                for path in sessions_dir.glob("*.jsonl"):
                    sessions += 1
                    rows = read_jsonl(path)
                    turns += len(rows)
                    if rows:
                        last = max(last, rows[-1].get("ts", ""))
        print(f"| {agent_id} | {agent.get('kind', '')} | {sessions} | {turns} | {last or '—'} |")
    return 0


def cmd_digest(root: Path, args) -> int:
    records = collect_records(root, args.agent, include_tool=True)
    grouped = group_sessions(records)
    chars = sum(len(record.get("content", "")) for record in records)
    stamps = [record.get("ts", "") for record in records if record.get("ts")]
    result = {"agent": args.agent, "sessions": len(grouped), "turns": len(records),
              "chars": chars, "first": min(stamps) if stamps else "",
              "last": max(stamps) if stamps else "",
              "per_session": {key: len(value) for key, value in grouped.items()}}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_normalize(root: Path, args) -> int:
    results = normalize_claude(root, args.session)
    print(json.dumps({"sessions": results, "total": sum(item["turns"] for item in results)},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_export(root: Path, args) -> int:
    records = collect_records(root, args.agent, args.session, include_tool=args.include_tool)
    if not records:
        print("error: no records to export", file=sys.stderr)
        return 2
    if not args.no_scrub:
        for record in records:
            record["content"] = scrub_text(record.get("content", ""))
    output = build_export(records, args.format)
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(output, encoding="utf-8")
        print(str(path))
    else:
        sys.stdout.write(output)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default="", help="override workspace root (default ./.agent)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="register an agent")
    p_init.add_argument("--id", required=True)
    p_init.add_argument("--kind", default="custom")
    p_init.add_argument("--desc", default="")
    p_init.set_defaults(func=cmd_init)

    p_start = sub.add_parser("start", help="start a session, print its id")
    p_start.add_argument("--agent", required=True)
    p_start.set_defaults(func=cmd_start)

    p_append = sub.add_parser("append", help="append one turn")
    p_append.add_argument("--agent", required=True)
    p_append.add_argument("--session", required=True)
    p_append.add_argument("--role", required=True, choices=ROLES)
    p_append.add_argument("--content", default="")
    p_append.add_argument("--stdin", action="store_true")
    p_append.add_argument("--meta", action="append", default=[])
    p_append.set_defaults(func=cmd_append)

    p_list = sub.add_parser("list", help="list agents and sessions")
    p_list.add_argument("--agent", default="")
    p_list.set_defaults(func=cmd_list)

    p_digest = sub.add_parser("digest", help="session/turn/char stats")
    p_digest.add_argument("--agent", required=True)
    p_digest.set_defaults(func=cmd_digest)

    p_norm = sub.add_parser("normalize-claude", help="transcripts -> turns.jsonl")
    p_norm.add_argument("--session", default="")
    p_norm.set_defaults(func=cmd_normalize)

    p_export = sub.add_parser("export", help="export training data")
    p_export.add_argument("--agent", required=True)
    p_export.add_argument("--session", default="")
    p_export.add_argument("--format", required=True, choices=EXPORT_FORMATS)
    p_export.add_argument("--out", default="")
    p_export.add_argument("--include-tool", action="store_true")
    p_export.add_argument("--no-scrub", action="store_true", help="disable secret redaction")
    p_export.set_defaults(func=cmd_export)

    return parser


def main() -> int:
    args = build_parser().parse_args()
    root = Path(args.root) if args.root else ws_root()
    try:
        return args.func(root, args)
    except (KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
