#!/usr/bin/env python3
"""Manage pc-use permission switches and the elevated Windows agent.

Usage:
  python3 pc_ctl.py status
  python3 pc_ctl.py enable [--categories screen,mouse,keyboard,window,launch]
  python3 pc_ctl.py disable
  python3 pc_ctl.py start      # triggers a UAC prompt; user must click Yes
  python3 pc_ctl.py stop
  python3 pc_ctl.py doctor
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pc_common as C  # noqa: E402


def cmd_status() -> int:
    cfg = C.load_config()
    age = C.agent_heartbeat_age()
    alive = age is not None and age < 3.0
    info = {
        "enabled": cfg["enabled"],
        "allow": cfg["allow"],
        "agent_running": alive,
        "heartbeat_age_s": None if age is None else round(age, 2),
        "config_file": str(C.CONFIG_PATH),
        "spool_dir": str(C.spool_dir()),
    }
    if alive:
        try:
            info["agent"] = C.request("ping", timeout=4)
        except Exception as exc:  # noqa: BLE001
            info["agent_error"] = str(exc)
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


def cmd_enable(categories: str) -> int:
    cfg = C.load_config()
    chosen = [c.strip().lower() for c in categories.split(",") if c.strip()]
    if not chosen or chosen == ["all"]:
        chosen = list(C.CATEGORIES)
    bad = [c for c in chosen if c not in C.CATEGORIES]
    if bad:
        print(f"unknown categories: {bad}; valid: {list(C.CATEGORIES) or C.CATEGORIES}")
        return 2
    cfg["enabled"] = True
    for c in C.CATEGORIES:
        cfg["allow"][c] = c in chosen
    C.save_config(cfg)
    print(f"enabled=true allow={cfg['allow']} -> {C.CONFIG_PATH}")
    if C.agent_heartbeat_age() is not None and C.agent_heartbeat_age() < 3:
        print("agent already running; no restart needed")
    return 0


def cmd_disable() -> int:
    cfg = C.load_config()
    cfg["enabled"] = False
    C.save_config(cfg)
    C.write_stop()
    print("enabled=false; stop signal sent to Windows agent (all pc-use tools are now refused).")
    return 0


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def cmd_start() -> int:
    cfg = C.load_config()
    if not cfg["enabled"]:
        print("pc-use is disabled. Run `pc_ctl.py enable` first (with user consent).")
        return 2
    ps = C.powershell_exe()
    if not ps:
        print("powershell.exe not found")
        return 2
    spool = C.spool_dir()
    win_spool = C.spool_dir_windows()
    # Windows agent copy lives in the shared spool dir so the elevated process can read it.
    dst_script = spool / "pc_agent.ps1"
    shutil.copyfile(C.AGENT_SCRIPT, dst_script)
    C.clear_stop()
    for pat in ("req_*.json", "res_*.json", "shot_*.png", "agent_ready.txt", "heartbeat.txt"):
        for p in spool.glob(pat):
            try:
                p.unlink()
            except OSError:
                pass
    if C.agent_heartbeat_age() is not None and C.agent_heartbeat_age() < 3:
        print("agent already running")
        return 0
    script_win = win_spool + "\\pc_agent.ps1"
    ps_cmd = (
        "Start-Process powershell.exe -Verb RunAs -ArgumentList "
        + ",".join(_ps_quote(a) for a in (
            "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
            "-File", script_win, "-SpoolDir", win_spool,
        ))
    )
    r = subprocess.run([ps, "-NoProfile", "-Command", ps_cmd], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        print("failed to trigger UAC:", (r.stderr or r.stdout).strip())
        return 1
    print("UAC prompt triggered. Waiting for agent heartbeat (user must click Yes)...")
    deadline = time.time() + 45
    while time.time() < deadline:
        age = C.agent_heartbeat_age()
        if age is not None and age < 2.0:
            try:
                pong = C.request("ping", timeout=4)
                if pong.get("ok"):
                    print("agent ready:", json.dumps(pong, ensure_ascii=False))
                    return 0
            except Exception:  # noqa: BLE001
                pass
        time.sleep(0.4)
    print("agent did not become ready within 45s (UAC declined or blocked).")
    return 1


def cmd_stop() -> int:
    C.write_stop()
    deadline = time.time() + 5
    while time.time() < deadline:
        age = C.agent_heartbeat_age()
        if age is None or age > 3.0:
            print("stop signal sent; agent stopped.")
            return 0
        time.sleep(0.3)
    print("stop signal sent; agent heartbeat still present (it should exit shortly).")
    return 0


def cmd_doctor() -> int:
    ps = C.powershell_exe()
    print("powershell:", ps)
    try:
        spool = C.spool_dir()
        print("spool:", spool, "writable=", spool.is_dir())
    except OSError as exc:
        print("spool error:", exc)
    print("agent script:", C.AGENT_SCRIPT, "exists=", C.AGENT_SCRIPT.exists())
    return cmd_status()


def main() -> int:
    ap = argparse.ArgumentParser(description="pc-use control & permission manager")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p_en = sub.add_parser("enable")
    p_en.add_argument("--categories", default="all")
    sub.add_parser("disable")
    sub.add_parser("start")
    sub.add_parser("stop")
    sub.add_parser("doctor")
    args = ap.parse_args()
    if args.cmd == "status":
        return cmd_status()
    if args.cmd == "enable":
        return cmd_enable(args.categories)
    if args.cmd == "disable":
        return cmd_disable()
    if args.cmd == "start":
        return cmd_start()
    if args.cmd == "stop":
        return cmd_stop()
    if args.cmd == "doctor":
        return cmd_doctor()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
