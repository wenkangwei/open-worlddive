"""gateway：runtime 的 HTTP 出口（FastAPI）——能力档案 / SOP 执行 / SSE / scoreboard 投影。

定位（ARCHITECTURE §6）：
- 世界层（app.py/像素世界）与外部 harness 只通过本网关读写 runtime；
  网关自己不存业务状态，全部事实在技能包、knowledge/、data/ 里。
- 只读投影 + 明确的动词端点（start/advance），不做隐式副作用。

端点：
    GET  /api/health
    GET  /api/capabilities            # 技能能力档案（manifest + 可执行动作=scripts/*.py）
    GET  /api/sops                    # SOP 清单 + 最近一次运行
    POST /api/sops/{sop_id}/runs      # 开一个 sop_run（并推进到停等点）
    GET  /api/runs[?limit=&sop_id=&stats=]  # 最近运行（可按 SOP 过滤并带节点统计）
    GET  /api/runs/{rid}              # 运行详情（节点状态）
    POST /api/runs/{rid}/advance      # 执行 ready 节点（agent 节点仍停等）
    POST /api/runs/{rid}/nodes/{nid}/approve|reject|retry  # 审批门通过/驳回 · 失败重试
    GET  /api/scoreboard              # eval_run / skill_version 近况
    GET  /api/events                  # SSE 事件流（运行事件，进程内环 + Last-Event-ID 续传）
    GET  /api/device-factory          # 设备厂：硬件/设备类技能 manifest.check 状态（只读、短缓存）

启动（仓库根目录）：
    PYTHONPATH=runtime/src python3 -m workbench.gateway            # 127.0.0.1:8790
    PYTHONPATH=runtime/src python3 -m workbench.gateway --port 8790 --host 0.0.0.0
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shlex
import sqlite3
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse

from . import sop
from .paths import data_dir
from .registry import find_skill_dirs, load_manifest, skill_id

ROOT = Path(__file__).resolve().parents[3]
SCOREBOARD = data_dir(ROOT) / "runtime" / "scoreboard.sqlite"

app = FastAPI(title="agent-workbench gateway", version="0.1")
# v0 单机：世界页面（:8787）直接打本网关（:8790）取档案馆/记分板数据
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
_engine: sop.SopEngine | None = None
_started = time.time()


def engine() -> sop.SopEngine:
    global _engine
    if _engine is None:
        _engine = sop.SopEngine()
    return _engine


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "uptime_s": round(time.time() - _started, 1)}


@app.get("/api/capabilities")
def capabilities() -> list[dict]:
    """能力档案：技能 × 动作（动作=scripts/ 下可执行脚本名）。"""
    out = []
    NON_ACTIONS = {"common", "self_check"}  # 辅助脚本不算能力动作
    for d in find_skill_dirs(ROOT / "skills"):
        mf, _ = load_manifest(d)
        mf = mf or {}
        actions = sorted(p.stem for p in (d / "scripts").glob("*.py")
                         if p.stem not in NON_ACTIONS) if (d / "scripts").is_dir() else []
        out.append({
            "skill": skill_id(d, ROOT / "skills"),
            "name": mf.get("name", d.name),
            "version": mf.get("version"),
            "domains": mf.get("domains", []),
            "provides": mf.get("provides", []),
            "requires": mf.get("requires", {}),
            "actions": actions,
            "has_evals": (d / "evals" / "test.jsonl").exists(),
        })
    return out


# ------------------------------------------------ 设备厂：硬件技能 + manifest.check 状态

_DEVICE_LOCK = threading.Lock()
_DEVICE_CACHE: dict = {"ts": -1e9, "data": None}
_DEVICE_CACHE_TTL = float(os.environ.get("WB_DEVICE_CACHE_S", "20"))


def _is_device_skill(sid: str, mf: dict) -> bool:
    """设备厂 = 声明了 requires.devices 的技能 + hardware/ 域顶层技能（不含 subskills）。"""
    devices = [d for d in ((mf.get("requires") or {}).get("devices") or []) if d]
    return bool(devices) or (sid.startswith("hardware/") and "/subskills/" not in sid)


def _run_manifest_check(skill_dir: Path, mf: dict) -> dict:
    """执行 manifest.check（观察者，只读探测）；返回结构化状态，不抛异常。"""
    check = mf.get("check") or {}
    cmd = str(check.get("cmd") or "").strip()
    timeout = min(float(check.get("timeout") or 10), 15.0)
    out: dict = {
        "cmd": cmd, "ok": False, "exit_code": None, "timed_out": False,
        "duration_ms": 0, "summary": "", "stdout": "", "stderr": "",
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    if not cmd:
        out["summary"] = "未声明 check 命令"
        return out
    t0 = time.monotonic()
    try:
        r = subprocess.run(shlex.split(cmd), cwd=str(skill_dir), capture_output=True,
                           text=True, timeout=timeout)
        out["ok"] = r.returncode == 0
        out["exit_code"] = r.returncode
        stdout = (r.stdout or "").strip()
        stderr = (r.stderr or "").strip()
        out["stdout"] = stdout[-800:]
        out["stderr"] = stderr[-800:]
        lines = [ln.strip() for ln in (stdout or stderr).splitlines() if ln.strip()]
        if out["ok"]:
            pick = lines[-1] if lines else "ok"
        else:
            pick = next((ln for ln in lines if any(k in ln.lower() for k in
                         ("error", "失败", "缺失", "缺少", "未找到", "未声明"))),
                        lines[0] if lines else "check 失败")
        out["summary"] = pick[:240]
    except subprocess.TimeoutExpired:
        out["timed_out"] = True
        out["exit_code"] = -1
        out["summary"] = f"check 超时（>{timeout:g}s）"
    except Exception as exc:  # noqa: BLE001 — 单个技能 check 失败不拖垮设备厂
        out["exit_code"] = -2
        out["summary"] = f"{type(exc).__name__}: {exc}"[:240]
    out["duration_ms"] = int((time.monotonic() - t0) * 1000)
    return out


def device_factory(refresh: bool = False) -> dict:
    """设备厂只读投影：硬件/设备类技能 + manifest.check 状态（短缓存防频繁起子进程）。"""
    now = time.time()
    with _DEVICE_LOCK:
        cached = _DEVICE_CACHE["data"]
        if not refresh and cached is not None and now - _DEVICE_CACHE["ts"] < _DEVICE_CACHE_TTL:
            return {**cached, "cached": True}
        skills = []
        for d in find_skill_dirs(ROOT / "skills"):
            sid = skill_id(d, ROOT / "skills")
            mf, _ = load_manifest(d)
            if not mf or not _is_device_skill(sid, mf):
                continue
            devs = [x for x in ((mf.get("requires") or {}).get("devices") or []) if x]
            skills.append({
                "skill": sid,
                "name": mf.get("name", d.name),
                "version": mf.get("version"),
                "domains": mf.get("domains") or [sid.split("/")[0]],
                "devices": devs,
                "provides": mf.get("provides", []),
                "check": _run_manifest_check(d, mf),
            })
        payload = {
            "ok": True,
            "available": True,
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "cache_ttl_s": _DEVICE_CACHE_TTL,
            "cached": False,
            "stats": {
                "total": len(skills),
                "ok": sum(1 for s in skills if s["check"]["ok"]),
                "failed": sum(1 for s in skills if not s["check"]["ok"]),
            },
            "skills": skills,
        }
        _DEVICE_CACHE["ts"] = now
        _DEVICE_CACHE["data"] = payload
        return payload


@app.get("/api/device-factory")
def api_device_factory(refresh: bool = False) -> dict:
    return device_factory(refresh=refresh)


@app.get("/api/sops")
def sops() -> list[dict]:
    eng = engine()
    runs: dict[str, dict] = {}
    for r in eng.runs(limit=100):  # 按 started 降序，取每个 SOP 最近一次
        runs.setdefault(r["sop_id"], r)
    out = []
    for sid, spec in sop.load_specs().items():
        last = runs.get(sid)
        out.append({"id": sid, "name": spec.get("name"), "domain": spec.get("domain"),
                    "schedule": spec.get("schedule"),
                    "nodes": len(spec.get("nodes", [])),
                    "last_run": last})
    return out


@app.post("/api/sops/{sop_id}/runs")
def start_run(sop_id: str) -> dict:
    rid, err = engine().start(sop_id)
    if rid is None:
        raise HTTPException(status_code=400, detail=err)
    engine().advance(rid)
    return engine().run_detail(rid)  # type: ignore[return-value]


@app.get("/api/runs")
def runs(limit: int = 20, sop_id: str | None = None, stats: bool = True) -> list[dict]:
    """最近运行；sop_id 可过滤某条 SOP，stats=1 附带各次运行的节点完成统计。"""
    return engine().runs(limit=max(1, min(limit, 200)), sop_id=sop_id, with_stats=stats)


@app.get("/api/runs/{rid}")
def run_detail(rid: str) -> dict:
    d = engine().run_detail(rid)
    if d is None:
        raise HTTPException(status_code=404, detail=f"无此运行 {rid}")
    return d


@app.post("/api/runs/{rid}/advance")
def advance(rid: str) -> dict:
    eng = engine()
    if eng.run_detail(rid) is None:
        raise HTTPException(status_code=404, detail=f"无此运行 {rid}")
    progressed, msg = eng.advance(rid)
    d = eng.run_detail(rid)
    return {"progressed": progressed, "msg": msg, **d}  # type: ignore[arg-type]


@app.get("/api/scoreboard")
def scoreboard(limit: int = 10) -> dict:
    if not SCOREBOARD.exists():
        return {"eval_runs": [], "skill_versions": []}
    conn = sqlite3.connect(f"file:{SCOREBOARD}?mode=ro", uri=True)
    try:
        ev = conn.execute(
            "SELECT id, skill, tag, passed, score, started FROM eval_run "
            "ORDER BY started DESC LIMIT ?", (limit,)).fetchall()
        sv = conn.execute(
            "SELECT skill, version, \"commit\", test_score, eval_run, created FROM skill_version "
            "ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
    finally:
        conn.close()
    return {"eval_runs": [dict(zip(("id", "skill", "tag", "passed", "score", "started"), r)) for r in ev],
            "skill_versions": [dict(zip(("skill", "version", "commit", "test_score", "eval_run", "created"), r))
                               for r in sv]}


# ------------------------------------------------ 档案馆：EV 证据条目 + 图证

def _parse_fm(text: str) -> dict:
    """极简 frontmatter（EV 条目用）。"""
    lines = text.splitlines()
    meta: dict = {}
    if not lines or lines[0].strip() != "---":
        return meta
    for ln in lines[1:]:
        if ln.strip() == "---":
            break
        if ":" in ln:
            k, _, v = ln.partition(":")
            meta[k.strip()] = v.strip().strip("\"'")
    return meta


@app.get("/api/evidence")
def evidence(limit: int = 24) -> list[dict]:
    """档案馆：跨技能最近 EV 条目（含图证清单）。"""
    out = []
    for d in find_skill_dirs(ROOT / "skills"):
        sid = skill_id(d, ROOT / "skills")
        ed = d / "evidence" / "entries"
        if not ed.is_dir():
            continue
        for f in ed.glob("EV-*.md"):
            meta = _parse_fm(f.read_text(encoding="utf-8"))
            figs = [x.strip() for x in str(meta.get("figures") or "").strip("[]").split(",")
                    if x.strip()]
            out.append({"id": meta.get("id") or f.stem, "skill": sid,
                        "kind": meta.get("kind", ""), "claim": meta.get("claim", ""),
                        "verified": str(meta.get("verified")).lower() == "true",
                        "created": meta.get("created", ""), "expires": meta.get("expires", ""),
                        "figures": figs})
    out.sort(key=lambda e: str(e["created"]), reverse=True)
    return out[:limit]


@app.get("/api/evidence/figure")
def evidence_figure(skill: str, name: str = Query(...)):
    """图证文件（只允许技能 evidence/ 下的 figs/*.png|jpg|webp）。"""
    if not name.startswith("figs/") or ".." in name or name.count("/") != 1:
        raise HTTPException(status_code=400, detail="非法图证路径")
    p = (ROOT / "skills" / skill / "evidence" / name).resolve()
    if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp") or not p.is_file():
        raise HTTPException(status_code=404, detail="图证不存在")
    return FileResponse(p)


# ------------------------------------------------ 悬赏：agent 节点领卡/交付

@app.post("/api/runs/{rid}/nodes/{nid}/claim")
def node_claim(rid: str, nid: str, body: dict):
    ok, msg = engine().claim(rid, nid, str(body.get("by") or "web"))
    if not ok:
        raise HTTPException(status_code=409, detail=msg)
    return engine().run_detail(rid)


@app.post("/api/runs/{rid}/nodes/{nid}/deliver")
def node_deliver(rid: str, nid: str, body: dict):
    ok, msg = engine().deliver(rid, nid, str(body.get("by") or "web"),
                               outcome=str(body.get("outcome") or "done"),
                               summary=str(body.get("summary") or "")[:300])
    if not ok:
        raise HTTPException(status_code=409, detail=msg)
    engine().advance(rid)  # 交付后下游自动推进（SOP 产线不等人）
    return engine().run_detail(rid)


@app.post("/api/runs/{rid}/nodes/{nid}/approve")
def node_approve(rid: str, nid: str, body: dict | None = None):
    """饲主批准对外审批节点（记录批准人，等待执行方继续；不跳过执行）。"""
    ok, msg = engine().approve(rid, nid, str((body or {}).get("by") or "饲主"))
    if not ok:
        raise HTTPException(status_code=409, detail=msg)
    return engine().run_detail(rid)


@app.post("/api/runs/{rid}/nodes/{nid}/reject")
def node_reject(rid: str, nid: str, body: dict | None = None):
    """饲主驳回对外审批节点：记失败并停住运行（可在页面重试）。"""
    body = body or {}
    ok, msg = engine().reject(rid, nid, str(body.get("by") or "饲主"),
                              str(body.get("reason") or ""))
    if not ok:
        raise HTTPException(status_code=409, detail=msg)
    return engine().run_detail(rid)


@app.post("/api/runs/{rid}/nodes/{nid}/retry")
def node_retry(rid: str, nid: str, body: dict | None = None):
    ok, msg = engine().retry(rid, nid, str((body or {}).get("by") or "web"))
    if not ok:
        raise HTTPException(status_code=409, detail=msg)
    engine().advance(rid)
    return engine().run_detail(rid)


@app.get("/api/events/recent")
def events_recent(limit: int = 40) -> list[dict]:
    """事件环的 JSON 版（世界桥轮询用；SSE 走 /api/events）。"""
    eng = engine()
    return eng.events[-limit:]


@app.get("/api/events")
async def events(last_event_id: int = 0) -> StreamingResponse:
    """SSE：先回放 >last_event_id 的历史事件，再持续推送新事件。"""
    eng = engine()

    async def gen():
        cursor = last_event_id
        yield "retry: 3000\n\n"
        while True:
            snapshot = list(enumerate(eng.events))
            fresh = [(i, e) for i, e in snapshot if i > cursor]
            for i, e in fresh:
                cursor = i
                payload = json.dumps(e, ensure_ascii=False)
                yield f"id: {i}\nevent: sop\ndata: {payload}\n\n"
            await asyncio.sleep(1.0)

    return StreamingResponse(gen(), media_type="text/event-stream")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="workbench.gateway", description="runtime HTTP 出口")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8790)
    args = ap.parse_args(argv)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
