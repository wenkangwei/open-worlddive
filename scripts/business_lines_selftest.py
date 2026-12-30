#!/usr/bin/env python3
"""业务线投影自测（仅标准库）：用 mock gateway 验证真实注册表投影、详情、
运行转发、gateway 离线降级，以及审批步骤映射到 SOP script 节点时的安全拦截。

不调用真实 gateway，也不会产生真实 SOP 运行；所有 HTTP 只发往本机临时 mock。
"""
from __future__ import annotations

import json
import os
import re
import socket
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from world.business import BusinessLineError, BusinessLines  # noqa: E402

REPO_ROOT = ROOT.resolve()


class MockGateway:
    """本机 mock workbench gateway，只提供业务线投影/触发所需的三个接口。"""

    def __init__(self, repo_root: Path):
        self.repo_root = repo_root
        self.run_id = "run-trend-001"
        self.new_run_id = "run-new-001"
        self._lock = threading.Lock()
        self.posts: list[dict] = []
        self.node_posts: list[dict] = []
        self.extra_runs: list[dict] = []
        self.extra_details: dict[str, dict] = {}
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.base = ""

    def sops_payload(self) -> list[dict]:
        rows = self._sops_payload_base()
        for r in self.extra_runs:
            for row in rows:
                if row.get("id") == r.get("sop_id"):
                    row = row
                    row["last_run"] = {
                        "id": r.get("id"), "status": r.get("status"),
                        "started": r.get("started"), "finished": r.get("finished"),
                    }
        return rows

    def _sops_payload_base(self) -> list[dict]:
        return [
            {
                "id": "sop-trend-daily",
                "name": "趋势日报",
                "last_run": {
                    "id": self.run_id,
                    "status": "done",
                    "started": "2026-12-24T08:00:00+08:00",
                    "finished": "2026-12-24T08:05:00+08:00",
                },
            },
            {
                "id": "sop-blogger-loop",
                "name": "博主全链路",
                "last_run": None,
            },
            {"id": "sop-oss-contribution", "name": "开源贡献闭环", "last_run": None},
            {"id": "sop-oss-followup", "name": "社区跟进", "last_run": None},
            {"id": "sop-growth-paper-notes", "name": "论文精读笔记", "last_run": None},
            {"id": "sop-growth-skill-review", "name": "能力复盘", "last_run": None},
            {"id": "sop-life-circle-language", "name": "圈层语言观察", "last_run": None},
            {"id": "sop-world-foundation-check", "name": "工作台底座巡检", "last_run": None},
            {"id": "sop-hardware-device-audit", "name": "设备技能巡检与真机验证", "last_run": None},
        ]

    def history_runs(self) -> list[dict]:
        return list(self.extra_runs) + [
            {
                "id": self.run_id,
                "sop_id": "sop-trend-daily",
                "status": "done",
                "started": "2026-12-24T08:00:00+08:00",
                "finished": "2026-12-24T08:05:00+08:00",
                "note": f"日报与 picks 快照位于 {self.repo_root}/knowledge/blogger/daily/article.md",
                "steps_total": 6, "steps_done": 6, "steps_failed": 0,
            },
            {
                "id": "run-trend-0002",
                "sop_id": "sop-trend-daily",
                "status": "failed",
                "started": "2026-12-23T08:00:00+08:00",
                "finished": "2026-12-23T08:02:00+08:00",
                "note": "存在失败节点",
                "steps_total": 6, "steps_done": 2, "steps_failed": 1,
            },
            {
                "id": "run-trend-0003",
                "sop_id": "sop-trend-daily",
                "status": "waiting_agent",
                "started": "2026-12-22T08:00:00+08:00",
                "finished": "2026-12-22T08:01:00+08:00",
                "note": "停等 agent 上工：n3",
                "steps_total": 6, "steps_done": 3, "steps_failed": 0,
            },
            {
                "id": "run-trend-0004",
                "sop_id": "sop-trend-daily",
                "status": "running",
                "started": "2026-12-21T08:00:00",
                "finished": None,
                "note": None,
            },
            {
                "id": "run-evolve-0001",
                "sop_id": "sop-evolve-tick",
                "status": "done",
                "started": "2026-12-20T08:00:00+08:00",
                "finished": "2026-12-20T08:00:05+08:00",
                "note": "全部节点完成",
                "steps_total": 2, "steps_done": 2, "steps_failed": 0,
            },
        ]

    def run_detail(self) -> dict:
        abs_artifact = f"{self.repo_root}/knowledge/blogger/daily/article.md"
        nodes = []
        for i in range(1, 7):
            nodes.append({
                "node": f"n{i}",
                "status": "done",
                "summary": f"步骤输出已写入 {self.repo_root}/knowledge/blogger/daily/n{i}.json",
                "assignee": "trend-agent",
                "started": "2026-12-24T08:00:00+08:00",
                "finished": "2026-12-24T08:01:00+08:00",
                "attempt": 1,
                "exit_code": 0,
                "log_tail": f"节点 n{i} 日志 · 工作目录 {self.repo_root}",
            })
        return {
            "id": self.run_id,
            "sop_id": "sop-trend-daily",
            "status": "done",
            "started": "2026-12-24T08:00:00+08:00",
            "finished": "2026-12-24T08:05:00+08:00",
            "note": f"日报与 picks 快照位于 {abs_artifact}",
            "nodes": nodes,
        }

    def new_run_detail(self, sop_id: str) -> dict:
        return {
            "id": self.new_run_id,
            "sop_id": sop_id,
            "status": "running",
            "started": "2026-12-24T09:00:00+08:00",
            "finished": None,
            "note": f"手动触发，工作目录 {self.repo_root}",
            "nodes": [
                {"node": f"n{i}", "status": "ready" if i == 1 else "pending", "summary": None}
                for i in range(1, 7)
            ],
        }

    def record_post(self, path: str, sop_id: str) -> None:
        with self._lock:
            self.posts.append({"path": path, "sop_id": sop_id})

    def post_count(self) -> int:
        with self._lock:
            return len(self.posts)

    def start(self) -> str:
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):  # 静默 mock 日志
                return

            def _send(self, status: int, payload) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                path = urllib.parse.urlparse(self.path).path
                if path == "/api/sops":
                    self._send(200, gateway.sops_payload())
                    return
                if path == "/api/runs":
                    qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    sop_filter = (qs.get("sop_id") or [None])[0]
                    try:
                        limit = max(1, int((qs.get("limit") or ["20"])[0]))
                    except ValueError:
                        limit = 20
                    stats_on = (qs.get("stats") or ["1"])[0] not in ("0", "false", "False")
                    runs = gateway.history_runs()
                    if sop_filter:
                        runs = [r for r in runs if r.get("sop_id") == sop_filter]
                    runs = runs[:limit]
                    if not stats_on:
                        runs = [{k: v for k, v in r.items()
                                 if k not in ("steps_total", "steps_done", "steps_failed")} for r in runs]
                    self._send(200, runs)
                    return
                if path.startswith("/api/runs/"):
                    rid = urllib.parse.unquote(path[len("/api/runs/"):])
                    if rid == gateway.run_id:
                        self._send(200, gateway.run_detail())
                        return
                    if rid in gateway.extra_details:
                        self._send(200, gateway.extra_details[rid])
                        return
                    self._send(404, {"detail": f"未找到运行 {rid}"})
                    return
                self._send(404, {"detail": f"不支持的路径 {path}"})

            def do_POST(self) -> None:  # noqa: N802
                path = urllib.parse.urlparse(self.path).path
                nm = re.fullmatch(r"/api/runs/([^/]+)/nodes/([^/]+)/(approve|reject|retry)", path)
                if nm:
                    rid = urllib.parse.unquote(nm.group(1))
                    nid = urllib.parse.unquote(nm.group(2))
                    action = nm.group(3)
                    length = int(self.headers.get("Content-Length") or 0)
                    raw = self.rfile.read(length).decode("utf-8") if length else "{}"
                    try:
                        body = json.loads(raw or "{}")
                    except ValueError:
                        body = {}
                    with gateway._lock:  # noqa: SLF001
                        gateway.node_posts.append({"run": rid, "node": nid, "action": action,
                                                   "body": body, "path": path})
                    detail = gateway.extra_details.get(rid)
                    if detail is None:
                        self._send(404, {"detail": f"未找到运行 {rid}"})
                        return
                    node = next((n for n in detail.get("nodes") or [] if n.get("node") == nid), None)
                    if node is None:
                        self._send(404, {"detail": f"无节点 {nid}"})
                        return
                    if action == "approve":
                        node["approved_by"] = body.get("by") or "饲主"
                        node["approved_at"] = "2026-12-26T11:30:00+08:00"
                    elif action == "reject":
                        node["status"] = "failed"
                        node["summary"] = f"{body.get('by') or '饲主'} 驳回：{body.get('reason') or ''}"
                        detail["status"] = "failed"
                    elif action == "retry":
                        node["status"] = "agent_ready"
                        node["summary"] = None
                        node["approved_by"] = None
                        node["approved_at"] = None
                        detail["status"] = "waiting_agent"
                    self._send(200, detail)
                    return
                m = re.fullmatch(r"/api/sops/([^/]+)/runs", path)
                if not m:
                    self._send(404, {"detail": f"不支持的路径 {path}"})
                    return
                sop_id = urllib.parse.unquote(m.group(1))
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                gateway.record_post(path, sop_id)
                self._send(200, gateway.new_run_detail(sop_id))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        host, port = self.server.server_address[:2]
        self.base = f"http://{host}:{port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self.base

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        if self.thread is not None:
            self.thread.join(timeout=2.0)


def unused_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def check(name: str, cond: bool, fails: list[str], detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" — {detail}" if (detail and not cond) else ""))
    if not cond:
        fails.append(name)


def run_case(name: str, fn, fails: list[str]) -> None:
    try:
        fn(fails)
    except Exception as exc:  # noqa: BLE001 — 单个场景异常不应中断其余断言
        check(f"{name} crashed", False, fails, f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------- cases
def case_real_snapshot(mock: MockGateway, fails: list[str]) -> None:
    bl = BusinessLines(REPO_ROOT, gateway_base=mock.base, timeout=1.0, cache_ttl=0)
    snap = bl.snapshot()
    check("snapshot available", snap.get("available") is True, fails, str(snap.get("error")))
    check("gateway available in snapshot", (snap.get("gateway") or {}).get("available") is True,
          fails, str(snap.get("gateway")))

    summary = snap.get("summary") or {}
    check("snapshot summary lines=6 connected=6 pending=0",
          (summary.get("lines"), summary.get("connected"), summary.get("pending")) == (6, 6, 0),
          fails, str(summary))

    by_id = {line.get("id"): line for line in snap.get("lines") or []}
    check("all six lines present", set(by_id) == {"content", "opensource", "growth", "life", "world", "hardware"},
          fails, str(sorted(by_id)))

    content = by_id.get("content") or {}
    wfs = {wf.get("id"): wf for wf in content.get("workflows") or []}
    trend = wfs.get("content-trend-daily") or {}
    trend_prog = trend.get("progress") or {}
    trend_steps = trend.get("steps") or []
    check("content-trend-daily 6/6 done",
          trend_prog.get("steps_total") == 6 and trend_prog.get("steps_done") == 6
          and trend_prog.get("status") == "done" and len(trend_steps) == 6
          and all(st.get("status") == "done" for st in trend_steps),
          fails, f"progress={trend_prog} steps={len(trend_steps)}")

    blog = wfs.get("content-blogger-loop") or {}
    blog_prog = blog.get("progress") or {}
    check("content-blogger-loop not_run 0/10 runnable",
          blog_prog.get("status") == "not_run" and blog_prog.get("steps_total") == 10
          and blog_prog.get("steps_done") == 0 and blog.get("runnable") is True,
          fails, f"progress={blog_prog} runnable={blog.get('runnable')}")

    for lid in ("opensource", "growth", "life", "world", "hardware"):
        line = by_id.get(lid) or {}
        line_wfs = line.get("workflows") or []
        ok = bool(line_wfs) and all(
            bool(wf.get("sop_id"))
            and (wf.get("progress") or {}).get("status") == "not_run"
            and wf.get("runnable") is True
            for wf in line_wfs
        )
        check(f"{lid} workflows bound to SOP and runnable (not_run)", ok, fails,
              str([{"id": wf.get("id"), "sop_id": wf.get("sop_id"),
                    "status": (wf.get("progress") or {}).get("status"),
                    "runnable": wf.get("runnable")} for wf in line_wfs]))

    raw_snap = json.dumps(snap, ensure_ascii=False)
    check("snapshot absolute repo paths redacted", str(REPO_ROOT) not in raw_snap, fails,
          "snapshot 中仍含仓库根绝对路径")
    check("mock run detail really contains repo path",
          str(REPO_ROOT) in json.dumps(mock.run_detail(), ensure_ascii=False), fails)
    sample_summary = trend_steps[0].get("summary") if trend_steps else None
    check("redacted step summary keeps relative path",
          isinstance(sample_summary, str) and "knowledge/blogger/" in sample_summary
          and str(REPO_ROOT) not in sample_summary,
          fails, str(sample_summary))


def case_history(mock: MockGateway, fails: list[str]) -> None:
    bl = BusinessLines(REPO_ROOT, gateway_base=mock.base, timeout=1.0, cache_ttl=0)
    snap = bl.snapshot()
    by_id = {line.get("id"): line for line in snap.get("lines") or []}
    content = by_id.get("content") or {}
    wfs = {wf.get("id"): wf for wf in content.get("workflows") or []}
    trend = wfs.get("content-trend-daily") or {}
    hist = trend.get("history") or []

    check("history loaded for bound SOP",
          trend.get("history_loaded") is True and len(hist) == 4, fails,
          f"loaded={trend.get('history_loaded')} len={len(hist)}")

    first = hist[0] if len(hist) > 0 else {}
    check("history newest first with current flag",
          first.get("id") == mock.run_id and first.get("current") is True
          and first.get("status") == "done" and first.get("status_label") == "已完成"
          and first.get("steps_total") == 6 and first.get("steps_done") == 6
          and first.get("pct") == 100 and first.get("duration_s") == 300,
          fails, str(first))

    second = hist[1] if len(hist) > 1 else {}
    check("history failed run pct and duration",
          second.get("id") == "run-trend-0002" and second.get("current") is False
          and second.get("status_label") == "失败" and second.get("steps_failed") == 1
          and second.get("pct") == 33 and second.get("duration_s") == 120,
          fails, str(second))

    third = hist[2] if len(hist) > 2 else {}
    check("history waiting_agent run projected",
          third.get("status") == "waiting_agent" and third.get("status_label") == "等待上工"
          and third.get("pct") == 50 and third.get("duration_s") == 60,
          fails, str(third))

    fourth = hist[3] if len(hist) > 3 else {}
    check("history run without node stats degrades to None",
          fourth.get("id") == "run-trend-0004" and fourth.get("pct") is None
          and fourth.get("steps_total") is None and fourth.get("duration_s") is None,
          fails, str(fourth))

    check("history filtered to this SOP only",
          all(r.get("id") != "run-evolve-0001" for r in hist), fails,
          str([r.get("id") for r in hist]))

    blog = wfs.get("content-blogger-loop") or {}
    check("history empty list for SOP with no runs",
          blog.get("history") == [] and blog.get("history_loaded") is True, fails,
          f"history={blog.get('history')} loaded={blog.get('history_loaded')}")

    for lid in ("opensource", "growth", "life", "world", "hardware"):
        line = by_id.get(lid) or {}
        line_wfs = line.get("workflows") or []
        check(f"{lid} bound workflows with no runs have empty history loaded",
              bool(line_wfs) and all(wf.get("history") == [] and wf.get("history_loaded") is True
                                     for wf in line_wfs),
              fails, str([(wf.get("id"), wf.get("history_loaded")) for wf in line_wfs]))

    raw_hist = json.dumps(hist, ensure_ascii=False)
    check("history removes absolute repo paths",
          str(REPO_ROOT) not in raw_hist and "knowledge/blogger/" in raw_hist,
          fails, raw_hist[:240])


def case_detail(mock: MockGateway, fails: list[str]) -> None:
    bl = BusinessLines(REPO_ROOT, gateway_base=mock.base, timeout=1.0, cache_ttl=0)
    detail = bl.detail("content")
    line = detail.get("line") or {}
    check("detail content ok",
          detail.get("available") is True and line.get("id") == "content"
          and len(line.get("workflows") or []) == 3,
          fails, f"id={line.get('id')} workflows={len(line.get('workflows') or [])}")

    err = None
    try:
        bl.detail("nope")
    except BusinessLineError as exc:
        err = exc
    check("detail nope raises 404", err is not None and err.status == 404, fails,
          str(getattr(err, "status", None)))


def case_run(mock: MockGateway, fails: list[str]) -> None:
    bl = BusinessLines(REPO_ROOT, gateway_base=mock.base, timeout=1.0, cache_ttl=0)

    # 未接入线仍拒绝运行（用临时注册表 fixture 保留 pending 语义测试）
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        (base / "knowledge/orgs").mkdir(parents=True)
        (base / "knowledge/orgs/business-lines.json").write_text(json.dumps({
            "version": 1, "lines": [{
                "id": "pending-demo", "name": "未接入演示", "icon": "🧩", "status": "pending",
                "summary": "占位", "knowledge_dirs": [], "expert": None, "skills": [],
                "workflows": [], "note": "未接入",
            }],
        }, ensure_ascii=False), encoding="utf-8")
        bl_pending = BusinessLines(base, gateway_base=mock.base, timeout=1.0, cache_ttl=0)
        pending_status = None
        pending_err = None
        try:
            bl_pending.run("pending-demo", "any-workflow")
        except BusinessLineError as exc:
            pending_status = exc.status
            pending_err = exc
        check("run pending line raises 409", pending_status == 409, fails,
              f"status={pending_status} msg={getattr(pending_err, 'message', None)}")

    posts_before = mock.post_count()
    result = bl.run("content", "content-trend-daily")
    run_info = result.get("run") or {}
    check("run content-trend-daily success",
          result.get("ok") is True and result.get("sop_id") == "sop-trend-daily"
          and run_info.get("id") == mock.new_run_id,
          fails, str(result))
    with mock._lock:  # noqa: SLF001 — 测试内读取 mock 记录
        last_post = mock.posts[-1] if mock.posts else None
        count_after = len(mock.posts)
    check("mock gateway received POST run call",
          count_after == posts_before + 1 and last_post is not None
          and last_post.get("sop_id") == "sop-trend-daily"
          and last_post.get("path") == "/api/sops/sop-trend-daily/runs",
          fails, f"count {posts_before}->{count_after} last={last_post}")

    world_run = bl.run("world", "world-foundation-check")
    check("run world-foundation-check success",
          world_run.get("ok") is True and world_run.get("sop_id") == "sop-world-foundation-check",
          fails, str(world_run))
    hw_run = bl.run("hardware", "hardware-device-audit")
    check("run hardware-device-audit success",
          hw_run.get("ok") is True and hw_run.get("sop_id") == "sop-hardware-device-audit",
          fails, str(hw_run))


def case_offline(fails: list[str]) -> None:
    port = unused_port()
    bl = BusinessLines(REPO_ROOT, gateway_base=f"http://127.0.0.1:{port}",
                       timeout=0.3, cache_ttl=0)
    snap = bl.snapshot()
    check("offline snapshot available", snap.get("available") is True, fails, str(snap.get("error")))
    check("offline gateway unavailable",
          (snap.get("gateway") or {}).get("available") is False, fails, str(snap.get("gateway")))

    by_id = {line.get("id"): line for line in snap.get("lines") or []}
    bound = [wf for line in by_id.values() for wf in (line.get("workflows") or []) if wf.get("sop_id")]
    check("offline bound SOP steps unknown",
          bool(bound) and all(
              st.get("status") == "unknown"
              for wf in bound for st in (wf.get("steps") or [])
          ),
          fails, str([(wf.get("id"), [st.get("status") for st in wf.get("steps") or []]) for wf in bound]))
    check("offline bound SOP runnable false",
          bool(bound) and all(
              wf.get("runnable") is False
              and (wf.get("progress") or {}).get("status") == "unavailable"
              for wf in bound
          ),
          fails, str([(wf.get("id"), wf.get("runnable"),
                       (wf.get("progress") or {}).get("status")) for wf in bound]))
    check("offline bound SOP history unavailable",
          bool(bound) and all(
              wf.get("history") == [] and wf.get("history_loaded") is False for wf in bound
          ),
          fails, str([(wf.get("id"), wf.get("history_loaded")) for wf in bound]))


def case_fixture_approval_guard(mock: MockGateway, fails: list[str]) -> None:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        (base / "skills/platform/demo-skill/scripts").mkdir(parents=True)
        (base / "skills/platform/demo-skill/SKILL.md").write_text(
            "---\nname: demo-skill\n---\n", encoding="utf-8")
        (base / "skills/business/demo/sop-skill").mkdir(parents=True)
        (base / "skills/business/demo/sop-skill/SKILL.md").write_text(
            "---\nname: sop-skill\n---\n", encoding="utf-8")
        (base / "knowledge/lines/demo").mkdir(parents=True)
        (base / "knowledge/lines/demo/README.md").write_text("# demo\n", encoding="utf-8")
        (base / "knowledge/orgs").mkdir(parents=True)
        (base / "knowledge/orgs/experts").mkdir(parents=True)
        (base / "knowledge/orgs/experts/demo-expert.md").write_text(
            "---\ntitle: demo\n---\n\n# demo\n", encoding="utf-8")
        (base / "knowledge/orgs/experts/demo-expert.json").write_text(json.dumps({
            "schema": "expert-agent-spec/v1", "version": "1.0.0", "id": "expert-demo",
            "name": "演示专家", "line": "demo", "status": "active", "updated": "2026-12-25",
            "persona": {"role_title": "演示", "summary": "演示专家", "tone": "简洁",
                        "refs": ["knowledge/orgs/experts/demo-expert.md"]},
            "goal": "演示目标", "objectives": ["演示任务"],
            "tools": {"skills": ["platform/demo-skill"], "devices": [], "mcp": []},
            "inputs": {"knowledge_dirs": ["knowledge/lines/demo"], "references": [], "inbox": "knowledge/inbox/organized"},
            "workflow": ["演示步骤"],
            "outputs": [{"name": "演示产出", "path": "knowledge/lines/demo/out.md", "format": "markdown", "standard": "可回查"}],
            "standards": ["可回查"], "approval_gates": ["发布前审批"], "boundaries": ["不编造"],
            "handoff": {"upstream": [], "downstream": []},
        }, ensure_ascii=False), encoding="utf-8")
        (base / "knowledge/sops").mkdir(parents=True)

        registry = {
            "version": 1,
            "rules": {"knowledge_root": "knowledge/lines"},
            "lines": [{
                "id": "demo",
                "name": "演示线",
                "icon": "🧪",
                "status": "connected",
                "summary": "演示用",
                "knowledge_dir": "knowledge/lines/demo",
                "expert": {"id": "expert-demo", "name": "演示专家", "role": "演示",
                           "brief": "knowledge/orgs/experts/demo-expert.md",
                           "spec": "knowledge/orgs/experts/demo-expert.json"},
                "skills": ["platform/demo-skill"],
                "workflows": [{
                    "id": "wf-demo",
                    "name": "演示工作流",
                    "desc": "演示",
                    "trigger": "每日",
                    "run_mode": "approval",
                    "sop_id": "sop-demo",
                    "steps": [
                        {"id": "s1", "name": "第一步", "skill": "business/demo/sop-skill",
                         "kind": "script", "sop_node": "n1", "acceptance": "产出"},
                        {"id": "s2", "name": "发布（对外）", "skill": "business/demo/sop-skill",
                         "kind": "approval", "approval": True, "sop_node": "n2",
                         "acceptance": "审批后发布"},
                    ],
                }],
            }],
        }
        (base / "knowledge/orgs/business-lines.json").write_text(
            json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")
        sop_spec = {
            "id": "sop-demo",
            "name": "演示 SOP",
            "nodes": [
                {"id": "n1", "station": {"skill": "business/demo/sop-skill",
                                         "action": "run", "kind": "script"},
                 "acceptance": "产出"},
                {"id": "n2", "station": {"skill": "business/demo/sop-skill",
                                         "action": "publish", "kind": "script"},
                 "acceptance": "发布"},
            ],
        }
        (base / "knowledge/sops/sop-demo.json").write_text(
            json.dumps(sop_spec, ensure_ascii=False, indent=2), encoding="utf-8")

        bl = BusinessLines(base, gateway_base=mock.base, timeout=1.0, cache_ttl=0)
        posts_before = mock.post_count()
        err = None
        try:
            bl.run("demo", "wf-demo")
        except BusinessLineError as exc:
            err = exc
        check("fixture approval script node blocked 409",
              err is not None and err.status == 409
              and ("审批步骤" in err.message or "禁止自动触发" in err.message),
              fails, str(getattr(err, "status", None)) + " " + str(getattr(err, "message", None)))
        check("fixture guard prevents gateway POST",
              mock.post_count() == posts_before, fails,
              f"posts {posts_before}->{mock.post_count()}")



def case_node_output(mock: MockGateway, fails: list[str]) -> None:
    bl = BusinessLines(REPO_ROOT, gateway_base=mock.base, timeout=1.0, cache_ttl=0)
    info = bl.node_output("content", "content-trend-daily", "n2")
    node = info.get("node") or {}
    arts = info.get("artifacts") or []
    paths = [a.get("path") for a in arts]
    check("node output returns log and summary",
          info.get("ok") is True and node.get("id") == "n2"
          and "节点 n2 日志" in (node.get("log") or "")
          and str(REPO_ROOT) not in json.dumps(info, ensure_ascii=False),
          fails, str(node))
    check("node output lists whitelisted artifacts",
          "daily/2026-12-24/candidates.jsonl" in paths
          and "daily/2026-12-24/rejected.jsonl" in paths,
          fails, str(paths))

    art = bl.artifact_content("content", "content-trend-daily", "n2",
                              "daily/2026-12-24/candidates.jsonl")
    check("artifact content readable and not empty",
          art.get("ok") is True and len(art.get("content") or "") > 0
          and isinstance(art.get("truncated"), bool),
          fails, str({k: (len(v) if k == "content" else v) for k, v in art.items()}))

    err_status = None
    try:
        bl.artifact_content("content", "content-trend-daily", "n2", "../reports/2026-12-06.md")
    except BusinessLineError as exc:
        err_status = exc.status
    check("artifact path outside whitelist rejected 404", err_status == 404, fails, f"status={err_status}")

    missing = bl.node_output("content", "content-trend-daily", "n5")
    check("node without files still returns log and configured flag",
          missing.get("outputs_configured") is True and (missing.get("artifacts") == [])
          and "节点 n5 日志" in ((missing.get("node") or {}).get("log") or ""),
          fails, str({"arts": missing.get("artifacts"), "cfg": missing.get("outputs_configured")}))

    # knowledge-root outputs (relative to repo root) are resolved and redacted
    bl_root = BusinessLines(REPO_ROOT, gateway_base=mock.base, timeout=1.0, cache_ttl=0)
    k_arts = bl_root._node_artifacts(  # noqa: SLF001 — 纯函数白名单解析测试
        {"skill": "software/paper-research", "outputs": ["knowledge/growth/papers/*.md"]}, "2026-12-25")
    k_paths = [a.get("path") for a in k_arts]
    check("knowledge-root output pattern resolves relative to repo root",
          "knowledge/growth/papers/2026-12-25-react.md" in k_paths,
          fails, str(k_paths))

    norun_status = None
    try:
        bl.node_output("opensource", "opensource-contribution", "os-1")
    except BusinessLineError as exc:
        norun_status = exc.status
    check("node output with no run yet raises 404", norun_status == 404, fails, f"status={norun_status}")

def case_node_action(mock: MockGateway, fails: list[str]) -> None:
    """审批步骤：投影待审批/已批准状态 + 通过/驳回/重试转发 gateway（最新运行）。"""
    rid = "run-blog-001"
    statuses = {
        "n1_discover": "done", "n1b_research": "done", "n2_score": "done",
        "n3_select": "done", "n3b_script": "done", "n4_produce": "done",
        "n5_publish": "done", "n5b_community": "agent_ready",
        "n6_metrics": "pending", "n7_review": "pending",
    }
    detail = {
        "id": rid, "sop_id": "sop-blogger-loop", "status": "waiting_agent",
        "started": "2026-12-26T11:00:00+08:00", "finished": None,
        "note": "停等对外审批：n5b_community",
        "nodes": [{"node": nid, "status": st, "kind": "agent", "attempt": 1,
                   "summary": None, "assignee": "niji-agent", "started": None, "finished": None,
                   "approval": nid == "n5b_community",
                   "approved_by": None, "approved_at": None}
                  for nid, st in statuses.items()],
    }
    mock.extra_runs.insert(0, {
        "id": rid, "sop_id": "sop-blogger-loop", "status": "waiting_agent",
        "started": "2026-12-26T11:00:00+08:00", "finished": None,
        "note": "停等对外审批：n5b_community", "steps_total": 10, "steps_done": 6, "steps_failed": 0,
    })
    mock.extra_details[rid] = detail
    try:
        bl = BusinessLines(REPO_ROOT, gateway_base=mock.base, timeout=1.0, cache_ttl=0)
        snap = bl.snapshot()
        content = next(l for l in snap["lines"] if l["id"] == "content")
        blog = next(w for w in content["workflows"] if w["id"] == "content-blogger-loop")
        steps = {s["id"]: s for s in blog["steps"]}
        pub = steps["n5b_community"]
        check("projection marks approval step pending with clear label",
              pub.get("approval") is True and pub.get("approval_pending") is True
              and pub.get("status_label") == "待饲主审批",
              fails, str(pub))
        check("projection includes latest run id for actions",
              ((blog.get("progress") or {}).get("last_run") or {}).get("id") == rid,
              fails, str(blog.get("progress")))
        check("internal agent step not pending approval",
              steps["n1b_research"].get("approval_pending") is False,
              fails, str(steps["n1b_research"]))

        posts_before = len(mock.node_posts)
        r = bl.node_action("content", "content-blogger-loop", "n5b_community", "approve", by="饲主")
        check("approve action forwards to gateway latest run",
              r.get("ok") is True and len(mock.node_posts) == posts_before + 1
              and mock.node_posts[-1]["path"] == f"/api/runs/{rid}/nodes/n5b_community/approve"
              and mock.node_posts[-1]["body"].get("by") == "饲主",
              fails, str(r) + " " + str(mock.node_posts[-1:]))
        snap2 = bl.snapshot()
        content2 = next(l for l in snap2["lines"] if l["id"] == "content")
        blog2 = next(w for w in content2["workflows"] if w["id"] == "content-blogger-loop")
        pub2 = next(s for s in blog2["steps"] if s["id"] == "n5b_community")
        check("approved step shows approved_by and no longer pending",
              pub2.get("approval_pending") is False and pub2.get("approved_by") == "饲主"
              and pub2.get("status_label") == "已批准 · 待执行",
              fails, str(pub2))

        r2 = bl.node_action("content", "content-blogger-loop", "n5b_community", "reject",
                            by="饲主", reason="先不发")
        check("reject action forwards reason",
              r2.get("ok") is True and mock.node_posts[-1]["action"] == "reject"
              and mock.node_posts[-1]["body"].get("reason") == "先不发",
              fails, str(r2))
        r3 = bl.node_action("content", "content-blogger-loop", "n5b_community", "retry", by="饲主")
        check("retry action forwards", r3.get("ok") is True
              and mock.node_posts[-1]["action"] == "retry", fails, str(r3))

        n_posts = len(mock.node_posts)
        err = None
        try:
            bl.node_action("content", "content-blogger-loop", "n1_discover", "approve", by="饲主")
        except BusinessLineError as exc:
            err = exc
        check("approve on non-approval step rejected 409 locally",
              err is not None and err.status == 409 and len(mock.node_posts) == n_posts,
              fails, str(getattr(err, "status", None)) + " " + str(getattr(err, "message", None)))
    finally:
        mock.extra_details.pop(rid, None)
        mock.extra_runs[:] = [x for x in mock.extra_runs if x.get("id") != rid]


def case_workflow_report(mock: MockGateway, fails: list[str]) -> None:
    """工作流成果汇报：汇总最近一次运行步骤摘要 + 产出清单 + Markdown 正文。"""
    rid = "run-trend-report"
    detail = {
        "id": rid, "sop_id": "sop-trend-daily", "status": "done",
        "started": "2026-12-26T09:10:00+08:00", "finished": "2026-12-26T09:12:00+08:00",
        "note": "全部节点完成",
        "nodes": [
            {"node": f"n{i}", "status": "done", "kind": "script", "attempt": 1,
             "started": "2026-12-26T09:10:00+08:00", "finished": "2026-12-26T09:11:00+08:00",
             "summary": "日报已生成（6 条入选）" if i == 6 else f"n{i} 完成",
             "assignee": None, "approval": False, "approved_by": None, "approved_at": None}
            for i in range(1, 7)
        ],
    }
    mock.extra_runs.insert(0, {
        "id": rid, "sop_id": "sop-trend-daily", "status": "done",
        "started": "2026-12-26T09:10:00+08:00", "finished": "2026-12-26T09:12:00+08:00",
        "note": "全部节点完成", "steps_total": 6, "steps_done": 6, "steps_failed": 0,
    })
    mock.extra_details[rid] = detail
    try:
        bl = BusinessLines(REPO_ROOT, gateway_base=mock.base, timeout=1.0, cache_ttl=0)
        rep = bl.workflow_report("content", "content-trend-daily")
        run = rep.get("run") or {}
        check("report ok with latest run stats",
              rep.get("ok") is True and run.get("id") == rid and run.get("current") is True
              and run.get("steps_done") == 6 and run.get("steps_total") == 6
              and run.get("duration_s") == 120,
              fails, str({k: run.get(k) for k in ("id", "current", "steps_done", "steps_total", "duration_s")}))
        steps = rep.get("steps") or []
        check("report includes per-step summary",
              len(steps) == 6 and steps[-1].get("summary") == "日报已生成（6 条入选）",
              fails, str(steps[-1] if steps else None))
        docs = rep.get("documents") or []
        doc_paths = [d.get("path") for d in docs]
        check("report embeds date-matched markdown document content",
              "reports/2026-12-26.md" in doc_paths and
              all(isinstance(d.get("content"), str) and d.get("content").strip() for d in docs),
              fails, str(doc_paths))
        files = rep.get("files") or []
        fpaths = [f.get("path") for f in files]
        check("report lists other artifacts whitelist",
              "reports/picks-2026-12-26.jsonl" in fpaths
              and "reports/2026-12-26.md" in fpaths,
              fails, str(fpaths))
        raw = json.dumps(rep, ensure_ascii=False)
        check("report redacts absolute repo paths", str(REPO_ROOT) not in raw, fails,
              "report 仍含仓库根路径")

        check("run date prefers run.started across midnight",
              BusinessLines._run_date({"started": "2026-12-27T00:46:01+08:00"},
                                      {"started": "2026-12-26T15:00:01+08:00"}) == "2026-12-26",
              fails, "run date did not prefer run.started")

        err = None
        try:
            bl.workflow_report("opensource", "opensource-contribution")
        except BusinessLineError as exc:
            err = exc
        check("report without runs raises 404",
              err is not None and err.status == 404, fails,
              str(getattr(err, "status", None)) + " " + str(getattr(err, "message", None)))
    finally:
        mock.extra_details.pop(rid, None)
        mock.extra_runs[:] = [x for x in mock.extra_runs if x.get("id") != rid]


def case_knowledge_files(mock: MockGateway, fails: list[str]) -> None:
    bl = BusinessLines(REPO_ROOT, gateway_base=mock.base, timeout=1.0, cache_ttl=0)
    snap = bl.snapshot()
    by_id = {line.get("id"): line for line in snap.get("lines") or []}
    growth = by_id.get("growth") or {}
    files = growth.get("knowledge_files") or []
    paths = [f.get("path") for f in files]
    paper = "knowledge/growth/papers/2026-12-25-react.md"
    check("growth knowledge files list paper note",
          paper in paths and all(str(f.get("path") or "").startswith("knowledge/growth/") for f in files),
          fails, str(paths))
    paper_meta = next((f for f in files if f.get("path") == paper), {})
    check("growth paper note is previewable",
          paper_meta.get("previewable") is True and (paper_meta.get("size") or 0) > 0
          and paper_meta.get("name") == "2026-12-25-react.md", fails, str(paper_meta))
    check("templates hidden from knowledge list",
          all(not str(f.get("name") or "").startswith("_") for f in files), fails, str(paths))

    doc = bl.knowledge_file("growth", paper)
    check("growth paper note content readable",
          doc.get("ok") is True and "ReAct" in (doc.get("content") or "")
          and "2210.03629" in (doc.get("content") or "")
          and isinstance(doc.get("lines_total"), int) and doc.get("lines_total") > 0,
          fails, str({k: (len(v) if k == "content" else v) for k, v in doc.items()}))

    status = None
    try:
        bl.knowledge_file("growth", "knowledge/orgs/business-lines.json")
    except BusinessLineError as exc:
        status = exc.status
    check("knowledge file outside line dirs rejected 404", status == 404, fails, f"status={status}")

    for bad in ("../orgs/business-lines.json", "/etc/passwd"):
        status = None
        try:
            bl.knowledge_file("growth", bad)
        except BusinessLineError as exc:
            status = exc.status
        check(f"knowledge path traversal {bad} rejected 400", status == 400, fails, f"status={status}")

    world = by_id.get("world") or {}
    world_files = [f.get("path") for f in world.get("knowledge_files") or []]
    check("world knowledge files include index",
          "knowledge/world/README.md" in world_files and "knowledge/world/reports/README.md" in world_files,
          fails, str(world_files))

    hardware = by_id.get("hardware") or {}
    hw_files = [f.get("path") for f in hardware.get("knowledge_files") or []]
    check("hardware knowledge files include index",
          "knowledge/hardware/README.md" in hw_files
          and "knowledge/hardware/verifications/README.md" in hw_files,
          fails, str(hw_files))

    life = by_id.get("life") or {}
    life_files = [f.get("path") for f in life.get("knowledge_files") or []]
    check("life knowledge files include voices index",
          "knowledge/life/voices/README.md" in life_files and "knowledge/life/README.md" in life_files,
          fails, str(life_files))

    # 跨线只读参考：内容线（博主）能看到其他业务线知识库，但不能被反读
    content = by_id.get("content") or {}
    c_files = content.get("knowledge_files") or []
    ref_files = [f for f in c_files if f.get("ref")]
    ref_paths = [f.get("path") for f in ref_files]
    check("content line sees other lines' knowledge as read-only refs",
          any(p.startswith("knowledge/life/") for p in ref_paths)
          and any(p.startswith("knowledge/growth/") for p in ref_paths)
          and any(p.startswith("knowledge/opensource/") for p in ref_paths)
          and any(p.startswith("knowledge/world/") for p in ref_paths)
          and any(p.startswith("knowledge/hardware/") for p in ref_paths),
          fails, str(ref_paths[:8]))
    check("cross-line files carry source line metadata",
          bool(ref_files) and all(f.get("source_line_id") and f.get("source_line_name") for f in ref_files),
          fails, str(ref_files[:3]))
    check("content knowledge_refs projection lists referenced lines",
          {r.get("line_id") for r in content.get("knowledge_refs") or []} >= {"life", "growth", "opensource"},
          fails, str(content.get("knowledge_refs")))
    check("own knowledge files not flagged as ref",
          all(not f.get("ref") for f in c_files if str(f.get("path") or "").startswith(
              ("knowledge/blogger/", "knowledge/marketing/", "knowledge/video-craft/"))),
          fails, str([f.get("path") for f in c_files if f.get("ref")][:5]))
    ref_doc = bl.knowledge_file("content", "knowledge/growth/papers/2026-12-25-react.md")
    check("content line can read referenced line file",
          ref_doc.get("ok") is True and "ReAct" in (ref_doc.get("content") or ""),
          fails, str({k: (len(v) if k == "content" else v) for k, v in ref_doc.items()}))
    status = None
    try:
        bl.knowledge_file("growth", "knowledge/life/README.md")
    except BusinessLineError as exc:
        status = exc.status
    check("non-declared line cannot read another line's knowledge", status == 404, fails, f"status={status}")

def case_review_previews(mock: MockGateway, fails: list[str]) -> None:
    """审批待审区：本步/上游产出 + 预览链接投影（不依赖仓库真实 business/ 文件）。"""
    base = Path(tempfile.mkdtemp(prefix="bl-review-"))
    (base / "knowledge/orgs").mkdir(parents=True)
    (base / "knowledge/sops").mkdir(parents=True)
    (base / "business/demo").mkdir(parents=True)
    (base / "business/demo/out.md").write_text("# 待审稿\n\n正文内容\n", encoding="utf-8")
    (base / "business/other").mkdir(parents=True)
    (base / "business/other/out.md").write_text("# 其他期\n", encoding="utf-8")
    registry = {
        "version": 1, "rules": {},
        "lines": [{
            "id": "demo", "name": "演示线", "icon": "🧪", "status": "connected",
            "summary": "演示", "knowledge_dirs": [],
            "workflows": [{
                "id": "wf-demo", "name": "演示工作流", "desc": "演示", "trigger": "每日",
                "run_mode": "approval", "sop_id": "sop-trend-daily",
                "steps": [
                    {"id": "s1", "name": "出稿", "skill": "demo", "kind": "agent",
                     "sop_node": "n1", "outputs": ["business/*/out.md"], "acceptance": "产出"},
                    {"id": "s2", "name": "发布（对外）", "skill": "demo", "kind": "approval",
                     "approval": True, "sop_node": "n2", "acceptance": "审批后发布"},
                ],
            }],
        }],
    }
    (base / "knowledge/orgs/business-lines.json").write_text(
        json.dumps(registry, ensure_ascii=False), encoding="utf-8")
    rid = "run-review-001"
    mock.extra_runs.insert(0, {
        "id": rid, "sop_id": "sop-trend-daily", "status": "waiting_agent",
        "started": "2026-12-26T09:00:00+08:00", "finished": None,
        "note": "停等对外审批", "steps_total": 2, "steps_done": 1, "steps_failed": 0,
    })
    mock.extra_details[rid] = {
        "id": rid, "sop_id": "sop-trend-daily", "status": "waiting_agent",
        "started": "2026-12-26T09:00:00+08:00", "finished": None, "note": "停等对外审批",
        "nodes": [
            {"node": "n1", "status": "done", "kind": "agent", "attempt": 1,
             "summary": "出稿完成", "assignee": "demo-agent", "started": "2026-12-26T09:00:00+08:00",
             "finished": "2026-12-26T09:01:00+08:00", "approval": False,
             "approved_by": None, "approved_at": None},
            {"node": "n2", "status": "agent_ready", "kind": "approval", "attempt": 0,
             "summary": None, "assignee": None, "started": None, "finished": None,
             "approval": True, "approved_by": None, "approved_at": None},
        ],
    }
    data_root = base / ".data"
    (data_root / "runtime").mkdir(parents=True)
    (data_root / "runtime/previews.json").write_text(json.dumps({"previews": [{
        "slug": "demo", "port": 45999, "path": "index.html?preview=1",
        "title": "演示预览", "note": "手机点开看",
        "line_id": "demo", "workflow_id": "wf-demo", "step_id": "s1",
    }]}, ensure_ascii=False), encoding="utf-8")
    old_env = os.environ.get("WB_DATA_DIR")
    os.environ["WB_DATA_DIR"] = str(data_root)
    try:
        bl = BusinessLines(base, gateway_base=mock.base, timeout=1.0, cache_ttl=0)
        snap = bl.snapshot()
        line = snap["lines"][0]
        wf = line["workflows"][0]
        steps = {st["id"]: st for st in wf["steps"]}
        s1, s2 = steps["s1"], steps["s2"]
        check("preview projected onto workflow and step with href/live",
              len(wf.get("previews") or []) == 1
              and (s1.get("previews") or [{}])[0].get("href") == "/preview/demo/index.html?preview=1"
              and (s1.get("previews") or [{}])[0].get("live") is False,
              fails, str({"wf": wf.get("previews"), "s1": s1.get("previews")}))
        rev = [(a.get("step_id"), a.get("path")) for a in s2.get("review_artifacts") or []]
        check("pending approval exposes upstream review artifact (subject project only)",
              s2.get("approval_pending") is True
              and rev == [("s1", "business/demo/out.md")],
              fails, str(rev))
        check("pending approval carries review preview link",
              any(p.get("slug") == "demo" for p in s2.get("review_previews") or []),
              fails, str(s2.get("review_previews")))
        check("line pending approvals include review_count",
              (line.get("pending_approvals") or [{}])[0].get("review_count") == 1
              and (line.get("pending_approvals") or [{}])[0].get("preview_count") == 1,
              fails, str(line.get("pending_approvals")))
        from world.previews import resolve_target  # noqa: PLC0415
        rec, target = resolve_target(data_root, "demo", "qa/a.png", "x=1")
        check("preview resolve_target builds localhost URL",
              rec is not None and target == "http://127.0.0.1:45999/qa/a.png?x=1",
              fails, str(target))
        bad_rec, bad_target = resolve_target(data_root, "../etc", "passwd")
        check("preview resolve_target rejects bad slug/traversal",
              bad_rec is None and bad_target is None, fails, str((bad_rec, bad_target)))
    finally:
        if old_env is None:
            os.environ.pop("WB_DATA_DIR", None)
        else:
            os.environ["WB_DATA_DIR"] = old_env
        mock.extra_details.pop(rid, None)
        mock.extra_runs[:] = [x for x in mock.extra_runs if x.get("id") != rid]


def main() -> int:
    fails: list[str] = []
    mock = MockGateway(REPO_ROOT)
    mock.start()
    try:
        run_case("real snapshot", lambda f: case_real_snapshot(mock, f), fails)
        run_case("history", lambda f: case_history(mock, f), fails)
        run_case("detail", lambda f: case_detail(mock, f), fails)
        run_case("run", lambda f: case_run(mock, f), fails)
        run_case("node output", lambda f: case_node_output(mock, f), fails)
        run_case("node action", lambda f: case_node_action(mock, f), fails)
        run_case("workflow report", lambda f: case_workflow_report(mock, f), fails)
        run_case("review previews", lambda f: case_review_previews(mock, f), fails)
        run_case("knowledge files", lambda f: case_knowledge_files(mock, f), fails)
        run_case("offline", case_offline, fails)
        run_case("fixture approval guard", lambda f: case_fixture_approval_guard(mock, f), fails)
    finally:
        mock.stop()

    print(f"\n{len(fails)} failed" if fails else "\nALL PASS")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
