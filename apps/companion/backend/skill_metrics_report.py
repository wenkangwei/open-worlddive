#!/usr/bin/env python3
"""读取 .agent/data/logs/skill_metrics.jsonl，按 skill / subskill 汇总调用通过率与重试。

用法：
  python3 apps/companion/backend/skill_metrics_report.py
  python3 apps/companion/backend/skill_metrics_report.py --last 50 --subskill wechat-chat
  python3 apps/companion/backend/skill_metrics_report.py --json
  python3 apps/companion/backend/skill_metrics_report.py --csv
  python3 apps/companion/backend/skill_metrics_report.py --file /path/to/skill_metrics.jsonl
"""
from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DEFAULT_LOG = REPO / ".agent" / "data" / "logs" / "skill_metrics.jsonl"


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


def _pct(part: float, total: float) -> float | None:
    return round(part / total, 4) if total > 0 else None


def _p95(vals: list[float]) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round(0.95 * (len(s) - 1)))))
    return s[idx]


def summarize(rows: list[dict]) -> dict:
    runs = [r for r in rows if r.get("kind") == "skill_run"]
    tools = [r for r in rows if r.get("kind") == "skill_tool"]
    groups: dict[tuple[str, str], dict] = {}
    for r in runs:
        key = (str(r.get("skill") or "other"), str(r.get("subskill") or "generic"))
        g = groups.setdefault(key, {
            "skill": key[0], "subskill": key[1], "calls": 0, "done": 0, "failed": 0,
            "cancelled": 0, "incomplete": 0, "clean": 0,
            "tool_calls": 0, "tool_errors": 0, "retries": 0, "repeat_calls": 0,
            "durations": [], "sources": {}, "last_ts": "",
        })
        g["calls"] += 1
        status = str(r.get("status") or "")
        if status == "done":
            g["done"] += 1
        elif status in ("error", "failed"):
            g["failed"] += 1
        elif status == "cancelled":
            g["cancelled"] += 1
        else:
            g["incomplete"] += 1
        te = int(r.get("tool_errors") or 0)
        rt = int(r.get("retries") or 0)
        if status == "done" and te == 0 and rt == 0:
            g["clean"] += 1
        g["tool_calls"] += int(r.get("tool_calls") or 0)
        g["tool_errors"] += te
        g["retries"] += rt
        g["repeat_calls"] += int(r.get("repeat_calls") or 0)
        if isinstance(r.get("duration_ms"), (int, float)):
            g["durations"].append(float(r["duration_ms"]))
        src = str(r.get("source") or "?")
        g["sources"][src] = g["sources"].get(src, 0) + 1
        ts = str(r.get("ts") or "")
        if ts > g["last_ts"]:
            g["last_ts"] = ts
    out_groups = []
    for g in groups.values():
        calls = g["calls"]
        durs = g.pop("durations")
        g["pass_rate"] = _pct(g["done"], calls)
        g["clean_rate"] = _pct(g["clean"], calls)
        g["tool_error_rate"] = _pct(g["tool_errors"], g["tool_calls"])
        g["retry_per_turn"] = round(g["retries"] / calls, 2) if calls else None
        g["avg_tool_calls"] = round(g["tool_calls"] / calls, 2) if calls else None
        g["avg_ms"] = round(sum(durs) / len(durs), 0) if durs else None
        g["p95_ms"] = _p95(durs)
        out_groups.append(g)
    out_groups.sort(key=lambda x: (-x["calls"], x["skill"], x["subskill"]))

    tool_groups: dict[tuple[str, str], dict] = {}
    for r in tools:
        key = (str(r.get("tool") or "?"), str(r.get("tool_action") or ""))
        t = tool_groups.setdefault(key, {
            "tool": key[0], "tool_action": key[1], "calls": 0, "errors": 0,
            "no_result": 0, "retries": 0, "durations": [],
        })
        t["calls"] += 1
        if r.get("ok") is False or r.get("is_error"):
            t["errors"] += 1
        elif r.get("ok") is None:
            t["no_result"] += 1
        if int(r.get("retry_index") or 0) > 0:
            t["retries"] += 1
        if isinstance(r.get("duration_ms"), (int, float)):
            t["durations"].append(float(r["duration_ms"]))
    out_tools = []
    for t in tool_groups.values():
        durs = t.pop("durations")
        t["error_rate"] = _pct(t["errors"], t["calls"])
        t["retry_rate"] = _pct(t["retries"], t["calls"])
        t["avg_ms"] = round(sum(durs) / len(durs), 0) if durs else None
        out_tools.append(t)
    out_tools.sort(key=lambda x: (-x["calls"], x["tool"], x["tool_action"]))
    return {"runs": out_groups, "tools": out_tools,
            "totals": {"run_events": len(runs), "tool_events": len(tools)}}


def _fmt(v, pct=False) -> str:
    if v is None:
        return "-"
    if pct:
        return f"{v * 100:.0f}%"
    if isinstance(v, float):
        return f"{v:.0f}" if abs(v) >= 100 else f"{v:.1f}"
    return str(v)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=str(DEFAULT_LOG))
    ap.add_argument("--last", type=int, default=0, help="只统计最近 N 条 skill_run（0=全部）")
    ap.add_argument("--subskill", default="", help="按 subskill 过滤")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--csv", action="store_true")
    args = ap.parse_args()
    rows = load(Path(args.file))
    if args.subskill:
        sub = args.subskill.strip().lower()
        rows = [r for r in rows if str(r.get("subskill") or "").lower() == sub]
    if args.last > 0:
        runs = [r for r in rows if r.get("kind") == "skill_run"][-args.last:]
        keep_ids = {id(r) for r in runs}
        tools = [r for r in rows if r.get("kind") == "skill_tool" and id(r) in keep_ids]
        # tools 与 runs 不同对象；--last 时仅限制 runs，tools 仍按全部
        rows = runs + [r for r in rows if r.get("kind") == "skill_tool"]
    summary = summarize(rows)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    if args.csv:
        buf = io.StringIO()
        cols = ["skill", "subskill", "calls", "pass_rate", "clean_rate", "tool_error_rate",
                "retry_per_turn", "avg_tool_calls", "avg_ms", "p95_ms", "last_ts"]
        w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in summary["runs"]:
            w.writerow(r)
        print(buf.getvalue().strip())
        return 0
    if not summary["runs"]:
        print("(no skill_metrics records)")
        return 0
    print("skill/subskill          calls  pass%  clean%  tool_err%  retry/turn  tools/turn  avg_ms  p95_ms  last")
    for r in summary["runs"]:
        name = f"{r['skill']}/{r['subskill']}"
        print(
            f"{name[:23]:23}  {r['calls']:>5}  "
            f"{_fmt(r['pass_rate'], True):>5}  {_fmt(r['clean_rate'], True):>6}  "
            f"{_fmt(r['tool_error_rate'], True):>8}  "
            f"{_fmt(r['retry_per_turn']):>10}  {_fmt(r['avg_tool_calls']):>10}  "
            f"{_fmt(r['avg_ms']):>6}  {_fmt(r['p95_ms']):>6}  {str(r.get('last_ts') or '')[5:16]}"
        )
    if summary["tools"]:
        print("\ntool                              action        calls  err%  retry%  avg_ms")
        for t in summary["tools"][:20]:
            print(
                f"{t['tool'][:33]:33}  {t['tool_action'][:12]:12}  {t['calls']:>5}  "
                f"{_fmt(t['error_rate'], True):>4}  {_fmt(t['retry_rate'], True):>6}  "
                f"{_fmt(t['avg_ms']):>6}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
