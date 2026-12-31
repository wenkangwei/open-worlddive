"""Open Worlddive · FastAPI 服务。

- 静态前端: web/
- 世界状态: GET /api/state（全量快照/轮询兜底）、GET /api/stream（SSE 全量+增量推送）
- 启动: uvicorn app:app --port 8787
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from collections import deque

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from world.business import BusinessLineError, BusinessLines
from world.engine import Engine
from world.paths import data_dir
from world.previews import resolve_target as resolve_preview_target

ROOT = Path(__file__).resolve().parent
DATA_DIR = data_dir(ROOT)
DATA_DIR.mkdir(parents=True, exist_ok=True)
(DATA_DIR / "logs").mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("A2A_PORT", "8787"))
engine = Engine(ROOT, port=PORT)
business_lines = BusinessLines(ROOT)

# ---------------------------------------------------------------- 状态推送（SSE 增量）
# 全量快照只在连接建立时发一次；之后只推变化的顶层字段和居民字段。
_STREAM_SUBS: set = set()
_STREAM_BUF: deque = deque(maxlen=128)   # (seq, sse_text, is_full)
_STREAM = {"seq": 0, "state": None}


def _diff_state(prev: dict, cur: dict) -> dict:
    """返回 prev -> cur 的增量：顶层字段整块替换，agents 按居民、字段级合并。"""
    patch = {}
    for k, v in cur.items():
        if k == "agents":
            continue
        if prev.get(k) != v:
            patch[k] = v
    pa = {a["id"]: a for a in prev.get("agents") or []}
    ca = {a["id"]: a for a in cur.get("agents") or []}
    changed = {}
    for aid, a in ca.items():
        old = pa.get(aid)
        if old is None:
            changed[aid] = a
            continue
        delta = {f: v for f, v in a.items() if old.get(f) != v}
        if delta:
            changed[aid] = delta
    removed = [aid for aid in pa if aid not in ca]
    if changed:
        patch["agents"] = changed
    if removed:
        patch["agents_removed"] = removed
    return patch


def _sse_event(seq: int, payload: dict) -> str:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"id: {seq}\ndata: {data}\n\n"


async def _stream_hub() -> None:
    """每 0.2s 采样一次世界状态，有变化才推增量。"""
    while True:
        try:
            cur = engine.state_json()
            # 深拷贝快照：engine 内部有原地修改的 dict，不能拿引用当上一帧
            cur = json.loads(json.dumps(cur, ensure_ascii=False))
            prev = _STREAM["state"]
            patch = None if prev is None else _diff_state(prev, cur)
            if patch is None or patch:
                _STREAM["seq"] += 1
                seq = _STREAM["seq"]
                _STREAM["state"] = cur
                full = patch is None
                ev = _sse_event(seq, {"full": cur} if full else {"patch": patch})
                _STREAM_BUF.append((seq, ev, full))
                for q in list(_STREAM_SUBS):
                    try:
                        q.put_nowait((seq, ev, full))
                    except asyncio.QueueFull:
                        # 消费太慢：清空队列改推全量，避免增量断档
                        while not q.empty():
                            q.get_nowait()
                        q.put_nowait((seq, _sse_event(seq, {"full": cur}), True))
        except Exception as exc:  # 单帧异常不让推送停摆
            engine.event("⚠️", f"状态推送异常：{type(exc).__name__}: {exc}", "error")
        await asyncio.sleep(0.2)


async def _sim_loop() -> None:
    last = time.monotonic()
    while True:
        await asyncio.sleep(0.2)
        now = time.monotonic()
        dt = now - last
        last = now
        try:
            engine.step(dt)
        except Exception as exc:  # 单帧异常不让整个世界停摆
            engine.event("⚠️", f"模拟异常：{type(exc).__name__}: {exc}", "error")


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_sim_loop())
    hub = asyncio.create_task(_stream_hub())
    threading.Thread(target=engine.voice.warm, daemon=True).start()
    yield
    task.cancel()
    hub.cancel()
    for t in (task, hub):
        with contextlib.suppress(asyncio.CancelledError):
            await t


app = FastAPI(title="Open Worlddive", lifespan=lifespan)


@app.middleware("http")
async def _revalidate_static(request, call_next):
    resp = await call_next(request)
    if not request.url.path.startswith("/api"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


# ---------------------------------------------------------------- 请求模型
class ControlIn(BaseModel):
    paused: bool | None = None
    speed: float | None = None


class FeishuIn(BaseModel):
    url: str | None = None
    enabled: bool | None = None


class BroadcastIn(BaseModel):
    text: str
    agent_id: str | None = None


class CallIn(BaseModel):
    agent_id: str | None = None
    scenario: str | None = None


class NodeActionIn(BaseModel):
    action: str
    by: str = "饲主"
    reason: str = ""


class ClientLogIn(BaseModel):
    level: str = "error"
    message: str = ""
    extra: str | None = None


class ChatIn(BaseModel):
    agent_id: str
    text: str


class MeetIn(BaseModel):
    agent_id: str


class TalkIn(BaseModel):
    agent_id: str
    text: str = ""
    reset: bool = False


class TtsIn(BaseModel):
    text: str
    voice: str | None = None


class DemoOrderIn(BaseModel):
    building_id: str | None = None
    district: str | None = None


class BountyClaimIn(BaseModel):
    order_id: str


class AgentCommandIn(BaseModel):
    text: str


# ---------------------------------------------------------------- API
@app.get("/api/world")
def api_world():
    return engine.world_json()


@app.get("/api/state")
def api_state():
    return engine.state_json()


@app.get("/api/stream")
async def api_stream(last_event_id: str | None = Header(None)):
    """SSE 状态流：连上先发全量快照，之后发增量；断线重连带 Last-Event-ID 时补发漏掉的事件。"""
    q: asyncio.Queue = asyncio.Queue(maxsize=256)
    initial: list[str] = []
    cur_seq = _STREAM["seq"]
    cur_state = _STREAM["state"]
    try:
        lid = int(last_event_id) if last_event_id else -1
    except ValueError:
        lid = -1
    replayed = False
    if lid >= 0 and _STREAM_BUF and _STREAM_BUF[0][0] <= lid + 1:
        idx = next((i for i, e in enumerate(_STREAM_BUF) if e[0] == lid), None)
        if idx is not None:
            initial = [e[1] for e in list(_STREAM_BUF)[idx + 1:]]
            replayed = True
    if not replayed:
        if cur_state is None:
            cur_state = engine.state_json()
        initial = [_sse_event(max(cur_seq, 1), {"full": cur_state})]
    _STREAM_SUBS.add(q)

    async def gen():
        try:
            for ev in initial:
                yield ev
            while True:
                try:
                    _, ev, _full = await asyncio.wait_for(q.get(), timeout=10)
                    yield ev
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            _STREAM_SUBS.discard(q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "close"},
    )


@app.get("/api/net")
def api_net():
    return engine.net.info()


@app.get("/api/kb")
def api_kb():
    return {"entries": engine.kb.list()}


@app.get("/api/kb/{kb_id}")
def api_kb_entry(kb_id: str):
    entry = engine.kb.get(kb_id)
    if entry is None:
        raise HTTPException(404, "知识条目不存在")
    return entry


@app.get("/api/recordings")
def api_recordings():
    return {"recordings": [{k: r[k] for k in ("id", "agent", "scenario", "with", "clock", "summary", "file")}
                           for r in engine.recordings]}


@app.get("/api/recordings/{rid}")
def api_recording(rid: str):
    rec = next((r for r in engine.recordings if r["id"] == rid), None)
    if rec is None:
        raise HTTPException(404, "纪要不存在")
    return rec


@app.get("/api/tcs")
def api_tcs():
    return {"status": engine.tcs.status(), "running": engine.tcs.running,
            "recent_done": engine.tcs.done_events[-6:]}


@app.post("/api/control")
def api_control(body: ControlIn):
    if body.paused is not None:
        engine.paused = bool(body.paused)
    if body.speed is not None:
        engine.speed = max(0.2, min(8.0, float(body.speed)))
    return {"ok": True, "speed": engine.speed, "paused": engine.paused}


@app.post("/api/feishu")
def api_feishu(body: FeishuIn):
    if body.enabled and not (body.url or engine.feishu.url):
        raise HTTPException(400, "请先填写飞书群机器人 webhook")
    engine.feishu.configure(body.url, body.enabled)
    if engine.feishu.enabled:
        engine.feishu.push_async(f"[Open Worlddive {engine.clock()}] ✅ 飞书通道已接通，世界事件将同步到本群")
        engine.event("💬", "飞书通道已开启：世界事件将推送到配置的群机器人", "feishu")
    return engine.feishu.status()


@app.post("/api/broadcast")
def api_broadcast(body: BroadcastIn):
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "播报内容不能为空")
    return engine.manual_broadcast(text[:300], body.agent_id)


@app.post("/api/call")
def api_call(body: CallIn):
    rec = engine.start_call(body.agent_id, body.scenario)
    if rec is None:
        raise HTTPException(400, "无法发起通话")
    return rec


@app.post("/api/agent-meet")
def api_agent_meet(body: MeetIn):
    out = engine.meet_agent(body.agent_id)
    if not out.get("ok"):
        raise HTTPException(404, out.get("error", "无法接通"))
    return out


@app.post("/api/agent-chat")
def api_agent_chat(body: ChatIn):
    out = engine.agent_chat(body.agent_id, body.text)
    if not out.get("ok"):
        raise HTTPException(404, out.get("error", "对话失败"))
    return out


@app.post("/api/agent-talk")
def api_agent_talk(body: TalkIn):
    out = engine.agent_talk(body.agent_id, body.text, reset=body.reset)
    if not out.get("ok"):
        raise HTTPException(400, out.get("error", "对话失败"))
    return out


# ---------------------------------------------------------------- 本地语音（STT/TTS）
@app.get("/api/voice/status")
def api_voice_status():
    return {"ok": True, **engine.voice.status(), "llm": engine.llm.status()}


@app.post("/api/voice/asr")
async def api_voice_asr(request: Request):
    data = await request.body()
    if not data:
        raise HTTPException(400, "没有收到音频数据")
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(413, "音频过大（≤25MB）")
    ctype = (request.headers.get("content-type") or "").lower()
    suffix = (".ogg" if "ogg" in ctype else ".m4a" if ("mp4" in ctype or "m4a" in ctype)
              else ".wav" if ("wav" in ctype or "wave" in ctype) else ".webm")
    fd, name = tempfile.mkstemp(prefix="a2a_asr_", suffix=suffix, dir=str(DATA_DIR))
    os.close(fd)
    path = Path(name)
    try:
        path.write_bytes(data)
        out = await asyncio.to_thread(engine.voice.transcribe, path)
    except RuntimeError as exc:
        raise HTTPException(503, f"STT 不可用：{exc}")
    except Exception as exc:
        raise HTTPException(500, f"识别失败：{type(exc).__name__}: {exc}")
    finally:
        with contextlib.suppress(Exception):
            path.unlink()
    return {"ok": True, **out}


@app.post("/api/voice/tts")
def api_voice_tts(body: TtsIn):
    try:
        wav = engine.voice.tts_wav(body.text, body.voice)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise HTTPException(503, f"TTS 不可用：{exc}")
    return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.get("/api/workbench")
def api_workbench():
    """workbench gateway 只读快照：SOP 运行 / scoreboard / 能力档案（研究所·档案馆数据入口）。"""
    return engine.workbench.snapshot()


@app.get("/api/device-factory")
def api_device_factory(refresh: bool = False):
    """设备厂只读投影：硬件/设备类技能的 manifest.check 状态（经 gateway，短缓存）。"""
    return engine.workbench.device_factory_snapshot(force=refresh)


@app.get("/api/business-lines")
def api_business_lines(refresh: bool = False):
    """业务线分页：六条业务线 + 工作流/步骤 + 真实 SOP 运行进度（gateway 只读投影）。"""
    return business_lines.snapshot(force=refresh)


@app.get("/api/business-lines/{line_id}")
def api_business_line(line_id: str):
    try:
        return business_lines.detail(line_id)
    except BusinessLineError as exc:
        raise HTTPException(exc.status, exc.message) from exc


@app.post("/api/business-lines/{line_id}/workflows/{workflow_id}/run")
def api_business_line_run(line_id: str, workflow_id: str):
    """页面「跑一次」：把运行命令转发给 gateway（对外审批步骤由 SOP 停等，不自动执行）。"""
    try:
        return business_lines.run(line_id, workflow_id)
    except BusinessLineError as exc:
        raise HTTPException(exc.status, exc.message) from exc


@app.post("/api/business-lines/{line_id}/workflows/{workflow_id}/nodes/{node_id}/action")
def api_business_line_node_action(line_id: str, workflow_id: str, node_id: str, body: NodeActionIn):
    """步骤操作：对外审批步骤的通过/驳回，或失败步骤重试（转发 gateway 操作最新运行）。"""
    if body.action not in ("approve", "reject", "retry"):
        raise HTTPException(400, "action 须为 approve|reject|retry")
    try:
        return business_lines.node_action(line_id, workflow_id, node_id, body.action,
                                          by=body.by, reason=body.reason)
    except BusinessLineError as exc:
        raise HTTPException(exc.status, exc.message) from exc


@app.get("/api/business-lines/{line_id}/knowledge/file")
def api_business_line_knowledge_file(line_id: str, path: str):
    """业务线知识域文件预览（只允许该线 knowledge_dirs 内的文本文件）。"""
    try:
        return business_lines.knowledge_file(line_id, path)
    except BusinessLineError as exc:
        raise HTTPException(exc.status, exc.message) from exc


@app.get("/api/business-lines/{line_id}/workflows/{workflow_id}/report")
def api_business_line_report(line_id: str, workflow_id: str, run_id: str | None = None):
    """工作流成果汇报：最近一次运行的关键产出汇总（Markdown 正文 + 文件清单）。"""
    try:
        return business_lines.workflow_report(line_id, workflow_id, run_id=run_id)
    except BusinessLineError as exc:
        raise HTTPException(exc.status, exc.message) from exc


@app.get("/api/business-lines/{line_id}/workflows/{workflow_id}/nodes/{node_id}/output")
def api_business_line_node_output(line_id: str, workflow_id: str, node_id: str,
                                  run_id: str | None = None):
    """节点中间产出：执行日志 + 落盘产出清单（默认最近一次运行）。"""
    try:
        return business_lines.node_output(line_id, workflow_id, node_id, run_id)
    except BusinessLineError as exc:
        raise HTTPException(exc.status, exc.message) from exc


@app.get("/api/business-lines/{line_id}/workflows/{workflow_id}/nodes/{node_id}/artifact")
def api_business_line_node_artifact(line_id: str, workflow_id: str, node_id: str, path: str,
                                    run_id: str | None = None):
    """读取节点中间产出文本（只允许该节点 outputs 白名单里的文件）。"""
    try:
        return business_lines.artifact_content(line_id, workflow_id, node_id, path, run_id)
    except BusinessLineError as exc:
        raise HTTPException(exc.status, exc.message) from exc


@app.api_route("/preview/{slug}", methods=["GET", "HEAD"])
@app.api_route("/preview/{slug}/{rest:path}", methods=["GET", "HEAD"])
def preview_proxy(slug: str, request: Request, rest: str = ""):
    """本地预览反代：/preview/<slug>/... → 127.0.0.1:<port>（手机/电脑同源打开视频预览）。"""
    rec, target = resolve_preview_target(DATA_DIR, slug, rest, request.url.query)
    if rec is None or not target:
        raise HTTPException(404, "预览不存在或路径非法")
    hdrs = {}
    rng = request.headers.get("range")
    if rng:
        hdrs["Range"] = rng
    req = urllib.request.Request(target, headers=hdrs)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        resp = opener.open(req, timeout=30)
    except urllib.error.HTTPError as exc:
        body = exc.read()
        ctype = (exc.headers.get("Content-Type") if exc.headers else None) or "text/plain; charset=utf-8"
        return Response(content=body, status_code=exc.code, media_type=ctype)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"预览服务不可达：{type(exc).__name__}: {exc}") from exc
    out_headers = {}
    for name in ("Content-Length", "Content-Range", "Accept-Ranges", "Last-Modified", "ETag", "Cache-Control"):
        val = resp.headers.get(name)
        if val is not None:
            out_headers[name] = val

    if request.method == "HEAD":
        with contextlib.suppress(Exception):
            resp.close()
        return Response(
            status_code=resp.status, media_type=resp.headers.get("Content-Type") or "application/octet-stream",
            headers=out_headers)

    def _chunks():
        try:
            while True:
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                yield chunk
        finally:
            with contextlib.suppress(Exception):
                resp.close()

    return StreamingResponse(
        _chunks(), status_code=resp.status,
        media_type=resp.headers.get("Content-Type") or "application/octet-stream",
        headers=out_headers)


@app.get("/api/pipeline")
def api_pipeline(district: str = "hq_town", building: str | None = None):
    return engine.pipeline(district, building)


@app.post("/api/demo-order")
def api_demo_order(body: DemoOrderIn):
    order = engine.demo_order(body.building_id, body.district or "hq_town")
    if order is None:
        raise HTTPException(400, "无法生成演示订单")
    return {"ok": True, "order": order}


@app.post("/api/bounty/publish")
def api_bounty_publish():
    open_bounties = [o for o in engine.orders if o.get("bounty") and o["status"] != "done"]
    if len(open_bounties) >= 8:
        raise HTTPException(400, "榜上悬赏太多了，等 agent 消化一下再发")
    order = engine.publish_bounty()
    if order is None:
        raise HTTPException(400, "悬赏发布失败")
    return {"ok": True, "order": order}


@app.post("/api/bounty/claim")
def api_bounty_claim(body: BountyClaimIn):
    out = engine.claim_bounty(body.order_id)
    if not out.get("ok"):
        raise HTTPException(400, out.get("error", "认领失败"))
    return out


@app.post("/api/clientlog")
def api_clientlog(body: ClientLogIn):
    log = DATA_DIR / "logs" / "clientlog.log"
    log.parent.mkdir(exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {body.level} {body.message[:500]}"
                f"{(' | ' + body.extra[:300]) if body.extra else ''}\n")
    return {"ok": True}


@app.get("/api/health")
def api_health():
    """健康检查 + 手机 World 页用的精简世界快照（bridge /v1/world/status 直接代理本接口）。"""
    out = {"ok": True, "clock": engine.clock(), "agents": len(engine.agents)}
    try:
        brain = engine.brain.status()
        residents = []
        for a in engine.agents:
            d = engine.districts.get(a.district)
            zone = "出差中" if a.state == "traveling" else (d.zone_at(a.x, a.y) if d else "")
            st = a.brain.stream
            order = engine.order_by_id(a.order_id) if a.order_id else None
            residents.append({
                "id": a.id, "name": a.name, "role": a.role, "org": a.org,
                "color": a.color, "partner": a.partner,
                "district": a.district, "district_name": d.name if d else a.district,
                "state": a.state, "state_label": a.to_state(engine)["state_label"],
                "zone": zone, "bubble": a.bubble if a.bubble and engine.now < a.bubble_until else None,
                "balance": round(a.balance, 1),
                "order_title": order["title"] if order else None,
                "plan": a.brain.plan_view(engine),
                "brain": {
                    "nodes": st.count(), "thoughts": st.count("thought"),
                    "depth": st.max_depth(), "plan_source": a.brain.plan_source,
                },
                "memory": a.memory[-3:], "reflection": a.reflection,
                "dialogue": a.brain.last_dialogue[-4:],
            })
        out["world"] = {
            "clock": engine.clock(), "paused": engine.paused, "speed": engine.speed,
            "brain": {
                "enabled": brain.get("enabled"), "llm_ready": brain.get("llm_ready"),
                "mode": "llm" if brain.get("llm_ready") else ("rule" if brain.get("enabled") else "off"),
                "calls": brain.get("calls", 0), "ok": brain.get("ok", 0),
                "errors": brain.get("errors", 0), "skipped": brain.get("skipped", 0),
            },
            "districts": [{"id": d.id, "name": d.name} for d in engine.districts.values()],
            "residents": residents,
            "events": [{"clock": e.get("clock"), "icon": e.get("icon"), "text": e.get("text"),
                        "kind": e.get("kind")} for e in engine.events[-10:]],
            "stats": {k: engine.stats.get(k, 0) for k in
                      ("orders_done", "bounties_done", "studies", "kb_reads", "calls", "broadcasts")},
        }
    except Exception as exc:  # 快照失败不影响基础健康检查
        out["world_error"] = f"{type(exc).__name__}: {exc}"[:160]
    return out


# ---------------------------------------------------------------- 外部 agent 接入
SKILL_DIR = ROOT / "skills" / "platform" / "a2a-world-agent"
SKILL_FILES = {"SKILL.md", "a2a_agent.py"}


def _access_agent(authorization: str | None, x_a2a_token: str | None):
    token = x_a2a_token
    if not token and authorization:
        parts = authorization.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            token = parts[1]
        elif len(parts) == 1:
            token = parts[0]
    agent_id = engine.access.agent_for_token(token)
    if not agent_id:
        raise HTTPException(401, "无效的 Open Worlddive agent token（Authorization: Bearer <token>）")
    return engine.by_id[agent_id]


def _order_brief(o: dict) -> dict:
    d = engine.districts.get(o["district"])
    return {
        "id": o["id"], "title": o["title"], "status": o["status"],
        "district": o["district"], "district_name": d.name if d else o["district"],
        "building": o["building"], "building_name": o["building_name"],
        "reward": o["reward"], "progress": o.get("progress", 0), "arch": o["arch"],
        "agent_id": o.get("agent_id"), "assignee": o.get("assignee"),
        "bounty": bool(o.get("bounty")), "skill": o.get("skill"), "level": o.get("level"),
    }


def _world_base_url() -> str:
    urls = engine.net.info().get("urls", {})
    return urls.get("tailscale") or urls.get("lan") or f"http://127.0.0.1:{PORT}"


@app.get("/api/access/{agent_id}")
def api_access_info(agent_id: str):
    """世界页面自用：取「我的 agent」的接入方式与 token（演示级，不对外做权限校验）。"""
    agent = engine.by_id.get(agent_id)
    if agent is None:
        raise HTTPException(404, "未知 agent")
    return {
        "ok": True,
        "agent": {"id": agent.id, "name": agent.name, "role": agent.role, "org": agent.org},
        "token": engine.access.token_for(agent_id),
        "base_url": _world_base_url(),
        "skill": {
            "md": "/skills/platform/a2a-world-agent/SKILL.md",
            "zip": "/skills/platform/a2a-world-agent.zip",
            "cli": "/skills/platform/a2a-world-agent/a2a_agent.py",
        },
        "commands": ["状态", "接一单活", "去流光城镇出差", "去工厂看看", "休息一下", "原地待命",
                     "汇报一下最近进展", "播报：..."],
    }


@app.get("/api/agent/me")
def api_agent_me(authorization: str | None = Header(None),
                 x_a2a_token: str | None = Header(None)):
    agent = _access_agent(authorization, x_a2a_token)
    mine = [_order_brief(o) for o in engine.orders
            if o.get("agent_id") == agent.id and o["status"] != "done"]
    district = [_order_brief(o) for o in engine.orders
                if o["district"] == agent.district and o["status"] in ("pending", "claimed", "working")]
    return {"ok": True, "clock": engine.clock(), "agent": agent.to_state(engine),
            "my_orders": mine, "district_orders": district}


@app.get("/api/agent/world")
def api_agent_world(authorization: str | None = Header(None),
                    x_a2a_token: str | None = Header(None)):
    agent = _access_agent(authorization, x_a2a_token)
    districts = [{
        "id": d.id, "name": d.name, "org": d.org, "company": d.company,
        "buildings": [{"id": b["id"], "name": b["name"], "sub": b.get("sub", ""), "kind": b["kind"]}
                      for b in d.buildings if b["kind"] != "portal"],
    } for d in engine.districts.values()]
    agents = []
    for a in engine.agents:
        st = a.to_state(engine)
        agents.append({"id": a.id, "name": a.name, "role": a.role, "org": a.org,
                       "district": a.district, "state": a.state,
                       "state_label": st["state_label"], "trip": st["trip"]})
    return {"ok": True, "clock": engine.clock(), "me": agent.id,
            "districts": districts, "company_links": engine.company_links(),
            "agents": agents}


@app.get("/api/agent/orders")
def api_agent_orders(authorization: str | None = Header(None),
                     x_a2a_token: str | None = Header(None)):
    agent = _access_agent(authorization, x_a2a_token)
    open_orders = [_order_brief(o) for o in engine.orders if o["status"] != "done"]
    done = [_order_brief(o) for o in sorted(engine.orders, key=lambda o: o.get("done_ts") or 0)
            if o["status"] == "done"][-6:]
    return {"ok": True, "clock": engine.clock(), "me": agent.id,
            "open": open_orders, "recent_done": done}


@app.post("/api/agent/command")
def api_agent_command(body: AgentCommandIn,
                      authorization: str | None = Header(None),
                      x_a2a_token: str | None = Header(None)):
    agent = _access_agent(authorization, x_a2a_token)
    out = engine.agent_chat(agent.id, body.text)
    if not out.get("ok"):
        raise HTTPException(400, out.get("error", "指令执行失败"))
    return out


@app.get("/skills/platform/a2a-world-agent.zip")
def skill_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(SKILL_FILES):
            p = SKILL_DIR / name
            if p.exists():
                zf.write(p, f"a2a-world-agent/{name}")
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="a2a-world-agent.zip"'})


@app.get("/skills/platform/a2a-world-agent/{fname}")
def skill_file(fname: str):
    if fname not in SKILL_FILES:
        raise HTTPException(404, "skill 文件不存在")
    p = SKILL_DIR / fname
    if not p.exists():
        raise HTTPException(404, "skill 文件不存在")
    media = "text/markdown; charset=utf-8" if fname.endswith(".md") else "text/x-python; charset=utf-8"
    return Response(p.read_text(encoding="utf-8"), media_type=media)


# ---------------------------------------------------------------- 静态前端
WEB = ROOT / "web"
if WEB.exists():
    app.mount("/", StaticFiles(directory=str(WEB), html=True), name="web")
