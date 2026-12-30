"""业务线投影（World 业务线分页的后端）。

- 注册表：`knowledge/orgs/business-lines.json`（只读；`knowledge_dirs` 指向已有 canonical 知识域）。
- 真实进度：只投影 gateway (:8790) 的 SOP 运行（`/api/sops` + `/api/runs/{rid}`），
  步骤按注册表 `sop_node` 映射节点状态；没有运行就是「未运行」，不伪造进度。
- 历史运行：同一 gateway 的 `/api/runs?sop_id=...&stats=1`（最近 N 次 + 节点统计），
  只读投影给业务线步骤页做历史列表与进度变化条；拉取失败只标不可用，不编造。
- 「跑一次」：把命令转发给 gateway `POST /api/sops/{sop_id}/runs`（运行账仍由 gateway 写）。
- gateway 离线：仍返回注册表结构，步骤标 unknown，页面可用。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from .paths import data_dir as _data_dir
from .previews import load_previews

REGISTRY_REL = Path("knowledge/orgs/business-lines.json")
HISTORY_LIMIT = 12  # 每条 SOP 只展示最近 N 次运行（更早的记录仍在运行账 sop.sqlite 里）
ARTIFACT_LIMIT = 24  # 单个节点一次最多列出的产出文件数
ARTIFACT_PREVIEW_CHARS = 12000  # 单个产出文件预览上限（字符）
ARTIFACT_MAX_BYTES = 5 * 1024 * 1024  # 超过则拒绝读取
KNOWLEDGE_FILE_LIMIT = 80  # 业务线页最多列出的知识域文件数（含跨线只读参考文件）
REPORT_DOC_LIMIT = 60_000  # 成果汇报里单个 Markdown 文档最多返回的字符数
REPORT_MAX_DOCS = 12  # 成果汇报最多内联渲染的 Markdown 文档数
REVIEW_ARTIFACT_LIMIT = 16  # 审批待审区最多列出的产出文件数（本步 + 上游）
TEXT_EXTS = {".jsonl", ".json", ".md", ".txt", ".csv", ".log", ".yaml", ".yml"}
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

RUN_LABELS = {
    "done": "已完成",
    "waiting_agent": "等待上工",
    "running": "运行中",
    "failed": "失败",
}
STEP_LABELS = {
    "done": "完成",
    "failed": "失败",
    "agent_ready": "停等上工",
    "agent_working": "执行中",
    "ready": "待执行",
    "pending": "待执行",
}
# 已接入自动上工 worker 的 SOP：内部 agent 节点不再等饲主领卡（与 scripts/sop_agent_worker.py 的定时业务线范围一致）
AUTO_AGENT_SOPS = {
    "sop-trend-daily", "sop-blogger-loop", "sop-video-craft-study",
    "sop-oss-followup", "sop-oss-contribution", "sop-growth-paper-notes",
    "sop-life-circle-language", "sop-world-foundation-check",
}


class BusinessLineError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_iso(value) -> datetime | None:
    """解析运行时间（兼容带/不带时区、空格分隔与 Z 结尾的旧记录）。"""
    if not value:
        return None
    t = str(value).strip().replace(" ", "T")
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(t)
    except ValueError:
        return None


def _duration_s(started, finished) -> int | None:
    a, b = _parse_iso(started), _parse_iso(finished)
    if a is None or b is None:
        return None
    if (a.tzinfo is None) != (b.tzinfo is None):  # 旧记录混用有无时区时按本地钟点比较
        a, b = a.replace(tzinfo=None), b.replace(tzinfo=None)
    sec = int((b - a).total_seconds())
    return sec if sec >= 0 else None


SCHEDULE_KINDS = ("daily", "every_n_days")


def _parse_hhmm(value: str) -> tuple[int, int] | None:
    try:
        hh, mm = str(value or "").strip().split(":")
        h, m = int(hh), int(mm)
    except (ValueError, AttributeError):
        return None
    if 0 <= h <= 23 and 0 <= m <= 59:
        return h, m
    return None


def schedule_info(sched, now: datetime | None = None) -> dict | None:
    """注册表 schedule 字段 → 展示标签 + 下一次触发时间（本地时区）。"""
    if not isinstance(sched, dict):
        return None
    kind = sched.get("kind")
    hm = _parse_hhmm(sched.get("time"))
    if kind not in SCHEDULE_KINDS or hm is None:
        return None
    now = now or datetime.now().astimezone()
    tz = now.tzinfo
    h, m = hm
    if kind == "daily":
        label = f"每日 {h:02d}:{m:02d}"
        cand = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if cand <= now:
            cand = cand + timedelta(days=1)
    else:
        days = sched.get("days")
        if not isinstance(days, int) or isinstance(days, bool) or days < 1:
            return None
        try:
            anchor = datetime.strptime(str(sched.get("anchor") or ""), "%Y-%m-%d").date()
        except ValueError:
            return None
        label = f"每隔 {days} 天 {h:02d}:{m:02d}"
        today = now.date()
        cand = None
        for offset in range(0, days * 2 + 2):
            d = today + timedelta(days=offset)
            delta = (d - anchor).days
            if delta < 0 or delta % days != 0:
                continue
            t = datetime(d.year, d.month, d.day, h, m, tzinfo=tz)
            if t > now:
                cand = t
                break
        if cand is None:
            return None
    return {
        "kind": kind,
        "time": f"{h:02d}:{m:02d}",
        "days": sched.get("days") if kind == "every_n_days" else None,
        "anchor": sched.get("anchor") if kind == "every_n_days" else None,
        "runner": sched.get("runner") or "sop",
        "label": label,
        "next_run": cand.isoformat(timespec="seconds"),
        "next_run_label": cand.strftime("%m-%d %H:%M"),
    }


class BusinessLines:
    def __init__(self, root: Path, gateway_base: str | None = None,
                 timeout: float = 1.5, cache_ttl: float = 4.0):
        self.root = Path(root).resolve()
        self.gateway_base = (gateway_base or os.environ.get("WB_GATEWAY", "http://127.0.0.1:8790")).rstrip("/")
        self.timeout = timeout
        self.cache_ttl = cache_ttl
        self._lock = threading.Lock()
        self._gw_cache: dict | None = None
        self._gw_ts = -1e9

    # ---------------------------------------------------------------- registry
    def _load_registry(self) -> dict:
        p = self.root / REGISTRY_REL
        return json.loads(p.read_text(encoding="utf-8"))

    def _find(self, reg: dict, line_id: str) -> dict:
        line = next((l for l in reg.get("lines") or [] if l.get("id") == line_id), None)
        if line is None:
            raise BusinessLineError(404, f"未找到业务线 {line_id}")
        return line

    def _find_workflow(self, line: dict, wf_id: str) -> dict:
        wf = next((w for w in line.get("workflows") or [] if w.get("id") == wf_id), None)
        if wf is None:
            raise BusinessLineError(404, f"业务线「{line.get('name')}」下未找到工作流 {wf_id}")
        return wf

    def _sanitize(self, text) -> str | None:
        if not text:
            return None
        s = str(text).replace(str(self.root) + "/", "").replace(str(self.root), ".")
        s = " ".join(s.split())
        return s[:200] or None

    # ---------------------------------------------------------------- gateway
    def _opener(self):
        # 本机 gateway 直连，绕过环境代理（http_proxy 会劫持 localhost）
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _get(self, path: str):
        req = urllib.request.Request(self.gateway_base + path, headers={"Accept": "application/json"})
        with self._opener().open(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def _post(self, path: str, body: dict | None = None, timeout: float = 30.0):
        data = json.dumps(body or {}).encode("utf-8")
        req = urllib.request.Request(
            self.gateway_base + path, data=data, method="POST",
            headers={"Accept": "application/json", "Content-Type": "application/json"})
        with self._opener().open(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8")
            return json.loads(raw) if raw else {}

    def _history_rows(self, rows, sid: str) -> list[dict] | None:
        """从 gateway /api/runs 响应里筛出该 SOP 的历史运行并脱敏。"""
        if not isinstance(rows, list):
            return None
        out = []
        for r in rows:
            if not isinstance(r, dict) or r.get("sop_id") != sid:
                continue
            item = {"id": r.get("id"), "status": r.get("status"),
                    "started": r.get("started"), "finished": r.get("finished"),
                    "note": self._sanitize(r.get("note"))}
            for k in ("steps_total", "steps_done", "steps_failed"):
                v = r.get(k)
                item[k] = v if isinstance(v, int) and not isinstance(v, bool) else None
            out.append(item)
        return out[:HISTORY_LIMIT]

    def _gateway_snapshot(self, force: bool = False) -> dict:
        now = time.monotonic()
        with self._lock:
            if not force and self._gw_cache is not None and now - self._gw_ts < self.cache_ttl:
                return self._gw_cache
        out = {"available": False, "error": None, "sops": {}}
        try:
            sops = self._get("/api/sops")
            if not isinstance(sops, list):
                raise ValueError("gateway /api/sops 返回非列表")
            for sop in sops:
                sid = sop.get("id")
                if not sid:
                    continue
                entry = {"name": sop.get("name"), "last_run": sop.get("last_run"), "nodes": {}}
                last = sop.get("last_run")
                if last and last.get("id"):
                    try:
                        detail = self._get(f"/api/runs/{urllib.parse.quote(str(last['id']), safe='')}")
                        nodes = {}
                        for n in detail.get("nodes") or []:
                            nodes[str(n.get("node"))] = {
                                "status": n.get("status"),
                                "summary": self._sanitize(n.get("summary")),
                                "assignee": n.get("assignee"),
                                "started": n.get("started"),
                                "finished": n.get("finished"),
                                "approval": bool(n.get("approval")),
                                "approved_by": n.get("approved_by"),
                                "approved_at": n.get("approved_at"),
                            }
                        entry["nodes"] = nodes
                        entry["run_detail"] = {"status": detail.get("status"),
                                               "note": self._sanitize(detail.get("note"))}
                    except Exception:  # noqa: BLE001 — 单次详情失败不拖垮整页
                        entry["run_detail"] = None
                hist = None
                try:
                    q = urllib.parse.urlencode({"sop_id": sid, "limit": HISTORY_LIMIT, "stats": 1})
                    rows = self._get(f"/api/runs?{q}")
                    hist = self._history_rows(rows, sid)
                    if hist is None:
                        raise ValueError("gateway /api/runs 返回非列表")
                    if not hist and isinstance(rows, list) and any(
                            isinstance(r, dict) and r.get("sop_id") != sid for r in rows):
                        # 兼容未支持 sop_id 过滤的旧 gateway：放宽 limit 后本地过滤
                        hist = self._history_rows(self._get("/api/runs?limit=200"), sid) or []
                except Exception:  # noqa: BLE001 — 历史拉取失败只标不可用
                    hist = None
                entry["history"] = hist
                out["sops"][sid] = entry
            out["available"] = True
        except Exception as exc:  # noqa: BLE001 — gateway 掉线=仍展示注册表
            out["available"] = False
            out["error"] = f"{type(exc).__name__}: {exc}"[:160]
        with self._lock:
            self._gw_cache = out
            self._gw_ts = time.monotonic()
        return out

    # ---------------------------------------------------------------- knowledge files
    def _knowledge_ref_sources(self, line: dict, reg: dict | None) -> list[dict]:
        """解析 knowledge_ref_lines：返回被引用业务线的只读知识域来源清单。"""
        reg = reg or {}
        by_id = {str(l.get("id")): l for l in reg.get("lines") or []}
        out: list[dict] = []
        for rid in line.get("knowledge_ref_lines") or []:
            target = by_id.get(str(rid))
            if not target or target.get("status") != "connected":
                continue
            for d in target.get("knowledge_dirs") or []:
                rel_dir = str(d or "").strip().strip("/")
                if not rel_dir or ".." in Path(rel_dir).parts or not rel_dir.startswith("knowledge/"):
                    continue
                out.append({"dir": rel_dir, "source_line_id": str(rid),
                            "source_line_name": target.get("name") or str(rid), "ref": True})
        return out

    def _knowledge_file_list(self, line: dict, limit: int | None = KNOWLEDGE_FILE_LIMIT,
                             reg: dict | None = None) -> list[dict]:
        """列出该业务线知识域文件 + 声明的跨线只读参考文件（不触及其他目录）。"""
        own_dirs = [str(d or "").strip().strip("/") for d in (line.get("knowledge_dirs") or [])]
        sources = [{"dir": d, "source_line_id": line.get("id"),
                    "source_line_name": line.get("name") or line.get("id"), "ref": False}
                   for d in own_dirs]
        sources += self._knowledge_ref_sources(line, reg)
        out: list[dict] = []
        seen: set[str] = set()
        knowledge_root = (self.root / "knowledge").resolve()
        for src in sources:
            rel_dir = src["dir"]
            if not rel_dir or ".." in Path(rel_dir).parts or not rel_dir.startswith("knowledge/"):
                continue
            root = (self.root / rel_dir).resolve()
            try:
                root.relative_to(knowledge_root)
            except ValueError:
                continue
            if not root.is_dir():
                continue
            try:
                files = sorted(root.rglob("*"))
            except (OSError, ValueError):
                continue
            group: list[dict] = []
            for f in files:
                if f.name.startswith(".") or f.name.startswith("_"):
                    continue
                try:
                    target = f.resolve()
                    target.relative_to(root)
                    if not target.is_file():
                        continue
                    st = target.stat()
                except (OSError, ValueError):
                    continue
                rel = target.relative_to(self.root.resolve()).as_posix()
                if rel in seen:
                    continue
                seen.add(rel)
                group.append({
                    "path": rel,
                    "name": target.name,
                    "dir": rel_dir,
                    "source_line_id": src["source_line_id"],
                    "source_line_name": src["source_line_name"],
                    "ref": bool(src["ref"]),
                    "size": st.st_size,
                    "mtime": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds"),
                    "ext": target.suffix.lower(),
                    "previewable": target.suffix.lower() in TEXT_EXTS and st.st_size <= ARTIFACT_MAX_BYTES,
                })
            group.sort(key=lambda x: (str(x.get("mtime") or ""), str(x.get("path") or "")), reverse=True)
            out.extend(group)
        if limit is not None:
            out = out[:limit]
        return out

    def knowledge_file(self, line_id: str, path: str) -> dict:
        """读取业务线知识域（含跨线只读参考）里的一个文本文件。"""
        reg = self._load_registry()
        line = self._find(reg, line_id)
        rel = str(path or "").strip()
        if not rel or rel.startswith("/") or ".." in Path(rel).parts:
            raise BusinessLineError(400, "非法知识库文件路径")
        meta = next((f for f in self._knowledge_file_list(line, reg=reg, limit=None)
                     if f.get("path") == rel), None)
        if meta is None:
            raise BusinessLineError(404, "该文件不在本业务线知识目录中")
        if not meta.get("previewable"):
            raise BusinessLineError(415, "该文件不是可预览的文本文件，或体积超过上限")
        knowledge_root = (self.root / "knowledge").resolve()
        try:
            target = (self.root / rel).resolve()
            target.relative_to(knowledge_root)
            if not target.is_file():
                raise BusinessLineError(404, "知识库文件不存在")
            raw = target.read_bytes()
        except BusinessLineError:
            raise
        except (OSError, ValueError) as exc:
            raise BusinessLineError(400, f"读取知识库文件失败：{type(exc).__name__}") from exc
        text = raw.decode("utf-8", errors="replace")
        total = len(text)
        truncated = total > ARTIFACT_PREVIEW_CHARS
        return {
            "ok": True,
            "path": rel,
            "name": meta.get("name"),
            "size": meta.get("size"),
            "mtime": meta.get("mtime"),
            "content": text[:ARTIFACT_PREVIEW_CHARS],
            "truncated": truncated,
            "chars_total": total,
            "lines_total": text.count("\n") + (0 if text.endswith("\n") or not text else 1),
        }

    # ---------------------------------------------------------------- projection
    def _project_workflow(self, wf: dict, gw: dict, line_id: str | None = None,
                          previews: list[dict] | None = None) -> dict:
        steps_def = wf.get("steps") or []
        sop_id = wf.get("sop_id")
        sop_entry = gw["sops"].get(sop_id) if sop_id else None
        last_run = (sop_entry or {}).get("last_run")
        run_detail = (sop_entry or {}).get("run_detail") or {}
        nodes = (sop_entry or {}).get("nodes") or {}
        wf_previews = [
            p for p in (previews or [])
            if (not p.get("line_id") or p.get("line_id") == line_id)
            and (not p.get("workflow_id") or p.get("workflow_id") == wf.get("id"))
        ]
        has_approval_step = any(
            bool(st.get("approval")) or st.get("kind") == "approval" for st in steps_def
        )
        run_date = self._run_date({}, last_run or {}) if (has_approval_step and sop_id and gw["available"]) else None
        step_arts: dict[str, list[dict]] = {}
        if run_date:
            for st_def in steps_def:
                step_arts[str(st_def.get("id"))] = self._node_artifacts(st_def, run_date)

        steps = []
        done = 0
        for idx, st in enumerate(steps_def):
            node_key = str(st.get("sop_node") or st.get("id"))
            raw_status = None
            node = None
            if sop_id and gw["available"]:
                node = nodes.get(node_key)
                raw_status = node.get("status") if node else None
            if not sop_id:
                status, label = "todo", "专家手动执行"
            elif not gw["available"]:
                status, label = "unknown", "进度不可用"
            elif node is None:
                status, label = "todo", "待执行"
            else:
                status = raw_status if raw_status in STEP_LABELS else "pending"
                label = STEP_LABELS.get(status, str(raw_status or "待执行"))
            if status == "done":
                done += 1
            is_approval = bool(st.get("approval")) or st.get("kind") == "approval"
            approved_by = node.get("approved_by") if node else None
            pending_approval = bool(is_approval and status == "agent_ready" and not approved_by)
            if pending_approval:
                label = "待饲主审批"
            elif is_approval and status == "agent_ready" and approved_by:
                label = "已批准 · 待执行"
            elif is_approval and status == "agent_working":
                label = "已批准 · 执行中"
            elif sop_id in AUTO_AGENT_SOPS and status == "agent_ready":
                label = "等待自动上工"
            elif sop_id in AUTO_AGENT_SOPS and status == "agent_working":
                label = "自动上工中"
            step_id = str(st.get("id"))
            step_previews = [p for p in wf_previews if p.get("step_id") == step_id]
            review_artifacts: list[dict] = []
            review_previews: list[dict] = []
            if is_approval:
                # 待审区挂上本工作流的全部当前预览（视频/封面草稿），审批时先看成品再决定
                review_previews = list(wf_previews)
                # 待审产出：本审批步自己的 outputs 优先；没有就先给上游步骤产出（由近到远）
                seen_art: set[tuple[str, str]] = set()
                sources = [(st, step_arts.get(step_id) or [])]
                for prev in reversed(steps_def[:idx]):
                    sources.append((prev, step_arts.get(str(prev.get("id"))) or []))
                # 工作流已挂当前预览（slug=项目目录）时，业务项目产出只保留当前项目，避免混入其他期稿件
                subject_prefixes = [f"business/{p.get('slug')}/" for p in wf_previews if p.get("slug")]
                all_cand = [a.get("path", "") for _, arts in sources for a in arts]
                has_subject = any(
                    path.startswith(tuple(subject_prefixes)) for path in all_cand
                ) if subject_prefixes else False
                for src_def, arts in sources:
                    cands = []
                    for a in arts:
                        apath = str(a.get("path") or "")
                        if (has_subject and apath.startswith("business/")
                                and not apath.startswith(tuple(subject_prefixes))):
                            continue
                        cands.append(a)
                    # 待审区：文档优先，历史 runs/ 记录只带最新一份，避免旧发布包刷屏
                    non_runs = [a for a in cands if not str(a.get("path") or "").startswith("runs/")]
                    runs = [a for a in cands if str(a.get("path") or "").startswith("runs/")][:1]
                    for a in non_runs + runs:
                        apath = str(a.get("path") or "")
                        key = (str(src_def.get("id")), apath)
                        if key in seen_art:
                            continue
                        seen_art.add(key)
                        review_artifacts.append({
                            "step_id": src_def.get("id"),
                            "step_name": src_def.get("name"),
                            "path": a.get("path"),
                            "name": a.get("name"),
                            "size": a.get("size"),
                            "mtime": a.get("mtime"),
                            "ext": a.get("ext"),
                            "previewable": a.get("previewable"),
                        })
                        if len(review_artifacts) >= REVIEW_ARTIFACT_LIMIT:
                            break
                    if len(review_artifacts) >= REVIEW_ARTIFACT_LIMIT:
                        break
            steps.append({
                "id": st.get("id"),
                "name": st.get("name"),
                "skill": st.get("skill"),
                "kind": st.get("kind"),
                "approval": is_approval,
                "approval_pending": pending_approval,
                "approved_by": approved_by,
                "approved_at": node.get("approved_at") if node else None,
                "acceptance": st.get("acceptance"),
                "sop_node": st.get("sop_node"),
                "status": status,
                "status_label": label,
                "summary": node.get("summary") if node else None,
                "assignee": node.get("assignee") if node else None,
                "finished": node.get("finished") if node else None,
                "previews": step_previews,
                "review_artifacts": review_artifacts,
                "review_previews": review_previews,
            })

        pending_approvals = [
            {"id": s["id"], "name": s["name"],
             "review_count": len(s.get("review_artifacts") or []),
             "preview_count": len(s.get("review_previews") or [])}
            for s in steps if s["approval_pending"]
        ]
        total = len(steps)
        if not sop_id:
            wf_status, wf_label = "unbound", "手动执行 · 未绑定 SOP"
            runnable, blocked_reason = False, "尚未绑定可执行 SOP，由条线专家手动执行"
        elif not gw["available"]:
            wf_status, wf_label = "unavailable", "gateway 离线"
            runnable, blocked_reason = False, "workbench gateway 离线，无法获取运行进度或触发运行"
        elif not last_run:
            wf_status, wf_label = "not_run", "未运行"
            runnable, blocked_reason = True, None
        else:
            rs = str(last_run.get("status") or "")
            wf_status = rs if rs in RUN_LABELS else "running"
            wf_label = RUN_LABELS.get(rs, rs or "运行中")
            runnable, blocked_reason = True, None
        if pending_approvals:
            wf_label = "待你审批"

        last = None
        if last_run:
            last = {
                "id": last_run.get("id"),
                "status": last_run.get("status"),
                "status_label": RUN_LABELS.get(str(last_run.get("status") or ""), last_run.get("status")),
                "started": last_run.get("started"),
                "finished": last_run.get("finished"),
                "note": run_detail.get("note"),
            }
        raw_history = (sop_entry or {}).get("history") if sop_id else None
        history_loaded = isinstance(raw_history, list)
        history = []
        for r in raw_history if history_loaded else []:
            rs_h = str(r.get("status") or "")
            h_total, h_done, h_failed = r.get("steps_total"), r.get("steps_done"), r.get("steps_failed")
            history.append({
                "id": r.get("id"),
                "status": rs_h,
                "status_label": RUN_LABELS.get(rs_h, rs_h or "未知"),
                "started": r.get("started"),
                "finished": r.get("finished"),
                "duration_s": _duration_s(r.get("started"), r.get("finished")),
                "note": r.get("note"),
                "steps_total": h_total,
                "steps_done": h_done,
                "steps_failed": h_failed,
                "pct": (round(h_done * 100 / h_total)
                        if isinstance(h_total, int) and h_total > 0 and isinstance(h_done, int) else None),
                "current": bool(last_run and r.get("id") == last_run.get("id")),
            })
        sched = schedule_info(wf.get("schedule"))
        return {
            "id": wf.get("id"),
            "name": wf.get("name"),
            "desc": wf.get("desc"),
            "trigger": wf.get("trigger"),
            "run_mode": wf.get("run_mode"),
            "schedule": sched,
            "schedule_label": sched["label"] if sched else None,
            "next_run": sched["next_run"] if sched else None,
            "next_run_label": sched["next_run_label"] if sched else None,
            "sop_id": sop_id,
            "runnable": runnable,
            "run_blocked_reason": blocked_reason,
            "has_approval": any(s["approval"] for s in steps),
            "pending_approvals": pending_approvals,
            "previews": wf_previews,
            "history": history,
            "history_loaded": history_loaded,
            "progress": {
                "steps_total": total,
                "steps_done": done,
                "pct": round(done * 100 / total) if total else 0,
                "status": wf_status,
                "status_label": wf_label,
                "last_run": last,
            },
            "steps": steps,
        }

    def _project_line(self, line: dict, gw: dict, reg: dict | None = None,
                      previews: list[dict] | None = None) -> dict:
        workflows = [self._project_workflow(wf, gw, line.get("id"), previews)
                     for wf in (line.get("workflows") or [])]
        total = sum(w["progress"]["steps_total"] for w in workflows)
        done = sum(w["progress"]["steps_done"] for w in workflows)
        stamps = []
        for w in workflows:
            lr = w["progress"].get("last_run")
            if lr and lr.get("started"):
                stamps.append(str(lr.get("finished") or lr.get("started")))
        connected = line.get("status") == "connected"
        next_sched = None
        pending_approvals = []
        for w in workflows:
            if w.get("next_run") and (next_sched is None or w["next_run"] < next_sched["next_run"]):
                next_sched = {"workflow_id": w.get("id"), "workflow_name": w.get("name"),
                              "label": w.get("schedule_label"), "next_run": w.get("next_run"),
                              "next_run_label": w.get("next_run_label")}
            for pa in w.get("pending_approvals") or []:
                pending_approvals.append({
                    "workflow_id": w.get("id"), "workflow_name": w.get("name"),
                    "step_id": pa.get("id"), "step_name": pa.get("name"),
                    "review_count": pa.get("review_count") or 0,
                    "preview_count": pa.get("preview_count") or 0,
                })
        ref_sources = self._knowledge_ref_sources(line, reg)
        ref_groups: dict[str, dict] = {}
        for src in ref_sources:
            g = ref_groups.setdefault(src["source_line_id"], {
                "line_id": src["source_line_id"], "name": src["source_line_name"], "dirs": []})
            if src["dir"] not in g["dirs"]:
                g["dirs"].append(src["dir"])
        return {
            "id": line.get("id"),
            "name": line.get("name"),
            "icon": line.get("icon"),
            "status": line.get("status"),
            "status_label": "已接通" if connected else "未接入",
            "summary": line.get("summary"),
            "note": line.get("note"),
            "expert": line.get("expert"),
            "knowledge_dirs": line.get("knowledge_dirs") or [],
            "knowledge_ref_lines": line.get("knowledge_ref_lines") or [],
            "knowledge_refs": list(ref_groups.values()),
            "knowledge_files": self._knowledge_file_list(line, reg=reg),
            "skills": line.get("skills") or [],
            "workflow_count": len(workflows),
            "next_schedule": next_sched,
            "pending_approvals": pending_approvals,
            "progress": {
                "steps_total": total,
                "steps_done": done,
                "pct": round(done * 100 / total) if total else 0,
                "last_activity": max(stamps) if stamps else None,
            },
            "workflows": workflows,
        }

    def snapshot(self, force: bool = False) -> dict:
        try:
            reg = self._load_registry()
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "error": f"注册表读取失败：{type(exc).__name__}: {exc}",
                    "gateway": {"available": False, "base": self.gateway_base, "error": None},
                    "lines": [], "summary": {"lines": 0, "connected": 0, "pending": 0},
                    "updated_at": _now_iso()}
        gw = self._gateway_snapshot(force=force)
        previews = load_previews(_data_dir(self.root))
        lines = [self._project_line(l, gw, reg, previews) for l in reg.get("lines") or []]
        return {
            "available": True,
            "updated_at": _now_iso(),
            "gateway": {"available": gw["available"], "base": self.gateway_base, "error": gw["error"]},
            "rules": reg.get("rules") or {},
            "summary": {
                "lines": len(lines),
                "connected": sum(1 for l in lines if l["status"] == "connected"),
                "pending": sum(1 for l in lines if l["status"] != "connected"),
                "pending_approvals": sum(len(l.get("pending_approvals") or []) for l in lines),
            },
            "lines": lines,
        }

    def detail(self, line_id: str) -> dict:
        snap = self.snapshot()
        if not snap.get("available"):
            raise BusinessLineError(503, snap.get("error") or "业务线数据不可用")
        line = next((l for l in snap["lines"] if l["id"] == line_id), None)
        if line is None:
            raise BusinessLineError(404, f"未找到业务线 {line_id}")
        return {"available": True, "updated_at": snap["updated_at"], "gateway": snap["gateway"],
                "rules": snap.get("rules") or {}, "line": line}

    # ---------------------------------------------------------------- node outputs
    def _clean_text(self, text, limit: int | None = None) -> str | None:
        """多行文本脱敏：去掉仓库根绝对路径（保留换行），可选截断。"""
        if text is None:
            return None
        s = str(text).replace(str(self.root) + "/", "").replace(str(self.root), ".")
        if limit is not None and len(s) > limit:
            s = s[:limit]
        return s if s.strip() else None

    def _skill_data_root(self, skill: str) -> Path | None:
        skill = str(skill or "").strip()
        if not skill or ".." in Path(skill).parts:
            return None
        base = (_data_dir(self.root) / "skills" / skill).resolve()
        try:
            base.relative_to(_data_dir(self.root).resolve())
        except ValueError:
            return None
        return base if base.is_dir() else None

    @staticmethod
    def _find_step(wf: dict, node_id: str) -> dict | None:
        for st in wf.get("steps") or []:
            if str(st.get("id")) == node_id or str(st.get("sop_node") or "") == node_id:
                return st
        return None

    @staticmethod
    def _run_date(node: dict, run: dict) -> str | None:
        # {date} 取运行触发日（run.started）优先：自动上工跨零点时节点执行日会跳到次日，
        # 但节点落盘文件按运行日期命名（如 followup-{date}.md），用节点日会匹配不到。
        for value in (run.get("started"), node.get("started"), node.get("finished")):
            s = str(value or "")
            if len(s) >= 10 and _DATE_RE.match(s[:10]):
                return s[:10]
        return None

    def _artifact_root(self, skill: str, rel: str) -> Path | None:
        """产出路径根：knowledge/ 与 skills/ 相对仓库根，其余相对技能数据目录。"""
        if rel.startswith(("knowledge/", "skills/", "business/")):
            return self.root.resolve()
        return self._skill_data_root(skill)

    def _node_artifacts(self, step: dict, date: str | None) -> list[dict]:
        patterns = step.get("outputs") or []
        if not date or not patterns:
            return []
        out: list[dict] = []
        seen: set[str] = set()
        for pat in patterns:
            pat = str(pat or "").strip().replace("{date}", date)
            if not pat or pat.startswith("/") or ".." in Path(pat).parts:
                continue
            root = self._artifact_root(step.get("skill"), pat)
            if root is None:
                continue
            try:
                matches = sorted(root.glob(pat), key=lambda p: (-(p.stat().st_mtime if p.is_file() else 0), p.name))
            except (OSError, ValueError):
                continue
            for f in matches:
                if len(out) >= ARTIFACT_LIMIT:
                    return out
                if f.name.startswith(".") or f.name.startswith("_"):
                    continue
                try:
                    target = f.resolve()
                    target.relative_to(root)
                    if not target.is_file():
                        continue
                    st = target.stat()
                except (OSError, ValueError):
                    continue
                rel = target.relative_to(root).as_posix()
                if rel in seen:
                    continue
                seen.add(rel)
                out.append({
                    "path": rel,
                    "name": target.name,
                    "size": st.st_size,
                    "mtime": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds"),
                    "ext": target.suffix.lower(),
                    "previewable": target.suffix.lower() in TEXT_EXTS and st.st_size <= ARTIFACT_MAX_BYTES,
                })
        return out

    def _resolve_run(self, wf: dict, run_id: str | None) -> tuple[str | None, str | None]:
        """返回 (run_id, error)。不传 run_id 取该 SOP 最近一次运行。"""
        sop_id = wf.get("sop_id")
        if run_id:
            return str(run_id), None
        gw = self._gateway_snapshot(force=False)
        if not gw["available"]:
            return None, "gateway 离线，节点产出暂不可用"
        entry = gw["sops"].get(sop_id) if sop_id else None
        last = (entry or {}).get("last_run") or {}
        rid = last.get("id")
        if not rid:
            raise BusinessLineError(404, "该 SOP 暂无运行记录，运行一次后这里会出现节点产出")
        return str(rid), None

    def node_output(self, line_id: str, workflow_id: str, node_id: str,
                    run_id: str | None = None) -> dict:
        """节点详情：执行日志 + 该次运行落盘的中间产出清单（只读、白名单模式）。"""
        reg = self._load_registry()
        line = self._find(reg, line_id)
        wf = self._find_workflow(line, workflow_id)
        step = self._find_step(wf, node_id)
        if step is None:
            raise BusinessLineError(404, f"工作流「{wf.get('name')}」中未找到节点 {node_id}")
        if not wf.get("sop_id"):
            raise BusinessLineError(409, "该工作流未绑定 SOP，暂无节点运行产出")
        rid, err = self._resolve_run(wf, run_id)
        if err:
            raise BusinessLineError(503, err)
        try:
            detail = self._get(f"/api/runs/{urllib.parse.quote(str(rid), safe='')}")
        except urllib.error.HTTPError as exc:
            raise BusinessLineError(404 if exc.code == 404 else 502, f"读取运行详情失败：HTTP {exc.code}") from exc
        except Exception as exc:  # noqa: BLE001
            raise BusinessLineError(503, f"gateway 不可达：{type(exc).__name__}: {exc}") from exc
        key = str(step.get("sop_node") or step.get("id"))
        node = next((n for n in detail.get("nodes") or []
                     if str(n.get("node")) in (key, str(step.get("id")), node_id)), None)
        if node is None:
            raise BusinessLineError(404, f"运行 {rid} 中没有节点 {key}")
        raw_status = node.get("status")
        date = self._run_date(node, detail)
        artifacts = self._node_artifacts(step, date)
        gw = self._gateway_snapshot(force=False)
        last = ((gw["sops"].get(wf.get("sop_id")) or {}).get("last_run") or {}).get("id")
        return {
            "ok": True,
            "line": line_id,
            "workflow": workflow_id,
            "node_id": step.get("id"),
            "run": {
                "id": detail.get("id"),
                "status": detail.get("status"),
                "status_label": RUN_LABELS.get(str(detail.get("status") or ""), detail.get("status")),
                "started": detail.get("started"),
                "finished": detail.get("finished"),
                "note": self._sanitize(detail.get("note")),
                "current": bool(last and detail.get("id") == last),
            },
            "node": {
                "id": step.get("id"),
                "name": step.get("name"),
                "kind": step.get("kind"),
                "status": raw_status if raw_status in STEP_LABELS else raw_status,
                "status_label": STEP_LABELS.get(str(raw_status), str(raw_status or "待执行")),
                "attempt": node.get("attempt"),
                "assignee": node.get("assignee"),
                "exit_code": node.get("exit_code"),
                "started": node.get("started"),
                "finished": node.get("finished"),
                "summary": self._sanitize(node.get("summary")),
                "log": self._clean_text(node.get("log_tail"), 6000),
            },
            "date": date,
            "artifacts": artifacts,
            "outputs_configured": bool(step.get("outputs")),
        }

    def artifact_content(self, line_id: str, workflow_id: str, node_id: str,
                         path: str, run_id: str | None = None) -> dict:
        """读取某个节点的某个中间产出（仅限 outputs 白名单内的文本文件）。"""
        reg = self._load_registry()
        line = self._find(reg, line_id)
        wf = self._find_workflow(line, workflow_id)
        step = self._find_step(wf, node_id)
        if step is None:
            raise BusinessLineError(404, f"工作流「{wf.get('name')}」中未找到节点 {node_id}")
        info = self.node_output(line_id, workflow_id, node_id, run_id)
        art = next((a for a in info.get("artifacts") or [] if a.get("path") == path), None)
        if art is None:
            raise BusinessLineError(404, "该文件不在节点中间产出清单中")
        if not art.get("previewable"):
            raise BusinessLineError(415, "该产出不是可预览的文本文件，或体积超过上限")
        root = self._artifact_root(step.get("skill"), path)
        if root is None:
            raise BusinessLineError(404, "技能数据目录不存在")
        try:
            target = (root / path).resolve()
            target.relative_to(root)
            if not target.is_file():
                raise BusinessLineError(404, "产出文件不存在")
            raw = target.read_bytes()
        except BusinessLineError:
            raise
        except (OSError, ValueError) as exc:
            raise BusinessLineError(400, f"读取产出失败：{type(exc).__name__}") from exc
        text = raw.decode("utf-8", errors="replace")
        total = len(text)
        truncated = total > ARTIFACT_PREVIEW_CHARS
        return {
            "ok": True,
            "path": path,
            "name": art.get("name"),
            "size": art.get("size"),
            "content": text[:ARTIFACT_PREVIEW_CHARS],
            "truncated": truncated,
            "chars_total": total,
            "lines_total": text.count("\n") + (0 if text.endswith("\n") or not text else 1),
        }

    def _read_artifact_text(self, step: dict, path: str, limit: int) -> dict | None:
        """读取单个白名单产出文本（成果汇报用）；失败返回 None。"""
        root = self._artifact_root(step.get("skill"), path)
        if root is None:
            return None
        try:
            target = (root / path).resolve()
            target.relative_to(root)
            if not target.is_file():
                return None
            raw = target.read_bytes()
        except (OSError, ValueError):
            return None
        text = raw.decode("utf-8", errors="replace")
        total = len(text)
        return {
            "content": self._clean_text(text[:limit]) or "",
            "chars_total": total,
            "truncated": total > limit,
            "lines_total": text.count("\n") + (0 if text.endswith("\n") or not text else 1),
        }

    def workflow_report(self, line_id: str, workflow_id: str, run_id: str | None = None) -> dict:
        """工作流成果汇报：把最近一次运行的关键产出汇总成一份可读报告（Markdown 正文 + 文件清单）。"""
        reg = self._load_registry()
        line = self._find(reg, line_id)
        wf = self._find_workflow(line, workflow_id)
        if not wf.get("sop_id"):
            raise BusinessLineError(409, "该工作流未绑定 SOP，暂无成果汇报")
        rid, err = self._resolve_run(wf, run_id)
        if err:
            raise BusinessLineError(503, err)
        try:
            detail = self._get(f"/api/runs/{urllib.parse.quote(str(rid), safe='')}")
        except urllib.error.HTTPError as exc:
            raise BusinessLineError(404 if exc.code == 404 else 502, f"读取运行详情失败：HTTP {exc.code}") from exc
        except Exception as exc:  # noqa: BLE001
            raise BusinessLineError(503, f"gateway 不可达：{type(exc).__name__}: {exc}") from exc
        if not isinstance(detail, dict):
            raise BusinessLineError(502, "gateway 返回的运行详情格式异常")
        node_map = {str(n.get("node")): n for n in detail.get("nodes") or []}
        run_started = str(detail.get("started") or "")
        default_date = run_started[:10] if _DATE_RE.match(run_started[:10]) else None
        steps_out: list[dict] = []
        documents: list[dict] = []
        files: list[dict] = []
        seen_docs: set[str] = set()
        seen_files: set[str] = set()
        done = 0
        for st in wf.get("steps") or []:
            key = str(st.get("sop_node") or st.get("id"))
            node = node_map.get(key) or node_map.get(str(st.get("id"))) or {}
            raw_status = node.get("status")
            if raw_status in STEP_LABELS:
                status, label = raw_status, STEP_LABELS.get(raw_status, str(raw_status))
            elif node:
                status, label = "pending", "待执行"
            else:
                status, label = "todo", "待执行"
            is_approval = bool(st.get("approval")) or st.get("kind") == "approval"
            approved_by = node.get("approved_by")
            pending_approval = bool(is_approval and status == "agent_ready" and not approved_by)
            if pending_approval:
                label = "待饲主审批"
            elif is_approval and status == "agent_ready" and approved_by:
                label = "已批准 · 待执行"
            elif is_approval and status == "agent_working":
                label = "已批准 · 执行中"
            elif str(wf.get("sop_id")) in AUTO_AGENT_SOPS and status == "agent_ready":
                label = "等待自动上工"
            elif str(wf.get("sop_id")) in AUTO_AGENT_SOPS and status == "agent_working":
                label = "自动上工中"
            if status == "done":
                done += 1
            date = self._run_date(node, detail) if node else default_date
            arts = self._node_artifacts(st, date) if date else []
            step_files: list[dict] = []
            for a in arts:
                item = {
                    "step_id": st.get("id"), "step_name": st.get("name"),
                    "path": a.get("path"), "name": a.get("name"), "size": a.get("size"),
                    "mtime": a.get("mtime"), "ext": a.get("ext"),
                    "previewable": a.get("previewable"),
                }
                step_files.append(item)
                if a.get("path") not in seen_files:
                    seen_files.add(a.get("path"))
                    files.append(item)
                ext = str(a.get("ext") or "").lower()
                if (a.get("previewable") and ext in (".md", ".markdown")
                        and a.get("path") not in seen_docs and len(documents) < REPORT_MAX_DOCS):
                    doc = self._read_artifact_text(st, str(a.get("path")), REPORT_DOC_LIMIT)
                    if doc is not None:
                        seen_docs.add(a.get("path"))
                        documents.append({
                            "step_id": st.get("id"), "step_name": st.get("name"),
                            "path": a.get("path"), "name": a.get("name"),
                            "size": a.get("size"), **doc,
                        })
            steps_out.append({
                "id": st.get("id"), "name": st.get("name"), "kind": st.get("kind"),
                "skill": st.get("skill"), "approval": is_approval,
                "approval_pending": pending_approval, "approved_by": approved_by,
                "acceptance": st.get("acceptance"), "status": status, "status_label": label,
                "summary": self._sanitize(node.get("summary")),
                "assignee": node.get("assignee"), "finished": node.get("finished"),
                "artifacts": step_files,
            })
        total = len(steps_out)
        run_status = str(detail.get("status") or "")
        gw = self._gateway_snapshot(force=False)
        last_id = ((gw["sops"].get(wf.get("sop_id")) or {}).get("last_run") or {}).get("id")
        empty_reason = None
        if not documents and not files:
            empty_reason = "本次运行暂无可汇总的文档产出（工作流尚未配置产出白名单，或运行刚开始）"
        return {
            "ok": True,
            "line": line_id,
            "workflow": workflow_id,
            "workflow_name": wf.get("name"),
            "line_name": line.get("name"),
            "sop_id": wf.get("sop_id"),
            "generated_at": _now_iso(),
            "run": {
                "id": detail.get("id"), "status": run_status,
                "status_label": RUN_LABELS.get(run_status, run_status or "未知"),
                "started": detail.get("started"), "finished": detail.get("finished"),
                "duration_s": _duration_s(detail.get("started"), detail.get("finished")),
                "note": self._sanitize(detail.get("note")),
                "current": bool(last_id and detail.get("id") == last_id),
                "steps_done": done, "steps_total": total,
                "pct": round(done * 100 / total) if total else 0,
            },
            "steps": steps_out,
            "documents": documents,
            "files": files,
            "empty_reason": empty_reason,
        }

    def node_action(self, line_id: str, workflow_id: str, node_id: str, action: str,
                    by: str = "饲主", reason: str = "") -> dict:
        """步骤操作（审批通过/驳回/重试）：转发 gateway 的悬赏协议端点，操作最新一次运行。"""
        action = str(action or "").strip()
        if action not in ("approve", "reject", "retry"):
            raise BusinessLineError(400, f"不支持的步骤操作 {action}")
        reg = self._load_registry()
        line = self._find(reg, line_id)
        wf = self._find_workflow(line, workflow_id)
        sop_id = wf.get("sop_id")
        if not sop_id:
            raise BusinessLineError(409, "该工作流未绑定 SOP")
        step = next((s for s in wf.get("steps") or [] if str(s.get("id")) == str(node_id)), None)
        if step is None:
            raise BusinessLineError(404, f"工作流「{wf.get('name')}」下无步骤 {node_id}")
        if action in ("approve", "reject") and not (
                step.get("approval") or step.get("kind") == "approval"):
            raise BusinessLineError(409, f"步骤「{step.get('name')}」不是对外审批步骤")
        nid = str(step.get("sop_node") or step.get("id"))
        try:
            q = urllib.parse.urlencode({"sop_id": sop_id, "limit": 1, "stats": 0})
            runs = self._get(f"/api/runs?{q}")
            if not isinstance(runs, list) or not runs:
                raise BusinessLineError(404, "该工作流还没有运行记录")
            rid = str(runs[0].get("id") or "")
            if not rid:
                raise BusinessLineError(404, "该工作流还没有运行记录")
        except BusinessLineError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise BusinessLineError(503, f"gateway 不可达：{type(exc).__name__}: {exc}") from exc
        body = {"by": (by or "饲主")}
        if action == "reject":
            body["reason"] = reason or ""
        try:
            detail = self._post(
                f"/api/runs/{urllib.parse.quote(rid, safe='')}/nodes/{urllib.parse.quote(nid, safe='')}/{action}",
                body)
        except urllib.error.HTTPError as exc:
            try:
                err_body = json.loads(exc.read().decode("utf-8"))
                msg = err_body.get("detail") or err_body.get("error") or f"HTTP {exc.code}"
            except Exception:  # noqa: BLE001
                msg = f"HTTP {exc.code}"
            raise BusinessLineError(502 if exc.code >= 500 else 409, f"操作失败：{msg}") from exc
        except Exception as exc:  # noqa: BLE001
            raise BusinessLineError(503, f"gateway 不可达：{type(exc).__name__}: {exc}") from exc
        with self._lock:
            self._gw_cache = None
        return {
            "ok": True, "line": line_id, "workflow": workflow_id, "step": node_id,
            "action": action, "run": detail.get("id"),
            "run_status": detail.get("status"),
            "run_status_label": RUN_LABELS.get(str(detail.get("status") or ""), detail.get("status")),
        }

    def _approval_script_guard(self, wf: dict) -> str | None:
        """安全门：对外审批步骤若在 SOP 里是脚本节点，不自动触发（应走人工/agent 审批）。"""
        sop_id = wf.get("sop_id")
        if not sop_id:
            return None
        sop_file = self.root / "knowledge" / "sops" / f"{sop_id}.json"
        if not sop_file.is_file():
            return None
        try:
            spec = json.loads(sop_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None
        nodes = {n.get("id"): n for n in spec.get("nodes") or []}
        for st in wf.get("steps") or []:
            if not (st.get("approval") or st.get("kind") == "approval"):
                continue
            node = nodes.get(st.get("sop_node") or st.get("id"))
            if node is None:
                continue
            kind = ((node.get("station") or {}).get("kind") or "").strip().lower()
            if kind == "script":
                return f"审批步骤「{st.get('name')}」在 SOP 中配置为脚本节点，禁止自动触发"
        return None

    def run(self, line_id: str, workflow_id: str) -> dict:
        reg = self._load_registry()
        line = self._find(reg, line_id)
        if line.get("status") != "connected":
            raise BusinessLineError(409, f"业务线「{line.get('name')}」未接入，暂不能运行")
        wf = self._find_workflow(line, workflow_id)
        sop_id = wf.get("sop_id")
        if not sop_id:
            raise BusinessLineError(409, "该工作流尚未绑定可执行 SOP，请由条线专家手动执行")
        guard = self._approval_script_guard(wf)
        if guard:
            raise BusinessLineError(409, guard)
        try:
            detail = self._post(f"/api/sops/{urllib.parse.quote(str(sop_id), safe='')}/runs", {})
        except urllib.error.HTTPError as exc:
            try:
                body = json.loads(exc.read().decode("utf-8"))
                msg = body.get("detail") or body.get("error") or f"HTTP {exc.code}"
            except Exception:  # noqa: BLE001
                msg = f"HTTP {exc.code}"
            raise BusinessLineError(502 if exc.code >= 500 else 409, f"触发失败：{msg}") from exc
        except Exception as exc:  # noqa: BLE001
            raise BusinessLineError(503, f"gateway 不可达：{type(exc).__name__}: {exc}") from exc
        with self._lock:
            self._gw_cache = None
        return {
            "ok": True,
            "line": line_id,
            "workflow": workflow_id,
            "sop_id": sop_id,
            "run": {
                "id": detail.get("id"),
                "status": detail.get("status"),
                "status_label": RUN_LABELS.get(str(detail.get("status") or ""), detail.get("status")),
                "started": detail.get("started"),
                "note": self._sanitize(detail.get("note")),
                "nodes_total": len(detail.get("nodes") or []),
            },
        }
