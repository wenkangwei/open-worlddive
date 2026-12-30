#!/usr/bin/env python3
"""notify-queue 自测：临时 DB + 本地 stub HTTP（假 PocketMCP / 假 bridge），不碰手机不烧 token。

运行：python3 skills/hardware/phone-use/scripts/notify_queue/selftest.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from notify_queue import agent, pipeline, pocketmcp_client, policy, store  # noqa: E402

STATE = {"notifications": [], "replies": [], "prompts": [],
         "sessions_created": 0, "chat_sessions": [], "busy_sessions": [], "last_skill": "",
         "expressions": [], "bubble_messages": []}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # quiet
        pass

    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/v1/sessions":
            return self._json({"sessions": [
                {"id": "niji-main-test", "title": "Niji Phone",
                 "updated_at": "2026-12-19T20:00:00+08:00", "turns": 3},
                {"id": "niji-work-test", "title": "Niji Work",
                 "updated_at": "2026-12-19T20:00:00+08:00", "turns": 0}]})
        if self.path == "/v1/busy":
            return self._json({"sessions": STATE["busy_sessions"]})
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
        if self.path.endswith("/mcp"):
            if body.get("method") == "tools/call":
                name = (body.get("params") or {}).get("name")
                if name == "notifications":
                    payload = {"action": "list", "count": len(STATE["notifications"]),
                               "notifications": STATE["notifications"]}
                    return self._json({"jsonrpc": "2.0", "id": body.get("id"), "result": {
                        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}})
                if name == "bubble_expression":
                    expr = ((body.get("params") or {}).get("arguments") or {}).get("expression", "")
                    STATE["expressions"].append(str(expr))
                    return self._json({"jsonrpc": "2.0", "id": body.get("id"), "result": {
                        "content": [{"type": "text", "text": json.dumps({"success": True, "expression": expr})}]}})
                if name == "bubble_chat":
                    txt = ((body.get("params") or {}).get("arguments") or {}).get("text", "")
                    STATE["bubble_messages"].append(str(txt))
                    return self._json({"jsonrpc": "2.0", "id": body.get("id"), "result": {
                        "content": [{"type": "text", "text": json.dumps({"action": "reply", "delivered": True})}]}})
            return self._json({"jsonrpc": "2.0", "id": body.get("id"),
                               "error": {"code": -32601, "message": "unknown"}})
        if self.path == "/v1/sessions":
            STATE["sessions_created"] += 1
            return self._json({"id": f"niji-selftest-{STATE['sessions_created']}",
                               "title": body.get("title", "")})
        if self.path == "/v1/chat":
            prompt = str(body.get("text") or "")
            STATE["prompts"].append(prompt)
            STATE["chat_sessions"].append(body.get("session_id"))
            STATE["last_skill"] = str(body.get("skill") or "")
            reply = STATE["replies"].pop(0) if STATE["replies"] else "{}"
            return self._json({"session_id": body.get("session_id"), "text": reply})
        return self._json({"error": "not found"}, 404)


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print(f"PASS: {msg}")


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    with tempfile.TemporaryDirectory(prefix="nq_test_") as td:
        db = Path(td) / "queue.sqlite"
        os.environ["NOTIFY_QUEUE_DB"] = str(db)
        os.environ["POCKETMCP_URL"] = base + "/mcp"
        os.environ["POCKETMCP_KEY"] = "test-key"
        os.environ["NIJI_BRIDGE_URL"] = base
        os.environ["NIJI_BRIDGE_TOKEN"] = "test-token"
        pocketmcp_client._ACTIVE[0] = None

        conn = store.connect(db)
        store.set_setting(conn, "initial_lookback_s", 3600)
        now = store.now_ms()

        # ---- 规则 ----
        store.add_rule(conn, "include_contact", "Alex")
        store.add_rule(conn, "exclude_keyword", "广告")
        store.add_rule(conn, "mention_only", "项目群")

        STATE["notifications"] = [
            {"action": "posted", "package_name": "com.tencent.mm", "key": "k-alex-1",
             "title": "Alex", "text": "晚上一起吃饭吗", "post_time": now - 5000},
            {"action": "posted", "package_name": "com.tencent.mm", "key": "k-ad-1",
             "title": "广告群", "text": "限时广告优惠", "post_time": now - 4000},
            {"action": "posted", "package_name": "com.tencent.mm", "key": "k-proj-1",
             "title": "项目群", "text": "明天开会", "post_time": now - 3000},
            {"action": "posted", "package_name": "com.android.systemui", "key": "k-sys-1",
             "title": "系统", "text": "电量低", "post_time": now - 2000},
        ]

        r1 = pipeline.poll(conn)
        check(r1["ok"] and r1["new"] == 3 and r1["ignored_pkg"] == 1,
              "poll 入池：只收微信 3 条，非微信忽略")
        check(r1["recall"]["tasks_created"] == 1 and r1["recall"]["filtered_out"] == 2,
              "粗筛：Alex 通过建任务；广告群(exclude_keyword)/项目群(mention_only) 被过滤")
        task1 = store.row_to_dict(conn.execute("SELECT * FROM tasks WHERE id=1").fetchone())
        check(task1["title"] == "Alex" and task1["score"] == 40.0 and task1["status"] == "pending_triage",
              "打分可解释：base 10 + include_contact 30 = 40")
        ad = conn.execute("SELECT * FROM pool WHERE title='广告群'").fetchone()
        check(ad["state"] == "filtered_out" and "exclude_keyword" in ad["filter_reason"],
              "被过滤项保留原因")
        proj = conn.execute("SELECT * FROM pool WHERE title='项目群'").fetchone()
        check("mention_only" in proj["filter_reason"], "mention_only 未命中过滤")

        # ---- 幂等去重 ----
        r2 = pipeline.poll(conn)
        check(r2["new"] == 0 and r2["duplicates"] == 3 and r2["recall"]["candidates"] == 0,
              "重复轮询不重复入池/建任务")

        # ---- removed 事件只标记不新入池 ----
        STATE["notifications"].append({
            "action": "removed", "package_name": "com.tencent.mm",
            "key": "k-alex-1", "title": "Alex", "text": "", "post_time": now - 1000})
        r3 = pipeline.poll(conn)
        check(r3["removed_marked"] == 1 and r3["new"] == 0, "removed 事件标记 removed=1")
        alex_item = conn.execute("SELECT removed FROM pool WHERE notif_key='k-alex-1'").fetchone()
        check(alex_item["removed"] == 1, "已读/清理通知仍保留记录（removed 标记）")

        # ---- mention_only 命中 → 通过；同会话合并进 pending task ----
        STATE["notifications"].append({
            "action": "posted", "package_name": "com.tencent.mm", "key": "k-proj-2",
            "title": "项目群", "text": "[有人@我] 看下方案", "post_time": now + 1000})
        r4 = pipeline.poll(conn)
        check(r4["recall"]["tasks_created"] == 1, "mention_only 命中放行")
        t2 = store.row_to_dict(conn.execute("SELECT * FROM tasks WHERE title='项目群'").fetchone())
        check(t2["score"] == 25.0, "mention_only 命中 +15（10+15=25）")
        STATE["notifications"].append({
            "action": "posted", "package_name": "com.tencent.mm", "key": "k-alex-2",
            "title": "Alex", "text": "你几点下班", "post_time": now + 2000})
        r5 = pipeline.poll(conn)
        check(r5["recall"]["tasks_merged"] == 1, "同会话新消息合并到现有 pending 任务")
        t1 = store.row_to_dict(conn.execute("SELECT * FROM tasks WHERE id=1").fetchone())
        check(t1["msg_count"] == 2 and len(json.loads(t1["item_ids"])) == 2, "合并 2 条消息")

        # ---- 静默时段 / include_keyword 打分 ----
        rh = store.add_rule(conn, "quiet_hours", "00:00-23:59")
        sc = policy.score_thread(conn, "路人", ["hi"], now_dt=datetime(2026, 1, 1, 23, 0))
        check(sc["score"] == -10.0, "quiet_hours 扣 20 分（10-20=-10）")
        store.remove_rule(conn, rh["id"])
        rk = store.add_rule(conn, "include_keyword", "约会")
        sc2 = policy.score_thread(conn, "路人", ["今晚有约会"], now_dt=datetime(2026, 1, 1, 12, 0))
        check(sc2["score"] == 20.0, "include_keyword +10")
        store.remove_rule(conn, rk["id"])
        rmo = store.add_rule(conn, "mention_only", "", app="wechat")
        store.set_setting(conn, "mention_only_exempt", "Alex")
        sc_awk = policy.score_thread(conn, "Alex", ["在吗"], app="wechat")
        check(not sc_awk["rejected"], "mention_only_exempt 白名单私聊免@")
        sc_grp = policy.score_thread(conn, "随便群", ["闲聊"], app="wechat")
        check(sc_grp["rejected"] and "mention_only" in sc_grp["reject_reason"],
              "全局 mention_only 拦截未提及群聊")
        store.remove_rule(conn, rmo["id"])
        store.set_setting(conn, "mention_only_exempt", "")

        # ---- agent_enabled=0 时 triage/worker 跳过 ----
        check(pipeline.triage(conn).get("skipped") is True, "agent_enabled=0 时 triage 跳过")
        check(pipeline.run_worker(conn).get("skipped") is True, "agent_enabled=0 时 run 跳过")

        # ---- Niji 精筛 ----
        store.set_setting(conn, "agent_enabled", "1")
        STATE["replies"] = [json.dumps([
            {"id": 1, "decision": "select", "reason": "Alex 直接提问"},
            {"id": 2, "decision": "defer", "reason": "群消息稍后"},
        ], ensure_ascii=False)]
        rt = pipeline.triage(conn)
        check(rt["ok"] and rt["selected"] == 1 and rt["deferred"] == 1 and not rt["fallback"],
              "精筛：select 1 / defer 1")
        check(conn.execute("SELECT status FROM tasks WHERE id=1").fetchone()[0] == "queued",
              "select → queued")
        check(conn.execute("SELECT status FROM tasks WHERE id=2").fetchone()[0] == "deferred",
              "defer → deferred")
        check("通知队列·精筛" in STATE["prompts"][-1], "精筛 prompt 已发给 bridge")

        # ---- 精筛失败兜底 ----
        conn.execute("UPDATE tasks SET status='pending_triage' WHERE id=2")
        conn.commit()
        STATE["replies"] = ["这不是 JSON"]
        rt2 = pipeline.triage(conn)
        check(rt2["fallback"] is True and rt2["selected"] == 1, "精筛解析失败兜底按分 select")

        # ---- worker 处理（默认不自动发送 → needs_user） ----
        STATE["replies"] = [json.dumps({
            "status": "needs_user", "reply_sent": False,
            "draft": "好呀，六点见？", "summary": "Alex 约晚饭，草稿待确认",
        }, ensure_ascii=False)]
        rw = pipeline.run_worker(conn)
        check(rw["ok"] and rw["processed"] == 1, "worker 串行处理 1 条")
        t1 = store.row_to_dict(conn.execute("SELECT * FROM tasks WHERE id=1").fetchone())
        check(t1["status"] == "needs_user", "worker 结果 → needs_user")
        res = json.loads(t1["result"])
        check(res["draft"] == "好呀，六点见？", "草稿写入 result")
        check("不允许自动发送" in STATE["prompts"][-1], "默认策略禁止自动发微信")

        # ---- 自动回复白名单策略 ----
        store.set_setting(conn, "auto_reply_enabled", "1")
        ar = store.add_rule(conn, "auto_reply_contact", "Alex")
        check(pipeline._can_auto_reply(conn, t1) is True, "auto_reply_contact + 开关 → 允许自动回复")
        check("允许自动回复" in pipeline.worker_prompt(conn, t1), "worker prompt 切到允许自动回复")
        store.remove_rule(conn, ar["id"])

        # ---- 专用会话轮换 / 重置 ----
        worker_sid = store.get_setting(conn, "agent_session_worker")
        store.set_setting(conn, "agent_session_max_calls", "2")
        agent.reset_session(conn, "triage", reason="test")
        check(store.get_setting(conn, "agent_session_triage") == "", "session reset 清空 session id")
        STATE["replies"] = ["r1", "r2", "r3"]
        agent.call_agent(conn, "triage", "c1")
        sid1 = store.get_setting(conn, "agent_session_triage")
        agent.call_agent(conn, "triage", "c2")
        sid2 = store.get_setting(conn, "agent_session_triage")
        agent.call_agent(conn, "triage", "c3")
        sid3 = store.get_setting(conn, "agent_session_triage")
        check(sid1 and sid1 == sid2 and sid3 and sid3 != sid2,
              "达到 agent_session_max_calls 后自动轮换新会话")
        check(store.get_setting_int(conn, "agent_session_triage_calls", 0) == 1,
              "轮换后调用计数重新从 1 开始")
        rot = conn.execute(
            "SELECT COUNT(*) AS n FROM events WHERE kind='agent_session_rotated'"
        ).fetchone()["n"]
        check(rot == 1, "会话轮换事件留痕")
        check(store.get_setting(conn, "agent_session_worker") == worker_sid,
              "triage 轮换不影响 worker 专用会话")
        check(sid1 == f"niji-selftest-{STATE['sessions_created'] - 1}",
              "轮到新会话时确实调用了新建会话接口")
        store.set_setting(conn, "agent_session_max_calls", "0")
        STATE["replies"] = ["r4", "r5", "r6"]
        agent.call_agent(conn, "triage", "c4")
        agent.call_agent(conn, "triage", "c5")
        agent.call_agent(conn, "triage", "c6")
        check(store.get_setting(conn, "agent_session_triage") == sid3,
              "agent_session_max_calls=0 时不轮换")

        # ---- CLI 冒烟 + 规则/控制命令 ----
        env = {**os.environ}
        cli = str(HERE / "cli.py")

        def run_cli(*argv):
            cp = subprocess.run([sys.executable, cli, *argv], capture_output=True, text=True,
                                env={**env, "NOTIFY_QUEUE_DB": str(db)}, timeout=30)
            try:
                data = json.loads(cp.stdout.strip().splitlines()[-1])
            except Exception:
                raise AssertionError(f"CLI {argv} 非 JSON 输出: {cp.stdout[:200]} {cp.stderr[:200]}")
            return cp.returncode, data

        rc, st = run_cli("status")
        check(rc == 0 and st["ok"] and st["pool"].get("done", 0) == 0
              and st["tasks"].get("needs_user") == 1, "CLI status 汇总正确")
        check(st["sessions"]["triage"]["id"] == sid3 and st["sessions"]["worker"]["id"] == worker_sid,
              "CLI status 展示专用会话 id")
        rc, sr = run_cli("session-reset", "--kind", "triage")
        check(rc == 0 and sr["ok"] and sr["reset"][0]["old"] == sid3, "CLI session-reset")
        check(store.get_setting(conn, "agent_session_triage") == "",
              "CLI session-reset 生效（下次调用新建会话）")
        rc, rr = run_cli("rule-add", "--kind", "include_keyword", "--target", "约饭")
        check(rc == 0 and rr["ok"] and rr["rule"]["kind"] == "include_keyword", "CLI rule-add")
        rc, rl = run_cli("rules")
        check(rc == 0 and any(r["target"] == "约饭" for r in rl["rules"]), "CLI rules 列出新规则")
        rc, _ = run_cli("rule-remove", "--id", str(rr["rule"]["id"]))
        check(rc == 0, "CLI rule-remove")
        rc, sk = run_cli("skip", "1", "--reason", "我自己回")
        check(rc == 0 and sk["task"]["status"] == "skipped", "CLI skip")
        rc, rq = run_cli("requeue", "1")
        check(rc == 0 and rq["task"]["status"] == "pending_triage", "CLI requeue")
        rc, ap_ = run_cli("approve", "1")
        check(rc == 0 and ap_["task"]["status"] == "queued", "CLI approve")
        rc, cf = run_cli("config", "set", "paused", "1")
        check(rc == 0 and cf["value"] == "1", "CLI config set")
        rc, bad = run_cli("config", "set", "nonexistent_key", "1")
        check(rc == 1 and bad["ok"] is False, "CLI 拒绝未知配置项")
        rc, why = run_cli("why", "1")
        check(rc == 0 and why["score"] == 40.0 and why["detail"][0]["rule"] == "base",
              "CLI why 返回可解释打分")
        rc, ts = run_cli("tasks", "--status", "queued")
        check(rc == 0 and ts["count"] == 2, "CLI tasks 过滤")
        rc, pl = run_cli("pool", "--state", "filtered_out")
        check(rc == 0 and pl["count"] == 2, "CLI pool 过滤")
        rc, pr = run_cli("poll")
        check(rc == 0 and pr["ok"] and pr["new"] == 0, "CLI poll")
        conn.close()

        # ---- 直通模式：filter_enabled=0，入池直接 queued → worker 直接回复 ----
        db2 = Path(td) / "queue_direct.sqlite"
        conn2 = store.connect(db2)
        store.set_setting(conn2, "filter_enabled", "0")
        store.set_setting(conn2, "agent_enabled", "1")
        store.set_setting(conn2, "auto_reply_enabled", "1")
        store.set_setting(conn2, "auto_reply_all", "1")
        now3 = store.now_ms()
        STATE["notifications"] = [
            {"action": "posted", "package_name": "com.tencent.mm", "key": "k-direct-1",
             "title": "新朋友", "text": "hello", "post_time": now3 - 1000},
        ]
        rd = pipeline.poll(conn2)
        check(rd["ok"] and rd["recall"].get("direct") is True and rd["recall"]["tasks_created"] == 1,
              "filter_enabled=0：入池直通建任务（跳过规则拒绝）")
        dtask = store.row_to_dict(conn2.execute("SELECT * FROM tasks ORDER BY id DESC LIMIT 1").fetchone())
        check(dtask["status"] == "queued" and dtask["title"] == "新朋友",
              "直通任务直接 queued（不经过 pending_triage/精筛）")
        check(pipeline.triage(conn2).get("skipped") is True, "直通模式 triage 跳过")
        direct_prompt = pipeline.worker_prompt(conn2, dtask)
        check("【本会话上下文】" in direct_prompt and "thread_id=wechat:新朋友" in direct_prompt
              and "hello" in direct_prompt, "worker prompt 注入本会话上下文")
        STATE["replies"] = [json.dumps({
            "status": "done", "reply_sent": True, "summary": "已回复 hello",
            "reply_text": "你好呀", "thread_summary": "新朋友：打招呼；已回复你好呀；无未完成事项",
            "memory_notes": ["新朋友喜欢打招呼"],
        }, ensure_ascii=False)]
        rdw = pipeline.run_worker(conn2)
        check(rdw["ok"] and rdw["processed"] == 1 and rdw["results"][0]["status"] == "done",
              "直通 worker 直接处理")
        check("允许自动回复" in STATE["prompts"][-1] and "过滤：关闭" in STATE["prompts"][-1],
              "直通+auto_reply_all：worker prompt 允许自动回复")
        check("thinking" in STATE["expressions"] and "happy" in STATE["expressions"],
              "worker 状态联动气泡表情（thinking→happy）")
        th_new = store.row_to_dict(conn2.execute(
            "SELECT * FROM threads WHERE thread_id='wechat:新朋友'").fetchone())
        check(th_new and th_new["status"] == "done" and "打招呼" in th_new["summary"],
              "worker 结束回写 thread 摘要/状态")
        check(store.get_setting(conn2, "niji_work_session_id") == "niji-work-test"
              and STATE["chat_sessions"][-1] == "niji-work-test"
              and STATE["last_skill"] == "business/niji-studio/inbox-reply",
              "worker 走独立 Niji Work 会话并注入 inbox-reply SOP skill")
        check(any("【队列】收到" in m for m in STATE["bubble_messages"])
              and any("已处理" in m for m in STATE["bubble_messages"]),
              "worker 状态消息写入手机 App ChatHub（开始/完成）")
        msgs = [store.row_to_dict(r) for r in conn2.execute(
            "SELECT direction, sender, text FROM messages WHERE thread_id='wechat:新朋友' ORDER BY id").fetchall()]
        check([m["direction"] for m in msgs] == ["in", "out"] and msgs[1]["text"] == "你好呀",
              "messages 记录入站+出站回复原文")
        mem = [store.row_to_dict(r)["note"] for r in conn2.execute(
            "SELECT note FROM thread_memory WHERE thread_id='wechat:新朋友'").fetchall()]
        check("新朋友喜欢打招呼" in mem, "memory_notes 写入 thread_memory")
        ctx = store.thread_context(conn2, "wechat:新朋友", limit=10)
        check("打招呼" in ctx["summary"] and len(ctx["messages"]) >= 2,
              "thread_context 带摘要+消息")

        # ---- 跨会话隔离：另一会话内容不进本会话 prompt；各自独立会话 id ----
        st2 = store.now_ms()
        STATE["notifications"] = [
            {"action": "posted", "package_name": "com.tencent.mm", "key": "k-other-1",
             "title": "别人", "text": "秘密消息XYZ", "post_time": st2 + 1000},
        ]
        rd3 = pipeline.poll(conn2)
        check(rd3["recall"].get("direct") is True and rd3["recall"]["tasks_created"] == 1,
              "第二会话入池直通")
        t_other = store.row_to_dict(conn2.execute(
            "SELECT * FROM tasks WHERE title='别人' ORDER BY id DESC LIMIT 1").fetchone())
        other_prompt = pipeline.worker_prompt(conn2, t_other)
        check("秘密消息XYZ" in other_prompt and "【本会话上下文】" in other_prompt
              and "thread_id=wechat:别人" in other_prompt, "其他会话 prompt 只含本会话上下文")
        check("秘密消息XYZ" not in direct_prompt, "前一会话 prompt 不含其他会话消息")
        STATE["replies"] = [json.dumps({"status": "done", "reply_sent": False,
                                        "summary": "ok"}, ensure_ascii=False)]
        pipeline.run_worker(conn2)
        check(STATE["chat_sessions"][-1] == "niji-work-test"
              and "thread_id=wechat:别人" in STATE["prompts"][-1],
              "不同 thread 共用 Niji Work 会话（单一驾驶员），上下文按 thread 注入")
        # 直通模式下 pending_triage 会被提升 queued
        cur = conn2.execute(
            "INSERT INTO tasks(thread_key,title,item_ids,summary,msg_count,score,status,created_at,updated_at) "
            "VALUES ('x','X','[]','',1,0,'pending_triage',?,?)", (now3, now3))
        conn2.commit()
        conn2.execute("INSERT INTO pool(fp,thread_key,title,text,post_time,ingested_at,state) "
                      "VALUES ('fp-x','x','X','hi',?,?,'pooled')", (now3, now3))
        conn2.commit()
        rd2 = pipeline.poll(conn2)
        check(rd2["recall"].get("promoted", 0) == 1, "直通模式提升已有 pending_triage → queued")

        # ---- 手机控制租约 + 主会话忙时让出 ----
        l1 = store.acquire_driver_lease(conn2, "other-owner")
        l2 = store.acquire_driver_lease(conn2, "niji-main")
        check(l1.get("ok") is True and l2.get("ok") is False,
              "driver_lease：他人持有时 niji-main 抢不到")
        store.release_driver_lease(conn2, owner="other-owner")
        l3 = store.acquire_driver_lease(conn2, "niji-main")
        check(l3.get("ok") is True, "driver_lease：释放后可获取")
        store.release_driver_lease(conn2, owner="niji-main")
        STATE["notifications"] = [
            {"action": "posted", "package_name": "com.tencent.mm", "key": "k-busy-1",
             "title": "忙测试", "text": "hello busy", "post_time": st2 + 9000},
        ]
        rb = pipeline.poll(conn2)
        check(rb["recall"].get("tasks_created") == 1, "新会话任务入队 queued")
        STATE["busy_sessions"] = ["niji-work-test"]
        rbusy = pipeline.run_worker(conn2)
        tbusy = store.row_to_dict(conn2.execute(
            "SELECT * FROM tasks WHERE title='忙测试' ORDER BY id DESC LIMIT 1").fetchone())
        check(rbusy.get("busy") is True and rbusy.get("processed") == 0 and tbusy["status"] == "queued",
              "Niji 主会话忙时任务保持 queued 不丢")
        STATE["busy_sessions"] = []
        STATE["replies"] = [json.dumps({"status": "done", "reply_sent": False, "summary": "ok"},
                                        ensure_ascii=False)]
        rnext = pipeline.run_worker(conn2)
        check(rnext.get("processed") == 1 and rnext.get("busy") is not True,
              "主会话空闲后 queued 任务恢复处理")
        check(store.get_driver_lease(conn2) is None, "worker 结束后释放 driver_lease")
        conn2.close()

        # ---- 过期清理机制（prune 默认不自动启动；这里手动 dry-run/apply 验证） ----
        from notify_queue import prune as prune_mod
        db3 = Path(td) / "queue_prune.sqlite"
        conn3 = store.connect(db3)
        store.set_setting(conn3, "raw_message_ttl_hours", "1")
        store.set_setting(conn3, "raw_keep_last", "2")
        store.set_setting(conn3, "closed_thread_ttl_days", "5")
        store.set_setting(conn3, "task_retention_days", "5")
        store.set_setting(conn3, "event_retention_days", "5")
        old_ts = store.now_ms() - 10 * 86400 * 1000
        store.upsert_thread(conn3, "wechat:old", "wechat", "old", "Old", status="done", ts=old_ts)
        for i in range(3):
            store.add_message(conn3, "wechat:old", "in", "Old", f"m{i}", old_ts + i, f"fp-old-{i}")
        store.add_thread_memory(conn3, "wechat:old", "旧记忆")
        cur = conn3.execute(
            "INSERT INTO tasks(thread_key, thread_id, title, item_ids, summary, msg_count, score, status, "
            "created_at, updated_at) VALUES ('old','wechat:old','Old','[]','',1,0,'done',?,?)",
            (old_ts, old_ts))
        conn3.execute("INSERT INTO pool(fp, thread_key, app, thread_id, title, text, post_time, ingested_at, "
                      "state) VALUES ('fp-old-pool','old','wechat','wechat:old','Old','m0',?,?,'done')",
                      (old_ts, old_ts))
        conn3.execute("INSERT INTO events(ts, kind, detail) VALUES (?, 'test', 'x')", (old_ts,))
        conn3.commit()
        dry = prune_mod.prune_queue(conn3, dry_run=True)
        check(dry["dry_run"] is True and dry["deleted"]["messages_ttl"] == 1
              and dry["deleted"]["threads_expired"] == 1 and dry["deleted"]["tasks_expired"] == 1
              and dry["deleted"]["pool_expired"] == 1 and dry["deleted"]["events_expired"] == 1,
              "prune dry-run 统计正确（不实际删）")
        check(conn3.execute("SELECT COUNT(*) AS n FROM messages WHERE thread_id='wechat:old'").fetchone()["n"] == 3,
              "prune dry-run 不改数据")
        # 保留最近 2 条：先单独跑 keep_last 场景（thread 不关）
        store.set_setting(conn3, "closed_thread_ttl_days", "9999")
        res = prune_mod.prune_queue(conn3)
        check(res["deleted"]["messages_ttl"] == 1 and
              conn3.execute("SELECT COUNT(*) AS n FROM messages WHERE thread_id='wechat:old'").fetchone()["n"] == 2,
              "prune 仅删超 TTL 且非最近 raw_keep_last 的消息")
        check(conn3.execute("SELECT COUNT(*) AS n FROM tasks WHERE thread_id='wechat:old'").fetchone()["n"] == 0,
              "prune 删除过期已结束任务")
        check(conn3.execute("SELECT COUNT(*) AS n FROM pool WHERE thread_id='wechat:old'").fetchone()["n"] == 0,
              "prune 删除过期 pool")
        check(conn3.execute("SELECT COUNT(*) AS n FROM events WHERE kind='test'").fetchone()["n"] == 0,
              "prune 删除过期 events")
        # 再测关闭会话过期清理（thread+剩余消息+memory）
        store.set_setting(conn3, "closed_thread_ttl_days", "1")
        res2 = prune_mod.prune_queue(conn3)
        check(res2["deleted"]["threads_expired"] == 1 and res2["deleted"]["thread_memory"] == 1
              and conn3.execute("SELECT COUNT(*) AS n FROM threads WHERE thread_id='wechat:old'").fetchone()["n"] == 0
              and conn3.execute("SELECT COUNT(*) AS n FROM messages WHERE thread_id='wechat:old'").fetchone()["n"] == 0,
              "prune 清理过期关闭会话（thread+messages+memory）")
        conn3.close()

        # ---- 去重指纹：同 key 同文本的新消息（带 post_time）不被误判重复；兼容旧库 ----
        db4 = Path(td) / "queue_fp.sqlite"
        conn4 = store.connect(db4)
        store.set_setting(conn4, "filter_enabled", "0")
        t_fp = store.now_ms() - 5000
        STATE["notifications"] = [
            {"action": "posted", "package_name": "com.tencent.mm", "key": "k-dup-1",
             "title": "Alex", "text": "hello", "post_time": t_fp},
            {"action": "posted", "package_name": "com.tencent.mm", "key": "k-dup-1",
             "title": "Alex", "text": "hello", "post_time": t_fp + 90},
        ]
        rf1 = pipeline.poll(conn4)
        check(rf1["new"] == 2 and conn4.execute(
            "SELECT COUNT(*) AS n FROM pool WHERE notif_key='k-dup-1'").fetchone()["n"] == 2,
            "同 key 同文本不同 post_time 视为两条新消息")
        check(conn4.execute(
            "SELECT COUNT(*) AS n FROM messages WHERE thread_id='wechat:alex' AND text='hello'"
        ).fetchone()["n"] == 2, "重复文本消息都写入 thread messages")
        rf2 = pipeline.poll(conn4)
        check(rf2["new"] == 0 and rf2["duplicates"] == 2, "相同 post_time 重复轮询仍幂等")
        # 旧库行（旧指纹不含 post_time）：按 key+post_time 判重，避免升级后重放历史通知
        legacy_fp = pipeline._hashes("com.tencent.mm", "k-legacy", "Alex", "hello legacy")
        conn4.execute(
            "INSERT INTO pool(fp,thread_key,app,thread_id,notif_key,title,text,post_time,ingested_at,state) "
            "VALUES (?,'alex','wechat','wechat:alex','k-legacy','Alex','hello legacy',?,?,'done')",
            (legacy_fp, t_fp, t_fp))
        conn4.commit()
        STATE["notifications"] = [
            {"action": "posted", "package_name": "com.tencent.mm", "key": "k-legacy",
             "title": "Alex", "text": "hello legacy", "post_time": t_fp},
            {"action": "posted", "package_name": "com.tencent.mm", "key": "k-legacy",
             "title": "Alex", "text": "hello legacy", "post_time": t_fp + 1000},
        ]
        rf3 = pipeline.poll(conn4)
        check(rf3["new"] == 1 and rf3["duplicates"] == 1,
              "旧指纹行不重放，新 post_time 正常入池")
        conn4.close()

    server.shutdown()
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
