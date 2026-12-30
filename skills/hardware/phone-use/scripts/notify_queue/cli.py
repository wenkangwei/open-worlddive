#!/usr/bin/env python3
"""notify-queue CLI：手机通知池子 / 召回粗筛 / Niji 精筛 / worker + 对话控制入口。

本脚本同时被 PC 本地 agent（直接跑）和手机侧 localfiles MCP（apps/companion/backend/
local_files_mcp.py 的 notify_queue 工具）调用；输出统一 JSON（一行）。

常用：
  cli.py poll                       # 拉一次手机通知 → 入池 → 召回+粗筛
  cli.py status                     # 看一眼池子/任务/规则/配置/最近事件
  cli.py pool --limit 20            # 查消息池
  cli.py tasks --status queued      # 查任务
  cli.py triage --force             # 让 Niji 精筛（默认需 agent_enabled=1）
  cli.py run --force                # 让 Niji 串行处理 queued 任务
  cli.py once                       # poll +（启用时）triage + run
  cli.py daemon --interval 8        # 常驻轮询（watchdog 看护）
  cli.py rules                      # 看规则
  cli.py rule-add --kind include_contact --target Alex
  cli.py rule-remove --id 3
  cli.py skip 12 --reason "我自己回"  # 跳过任务
  cli.py approve 12                 # 手动强选进队列
  cli.py requeue 12                 # 重新进精筛
  cli.py config set agent_enabled 1 # 开/关自动调用 Niji
  cli.py config list
  cli.py session-reset --kind all    # 重置 Niji 专用会话（下次调用新建，清空上下文）
  cli.py pause / resume
"""
from __future__ import annotations

import argparse
import fcntl
import json
import signal
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from notify_queue import agent, policy, store  # noqa: E402
from notify_queue import pipeline, pocketmcp_client  # noqa: E402
from notify_queue import prune as prune_mod  # noqa: E402


def _out(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False))


def cmd_poll(args) -> int:
    conn = store.connect(args.db)
    r = pipeline.poll(conn)
    _out(r)
    return 0 if r.get("ok") else 1


def cmd_triage(args) -> int:
    conn = store.connect(args.db)
    r = pipeline.triage(conn, force=args.force, limit=args.limit)
    _out(r)
    return 0 if r.get("ok") or r.get("skipped") else 1


def cmd_run(args) -> int:
    conn = store.connect(args.db)
    r = pipeline.run_worker(conn, force=args.force, limit=args.limit)
    _out(r)
    return 0 if r.get("ok") or r.get("skipped") else 1


def cmd_once(args) -> int:
    conn = store.connect(args.db)
    r = pipeline.once(conn)
    _out(r)
    return 0 if r.get("poll", {}).get("ok") else 1


def cmd_status(args) -> int:
    conn = store.connect(args.db)
    pool = {r["state"]: r["n"] for r in conn.execute(
        "SELECT state, COUNT(*) AS n FROM pool GROUP BY state ORDER BY state")}
    tasks = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM tasks GROUP BY status ORDER BY status")}
    rules = conn.execute("SELECT COUNT(*) AS n FROM rules WHERE enabled=1").fetchone()["n"]
    ev = [store.row_to_dict(r) for r in conn.execute(
        "SELECT id, ts, kind, ref_id, detail FROM events ORDER BY id DESC LIMIT 10")]
    s = store.all_settings(conn)
    keys = ("paused", "agent_enabled", "filter_enabled", "fine_filter_enabled", "auto_reply_enabled",
            "auto_reply_all", "home_after_worker",
            "threshold", "top_k", "worker_batch", "worker_timeout_s", "quiet_hours_penalty",
            "ingest_packages", "agent_session_max_calls",
            "raw_message_ttl_hours", "raw_keep_last", "thread_summary_max_chars",
            "closed_thread_ttl_days", "task_retention_days", "event_retention_days", "summarize_on_exit",
            "niji_main_session_id", "driver_lease_ttl_s",
            "bubble_status_messages", "quick_ack_enabled", "niji_work_session_id", "worker_session_max_turns",
            "call_policy",
            "last_poll_at", "last_poll_ok", "last_poll_error")
    sessions = {
        kind: {
            "id": s.get(f"agent_session_{kind}", ""),
            "calls": store.get_setting_int(conn, f"agent_session_{kind}_calls", 0),
        }
        for kind in ("triage", "worker")
    }
    _out({
        "ok": True,
        "db": str(store.default_db() if not args.db else Path(args.db)),
        "pool": pool,
        "tasks": tasks,
        "rules_enabled": rules,
        "settings": {k: s.get(k, "") for k in keys},
        "sessions": sessions,
        "main_session_id": store.get_setting(conn, "niji_main_session_id", ""),
        "work_session_id": store.get_setting(conn, "niji_work_session_id", ""),
        "driver_lease": store.get_driver_lease(conn),
        "channels": store.list_channels(conn),
        "recent_events": ev,
    })
    return 0


def cmd_pool(args) -> int:
    conn = store.connect(args.db)
    sql = "SELECT * FROM pool"
    where, params = [], []
    if args.state:
        where.append("state=?")
        params.append(args.state)
    if args.query:
        where.append("(title LIKE ? OR text LIKE ? OR big_text LIKE ?)")
        like = f"%{args.query}%"
        params += [like, like, like]
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(args.limit)
    rows = [store.row_to_dict(r) for r in conn.execute(sql, params).fetchall()]
    for r in rows:
        r.pop("raw", None)
        try:
            r["score_detail"] = json.loads(r["score_detail"]) if r["score_detail"] else None
        except ValueError:
            pass
    _out({"ok": True, "count": len(rows), "items": rows})
    return 0


def _task_out(conn, row) -> dict:
    t = store.row_to_dict(row)
    try:
        t["item_ids"] = json.loads(t["item_ids"] or "[]")
    except ValueError:
        t["item_ids"] = []
    try:
        t["score_detail"] = json.loads(t["score_detail"]) if t["score_detail"] else None
    except ValueError:
        pass
    try:
        t["result"] = json.loads(t["result"]) if t["result"] else None
    except ValueError:
        pass
    items = []
    if t["item_ids"]:
        q = ",".join("?" * len(t["item_ids"]))
        for r in conn.execute(f"SELECT id, thread_key, title, text, big_text, post_time, removed, "
                              f"state, filter_reason FROM pool WHERE id IN ({q}) ORDER BY post_time",
                              t["item_ids"]).fetchall():
            items.append(store.row_to_dict(r))
    t["items"] = items
    return t


def cmd_tasks(args) -> int:
    conn = store.connect(args.db)
    sql = "SELECT * FROM tasks"
    params: list = []
    if args.status:
        sql += " WHERE status=? "
        params.append(args.status)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(args.limit)
    rows = [_task_out(conn, r) for r in conn.execute(sql, params).fetchall()]
    _out({"ok": True, "count": len(rows), "tasks": rows})
    return 0


def cmd_task(args) -> int:
    conn = store.connect(args.db)
    row = conn.execute("SELECT * FROM tasks WHERE id=?", (args.id,)).fetchone()
    if row is None:
        _out({"ok": False, "error": f"task {args.id} 不存在"})
        return 1
    _out({"ok": True, "task": _task_out(conn, row)})
    return 0


def cmd_why(args) -> int:
    conn = store.connect(args.db)
    row = conn.execute("SELECT * FROM tasks WHERE id=?", (args.id,)).fetchone()
    if row is not None:
        t = _task_out(conn, row)
        _out({"ok": True, "kind": "task", "id": args.id, "title": t["title"],
              "score": t["score"], "detail": t["score_detail"], "reason": t["reason"],
              "status": t["status"]})
        return 0
    row = conn.execute("SELECT * FROM pool WHERE id=?", (args.id,)).fetchone()
    if row is not None:
        p = store.row_to_dict(row)
        detail = None
        try:
            detail = json.loads(p["score_detail"]) if p["score_detail"] else None
        except ValueError:
            pass
        _out({"ok": True, "kind": "pool", "id": args.id, "title": p["title"],
              "text": p["text"], "state": p["state"], "score": p["score"],
              "detail": detail, "filter_reason": p["filter_reason"], "task_id": p["task_id"]})
        return 0
    _out({"ok": False, "error": f"task/pool id {args.id} 不存在"})
    return 1


def cmd_rules(args) -> int:
    conn = store.connect(args.db)
    _out({"ok": True, "rules": store.list_rules(conn, app=getattr(args, "app", "") or "")})
    return 0


def cmd_channels(args) -> int:
    conn = store.connect(args.db)
    _out({"ok": True, "channels": store.list_channels(conn)})
    return 0


def cmd_channel_add(args) -> int:
    conn = store.connect(args.db)
    try:
        ch = store.add_channel(conn, app=args.app or "", package=args.package or "",
                               label=args.label or "", auto_reply=bool(args.auto_reply))
    except ValueError as exc:
        _out({"ok": False, "error": str(exc)})
        return 1
    _out({"ok": True, "channel": ch, "channels": store.list_channels(conn)})
    return 0


def _opt_bool(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"非法布尔值: {v}")


def cmd_channel_set(args) -> int:
    conn = store.connect(args.db)
    ref = args.app or args.package or ""
    if not ref:
        _out({"ok": False, "error": "需要 --app 或 --package"})
        return 1
    try:
        ch = store.set_channel(conn, ref, enabled=_opt_bool(args.enabled),
                               auto_reply=_opt_bool(args.auto_reply), label=args.label)
    except ValueError as exc:
        _out({"ok": False, "error": str(exc)})
        return 1
    _out({"ok": True, "channel": ch, "channels": store.list_channels(conn)})
    return 0


def cmd_rule_add(args) -> int:
    conn = store.connect(args.db)
    try:
        r = store.add_rule(conn, args.kind, args.target, args.weight, args.note,
                           app=getattr(args, "app", "") or "")
    except ValueError as exc:
        _out({"ok": False, "error": str(exc)})
        return 1
    _out({"ok": True, "rule": r})
    return 0


def cmd_rule_remove(args) -> int:
    conn = store.connect(args.db)
    ok = store.remove_rule(conn, args.id)
    _out({"ok": ok, "removed": args.id if ok else None})
    return 0 if ok else 1


def _task_action(args, status: str, reason: str = "") -> int:
    conn = store.connect(args.db)
    row = conn.execute("SELECT * FROM tasks WHERE id=?", (args.id,)).fetchone()
    if row is None:
        _out({"ok": False, "error": f"task {args.id} 不存在"})
        return 1
    now = store.now_ms()
    if status == "pending_triage":
        conn.execute("UPDATE tasks SET status=?, reason='', result=NULL, updated_at=? WHERE id=?",
                     (status, now, args.id))
        conn.execute("UPDATE pool SET state='assigned', filter_reason='' WHERE task_id=?", (args.id,))
    elif status == "queued":
        conn.execute("UPDATE tasks SET status=?, reason=?, updated_at=? WHERE id=?",
                     (status, reason or "manual_approve", now, args.id))
        conn.execute("UPDATE pool SET state='assigned' WHERE task_id=?", (args.id,))
    elif status == "skipped":
        conn.execute("UPDATE tasks SET status=?, reason=?, updated_at=? WHERE id=?",
                     (status, reason or "manual_skip", now, args.id))
        conn.execute("UPDATE pool SET state='skipped', filter_reason=? WHERE task_id=?",
                     (reason or "manual_skip", args.id))
    else:  # deferred
        conn.execute("UPDATE tasks SET status=?, reason=?, updated_at=? WHERE id=?",
                     (status, reason or "manual_defer", now, args.id))
    conn.commit()
    store.add_event(conn, f"task_{status}", args.id, {"reason": reason})
    _out({"ok": True, "task": _task_out(conn, conn.execute(
        "SELECT * FROM tasks WHERE id=?", (args.id,)).fetchone())})
    return 0


def cmd_skip(args) -> int:
    return _task_action(args, "skipped", args.reason)


def cmd_approve(args) -> int:
    return _task_action(args, "queued", "manual_approve")


def cmd_defer(args) -> int:
    return _task_action(args, "deferred", args.reason)


def cmd_requeue(args) -> int:
    return _task_action(args, "pending_triage")


def cmd_config(args) -> int:
    conn = store.connect(args.db)
    if args.config_cmd == "list":
        _out({"ok": True, "settings": store.all_settings(conn)})
        return 0
    if args.config_cmd == "get":
        if args.key not in store.DEFAULT_SETTINGS:
            _out({"ok": False, "error": f"未知配置项: {args.key}"})
            return 1
        _out({"ok": True, "key": args.key, "value": store.get_setting(conn, args.key)})
        return 0
    if args.config_cmd == "set":
        if args.key not in store.DEFAULT_SETTINGS:
            _out({"ok": False, "error": f"未知配置项: {args.key}",
                  "known": sorted(store.DEFAULT_SETTINGS)})
            return 1
        store.set_setting(conn, args.key, args.value)
        store.add_event(conn, "config_set", detail={"key": args.key, "value": args.value})
        _out({"ok": True, "key": args.key, "value": store.get_setting(conn, args.key)})
        return 0
    return 1


def cmd_session_reset(args) -> int:
    conn = store.connect(args.db)
    kinds = ("triage", "worker") if args.kind == "all" else (args.kind,)
    try:
        res = [agent.reset_session(conn, k, reason=args.reason) for k in kinds]
    except ValueError as exc:
        _out({"ok": False, "error": str(exc)})
        return 1
    _out({"ok": True, "reset": res})
    return 0


def cmd_pause(args) -> int:
    conn = store.connect(args.db)
    store.set_setting(conn, "paused", "1")
    _out({"ok": True, "paused": True})
    return 0


def cmd_resume(args) -> int:
    conn = store.connect(args.db)
    store.set_setting(conn, "paused", "0")
    _out({"ok": True, "paused": False})
    return 0


def cmd_daemon(args) -> int:
    db_path = Path(args.db).expanduser() if args.db else store.default_db()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = db_path.with_suffix(".daemon.lock")
    lock_fh = open(lock_path, "w")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        _out({"ok": True, "daemon": "already_running", "lock": str(lock_path)})
        return 0

    stop = {"flag": False}
    agent_lock = threading.Lock()

    def _stop(*_):
        stop["flag"] = True

    def _start_agent_step() -> bool:
        """后台线程跑 triage/worker，不阻塞每 8s 的通知轮询（避免长任务期间新消息进不来）。"""
        if not agent_lock.acquire(blocking=False):
            return False

        def _run():
            try:
                c = store.connect(db_path)
                try:
                    if not agent.agent_enabled(c) or agent.paused(c):
                        return
                    if store.get_setting_bool(c, "filter_enabled", True):
                        pending = c.execute(
                            "SELECT COUNT(*) AS n FROM tasks WHERE status='pending_triage'").fetchone()["n"]
                        if pending and store.get_setting_bool(c, "fine_filter_enabled", True):
                            rt = pipeline.triage(c)
                            if rt.get("candidates", 0):
                                print(json.dumps({"ts": store.now_iso(), "triage": rt},
                                                 ensure_ascii=False), flush=True)
                    rw = pipeline.run_worker(c)
                    if rw.get("processed", 0):
                        print(json.dumps({"ts": store.now_iso(), "worker": rw},
                                         ensure_ascii=False), flush=True)
                finally:
                    c.close()
            except Exception as exc:  # noqa: BLE001
                print(json.dumps({"ts": store.now_iso(),
                                  "agent_step_error": f"{type(exc).__name__}: {exc}"[:300]},
                                 ensure_ascii=False), flush=True)
            finally:
                agent_lock.release()

        threading.Thread(target=_run, daemon=True, name="notify-agent-step").start()
        return True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    last_err, last_err_ts = "", 0.0
    _out({"ok": True, "daemon": "started", "interval": args.interval, "db": str(db_path)})
    while not stop["flag"]:
        try:
            conn = store.connect(db_path)
            poll_r = pipeline.poll(conn)
            need_agent = False
            if agent.agent_enabled(conn) and not agent.paused(conn):
                queued = conn.execute(
                    "SELECT COUNT(*) AS n FROM tasks WHERE status='queued'").fetchone()["n"]
                pending = conn.execute(
                    "SELECT COUNT(*) AS n FROM tasks WHERE status='pending_triage'").fetchone()["n"]
                need_agent = bool(queued or (pending and store.get_setting_bool(conn, "filter_enabled", True)))
            conn.close()
            if need_agent:
                _start_agent_step()
            if not poll_r.get("ok"):
                err = str(poll_r.get("error") or "")[:200]
                if err != last_err or time.time() - last_err_ts > 60:
                    print(json.dumps({"ts": store.now_iso(), "poll_error": err}, ensure_ascii=False),
                          flush=True)
                    last_err, last_err_ts = err, time.time()
            else:
                last_err = ""
                recall = poll_r.get("recall") or {}
                if (poll_r.get("new", 0) > 0 or recall.get("tasks_created", 0) > 0
                        or recall.get("filtered_out", 0) > 0 or recall.get("promoted", 0) > 0):
                    print(json.dumps({
                        "ts": store.now_iso(),
                        "new": poll_r.get("new", 0),
                        "baseline": poll_r.get("baseline_archived", 0),
                        "recall": recall,
                    }, ensure_ascii=False), flush=True)
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
            if err != last_err or time.time() - last_err_ts > 60:
                print(json.dumps({"ts": store.now_iso(), "daemon_error": err[:300]},
                                 ensure_ascii=False), flush=True)
                last_err, last_err_ts = err, time.time()
        deadline = time.time() + args.interval
        while time.time() < deadline and not stop["flag"]:
            time.sleep(0.5)
    _out({"ok": True, "daemon": "stopped"})
    return 0


def cmd_proactive(args) -> int:
    """主动消息：写入手机 App ChatHub；source=proactive/agent 会触发交互角色出来说话。"""
    text = (args.text or "").strip()
    if not text:
        _out({"ok": False, "error": "缺少 --text"})
        return 1
    source = (args.source or "proactive").strip().lower()
    if source not in ("proactive", "agent"):
        _out({"ok": False, "error": "source 只能是 proactive 或 agent"})
        return 1
    ok = pocketmcp_client.bubble_reply(text, source=source)
    _out({"ok": ok, "source": source, "text": text[:200],
          "note": "已发送，手机亮屏未锁时会弹出交互模式角色并朗读" if ok else "手机 PocketMCP 不可达"})
    return 0 if ok else 1


def cmd_threads(args) -> int:
    conn = store.connect(args.db)
    rows = store.list_threads(conn, limit=args.limit)
    _out({"ok": True, "count": len(rows), "threads": rows})
    return 0


def cmd_thread(args) -> int:
    conn = store.connect(args.db)
    rows = conn.execute("SELECT thread_id FROM threads WHERE thread_id LIKE ? ORDER BY thread_id",
                        (f"%{args.thread_id}%",)).fetchall()
    if len(rows) == 1:
        detail = store.get_thread_detail(conn, rows[0]["thread_id"], message_limit=args.limit)
        _out({"ok": True, "thread": detail})
        return 0
    if not rows:
        _out({"ok": False, "error": f"thread 不存在: {args.thread_id}"})
        return 1
    _out({"ok": True, "matched": [r["thread_id"] for r in rows]})
    return 0


def cmd_prune(args) -> int:
    conn = store.connect(args.db)
    r = prune_mod.prune_queue(conn, dry_run=args.dry_run)
    _out(r)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="notify_queue", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=None, help="SQLite 路径（默认 .agent/data/skills/hardware/phone-use/notify-queue/queue.sqlite）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("poll").set_defaults(func=cmd_poll)

    p = sub.add_parser("triage")
    p.add_argument("--force", action="store_true")
    p.add_argument("--limit", type=int, default=None)
    p.set_defaults(func=cmd_triage)

    p = sub.add_parser("run")
    p.add_argument("--force", action="store_true")
    p.add_argument("--limit", type=int, default=None)
    p.set_defaults(func=cmd_run)

    sub.add_parser("once").set_defaults(func=cmd_once)
    sub.add_parser("status").set_defaults(func=cmd_status)

    p = sub.add_parser("pool")
    p.add_argument("--state", default=None)
    p.add_argument("--query", default=None)
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_pool)

    p = sub.add_parser("tasks")
    p.add_argument("--status", default=None)
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_tasks)

    p = sub.add_parser("task")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_task)

    p = sub.add_parser("why")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_why)

    p = sub.add_parser("rules")
    p.add_argument("--app", default="")
    p.set_defaults(func=cmd_rules)

    sub.add_parser("channels").set_defaults(func=cmd_channels)
    p = sub.add_parser("channel-add")
    p.add_argument("--app", default="")
    p.add_argument("--package", default="")
    p.add_argument("--label", default="")
    p.add_argument("--auto-reply", action="store_true")
    p.set_defaults(func=cmd_channel_add)
    p = sub.add_parser("channel-set")
    p.add_argument("--app", default="")
    p.add_argument("--package", default="")
    p.add_argument("--enabled", default=None)
    p.add_argument("--auto-reply", default=None)
    p.add_argument("--label", default=None)
    p.set_defaults(func=cmd_channel_set)

    p = sub.add_parser("rule-add")
    p.add_argument("--kind", required=True, help=" | ".join(store.RULE_KINDS))
    p.add_argument("--target", default="")
    p.add_argument("--weight", type=float, default=None)
    p.add_argument("--note", default="")
    p.add_argument("--app", default="", help="仅该 App 生效（bilibili/zhihu/douyin/微信/包名；空=全部）")
    p.set_defaults(func=cmd_rule_add)

    p = sub.add_parser("rule-remove")
    p.add_argument("--id", type=int, required=True)
    p.set_defaults(func=cmd_rule_remove)

    p = sub.add_parser("skip")
    p.add_argument("id", type=int)
    p.add_argument("--reason", default="")
    p.set_defaults(func=cmd_skip)

    p = sub.add_parser("approve")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_approve)

    p = sub.add_parser("defer")
    p.add_argument("id", type=int)
    p.add_argument("--reason", default="")
    p.set_defaults(func=cmd_defer)

    p = sub.add_parser("requeue")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_requeue)

    p = sub.add_parser("config")
    csub = p.add_subparsers(dest="config_cmd", required=True)
    csub.add_parser("list")
    pc = csub.add_parser("get")
    pc.add_argument("key")
    pc = csub.add_parser("set")
    pc.add_argument("key")
    pc.add_argument("value")
    p.set_defaults(func=cmd_config)

    p = sub.add_parser("session-reset")
    p.add_argument("--kind", choices=["all", "triage", "worker"], default="all")
    p.add_argument("--reason", default="manual")
    p.set_defaults(func=cmd_session_reset)

    sub.add_parser("pause").set_defaults(func=cmd_pause)
    sub.add_parser("resume").set_defaults(func=cmd_resume)

    p = sub.add_parser("proactive", help="发一条 Niji 主动消息（触发手机交互角色出来说话/发消息）")
    p.add_argument("--text", required=True)
    p.add_argument("--source", default="proactive", choices=["proactive", "agent"])
    p.set_defaults(func=cmd_proactive)

    p = sub.add_parser("threads", help="会话索引（thread_brief：状态/摘要/消息数/待办数）")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_threads)

    p = sub.add_parser("thread", help="查看某会话详情（摘要/长期记忆/最近消息）")
    p.add_argument("thread_id")
    p.add_argument("--limit", type=int, default=30)
    p.set_defaults(func=cmd_thread)

    p = sub.add_parser("prune", help="过期清理（机制已实现，默认不自动运行；手动触发，可 --dry-run）")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_prune)

    p = sub.add_parser("daemon")
    p.add_argument("--interval", type=float, default=8.0)
    p.set_defaults(func=cmd_daemon)
    return ap


def main() -> int:
    args = build_parser().parse_args()
    try:
        return int(args.func(args))
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        _out({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
