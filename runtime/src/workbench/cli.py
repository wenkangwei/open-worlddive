"""wb —— 工作台统一 CLI 入口（ARCHITECTURE §14：skill list|sync · sop run · eval run · loop tick）。

各子命令复用既有模块，不重复实现逻辑：
    skill ...  → registry.main（list/validate/sync/check）
    sop ...    → sop.main（list/validate/run/show）
    eval run   → 技能 evaluate.py（self-evolve 评估仪器）
    loop tick  → SopEngine 起一次 sop-evolve-tick 并推进到不动点（collect + distill）

用法（仓库根目录）：
    PYTHONPATH=runtime/src python3 -m workbench.cli skill list
    PYTHONPATH=runtime/src python3 -m workbench.cli sop validate
    PYTHONPATH=runtime/src python3 -m workbench.cli eval run --skill platform/self-evolve
    PYTHONPATH=runtime/src python3 -m workbench.cli loop tick [--sop sop-evolve-tick] [--json]
或直接：scripts/wb <子命令> ...
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import registry, sop

ROOT = Path(__file__).resolve().parents[3]


def cmd_skill(args: argparse.Namespace) -> int:
    if not args.rest:
        print("用法: wb skill <list|validate|sync|check> ...")
        return 2
    return registry.main(args.rest)


def cmd_sop(args: argparse.Namespace) -> int:
    if not args.rest:
        print("用法: wb sop <list|validate|run|show> ...")
        return 2
    return sop.main(args.rest)


def cmd_eval(args: argparse.Namespace) -> int:
    if not args.rest or args.rest[0] != "run":
        print("用法: wb eval run --skill <ID> [--suite test|train] [--runner PATH] "
              "[--tag baseline|candidate] [--record]")
        return 2
    rest = list(args.rest[1:])
    skill_dir = sop.resolve_skill_dir("platform/self-evolve")
    if skill_dir is None or not (skill_dir / "scripts" / "evaluate.py").is_file():
        print("[error] 未找到 self-evolve 技能（evaluate.py 宿主）")
        return 1
    cmd = [sys.executable, str(skill_dir / "scripts" / "evaluate.py")]
    if "--workspace" not in rest:
        cmd += ["--workspace", str(ROOT)]
    cmd += rest
    return subprocess.run(cmd).returncode


def cmd_repair(args: argparse.Namespace) -> int:
    if not args.rest:
        print("用法: wb repair <daemon|list|status|approve <id>|reject <id>|snooze <id>|apk-incident> ...")
        return 2
    script = ROOT / "scripts" / "system_repair.py"
    if not script.is_file():
        print(f"[error] 未找到 {script}")
        return 1
    return subprocess.run([sys.executable, str(script), *args.rest]).returncode


def cmd_service(args: argparse.Namespace) -> int:
    if not args.rest:
        print("用法: wb service <status|start|stop|restart|logs|doctor|selftest|up|down> ...")
        return 2
    script = ROOT / "scripts" / "service.py"
    if not script.is_file():
        print(f"[error] 未找到 {script}")
        return 1
    return subprocess.run([sys.executable, str(script), *args.rest]).returncode


def cmd_loop_tick(args: argparse.Namespace) -> int:
    eng = sop.SopEngine()
    rid, err = eng.start(args.sop)
    if rid is None:
        print(f"[error] {err}")
        return 1
    eng.advance(rid)
    d = eng.run_detail(rid)
    if args.json:
        print(json.dumps(d, ensure_ascii=False))
    else:
        print(f"loop tick {rid} · 状态 {d['status']}" + (f" · {d['note']}" if d["note"] else ""))
        for n in d["nodes"]:
            print(f"  {n['status']:12} {n['node']:4} [{n['kind']}] {n['summary'] or ''}")
    # 确定性 tick 正常应 done；含 agent 节点停等的 SOP 也视为本轮正常结束
    return 0 if d["status"] in ("done", "waiting_agent") else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="wb", description="Agent Workbench 统一 CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("skill", help="技能注册表（list/validate/sync/check）")
    p.add_argument("rest", nargs=argparse.REMAINDER)
    p = sub.add_parser("sop", help="SOP 引擎（list/validate/run/show）")
    p.add_argument("rest", nargs=argparse.REMAINDER)
    p = sub.add_parser("eval", help="评估（eval run --skill ID ...）")
    p.add_argument("rest", nargs=argparse.REMAINDER)
    p = sub.add_parser("loop", help="进化心跳（loop tick）")
    loop_sub = p.add_subparsers(dest="loop_cmd", required=True)
    pt = loop_sub.add_parser("tick", help="跑一轮 sop-evolve-tick（collect + distill）")
    pt.add_argument("--sop", default="sop-evolve-tick", help="SOP ID（默认 sop-evolve-tick）")
    pt.add_argument("--json", action="store_true", help="输出运行详情 JSON")
    p = sub.add_parser("repair", help="常驻自动修复（daemon/list/approve/reject/snooze/apk-incident）")
    p.add_argument("rest", nargs=argparse.REMAINDER)
    p = sub.add_parser("service", help="服务管理（status/start/stop/restart/logs/doctor/up/down）")
    p.add_argument("rest", nargs=argparse.REMAINDER)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "skill":
        return cmd_skill(args)
    if args.cmd == "sop":
        return cmd_sop(args)
    if args.cmd == "eval":
        return cmd_eval(args)
    if args.cmd == "loop" and args.loop_cmd == "tick":
        return cmd_loop_tick(args)
    if args.cmd == "repair":
        return cmd_repair(args)
    if args.cmd == "service":
        return cmd_service(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
