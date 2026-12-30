#!/usr/bin/env python3
"""业务线定时调度器：按 knowledge/orgs/business-lines.json 的 schedule 字段到点启动 SOP + 对话框提醒。

由用户 crontab 每分钟调用一次（flock 防重入）；单条状态记在
<data_dir>/runtime/business-schedule-state.json（同一天同一工作流只触发一次）。

规则（schedule 字段）：
    {"kind": "daily", "time": "12:00", "runner": "sop"}
    {"kind": "every_n_days", "days": 2, "time": "14:00", "anchor": "2026-12-26", "runner": "sop"}
- runner="sop"：到点 POST gateway /api/sops/{sop_id}/runs（gateway 不可达则进程内起 SopEngine），
  推进到停等点；脚本节点自动跑完，agent / 审批节点停下等饲主领卡。
- runner="cron"：仅用于页面展示（如趋势日报由自己的 crontab 行执行），调度器不碰。
- 每次触发（成功或失败）都会通过手机端通知队列 proactive 写一条 Niji 对话框提醒并触发角色朗读；
  手机暂时不可达时排队重试（最多 3 次）。
- 全部是幂等的：状态写盘失败或进程被杀，最多导致同一天重复一次或漏一次（下一次 tick 继续看）。

CLI：
    python3 scripts/business_line_schedule.py tick [--dry-run] [--now "YYYY-MM-DD HH:MM"]
    python3 scripts/business_line_schedule.py status
    python3 scripts/business_line_schedule.py selftest
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_DEFAULT = ROOT / "knowledge" / "orgs" / "business-lines.json"
GATEWAY_DEFAULT = os.environ.get("WB_GATEWAY", "http://127.0.0.1:8790")
PROACTIVE_CLI = ROOT / "skills" / "hardware" / "phone-use" / "scripts" / "notify_queue" / "cli.py"
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class _Paths:
    def __init__(self, registry: Path | None = None, state: Path | None = None):
        self.registry = registry or Path(os.environ.get("WB_SCHEDULE_REGISTRY") or REGISTRY_DEFAULT)
        if state is not None:
            self.state = state
        elif os.environ.get("WB_SCHEDULE_STATE"):
            self.state = Path(os.environ["WB_SCHEDULE_STATE"])
        else:
            self.state = _data_dir() / "runtime" / "business-schedule-state.json"
        self.log = Path(os.environ.get("WB_SCHEDULE_LOG") or (_data_dir() / "logs" / "business-schedule.log"))


def _data_dir() -> Path:
    base = ROOT / ".agent" / "data"
    try:
        cfg = json.loads((ROOT / ".agent" / "config.json").read_text(encoding="utf-8"))
        if cfg.get("data_dir"):
            p = Path(cfg["data_dir"])
            base = p if p.is_absolute() else ROOT / p
    except (OSError, ValueError):
        pass
    return base


def _log(path: Path, msg: str) -> None:
    line = f"{datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _parse_hhmm(value) -> tuple[int, int] | None:
    try:
        hh, mm = str(value or "").strip().split(":")
        h, m = int(hh), int(mm)
    except (ValueError, AttributeError):
        return None
    return (h, m) if 0 <= h <= 23 and 0 <= m <= 59 else None


def parse_schedule(sched) -> dict | None:
    if not isinstance(sched, dict):
        return None
    kind = sched.get("kind")
    hm = _parse_hhmm(sched.get("time"))
    if kind not in ("daily", "every_n_days") or hm is None:
        return None
    out = {"kind": kind, "hh": hm[0], "mm": hm[1], "runner": sched.get("runner") or "sop"}
    if kind == "every_n_days":
        try:
            days = int(sched.get("days"))
            anchor = date.fromisoformat(str(sched.get("anchor")))
        except (TypeError, ValueError):
            return None
        if days < 1:
            return None
        out.update({"days": days, "anchor": anchor})
    return out


def is_due(sched: dict, now: datetime, last_date: str | None) -> bool:
    if (now.hour, now.minute) != (sched["hh"], sched["mm"]):
        return False
    today = now.date().isoformat()
    if last_date == today:
        return False
    if sched["kind"] == "daily":
        return True
    delta = (now.date() - sched["anchor"]).days
    return delta >= 0 and delta % sched["days"] == 0


def scheduled_workflows(registry: dict) -> list[dict]:
    out = []
    for line in registry.get("lines") or []:
        for wf in line.get("workflows") or []:
            sched = parse_schedule(wf.get("schedule"))
            if sched is None:
                continue
            out.append({
                "line_id": line.get("id"), "line_name": line.get("name") or line.get("id"),
                "wf_id": wf.get("id"), "wf_name": wf.get("name") or wf.get("id"),
                "sop_id": wf.get("sop_id"), "steps": wf.get("steps") or [],
                "run_mode": wf.get("run_mode"), "schedule": sched,
                "schedule_label": wf.get("trigger") or f"{sched['hh']:02d}:{sched['mm']:02d}",
            })
    return out


def start_run(sop_id: str, gateway: str = GATEWAY_DEFAULT, timeout: float = 300.0) -> tuple[dict | None, str]:
    """经 gateway 启一次 SOP 运行并推进到停等点；gateway 不可达时进程内直接起引擎。"""
    url = f"{gateway.rstrip('/')}/api/sops/{urllib.parse.quote(sop_id, safe='')}/runs"
    req = urllib.request.Request(url, data=b"{}", method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8")), ""
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:300]
        return None, f"gateway HTTP {exc.code}: {body}"
    except Exception as exc:  # noqa: BLE001 — gateway 不可达 → 进程内回退
        gw_err = f"{type(exc).__name__}: {exc}"
    try:
        sys.path.insert(0, str(ROOT / "runtime" / "src"))
        from workbench import sop as sop_engine  # type: ignore
        eng = sop_engine.SopEngine()
        rid, err = eng.start(sop_id)
        if rid is None:
            return None, f"gateway 不可达（{gw_err}）；进程内启动也失败：{err}"
        eng.advance(rid)
        return eng.run_detail(rid), ""
    except Exception as exc:  # noqa: BLE001
        return None, f"gateway 不可达（{gw_err}）；进程内启动异常：{type(exc).__name__}: {exc}"


def describe_run(detail: dict, steps: list[dict]) -> tuple[str, str]:
    """返回 (status, 说明短语)。说明短语用于对话框提醒，口语、可朗读。"""
    status = str(detail.get("status") or "")
    step_map = {str(s.get("sop_node") or s.get("id")): s for s in steps}
    names = {k: str(v.get("name") or k) for k, v in step_map.items()}
    nodes = detail.get("nodes") or []
    if status == "waiting_agent":
        for n in nodes:
            if n.get("status") == "agent_ready" or (n.get("kind") == "agent" and n.get("status") not in ("done", "failed")):
                nid = str(n.get("node") or "")
                st = step_map.get(nid) or {}
                is_approval = (bool(n.get("approval")) or bool(st.get("approval"))
                               or st.get("kind") == "approval")
                name = names.get(nid, nid)
                if is_approval:
                    return status, f"现在停在「{name}」等你验收审批，去业务线步骤卡点通过或驳回"
                return status, f"内部步骤会自动上工（当前：{name}），你不用操作；到对外审批我再提醒你"
        return status, "在等待自动上工"
    if status == "done":
        return status, "已经全部自动完成啦"
    if status in ("failed", "incomplete"):
        failed = [names.get(str(n.get("node")), str(n.get("node")))
                  for n in nodes if n.get("status") == "failed"]
        tail = f"失败步骤：{'、'.join(failed)}" if failed else (detail.get("note") or "有步骤没跑完")
        return status, f"有步骤失败了（{tail}）"
    return status, f"状态是 {status}"


def remind_text_ok(line_name: str, wf_name: str, hhmm: str, phrase: str) -> str:
    return (f"饲主饲主，{hhmm} 到点啦～{line_name}的「{wf_name}」已经定时开跑，{phrase}。"
            "去 Niji 应用里的业务线看看叭。")


def remind_text_fail(line_name: str, wf_name: str, hhmm: str, err: str) -> str:
    return (f"饲主～{line_name}的「{wf_name}」{hhmm} 到点要跑，可是启动失败了：{err[:120]}。"
            "去 Niji 应用里的业务线看一下吧。")


def send_proactive(text: str, timeout: float = 25.0) -> tuple[bool, str]:
    if not PROACTIVE_CLI.is_file():
        return False, "proactive cli missing"
    env = {**os.environ, "PHONE_LOCK_TIMEOUT": os.environ.get("PHONE_LOCK_TIMEOUT", "10")}
    try:
        cp = subprocess.run([sys.executable, str(PROACTIVE_CLI), "proactive", "--text", text,
                             "--source", "proactive"],
                            capture_output=True, text=True, timeout=timeout, env=env, cwd=str(ROOT))
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    lines = (cp.stdout or "").strip().splitlines()
    try:
        payload = json.loads(lines[-1]) if lines else {}
    except ValueError:
        payload = {}
    if cp.returncode == 0 and payload.get("ok"):
        return True, "ok"
    return False, (payload.get("note") or payload.get("error") or cp.stderr or "proactive failed")[:200]


def tick(paths: _Paths, now: datetime | None = None, dry_run: bool = False,
         gateway: str = GATEWAY_DEFAULT) -> dict:
    now = now or datetime.now().astimezone()
    state = _load_json(paths.state, {})
    wf_state = state.setdefault("workflows", {})
    pending = state.setdefault("pending_reminders", [])
    registry = _load_json(paths.registry, {"lines": []})
    results: list[dict] = []
    for item in scheduled_workflows(registry):
        sched = item["schedule"]
        if sched["runner"] != "sop" or item.get("run_mode") != "scheduled":
            continue
        wid = item["wf_id"]
        st = wf_state.get(wid) or {}
        if not is_due(sched, now, st.get("last_date")):
            continue
        minute_key = now.strftime("%Y-%m-%d %H:%M")
        if st.get("last_attempt_minute") == minute_key:
            continue
        today = now.date().isoformat()
        attempts_today = int(st.get("attempts_today") or 0) if st.get("attempts_date") == today else 0
        if attempts_today >= 5:
            continue
        hhmm = f"{sched['hh']:02d}:{sched['mm']:02d}"
        if dry_run:
            results.append({"wf": wid, "due": True, "dry_run": True})
            _log(paths.log, f"dry-run due: {item['line_name']}/{wid} {hhmm}")
            continue
        if not item.get("sop_id"):
            results.append({"wf": wid, "due": True, "ok": False, "error": "missing sop_id"})
            continue
        detail, err = start_run(str(item["sop_id"]), gateway=gateway)
        st.update({"last_attempt_minute": minute_key, "attempts_today": attempts_today + 1,
                   "attempts_date": today})
        if detail is not None:
            status, phrase = describe_run(detail, item["steps"])
            st.update({"last_date": today, "run_id": detail.get("id"), "status": status,
                       "started_at": now.isoformat(timespec="seconds")})
            text = remind_text_ok(item["line_name"], item["wf_name"], hhmm, phrase)
            pending.append({"wf": wid, "text": text, "attempts": 0,
                            "created": now.isoformat(timespec="seconds")})
            _log(paths.log, f"triggered {item['line_name']}/{wid} -> {detail.get('id')} "
                            f"status={status} ({phrase})")
            results.append({"wf": wid, "due": True, "ok": True, "run_id": detail.get("id"),
                            "status": status})
        else:
            text = remind_text_fail(item["line_name"], item["wf_name"], hhmm, err)
            if attempts_today == 0:  # 每天只发一次失败提醒，之后安静重试
                pending.append({"wf": wid, "text": text, "attempts": 0,
                                "created": now.isoformat(timespec="seconds")})
            _log(paths.log, f"start failed {item['line_name']}/{wid}: {err}")
            results.append({"wf": wid, "due": True, "ok": False, "error": err})
        wf_state[wid] = st
    # 发送/重试对话框提醒
    if not dry_run:
        remaining = []
        for rem in pending:
            ok, msg = send_proactive(str(rem.get("text") or ""))
            if ok:
                _log(paths.log, f"reminder sent for {rem.get('wf')}")
            else:
                rem["attempts"] = int(rem.get("attempts") or 0) + 1
                _log(paths.log, f"reminder failed for {rem.get('wf')} "
                                f"(attempt {rem['attempts']}): {msg}")
                if rem["attempts"] < 3:
                    remaining.append(rem)
        pending[:] = remaining
        _save_state(paths.state, state)
    return {"now": now.isoformat(timespec="seconds"), "results": results,
            "pending_reminders": len(pending)}


def selftest() -> int:
    import tempfile
    ok = True
    d = date(2026, 12, 26)
    def dt(h, m, day=d):
        return datetime(day.year, day.month, day.day, h, m).astimezone()
    daily = parse_schedule({"kind": "daily", "time": "12:00"})
    every = parse_schedule({"kind": "every_n_days", "days": 2, "time": "14:00", "anchor": "2026-12-26"})
    cases = [
        ("daily due", is_due(daily, dt(12, 0), None), True),
        ("daily not at time", is_due(daily, dt(12, 1), None), False),
        ("daily dedupe same day", is_due(daily, dt(12, 0), "2026-12-26"), False),
        ("every2 due anchor day", is_due(every, dt(14, 0), None), True),
        ("every2 skip next day", is_due(every, dt(14, 0, d + timedelta(days=1)), None), False),
        ("every2 due +2", is_due(every, dt(14, 0, d + timedelta(days=2)), None), True),
        ("bad schedule", parse_schedule({"kind": "daily", "time": "25:00"}), None),
    ]
    for name, got, want in cases:
        if got != want:
            print("FAIL", name, got, want)
            ok = False
    reg = {"lines": [{"id": "demo", "name": "演示线", "workflows": [{
        "id": "wf-daily", "name": "每日任务", "run_mode": "scheduled", "sop_id": "sop-demo",
        "trigger": "每日 12:00", "schedule": {"kind": "daily", "time": "12:00", "runner": "sop"},
        "steps": [{"id": "s1", "name": "第一步"}]}]}]}
    tmp = Path(tempfile.mkdtemp(prefix="sched_test_"))
    (tmp / "reg.json").write_text(json.dumps(reg, ensure_ascii=False), encoding="utf-8")
    paths = _Paths(registry=tmp / "reg.json", state=tmp / "state.json")
    r1 = tick(paths, now=dt(12, 0), dry_run=True)
    r2 = tick(paths, now=dt(12, 5), dry_run=True)
    if len(r1["results"]) != 1 or r2["results"]:
        print("FAIL tick dry-run", r1, r2)
        ok = False
    text = remind_text_ok("世界基建", "工作台底座巡检", "12:00", "现在停在「定巡检范围」等你上工")
    if "12:00" not in text or "业务线" not in text:
        print("FAIL reminder text", text)
        ok = False
    _, p_auto = describe_run(
        {"status": "waiting_agent", "nodes": [{"node": "n3", "status": "agent_ready", "kind": "agent"}]},
        [{"id": "n3", "name": "双评打分", "sop_node": "n3"}])
    _, p_appr = describe_run(
        {"status": "waiting_agent", "nodes": [{"node": "n5", "status": "agent_ready", "kind": "agent", "approval": True}]},
        [{"id": "n5", "name": "发布门禁", "sop_node": "n5", "approval": True}])
    if "自动上工" not in p_auto or "审批" not in p_appr:
        print("FAIL describe_run wording", p_auto, p_appr)
        ok = False
    print("business_line_schedule selftest:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="业务线定时调度器（注册表 schedule → 启动 SOP + 对话框提醒）")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("tick", help="检查到点工作流并触发（cron 每分钟）")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--now", default="", help="调试用：YYYY-MM-DD HH:MM")
    sub.add_parser("status", help="查看调度状态")
    sub.add_parser("selftest")
    args = ap.parse_args(argv)
    cmd = args.cmd or "tick"
    if cmd == "selftest":
        return selftest()
    paths = _Paths()
    if cmd == "status":
        print(json.dumps(_load_json(paths.state, {}), ensure_ascii=False, indent=2))
        return 0
    now = None
    if getattr(args, "now", ""):
        try:
            now = datetime.strptime(args.now, "%Y-%m-%d %H:%M").astimezone()
        except ValueError:
            ap.error("--now 格式应为 YYYY-MM-DD HH:MM")
    res = tick(paths, now=now, dry_run=bool(getattr(args, "dry_run", False)))
    if res.get("results") or res.get("pending_reminders") or getattr(args, "dry_run", False):
        print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
