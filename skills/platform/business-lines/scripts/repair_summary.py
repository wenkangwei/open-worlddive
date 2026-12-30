#!/usr/bin/env python3
"""系统自愈事件只读摘要（仅标准库，供工作台底座巡检报告引用）。

只读 `.agent/data/incidents/{pending,resolved}/*.json` 与 `.agent/data/logs/system-repair.log`：
输出白名单字段（id/fingerprint/title/status/service/severity/needs_human/时间）与日志事件计数；
不读 secrets、不改文件、不调用修复动作，缺目录/缺日志时如实降级为「无数据」。

用法：
  python3 scripts/repair_summary.py --workspace <repo> [--limit 5] [--json]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

INCIDENT_FIELDS = ("id", "fingerprint", "status", "title", "service", "severity",
                   "needs_human", "first_seen", "last_seen", "resolved_at", "resolution")
LOG_EVENT_FIELDS = ("ts", "event", "fingerprint", "action", "reason", "ok")


def _safe_incident(data: dict) -> dict:
    out = {}
    for key in INCIDENT_FIELDS:
        val = data.get(key)
        if isinstance(val, (str, int, float, bool)) or val is None:
            out[key] = val
        else:
            out[key] = str(val)[:160]
    return out


def _read_incident_dir(path: Path) -> tuple[list[dict], int]:
    if not path.is_dir():
        return [], 0
    items: list[dict] = []
    for f in sorted(path.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            items.append(_safe_incident(data))
    items.sort(key=lambda x: str(x.get("resolved_at") or x.get("last_seen") or x.get("first_seen") or ""),
               reverse=True)
    return items, len(items)


def collect_summary(root: Path, limit: int = 5) -> dict:
    base = root / ".agent" / "data"
    pending_all, pending_total = _read_incident_dir(base / "incidents" / "pending")
    resolved_all, resolved_total = _read_incident_dir(base / "incidents" / "resolved")
    log_path = base / "logs" / "system-repair.log"
    counts: Counter = Counter()
    recent_events: list[dict] = []
    total_events = 0
    last_ts = None
    if log_path.is_file():
        try:
            for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(row, dict):
                    continue
                total_events += 1
                event = str(row.get("event") or "unknown")
                counts[event] += 1
                safe = {k: row.get(k) for k in LOG_EVENT_FIELDS if k in row}
                safe["event"] = event
                recent_events.append(safe)
                last_ts = safe.get("ts") or last_ts
        except OSError:
            pass
    return {
        "pending": pending_all[:limit],
        "pending_total": pending_total,
        "resolved_total": resolved_total,
        "resolved_recent": resolved_all[:limit],
        "log": {
            "present": log_path.is_file(),
            "total_events": total_events,
            "event_counts": dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))),
            "last_event_ts": last_ts,
            "recent_events": recent_events[-limit:] if limit > 0 else [],
        },
    }


def format_markdown(summary: dict) -> list[str]:
    lines = ["## 运行态自愈事件摘要（只读）", ""]
    pending_total = summary.get("pending_total", 0)
    resolved_total = summary.get("resolved_total", 0)
    log = summary.get("log") or {}
    lines.append(f"- 待审批事件单：{pending_total} 条；已归档事件单：{resolved_total} 条"
                 f"（来源：`.agent/data/incidents/`，只读白名单字段）")
    if log.get("present"):
        items = "、".join(f"{k} {v}" for k, v in (log.get("event_counts") or {}).items())
        lines.append(f"- 自愈日志：共 {log.get('total_events', 0)} 条事件"
                     + (f"（{items}）" if items else "")
                     + (f"；最后事件时间 {log.get('last_event_ts')}" if log.get("last_event_ts") else ""))
        lines.append("- 说明：本摘要只读巡检，不触发修复、不改服务配置；待审批事件请走 `wb repair approve|reject|snooze` 或飞书审批。")
    else:
        lines.append("- 自愈日志：`system-repair.log` 不存在（降级：无日志数据，未做推断）")
    lines.append("")
    if summary.get("pending"):
        lines.append("**待审批事件**：")
        lines.append("")
        lines.append("| id | fingerprint | title | first_seen | needs_human |")
        lines.append("|---|---|---|---|---|")
        for inc in summary["pending"]:
            lines.append(f"| {inc.get('id')} | {inc.get('fingerprint')} | {inc.get('title')} | "
                         f"{inc.get('first_seen')} | {inc.get('needs_human')} |")
        lines.append("")
    else:
        lines.append("- 待审批事件：无")
        lines.append("")
    if summary.get("resolved_recent"):
        lines.append("**最近已归档/已恢复事件**：")
        lines.append("")
        lines.append("| id | fingerprint | status | title | resolved_at | resolution |")
        lines.append("|---|---|---|---|---|---|")
        for inc in summary["resolved_recent"]:
            lines.append(f"| {inc.get('id')} | {inc.get('fingerprint')} | {inc.get('status')} | "
                         f"{inc.get('title')} | {inc.get('resolved_at')} | {inc.get('resolution')} |")
        lines.append("")
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="系统自愈事件只读摘要（供工作台底座巡检报告引用）")
    ap.add_argument("--workspace", default=None)
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--json", action="store_true", help="输出 JSON 而非 Markdown")
    args = ap.parse_args(argv)
    root = Path(args.workspace).resolve() if args.workspace else Path(__file__).resolve().parents[4]
    summary = collect_summary(root, limit=max(0, args.limit))
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print("\n".join(format_markdown(summary)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
