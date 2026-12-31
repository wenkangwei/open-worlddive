"""Open Worlddive · 模拟引擎。

时间：1 游戏分钟 = 1 模拟秒（speed=1 时），世界从 09:00 开始。
真实事件（TCS 节点完成 / 飞书推送）只读接入或手动触发，不写回 TCS。
"""
from __future__ import annotations

import random
import time
from pathlib import Path

from .access import AgentAccess
from .agents import AGENT_DEFS, KIND_INTENT, Agent
from .brain import BrainManager
from .bridges import FeishuBridge, KnowledgeBase, NetworkProbe, TcsBridge
from .economy import Ledger
from .llm import LlmBridge
from .town import COMPANY, COMPANY_LINKS, build_all
from .workbench import WorkbenchBridge
from .voice import VoiceService

BASE_MIN = 9 * 60  # 世界从 09:00 开始
TRIP_MINUTES = 26.0  # 单程出差耗时（游戏分钟）

PARTNER_DISTRICT = {
    "kai": "ally_town", "roy": "ally_town",
    "vera": "beta_town", "noah": "beta_town",
    "luxing": "star_town", "qiyao": "star_town",
}

ORDER_TEMPLATES = [
    ("整理本周市场数据口径", "library", "analyst", 14, 22),
    ("把需求落成接口草案", "factory", "engineer", 16, 26),
    ("比对两版合同条款", "library", "analyst", 12, 20),
    ("写一版生产巡检脚本", "factory", "engineer", 15, 24),
    ("搭一个飞书机器人流程", "workshop", "artisan", 18, 28),
    ("核对结算单与流水", "bank", "finance", 12, 20),
    ("对外发布一条进展播报", "comms", "comm", 8, 14),
    ("审批一批报销单据", "tower", "manager", 10, 18),
    ("给新技能写使用说明", "workshop", "artisan", 12, 20),
    ("跟踪友商联合产能", "tower", "manager", 14, 22),
]

# 悬赏：挂在“任务悬赏榜”上广播发布，按技能等级认领
# (标题, 执行建筑 kind, 所需技能, 技能等级, 赏金下限, 上限)
BOUNTY_TEMPLATES = [
    ("清洗一批脏数据并落库", "factory", "数据清洗流水线", 1, 20, 28),
    ("比对供应商合同条款差异", "library", "合同比对", 1, 20, 30),
    ("核一批报销单据与流水", "bank", "报销审批 Agent", 2, 26, 36),
    ("把会议录音转成纪要", "comms", "会议纪要转写", 1, 18, 26),
    ("接一条飞书群自动巡检", "workshop", "飞书机器人编排", 2, 30, 42),
    ("组织一次三方交叉评审", "tower", "多 Agent 辩论", 3, 38, 52),
]

SKILL_ARCH = {
    "数据清洗流水线": "analyst", "合同比对": "analyst",
    "报销审批 Agent": "finance", "会议纪要转写": "comm",
    "飞书机器人编排": "artisan", "多 Agent 辩论": "manager",
}

CALL_SCENARIOS = [
    {
        "key": "client", "label": "客户来电", "with": "远山制造 · 采购负责人",
        "lines": [
            ("客户", "你好，我是远山制造的采购负责人。"),
            ("agent", "您好，我是{name}，正在跟进你们那批数据的口径。"),
            ("客户", "下周能给出结论吗？"),
            ("agent", "可以，本周五前给您一版结论和验证脚本。"),
            ("客户", "好，那就这么定。"),
        ],
        "summary": "客户询问交付时间，{name} 承诺本周五前给出结论与验证脚本。",
    },
    {
        "key": "joint", "label": "跨组织联合", "with": "AllyCorp · 联合车间",
        "lines": [
            ("AllyCorp", "联合车间的产能够了，可以把这一批放过来。"),
            ("agent", "我这边把需求清单同步过去，token 结算按上次的协议。"),
            ("AllyCorp", "行，回执我签好就发你。"),
        ],
        "summary": "与 AllyCorp 对齐联合生产批次，token 结算沿用原协议。",
    },
    {
        "key": "pm", "label": "内部对齐", "with": "真人 PM · 总经办",
        "lines": [
            ("PM", "这个订单的优先级提到第一位。"),
            ("agent", "收到，我先把口径统一，再推进下游。"),
            ("PM", "需要什么资源直接说。"),
            ("agent", "给我留一个图书馆的检索额度就行。"),
        ],
        "summary": "内部对齐：订单优先级上调，{name} 负责统一口径并推进下游。",
    },
    {
        "key": "lab", "label": "数据合作", "with": "BetaLabs · 研究员",
        "lines": [
            ("BetaLabs", "我们那边有一批观测数据，可以共享。"),
            ("agent", "太好了，我走图书馆的知识库流程取一下。"),
            ("BetaLabs", "权限已经开好，直接查就行。"),
        ],
        "summary": "BetaLabs 共享观测数据，{name} 走知识库流程取用。",
    },
]

SKILLS = [
    {"name": "数据清洗流水线", "icon": "🧹", "cost": 4, "desc": "把脏数据整理成可用口径"},
    {"name": "合同比对", "icon": "📑", "cost": 5, "desc": "条款差异逐条标红"},
    {"name": "报销审批 Agent", "icon": "🧾", "cost": 6, "desc": "按规则自动核单"},
    {"name": "会议纪要转写", "icon": "🎙️", "cost": 4, "desc": "通话录音自动成文"},
    {"name": "飞书机器人编排", "icon": "🤖", "cost": 6, "desc": "把群消息接进工作流"},
    {"name": "多 Agent 辩论", "icon": "⚖️", "cost": 7, "desc": "三方视角交叉验证"},
]

TCS_AGENT_MAP = {"alice": "alice", "bob": "bob", "admin": "admin"}

# 工厂流水线站点（前端卡通化 TCS 派发视图）
STATION_DEFS = [
    ("intake", "需求进入", "📥"),
    ("dispatch", "派发", "🧭"),
    ("produce", "生产中", "🛠️"),
    ("review", "审核", "🔍"),
    ("settle", "结算", "💰"),
]


class Engine:
    def __init__(self, root: Path, port: int = 8787):
        self.root = root
        self.districts = build_all()
        self.ledger = Ledger()
        self.rng = random.Random(20261126)
        self.now = 0.0
        self.speed = 1.0  # 游戏分钟 / 真实秒
        self.paused = False

        self.agents: list[Agent] = []
        for d in AGENT_DEFS:
            dist_id = PARTNER_DISTRICT.get(d["id"], "hq_town")
            self.agents.append(Agent(d, self.districts[dist_id]))
        self.by_id = {a.id: a for a in self.agents}
        self.focus_seq = 0
        self.ui_focus: dict | None = None
        self.access = AgentAccess(root, [a.id for a in self.agents])

        self.orders: list[dict] = []
        self.order_seq = 0
        self.dispatch_cd = 4.0
        self.next_order_at = 12.0
        self.next_bounty_at = 25.0
        self.next_auto_call = 55.0
        self.events: list[dict] = []
        self.stats = {
            "orders_done": 0, "bounties_done": 0, "studies": 0,
            "kb_reads": 0, "skill_uses": 0,
            "calls": 0, "broadcasts": 0, "tcs_settled": 0,
        }

        tcs = root / "vendor" / "team-collaboration-system"
        self.char_ids = {p.stem for p in (root / "web" / "assets" / "chars").glob("*.png")}
        self.kb = KnowledgeBase(tcs / "docs", tcs / "skills")
        self.skills = SKILLS
        self.tcs = TcsBridge(root)
        self.tcs_recent: list[dict] = []
        self.feishu = FeishuBridge()
        self.net = NetworkProbe(port)
        self.llm = LlmBridge()
        self.brain = BrainManager(self, self.llm)
        for a in self.agents:
            a.brain.manager = self.brain
        self.voice = VoiceService()
        self.talks: dict[str, list[dict]] = {}

        self.recordings: list[dict] = []
        self.rec_seq = 0
        from .paths import data_dir
        self.rec_dir = data_dir(root) / "media" / "recordings"
        self.rec_dir.mkdir(parents=True, exist_ok=True)

        self.tcs.poll(force=True)
        self.event("🛰️", "世界已接入 TCS（只读）：真实任务节点会同步进世界", "tcs")
        self.workbench = WorkbenchBridge()
        self.workbench.poll(force=True)
        self.event("🧪", "世界已接入 workbench gateway（只读）：真实 SOP 运行会镜像进工厂",
                   "sop" if self.workbench.available else "info")
        for _ in range(2):
            self.publish_bounty()

    # ------------------------------------------------------------ 时钟
    def clock(self) -> str:
        m = int(BASE_MIN + self.now) % (24 * 60)
        return f"{m // 60:02d}:{m % 60:02d}"

    def clock_ts(self) -> str:
        return f"[{self.clock()}]"

    # ------------------------------------------------------------ 主循环
    def step(self, real_dt: float) -> None:
        self._focus_tick()
        if self.paused:
            return
        dt = min(real_dt, 0.5) * self.speed  # 游戏分钟
        self.now += dt

        self.tcs.poll()
        self._settle_tcs()
        self._workbench_tick()
        self.brain.tick()

        for a in self.agents:
            a.update(self, dt)

        self._trips_tick()
        self._orders_tick(dt)
        self._bounty_tick(dt)
        self._dispatch_tick(dt)
        self._calls_tick(dt)

    # ------------------------------------------------------------ 事件
    def event(self, icon: str, text: str, kind: str = "info") -> None:
        self.events.append({"icon": icon, "text": text, "kind": kind, "clock": self.clock()})
        if len(self.events) > 120:
            del self.events[:40]

    def world_broadcast(self, agent: Agent, text: str) -> None:
        self.stats["broadcasts"] += 1
        self.event("📡", f"{agent.name}：{text}", "broadcast")
        self.feishu.push_async(f"[Open Worlddive {self.clock()}] 📡 {agent.name}：{text}")
        if self.brain.enabled:
            for a in self.agents:
                if a is not agent and a.district == agent.district and a.state != "traveling":
                    a.brain.note(self, f"听到{agent.name}的广播：{text[:36]}", importance=1.5)

    # ------------------------------------------------------------ 前端焦点（打开/关闭建筑页面）
    def set_ui_focus(self, agent: Agent, building: dict, kind: str,
                     district: str | None = None) -> None:
        self.focus_seq += 1
        self.ui_focus = {
            "id": self.focus_seq,
            "agent": agent.id,
            "agent_name": agent.name,
            "district": district or agent.district,
            "building": building["id"],
            "building_name": building.get("name") or building["id"],
            "kind": kind,
            "ts": time.time(),
            "clock": self.clock(),
        }

    def _focus_tick(self) -> None:
        """指挥去建筑后，agent 一旦离开（完工/休息/出差/改道）就广播 leave。"""
        f = self.ui_focus
        if not f or f.get("kind") != "enter":
            return
        a = self.by_id.get(f["agent"])
        if a is None:
            return
        if a.district == f["district"] and a.target_building == f["building"]:
            return
        self.set_ui_focus(a, {"id": f["building"], "name": f.get("building_name")},
                          "leave", district=f["district"])

    # ------------------------------------------------------------ 订单
    def order_by_id(self, oid: str | None) -> dict | None:
        if not oid:
            return None
        for o in self.orders:
            if o["id"] == oid:
                return o
        return None

    def _new_order(self, building: dict | None = None,
                   district_id: str = "hq_town") -> dict | None:
        d = self.districts.get(district_id) or self.districts["hq_town"]
        pool = [t for t in ORDER_TEMPLATES if building and t[1] == building["kind"]] \
            or ORDER_TEMPLATES
        title, kind, arch, lo, hi = self.rng.choice(pool)
        b = building or next((x for x in d.buildings if x["kind"] == kind), None)
        if b is None:
            return None
        self.order_seq += 1
        order = {
            "id": f"W-{self.order_seq:04d}",
            "title": title,
            "building": b["id"],
            "building_name": b["name"],
            "district": d.id,
            "arch": arch,
            "reward": float(self.rng.randint(lo, hi)),
            "status": "pending",
            "progress": 0,
            "agent_id": None,
            "assignee": None,
            "created": self.clock(),
            "created_ts": self.now,
            "claimed_ts": None,
        }
        self.orders.append(order)
        self.event("📋", f"新订单发布：{title}（{b['name']} · {order['reward']:.0f} TKN）", "order")
        return order

    # ------------------------------------------------------------ 任务悬赏榜
    def _new_bounty(self) -> dict | None:
        d = self.districts["hq_town"]
        title, kind, skill, level, lo, hi = self.rng.choice(BOUNTY_TEMPLATES)
        b = next((x for x in d.buildings if x["kind"] == kind), None)
        if b is None:
            return None
        self.order_seq += 1
        order = {
            "id": f"B-{self.order_seq:04d}",
            "title": title,
            "building": b["id"],
            "building_name": b["name"],
            "district": d.id,
            "arch": SKILL_ARCH.get(skill, ""),
            "skill": skill,
            "level": level,
            "bounty": True,
            "reward": float(self.rng.randint(lo, hi)),
            "status": "pending",
            "progress": 0,
            "agent_id": None,
            "assignee": None,
            "created": self.clock(),
            "created_ts": self.now,
            "claimed_ts": None,
        }
        self.orders.append(order)
        return order

    def publish_bounty(self) -> dict | None:
        order = self._new_bounty()
        if order is None:
            return None
        msg = (f"广播悬赏：{order['title']} · 需「{order['skill']}」Lv{order['level']} · "
               f"赏金 {order['reward']:.0f} TKN（{order['building_name']}）")
        self.event("📜", msg, "bounty")
        self.feishu.push_async(f"[Open Worlddive {self.clock()}] 📜 {msg}")
        return order

    def claim_bounty(self, order_id: str) -> dict:
        """页面上手动认领一张悬赏：找技能达标、当前不忙的 agent 接单。"""
        order = self.order_by_id(order_id)
        if order is None or not order.get("bounty"):
            return {"ok": False, "error": "悬赏不存在"}
        if order["status"] == "done":
            return {"ok": False, "error": "这张悬赏已经完成了"}
        if order["status"] != "pending":
            return {"ok": False, "error": f"这张悬赏已被 {order.get('assignee') or '其他 agent'} 领取了"}
        busy = {o["agent_id"] for o in self.orders
                if o["agent_id"] and o["status"] != "done"}
        # 手动认领可以打断闲逛/巡楼，但不抢正在补课或出差路上的 agent
        block = ("study", "portal", "trip", "order")
        pool = [a for a in self.agents
                if a.district == order["district"] and a.id not in busy
                and a.order_id is None
                and (a.state == "idle"
                     or (a.state == "walking" and a.intent not in block))
                and self.eligible_for(a, order)]
        if not pool:
            return {"ok": False,
                    "error": "总部暂时没有技能达标的空闲 agent，闲置的人会先去图书馆补课，等他们升级后再试"}
        scored = sorted(pool, key=lambda a: (
            a.state != "idle",
            a.arch != order.get("arch"),
            -a.skill_level(order.get("skill") or ""),
            self.rng.random()))
        agent = scored[0]
        order.update(status="claimed", agent_id=agent.id, assignee=agent.name,
                     claimed_ts=self.now)
        agent.accept_order(self, order)
        if agent.order_id != order["id"] or agent.state not in ("walking", "working"):
            if agent.order_id == order["id"]:
                agent.order_id = None
                agent.intent = None
                agent.state = "idle"
            order.update(status="pending", agent_id=None, assignee=None, claimed_ts=None)
            return {"ok": False, "error": f"{agent.name} 一时没接上，稍后再试"}
        self.event("🙋", f"{agent.name} 认领悬赏「{order['title']}」"
                         f"（{order['skill']} Lv{order['level']}）", "bounty")
        return {"ok": True, "order": order, "agent": agent.to_state(self)}

    def _bounty_tick(self, dt: float) -> None:
        self.next_bounty_at -= dt
        if self.next_bounty_at > 0:
            return
        self.next_bounty_at = self.rng.uniform(55, 85)
        open_bounties = [o for o in self.orders if o.get("bounty") and o["status"] != "done"]
        if len(open_bounties) < 3:
            self.publish_bounty()

    def eligible_for(self, agent: Agent, order: dict) -> bool:
        skill = order.get("skill")
        if not skill:
            return True
        return agent.skill_level(skill) >= int(order.get("level") or 1)

    def study_need(self, agent: Agent) -> str | None:
        """闲置 agent 技能不够时，返回最该补的一门课；否则 None。"""
        if self.now < agent.study_cd:
            return None
        pend = [o for o in self.orders if o.get("bounty") and o["status"] == "pending"]
        if not pend:
            return None
        if any(self.eligible_for(agent, o) and o["district"] == agent.district for o in pend):
            return None
        gaps = []
        for o in pend:
            if self.eligible_for(agent, o):
                continue
            lv = agent.skill_level(o["skill"])
            if lv < 3:
                gaps.append((o["level"] - lv, self.rng.random(), o["skill"]))
        if not gaps:
            return None
        gaps.sort()
        return gaps[0][2]

    def _orders_tick(self, dt: float) -> None:
        self.next_order_at -= dt
        open_orders = [o for o in self.orders
                       if o["status"] in ("pending", "claimed", "working") and not o.get("bounty")]
        if self.next_order_at <= 0:
            self.next_order_at = self.rng.uniform(22, 38)
            if len(open_orders) < 5:
                self._new_order()
        # 超时回收
        for o in self.orders:
            if (o["status"] in ("claimed", "working") and o["claimed_ts"] is not None
                    and self.now - o["claimed_ts"] > 180):
                a = self.by_id.get(o["agent_id"] or "")
                if a and a.order_id == o["id"]:
                    a.order_id = None
                    a.intent = None
                    a.state = "idle"
                    a.idle_timer = 1
                o.update(status="pending", agent_id=None, assignee=None,
                         progress=0, claimed_ts=None)
                self.event("♻️", f"订单 {o['id']}「{o['title']}」超时，重新放回订单池", "order")
        # 精简历史
        done = [o for o in self.orders if o["status"] == "done"]
        if len(done) > 14:
            keep = set(id(o) for o in done[-14:])
            self.orders = [o for o in self.orders if o["status"] != "done" or id(o) in keep]

    def _dispatch_tick(self, dt: float) -> None:
        self.dispatch_cd -= dt
        if self.dispatch_cd > 0:
            return
        self.dispatch_cd = 4.0
        pending = [o for o in self.orders if o["status"] == "pending"]
        if not pending:
            return
        busy = {o["agent_id"] for o in self.orders
                if o["agent_id"] and o["status"] != "done"}
        free = [a for a in self.agents
                if a.id not in busy and a.order_id is None
                and a.state == "idle" and a.intent is None and a.chat_cooldown <= self.now]
        if not free:
            return
        # 悬赏优先，赏金高的先派；技能不达标的 agent 不参与认领
        pending.sort(key=lambda o: (not o.get("bounty"), -o.get("reward", 0),
                                    o.get("created_ts") or 0))
        for order in pending:
            candidates = [a for a in free
                          if a.district == order["district"] and self.eligible_for(a, order)]
            if not candidates:
                continue
            scored = sorted(candidates, key=lambda a: (
                a.arch != order.get("arch"),
                -a.skill_level(order.get("skill") or ""),
                self.rng.random()))
            agent = scored[0]
            order.update(status="claimed", agent_id=agent.id, assignee=agent.name,
                         claimed_ts=self.now)
            agent.accept_order(self, order)
            if agent.order_id != order["id"] or agent.state not in ("walking", "working"):
                if agent.order_id == order["id"]:
                    agent.order_id = None
                order.update(status="pending", agent_id=None, assignee=None, claimed_ts=None)
                free = [a for a in free if a is not agent]
                continue
            return

    def complete_order(self, agent: Agent, order: dict) -> None:
        if order["status"] == "done":
            return
        reward = order["reward"]
        bounty = bool(order.get("bounty"))
        what = f"悬赏 {order['id']}「{order['title']}」" if bounty else f"订单 {order['id']}「{order['title']}」"
        self.ledger.transfer("treasury", agent, reward, "order",
                             f"{what}奖励", self.clock_ts())
        order.update(status="done", progress=100, done_at=self.clock(),
                     done_ts=self.now)
        if bounty:
            self.stats["bounties_done"] += 1
        else:
            self.stats["orders_done"] += 1
        agent.set_bubble(f"搞定！+{reward:.0f} TKN", 6)
        agent.remember(self, f"完成{what}，结算 {reward:.0f} TKN")
        if bounty:
            self.event("🏅", f"{agent.name} 完成悬赏「{order['title']}」"
                             f"（{order['skill']} Lv{order['level']}），金库结算 {reward:.0f} TKN", "money")
            self.feishu.push_async(
                f"[Open Worlddive {self.clock()}] 🏅 {agent.name} 完成悬赏「{order['title']}」，"
                f"结算 {reward:.0f} TKN")
        else:
            self.event("✅", f"{agent.name} 完成「{order['title']}」，金库结算 {reward:.0f} TKN", "money")
            self.feishu.push_async(
                f"[Open Worlddive {self.clock()}] ✅ {agent.name} 完成订单「{order['title']}」，结算 {reward:.0f} TKN")

    # ------------------------------------------------------------ TCS 结算
    def _settle_tcs(self) -> None:
        while self.tcs.done_events:
            ev = self.tcs.done_events.pop(0)
            agent = self.by_id.get(TCS_AGENT_MAP.get(ev["assignee"], ""))
            bonus = 20.0
            if agent is not None:
                self.ledger.transfer("treasury", agent, bonus, "tcs",
                                     f"TCS 节点「{ev['node']}」交付", self.clock_ts())
                agent.set_bubble(f"TCS 「{ev['node']}」交付确认 +{bonus:.0f} TKN", 6)
                agent.remember(self, f"真实 TCS 中 {ev['display']} 的节点「{ev['node']}」交付，金库结算 {bonus:.0f} TKN")
            self.stats["tcs_settled"] += 1
            who = ev["display"] or "未指派"
            self.event("🛰️", f"真实 TCS：{ev['public_id']}「{ev['task_title']}」节点「{ev['node']}」由 {who} 交付", "tcs")
            self.tcs_recent.append({**ev, "clock": self.clock()})
            if len(self.tcs_recent) > 6:
                del self.tcs_recent[:2]
            self.feishu.push_async(
                f"[Open Worlddive {self.clock()}] 🛰️ 真实 TCS 交付：{ev['public_id']}「{ev['task_title']}」· {ev['node']}（{who}）")

    # ------------------------------------------------------------ 通话
    def _calls_tick(self, dt: float) -> None:
        self.next_auto_call -= dt
        if self.next_auto_call > 0:
            return
        self.next_auto_call = self.rng.uniform(75, 130)
        candidates = [a for a in self.agents if a.state in ("idle", "walking", "social")]
        if candidates:
            self.start_call(self.rng.choice(candidates).id)

    def start_call(self, agent_id: str | None = None, scenario_key: str | None = None) -> dict | None:
        agent = self.by_id.get(agent_id or "")
        busy_states = ("working", "reading", "crafting", "banking", "comms", "calling")
        if agent is not None and agent.state in busy_states:
            if agent_id:
                return None
            free = [a for a in self.agents if a.state not in busy_states]
            if not free:
                return None
            agent = self.rng.choice(free)
        if agent is None:
            agent = self.rng.choice(self.agents)
        scenario = next((s for s in CALL_SCENARIOS if s["key"] == scenario_key), None) \
            or self.rng.choice(CALL_SCENARIOS)
        lines = [(spk, text.replace("{name}", agent.name)) for spk, text in scenario["lines"]]
        summary = scenario["summary"].replace("{name}", agent.name)

        self.rec_seq += 1
        rid = f"REC-{self.rec_seq:03d}"
        fname = f"{rid}-{self.clock().replace(':', '')}.txt"
        header = (f"Open Worlddive 通话纪要\n时间：{self.clock()}（世界时间）\n"
                  f"参与：{agent.name}（{agent.role} · {agent.org}） / {scenario['with']}\n"
                  f"场景：{scenario['label']}\n" + "-" * 40 + "\n")
        body = "\n".join(
            f"{agent.name if spk == 'agent' else spk}：{text}" for spk, text in lines)
        (self.rec_dir / fname).write_text(header + body + f"\n\n纪要：{summary}\n", encoding="utf-8")

        rec = {
            "id": rid, "agent_id": agent.id, "agent": agent.name,
            "with": scenario["with"], "scenario": scenario["label"],
            "clock": self.clock(), "summary": summary, "file": fname,
            "lines": [{"speaker": agent.name if s == "agent" else s, "text": t} for s, t in lines],
        }
        self.recordings.append(rec)
        if len(self.recordings) > 30:
            del self.recordings[:10]
        self.stats["calls"] += 1
        agent.state = "calling"
        agent.until = self.now + self.rng.uniform(6, 10)
        agent.set_bubble("📞 正在通话…", 8)
        agent.remember(self, f"与{scenario['with']}通话（{scenario['label']}），纪要已存档")
        self.event("📞", f"{agent.name} 与 {scenario['with']} 通话：{scenario['label']}，纪要已存档", "call")
        return rec

    # ------------------------------------------------------------ 世界动作
    def nearby_agent(self, agent: Agent, radius: float) -> Agent | None:
        best, bestd = None, radius
        for other in self.agents:
            if other is agent or other.district != agent.district:
                continue
            d = ((other.x - agent.x) ** 2 + (other.y - agent.y) ** 2) ** 0.5
            if d < bestd:
                best, bestd = other, d
        return best

    def teleport(self, agent: Agent, to: dict) -> None:
        dest = to["district"]
        landing = to.get("landing") or [2, 2]
        agent.district = dest
        agent.x, agent.y = landing[0] + 0.5, landing[1] + 0.5
        agent.state = "idle"
        agent.intent = None
        agent.path = []
        agent.target_building = None
        agent.target_tile = None
        agent.idle_timer = 1.5

    # ------------------------------------------------------------ 城际出差
    def _route(self, src: str, dst: str) -> list[str]:
        """企业合作通路上的最短跳数路径。"""
        if src == dst:
            return [src]
        graph: dict[str, list[str]] = {d: [] for d in self.districts}
        for link in COMPANY_LINKS:
            graph[link["a"]].append(link["b"])
            graph[link["b"]].append(link["a"])
        prev: dict[str, str | None] = {src: None}
        queue = [src]
        while queue:
            cur = queue.pop(0)
            if cur == dst:
                break
            for nxt in graph.get(cur, []):
                if nxt not in prev:
                    prev[nxt] = cur
                    queue.append(nxt)
        if dst not in prev:
            return [src, dst]
        path = [dst]
        while path[-1] != src:
            path.append(prev[path[-1]])
        return list(reversed(path))

    def begin_trip(self, agent: Agent, to: dict) -> None:
        dst = to["district"]
        if dst == agent.district:
            return
        label = to.get("label") or self.districts[dst].name
        agent.trip_goal = None
        agent.state = "traveling"
        agent.intent = "trip"
        agent.path = []
        agent.target_building = None
        agent.target_tile = None
        agent.trip = {
            "from": agent.district,
            "to": dst,
            "to_label": label,
            "landing": to.get("landing") or [2, 2],
            "start": self.now,
            "end": self.now + TRIP_MINUTES,
            "progress": 0.0,
            "legs": self._route(agent.district, dst),
        }
        self.event("🧳", f"{agent.name} 从{self.districts[agent.district].name}出发，沿企业合作通路前往{label}", "trip")

    def _trips_tick(self) -> None:
        for a in self.agents:
            if a.state != "traveling" or not a.trip:
                continue
            t = a.trip
            span = max(1e-6, t["end"] - t["start"])
            t["progress"] = max(0.0, min(1.0, (self.now - t["start"]) / span))
            if self.now >= t["end"]:
                self._arrive_trip(a)

    def _arrive_trip(self, agent: Agent) -> None:
        t = agent.trip
        if not t:
            return
        agent.trip = None
        dest = self.districts[t["to"]]
        agent.district = dest.id
        agent.x, agent.y = t["landing"][0] + 0.5, t["landing"][1] + 0.5
        agent.state = "idle"
        agent.intent = None
        agent.path = []
        agent.target_building = None
        agent.target_tile = None
        agent.idle_timer = 1.5
        agent.set_bubble(f"🚉 抵达{dest.name}", 6)
        agent.remember(self, f"出差抵达{dest.name}")
        if dest.id == agent.home_district:
            agent.excursion_next = self.now + self.rng.uniform(150, 260)
        else:
            agent.excursion_next = self.now + self.rng.uniform(45, 80)
        self.event("🚉", f"{agent.name} 出差抵达{dest.name}", "trip")

    def send_to_district(self, agent: Agent, dst: str, label: str | None = None) -> bool:
        """让 agent 走去传送门并沿合作通路出差到目标镇。"""
        if agent.district == dst:
            return False
        route = self._route(agent.district, dst)
        nxt = route[1] if len(route) > 1 else dst
        d = self.districts[agent.district]
        portal = d.portal_to(nxt) or d.portal_to(dst)
        goal = {"district": dst, "landing": [2, 2],
                "label": label or self.districts[dst].name}
        if portal is None:
            self.begin_trip(agent, goal)
            return True
        if nxt != dst:
            agent.trip_goal = goal
        agent.walk_to_building(self, portal, "portal")
        return True

    # ------------------------------------------------------------ 流水线
    def demo_order(self, building_id: str | None = None,
                   district_id: str = "hq_town") -> dict | None:
        d = self.districts.get(district_id) or self.districts["hq_town"]
        b = d.building(building_id) if building_id else None
        if b is not None and b["kind"] == "portal":
            b = None
        if b is None:
            b = next((x for x in d.buildings if x["kind"] == "factory"), None)
        order = self._new_order(b, d.id)
        if order is not None:
            free = [a for a in self.agents
                    if a.district == d.id and a.order_id is None
                    and a.state == "idle" and a.intent is None]
            if free:
                free.sort(key=lambda a: a.arch != order["arch"])
                agent = free[0]
                order.update(status="claimed", agent_id=agent.id, assignee=agent.name,
                             claimed_ts=self.now)
                agent.accept_order(self, order)
                if agent.order_id != order["id"]:
                    order.update(status="pending", agent_id=None, assignee=None,
                                 claimed_ts=None)
            self.dispatch_cd = 0.0
        return order

    def _workbench_tick(self) -> None:
        """轮询 workbench gateway：新 SOP 事件播报进世界事件流（动画绑真实运行）。"""
        try:
            if self.workbench.poll() and self.workbench.fresh_events:
                for ev in self.workbench.fresh_events[:3]:
                    self.event("🧪", f"SOP {ev.get('msg', '')}", "sop")
        except Exception:  # 桥自己已降级；此处兜底不让世界停摆
            pass

    def _tcs_station_cards(self) -> list[tuple[str, dict]]:
        """真实 TCS 在途节点 → 工位卡片(只读镜像,不进世界订单账本)。

        按节点状态落到 DAG 工位:已派发→派发,已接单/进行中→生产中,已提交→审核。
        执行人是真人成员的直接用其角色立绘坐工位;没有立绘的用首字头像兜底。
        """
        bucket_of = {
            "pending": "intake", "dispatched": "dispatch",
            "accepted": "produce", "running": "produce", "submitted": "review",
        }
        out: list[tuple[str, dict]] = []
        for t in self.tcs.running:
            for n in t.get("nodes", []):
                raw = n.get("status") or ""
                bucket = bucket_of.get(raw)
                if bucket is None:
                    continue
                user = n.get("assignee") or ""
                out.append((bucket, {
                    "id": f"{t['public_id']}·{n['name']}",
                    "title": n["name"],
                    "task_title": t["title"],
                    "status": "working" if raw in ("accepted", "running", "submitted")
                              else "pending" if raw == "pending" else "claimed",
                    "progress": n.get("pct") or 0,
                    "reward": 0,
                    "assignee": n.get("display") or user or None,
                    "agent_id": user or None,
                    "has_char": bool(user) and user in self.char_ids,
                    "in_world": user in self.by_id,
                    "agent_state_label": "真实 TCS",
                    "agent_zone": t["public_id"],
                    "created": None,
                    "done_at": None,
                    "tcs": True,
                    "tcs_status": raw,
                }))
        return out

    def pipeline(self, district_id: str = "hq_town", building_id: str | None = None) -> dict:
        d = self.districts.get(district_id) or self.districts["hq_town"]
        b = d.building(building_id) if building_id else None
        if b is None or b["kind"] == "portal":
            b = next((x for x in d.buildings if x["kind"] == "factory"), None)
        if b is None:
            return {"ok": False, "error": "该镇没有工厂/车间建筑"}

        def card(o: dict) -> dict:
            a = self.by_id.get(o.get("agent_id") or "")
            return {
                "id": o["id"], "title": o["title"], "status": o["status"],
                "progress": o.get("progress", 0), "reward": o["reward"],
                "assignee": o.get("assignee"), "agent_id": o.get("agent_id"),
                "in_world": a is not None,
                "agent_color": a.color if a else None,
                "agent_arch": a.arch if a else None,
                "agent_state": a.state if a else None,
                "agent_state_label": a.to_state(self)["state_label"] if a else None,
                "agent_zone": self.districts[a.district].zone_at(a.x, a.y) if a else None,
                "created": o["created"], "done_at": o.get("done_at"),
            }

        buckets: dict[str, list[dict]] = {"intake": [], "dispatch": [],
                                          "produce": [], "review": [], "settle": []}
        for o in self.orders:
            if o["building"] != b["id"]:
                continue
            st = o["status"]
            if st == "pending":
                buckets["intake"].append(card(o))
            elif st == "claimed":
                buckets["dispatch"].append(card(o))
            elif st == "working":
                key = "review" if o.get("progress", 0) >= 75 else "produce"
                buckets[key].append(card(o))
            elif st == "done":
                buckets["settle"].append(card(o))
        for k in buckets:
            buckets[k] = buckets[k][-6:]
        # 真实 TCS / workbench SOP 只在总部工厂镜像(其他镇保持纯世界模拟)
        tcs_buckets: dict[str, list[dict]] = {}
        sop_buckets: dict[str, list[dict]] = {}
        if d.id == "hq_town":
            for k, c in self._tcs_station_cards():
                tcs_buckets.setdefault(k, []).append(c)
            if self.workbench.available:
                for k, c in self.workbench.station_cards():
                    sop_buckets.setdefault(k, []).append(c)
            for k in buckets:
                buckets[k] = (tcs_buckets.get(k, [])[:3] + sop_buckets.get(k, [])[:3]
                              + buckets[k])
        stations = [{"key": k, "name": n, "icon": i, "orders": buckets[k]}
                    for k, n, i in STATION_DEFS]
        tcs_tasks = [t for t in self.tcs.running[:6]] if d.id == "hq_town" else []
        tcs_active = sum(len(v) for v in tcs_buckets.values())
        sop_tasks = self.workbench.sidebar() if (d.id == "hq_town" and self.workbench.available) else []
        sop_active = sum(len(v) for v in sop_buckets.values())
        evs = [e for e in self.events[-60:] if e["kind"] in ("order", "money", "tcs", "sop")][-8:]
        return {
            "ok": True, "clock": self.clock(),
            "district": {"id": d.id, "name": d.name, "company": d.company},
            "building": {"id": b["id"], "name": b["name"], "sub": b["sub"],
                         "icon": b["icon"], "color": b["color"], "kind": b["kind"]},
            "stations": stations, "tcs_running": tcs_tasks, "sop_running": sop_tasks,
            "events": evs,
            "stats": {"live": sum(len(v) for v in buckets.values()), "tcs": len(tcs_tasks),
                      "tcs_active": tcs_active, "sop": len(sop_tasks), "sop_active": sop_active},
        }

    # ------------------------------------------------------------ 会议对讲
    def _district_from_text(self, text: str) -> str | None:
        low = text.lower()
        table = [
            (("星港社", "总部镇", "总部"), "hq_town"),
            (("流光城镇", "流光", "流光"), "star_town"),
            (("allycorp", "友商", "ally"), "ally_town"),
            (("betalabs", "beta", "研究所"), "beta_town"),
        ]
        for keys, did in table:
            if any(k in low for k in keys):
                return did
        return None

    def _building_from_text(self, agent: Agent, text: str) -> dict | None:
        d = self.districts[agent.district]
        for b in d.buildings:
            if b["kind"] == "portal":
                continue
            if b["name"] in text or (b["sub"] and b["sub"] in text):
                return b
        kind_words = [
            (("工厂", "车间", "产线", "生产"), ("factory",)),
            (("图书馆", "资料馆", "知识库", "查阅"), ("library",)),
            (("银行", "交易所", "余额", "结算"), ("bank",)),
            (("通讯", "飞书", "播报"), ("comms",)),
            (("编排塔", "调度", "审批"), ("tower",)),
            (("工坊", "技能"), ("workshop",)),
            (("悬赏", "任务榜", "赏金", "任务悬赏"), ("bounty",)),
        ]
        for words, kinds in kind_words:
            if any(w in text for w in words):
                for b in d.buildings:
                    if b["kind"] in kinds:
                        return b
        return None

    def agent_chat(self, agent_id: str, text: str, record: bool = True) -> dict:
        agent = self.by_id.get(agent_id)
        if agent is None:
            return {"ok": False, "error": "未知 agent"}
        text = (text or "").strip()
        if not text:
            return {"ok": False, "error": "说点什么吧"}
        low = text.lower()
        d = self.districts[agent.district]
        zone = d.zone_at(agent.x, agent.y)
        order = self.order_by_id(agent.order_id)
        action = {"type": "reply"}
        reply = ""

        has = lambda *words: any(w in text for w in words)

        if has("状态", "在忙", "干嘛", "在做什么", "进度", "怎么样"):
            if agent.state == "traveling" and agent.trip:
                reply = (f"我正在出差的路上，从{self.districts[agent.trip['from']].name}"
                         f"前往{agent.trip['to_label']}，已经走了 {int(agent.trip['progress'] * 100)}%。")
            elif order:
                reply = (f"我在{d.name}{zone}处理订单 {order['id']}「{order['title']}」，"
                         f"进度 {order.get('progress', 0)}%，完成后金库结算 {order['reward']:.0f} TKN。")
            else:
                reply = (f"我现在在{d.name}的{zone}，状态「{agent.to_state(self)['state_label']}」，"
                         f"余额 {agent.balance:.0f} TKN。")
            action = {"type": "status"}

        elif has("接单", "接活", "接一单", "找个活", "派活", "安排任务"):
            if agent.state == "traveling":
                reply = "我还在城际路上，到了再接单，免得交付对不上镇。"
            else:
                pend_all = [o for o in self.orders if o["status"] == "pending"
                            and o["district"] == agent.district]
                pend = [o for o in pend_all if self.eligible_for(agent, o)]
                if not pend and pend_all:
                    agent.study_cd = 0.0
                    need = self.study_need(agent)
                    if need and agent.study(self, need):
                        action = {"type": "study", "skill": need}
                        reply = f"悬赏要求的技能我还没到级，先去图书馆补课「{need}」。"
                    else:
                        reply = "手头这些悬赏我技能还不够，得先去图书馆补补课。"
                elif not pend:
                    order = self._new_order()
                    pend = [order] if order else []
                    reply = "订单池是空的，我先自己立一张新单。"
                if pend:
                    o = sorted(pend, key=lambda o: o["arch"] != agent.arch)[0]
                    o.update(status="claimed", agent_id=agent.id, assignee=agent.name,
                             claimed_ts=self.now)
                    agent.accept_order(self, o)
                    action = {"type": "accept_order", "order_id": o["id"]}
                    reply = (f"接到订单 {o['id']}「{o['title']}」，在{o['building_name']}执行，"
                             f"预计结算 {o['reward']:.0f} TKN。")

        elif has("补课", "学习", "上课", "学一门", "升技能"):
            agent.study_cd = 0.0
            need = self.study_need(agent)
            if not need:
                pend = [o for o in self.orders if o.get("bounty") and o["status"] == "pending"]
                need = pend[0]["skill"] if pend else self.rng.choice(self.skills)["name"]
            if agent.study(self, need):
                action = {"type": "study", "skill": need}
                reply = f"好，我先去图书馆补课「{need}」，升一级再回来接悬赏。"
            else:
                reply = "这个镇没有图书馆，补课要回到有图书馆的镇。"

        elif self._district_from_text(text) and has("去", "出差", "到", "跑", "前往"):
            dst = self._district_from_text(text) or "hq_town"
            if dst == agent.district:
                reply = f"我已经在{d.name}了。"
            else:
                self.send_to_district(agent, dst)
                action = {"type": "trip", "district": dst}
                reply = f"收到，收拾一下就去传送门，沿企业合作通路出差到{self.districts[dst].name}。"
                if agent.state == "traveling":
                    reply = f"已经出发，沿企业合作通路前往{self.districts[dst].name}。"

        elif has("出差", "进城", "去其他镇", "跨镇"):
            choices = [x for x in self.districts if x != agent.district]
            dst = self.rng.choice(choices)
            self.send_to_district(agent, dst)
            action = {"type": "trip", "district": dst}
            reply = f"好，这一趟去{self.districts[dst].name}，走走企业合作通路。"

        elif has("去", "前往", "走到", "到") and self._building_from_text(agent, text):
            b = self._building_from_text(agent, text)
            if agent.state == "working" and order:
                order.update(status="pending", agent_id=None, assignee=None,
                             progress=0, claimed_ts=None)
                agent.order_id = None
            agent.walk_to_building(self, b, KIND_INTENT.get(b["kind"], "tour"))
            self.set_ui_focus(agent, b, "enter")
            action = {"type": "goto", "building": b["id"]}
            reply = f"马上去{b['name']}，到了向你汇报。"

        elif has("休息", "歇", "睡", "放松"):
            agent.rest(self)
            action = {"type": "rest"}
            reply = "好，我去广场边上坐一会儿，手环数据会自己传回来。"

        elif has("停", "别动", "待命", "暂停"):
            if agent.order_id and order and order["status"] != "done":
                order.update(status="pending", agent_id=None, assignee=None,
                             progress=0, claimed_ts=None)
                agent.order_id = None
            agent.state = "idle"
            agent.intent = None
            agent.path = []
            agent.target_building = None
            agent.target_tile = None
            agent.idle_timer = 6
            action = {"type": "stop"}
            reply = "停下了，原地待命。"

        elif has("播报", "广播", "同步给大家"):
            msg = text
            for k in ("播报", "广播", "同步给大家", "：", ":"):
                msg = msg.replace(k, " ", 1 if k in ("：", ":") else -1)
            msg = msg.strip() or f"{agent.name}：{zone}这边一切正常。"
            self.world_broadcast(agent, msg)
            action = {"type": "broadcast"}
            reply = "已经通过通讯塔把这条播报同步到世界频道了。"

        elif has("汇报", "总结", "复盘"):
            mem = (agent.memory[-1].split(" ", 1)[-1]) if agent.memory else "刚开始今天的工作"
            reply = (f"简单汇报：我目前在{d.name}的{zone}，状态「{agent.to_state(self)['state_label']}」，"
                     f"余额 {agent.balance:.0f} TKN。最近的记忆是：{mem}。"
                     f"你的指令我会按顺序执行。")
            action = {"type": "report"}

        else:
            hints = {
                "manager": "我可以帮你盯订单、调配人手、安排出差。",
                "engineer": "产线上的活交给我，订单进度我会实时回报。",
                "analyst": "数据和口径我来核，知识库里有原始资料。",
                "finance": "结算、余额、跨组织 token 往来我都能查。",
                "artisan": "技能工坊的工具有空位，随时能租用。",
                "comm": "需要对外播报或同步飞书，喊我一声。",
            }.get(agent.arch, "有事直接吩咐。")
            reply = f"我是{agent.name}，{agent.role}。{hints} 现在在{d.name}的{zone}。"
            action = {"type": "reply"}

        if record:
            agent.set_bubble(reply[:18] + ("…" if len(reply) > 18 else ""), 5)
            agent.remember(self, f"与指挥官会议沟通：{text[:24]}")
        return {"ok": True, "agent": agent.to_state(self), "reply": reply, "action": action}

    TALK_ACTIONS = {"accept_order", "trip", "goto", "rest", "stop", "broadcast", "study"}

    def _agent_system_prompt(self, agent: Agent, state: dict) -> str:
        d = self.districts[agent.district]
        zone = state["device"]["zone"]
        lines = [
            f"你是「Open Worlddive」开放世界里的 agent「{agent.name}」，{agent.org} 的{agent.role}。",
            "你正在手环/飞书语音会议里，和你的指挥官（真人玩家）实时通话。",
            f"当前：位于{d.name}的{zone}，状态「{state['state_label']}」，余额 {state['balance']:.0f} TKN。",
        ]
        trip = state.get("trip")
        order = self.order_by_id(agent.order_id)
        if trip:
            lines.append(f"你正在出差：从{self.districts[trip['from']].name}前往{trip['to_label']}，"
                         f"已走 {int(trip['progress'] * 100)}%。")
        elif order:
            lines.append(f"你手头订单 {order['id']}「{order['title']}」，进度 {order.get('progress', 0)}%。")
        if state.get("memory"):
            lines.append("最近记忆：" + "；".join(m[:40] for m in state["memory"][-2:]))
        lines.append("用口语中文回答，1~3 句，自然、有角色感；不要 Markdown、列表或动作描写。"
                     "世界里有四家公司镇、工厂流水线、图书馆、技能工坊和 token 账本，可以自然提到。"
                     "如果指挥官下达移动、接单等明确指令，简短确认即可。")
        return "\n".join(lines)

    def agent_talk(self, agent_id: str, text: str, reset: bool = False) -> dict:
        """会议对话：明确指令走规则引擎，自由对话走 OpenAI 兼容 harness（未配置或失败时回退规则）。"""
        agent = self.by_id.get(agent_id)
        if agent is None:
            return {"ok": False, "error": "未知 agent"}
        if reset:
            self.talks.pop(agent_id, None)
            return {"ok": True, "reset": True}
        text = (text or "").strip()
        if not text:
            return {"ok": False, "error": "说点什么吧"}

        rule = self.agent_chat(agent_id, text, record=False)
        act = (rule.get("action") or {}).get("type")

        def record() -> None:
            agent.set_bubble(rule["reply"][:18] + ("…" if len(rule["reply"]) > 18 else ""), 5)
            agent.remember(self, f"与指挥官会议沟通：{text[:24]}")

        def keep(messages: list[dict]) -> None:
            hist = self.talks.setdefault(agent_id, [])
            hist.extend(messages)
            del hist[:-12]

        if rule.get("ok") and act in self.TALK_ACTIONS:
            record()
            keep([{"role": "user", "content": text}, {"role": "assistant", "content": rule["reply"]}])
            return {**rule, "source": "rules"}

        if not rule.get("ok") or not self.llm.configured:
            if rule.get("ok"):
                record()
            return {**rule, "source": "rules"}

        state = agent.to_state(self)
        history = self.talks.get(agent_id, [])[-10:]
        messages = [
            {"role": "system", "content": self._agent_system_prompt(agent, state)},
            *history,
            {"role": "user", "content": text},
        ]
        try:
            reply = self.llm.chat(messages)
        except Exception as exc:
            record()
            return {**rule, "source": "rules", "llm_error": f"{type(exc).__name__}: {exc}"[:160]}

        keep([{"role": "user", "content": text}, {"role": "assistant", "content": reply}])
        agent.set_bubble(reply[:18] + ("…" if len(reply) > 18 else ""), 5)
        agent.remember(self, f"与指挥官语音会议：{text[:24]}")
        return {"ok": True, "agent": agent.to_state(self), "reply": reply,
                "action": {"type": "reply"}, "source": "llm"}

    def meet_agent(self, agent_id: str) -> dict:
        agent = self.by_id.get(agent_id)
        if agent is None:
            return {"ok": False, "error": "未知 agent"}
        d = self.districts[agent.district]
        zone = d.zone_at(agent.x, agent.y)
        state_label = agent.to_state(self)["state_label"]
        greeting = (f"喂，我是{agent.name}，{agent.role}。现在在{d.name}的{zone}，状态是{state_label}。"
                    f"有指令直接说。")
        agent.set_bubble("📞 接起会议…", 6)
        self.event("📞", f"你与{agent.name}接通了会议", "call")
        return {
            "ok": True, "agent": agent.to_state(self), "greeting": greeting,
            "quick": ["现在在忙什么？", "接一单活", "去工厂看看", "去流光城镇出差",
                      "汇报一下最近进展", "休息一下"],
        }

    # ------------------------------------------------------------ 外部控制
    def manual_broadcast(self, text: str, agent_id: str | None = None) -> dict:
        agent = self.by_id.get(agent_id or "") or self.by_id.get("ami") or self.agents[0]
        self.world_broadcast(agent, text)
        self.feishu.push_async(f"[Open Worlddive {self.clock()}] 📢 {text}")
        return {"ok": True, "agent": agent.name, "text": text}

    # ------------------------------------------------------------ 序列化
    def company_links(self) -> list[dict]:
        return [{
            **link,
            "a_name": self.districts[link["a"]].name,
            "b_name": self.districts[link["b"]].name,
            "a_company": self.districts[link["a"]].company.get("company", ""),
            "b_company": self.districts[link["b"]].company.get("company", ""),
        } for link in COMPANY_LINKS]

    def world_json(self) -> dict:
        return {
            "districts": [d.to_json() for d in self.districts.values()],
            "company_links": self.company_links(),
        }

    def state_json(self) -> dict:
        live = [o for o in self.orders if o["status"] != "done"]
        done = sorted([o for o in self.orders if o["status"] == "done"],
                      key=lambda o: o.get("done_ts") or 0)[-8:]
        volume = round(sum(e["amount"] for e in self.ledger.entries), 1)
        return {
            "clock": self.clock(), "now": round(self.now, 1),
            "speed": self.speed, "paused": self.paused,
            "districts": [d.to_live() for d in self.districts.values()],
            "company_links": self.company_links(),
            "agents": [a.to_state(self) for a in self.agents],
            "orders": live + done,
            "ledger": {
                "treasury": round(self.ledger.treasury, 1),
                "paid_out": round(self.ledger.paid_out, 1),
                "volume": volume,
                "entries": self.ledger.last(18),
            },
            "events": self.events[-40:],
            "stats": {**self.stats, "token_volume": volume,
                      "kb_count": len(self.kb.entries)},
            "tcs": {
                "status": self.tcs.status(),
                "running": self.tcs.running[:6],
                "recent_done": self.tcs_recent[-4:],
            },
            "workbench": {
                "available": self.workbench.available,
                "runs": len(self.workbench.runs) if self.workbench.available else 0,
            },
            "feishu": self.feishu.status(),
            "recordings": [{"id": r["id"], "agent": r["agent"], "scenario": r["scenario"],
                            "with": r["with"], "clock": r["clock"], "summary": r["summary"],
                            "file": r["file"], "lines": len(r["lines"])}
                           for r in self.recordings[-6:]],
            "skills": self.skills,
            "focus": self.ui_focus,
            "brain": self.brain.status(),
        }
