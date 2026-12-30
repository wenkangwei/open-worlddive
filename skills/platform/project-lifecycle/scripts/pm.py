#!/usr/bin/env python3
"""Lightweight PMO CLI for the workbench portfolio.

Registry: JSON file (default <repo>/knowledge/pm/projects.json).
Pure standard library.

Lifecycle: initiation -> planning -> execution -> monitoring -> closure -> closed
           (on_hold can be used at any time)
Gates: G0 charter / G1 plan / G2 stage review / G3 acceptance / G4 closure
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_REGISTRY = REPO_ROOT / "knowledge" / "pm" / "projects.json"

STAGES = ["initiation", "planning", "execution", "monitoring", "closure", "closed", "on_hold"]
STAGE_LABELS = {
    "initiation": "立项", "planning": "计划", "execution": "执行",
    "monitoring": "监控/运营", "closure": "收尾", "closed": "已关闭", "on_hold": "挂起",
}
GATES = ["G0", "G1", "G2", "G3", "G4"]
GATE_NAMES = {"G0": "立宪", "G1": "计划", "G2": "阶段评审", "G3": "验收", "G4": "收尾"}
REQUIRED_GATES = {
    "planning": ["G0"],
    "execution": ["G0", "G1"],
    "monitoring": ["G2"],
    "closure": ["G3"],
    "closed": ["G4"],
}
GATE_STATUSES = ["passed", "open", "failed", "waived"]
TYPES = ["program", "project", "operation"]
RISK_LEVELS = ["high", "medium", "low"]


def today() -> str:
    return date.today().isoformat()


def load_registry(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"registry not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def save_registry(path: Path, registry: dict) -> None:
    registry["updated"] = today()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def find_project(registry: dict, project_id: str) -> dict:
    for project in registry.get("projects", []):
        if project.get("id") == project_id:
            return project
    raise KeyError(f"project not found: {project_id}")


def validate_registry(registry: dict) -> list[str]:
    errors = []
    seen = set()
    for project in registry.get("projects", []):
        pid = project.get("id")
        if not pid:
            errors.append("project without id")
            continue
        if pid in seen:
            errors.append(f"duplicate id: {pid}")
        seen.add(pid)
        if project.get("stage") not in STAGES:
            errors.append(f"{pid}: invalid stage {project.get('stage')}")
        if project.get("type") not in TYPES:
            errors.append(f"{pid}: invalid type {project.get('type')}")
        gates = project.get("gates") or {}
        for gate, meta in gates.items():
            if gate not in GATES:
                errors.append(f"{pid}: unknown gate {gate}")
            elif meta.get("status") not in GATE_STATUSES:
                errors.append(f"{pid}: gate {gate} invalid status {meta.get('status')}")
        for risk in project.get("risks", []):
            if risk.get("level") not in RISK_LEVELS:
                errors.append(f"{pid}: risk {risk.get('id')} invalid level {risk.get('level')}")
    return errors


def _days_since(iso_date: str) -> int:
    try:
        return (date.today() - date.fromisoformat(iso_date)).days
    except (ValueError, TypeError):
        return 10 ** 6


def project_warnings(project: dict, policy: dict) -> list[str]:
    warnings = []
    pid = project["id"]
    stage = project.get("stage")
    if stage in policy.get("active_stages", []) and project.get("updated"):
        stale = _days_since(project["updated"])
        if stale > policy.get("stale_days", 7):
            warnings.append(f"{pid}: 停滞 {stale} 天未更新（阈值 {policy.get('stale_days', 7)} 天）")
    for milestone in project.get("milestones", []):
        if milestone.get("status") == "open" and milestone.get("due"):
            if milestone["due"] < today():
                warnings.append(f"{pid}: 里程碑 {milestone.get('id')}「{milestone.get('name')}」已逾期")
    if stage in ("execution", "closure") and not project.get("evidence"):
        warnings.append(f"{pid}: 处于{STAGE_LABELS.get(stage, stage)}但未登记证据")
    required = REQUIRED_GATES.get(stage, [])
    for gate in required:
        meta = (project.get("gates") or {}).get(gate, {})
        if meta.get("status") != "passed" and meta.get("status") != "waived":
            warnings.append(f"{pid}: 当前阶段要求 {gate} {GATE_NAMES[gate]} 已通过，实际 {meta.get('status', '缺失')}")
    for risk in project.get("risks", []):
        if risk.get("status") != "closed" and risk.get("level") == "high":
            warnings.append(f"{pid}: 高风险未关闭 {risk.get('id')}「{risk.get('desc')}」")
    if project.get("blocked_by"):
        warnings.append(f"{pid}: 外部阻塞——{project['blocked_by']}")
    return warnings


def cmd_list(registry: dict, args) -> int:
    rows = registry.get("projects", [])
    if args.stage:
        rows = [p for p in rows if p.get("stage") == args.stage]
    if args.type:
        rows = [p for p in rows if p.get("type") == args.type]
    print("| ID | 项目 | 类型 | 阶段 | 下一动作 | 阻塞 |")
    print("|---|---|---|---|---|---|")
    for project in rows:
        print(f"| {project['id']} | {project.get('name', '')} | {project.get('type', '')} "
              f"| {STAGE_LABELS.get(project.get('stage'), project.get('stage'))} "
              f"| {project.get('next_action', '') or '—'} | {project.get('blocked_by', '') or '—'} |")
    print(f"\n共 {len(rows)} 个项目")
    return 0


def cmd_show(registry: dict, args) -> int:
    project = find_project(registry, args.project_id)
    print(f"# {project['id']} · {project.get('name', '')}")
    print(f"- 类型：{project.get('type')}｜阶段：{STAGE_LABELS.get(project.get('stage'), project.get('stage'))}"
          f"｜负责人：{project.get('owner', '')}｜更新：{project.get('updated', '')}")
    if project.get("goal"):
        print(f"- 目标：{project['goal']}")
    if project.get("success_metrics"):
        print("- 成功标准：")
        for metric in project["success_metrics"]:
            print(f"  - {metric}")
    if project.get("kill_criteria"):
        print(f"- 终止条件：{project['kill_criteria']}")
    if project.get("blocked_by"):
        print(f"- 外部阻塞：{project['blocked_by']}")
    if project.get("gates"):
        print("- 门禁：")
        for gate in GATES:
            meta = project["gates"].get(gate)
            if meta:
                print(f"  - {gate} {GATE_NAMES[gate]}：{meta.get('status')}（{meta.get('date', '')}）")
    if project.get("milestones"):
        print("- 里程碑：")
        for milestone in project["milestones"]:
            print(f"  - {milestone.get('id')}「{milestone.get('name')}」due={milestone.get('due', '—')}"
                  f" status={milestone.get('status')}")
    if project.get("risks"):
        print("- 风险：")
        for risk in project["risks"]:
            print(f"  - {risk.get('id')} [{risk.get('level')}] {risk.get('desc')}"
                  f"（{risk.get('status')}；缓解：{risk.get('mitigation', '—')}）")
    if project.get("evidence"):
        print("- 证据：")
        for path in project["evidence"]:
            print(f"  - {path}")
    print(f"- 下一动作：{project.get('next_action', '') or '—'}")
    if project.get("retro"):
        print(f"- 复盘：{project['retro']}")
    return 0


def cmd_health(registry: dict, args) -> int:
    policy = registry.get("policy", {})
    warnings = []
    for project in registry.get("projects", []):
        warnings.extend(project_warnings(project, policy))
    active = [p for p in registry.get("projects", [])
              if p.get("stage") == "execution" and not p.get("blocked_by")]
    limit = policy.get("max_active", 4)
    if len(active) > limit:
        warnings.append(f"组合：执行中项目 {len(active)} 个，超过 WIP 上限 {limit}")
    if not warnings:
        print("健康检查通过：无告警。")
        return 0
    print(f"健康告警（{len(warnings)}）：")
    for warning in warnings:
        print(f"- {warning}")
    return 0


def _portfolio_table(projects: list[dict]) -> list[str]:
    lines = ["| ID | 项目 | 类型 | 阶段 | 下一动作 | 阻塞 |", "|---|---|---|---|---|---|"]
    for project in projects:
        lines.append(f"| {project['id']} | {project.get('name', '')} | {project.get('type', '')} "
                     f"| {STAGE_LABELS.get(project.get('stage'), project.get('stage'))} "
                     f"| {project.get('next_action', '') or '—'} | {project.get('blocked_by', '') or '—'} |")
    return lines


def cmd_report(registry: dict, args) -> int:
    projects = registry.get("projects", [])
    policy = registry.get("policy", {})
    lines = [f"# 项目组合周报 · {today()}", ""]
    lines += ["## 组合概览", ""]
    lines += _portfolio_table(projects)
    lines += ["", "## 健康告警", ""]
    warnings = []
    for project in projects:
        warnings.extend(project_warnings(project, policy))
    active = [p for p in projects if p.get("stage") == "execution" and not p.get("blocked_by")]
    if len(active) > policy.get("max_active", 4):
        warnings.append(f"组合：执行中项目 {len(active)} 个，超过 WIP 上限 {policy.get('max_active', 4)}")
    lines += [f"- {warning}" for warning in warnings] or ["- 无"]
    lines += ["", "## 开放风险（high 优先）", ""]
    risk_rows = []
    for project in projects:
        for risk in project.get("risks", []):
            if risk.get("status") != "closed":
                risk_rows.append((project["id"], risk))
    risk_rows.sort(key=lambda item: RISK_LEVELS.index(item[1].get("level", "low")))
    lines += [f"- [{risk.get('level')}] {pid} {risk.get('id')}：{risk.get('desc')}"
              f"（缓解：{risk.get('mitigation', '—')}）" for pid, risk in risk_rows] or ["- 无"]
    lines += ["", "## 近 14 天到期里程碑", ""]
    horizon = (date.today() + timedelta(days=14)).isoformat()
    due = []
    for project in projects:
        for milestone in project.get("milestones", []):
            if milestone.get("status") == "open" and milestone.get("due") and milestone["due"] <= horizon:
                due.append((project["id"], milestone))
    due.sort(key=lambda item: item[1].get("due", ""))
    lines += [f"- {pid} {milestone.get('id')}「{milestone.get('name')}」due={milestone.get('due')}"
              for pid, milestone in due] or ["- 无"]
    lines += ["", f"_生成时间：{datetime.now().isoformat(timespec='seconds')}｜registry: {args.registry}_"]
    text = "\n".join(lines) + "\n"
    if args.out:
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{today()}.md"
        path.write_text(text, encoding="utf-8")
        print(str(path))
    else:
        print(text)
    return 0


def cmd_update(registry: dict, args) -> int:
    project = find_project(registry, args.project_id)
    target = args.stage
    missing = []
    if target is not None:
        if target not in STAGES:
            print(f"error: invalid stage {target} (available: {', '.join(STAGES)})", file=sys.stderr)
            return 2
        required = REQUIRED_GATES.get(target, [])
        missing = [gate for gate in required
                   if (project.get("gates") or {}).get(gate, {}).get("status") not in ("passed", "waived")]
        if missing and not args.force:
            print(f"error: 进入 {STAGE_LABELS[target]} 需要门禁 {', '.join(missing)} 已通过；"
                  f"先 `pm.py gate ...` 或加 --force（留痕）", file=sys.stderr)
            return 3
        project["stage"] = target
    project["updated"] = today()
    if args.next is not None:
        project["next_action"] = args.next
    if args.note:
        project.setdefault("notes", "")
        project["notes"] = (project["notes"] + "\n" + f"[{today()}] {args.note}").strip()
    if missing and args.force:
        project["notes"] = (project.get("notes", "") + "\n" +
                            f"[{today()}] FORCE 进入 {target}，绕过门禁 {', '.join(missing)}").strip()
    save_registry(Path(args.registry), registry)
    if target is not None:
        print(f"{project['id']} → {STAGE_LABELS[target]}")
    else:
        print(f"{project['id']} 已更新（下一动作/备注）")
    return 0


def cmd_gate(registry: dict, args) -> int:
    project = find_project(registry, args.project_id)
    if args.gate not in GATES:
        print(f"error: unknown gate {args.gate}", file=sys.stderr)
        return 2
    if args.status not in GATE_STATUSES:
        print(f"error: invalid gate status {args.status}", file=sys.stderr)
        return 2
    meta = {"status": args.status, "date": today()}
    if args.evidence:
        meta["evidence"] = list(args.evidence)
        project.setdefault("evidence", [])
        for path in args.evidence:
            if path not in project["evidence"]:
                project["evidence"].append(path)
    project.setdefault("gates", {})[args.gate] = meta
    project["updated"] = today()
    save_registry(Path(args.registry), registry)
    print(f"{project['id']} {args.gate} {GATE_NAMES[args.gate]} → {args.status}")
    return 0


def _next_id(items: list[dict], prefix: str) -> str:
    numbers = []
    for item in items:
        raw = str(item.get("id", ""))
        if raw.startswith(prefix) and raw[len(prefix):].isdigit():
            numbers.append(int(raw[len(prefix):]))
    return f"{prefix}{max(numbers, default=0) + 1}"


def cmd_milestone(registry: dict, args) -> int:
    project = find_project(registry, args.project_id)
    milestones = project.setdefault("milestones", [])
    if args.add:
        milestone = {"id": _next_id(milestones, "M"), "name": args.add,
                     "due": args.due or "", "status": "open"}
        milestones.append(milestone)
        print(f"added {milestone['id']}「{milestone['name']}」")
    elif args.done:
        for milestone in milestones:
            if milestone.get("id", "").upper() == args.done.upper():
                milestone["status"] = "done"
                milestone["closed"] = today()
                print(f"done {milestone['id']}")
                break
        else:
            print(f"error: milestone {args.done} not found", file=sys.stderr)
            return 2
    project["updated"] = today()
    save_registry(Path(args.registry), registry)
    return 0


def cmd_risk(registry: dict, args) -> int:
    project = find_project(registry, args.project_id)
    risks = project.setdefault("risks", [])
    if args.add:
        risk = {"id": _next_id(risks, "R"), "desc": args.add, "level": args.level,
                "mitigation": args.mitigation or "", "status": "open"}
        risks.append(risk)
        print(f"added {risk['id']} [{risk['level']}] {risk['desc']}")
    elif args.close:
        for risk in risks:
            if risk.get("id", "").upper() == args.close.upper():
                risk["status"] = "closed"
                risk["closed"] = today()
                print(f"closed {risk['id']}")
                break
        else:
            print(f"error: risk {args.close} not found", file=sys.stderr)
            return 2
    project["updated"] = today()
    save_registry(Path(args.registry), registry)
    return 0


def cmd_new(registry: dict, args) -> int:
    if any(project.get("id") == args.id for project in registry.get("projects", [])):
        print(f"error: project {args.id} already exists", file=sys.stderr)
        return 2
    project = {
        "id": args.id, "name": args.name, "type": args.type, "stage": "initiation",
        "owner": args.owner, "sponsor": args.sponsor,
        "goal": args.goal, "success_metrics": args.metric or [],
        "kill_criteria": args.kill, "started": today(), "target": args.target or "",
        "gates": {}, "milestones": [], "risks": [], "evidence": [],
        "next_action": args.next or "", "blocked_by": args.blocked_by or "",
        "retro": "", "updated": today(), "notes": "",
    }
    registry.setdefault("projects", []).append(project)
    save_registry(Path(args.registry), registry)
    print(f"created {args.id} ({args.type}, initiation)")
    return 0


def cmd_validate(registry: dict, args) -> int:
    errors = validate_registry(registry)
    if errors:
        print("registry errors:")
        for error in errors:
            print(f"- {error}")
        return 1
    print(f"registry OK: {len(registry.get('projects', []))} projects")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--registry", default=str(DEFAULT_REGISTRY))
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="portfolio overview")
    p_list.add_argument("--stage")
    p_list.add_argument("--type")
    p_list.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="project details")
    p_show.add_argument("project_id")
    p_show.set_defaults(func=cmd_show)

    p_health = sub.add_parser("health", help="health warnings")
    p_health.set_defaults(func=cmd_health)

    p_report = sub.add_parser("report", help="weekly portfolio report")
    p_report.add_argument("--out", default="")
    p_report.set_defaults(func=cmd_report)

    p_update = sub.add_parser("update", help="change stage / next action")
    p_update.add_argument("project_id")
    p_update.add_argument("--stage")
    p_update.add_argument("--next")
    p_update.add_argument("--note")
    p_update.add_argument("--force", action="store_true")
    p_update.set_defaults(func=cmd_update)

    p_gate = sub.add_parser("gate", help="record a gate decision")
    p_gate.add_argument("project_id")
    p_gate.add_argument("--gate", required=True)
    p_gate.add_argument("--status", required=True)
    p_gate.add_argument("--evidence", nargs="*")
    p_gate.set_defaults(func=cmd_gate)

    p_milestone = sub.add_parser("milestone", help="add/finish a milestone")
    p_milestone.add_argument("project_id")
    group = p_milestone.add_mutually_exclusive_group(required=True)
    group.add_argument("--add")
    group.add_argument("--done")
    p_milestone.add_argument("--due", default="")
    p_milestone.set_defaults(func=cmd_milestone)

    p_risk = sub.add_parser("risk", help="add/close a risk")
    p_risk.add_argument("project_id")
    group = p_risk.add_mutually_exclusive_group(required=True)
    group.add_argument("--add")
    group.add_argument("--close")
    p_risk.add_argument("--level", default="medium", choices=RISK_LEVELS)
    p_risk.add_argument("--mitigation", default="")
    p_risk.set_defaults(func=cmd_risk)

    p_new = sub.add_parser("new", help="create a project charter")
    p_new.add_argument("--id", required=True)
    p_new.add_argument("--name", required=True)
    p_new.add_argument("--type", default="project", choices=TYPES)
    p_new.add_argument("--goal", required=True)
    p_new.add_argument("--metric", action="append", default=[])
    p_new.add_argument("--owner", default="user+ai")
    p_new.add_argument("--sponsor", default="user")
    p_new.add_argument("--kill", default="")
    p_new.add_argument("--target", default="")
    p_new.add_argument("--next", default="")
    p_new.add_argument("--blocked-by", default="")
    p_new.set_defaults(func=cmd_new)

    p_validate = sub.add_parser("validate", help="validate registry")
    p_validate.set_defaults(func=cmd_validate)

    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        registry = load_registry(Path(args.registry))
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return args.func(registry, args)


if __name__ == "__main__":
    raise SystemExit(main())
