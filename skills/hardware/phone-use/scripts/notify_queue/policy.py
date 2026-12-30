#!/usr/bin/env python3
"""召回（Recall）+ 粗筛排序（Coarse filter）：确定性、可解释、零 token。

- 召回：pool 里 state='pooled' 的通知，按 thread_key（联系人/群）聚合成本轮候选会话。
- 粗筛：对候选会话按规则打分；reject 规则（exclude_*/mention_only 未命中）直接过滤；
  通过 threshold 的按分数取 top_k 生成 tasks(pending_triage) 交给 Niji 精筛。
- 每条分数都带 score_detail（命中哪条 rule、加减多少），可用 `why` 查询。
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta

from . import store

BASE_SCORE = 10.0


def _quiet_range(target: str) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """解析 '23:00-08:00' → ((23,0),(8,0))。"""
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$", target or "")
    if not m:
        return None
    h1, m1, h2, m2 = (int(x) for x in m.groups())
    if not (0 <= h1 < 24 and 0 <= m1 < 60 and 0 <= h2 < 24 and 0 <= m2 < 60):
        return None
    return (h1, m1), (h2, m2)


def _in_quiet(now_dt: datetime, target: str) -> bool:
    rng = _quiet_range(target)
    if rng is None:
        return False
    cur = now_dt.hour * 60 + now_dt.minute
    start = rng[0][0] * 60 + rng[0][1]
    end = rng[1][0] * 60 + rng[1][1]
    if start <= end:
        return start <= cur < end
    return cur >= start or cur < end   # 跨午夜


def _tokens(setting: str) -> list[str]:
    return [t.strip() for t in (setting or "").split(",") if t.strip()]


def _rule_matches_app(rule: dict, app: str) -> bool:
    r_app = str(rule.get("app") or "").strip()
    return not r_app or not app or r_app == app


def message_filter_reason(conn, app: str, title: str, text: str) -> str:
    """确定性消息级过滤（直通模式也生效）：app-scoped require_keyword / exclude_keyword。"""
    blob = f"{title or ''} {text or ''}".lower()
    matches = [title or "", text or ""]
    for r in store.list_rules(conn, enabled_only=True):
        if not _rule_matches_app(r, app):
            continue
        kind = r["kind"]
        target = (r["target"] or "").strip()
        if not target:
            continue
        if kind == "exclude_keyword" and target.lower() in blob:
            return f"exclude_keyword:{target}"
        if kind == "require_keyword":
            pats = [x.strip().lower() for x in target.split("|") if x.strip()]
            if pats and not any(p in blob for p in pats):
                return f"require_keyword:{target}"
    return ""


def score_thread(conn, title: str, texts: list[str], now_dt: datetime | None = None,
                 app: str = "") -> dict:
    """对单个会话打分；返回 {score, detail:[...], reject_reason, rejected, auto_reply_allowed}。"""
    now_dt = now_dt or datetime.now()
    rules = store.list_rules(conn, enabled_only=True, app=app)
    title_l = (title or "").lower()
    joined_l = " ".join(texts or []).lower()
    detail: list[dict] = []
    score = BASE_SCORE
    detail.append({"rule": "base", "delta": BASE_SCORE})
    reject_reason = ""
    auto_reply_allowed = False
    quiet_penalty = store.get_setting_float(conn, "quiet_hours_penalty", -20.0)
    markers = _tokens(store.get_setting(conn, "mention_markers"))
    mention_exempts = _tokens(store.get_setting(conn, "mention_only_exempt"))
    mention_exempt = any(t.lower() in title_l for t in mention_exempts if t)

    for r in rules:
        kind = r["kind"]
        target = (r["target"] or "").strip()
        tl = target.lower()
        weight = r["weight"] if r["weight"] is not None else store.DEFAULT_RULE_WEIGHTS.get(kind)
        if kind == "include_contact":
            if tl and tl in title_l:
                w = float(weight if weight is not None else 30.0)
                score += w
                detail.append({"rule": f"include_contact:{target}", "delta": w})
        elif kind == "exclude_contact":
            if tl and tl in title_l:
                reject_reason = f"exclude_contact:{target}"
                detail.append({"rule": f"exclude_contact:{target}", "delta": 0, "reject": True})
                break
        elif kind == "include_keyword":
            if tl and (tl in joined_l):
                w = float(weight if weight is not None else 10.0)
                score += w
                detail.append({"rule": f"include_keyword:{target}", "delta": w})
        elif kind == "exclude_keyword":
            if tl and (tl in joined_l):
                reject_reason = f"exclude_keyword:{target}"
                detail.append({"rule": f"exclude_keyword:{target}", "delta": 0, "reject": True})
                break
        elif kind == "mention_only":
            if (not tl or tl in title_l) and not mention_exempt:
                hit = any(m.lower() in joined_l for m in markers)
                if not hit:
                    reject_reason = f"mention_only:{target or '*'}"
                    detail.append({"rule": f"mention_only:{target or '*'}", "delta": 0, "reject": True})
                    break
                w = float(weight if weight is not None else 15.0)
                score += w
                detail.append({"rule": f"mention_only_hit:{target or '*'}", "delta": w})
            elif (not tl or tl in title_l) and mention_exempt:
                detail.append({"rule": f"mention_only_exempt:{target or '*'}", "delta": 0})
        elif kind == "quiet_hours":
            if _in_quiet(now_dt, target):
                w = float(weight if weight is not None else quiet_penalty)
                score += w
                detail.append({"rule": f"quiet_hours:{target}", "delta": w})
        elif kind == "require_keyword":
            pats = [x.strip().lower() for x in target.split("|") if x.strip()]
            if pats and not any(p in joined_l or p in title_l for p in pats):
                reject_reason = f"require_keyword:{target}"
                detail.append({"rule": f"require_keyword:{target}", "delta": 0, "reject": True})
                break
            detail.append({"rule": f"require_keyword_hit:{target}", "delta": 0})
        elif kind == "auto_reply_contact":
            if tl and tl in title_l:
                auto_reply_allowed = True
                detail.append({"rule": f"auto_reply_contact:{target}", "delta": 0})

    if len(texts) > 1 and not reject_reason:
        w = min(len(texts) - 1, 5) * 2.0
        score += w
        detail.append({"rule": f"burst:{len(texts)}条", "delta": w})

    return {
        "score": round(score, 1),
        "detail": detail,
        "rejected": bool(reject_reason),
        "reject_reason": reject_reason,
        "auto_reply_allowed": auto_reply_allowed,
    }


def build_summary(items: list[dict], max_chars: int = 800) -> str:
    lines: list[str] = []
    for it in items:
        ts = it.get("post_time") or 0
        try:
            hm = time.strftime("%H:%M", time.localtime(ts / 1000)) if ts else "--:--"
        except (ValueError, OSError, OverflowError):
            hm = "--:--"
        text = (it.get("text") or it.get("big_text") or "").replace("\n", " ").strip()
        lines.append(f"[{hm}] {text}")
    out = "\n".join(lines)
    if max_chars > 0 and len(out) > max_chars:
        out = out[: max_chars - 1] + "…"
    return out


def recall_and_coarse(conn, now_dt: datetime | None = None) -> dict:
    """一轮召回 + 粗筛：pooled → tasks(pending_triage) 或 filtered_out / 留在 pooled。"""
    now_dt = now_dt or datetime.now()
    now = store.now_ms()
    threshold = store.get_setting_float(conn, "threshold", 10.0)
    top_k = max(1, store.get_setting_int(conn, "top_k", 5))
    summary_max = store.get_setting_int(conn, "summary_max_chars", 800)

    rows = conn.execute(
        "SELECT * FROM pool WHERE state='pooled' ORDER BY post_time ASC, id ASC LIMIT 500"
    ).fetchall()
    if not rows:
        return {"candidates": 0, "tasks_created": 0, "tasks_merged": 0,
                "filtered_out": 0, "left_pooled": 0, "top": []}

    threads: dict[str, dict] = {}
    for r in rows:
        tk = r["thread_key"]
        row_app = r["app"] if "app" in r.keys() and r["app"] else ""
        if not row_app and r["thread_id"] and ":" in r["thread_id"]:
            row_app = r["thread_id"].split(":", 1)[0]
        th = threads.setdefault(tk, {"thread_key": tk, "app": row_app,
                                     "thread_id": r["thread_id"] or store.thread_id_for(row_app or "wechat", tk),
                                     "title": r["title"] or "", "items": []})
        th["items"].append(store.row_to_dict(r))
        if not th["title"] and r["title"]:
            th["title"] = r["title"]
        if not th.get("app") and row_app:
            th["app"] = row_app
        if not th.get("thread_id"):
            th["thread_id"] = r["thread_id"] or store.thread_id_for(row_app or "wechat", tk)

    passed: list[dict] = []
    rejected = 0
    for tk, th in threads.items():
        texts = [(it.get("text") or it.get("big_text") or "") for it in th["items"]]
        res = score_thread(conn, th["title"], texts, now_dt=now_dt, app=th.get("app", ""))
        th.update(res)
        detail_json = json.dumps(res["detail"], ensure_ascii=False)
        if res["rejected"] or res["score"] < threshold:
            reason = res["reject_reason"] or f"score {res['score']} < threshold {threshold}"
            ids = [it["id"] for it in th["items"]]
            conn.executemany(
                "UPDATE pool SET state='filtered_out', filter_reason=?, score=?, score_detail=? "
                "WHERE id=?", [(reason, res["score"], detail_json, i) for i in ids],
            )
            rejected += len(ids)
            store.add_event(conn, "coarse_reject", th["items"][-1]["id"],
                            {"thread": th["title"], "reason": reason, "score": res["score"]})
        else:
            passed.append(th)
    conn.commit()

    passed.sort(key=lambda t: (-t["score"], -max(it["post_time"] or 0 for it in t["items"])))
    selected = passed[:top_k]
    left_pooled_ids: list[int] = []
    for th in passed[top_k:]:
        # 通过粗筛但超出本轮 top_k：留在池子，下一轮再召回（同时记录分数便于观察）
        detail_json = json.dumps(th["detail"], ensure_ascii=False)
        for it in th["items"]:
            conn.execute("UPDATE pool SET score=?, score_detail=? WHERE id=?",
                         (th["score"], detail_json, it["id"]))
            left_pooled_ids.append(it["id"])
    conn.commit()

    tasks_created = 0
    tasks_merged = 0
    for th in selected:
        items = th["items"]
        ids = [it["id"] for it in items]
        detail_json = json.dumps(th["detail"], ensure_ascii=False)
        summary = build_summary(items, summary_max)
        existing = conn.execute(
            "SELECT * FROM tasks WHERE thread_key=? AND status IN ('pending_triage','queued','deferred') "
            "ORDER BY id DESC LIMIT 1", (th["thread_key"],)
        ).fetchone()
        if existing:
            old_ids = json.loads(existing["item_ids"] or "[]")
            merged_ids = old_ids + [i for i in ids if i not in old_ids]
            old_summary = existing["summary"] or ""
            summary = (old_summary + "\n" + summary).strip()[-summary_max:] if old_summary else summary
            # 合并时用最新消息数与最高分
            conn.execute(
                "UPDATE tasks SET thread_id=?, item_ids=?, summary=?, msg_count=?, score=?, score_detail=?, updated_at=? "
                "WHERE id=?",
                (th["thread_id"], json.dumps(merged_ids), summary, len(merged_ids),
                 max(float(existing["score"]), th["score"]), detail_json, now, existing["id"]),
            )
            task_id = existing["id"]
            tasks_merged += 1
        else:
            cur = conn.execute(
                "INSERT INTO tasks(thread_key, thread_id, title, item_ids, summary, msg_count, score, score_detail, "
                "status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending_triage', ?, ?)",
                (th["thread_key"], th["thread_id"], th["title"], json.dumps(ids), summary, len(ids),
                 th["score"], detail_json, now, now),
            )
            task_id = cur.lastrowid
            tasks_created += 1
        conn.execute(
            f"UPDATE pool SET task_id=?, state='assigned', score=?, score_detail=? "
            f"WHERE id IN ({','.join('?' * len(ids))})",
            [task_id, th["score"], detail_json, *ids],
        )
        store.add_event(conn, "coarse_pass", task_id,
                        {"thread": th["title"], "score": th["score"], "items": len(ids),
                         "merged": bool(existing)})
    conn.commit()

    return {
        "candidates": len(threads),
        "tasks_created": tasks_created,
        "tasks_merged": tasks_merged,
        "filtered_out": rejected,
        "left_pooled": len(left_pooled_ids),
        "top": [{"thread": t["title"], "score": t["score"], "items": len(t["items"])}
                for t in selected],
    }


def direct_enqueue(conn) -> dict:
    """filter_enabled=0 直通模式：池子里 pooled 的通知不经粗筛/精筛，按会话合并直接 queued。"""
    now = store.now_ms()
    summary_max = store.get_setting_int(conn, "summary_max_chars", 800)
    detail_json = json.dumps([{"rule": "filter_bypass", "delta": 0}], ensure_ascii=False)
    # 关闭过滤后，积压的 pending_triage 也直接提升为 queued
    promoted = conn.execute(
        "UPDATE tasks SET status='queued', reason='direct_enqueue: filter bypassed', updated_at=? "
        "WHERE status='pending_triage'", (now,),
    ).rowcount
    rows = conn.execute(
        "SELECT * FROM pool WHERE state='pooled' ORDER BY post_time ASC, id ASC LIMIT 500"
    ).fetchall()
    threads: dict[str, dict] = {}
    for r in rows:
        tk = r["thread_key"]
        th = threads.setdefault(tk, {"thread_key": tk, "thread_id": r["thread_id"] or store.thread_id_for("wechat", tk),
                                     "title": r["title"] or "", "items": []})
        th["items"].append(store.row_to_dict(r))
        if not th["title"] and r["title"]:
            th["title"] = r["title"]
        if not th.get("thread_id"):
            th["thread_id"] = r["thread_id"] or store.thread_id_for("wechat", tk)
    created = merged = 0
    for tk, th in threads.items():
        # 同会话正在处理中：留池等下轮，避免并发重复回复
        if conn.execute("SELECT 1 FROM tasks WHERE thread_key=? AND status='processing' LIMIT 1",
                        (tk,)).fetchone():
            continue
        items = th["items"]
        ids = [it["id"] for it in items]
        summary = build_summary(items, summary_max)
        existing = conn.execute(
            "SELECT * FROM tasks WHERE thread_key=? AND status IN ('pending_triage','queued','deferred') "
            "ORDER BY id DESC LIMIT 1", (tk,)
        ).fetchone()
        if existing:
            old_ids = json.loads(existing["item_ids"] or "[]")
            merged_ids = old_ids + [i for i in ids if i not in old_ids]
            old_summary = existing["summary"] or ""
            summary = (old_summary + "\n" + summary).strip()[-summary_max:] if old_summary else summary
            conn.execute(
                "UPDATE tasks SET thread_id=?, status='queued', item_ids=?, summary=?, msg_count=?, "
                "score=0, score_detail=?, reason='direct_enqueue: filter bypassed', updated_at=? WHERE id=?",
                (th["thread_id"], json.dumps(merged_ids), summary, len(merged_ids), detail_json, now, existing["id"]),
            )
            task_id = existing["id"]
            merged += 1
        else:
            cur = conn.execute(
                "INSERT INTO tasks(thread_key, thread_id, title, item_ids, summary, msg_count, score, score_detail, "
                "status, reason, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 0, ?, 'queued', "
                "'direct_enqueue: filter bypassed', ?, ?)",
                (tk, th["thread_id"], th["title"], json.dumps(ids), summary, len(ids), detail_json, now, now),
            )
            task_id = cur.lastrowid
            created += 1
        conn.execute(
            f"UPDATE pool SET task_id=?, state='assigned', score=0, score_detail=?, filter_reason='' "
            f"WHERE id IN ({','.join('?' * len(ids))})",
            [task_id, detail_json, *ids],
        )
        store.add_event(conn, "direct_pass", task_id, {"thread": th["title"], "items": len(ids),
                                                       "merged": bool(existing)})
    conn.commit()
    return {"direct": True, "candidates": len(threads), "tasks_created": created,
            "tasks_merged": merged, "promoted": promoted, "filtered_out": 0, "left_pooled": 0,
            "top": [{"thread": th["title"], "score": 0, "items": len(th["items"])}
                    for th in threads.values()]}
