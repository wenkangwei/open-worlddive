#!/usr/bin/env python3
"""notify-queue 过期清理（机制已实现，默认不自动启动；仅 `cli.py prune` 手动触发）。

清理规则（阈值均在 settings，可跟 Niji 对话改）：
  1. messages：每会话保留最近 raw_keep_last 条；更早且超过 raw_message_ttl_hours 的删除
  2. 已结束（done/skipped/failed/needs_user）且 last_activity_at 超过 closed_thread_ttl_days
     的 thread：删除 threads 行 + 其 messages / thread_memory
  3. tasks 已结束且 updated_at 超过 task_retention_days：删除
  4. pool 状态 done/skipped/needs_user/filtered_out/archived 且 ingested_at 超过
     task_retention_days：删除
  5. events 超过 event_retention_days：删除
不清理活跃会话（queued/processing/deferred/pending_triage）与 thread_memory。
"""
from __future__ import annotations

from . import store

CLOSED_TASK_STATUSES = ("done", "needs_user", "skipped", "failed")
CLOSED_POOL_STATES = ("done", "needs_user", "skipped", "filtered_out", "archived")


def prune_queue(conn, dry_run: bool = False) -> dict:
    now = store.now_ms()
    raw_ttl_ms = store.get_setting_int(conn, "raw_message_ttl_hours", 72) * 3600 * 1000
    keep_last = max(0, store.get_setting_int(conn, "raw_keep_last", 20))
    closed_thread_days = store.get_setting_int(conn, "closed_thread_ttl_days", 30)
    task_days = store.get_setting_int(conn, "task_retention_days", 14)
    event_days = store.get_setting_int(conn, "event_retention_days", 90)
    raw_cutoff = now - raw_ttl_ms
    thread_cutoff = now - closed_thread_days * 86400 * 1000
    task_cutoff = now - task_days * 86400 * 1000
    event_cutoff = now - event_days * 86400 * 1000

    deleted = {
        "messages_ttl": 0, "threads_expired": 0, "thread_messages": 0, "thread_memory": 0,
        "tasks_expired": 0, "pool_expired": 0, "events_expired": 0,
    }

    # 1) 每会话按 TTL 删旧消息（始终保留最近 keep_last 条）
    for row in conn.execute("SELECT thread_id FROM threads").fetchall():
        tid = row["thread_id"]
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM messages WHERE thread_id=? ORDER BY ts DESC, id DESC", (tid,)
        ).fetchall()]
        keep = set(ids[:keep_last])
        cand = [r["id"] for r in conn.execute(
            "SELECT id FROM messages WHERE thread_id=? AND ts < ?", (tid, raw_cutoff)
        ).fetchall() if r["id"] not in keep]
        deleted["messages_ttl"] += len(cand)
        if cand and not dry_run:
            conn.executemany("DELETE FROM messages WHERE id=?", [(i,) for i in cand])

    # 2) 过期关闭会话：thread + 其 messages/thread_memory
    placeholders = ",".join("?" * len(CLOSED_TASK_STATUSES))
    stale_threads = [r["thread_id"] for r in conn.execute(
        f"SELECT t.thread_id FROM threads t WHERE t.status IN ({placeholders}) "
        f"AND t.last_activity_at < ? AND NOT EXISTS ("
        f"  SELECT 1 FROM tasks k WHERE k.thread_id=t.thread_id AND k.status NOT IN ({placeholders}))",
        (*CLOSED_TASK_STATUSES, thread_cutoff, *CLOSED_TASK_STATUSES),
    ).fetchall()]
    for tid in stale_threads:
        deleted["threads_expired"] += 1
        deleted["thread_messages"] += conn.execute(
            "SELECT COUNT(*) AS n FROM messages WHERE thread_id=?", (tid,)).fetchone()["n"]
        deleted["thread_memory"] += conn.execute(
            "SELECT COUNT(*) AS n FROM thread_memory WHERE thread_id=?", (tid,)).fetchone()["n"]
        if not dry_run:
            conn.execute("DELETE FROM messages WHERE thread_id=?", (tid,))
            conn.execute("DELETE FROM thread_memory WHERE thread_id=?", (tid,))
            conn.execute("DELETE FROM threads WHERE thread_id=?", (tid,))

    # 3) 过期任务
    n = conn.execute(
        f"SELECT COUNT(*) AS n FROM tasks WHERE status IN ({placeholders}) AND updated_at < ?",
        (*CLOSED_TASK_STATUSES, task_cutoff)).fetchone()["n"]
    deleted["tasks_expired"] = n
    if n and not dry_run:
        conn.execute(f"DELETE FROM tasks WHERE status IN ({placeholders}) AND updated_at < ?",
                     (*CLOSED_TASK_STATUSES, task_cutoff))

    # 4) 过期 pool
    ph2 = ",".join("?" * len(CLOSED_POOL_STATES))
    n = conn.execute(
        f"SELECT COUNT(*) AS n FROM pool WHERE state IN ({ph2}) AND ingested_at < ?",
        (*CLOSED_POOL_STATES, task_cutoff)).fetchone()["n"]
    deleted["pool_expired"] = n
    if n and not dry_run:
        conn.execute(f"DELETE FROM pool WHERE state IN ({ph2}) AND ingested_at < ?",
                     (*CLOSED_POOL_STATES, task_cutoff))

    # 5) 过期 events
    n = conn.execute("SELECT COUNT(*) AS n FROM events WHERE ts < ?", (event_cutoff,)).fetchone()["n"]
    deleted["events_expired"] = n
    if n and not dry_run:
        conn.execute("DELETE FROM events WHERE ts < ?", (event_cutoff,))

    if not dry_run:
        conn.commit()
    return {
        "ok": True, "dry_run": bool(dry_run),
        "cutoffs_ms": {"raw_message_ttl_ms": raw_ttl_ms, "closed_thread_ttl_ms": closed_thread_days * 86400 * 1000,
                       "task_retention_ms": task_days * 86400 * 1000, "event_retention_ms": event_days * 86400 * 1000},
        "deleted": deleted,
    }
