#!/usr/bin/env python3
"""读取 .agent/data/logs/latency.jsonl，按 turn 汇总手机对话耗时链路。

用法：
  python3 apps/companion/backend/latency_report.py            # 最近 10 个 turn 表格
  python3 apps/companion/backend/latency_report.py --last 20
  python3 apps/companion/backend/latency_report.py --json     # 机器可读
  python3 apps/companion/backend/latency_report.py --file /path/to/latency.jsonl
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DEFAULT_LOG = REPO / ".agent" / "data" / "logs" / "latency.jsonl"


def load(path: Path) -> list[dict]:
    rows: list[dict] = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                rows.append(rec)
    except OSError:
        pass
    return rows


def _cache_hit_rate(usage) -> float | None:
    if not isinstance(usage, dict):
        return None
    inp = float(usage.get("input_tokens") or 0)
    cr = float(usage.get("cache_read_input_tokens") or 0)
    cw = float(usage.get("cache_creation_input_tokens") or 0)
    total = inp + cr + cw
    return round(cr / total, 3) if total > 0 else None


def summarize(rows: list[dict]) -> list[dict]:
    turns: dict[str, dict] = {}
    order: list[str] = []
    for rec in rows:
        kind = str(rec.get("kind") or "")
        tid = str(rec.get("turn") or rec.get("turn_id") or "").strip()
        if not tid:
            continue
        if tid not in turns:
            turns[tid] = {"turn": tid, "first_ts": rec.get("ts", ""), "tts": []}
            order.append(tid)
        t = turns[tid]
        if kind == "chat_turn":
            t["chat"] = rec
        elif kind == "phone_timing":
            t["phone"] = rec
        elif kind == "tts":
            t["tts"].append(rec)
    out: list[dict] = []
    for tid in order:
        t = turns[tid]
        chat = t.get("chat") or {}
        phone = t.get("phone") or {}
        tts = t.get("tts") or []
        tts_ok = [x for x in tts if x.get("ok")]
        out.append({
            "turn": tid,
            "ts": t.get("first_ts", ""),
            "backend": chat.get("backend", ""),
            "mode": chat.get("mode", ""),
            "spawn_ms": chat.get("spawn_ms"),
            "context_reset": chat.get("context_reset"),
            "context_reset_reason": chat.get("context_reset_reason") or "",
            "handoff_chars": chat.get("handoff_chars"),
            "usage": chat.get("usage") or {},
            "cache_hit_rate": _cache_hit_rate(chat.get("usage")),
            "total_cost_usd": chat.get("total_cost_usd"),
            "context_resets": chat.get("context_resets"),
            "first_event_ms": chat.get("first_event_ms"),
            "chat_first_delta_ms": chat.get("first_delta_ms"),
            "llm_done_ms": chat.get("done_ms"),
            "chars": chat.get("chars"),
            "tool_calls": chat.get("tool_calls"),
            "phone_first_delta_ms": phone.get("first_delta_ms"),
            "phone_done_ms": phone.get("done_ms"),
            "phone_first_tts_chunk_ms": phone.get("first_tts_chunk_ms"),
            "phone_first_audio_ms": phone.get("first_audio_ms"),
            "phone_audio_done_ms": phone.get("audio_done_ms"),
            "chunks": phone.get("chunks", len(tts)),
            "audio_completed": phone.get("audio_completed"),
            "tts_calls": len(tts),
            "tts_total_ms": round(sum(float(x.get("total_ms") or 0) for x in tts_ok), 1) if tts_ok else None,
            "tts_max_ms": round(max(float(x.get("total_ms") or 0) for x in tts_ok), 1) if tts_ok else None,
            "tts_engines": sorted({str(x.get("engine") or "?") for x in tts_ok}),
            "error": chat.get("error") or "",
        })
    return out


def _fmt(v) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.0f}"
    return str(v)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=str(DEFAULT_LOG))
    ap.add_argument("--last", type=int, default=10)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    rows = summarize(load(Path(args.file)))
    if args.last > 0:
        rows = rows[-args.last:]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("(no latency records)")
        return 0
    print("turn      ts                   first_delta  done   spawn  tts_first  audio_first  audio_done  chunks  tts_ms  audio  cache")
    for r in rows:
        print(
            f"{r['turn'][:8]:8}  {str(r['ts'])[-8:]:8}  "
            f"{_fmt(r['phone_first_delta_ms'] if r['phone_first_delta_ms'] is not None else r['chat_first_delta_ms']):>11}  "
            f"{_fmt(r['phone_done_ms'] if r['phone_done_ms'] is not None else r['llm_done_ms']):>5}  "
            f"{_fmt(r['spawn_ms']):>5}  "
            f"{_fmt(r['phone_first_tts_chunk_ms']):>9}  "
            f"{_fmt(r['phone_first_audio_ms']):>11}  "
            f"{_fmt(r['phone_audio_done_ms']):>10}  "
            f"{_fmt(r['chunks']):>6}  "
            f"{_fmt(r['tts_total_ms']):>6}  "
            f"{_fmt(r['audio_completed']):>5}  "
            f"{_fmt(r['cache_hit_rate']):>5}"
            + (f"  err={r['error'][:40]}" if r["error"] else "")
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
