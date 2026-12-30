#!/usr/bin/env python3
"""通知队列流水线：poll（入池+召回粗筛）→ triage（Niji 精筛）→ run（Niji 处理）。"""
from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime

from . import agent, pocketmcp_client, policy, store

PACKAGE = "com.tencent.mm"
_CALL_INVITE_RE = re.compile(
    r"(invites? you to (?:a )?(?:voice|video) call|incoming call|"
    r"语音通话邀请|视频通话邀请|发起.{0,8}通话|来电)",
    re.IGNORECASE,
)
_CALL_STATUS_RE = re.compile(
    r"(voice call in use|video call in use|call in use|voice call in progress|"
    r"video call in progress|call in progress|tap to continue as voice call|"
    r"语音通话中|视频通话中|通话进行中)",
    re.IGNORECASE,
)
_CALL_NOTIF_RE = re.compile(_CALL_INVITE_RE.pattern + "|" + _CALL_STATUS_RE.pattern, re.IGNORECASE)


def call_notification_kind(task: dict) -> str:
    blob = f"{task.get('title') or ''} {task.get('summary') or ''}"
    if _CALL_INVITE_RE.search(blob):
        return "invite"
    if _CALL_STATUS_RE.search(blob):
        return "status"
    return ""


def is_call_notification(task: dict) -> bool:
    return bool(call_notification_kind(task))


def _hashes(pkg: str, key: str, title: str, text: str, post_time: int | None = None) -> str:
    """通知指纹。带 post_time（微信同 key 重复文本是新消息）；不传则兼容旧库指纹。"""
    parts = [pkg, key, title, text]
    if post_time is not None:
        parts.append(str(post_time))
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:20]


def ingest_notifications(conn, notifications: list[dict], now_ms: int | None = None) -> dict:
    """通知列表 → pool（去重；removed 只标记不新入池；首次按 lookback 归 baseline）。"""
    now_ms = now_ms or store.now_ms()
    packages = store.enabled_channel_packages(conn)
    if not packages:
        packages = [p.strip() for p in store.get_setting(conn, "ingest_packages", PACKAGE).split(",") if p.strip()]
    accept_all = "*" in packages
    lookback_ms = store.get_setting_int(conn, "initial_lookback_s", 300) * 1000
    first_run = store.get_setting(conn, "initialized", "0") != "1"
    cutoff = now_ms - lookback_ms

    stats = {"seen": len(notifications), "new": 0, "duplicates": 0,
             "baseline_archived": 0, "removed_marked": 0, "ignored_pkg": 0, "ignored_action": 0,
             "filtered_in": 0}
    for raw in notifications:
        if not isinstance(raw, dict):
            continue
        action = str(raw.get("action") or "posted").lower()
        pkg = str(raw.get("package_name") or "")
        key = str(raw.get("key") or raw.get("id") or "")
        if action == "removed":
            if key:
                cur = conn.execute("UPDATE pool SET removed=1 WHERE notif_key=? AND removed=0", (key,))
                stats["removed_marked"] += int(cur.rowcount or 0)
            else:
                stats["ignored_action"] += 1
            continue
        if action not in ("posted", "active"):
            stats["ignored_action"] += 1
            continue
        if not accept_all and pkg not in packages:
            stats["ignored_pkg"] += 1
            continue
        title = str(raw.get("title") or "").strip()
        text = str(raw.get("text") or "").strip()
        big_text = str(raw.get("big_text") or "").strip()
        if not title and not text and not big_text:
            stats["ignored_action"] += 1
            continue
        try:
            raw_post_time = int(raw.get("post_time") or raw.get("time") or 0)
        except (TypeError, ValueError):
            raw_post_time = 0
        has_post_time = raw_post_time > 0
        post_time = raw_post_time if has_post_time else now_ms
        # 新指纹带 post_time：同一通知 key 下相同文本再次出现（如微信重复发 hello）是新消息；
        # 无 post_time 时退回旧指纹。旧库已有行按 notif_key+post_time 判重，避免历史重放。
        fp = _hashes(pkg, key, title, text or big_text, post_time if has_post_time else None)
        dup = None
        if key and has_post_time:
            dup = conn.execute(
                "SELECT id FROM pool WHERE notif_key=? AND post_time=? LIMIT 1",
                (key, post_time),
            ).fetchone()
        if dup is None:
            dup = conn.execute("SELECT id FROM pool WHERE fp=? LIMIT 1", (fp,)).fetchone()
        if dup is not None:
            stats["duplicates"] += 1
            continue
        thread_key = (title.lower() if title else key) or "unknown"
        app = store.app_from_package(pkg)
        thread_id = store.thread_id_for(app, thread_key)
        state = "pooled"
        reason = ""
        if first_run and post_time < cutoff:
            state, reason = "archived", "baseline"
        elif not accept_all and pkg not in packages:
            stats["ignored_pkg"] += 1
            continue
        # 注意：正常模式（filter_enabled=1）由 policy 粗筛统一处理规则并计入 filtered_out；
        # 只有直通模式（filter_enabled=0，不跑 recall）才在入池时执行 app-scoped require/exclude 过滤。
        if state == "pooled" and not store.get_setting_bool(conn, "filter_enabled", True):
            app_for_rule = store.app_from_package(pkg)
            reject_reason = policy.message_filter_reason(
                conn, app_for_rule, title, text or big_text)
            if reject_reason:
                state, reason = "filtered_out", reject_reason
                stats["filtered_in"] += 1
        cur = conn.execute(
            "INSERT OR IGNORE INTO pool(fp, thread_key, app, thread_id, notif_key, title, text, big_text, "
            "post_time, ingested_at, state, filter_reason, raw) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (fp, thread_key, app, thread_id, key, title, text, big_text, post_time, now_ms, state, reason,
             json.dumps(raw, ensure_ascii=False)),
        )
        if cur.rowcount:
            stats["new"] += 1
            if state == "archived":
                stats["baseline_archived"] += 1
            elif state == "pooled":
                store.upsert_thread(conn, thread_id, app, thread_key, title,
                                    status="waiting_reply", ts=post_time)
                store.add_message(conn, thread_id, "in", title, text or big_text, post_time,
                                  f"in:{fp}", source="notification")
            store.add_event(conn, "pool_ingest", cur.lastrowid,
                            {"title": title, "state": state, "post_time": post_time,
                             "thread_id": thread_id})
        else:
            stats["duplicates"] += 1
    if first_run:
        store.set_setting(conn, "initialized", "1")
    conn.commit()
    return stats


def poll(conn, limit: int = 100) -> dict:
    """一轮轮询：读手机通知 → 入池 → 召回+粗筛。"""
    now = store.now_ms()
    try:
        notifications = pocketmcp_client.fetch_notifications(limit=limit)
    except Exception as exc:  # noqa: BLE001
        store.set_setting(conn, "last_poll_at", store.now_iso())
        store.set_setting(conn, "last_poll_ok", "0")
        store.set_setting(conn, "last_poll_error", str(exc)[:300])
        store.add_event(conn, "poll_error", detail=str(exc)[:300])
        return {"ok": False, "error": str(exc)}
    ing = ingest_notifications(conn, notifications, now_ms=now)
    if store.get_setting_bool(conn, "filter_enabled", True):
        recall = policy.recall_and_coarse(conn)
    else:
        recall = policy.direct_enqueue(conn)
    store.set_setting(conn, "last_poll_at", store.now_iso())
    store.set_setting(conn, "last_poll_ok", "1")
    store.set_setting(conn, "last_poll_error", "")
    return {"ok": True, **ing, "recall": recall}


def _task_brief(t: dict) -> str:
    return (f"#{t['id']} [{t['title']}] 得分 {t['score']} 消息数 {t['msg_count']} "
            f"摘要：{(t['summary'] or '')[:200]}")


def triage(conn, force: bool = False, limit: int | None = None) -> dict:
    """Niji 精筛：对 pending_triage 候选输出 select/defer/skip 决策。"""
    if not store.get_setting_bool(conn, "filter_enabled", True):
        return {"ok": True, "skipped": True, "reason": "filter_enabled=0（直通模式，跳过精筛）"}
    if not force and (not agent.agent_enabled(conn) or agent.paused(conn)):
        return {"ok": False, "skipped": True,
                "reason": "agent_enabled=0 或队列已 paused（可用 config set agent_enabled 1 / --force）"}
    rows = conn.execute(
        "SELECT * FROM tasks WHERE status='pending_triage' ORDER BY score DESC, id ASC LIMIT ?",
        (int(limit or store.get_setting_int(conn, "top_k", 5)),),
    ).fetchall()
    if not rows:
        return {"ok": True, "candidates": 0, "selected": 0, "skipped": 0, "deferred": 0}
    tasks = [store.row_to_dict(r) for r in rows]
    lines = "\n".join(_task_brief(t) for t in tasks)
    prompt = (
        "【通知队列·精筛】以下是粗筛后的候选会话（按粗筛分排序）。请只输出 JSON 数组，"
        "不要输出其它文字。每个任务给出 decision：\n"
        "- \"select\"：现在最重要、值得马上处理（最多 top_k 个）\n"
        "- \"defer\"：稍后再说\n"
        "- \"skip\"：不重要/广告/群噪音\n"
        "元素格式：{\"id\": 任务编号, \"decision\": \"select|defer|skip\", \"reason\": \"简短原因\"}\n"
        f"所有候选都要覆盖。\n\n{lines}"
    )
    now = store.now_ms()
    fallback = False
    err = ""
    decisions: list[dict] = []
    try:
        reply = agent.call_agent(conn, "triage", prompt)
        data = agent.extract_json(reply)
        if isinstance(data, dict) and isinstance(data.get("decisions"), list):
            data = data["decisions"]
        if not isinstance(data, list):
            raise ValueError("精筛返回不是 JSON 数组")
        decisions = [d for d in data if isinstance(d, dict)]
    except Exception as exc:  # noqa: BLE001
        fallback = True
        err = str(exc)[:300]
        store.add_event(conn, "triage_error", detail=err)

    by_id = {t["id"]: t for t in tasks}
    applied: dict[int, dict] = {}
    if not fallback:
        seen: set[int] = set()
        try:
            for d in decisions:
                tid = int(d.get("id"))
                if tid not in by_id or tid in seen:
                    continue
                seen.add(tid)
                applied[tid] = d
        except (TypeError, ValueError):
            fallback = True
            err = "精筛返回 id 非法"
            store.add_event(conn, "triage_error", detail=err)
    if fallback:
        # 兜底：按粗筛分取 top_k select，其余 defer
        top_k = max(1, store.get_setting_int(conn, "top_k", 5))
        for i, t in enumerate(tasks):
            applied[t["id"]] = {"id": t["id"],
                                "decision": "select" if i < top_k else "defer",
                                "reason": f"fallback: {err[:120]}"}
    elif len(applied) < len(tasks):
        for t in tasks:
            if t["id"] not in applied:
                applied[t["id"]] = {"id": t["id"], "decision": "defer",
                                    "reason": "精筛未覆盖，默认 defer"}

    counts = {"selected": 0, "skipped": 0, "deferred": 0}
    for tid, d in applied.items():
        dec = str(d.get("decision") or "defer").lower()
        reason = str(d.get("reason") or "")[:300]
        if dec == "select":
            status, counts_key = "queued", "selected"
        elif dec == "skip":
            status, counts_key = "skipped", "skipped"
        else:
            status, counts_key = "deferred", "deferred"
        counts[counts_key] += 1
        conn.execute("UPDATE tasks SET status=?, reason=?, updated_at=? WHERE id=?",
                     (status, reason, now, tid))
        if status == "skipped":
            conn.execute("UPDATE pool SET state='skipped', filter_reason=? WHERE task_id=?",
                         (f"triage_skip: {reason}", tid))
        store.add_event(conn, "triage_decision", tid, {"decision": dec, "reason": reason})
    conn.commit()
    return {"ok": True, "candidates": len(tasks), **counts,
            "fallback": fallback, "error": err or None}


def _task_app(task: dict) -> str:
    tid = str(task.get("thread_id") or "")
    if ":" in tid:
        return tid.split(":", 1)[0] or "wechat"
    return "unknown"


def _app_label(app: str) -> str:
    cfg = store.KNOWN_CHANNELS.get(app) or {}
    return f"{cfg.get('label') or app}（{app}）"


def _can_auto_reply(conn, task: dict) -> bool:
    if not store.get_setting_bool(conn, "auto_reply_enabled", False):
        return False
    app = _task_app(task)
    ch = store.get_channel(conn, app) if app and app != "unknown" else None
    if ch is not None and not ch.get("auto_reply"):
        return False
    if store.get_setting_bool(conn, "auto_reply_all", False):
        return True
    title = (task.get("title") or "").lower()
    for r in store.list_rules(conn, enabled_only=True, app=app):
        if r["kind"] == "auto_reply_contact" and r["target"] and r["target"].lower() in title:
            return True
    return False


def _fmt_thread_context(conn, task: dict) -> str:
    app = _task_app(task)
    thread_id = task.get("thread_id") or store.thread_id_for(app, task.get("thread_key") or "unknown")
    ctx = store.thread_context(conn, thread_id, limit=12)
    lines = []
    for m in ctx["messages"]:
        try:
            hm = time.strftime("%H:%M", time.localtime((m.get("ts") or 0) / 1000)) if m.get("ts") else "--:--"
        except (ValueError, OSError, OverflowError):
            hm = "--:--"
        who = "对方" if m.get("direction") == "in" else "我"
        text = (m.get("text") or "").replace("\n", " ").strip()
        lines.append(f"- [{hm}] {who}: {text}")
    body = "\n".join(lines) if lines else "（暂无）"
    return (
        f"【本会话上下文】（thread_id={thread_id}，仅此会话；其他会话内容不提供）\n"
        f"历史摘要：{ctx['summary'] or '（无）'}\n"
        f"最近消息：\n{body}"
    )


def worker_prompt(conn, task: dict) -> str:
    can_auto = _can_auto_reply(conn, task)
    direct = not store.get_setting_bool(conn, "filter_enabled", True)
    score_line = "过滤：关闭（池子直通，无粗筛/精筛）" if direct else f"粗筛分：{task['score']}"
    app = _task_app(task)
    app_text = _app_label(app)
    if can_auto:
        ack = ("若任务需要多步查询/操作（搜索、发图、拍照等），先用 phone_skill 选对应子 skill；"
               "需要时先用当前 App 的会话给对方发一句简短确认（如「收到，我去查一下～」），"
               "再做任务并发送正式结果；简单寒暄直接回一次，不用发两次。"
               if store.get_setting_bool(conn, "quick_ack_enabled", True) else "")
        policy_text = (
            f"允许自动回复：请用手机工具打开对应 App {app_text} 找到该会话，先看最近上下文，"
            "以当前角色口吻直接发送回复（简短自然、与对方语言一致；不要提及AI/系统/队列）；"
            "如果已经回复过或确实无需回复，可 status=skipped。"
            + ack +
            "若你判断涉及隐私/敏感需要用户确认（status=needs_user），也要先给对方发一句简短安全的角色回复"
            "（如「这个我得先确认一下～」「现在不太方便开摄像头啦」），不要让对方完全收不到消息，"
            "reply_text 记录实际发的内容；status 仍填 needs_user。"
            "发完以聊天区出现回复文本/输入框清空为成功判据。完成后 status=done, reply_sent=true, "
            "summary=一句话结果，reply_text=实际发出的回复原文；完成后会由队列自动切回桌面。"
        )
    else:
        policy_text = (
            "不允许自动发送：只生成回复草稿通过气泡/飞书交给用户确认（不要替用户发消息），status=needs_user。"
        )
    ctx = _fmt_thread_context(conn, task)
    call_line = ""
    call_kind = call_notification_kind(task)
    if call_kind:
        call_policy = (store.get_setting(conn, "call_policy", "needs_user") or "needs_user").strip().lower()
        if call_policy == "skip":
            call_line = "【通话通知策略 call_policy=skip】本次是语音/视频通话相关系统通知，可视为无需回复，允许 status=skipped。\n"
        elif call_kind == "invite":
            call_line = (
                "【通话通知策略 call_policy=needs_user】本次是**新的语音/视频通话邀请/来电**（不是普通聊天消息），"
                "不得静默 skipped：请返回 status=needs_user，说明对方是谁/通话邀请，"
                "并调用 mcp__localfiles__niji_proactive 或 mcp__pocketmcp__bubble_chat(source=proactive) "
                "在手机 App 主动提醒用户；不要替用户接听/回拨/发送聊天消息。\n"
            )
        else:
            call_line = (
                "【通话进行中系统提示】这只是 voice/video call in progress / call in use 之类的进行中状态提示，"
                "不是新的来电邀请；不要发 proactive 提醒用户、不要要求确认，直接返回 status=skipped 并简述即可。\n"
            )
    return (
        "【通知队列·处理】请处理以下通知任务，处理完只输出一个 JSON 对象，不要输出其它文字。\n"
        f"任务 #{task['id']}；来源 App：{app_text}；联系人/会话：{task['title']}；{score_line}；消息数：{task['msg_count']}\n"
        f"新消息摘要：\n{task['summary']}\n"
        f"{ctx}\n"
        f"处理策略：{policy_text}\n"
        f"{call_line}"
        "按 inbox-reply SOP 执行：先用 mcp__localfiles__phone_skill search/show 选当前 App 匹配的子 skill"
        "（不要求每个 App 都有专属 skill；无匹配时按 launch-app + 通用树驱动操作，不要翻源码/不要新建正式 skill）；"
        "手机操作用 mcp__pocketmcp__（launch_app / screen_state / tap / workflow_automation / shell / "
        "global_action / take_screenshot），每步树级校验；中文输入优先 workflow_automation type 或 B64 通道；"
        "mcp__localfiles__notify_queue 可查/改队列与规则。\n"
        "早退规则：若 screen_state 返回 node_count<5（相机/扫码/自绘页）或连续无可用文本/EditText，"
        "最多退一次 back/home，然后立即返回 status=needs_user 或 skipped 并说明原因，不要继续盲点；总步骤尽量精简。\n"
        "输出 JSON 格式：{\"status\": \"done|needs_user|skipped\", \"reply_sent\": true/false, "
        "\"reply_text\": \"实际发出的回复原文（未发送留空）\", "
        "\"thread_summary\": \"更新后的本会话摘要（1~3句，谁/聊到哪/结论/未完成）\", "
        "\"memory_notes\": [\"可选：对方明确表达的长期偏好或事实（无则空数组）\"], "
        "\"draft\": \"给用户看的草稿（无则空）\", \"summary\": \"一句话处理结果\"}"
    )


def _after_task_update_thread(conn, task: dict, status: str, result_obj: dict) -> None:
    thread_id = task.get("thread_id") or store.thread_id_for(_task_app(task), task.get("thread_key") or "unknown")
    now = store.now_ms()
    reply_text = str(result_obj.get("reply_text") or "").strip()
    if reply_text and (status == "done" or result_obj.get("reply_sent")):
        fp = "out:" + hashlib.sha1(
            f"{thread_id}|{task['id']}|{reply_text}".encode("utf-8")
        ).hexdigest()[:20]
        store.add_message(conn, thread_id, "out", "me", reply_text, now, fp,
                          source="worker", task_id=task["id"])
    if store.get_setting_bool(conn, "summarize_on_exit", True):
        summary = str(result_obj.get("thread_summary") or "").strip()
        if not summary:
            ctx = store.thread_context(conn, thread_id, limit=6)
            last_in = next((m["text"] for m in reversed(ctx["messages"]) if m["direction"] == "in"), "")
            snippet = (task.get("summary") or last_in or "")[:160].replace("\n", " ")
            tail = (reply_text or str(result_obj.get("summary") or status))[:120].replace("\n", " ")
            summary = f"{task.get('title') or thread_id}：{snippet} → {tail}".strip()
        store.set_thread_summary(conn, thread_id, summary)
    notes = result_obj.get("memory_notes")
    if isinstance(notes, list):
        for note in notes:
            if isinstance(note, str) and note.strip():
                store.add_thread_memory(conn, thread_id, note, source=f"task:{task['id']}",
                                        task_id=task["id"])
    conn.execute("UPDATE threads SET status=?, updated_at=? WHERE thread_id=?",
                 (status, now, thread_id))
    conn.commit()


def _set_bubble(conn, expression: str, task_id: int | None = None) -> None:
    """任务状态联动手机气泡表情（失败静默，不影响队列）。"""
    if not store.get_setting_bool(conn, "bubble_status_enabled", True):
        return
    ok = pocketmcp_client.set_bubble_expression(expression)
    if task_id is not None:
        store.add_event(conn, "bubble_expression", task_id, {"expression": expression, "ok": ok})


def _bubble_status(conn, text: str, task_id: int | None = None, source: str = "queue") -> None:
    """把队列执行状态写入手机 App ChatHub 消息记录（可见状态/日志；source=proactive 会触发交互角色）。"""
    if not store.get_setting_bool(conn, "bubble_status_messages", True):
        return
    ok = pocketmcp_client.bubble_reply(text, source=source)
    if task_id is not None:
        store.add_event(conn, "bubble_status", task_id,
                        {"ok": ok, "source": source, "text": text[:160]})


def run_worker(conn, force: bool = False, limit: int | None = None) -> dict:
    """worker：取 queued 任务交给 Niji 主会话串行处理（一次最多 limit 条）。

    - 手机控制租约（driver_lease）保证单驾驶员；
    - Niji 主会话忙（用户在聊天/上一条还在跑）时任务保持 queued，下轮再试。
    """
    if not force and (not agent.agent_enabled(conn) or agent.paused(conn)):
        return {"ok": False, "skipped": True,
                "reason": "agent_enabled=0 或队列已 paused（可用 config set agent_enabled 1 / --force）"}
    lease = store.acquire_driver_lease(conn, "niji-main")
    if not lease.get("ok"):
        return {"ok": True, "processed": 0, "busy": True,
                "reason": f"手机控制租约被占用 owner={lease.get('owner')}", "results": []}
    try:
        batch = int(limit or store.get_setting_int(conn, "worker_batch", 1))
        batch = max(1, min(batch, 5))
        rows = conn.execute(
            "SELECT * FROM tasks WHERE status='queued' ORDER BY score DESC, id ASC LIMIT ?", (batch,)
        ).fetchall()
        if not rows:
            return {"ok": True, "processed": 0, "results": []}
        _set_bubble(conn, "thinking")
        results: list[dict] = []
        for r in rows:
            task = store.row_to_dict(r)
            now = store.now_ms()
            thread_id = task.get("thread_id") or store.thread_id_for(_task_app(task), task.get("thread_key") or "unknown")
            _set_bubble(conn, "thinking", task["id"])
            brief = (task.get("summary") or "").replace("\n", " ").strip()[:40]
            _bubble_status(conn, f"【队列】收到 {task.get('title','')}：「{brief}」处理中…", task["id"])
            conn.execute("UPDATE tasks SET status='processing', updated_at=?, attempts=attempts+1 WHERE id=?",
                         (now, task["id"]))
            conn.execute("UPDATE threads SET status='processing', updated_at=? WHERE thread_id=?",
                         (now, thread_id))
            conn.commit()
            store.add_event(conn, "worker_start", task["id"], {"thread_id": thread_id,
                                                               "main_session": store.get_setting(conn, "niji_main_session_id", "")})
            reply = ""
            try:
                timeout_s = float(store.get_setting_int(conn, "worker_timeout_s", 420))
                reply = agent.call_agent(conn, "worker", worker_prompt(conn, task),
                                         timeout=timeout_s, thread_id=thread_id)
                data = agent.extract_json(reply)
                if not isinstance(data, dict):
                    raise ValueError("worker 返回不是 JSON 对象")
                status = str(data.get("status") or "needs_user").lower()
                if status not in ("done", "needs_user", "skipped"):
                    status = "needs_user"
                result_obj = data
                call_policy = (store.get_setting(conn, "call_policy", "needs_user") or "needs_user").strip().lower()
                call_kind = call_notification_kind(task)
                if call_kind == "invite" and call_policy != "skip" and status == "skipped":
                    # 确定性兜底：新的来电/通话邀请不允许被模型静默跳过
                    status = "needs_user"
                    result_obj = dict(result_obj)
                    result_obj["status"] = "needs_user"
                    tail = str(result_obj.get("summary") or "").strip()
                    result_obj["summary"] = ("通话邀请需提醒用户" + (f"：{tail}" if tail else ""))[:200]
                    if not str(result_obj.get("draft") or "").strip():
                        result_obj["draft"] = "有一条语音/视频通话邀请，需要你确认。"
                elif call_kind == "status" and status == "needs_user":
                    # 进行中系统提示不重复弹 proactive，避免一次通话反复让用户确认
                    status = "skipped"
                    result_obj = dict(result_obj)
                    result_obj["status"] = "skipped"
                    result_obj["summary"] = "通话进行中系统提示，已忽略（非新来电邀请）。"
                reason = ""
            except agent.MainAgentBusy as exc:
                conn.execute("UPDATE tasks SET status='queued', attempts=MAX(attempts-1, 0), updated_at=? "
                             "WHERE id=?", (store.now_ms(), task["id"]))
                conn.execute("UPDATE threads SET status='waiting_reply', updated_at=? WHERE thread_id=?",
                             (store.now_ms(), thread_id))
                conn.commit()
                store.add_event(conn, "worker_busy", task["id"], {"reason": str(exc)[:200]})
                _set_bubble(conn, "thinking", task["id"])  # 排队等待主会话
                return {"ok": True, "processed": len(results), "busy": True, "reason": str(exc),
                        "results": results}
            except Exception as exc:  # noqa: BLE001
                status = "failed"
                reason = str(exc)[:300]
                result_obj = {"error": reason, "raw_reply": reply[:500]}
            conn.execute("UPDATE tasks SET status=?, result=?, reason=?, updated_at=? WHERE id=?",
                         (status, json.dumps(result_obj, ensure_ascii=False), reason, store.now_ms(), task["id"]))
            _set_bubble(conn, {"done": "happy", "failed": "pout"}.get(status, "default"), task["id"])
            if status == "done":
                tail = str(result_obj.get("summary") or result_obj.get("reply_text") or "已处理")[:60]
                _bubble_status(conn, f"【队列】{task.get('title','')} 已处理：{tail}", task["id"])
            elif status == "failed":
                _bubble_status(conn, f"【队列】{task.get('title','')} 处理失败：{reason[:60]}", task["id"])
            elif status == "needs_user":
                draft = str(result_obj.get("draft") or "").strip()
                msg = f"{task.get('title','')} 找你：{str(result_obj.get('summary') or '')[:80]}"
                if draft:
                    msg += f"（草稿：{draft[:80]}）"
                _bubble_status(conn, msg, task["id"], source="proactive")
            else:
                _bubble_status(conn, f"【队列】{task.get('title','')} {status}：{str(result_obj.get('summary') or '')[:50]}",
                               task["id"])
            pool_state = {"done": "done", "needs_user": "needs_user", "skipped": "skipped"}.get(status, "assigned")
            conn.execute("UPDATE pool SET state=? WHERE task_id=?", (pool_state, task["id"]))
            conn.commit()
            _after_task_update_thread(conn, task, status, result_obj)
            store.add_event(conn, "worker_done", task["id"], {"status": status, "reason": reason})
            homed = False
            if store.get_setting_bool(conn, "home_after_worker", True):
                homed = pocketmcp_client.phone_home()
                store.add_event(conn, "worker_home", task["id"], {"ok": homed})
            results.append({"id": task["id"], "title": task["title"], "status": status,
                            "result": result_obj, "home": homed})
        return {"ok": True, "processed": len(results), "results": results}
    finally:
        store.release_driver_lease(conn, owner="niji-main")


def once(conn) -> dict:
    """daemon 一轮：poll →（若启用且未暂停）triage → worker。"""
    out: dict = {"poll": poll(conn)}
    if not agent.agent_enabled(conn) or agent.paused(conn):
        out["triage"] = {"skipped": True, "reason": "agent_enabled=0 或 paused"}
        out["worker"] = {"skipped": True, "reason": "agent_enabled=0 或 paused"}
        return out
    if not store.get_setting_bool(conn, "filter_enabled", True):
        out["triage"] = {"skipped": True, "reason": "filter_enabled=0（直通模式，跳过精筛）"}
    elif store.get_setting_bool(conn, "fine_filter_enabled", True):
        out["triage"] = triage(conn)
    out["worker"] = run_worker(conn)
    return out
