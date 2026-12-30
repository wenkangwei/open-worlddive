"""Workbench 桥：只读镜像 runtime gateway（默认 :8790）的 SOP 运行与记分板进世界。

- 只读 HTTP 轮询（模式同 TcsBridge：interval 节流、超时短、异常降级）。
- 权威分离：世界只投影 sop_run / node_run / scoreboard，绝不回写；
  卡片带 `sop: True` 标记（同 TCS 的 `tcs: True`，sim 数据永不回流为真）。
- gateway 不在线：available=False，世界一切照旧（工厂回到纯模拟态）。
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request


class WorkbenchBridge:
    def __init__(self, base: str | None = None, interval: float = 5.0):
        self.base = (base or os.environ.get("WB_GATEWAY", "http://127.0.0.1:8790")).rstrip("/")
        self.interval = interval
        self.available = False
        self.error: str | None = None
        self.last_poll = -1e9
        self.sops: list[dict] = []
        self.runs: list[dict] = []
        self.run_details: dict[str, dict] = {}
        self.scoreboard: dict = {}
        self.capabilities: list[dict] = []
        self.seen_events: set[tuple] = set()
        self.fresh_events: list[dict] = []
        self.device_factory: dict = {"available": False, "skills": [], "stats": {},
                                     "error": "尚未查询"}
        self._device_ts = -1e9
        self._device_lock = threading.Lock()

    # ---------------------------------------------------------------- HTTP
    def _get(self, path: str, timeout: float = 1.0):
        # 本机 gateway 直连，绕过环境代理（http_proxy 会把 localhost 也劫走）
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(self.base + path, headers={"Accept": "application/json"})
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    # ---------------------------------------------------------------- 轮询
    def poll(self, force: bool = False) -> bool:
        """拉最新快照；返回是否有新的 SOP 事件（供世界事件流播报）。"""
        now = time.monotonic()
        if not force and now - self.last_poll < self.interval:
            return False
        self.last_poll = now
        self.fresh_events = []
        try:
            self.sops = self._get("/api/sops")
            self.runs = self._get("/api/runs?limit=10")
            self.scoreboard = self._get("/api/scoreboard?limit=8")
            self.capabilities = self._get("/api/capabilities")
            live = [r for r in self.runs if r.get("status") in ("running", "waiting_agent", "failed")]
            details: dict[str, dict] = {}
            for r in live[:4]:  # 细节只拉在途的，历史运行用摘要即可
                try:
                    details[r["id"]] = self._get(f"/api/runs/{r['id']}")
                except Exception:  # noqa: BLE001 — 单个失败不拖垮整轮
                    continue
            self.run_details = details
            self.available = True
            self.error = None
        except Exception as e:  # noqa: BLE001 — gateway 掉线=世界照常
            self.available = False
            self.error = f"{type(e).__name__}: {e}"
            return False

        fresh = False
        for ev in self._get("/api/events/recent?limit=40"):
            key = (ev.get("run_id"), ev.get("node_id"), ev.get("msg"))
            if key in self.seen_events:
                continue
            self.seen_events.add(key)
            self.fresh_events.append(ev)
            fresh = True
        if len(self.seen_events) > 500:
            self.seen_events = set(list(self.seen_events)[-500:])
        return fresh

    # ---------------------------------------------------------------- 投影
    def station_cards(self) -> list[tuple[str, dict]]:
        """SOP 运行节点 → 工厂工位卡片（只读镜像，不进世界订单账本）。

        node 状态 → 工位：pending→intake · agent_ready→dispatch · ready→produce
        done→settle · failed→review
        """
        bucket_of = {"pending": "intake", "agent_ready": "dispatch", "agent_working": "dispatch",
                     "ready": "produce", "done": "settle", "failed": "review"}
        out: list[tuple[str, dict]] = []
        for rid, d in self.run_details.items():
            for n in d.get("nodes", []):
                bucket = bucket_of.get(n.get("status") or "")
                if bucket is None:
                    continue
                failed = n.get("status") == "failed"
                done = n.get("status") == "done"
                live = n.get("status") in ("ready", "agent_ready", "agent_working")
                label = "真实 SOP"
                if failed:
                    label += " · 失败"
                elif n.get("status") == "agent_ready":
                    label += " · 停等领卡"
                elif n.get("status") == "agent_working":
                    label += f" · {n.get('assignee') or 'agent'} 执行中"
                out.append((bucket, {
                    "id": f"{rid[-20:]}·{n['node']}",
                    "title": n["node"],
                    "task_title": d.get("name") or d.get("sop_id"),
                    "status": "working" if (done or live) else "pending",
                    "progress": 100 if done else 0,
                    "reward": 0,
                    "assignee": n.get("assignee"),
                    "agent_id": None,
                    "has_char": False,
                    "in_world": False,
                    "agent_state_label": label,
                    "agent_zone": d.get("sop_id"),
                    "created": n.get("started"),
                    "done_at": n.get("finished"),
                    "sop": True,
                    "sop_status": n.get("status"),
                    "sop_run": rid,
                    "summary": n.get("summary"),
                }))
        return out

    def sidebar(self) -> list[dict]:
        """侧栏「Workbench SOP」清单：在途/最近运行一行一条。"""
        return [{"id": r["id"], "sop": r["sop_id"], "status": r.get("status")}
                for r in self.runs[:6]]

    def device_factory_snapshot(self, force: bool = False) -> dict:
        """设备厂只读投影：gateway /api/device-factory 的技能 check 状态（短缓存 15s）。

        世界只展示平台 manifest.check 的观察结果，不写回、不发起领用/结算。
        gateway 离线时优雅降级为 available=False（页面显示离线，世界其他部分照常）。
        """
        now = time.monotonic()
        with self._device_lock:
            if not force and now - self._device_ts < 15.0:
                return {"base": self.base, **self.device_factory}
            try:
                data = self._get("/api/device-factory")
                self.device_factory = {
                    "available": bool(data.get("ok", True)),
                    "generated_at": data.get("generated_at"),
                    "cached": data.get("cached", False),
                    "stats": data.get("stats", {}),
                    "skills": data.get("skills", []),
                    "error": None,
                }
            except Exception as e:  # noqa: BLE001 — gateway 掉线=设备厂离线，世界照常
                self.device_factory = {
                    "available": False, "generated_at": None, "cached": False,
                    "stats": {}, "skills": [], "error": f"{type(e).__name__}: {e}",
                }
            self._device_ts = now
            return {"base": self.base, **self.device_factory}

    def snapshot(self) -> dict:
        """/api/workbench 全量快照（研究所=scoreboard 曲线、档案馆数据的入口）。"""
        return {"available": self.available, "base": self.base, "error": self.error,
                "sops": self.sops, "runs": self.runs, "scoreboard": self.scoreboard,
                "capabilities": self.capabilities}
