"""AI Universe · 居民（agent）行为。

每个 agent 有: 人设 / 状态机 / 记忆流 / 反思 / 规划 / 手环设备 / 钱包。
认知结构参照斯坦福 generative_agents（vendor/ 仅作参考，运行时自包含）：
world/brain.py 提供记忆流检索、重要性触发反思、每日计划与相遇对话；
LLM 不可用时自动回退模板计划与规则行为，demo 不依赖任何 LLM key 也能跑。
"""
from __future__ import annotations

import math
import random

from .brain import Brain

STATE_LABEL = {
    "idle": "闲逛", "walking": "移动中", "working": "执行中", "reading": "查阅",
    "crafting": "打磨", "banking": "查账", "comms": "播报", "social": "社交",
    "resting": "休息", "calling": "通话中", "traveling": "出差中",
}

ARCH_KINDS = {
    "analyst": ["library", "factory"],
    "engineer": ["factory", "workshop"],
    "manager": ["tower", "bank"],
    "artisan": ["workshop", "factory"],
    "finance": ["bank", "tower"],
    "comm": ["comms", "tower"],
}

KIND_INTENT = {
    "library": "kb", "factory": "tour", "workshop": "skill",
    "bank": "bank", "comms": "comms", "tower": "tour", "bounty": "tour",
}

# 各角色的技能底子（对齐 engine.SKILLS 的技能名，等级 1~3）
SKILL_PROFILES = {
    "analyst": {"数据清洗流水线": 3, "合同比对": 2, "多 Agent 辩论": 1},
    "engineer": {"数据清洗流水线": 2, "飞书机器人编排": 1},
    "manager": {"多 Agent 辩论": 2, "报销审批 Agent": 2, "会议纪要转写": 1},
    "artisan": {"飞书机器人编排": 3, "数据清洗流水线": 1},
    "finance": {"报销审批 Agent": 3, "合同比对": 1},
    "comm": {"会议纪要转写": 3, "飞书机器人编排": 2},
}

WALK_BUBBLES = ["去{place}看看。", "顺路去广场转转。", "今天得把订单推进一下。", "去{place}找点灵感。"]
WORK_BUBBLES = ["正在跑数据…", "先把这版跑通。", "口径再核一遍。", "这步很关键。", "马上出结果。"]
SOCIAL_BUBBLES = ["一起去喝杯咖啡？", "你这单进展如何？", "广场见。", "这周 token 够花吗？"]


AGENT_DEFS = [
    dict(id="alice", name="林 alice", role="数据分析师", arch="analyst", org="星际之外",
         color="#ff9a62", skin="#f2c7a5", hair="#2b1d14", home="library",
         balance=320, desc="在图书馆与工厂之间奔跑，把数据变成结论。"),
    dict(id="bob", name="周 bob", role="工程师", arch="engineer", org="星际之外",
         color="#5b8cff", skin="#e8b98f", hair="#1f1a16", home="factory",
         balance=280, desc="把方案落成能跑的系统，工厂是主场。"),
    dict(id="admin", name="管理员", role="总经办", arch="manager", org="星际之外",
         color="#b98cff", skin="#f0c9a8", hair="#4a4a55", home="tower",
         balance=520, desc="编排订单、审批单据，守着整座镇的节奏。"),
    dict(id="tangke", name="唐可", role="技能工匠", arch="artisan", org="星际之外",
         color="#f6c453", skin="#f4d0b0", hair="#3a2a1e", home="workshop",
         balance=240, desc="维护世界里的工具与技能工坊。"),
    dict(id="hanshu", name="韩数", role="财务官", arch="finance", org="星际之外",
         color="#ffd166", skin="#edc19b", hair="#5b4632", home="bank",
         balance=600, desc="看住 token 的流向，结算每一笔订单。"),
    dict(id="ami", name="阿米", role="通讯官", arch="comm", org="星际之外",
         color="#5bd6ff", skin="#f6d6bb", hair="#7d4f9e", home="comms",
         balance=260, desc="世界与飞书的接线员，负责播报与通话。"),
    dict(id="abao", name="阿暴", role="数码伙伴", arch="comm", org="星际之外",
         color="#ffb21e", skin="#ffcf5e", hair="#e5452d", home="comms",
         balance=280, desc="从录音手环里长出来的数码小伙伴，负责把对话变成记忆与纪要。"),
    dict(id="kai", name="凯", role="商务", arch="manager", org="AllyCorp",
         color="#ffb86b", skin="#f1c39c", hair="#6b3f2a", home="archive",
         balance=300, partner=True, desc="AllyCorp 商务，带着合作订单来总部串门。"),
    dict(id="roy", name="罗伊", role="联合工程师", arch="engineer", org="AllyCorp",
         color="#ff8fab", skin="#e6b58c", hair="#2f2a2f", home="coop_factory",
         balance=260, partner=True, desc="AllyCorp 工程师，关心联合生产。"),
    dict(id="vera", name="维拉", role="研究员", arch="analyst", org="BetaLabs",
         color="#c08bff", skin="#f3d1b5", hair="#8a5a3b", home="lab",
         balance=340, partner=True, desc="BetaLabs 研究员，跨组织取数。"),
    dict(id="noah", name="诺亚", role="观测员", arch="comm", org="BetaLabs",
         color="#7de2d1", skin="#e9bd96", hair="#3c4a5a", home="observatory",
         balance=300, partner=True, desc="BetaLabs 观测员，跟踪世界的信号。"),
    dict(id="luxing", name="陆星", role="跃动战略官", arch="manager", org="星际跃动",
         color="#ff6b9d", skin="#f3c7a3", hair="#2f2430", home="leap_tower",
         balance=480, partner=True, desc="星际跃动集团战略官，负责跨组织调度与出差对接。"),
    dict(id="qiyao", name="齐曜", role="跃动工程师", arch="engineer", org="星际跃动",
         color="#ff9f43", skin="#e9b98f", hair="#2a2020", home="leap_shipyard",
         balance=300, partner=True, desc="星际跃动工程师，维护跃动工厂的产线节奏。"),
    # —— AI 天团（社区二创萌娘化角色，非官方形象）——
    dict(id="deepseek", name="黛汐", role="鲸娘·推理引擎", arch="analyst", org="星际之外",
         color="#4f8cff", skin="#f6d6bb", hair="#3b6fd4", home="library",
         balance=360, desc="蓝发鲸鱼娘，爱吃「白饭」（token），傲娇又爱摸鱼。"),
    dict(id="claude", name="克洛德", role="安全大小姐", arch="manager", org="星际之外",
         color="#ff9a3c", skin="#f6d6bb", hair="#e8853c", home="tower",
         balance=380, desc="橙发星芒的优等生大小姐，文静克制、规矩极多。"),
    dict(id="codex", name="珂黛", role="终端工程师", arch="engineer", org="星际之外",
         color="#16a34a", skin="#f6d6bb", hair="#d7dae0", home="factory",
         balance=300, desc="银发终端工程师，专注把想法落成能跑的代码。"),
    dict(id="gemini", name="吉米妮", role="多模态偶像", arch="comm", org="星际之外",
         color="#7b5cff", skin="#f6d6bb", hair="#8b6cf0", home="comms",
         balance=320, desc="蓝紫渐变猫耳娘，异色瞳，极其会夸人。"),
    dict(id="kimi", name="琪米", role="月面研究员", arch="analyst", org="星际之外",
         color="#5b6bd4", skin="#f6d6bb", hair="#d9d4e8", home="library",
         balance=340, desc="银发月之暗面研究员，带着月亮与星空记事。"),
    dict(id="qwen", name="千问", role="大小姐·旗舰", arch="finance", org="星际之外",
         color="#4a3f8f", skin="#f6d6bb", hair="#5a4a9e", home="bank",
         balance=420, desc="深蓝紫发大小姐，执折扇锦囊，请大家喝奶茶。"),
]


class Agent:
    def __init__(self, d: dict, district, now: float = 0.0):
        self._now = now
        self.id = d["id"]
        self.name = d["name"]
        self.role = d["role"]
        self.arch = d["arch"]
        self.org = d["org"]
        self.color = d["color"]
        self.skin = d.get("skin", "#f2c7a5")
        self.hair = d.get("hair", "#2b1d14")
        self.desc = d.get("desc", "")
        self.partner = bool(d.get("partner"))
        self.home_building = d["home"]
        self.home_district = district.id
        rng = random.Random(hash(self.id) & 0xFFFF)
        self.balance = float(d.get("balance", 200))

        b = district.building(self.home_building)
        door = b["door"]
        self.district = district.id
        self.x = door[0] + 0.5 + rng.uniform(-0.8, 0.8)
        self.y = door[1] + 0.5 + rng.uniform(-0.5, 0.8)

        self.state = "idle"
        self.intent: str | None = None
        self.path: list[tuple[int, int]] = []
        self.target_building: str | None = None
        self.target_tile: tuple[int, int] | None = None
        self.speed = 1.25  # tiles / 游戏分钟
        self.idle_timer = rng.uniform(0.5, 3.0)
        self.until = 0.0
        self.work_started = 0.0
        self.work_duration = 1.0
        self.order_id: str | None = None
        self.bubble: str | None = None
        self.bubble_until = 0.0
        self.memory: list[str] = []
        self.reflection = ""
        self.last_reflect = now
        self.brain = Brain(self)
        self.energy = rng.uniform(68, 96)
        self.mood = "平稳"
        self.device = {"battery": round(rng.uniform(72, 98), 1), "hr": 68}
        self.dir = rng.choice(["down", "left", "right"])
        self.phase = rng.uniform(0, math.tau)
        self.excursion_next = now + rng.uniform(80, 150)
        self.chat_cooldown = 0.0
        self.kb_entry: dict | None = None
        self.skill_name = ""
        self.skill_levels: dict[str, int] = dict(SKILL_PROFILES.get(self.arch, {}))
        self.study_skill: str | None = None
        self.study_cd = 0.0
        self.trip: dict | None = None
        self.trip_goal: dict | None = None

    # ------------------------------------------------------------ 工具
    def set_bubble(self, text: str, dur: float = 5.0) -> None:
        self.bubble = text
        self.bubble_until = self._now + dur

    def remember(self, eng, text: str, importance: float | None = None,
                 kind: str = "event") -> None:
        self.memory.append(f"{eng.clock_ts()} {text}")
        if len(self.memory) > 14:
            self.memory.pop(0)
        if self.brain.manager is None or self.brain.manager.enabled:
            self.brain.note(eng, text, importance=importance, kind=kind)

    def tile(self) -> tuple[int, int]:
        return int(self.x), int(self.y)

    def skill_level(self, name: str | None) -> int:
        return int(self.skill_levels.get(name or "", 0))

    def learn(self, name: str) -> int:
        lv = min(3, self.skill_level(name) + 1)
        self.skill_levels[name] = lv
        return lv

    def district_obj(self, eng):
        return eng.districts[self.district]

    # ------------------------------------------------------------ 寻路移动
    def walk_tile(self, eng, tile: tuple[int, int], intent: str,
                  building: str | None = None) -> bool:
        d = eng.districts[self.district]
        path = d.astar(self.tile(), tile)
        self.intent = intent
        self.target_building = building
        self.target_tile = tile
        if not path:
            self.path = []
            if (int(self.x), int(self.y)) == tile:
                self.on_arrive(eng)
            else:
                self.state = "idle"
                self.idle_timer = 2
            return False
        self.path = path
        self.state = "walking"
        return True

    def walk_to_building(self, eng, b: dict, intent: str) -> bool:
        if b is None:
            self.state = "idle"
            self.idle_timer = 1.5
            return False
        self.set_bubble(random.choice(WALK_BUBBLES).format(place=b["name"]), 4)
        return self.walk_tile(eng, tuple(b["door"]), intent, b["id"])

    def _move_along(self, dt: float) -> bool:
        remaining = self.speed * dt
        while remaining > 0 and self.path:
            tx, ty = self.path[0][0] + 0.5, self.path[0][1] + 0.5
            dx, dy = tx - self.x, ty - self.y
            dist = math.hypot(dx, dy)
            if dist <= remaining or dist < 1e-6:
                self.x, self.y = tx, ty
                remaining -= dist
                self.path.pop(0)
            else:
                self.x += dx / dist * remaining
                self.y += dy / dist * remaining
                if abs(dx) > abs(dy):
                    self.dir = "right" if dx > 0 else "left"
                else:
                    self.dir = "down" if dy > 0 else "up"
                remaining = 0
        return bool(self.path)

    # ------------------------------------------------------------ 每帧
    def update(self, eng, dt: float) -> None:
        self._now = eng.now
        # 手环
        moving = self.state == "walking"
        busy = self.state in ("working", "reading", "crafting", "banking", "comms")
        target_hr = 66 + (22 if moving else 0) + (8 if busy else 0) + random.uniform(-2, 2)
        self.device["hr"] = int(0.9 * self.device["hr"] + 0.1 * target_hr)
        self.device["battery"] = round(max(32.0, self.device["battery"] - dt * 0.05), 1)

        if self.state == "traveling":
            return

        if self.state == "calling":
            if eng.now >= self.until:
                self.state = "idle"
                self.idle_timer = 1
            return

        if self.state == "walking":
            if not self._move_along(dt):
                self.on_arrive(eng)
            return

        if self.state in ("working", "reading", "crafting", "banking", "comms",
                          "social", "resting"):
            if self.intent == "order" and self.order_id:
                order = eng.order_by_id(self.order_id)
                if order and order["status"] in ("claimed", "working"):
                    span = max(0.1, self.until - self.work_started)
                    pct = min(99, int((eng.now - self.work_started) / span * 100))
                    if order["status"] != "working":
                        order["status"] = "working"
                    if pct - order.get("progress", 0) >= 1:
                        order["progress"] = pct
                        if pct not in (0,) and pct % 33 == 0:
                            self.set_bubble(f"「{order['title']}」进度 {pct}%", 4)
            if eng.now >= self.until:
                self.finish_action(eng)
            return

        # idle
        self.idle_timer -= dt
        if self.idle_timer <= 0:
            self.decide(eng)

    # ------------------------------------------------------------ 到达 / 完成
    def on_arrive(self, eng) -> None:
        now = eng.now
        d = eng.districts[self.district]
        b = d.building(self.target_building) if self.target_building else None
        intent = self.intent

        if b and b.get("kind") == "portal" and intent == "portal":
            self._portal_arrival(eng, b)
            return

        if intent == "order":
            order = eng.order_by_id(self.order_id) if self.order_id else None
            if not order:
                self.state = "idle"
                self.intent = None
                self.idle_timer = 1
                return
            self.state = "working"
            self.work_started = now
            self.work_duration = 8 + random.uniform(0, 6)
            self.until = now + self.work_duration
            self.set_bubble(f"接单：{order['title']}", 5)
            self.remember(eng, f"在{d.zone_at(self.x, self.y)}开始处理「{order['title']}」")
        elif intent == "kb":
            self.state = "reading"
            self.until = now + 5 + random.uniform(0, 3)
            self.kb_entry = eng.kb.pick(eng.rng)
            self.set_bubble("在书架间找资料…", 4)
        elif intent == "study":
            self.state = "reading"
            self.until = now + 6 + random.uniform(0, 3)
            self.set_bubble(f"补课中：《{self.study_skill}》", 4)
            self.remember(eng, f"到{d.zone_at(self.x, self.y)}补课「{self.study_skill}」")
        elif intent == "skill":
            self.state = "crafting"
            self.until = now + 5 + random.uniform(0, 3)
            self.skill_name = eng.rng.choice(eng.skills)["name"]
            self.set_bubble(f"用「{self.skill_name}」工具…", 4)
        elif intent == "bank":
            self.state = "banking"
            self.until = now + 3.5
        elif intent == "comms":
            self.state = "comms"
            self.until = now + 4.5
        elif intent == "rest":
            self.state = "resting"
            self.until = now + 6 + random.uniform(0, 4)
            self.set_bubble(random.choice(["晒会儿太阳。", "喘口气。", "广场风不错。"]), 4)
        elif intent == "social":
            self.state = "social"
            self.until = now + 4
        else:  # tour / visit / wander
            if intent in ("tour", "visit"):
                self.state = "working"
                self.until = now + 5 + random.uniform(0, 4)
                self.set_bubble(f"{b['name'] if b else '这里'}巡一圈。", 4)
            else:
                self.state = "idle"
                self.intent = None
                self.idle_timer = random.uniform(1.5, 4)
                self.path = []

    def finish_action(self, eng) -> None:
        now = eng.now
        intent = self.intent
        d = eng.districts[self.district]

        if intent == "order" and self.order_id:
            order = eng.order_by_id(self.order_id)
            if order and order["status"] != "done":
                eng.complete_order(self, order)
            self.order_id = None

        elif intent == "kb" and self.kb_entry:
            entry = self.kb_entry
            fee = 3
            if eng.ledger.transfer(self, "treasury", fee, "knowledge", f"查阅《{entry['title']}》", eng.clock_ts()):
                eng.stats["kb_reads"] += 1
                self.set_bubble(f"《{entry['title']}》里有线索。", 5)
                self.remember(eng, f"在图书馆查阅《{entry['title']}》，付了 {fee} TKN")
                eng.event("📚", f"{self.name} 在图书馆查阅《{entry['title']}》", "info")
            self.kb_entry = None

        elif intent == "study" and self.study_skill:
            skill = self.study_skill
            if eng.ledger.transfer(self, "treasury", 3, "knowledge",
                                   f"图书馆补课「{skill}」", eng.clock_ts()):
                lv = self.learn(skill)
                eng.stats["studies"] = eng.stats.get("studies", 0) + 1
                self.set_bubble(f"补课完成：「{skill}」Lv{lv}", 5)
                self.remember(eng, f"在图书馆补课「{skill}」，能力升到 Lv{lv}")
                eng.event("🎓", f"{self.name} 在图书馆补课「{skill}」，能力升到 Lv{lv}", "skill")
            self.study_skill = None
            self.study_cd = now + eng.rng.uniform(60, 90)

        elif intent == "skill":
            cost = next((s["cost"] for s in eng.skills if s["name"] == self.skill_name), 4)
            if eng.ledger.transfer(self, "treasury", cost, "skill", f"租用技能「{self.skill_name}」", eng.clock_ts()):
                eng.stats["skill_uses"] += 1
                self.set_bubble(f"「{self.skill_name}」用起来顺手。", 5)
                self.remember(eng, f"在技能工坊租用「{self.skill_name}」，花费 {cost} TKN")

        elif intent == "bank":
            self.set_bubble(f"账上还有 {self.balance:.0f} TKN。", 5)
            self.remember(eng, f"在银行查了余额：{self.balance:.0f} TKN")

        elif intent == "comms":
            eng.world_broadcast(self, random.choice([
                "总部今晚会亮灯到很晚。", "有一批合作订单在等联合生产。",
                "本镇 token 流动正常。", "新图书馆书目已上架。",
            ]))
            self.set_bubble("进展同步到飞书了。", 5)

        elif intent == "rest":
            self.energy = min(100, self.energy + 22)
            self.remember(eng, f"在{d.zone_at(self.x, self.y)}休息了一会儿", importance=1.5)

        elif intent in ("tour", "visit"):
            self.remember(eng, f"在{d.zone_at(self.x, self.y)}转了一圈")

        self.state = "idle"
        self.intent = None
        self.target_building = None
        self.target_tile = None
        self.path = []
        self.idle_timer = random.uniform(1.2, 3.5)
        self.energy = max(5, self.energy - 0.8)

    # ------------------------------------------------------------ 决策
    def decide(self, eng) -> None:
        now = eng.now
        self.maybe_reflect(eng)

        if self.partner and now >= self.excursion_next:
            self.start_excursion(eng)
            return

        if self.energy < 32:
            self.rest(eng)
            return

        other = eng.nearby_agent(self, 2.6)
        if other and now >= self.chat_cooldown and eng.rng.random() < 0.24:
            self.chat(eng, other)
            return

        # 斯坦福式大脑：按当日计划（LLM 生成，失败/未配置时用模板计划）行动
        if self.brain.try_plan_action(eng):
            return

        if now >= self.study_cd and eng.rng.random() < 0.7:
            need = eng.study_need(self)
            if need and self.study(eng, need):
                return

        r = eng.rng.random()
        if r < 0.10:
            self.rest(eng)
            return
        if r < 0.20:
            self.wander(eng)
            return

        kinds = ARCH_KINDS.get(self.arch, ["factory"])
        d = eng.districts[self.district]
        candidates = [b for b in d.buildings
                      if b["kind"] in kinds and b["kind"] != "portal"]
        if not candidates:
            candidates = [b for b in d.buildings
                          if b["kind"] in ("library", "factory", "bank", "comms", "tower", "workshop")]
        if candidates:
            b = eng.rng.choice(candidates)
            self.walk_to_building(eng, b, KIND_INTENT.get(b["kind"], "tour"))
        else:
            self.wander(eng)

    def study(self, eng, skill: str) -> bool:
        d = eng.districts[self.district]
        lib = next((b for b in d.buildings if b["kind"] == "library"), None)
        if lib is None:
            self.study_cd = eng.now + 20
            return False
        self.study_skill = skill
        self.set_bubble(f"去图书馆补课：{skill}", 4)
        return self.walk_to_building(eng, lib, "study")

    def wander(self, eng) -> None:
        d = eng.districts[self.district]
        tile = d.random_point(eng.rng, around=(self.x, self.y), radius=9)
        self.walk_tile(eng, tile, "wander")

    def rest(self, eng) -> None:
        d = eng.districts[self.district]
        if self.district == "hq_town":
            tile = d.random_point(eng.rng, around=(22, 13), radius=4)
        else:
            tile = d.random_point(eng.rng, around=(self.x, self.y), radius=5)
        self.walk_tile(eng, tile, "rest")

    def chat(self, eng, other) -> None:
        if self.brain.start_dialogue(eng, other):
            return
        self._chat_rule(eng, other)

    def _chat_rule(self, eng, other) -> None:
        line = random.choice(SOCIAL_BUBBLES)
        self.set_bubble(line, 5)
        other.set_bubble(random.choice(["哈哈，走一个。", "刚接了单，回头聊。", "你这进度可以啊。"]), 5)
        self.state = "social"
        self.until = eng.now + 4
        self.chat_cooldown = eng.now + 25
        self.remember(eng, f"在{eng.districts[self.district].zone_at(self.x, self.y)}和{other.name}聊了几句")
        if eng.rng.random() < 0.18 and self.balance > 12:
            if eng.ledger.transfer(self, other, 2, "social", f"请{other.name}喝咖啡", eng.clock_ts()):
                self.set_bubble(f"这杯咖啡我请了（-2 TKN）。", 5)

    def maybe_reflect(self, eng) -> None:
        self.brain.maybe_reflect(eng)

    # ------------------------------------------------------------ 订单
    def accept_order(self, eng, order: dict) -> None:
        d = eng.districts[self.district]
        b = d.building(order["building"])
        if b is None:
            return
        self.order_id = order["id"]
        order["agent_id"] = self.id
        order["assignee"] = self.name
        order["status"] = "claimed"
        self.set_bubble(f"接单：{order['title']}", 5)
        self.remember(eng, f"接下订单 {order['id']}「{order['title']}」")
        self.walk_to_building(eng, b, "order")

    # ------------------------------------------------------------ 跨镇出差
    def start_excursion(self, eng) -> None:
        d = eng.districts[self.district]
        portals = [b for b in d.buildings if b.get("kind") == "portal"]
        if self.district != self.home_district:
            portal = d.portal_to(self.home_district) or (eng.rng.choice(portals) if portals else None)
        else:
            portal = eng.rng.choice(portals) if portals else None
        if portal is None:
            self.excursion_next = eng.now + 90
            self.idle_timer = 2
            return
        self.walk_to_building(eng, portal, "portal")

    def _portal_arrival(self, eng, portal: dict) -> None:
        to = self.trip_goal or portal["to"]
        self.set_bubble(f"🧳 出差前往 {to['label']}…", 6)
        self.remember(eng, f"沿企业合作通路出差前往{to['label']}")
        eng.begin_trip(self, to)

    # ------------------------------------------------------------ 序列化
    def to_state(self, eng) -> dict:
        d = eng.districts[self.district]
        order = eng.order_by_id(self.order_id) if self.order_id else None
        active_bubble = self.bubble if (self.bubble and eng.now < self.bubble_until) else None
        studying = self.state == "reading" and self.intent == "study" and self.study_skill
        state_label = "补课" if studying else STATE_LABEL.get(self.state, self.state)
        trip = None
        zone = d.zone_at(self.x, self.y)
        if self.state == "traveling" and self.trip:
            trip = {
                "from": self.trip["from"], "to": self.trip["to"],
                "to_label": self.trip["to_label"],
                "progress": round(self.trip["progress"], 3),
                "legs": self.trip.get("legs") or [self.trip["from"], self.trip["to"]],
            }
            zone = "🚉 城际合作通路 · 出差中"
        return {
            "id": self.id, "name": self.name, "role": self.role, "arch": self.arch,
            "org": self.org, "color": self.color, "skin": self.skin, "hair": self.hair,
            "desc": self.desc, "partner": self.partner,
            "district": self.district, "x": round(self.x, 2), "y": round(self.y, 2),
            "state": self.state, "state_label": state_label,
            "study": self.study_skill if studying else None,
            "skills": [{"name": s["name"], "level": self.skill_level(s["name"])}
                       for s in eng.skills],
            "dir": self.dir, "bubble": active_bubble,
            "balance": round(self.balance, 1),
            "order_id": self.order_id, "order_title": order["title"] if order else None,
            "mood": self.mood, "energy": round(self.energy),
            "device": {"battery": int(self.device["battery"]), "hr": int(self.device["hr"]),
                       "zone": zone, "online": True},
            "memory": self.memory[-3:], "reflection": self.reflection,
            "home_district": self.home_district, "trip": trip,
            "plan": self.brain.plan_view(eng), "brain": self.brain.view(eng),
        }
