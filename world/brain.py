"""Open Worlddive · 居民大脑（记忆流 / 检索 / 反思 / 规划 / 对话）。

设计参照斯坦福 generative_agents（vendor/generative_agents 仅作参考，运行时完全自包含，
不 import 原版源码）：

- MemoryStream：associative memory。节点记录类型(event/chat/thought)、描述、重要性
  (poignancy 1~10)、创建时间、最后访问时间、深度与证据节点。
- retrieve：按论文实现打分 recency(0.5) + relevance(3) + importance(2)，每个分量先
  min-max 归一化；无向量模型时 relevance 用字符 bigram 余弦相似度近似。
- reflect：重要性累计达到阈值后生成更高一层洞察（thought 节点），并更新
  agent.reflection；LLM 不可用/失败时回退规则摘要。
- plan：每个游戏日生成当日计划（时段 → 活动 → 建筑），驱动 Agent.decide；
  LLM 不可用时用按职业排的模板计划。
- converse：两个居民相遇时生成短对话。

所有 LLM 调用都走 BrainManager 的单后台线程队列 + 全局限速，不阻塞世界主循环；
结果放回 inbox，由主循环在 step() 里 drain 应用。
环境变量：
- A2A_BRAIN=0          关闭大脑（记忆流也停用，保留旧规则反思）
- A2A_BRAIN_LLM=0      只用规则版大脑（记忆流/检索/模板计划/规则反思）
- A2A_BRAIN_MAX_PER_MIN  LLM 每分钟调用上限（默认 12）
- A2A_BRAIN_MAX_PER_HOUR LLM 每小时调用上限（默认 180，超出则回退规则大脑）
- A2A_BRAIN_MIN_INTERVAL  LLM 两次调用最小间隔秒（默认 0.8）
"""
from __future__ import annotations

import collections
import json
import math
import os
import queue
import random
import re
import threading
import time

BASE_MIN = 9 * 60

# 建筑 kind → 现有规则引擎 intent
KIND_INTENT = {
    "library": "kb", "factory": "tour", "workshop": "skill",
    "bank": "bank", "comms": "comms", "tower": "tour", "bounty": "tour",
}


# ---------------------------------------------------------------- 文本工具
_PUNCT = re.compile(r"[^\w一-鿿]+")


def _clean(s: str) -> str:
    return _PUNCT.sub("", (s or "").lower())


def _grams(s: str) -> set[str]:
    c = _clean(s)
    if len(c) < 2:
        return {c} if c else set()
    return {c[i:i + 2] for i in range(len(c) - 1)}


def _cos(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / math.sqrt(len(a) * len(b))


def parse_json_list(text: str) -> list:
    """从 LLM 输出里尽量抠出 JSON 数组。"""
    if not text:
        return []
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S)
    start, end = t.find("["), t.rfind("]")
    if start == -1:
        return []
    if end > start:
        try:
            data = json.loads(t[start:end + 1])
            return data if isinstance(data, list) else []
        except Exception:
            try:
                data = json.loads(re.sub(r",\s*([\]}])", r"\1", t[start:end + 1]))
                return data if isinstance(data, list) else []
            except Exception:
                pass
    # 输出被截断/格式损坏时，逐个抢救完整的 {...} 对象
    items = []
    for m in re.finditer(r"\{[^{}]*\}", t[start:]):
        try:
            items.append(json.loads(re.sub(r",\s*([\]}])", r"\1", m.group(0))))
        except Exception:
            continue
    return items


def parse_hhmm(s: str) -> int | None:
    m = re.match(r"^\s*(\d{1,2})[:：](\d{2})", str(s or ""))
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if 0 <= h <= 24 and 0 <= mi < 60:
        return h * 60 + mi
    return None


# ---------------------------------------------------------------- 记忆流
class MemoryNode:
    __slots__ = ("id", "kind", "text", "created", "last_accessed", "importance",
                 "keywords", "depth", "evidence", "_grams")

    def __init__(self, nid: int, kind: str, text: str, created: float,
                 importance: float = 3.0, keywords: set[str] | None = None,
                 depth: int = 0, evidence: list[int] | None = None):
        self.id = nid
        self.kind = kind              # event / chat / thought
        self.text = text
        self.created = created
        self.last_accessed = created
        self.importance = max(1.0, min(10.0, float(importance)))
        self.keywords = set(keywords or ())
        self.depth = depth
        self.evidence = list(evidence or [])
        self._grams = _grams(text)

    def as_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "text": self.text,
            "created": round(self.created, 1), "importance": self.importance,
            "depth": self.depth, "evidence": self.evidence,
        }


class MemoryStream:
    """每个 agent 一条独立记忆流。"""

    MAX_NODES = 420

    def __init__(self, agent_id: str):
        self.agent_id = agent_id
        self.nodes: list[MemoryNode] = []
        self._seq = 0

    def add(self, kind: str, text: str, now: float, importance: float = 3.0,
            keywords: set[str] | None = None, depth: int = 0,
            evidence: list[int] | None = None) -> MemoryNode:
        text = (text or "").strip()
        self._seq += 1
        node = MemoryNode(self._seq, kind, text, now, importance, keywords, depth, evidence)
        self.nodes.append(node)
        if len(self.nodes) > self.MAX_NODES:
            # 优先丢最老的 event/chat，保留 thought 与高重要性节点
            for i, n in enumerate(self.nodes):
                if n.kind != "thought":
                    del self.nodes[i]
                    break
            else:
                del self.nodes[0]
        return node

    def get(self, nid: int) -> MemoryNode | None:
        for n in self.nodes:
            if n.id == nid:
                return n
        return None

    def recent(self, n: int = 5, kinds: tuple[str, ...] | None = None) -> list[MemoryNode]:
        pool = [x for x in self.nodes if kinds is None or x.kind in kinds]
        return pool[-n:]

    def count(self, kind: str | None = None) -> int:
        if kind is None:
            return len(self.nodes)
        return sum(1 for n in self.nodes if n.kind == kind)

    def max_depth(self) -> int:
        return max((n.depth for n in self.nodes), default=0)

    def retrieve(self, focal: str, now: float, n_count: int = 5,
                 kinds: tuple[str, ...] | None = None) -> list[MemoryNode]:
        """论文式检索：recency(0.5) + relevance(3) + importance(2)。

        recency = exp(-Δ游戏分钟 / 720)（半衰期约 8 个游戏小时）
        relevance = 字符 bigram 余弦（焦点描述 vs 节点文本）
        importance = poignancy / 10
        """
        pool = [x for x in self.nodes if kinds is None or x.kind in kinds]
        if not pool:
            return []
        fg = _grams(focal)
        rec = [math.exp(-max(0.0, now - x.last_accessed) / 720.0) for x in pool]
        rel = [_cos(x._grams, fg) for x in pool]
        imp = [x.importance / 10.0 for x in pool]

        def norm(vals: list[float]) -> list[float]:
            lo, hi = min(vals), max(vals)
            if hi - lo < 1e-9:
                return [0.5 for _ in vals]
            return [(v - lo) / (hi - lo) for v in vals]

        rn, ln, inn = norm(rec), norm(rel), norm(imp)
        scores = []
        for i, node in enumerate(pool):
            score = 0.5 * rn[i] + 3.0 * ln[i] + 2.0 * inn[i]
            scores.append((score, node))
        scores.sort(key=lambda t: t[0], reverse=True)
        picked = [node for _, node in scores[:n_count]]
        for node in picked:
            node.last_accessed = now
        return picked


# ---------------------------------------------------------------- 重要性启发式
def default_importance(text: str, kind: str = "event") -> float:
    if kind == "thought":
        return 6.0
    if kind == "chat":
        return 5.0
    score = 3.0
    if any(k in text for k in ("完成", "结算", "悬赏", "交付")):
        score = 6.0
    elif any(k in text for k in ("出差", "通话", "会议", "补课")):
        score = 5.0
    elif any(k in text for k in ("接单", "订单", "查阅", "技能", "学习")):
        score = 4.0
    if any(k in text for k in ("休息", "转了一圈", "看到", "散步", "晒太阳", "广播")):
        score = min(score, 2.0)
    return score


# ---------------------------------------------------------------- 单个 Agent 的大脑
class Brain:
    def __init__(self, agent):
        self.agent = agent
        self.stream = MemoryStream(agent.id)
        self.manager: BrainManager | None = None

        # 反思（论文 importance_trigger_max=150；这里按 1~10 的重要性累计）
        self.importance_acc = 0.0
        self.reflect_threshold = 70.0
        self.reflect_min_gap = 30.0      # 两次反思最少间隔（游戏分钟）
        self.last_reflect_at = -1e9
        self.reflect_pending = False

        # 规划
        self.plan: list[dict] = []
        self.plan_day: int | None = None
        self.plan_pending = False
        self.plan_source = "none"        # llm / template / none
        self.plan_cooldown_until = -1e9
        self.plan_step_key: str | None = None

        # 社交对话
        self.chat_pending: set[str] = set()
        self.last_dialogue: list[dict] = []

        # 感知节流
        self.next_perceive = 0.0
        self.seen: dict[str, float] = {}

    # ---------------------------------------------------------- 记忆写入
    def note(self, eng, text: str, importance: float | None = None,
             kind: str = "event", keywords: set[str] | None = None) -> MemoryNode:
        poi = float(importance) if importance is not None else default_importance(text, kind)
        node = self.stream.add(kind, text, eng.now, poi, keywords)
        self.importance_acc += node.importance
        return node

    # ---------------------------------------------------------- 感知
    def perceive(self, eng) -> None:
        now = eng.now
        if now < self.next_perceive:
            return
        self.next_perceive = now + 3.5
        agent = self.agent
        d = eng.districts[agent.district]
        from .agents import STATE_LABEL  # 延迟 import 避免循环依赖
        for other in eng.agents:
            if other is agent or other.district != agent.district:
                continue
            if other.state == "traveling":
                continue
            dist = math.hypot(other.x - agent.x, other.y - agent.y)
            if dist > 4.0:
                continue
            last = self.seen.get(other.id, -1e9)
            if now - last < 25.0:
                continue
            self.seen[other.id] = now
            zone = d.zone_at(agent.x, agent.y)
            label = STATE_LABEL.get(other.state, other.state)
            self.note(eng, f"在{zone}看到{other.name}（{label}）", importance=2.0)

    # ---------------------------------------------------------- 反思
    def maybe_reflect(self, eng) -> None:
        agent = self.agent
        if self.manager is None or not self.manager.enabled:
            self._legacy_reflect(eng)
            return
        if self.importance_acc < self.reflect_threshold:
            return
        if eng.now - self.last_reflect_at < self.reflect_min_gap:
            return
        nodes = self.stream.recent(12, kinds=("event", "chat"))
        if not nodes:
            return
        self.importance_acc = 0.0
        self.last_reflect_at = eng.now
        self.reflect_pending = True
        if self.manager.llm_ready() and self.manager.submit_reflect(agent, nodes):
            return
        self.reflect_pending = False
        self.reflect_fallback(eng, nodes)

    def _legacy_reflect(self, eng) -> None:
        """A2A_BRAIN=0 时的旧规则反思。"""
        if eng.now - self.last_reflect_at < 75:
            return
        self.last_reflect_at = eng.now
        if not self.agent.memory:
            self.agent.reflection = "最近就在镇上四处走走，熟悉环境。"
            return
        recent = "；".join(m.split(" ", 1)[-1] for m in self.agent.memory[-3:])
        self.agent.reflection = f"最近的工作片段：{recent}。节奏不错，继续保持。"

    def reflect_fallback(self, eng, nodes: list[MemoryNode]) -> None:
        picked = self.stream.retrieve("最近的工作和朋友", eng.now, 3)
        src = picked or nodes[-3:]
        text = "；".join(n.text for n in src)[:80]
        insight = f"最近的重点：{text}。节奏不错，继续保持。"
        ev = [n.id for n in src]
        depth = 1 + max((n.depth for n in src), default=0)
        self.stream.add("thought", insight, eng.now, 6.0, depth=depth, evidence=ev)
        self.agent.reflection = insight

    def apply_reflect(self, eng, ok: bool, text: str, meta: dict) -> None:
        self.reflect_pending = False
        nodes: list[MemoryNode] = meta.get("nodes") or []
        if not ok:
            self.reflect_fallback(eng, nodes)
            return
        items = parse_json_list(text)
        thoughts: list[str] = []
        for it in items[:4]:
            if not isinstance(it, dict):
                continue
            thought = str(it.get("thought") or "").strip()
            if not thought:
                continue
            ev_idx = it.get("evidence") or []
            ev: list[int] = []
            if isinstance(ev_idx, list):
                for i in ev_idx:
                    try:
                        k = int(i) - 1
                    except Exception:
                        continue
                    if 0 <= k < len(nodes):
                        ev.append(nodes[k].id)
            ev_nodes = [n for n in nodes if n.id in ev] or nodes[-2:]
            depth = 1 + max((n.depth for n in ev_nodes), default=0)
            self.stream.add("thought", thought[:60], eng.now, 6.0, depth=depth,
                            evidence=[n.id for n in ev_nodes])
            thoughts.append(thought[:60])
        if not thoughts:
            self.reflect_fallback(eng, nodes)
            return
        self.agent.reflection = " / ".join(thoughts[-2:])

    # ---------------------------------------------------------- 规划
    def day_index(self, now: float) -> int:
        return int((BASE_MIN + now) // 1440)

    def clock_minutes(self, now: float) -> int:
        return int((BASE_MIN + now) % 1440)

    def ensure_plan(self, eng) -> None:
        day = self.day_index(eng.now)
        if self.plan_day == day or self.plan_pending:
            return
        if self.manager and self.manager.llm_ready() and self.manager.submit_plan(self.agent):
            self.plan_pending = True
            return
        self.load_fallback_plan(eng, day)

    def load_fallback_plan(self, eng, day: int | None = None) -> None:
        agent = self.agent
        day = self.day_index(eng.now) if day is None else day
        d = eng.districts[agent.district]
        from .agents import ARCH_KINDS
        kinds = ARCH_KINDS.get(agent.arch, ["factory"])
        main = [b for b in d.buildings if b["kind"] in kinds and b["kind"] != "portal"]
        lib = next((b for b in d.buildings if b["kind"] == "library"), None)
        if not main:
            main = [b for b in d.buildings if b["kind"] != "portal"]
        main_name = main[0]["name"] if main else None
        main_kind = main[0]["kind"] if main else "factory"
        main_intent = KIND_INTENT.get(main_kind, "tour")
        lib_name = lib["name"] if lib else None

        def item(start: str, end: str, activity: str, building: str | None,
                 intent: str) -> dict:
            s, e = parse_hhmm(start), parse_hhmm(end)
            return {"start": s, "end": e, "start_str": start, "end_str": end,
                    "activity": activity, "building": building, "building_name": building,
                    "intent": intent}

        plan = [
            item("09:00", "10:30", "投入主线工作，把今天最重要的事推进一轮", main_name, main_intent),
            item("10:30", "11:00", "到广场歇一会儿，晒晒太阳", None, "rest"),
            item("11:00", "12:00", "去图书馆查资料、核对口径", lib_name, "kb"),
            item("12:00", "12:40", "放松一下，和路过的伙伴打个招呼", None, "rest"),
            item("12:40", "15:00", "继续主线工作", main_name, main_intent),
            item("15:00", "15:30", "喝口水休息片刻", None, "rest"),
            item("15:30", "17:30", "推进手上的任务，整理阶段性结果", main_name, main_intent),
            item("17:30", "18:10", "去图书馆补个课、充充电", lib_name, "study"),
            item("18:10", "20:30", "收尾今天的工作，再巡一圈", main_name, main_intent),
            item("20:30", "22:00", "晚上在镇上散散步，准备收工", None, "rest"),
        ]
        self.plan = plan
        self.plan_day = day
        self.plan_pending = False
        self.plan_source = "template"
        self.plan_step_key = None

    def apply_plan(self, eng, ok: bool, text: str, meta: dict) -> None:
        self.plan_pending = False
        day = meta.get("day", self.day_index(eng.now))
        if not ok:
            self.load_fallback_plan(eng, day)
            return
        agent = self.agent
        d = eng.districts[agent.district]
        by_name = {b["name"]: b for b in d.buildings}
        by_id = {b["id"]: b for b in d.buildings}
        items = parse_json_list(text)
        plan: list[dict] = []
        for it in items[:10]:
            if not isinstance(it, dict):
                continue
            s = parse_hhmm(it.get("start") or it.get("from"))
            e = parse_hhmm(it.get("end") or it.get("to"))
            act = str(it.get("activity") or it.get("do") or "").strip()
            bname = str(it.get("building") or it.get("place") or "").strip()
            if s is None or e is None or e <= s or not act:
                continue
            b = by_name.get(bname) or by_id.get(bname)
            intent = self._intent_for(act, b)
            plan.append({
                "start": s, "end": e, "activity": act[:60],
                "building": b["id"] if b else None,
                "building_name": b["name"] if b else None,
                "intent": intent,
            })
        if len(plan) < 2:
            self.load_fallback_plan(eng, day)
            return
        plan.sort(key=lambda x: x["start"])
        self.plan = plan
        self.plan_day = day
        self.plan_source = "llm"
        self.plan_step_key = None
        eng.event("🧠", f"{agent.name} 制定了今日计划：{plan[0]['activity'][:24]}…", "brain")

    def _intent_for(self, activity: str, b: dict | None) -> str:
        kind = b["kind"] if b else None
        act = activity or ""
        if any(k in act for k in ("休息", "放松", "散步", "晒太阳", "发呆", "喝杯", "喝口水",
                                  "午休", "小憩", "吃饭", "午饭", "午餐", "晚饭", "歇")):
            return "rest"
        if any(k in act for k in ("补课", "学习", "上课", "充电", "培训")):
            return "study"
        if kind == "library" and any(k in act for k in ("查", "阅读", "资料", "知识", "看")):
            return "kb"
        if b is not None:
            return KIND_INTENT.get(kind, "tour")
        return "rest" if any(k in act for k in ("散步", "转转", "逛")) else "wander"

    def current_plan_item(self, eng) -> dict | None:
        m = self.clock_minutes(eng.now)
        for it in self.plan:
            if it["start"] <= m < it["end"]:
                return it
        return None

    def try_plan_action(self, eng) -> bool:
        agent = self.agent
        if eng.now < self.plan_cooldown_until:
            return False
        self.ensure_plan(eng)
        item = self.current_plan_item(eng)
        if not item:
            return False
        intent = item.get("intent") or "tour"
        key = f"{item['start']}-{item['end']}-{item['activity'][:12]}"
        d = eng.districts[agent.district]

        if intent == "rest":
            self.plan_step_key = key
            self.plan_cooldown_until = eng.now + random.uniform(5, 8)
            agent.rest(eng)
            return True

        if intent == "study":
            skill = eng.study_need(agent) or next(iter(agent.skill_levels), None)
            if skill and agent.study(eng, skill):
                self.plan_step_key = key
                self.plan_cooldown_until = eng.now + random.uniform(5, 8)
                return True
            intent = "kb"

        if intent == "wander":
            self.plan_step_key = key
            self.plan_cooldown_until = eng.now + random.uniform(4, 7)
            agent.wander(eng)
            return True

        b = d.building(item["building"]) if item.get("building") else None
        if b is None:
            want_kind = {"kb": "library", "skill": "workshop", "bank": "bank",
                         "comms": "comms", "tour": "factory"}.get(intent)
            b = next((x for x in d.buildings
                      if x["kind"] == want_kind and x["kind"] != "portal"), None)
        if b is None:
            return False
        self.plan_step_key = key
        self.plan_cooldown_until = eng.now + random.uniform(5, 8)
        agent.set_bubble(f"按计划：{item['activity'][:16]}", 4)
        if d.zone_at(agent.x, agent.y) == b["name"]:
            agent.intent = intent
            agent.target_building = b["id"]
            agent.on_arrive(eng)
        else:
            agent.walk_to_building(eng, b, intent)
        return True

    # ---------------------------------------------------------- 对话
    def start_dialogue(self, eng, other) -> bool:
        """触发 LLM 对话；返回 True 表示已接管（等待结果或已有待处理）。"""
        if other.id in self.chat_pending or self.agent.id in other.brain.chat_pending:
            return True
        if not (self.manager and self.manager.llm_ready()):
            return False
        if not self.manager.submit_chat(self.agent, other):
            return False
        self.chat_pending.add(other.id)
        other.brain.chat_pending.add(self.agent.id)
        now = eng.now
        for a in (self.agent, other):
            a.state = "social"
            a.until = now + 7.0
            a.chat_cooldown = now + 30.0
            a.set_bubble("……", 6)
        return True

    def apply_dialogue(self, eng, other, ok: bool, text: str, meta: dict) -> None:
        self.chat_pending.discard(other.id)
        other.brain.chat_pending.discard(self.agent.id)
        if not ok:
            self.agent._chat_rule(eng, other)
            return
        items = parse_json_list(text)
        names = {self.agent.name, other.name}
        lines: list[dict] = []
        for it in items[:6]:
            if not isinstance(it, dict):
                continue
            txt = str(it.get("text") or "").strip()
            spk = str(it.get("speaker") or "").strip()
            if not txt:
                continue
            if spk not in names:
                spk = self.agent.name if len(lines) % 2 == 0 else other.name
            lines.append({"speaker": spk, "text": txt[:40]})
        if not lines:
            self.agent._chat_rule(eng, other)
            return
        now = eng.now
        for a in (self.agent, other):
            a.state = "social"
            a.until = now + 5.0
            a.chat_cooldown = now + 28.0
        self.last_dialogue = lines
        other.brain.last_dialogue = lines
        own = [ln["text"] for ln in lines if ln["speaker"] == self.agent.name]
        theirs = [ln["text"] for ln in lines if ln["speaker"] == other.name]
        self.agent.set_bubble((own[-1] if own else lines[-1]["text"])[:24], 7)
        other.set_bubble((theirs[-1] if theirs else lines[0]["text"])[:24], 7)
        summary = " / ".join(f"{ln['speaker']}：{ln['text']}" for ln in lines)[:140]
        self.agent.remember(eng, f"和{other.name}聊天：{summary}", importance=5.0, kind="chat")
        other.brain.note(eng, f"和{self.agent.name}聊天：{summary}", importance=5.0, kind="chat")
        other.memory.append(f"{eng.clock_ts()} 和{self.agent.name}聊天：{summary[:60]}")
        if len(other.memory) > 14:
            other.memory.pop(0)

    # ---------------------------------------------------------- 状态视图
    def plan_view(self, eng) -> dict | None:
        item = self.current_plan_item(eng)
        if not item:
            return None
        return {
            "activity": item["activity"],
            "building": item.get("building_name"),
            "start": f"{item['start'] // 60:02d}:{item['start'] % 60:02d}",
            "end": f"{item['end'] // 60:02d}:{item['end'] % 60:02d}",
            "source": self.plan_source,
        }

    def view(self, eng) -> dict:
        return {
            "nodes": self.stream.count(),
            "thoughts": self.stream.count("thought"),
            "depth": self.stream.max_depth(),
            "importance_acc": round(self.importance_acc, 1),
            "plan_source": self.plan_source,
            "plan": self.plan_view(eng),
            "dialogue": self.last_dialogue[-4:],
        }


# ---------------------------------------------------------------- 后台 LLM 管理
class BrainManager:
    def __init__(self, engine, llm):
        self.engine = engine
        self.llm = llm
        self.enabled = os.environ.get("A2A_BRAIN", "1") != "0"
        self.use_llm = self.enabled and os.environ.get("A2A_BRAIN_LLM", "1") != "0"
        self.max_per_min = int(os.environ.get("A2A_BRAIN_MAX_PER_MIN") or "12")
        self.max_per_hour = int(os.environ.get("A2A_BRAIN_MAX_PER_HOUR") or "180")
        self.min_interval = float(os.environ.get("A2A_BRAIN_MIN_INTERVAL") or "0.8")
        self.queue: queue.Queue = queue.Queue(maxsize=64)
        self.inbox: collections.deque = collections.deque()
        self.lock = threading.Lock()
        self.pending: set[str] = set()
        self._window: collections.deque = collections.deque()
        self._hour_window: collections.deque = collections.deque()
        self._last_call = 0.0
        self._thread: threading.Thread | None = None
        self.calls = 0
        self.ok_calls = 0
        self.errors = 0
        self.skipped = 0
        self.last_error = ""

    # ---- 状态 ----
    def llm_ready(self) -> bool:
        return bool(self.use_llm and self.llm.configured)

    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "llm_ready": self.llm_ready(),
            "llm": self.llm.status(),
            "calls": self.calls, "ok": self.ok_calls, "errors": self.errors,
            "skipped": self.skipped, "queued": self.queue.qsize(),
            "pending": len(self.pending), "last_error": self.last_error,
            "max_per_min": self.max_per_min,
        }

    # ---- 提交任务 ----
    def _submit(self, kind: str, agent, messages: list[dict], meta: dict,
                max_tokens: int, key: str) -> bool:
        if not self.enabled:
            return False
        with self.lock:
            if key in self.pending:
                return False
            job = {"kind": kind, "agent_id": agent.id, "messages": messages,
                   "meta": meta, "max_tokens": max_tokens, "key": key}
            try:
                self.queue.put_nowait(job)
            except queue.Full:
                self.skipped += 1
                return False
            self.pending.add(key)
        self._ensure_worker()
        return True

    def submit_plan(self, agent) -> bool:
        eng = self.engine
        d = eng.districts[agent.district]
        clock = eng.clock()
        buildings = []
        for b in d.buildings:
            if b["kind"] == "portal":
                continue
            buildings.append(f"{b['name']}（{b['sub']}）")
        sys = (
            f"你是「Open Worlddive」开放世界里的居民「{agent.name}」，{agent.org} 的{agent.role}。\n"
            f"人设：{agent.desc}\n"
            f"你所在的小镇叫「{d.name}」，可以去的建筑：{'、'.join(buildings)}。"
            "另外广场可以休息、散步、和人聊天。\n"
            "请为今天 09:00 到 22:00 制定一份合理的日程表，5~7 项，覆盖全天、有工作也有休息。"
            "每一项要符合你的人设和职业，activity 不超过 18 个字。\n"
            "只输出 JSON 数组，不要任何解释或 Markdown，格式：\n"
            '[{"start":"09:00","end":"10:30","activity":"具体在做什么","building":"建筑名（没有就填空字符串）"}]'
        )
        user = f"现在世界时间是 {clock}，你位于{d.name}。请输出今天的日程 JSON 数组。"
        key = f"plan:{agent.id}"
        meta = {"day": agent.brain.day_index(eng.now)}
        return self._submit("plan", agent, [
            {"role": "system", "content": sys},
            {"role": "user", "content": user},
        ], meta, max_tokens=640, key=key)

    def submit_reflect(self, agent, nodes: list[MemoryNode]) -> bool:
        sys = (
            f"你是「Open Worlddive」开放世界里的居民「{agent.name}」，{agent.org} 的{agent.role}。"
            f"人设：{agent.desc}\n"
            "下面是你最近的记忆（带编号）。请站在自己的角度，提炼 2~3 条更高一层的洞察或反思："
            "不要复述原文，要归纳趋势、感受、计划或人际观察，每条不超过 24 个汉字。\n"
            '只输出 JSON 数组，不要解释： [{"thought":"洞察内容","evidence":[依据的记忆编号, ...]}]'
        )
        lines = []
        for i, n in enumerate(nodes, 1):
            tag = {"event": "经历", "chat": "聊天", "thought": "想法"}.get(n.kind, n.kind)
            lines.append(f"{i}. [{tag}] {n.text}")
        user = "最近的记忆：\n" + "\n".join(lines)
        meta = {"nodes": nodes}
        return self._submit("reflect", agent, [
            {"role": "system", "content": sys},
            {"role": "user", "content": user},
        ], meta, max_tokens=240, key=f"reflect:{agent.id}")

    def submit_chat(self, agent, other) -> bool:
        eng = self.engine
        d = eng.districts[agent.district]
        zone = d.zone_at(agent.x, agent.y)
        mem_a = "；".join(m.text for m in agent.brain.stream.recent(3, kinds=("event", "chat", "thought")))
        mem_b = "；".join(m.text for m in other.brain.stream.recent(3, kinds=("event", "chat", "thought")))
        sys = (
            "你在扮演「Open Worlddive」开放世界里的两位居民，请写一段自然的中文短对话。\n"
            f"A：{agent.name}，{agent.org} 的{agent.role}。{agent.desc}\n"
            f"B：{other.name}，{other.org} 的{other.role}。{other.desc}\n"
            "两人在同一个场景巧遇，聊 4 句以内，每人最多 2 句；口语、有性格、不写动作和旁白，每句不超过 22 字。\n"
            '只输出 JSON 数组，不要解释：[{"speaker":"A的名字或B的名字","text":"台词"}]'
        )
        user = (
            f"时间 {eng.clock()}，地点：{d.name}的{zone}。\n"
            f"{agent.name} 最近的记忆：{mem_a or '刚来到这里'}\n"
            f"{other.name} 最近的记忆：{mem_b or '刚来到这里'}"
        )
        key = "chat:" + ":".join(sorted((agent.id, other.id)))
        meta = {"other_id": other.id}
        return self._submit("chat", agent, [
            {"role": "system", "content": sys},
            {"role": "user", "content": user},
        ], meta, max_tokens=220, key=key)

    # ---- 后台线程 ----
    def _ensure_worker(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._worker, name="brain-llm", daemon=True)
        self._thread.start()

    def _wait_budget(self, max_wait: float = 15.0) -> bool:
        """全局限速；返回 False 表示等待过久丢弃任务（调用方回退规则）。"""
        deadline = time.monotonic() + max_wait
        while True:
            now = time.monotonic()
            with self.lock:
                while self._hour_window and now - self._hour_window[0] > 3600.0:
                    self._hour_window.popleft()
                if len(self._hour_window) >= self.max_per_hour:
                    return False
                while self._window and now - self._window[0] > 60.0:
                    self._window.popleft()
                over = len(self._window) >= self.max_per_min
                wait = 0.0
                if over:
                    wait = max(wait, 60.0 - (now - self._window[0]))
                if now - self._last_call < self.min_interval:
                    wait = max(wait, self.min_interval - (now - self._last_call))
                if wait <= 0:
                    self._window.append(now)
                    self._hour_window.append(now)
                    self._last_call = now
                    return True
            if time.monotonic() + wait > deadline:
                return False
            time.sleep(min(wait, 0.5) + 0.02)

    def _worker(self) -> None:
        while True:
            job = self.queue.get()
            try:
                max_wait = 95.0 if job["kind"] == "plan" else 15.0
                if not self._wait_budget(max_wait):
                    self.skipped += 1
                    self._finish(job, False, "rate_limited")
                    continue
                self.calls += 1
                try:
                    text = self.llm.chat(job["messages"], max_tokens=job["max_tokens"])
                    self.ok_calls += 1
                    self._finish(job, True, text)
                except Exception as exc:  # noqa: BLE001
                    self.errors += 1
                    self.last_error = f"{type(exc).__name__}: {exc}"[:160]
                    self._finish(job, False, self.last_error)
            finally:
                self.queue.task_done()

    def _finish(self, job: dict, ok: bool, text: str) -> None:
        with self.lock:
            self.pending.discard(job["key"])
            self.inbox.append({
                "kind": job["kind"], "agent_id": job["agent_id"],
                "meta": job["meta"], "ok": ok, "text": text,
            })

    # ---- 主循环接入 ----
    def tick(self) -> None:
        self.drain()
        if not self.enabled:
            return
        for a in self.engine.agents:
            try:
                a.brain.perceive(self.engine)
            except Exception:
                pass

    def drain(self) -> None:
        while True:
            with self.lock:
                if not self.inbox:
                    break
                item = self.inbox.popleft()
            try:
                self._apply(item)
            except Exception as exc:  # 单条结果异常不影响主循环
                self.last_error = f"apply:{type(exc).__name__}: {exc}"[:160]

    def _apply(self, item: dict) -> None:
        eng = self.engine
        agent = eng.by_id.get(item["agent_id"])
        if agent is None:
            return
        kind = item["kind"]
        meta = item.get("meta") or {}
        if kind == "plan":
            agent.brain.apply_plan(eng, item["ok"], item["text"], meta)
        elif kind == "reflect":
            agent.brain.apply_reflect(eng, item["ok"], item["text"], meta)
        elif kind == "chat":
            other = eng.by_id.get(meta.get("other_id") or "")
            if other is not None:
                agent.brain.apply_dialogue(eng, other, item["ok"], item["text"], meta)
