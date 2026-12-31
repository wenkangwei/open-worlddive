#!/usr/bin/env python3
"""世界大脑离线自测：记忆流检索 / 模板计划 / LLM 计划·反思·对话（假 LLM）/ 回退路径。"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ["A2A_LLM_DISABLE_AUTO"] = "1"
os.environ["A2A_BRAIN_MAX_PER_MIN"] = "200"
os.environ["A2A_BRAIN_MIN_INTERVAL"] = "0"

from world.brain import MemoryStream, default_importance, parse_hhmm, parse_json_list  # noqa: E402
from world.engine import Engine  # noqa: E402


class FakeLlm:
    configured = True

    def __init__(self):
        self.calls = {"plan": 0, "reflect": 0, "chat": 0}
        self.fail = False
        self.lock = threading.Lock()

    def status(self):
        return {"configured": True, "base_url": "fake://", "model": "fake", "api_key": False}

    def chat(self, messages, max_tokens=256):
        sysmsg = messages[0]["content"]
        user = messages[-1]["content"]
        time.sleep(0.005)
        if self.fail:
            raise RuntimeError("fake failure")
        with self.lock:
            if "日程表" in sysmsg:
                self.calls["plan"] += 1
                return json.dumps([
                    {"start": "09:00", "end": "10:30", "activity": "在图书馆查阅资料核对口径",
                     "building": "图书馆"},
                    {"start": "10:30", "end": "11:00", "activity": "到广场休息晒太阳", "building": ""},
                    {"start": "11:00", "end": "12:30", "activity": "在工厂推进生产任务", "building": "工厂"},
                    {"start": "12:30", "end": "14:00", "activity": "去图书馆补课学习", "building": "图书馆"},
                ], ensure_ascii=False)
            if "洞察" in sysmsg:
                self.calls["reflect"] += 1
                n = sum(1 for ln in user.splitlines() if ln.strip()[:2].rstrip(".").isdigit())
                return "```json\n" + json.dumps([
                    {"thought": "最近在图书馆和岗位之间来回奔波，节奏很稳", "evidence": [1, 2]},
                    {"thought": "和伙伴们的合作比单打独斗更有干劲", "evidence": [min(3, max(1, n))]},
                ], ensure_ascii=False) + "\n```"
            if "短对话" in sysmsg:
                self.calls["chat"] += 1
                return json.dumps([
                    {"speaker": "谁", "text": "今天计划顺利吗？"},
                    {"speaker": "谁", "text": "按部就班，刚把资料查完。"},
                    {"speaker": "谁", "text": "那挺好啊，回头一起对个口径。"},
                    {"speaker": "谁", "text": "没问题，广场见。"},
                ], ensure_ascii=False)
        return "[{\"thought\":\"默认\",\"evidence\":[1]}]"


def check_memory():
    st = MemoryStream("t")
    st.add("event", "在图书馆查阅《Open Worlddive 世界协议》，付了 3 TKN", 0, 4)
    st.add("event", "完成订单 整理本周市场数据口径，结算 20 TKN", 10, 6)
    st.add("event", "在广场休息了一会儿", 100, 1.5)
    top = st.retrieve("订单 数据 结算", 110, 1)[0]
    assert "完成订单" in top.text, f"relevance/importance 检索异常: {top.text}"
    top = st.retrieve("图书馆 查阅 资料", 110, 1)[0]
    assert "图书馆" in top.text, f"焦点检索异常: {top.text}"

    # 同等相关/重要性时，越近访问越靠前
    st2 = MemoryStream("r")
    st2.add("event", "整理数据口径", 0, 5)
    st2.add("event", "整理数据口径", 500, 5)
    picked = st2.retrieve("整理数据口径", 505, 1)[0]
    assert picked.created == 500, f"recency 未生效: {picked.created}"

    # 容量上限且保留 thought
    st3 = MemoryStream("c")
    st3.add("thought", "一条洞察", 0, 6, depth=1)
    for i in range(500):
        st3.add("event", f"事件 {i}", i, 2)
    assert len(st3.nodes) <= MemoryStream.MAX_NODES and st3.count("thought") == 1

    assert default_importance("完成订单 结算 20 TKN") == 6.0
    assert default_importance("看到 bob", "event") <= 3.0
    assert parse_hhmm("09:30") == 570 and parse_hhmm("9:5") is None
    assert parse_json_list("```json\n[{\"a\":1}]\n```") == [{"a": 1}]
    assert parse_json_list("prefix [{\"a\":1,},] suffix") == [{"a": 1}]
    assert parse_json_list('[{"a":1},{"b":"截断') == [{"a": 1}]
    print("PASS memory_stream")


def wait_until(fn, timeout=3.0, eng=None):
    """等待条件成立；传入 eng 时会持续 step() 让主循环 drain 后台结果。"""
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if eng is not None:
            eng.step(0.02)
        if fn():
            return True
        time.sleep(0.01)
    return fn()


def check_llm_brain():
    eng = Engine(ROOT, port=8799)
    fake = FakeLlm()
    eng.llm = fake
    eng.brain.llm = fake
    eng.brain.use_llm = True
    eng.brain.enabled = True

    # 1) 计划：先跑一段时间让各 agent 提交并应用 LLM 计划
    for _ in range(120):
        eng.step(0.1)
        time.sleep(0.005)
    assert wait_until(lambda: sum(1 for a in eng.agents if a.brain.plan_source == "llm") >= 15, 3.0), \
        f"LLM 计划应用数不足: {sum(1 for a in eng.agents if a.brain.plan_source == 'llm')}"
    alice = eng.by_id["alice"]
    assert fake.calls["plan"] >= 15
    assert any("今日计划" in e["text"] for e in eng.events), "缺少计划事件"

    # 2) 计划驱动行动
    alice.state = "idle"
    alice.idle_timer = 0
    alice.path = []
    alice.plan_cooldown_until = -1e9
    alice.decide(eng)
    assert alice.intent in ("kb", "rest", "tour", "study", "wander"), f"计划未驱动: {alice.intent}/{alice.state}"
    assert alice.state in ("walking", "reading", "working", "resting") or alice.intent, \
        f"计划行动未开始: {alice.state}/{alice.intent}"

    # 3) 反思：累计重要性触发 → 后台 LLM → thought 节点写入
    alice.remember(eng, "在图书馆查阅《Open Worlddive 世界协议》", importance=4.0)
    alice.remember(eng, "完成悬赏 整理本周市场数据口径，结算 20 TKN", importance=6.0)
    alice.state = "idle"
    alice.idle_timer = 0
    alice.plan_cooldown_until = eng.now + 999
    alice.last_reflect_at = -1e9
    alice.brain.importance_acc = 999
    before = alice.brain.stream.count("thought")
    alice.decide(eng)
    ok = wait_until(lambda: alice.brain.stream.count("thought") > before, 3.0, eng)
    assert ok, "LLM 反思未落库"
    assert fake.calls["reflect"] >= 1
    th = alice.brain.stream.recent(1, kinds=("thought",))[0]
    assert th.depth >= 1 and th.evidence, f"thought 缺少深度/证据: {th.as_dict()}"
    assert "奔波" in alice.reflection or "合作" in alice.reflection, alice.reflection

    # 4) 对话：两个居民相遇 → 后台 LLM → chat 记忆
    bob = eng.by_id["bob"]
    alice.district = bob.district = "hq_town"
    alice.x, alice.y = 22.5, 13.5
    bob.x, bob.y = 23.5, 13.5
    alice.state = bob.state = "idle"
    alice.chat_cooldown = bob.chat_cooldown = 0
    chats_before = alice.brain.stream.count("chat")
    alice.chat(eng, bob)
    ok = wait_until(lambda: alice.brain.stream.count("chat") > chats_before, 3.0, eng)
    assert ok, "LLM 对话未落库"
    assert fake.calls["chat"] >= 1 and alice.brain.last_dialogue
    assert bob.brain.stream.count("chat") >= 1
    assert alice.bubble and bob.bubble

    # 5) LLM 失败回退：反思走规则摘要、对话走规则气泡
    fake.fail = True
    carol = eng.by_id["tangke"]
    carol.remember(eng, "在技能工坊租用「数据清洗流水线」", importance=4.0)
    carol.remember(eng, "完成订单 写一版生产巡检脚本，结算 18 TKN", importance=6.0)
    carol.state = "idle"
    carol.idle_timer = 0
    carol.plan_cooldown_until = eng.now + 999
    carol.last_reflect_at = -1e9
    carol.brain.importance_acc = 999
    cb = carol.brain.stream.count("thought")
    carol.decide(eng)
    ok = wait_until(lambda: carol.brain.stream.count("thought") > cb, 3.0, eng)
    assert ok and "最近的重点" in carol.reflection, f"反思回退异常: {carol.reflection}"
    alice.state = bob.state = "idle"
    alice.chat_cooldown = bob.chat_cooldown = 0
    alice.brain.chat_pending.clear()
    bob.brain.chat_pending.clear()
    alice.chat(eng, bob)
    ok = wait_until(lambda: not alice.brain.chat_pending and not bob.brain.chat_pending, 3.0, eng)
    assert ok, "对话失败未清理 pending"
    assert alice.state == "social"
    fake.fail = False

    # 6) 系统状态里带 brain 信息
    st = eng.state_json()
    assert st["brain"]["calls"] >= 1 and "plan" in st["agents"][0] and "brain" in st["agents"][0]
    print("PASS llm_brain")


def check_rule_brain():
    os.environ["A2A_BRAIN_LLM"] = "0"
    eng = Engine(ROOT, port=8798)
    try:
        assert not eng.brain.llm_ready(), "A2A_BRAIN_LLM=0 仍启用 LLM"
        alice = eng.by_id["alice"]
        alice.brain.ensure_plan(eng)
        assert alice.brain.plan_source == "template" and len(alice.brain.plan) >= 5
        alice.state = "idle"
        alice.idle_timer = 0
        alice.path = []
        alice.plan_cooldown_until = -1e9
        alice.decide(eng)
        assert alice.intent in ("kb", "rest", "tour", "study", "wander"), f"模板计划未驱动: {alice.intent}"
        for _ in range(80):
            eng.step(0.1)
        assert alice.brain.stream.count() > 0, "完成行动后未写入记忆流"
        # 模板计划反思回退
        alice.remember(eng, "在图书馆查阅资料", importance=4.0)
        alice.remember(eng, "完成悬赏 整理本周市场数据口径", importance=6.0)
        alice.plan_cooldown_until = eng.now + 999
        alice.state = "idle"
        alice.idle_timer = 0
        alice.last_reflect_at = -1e9
        alice.brain.importance_acc = 999
        alice.decide(eng)
        assert alice.brain.stream.count("thought") >= 1 and "最近的重点" in alice.reflection
        # 关闭大脑：保留旧规则反思
        os.environ["A2A_BRAIN"] = "0"
        eng2 = Engine(ROOT, port=8797)
        assert not eng2.brain.enabled
        bob = eng2.by_id["bob"]
        bob.memory.append("[09:00] 在工厂干活")
        bob.maybe_reflect(eng2)
        assert bob.reflection.startswith("最近的工作片段"), bob.reflection
        bob.chat(eng2, eng2.by_id["alice"])
        assert bob.state == "social"
        print("PASS rule_brain")
    finally:
        os.environ.pop("A2A_BRAIN", None)
        os.environ.pop("A2A_BRAIN_LLM", None)


if __name__ == "__main__":
    check_memory()
    check_llm_brain()
    check_rule_brain()
    print("ALL PASS")
