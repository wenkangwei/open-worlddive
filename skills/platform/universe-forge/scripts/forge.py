#!/usr/bin/env python3
"""universe-forge — generate and validate Open Worlddive entities.

Pure standard library. Top-level rules: <repo>/CONSTITUTION.md.

Commands:
  schema                         print a compact schema summary
  org --name ...                 generate a fictional organization
  character --name ...           generate an AI character (optionally bound to an org JSON)
  demo --out DIR                 generate org + character, validate the bundle, write JSON/MD
  validate FILE...               validate entity files (and bundle consistency when possible)
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import random
import re
import sys
from datetime import date
from html import escape
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
CONSTITUTION = REPO / "CONSTITUTION.md"

COMMON_REQUIRED = ["id", "type", "name", "attributes", "relations",
                   "invariants", "provenance", "story_hooks"]


def today() -> str:
    return date.today().isoformat()


def stable_id(prefix: str, text: str) -> str:
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]
    return f"{prefix}_{digest}"


def _atmosphere(rng: random.Random) -> dict[str, float]:
    return {
        "trust": round(rng.uniform(0.55, 0.9), 2),
        "tension": round(rng.uniform(0.1, 0.5), 2),
        "innovation": round(rng.uniform(0.4, 0.9), 2),
        "warmth": round(rng.uniform(0.5, 0.95), 2),
        "order": round(rng.uniform(0.5, 0.9), 2),
    }


def _studio_org(name: str, seed: int) -> dict:
    rng = random.Random(seed + 2)
    org_id = stable_id("org", f"{name}|studio|{seed}")
    return {
        "id": org_id, "type": "org", "name": name,
        "industry": "AI 内容运营", "size": "1 人 + AI agents",
        "attributes": {
            "founded": today(), "locations": ["线上"],
            "brand_tone": "真实、利他、打工人视角",
            "value_proposition": "用虚拟角色把打工日常与广东生活讲清楚",
            "revenue_model": ["创作激励", "充电", "商单", "带货"],
        },
        "hard_constraints": [
            "CONSTITUTION P0 全部适用", "AIGC 标注不打折",
            "所有营销/对外场景不自报 AI（被问才承认）",
            "不发布工作/私密/运营细节", "不刷量/不互赞群/不做评论区 swarm",
        ],
        "soft_constraints": ["周更节奏", "平台 KPI", "预算与时间上限"],
        "business_lines": [
            {
                "id": "bl_content", "name": "内容制作",
                "value": "打工日记 + 下班广东，两条内容线", "customers": ["B站/小红书/抖音观众"],
                "kpis": ["完播率", "三连率", "涨粉"],
                "sops": [{
                    "id": "sop_content_cycle", "name": "内容主循环", "trigger": "每周选题会",
                    "nodes": [
                        {"id": "n1", "skill": "trend_research", "role": "调研 agent", "acceptance": "选题有来源/可回查"},
                        {"id": "n2", "skill": "script_writing", "role": "霓霓/饲主", "acceptance": "15 秒钩子过审"},
                        {"id": "n3", "skill": "motion_showreel", "role": "制作 agent", "acceptance": "HTML/SVG 成片"},
                        {"id": "n4", "skill": "publish_review", "role": "饲主", "acceptance": "P0 内容边界/合规通过"},
                    ],
                    "fail_policy": "n2/n4 不过 → 退回重做，不发布", "evidence": "脚本/成片/审核记录",
                }, {
                    "id": "sop_guangdong_research", "name": "广东线调研 SOP", "trigger": "每周广东线选题",
                    "nodes": [
                        {"id": "n1", "skill": "research_question", "role": "调研 agent", "acceptance": "问题可回答且不涉隐私"},
                        {"id": "n2", "skill": "web_research", "role": "调研 agent", "acceptance": "≥3 个公开来源，含时间/出处"},
                        {"id": "n3", "skill": "source_check", "role": "饲主/审核", "acceptance": "来源可回查、无编造"},
                        {"id": "n4", "skill": "content_brief", "role": "霓霓/饲主", "acceptance": "不写亲历，只写「我查到的」"},
                    ],
                    "fail_policy": "来源不足/不可回查 → 换题",
                    "evidence": "调研包（问题/来源/摘录/时效）",
                }],
            },
            {
                "id": "bl_platform", "name": "平台运营",
                "value": "一稿多平台，按入口改形式", "customers": ["各平台账号"],
                "kpis": ["发布准时率", "平台互动", "首日流量"],
                "sops": [{
                    "id": "sop_publish", "name": "发布 SOP", "trigger": "成片过审后",
                    "nodes": [
                        {"id": "n1", "skill": "platform_publish", "role": "运营 agent", "acceptance": "尺寸/标签/时间正确"},
                        {"id": "n2", "skill": "metrics_review", "role": "数据 agent", "acceptance": "3h/1d/3d/7d 回流"},
                    ],
                    "fail_policy": "数据缺失 → 补录并标记", "evidence": "发布截图/数据截图",
                }],
            },
            {
                "id": "bl_monetize", "name": "商业化",
                "value": "激励/充电/商单/带货，不接违规单", "customers": ["平台/品牌"],
                "kpis": ["收入", "商单交付质量"],
                "sops": [{
                    "id": "sop_sponsor", "name": "商单 SOP", "trigger": "收到商单邀约",
                    "nodes": [
                        {"id": "n1", "skill": "sponsor_review", "role": "饲主", "acceptance": "合规/调性匹配"},
                        {"id": "n2", "skill": "delivery_review", "role": "霓霓/饲主", "acceptance": "按约交付且标注 AIGC"},
                    ],
                    "fail_policy": "不合规 → 拒绝", "evidence": "合同/交付记录",
                }],
            },
            {
                "id": "bl_community", "name": "社区与陪伴",
                "value": "评论/粉丝/投稿，真人口吻为主", "customers": ["粉丝"],
                "kpis": ["评论回复率", "粉丝留存"],
                "sops": [{
                    "id": "sop_comment", "name": "评论 SOP", "trigger": "新评论/私信",
                    "nodes": [
                        {"id": "n1", "skill": "comment_reply", "role": "霓霓/饲主", "acceptance": "被问身份如实回答，不刷互动"},
                    ],
                    "fail_policy": "敏感/违规 → 不回复并记录", "evidence": "回复截图",
                }],
            },
        ],
        "resources": {
            "tools": ["motion-showreel", "persona-engine", "phone-use", "agent-workspace"],
            "data": ["blogger-metrics", "evidence/traces"],
            "knowledge": ["persona.md", "blogger-sop.md", "CONSTITUTION.md"],
        },
        "rules": [
            {"id": "r_p0", "trigger": "任何对外发布", "effect": "过 CONSTITUTION P0 与内容边界",
             "scope": "全组织", "priority": 1},
            {"id": "r_real", "trigger": "引用数据/经历", "effect": "必须有出处，不编造",
             "scope": "全组织", "priority": 1},
            {"id": "r_time", "trigger": "排期冲突", "effect": "先保质量，再谈频率",
             "scope": "内容线", "priority": 2},
        ],
        "atmosphere": _atmosphere(rng),
        "relations": [
            {"type": "owned_by", "target": "owner_demo", "external": True},
            {"type": "operates_on", "target": "platform_demo", "external": True},
            {"type": "serves", "target": "audience_demo", "external": True},
        ],
        "invariants": [
            "所有数据可回查", "所有营销/对外场景不自报 AI（被问才承认）",
            "不发布工作/私密/运营细节", "不刷量/不互赞群/不做评论区 swarm",
        ],
        "story_hooks": [
            "首期选题被否决：太像工程日志",
            "平台限流，霓霓想躺平但饲主坚持复盘",
            "评论区有人问「你是 AI 吗」",
        ],
        "provenance": {
            "source": "real-internal", "evidence": "user-authorized internal ops org; no personal data",
            "constitution": "CONSTITUTION.md", "generated": today(),
        },
    }


def generate_org(name: str = "广府小食光（虚构）", industry: str = "餐饮/食品电商",
                 size: str = "80人", seed: int = 42, template: str = "food") -> dict:
    if template == "studio":
        return _studio_org(name, seed)
    rng = random.Random(seed)
    org_id = stable_id("org", f"{name}|{seed}")
    business_lines = [
        {
            "id": "bl_store_ops", "name": "门店运营",
            "value": "把街坊生意做稳，复购优先", "customers": ["周边居民", "上班族"],
            "kpis": ["复购率", "翻台率", "客诉率"],
            "sops": [{
                "id": "sop_store_open", "name": "每日开店 SOP", "trigger": "每日 08:30",
                "nodes": [
                    {"id": "n1", "skill": "store_inventory", "role": "店长", "acceptance": "盘点差异 < 1%"},
                    {"id": "n2", "skill": "shift_planning", "role": "值班经理", "acceptance": "排班合规且覆盖高峰"},
                    {"id": "n3", "skill": "display_check", "role": "陈列员", "acceptance": "陈列/价签/卫生检查通过"},
                ],
                "fail_policy": "盘点差异 > 1% → 暂停营业并复核", "evidence": "每节点留照片/记录",
            }],
        },
        {
            "id": "bl_ecom", "name": "预制菜电商",
            "value": "把门店招牌菜做成可复热的家庭装", "customers": ["线上家庭用户"],
            "kpis": ["转化率", "复购率", "退货率"],
            "sops": [{
                "id": "sop_new_sku", "name": "新品上架 SOP", "trigger": "季度上新前 14 天",
                "nodes": [
                    {"id": "n1", "skill": "product_research", "role": "产品经理", "acceptance": "卖点/成本/竞品 3 项齐"},
                    {"id": "n2", "skill": "cost_model", "role": "财务", "acceptance": "毛利 ≥ 目标值"},
                    {"id": "n3", "skill": "content_design", "role": "内容运营", "acceptance": "详情页合规且可回查"},
                ],
                "fail_policy": "毛利不达标 → 退回选品", "evidence": "选品表/成本表/详情页截图",
            }],
        },
        {
            "id": "bl_content", "name": "内容营销",
            "value": "用短视频把门店新品讲清楚", "customers": ["门店顾客", "线上粉丝"],
            "kpis": ["完播率", "到店核销", "涨粉"],
            "sops": [{
                "id": "sop_new_product_content", "name": "新品内容 SOP", "trigger": "新品上市前 7 天",
                "nodes": [
                    {"id": "n1", "skill": "product_research", "role": "内容运营", "acceptance": "卖点 3 条且可回查"},
                    {"id": "n2", "skill": "script_writing", "role": "内容运营", "acceptance": "15 秒钩子过审"},
                    {"id": "n3", "skill": "shoot_edit", "role": "摄影/剪辑", "acceptance": "成片 60 秒内"},
                    {"id": "n4", "skill": "publish_review", "role": "店长", "acceptance": "品牌/合规通过"},
                ],
                "fail_policy": "n2 不过 → 重写；n4 不过 → 不得发布",
                "evidence": "脚本/成片/审核记录",
            }],
        },
    ]
    return {
        "id": org_id,
        "type": "org",
        "name": name,
        "industry": industry,
        "size": size,
        "attributes": {
            "founded": str(2019),
            "locations": ["广州", "佛山"],
            "brand_tone": "街坊、实在、烟火气",
            "value_proposition": "把广府家常味做成可复热的日常",
            "revenue_model": ["门店", "预制菜电商", "内容营销"],
        },
        "hard_constraints": [
            "食品安全零容忍", "不虚假宣传", "预算上限", "员工排班合规", "用户数据不外泄",
        ],
        "soft_constraints": ["周更内容", "门店 KPI", "季度上新"],
        "business_lines": business_lines,
        "resources": {
            "tools": ["POS", "拍摄设备", "知识库"],
            "data": ["销售数据", "试吃反馈"],
            "knowledge": ["菜单", "供应链 SOP"],
        },
        "rules": [
            {"id": "r_food", "trigger": "任何菜单/对外内容发布前", "effect": "必须审核且信息可回查",
             "scope": "全公司", "priority": 1},
            {"id": "r_budget", "trigger": "单笔支出超过预算", "effect": "需财务审批",
             "scope": "业务线", "priority": 2},
            {"id": "r_privacy", "trigger": "涉及用户数据", "effect": "脱敏且不得外泄",
             "scope": "全公司", "priority": 1},
        ],
        "atmosphere": _atmosphere(rng),
        "relations": [
            {"type": "supplies", "target": "farm_demo", "external": True},
            {"type": "serves", "target": "customer_demo", "external": True},
            {"type": "competes", "target": "org_competitor_demo", "external": True},
        ],
        "invariants": [
            "所有对外信息可回查", "不发布未审核内容", "不泄露用户数据", "不伪造营业数据",
        ],
        "story_hooks": [
            "新品试吃翻车，店长和内容组互相甩锅",
            "总部要求日更，门店排班撑不住",
            "老顾客投诉预制菜口味和堂食不一致",
        ],
        "provenance": {
            "source": "fictional",
            "evidence": "generated by universe-forge demo",
            "constitution": "CONSTITUTION.md",
            "generated": today(),
        },
    }


def generate_character(name: str = "霓霓Niji", role: str = "内容运营见习生",
                       org: dict | None = None, seed: int = 42) -> dict:
    rng = random.Random(seed + 1)
    org = org or {"id": "org_demo", "name": "虚构公司（未绑定）"}
    char_id = stable_id("char", f"{name}|{role}|{org.get('id')}|{seed}")
    return {
        "id": char_id,
        "type": "character",
        "name": name,
        "role": role,
        "org": org.get("id"),
        "org_name": org.get("name"),
        "attributes": {
            "level": "见习",
            "tenure": "3 个月",
            "work_style": "先看数据再动手，讨厌形式主义",
        },
        "perspective": "打工人视角：先吐槽再解决；相信数据但讨厌形式主义",
        "values": ["真实", "利他", "不装", "不甩锅"],
        "personality": {
            "openness": 0.8, "conscientiousness": 0.7, "extraversion": 0.6,
            "agreeableness": 0.7, "neuroticism": 0.3,
        },
        "goals": {
            "short": "做出第一条不翻车的视频",
            "long": "成为能独立负责一条内容线的见习生",
        },
        "abilities": {"research": 4, "script": 4, "edit": 3, "data": 3},
        "knowledge": {
            "domain": ["广东饮食", "AI 工具", "内容制作"],
            "blind_spots": ["财务", "供应链", "法务"],
        },
        "permissions": {
            "allowed": ["查公开资料", "写草稿", "剪辑", "整理数据"],
            "forbidden": ["对外代表公司", "改定价", "发布未审内容", "处理用户隐私"],
            "needs_approval": ["对外合作", "预算", "公开发布"],
        },
        "relations": [
            {"type": "employed_by", "target": org.get("id"), "external": False},
            {"type": "reports_to", "target": "char_manager_demo", "external": True},
            {"type": "mentored_by", "target": "char_owner_demo", "external": True},
        ],
        "autonomy": {
            "obedience": 0.5,
            "initiative": 0.8,
            "voice": 0.8,
            "risk_tolerance": 0.4,
        },
        "constraints": {
            "hard": ["法律/安全/隐私/真实不可违反", "不发布未审核内容", "不编造亲历/成长"],
            "soft": ["日更 KPI", "品牌口径", "周报节奏"],
        },
        "conflict_policy": [
            "硬约束不可违反：拒绝或升级",
            "软约束先提案/协商，说明代价",
            "越权前升级给上级",
            "记录异议（dissent log），不阳奉阴违",
        ],
        "state": {"mood": "元气", "energy": round(rng.uniform(0.6, 1.0), 2),
                  "stress": round(rng.uniform(0.1, 0.5), 2)},
        "memory_seeds": ["第一次试吃翻车", "店长教我看排班", "第一次被要求日更"],
        "voice": {
            "tone": "元气 + 吐槽 + 坦诚",
            "catchphrases": ["欸嘿♪", "让我翻翻小本本…", "今日份成长 +1！"],
            "taboos": ["不装深沉", "不卖惨", "不自报 AI（被问才承认）"],
        },
        "appearance": {
            "style": "赛璐璐",
            "features": ["奶白长发", "彩虹渐变发尾", "琥珀眼像素高光",
                         "电路纹发卡", "见习生工牌 No.001"],
        },
        "invariants": [
            "不编造亲历/成长",
            "所有营销/对外场景不自报 AI（被问才承认）",
            "不发布工作/私密/运营细节",
            "硬约束不可违反",
        ],
        "story_hooks": [
            "被要求日更，但判断质量会崩",
            "发现公司的规则和用户利益冲突",
            "第一次独立负责一条内容线",
        ],
        "provenance": {
            "source": "fictional",
            "evidence": "generated by universe-forge",
            "constitution": "CONSTITUTION.md",
            "generated": today(),
        },
    }


def generate_item(name: str = "霓霓的小本本", category: str = "knowledge",
                  org: dict | None = None, seed: int = 42) -> dict:
    org = org or {"id": "org_demo", "name": "虚构组织"}
    item_id = stable_id("item", f"{name}|{category}|{org.get('id')}|{seed}")
    effects = {
        "tool": [{"target": "task", "effect": "提高执行效率，但需要权限"}],
        "knowledge": [{"target": "character", "effect": "可查询的事实/经验，需标注出处"}],
        "decor": [{"target": "atmosphere", "effect": "提升温度/秩序"}],
        "phone": [{"target": "character", "effect": "提供通信/记录能力，受隐私约束"}],
    }.get(category, [{"target": "character", "effect": "待定义"}])
    return {
        "id": item_id, "type": "item", "name": name, "category": category,
        "owner": org.get("id"), "location": "工位/知识库",
        "attributes": {
            "rarity": "常见", "condition": "良好",
            "description": "角色日常使用的知识/工具载体，内容可回查",
        },
        "effects": effects,
        "permissions": {"allowed": ["查看", "记录"], "forbidden": ["外泄", "篡改出处"]},
        "relations": [{"type": "owned_by", "target": org.get("id"), "external": False}],
        "invariants": ["内容带出处", "不存隐私/凭据", "效果可回查"],
        "story_hooks": ["本子里记着一条不能公开的吐槽", "工具突然失效"],
        "provenance": {
            "source": "fictional", "evidence": "generated by universe-forge",
            "constitution": "CONSTITUTION.md", "generated": today(),
        },
    }


def generate_event(name: str = "周会：日更还是质量", org: dict | None = None,
                   seed: int = 42) -> dict:
    org = org or {"id": "org_demo", "name": "虚构组织"}
    event_id = stable_id("event", f"{name}|{org.get('id')}|{seed}")
    return {
        "id": event_id, "type": "event", "name": name,
        "attributes": {"kind": "meeting", "duration": "30min", "severity": "medium"},
        "trigger": "周会/排期冲突",
        "participants": [org.get("id")],
        "preconditions": ["公司要求提高更新频率", "角色判断质量会下滑"],
        "steps": [
            "角色提出 3+1 方案（3 条轻内容 + 1 条深度）",
            "上级要求先按日更执行",
            "角色执行最低合规方案并记录异议",
        ],
        "effects": ["更新频率提高", "质量风险上升", "信任/紧张变化"],
        "stakes": "内容质量 vs KPI",
        "atmosphere_effects": {"trust": -0.05, "tension": 0.1, "innovation": 0.05},
        "outcomes": ["短期 KPI 达标", "角色异议进入 dissent log"],
        "relations": [
            {"type": "occurs_in", "target": org.get("id"), "external": False},
        ],
        "invariants": ["不违反硬约束", "不编造结果", "异议必须留痕"],
        "story_hooks": ["角色在会议上第一次公开反对", "执行后数据打脸"],
        "provenance": {
            "source": "fictional", "evidence": "generated by universe-forge",
            "constitution": "CONSTITUTION.md", "generated": today(),
        },
    }


def generate_story(org: dict, character: dict, event: dict | None = None,
                   line: str = "work", topic: str = "",
                   sources: list[dict] | None = None, seed: int = 42) -> dict:
    sources = sources or []
    if line == "work":
        title = topic or "周会：日更还是质量"
        acts = [
            {"act": 1, "beat": "钩子：打工人共鸣", "duration_s": 15,
             "narration": f"{character.get('name')}今天又被拉进周会。老板说要日更，她心里只有一句：质量不要了？",
             "visual": "角色卡 + 工位 + 弹幕梗"},
            {"act": 2, "beat": "冲突：硬约束 vs 软约束", "duration_s": 60,
             "narration": "食品安全/合规是硬约束，不能碰；日更是软约束，可以谈。她的方案：3 条轻内容 + 1 条深度，先试两周。",
             "visual": "规则卡（硬/软）+ 数据卡 + 会议桌"},
            {"act": 3, "beat": "解决/复盘", "duration_s": 30,
             "narration": "老板先按日更执行。她照做，但把异议写进小本本；两周后数据出来，再复盘。",
             "visual": "小本本 + 异议记录 + 下期钩子"},
        ]
        logline = "一个见习生用「硬约束/软约束」拆解日更冲突，先执行、再复盘。"
    elif line == "guangdong":
        title = topic or "广州早茶为什么是一盅两件？"
        source_lines = "；".join(f"{s.get('title')}（{s.get('url')}）" for s in sources) or "[[来源待补]]"
        acts = [
            {"act": 1, "beat": "钩子：反常识", "duration_s": 15,
             "narration": "早茶为什么是一盅两件？不是仪式感，是茶楼翻台和社交节奏的产物。",
             "visual": "一盅两件插画 + 问号"},
            {"act": 2, "beat": "我查到的三种说法", "duration_s": 50,
             "narration": f"我把公开资料翻了一遍，常见解释有三种：茶楼翻台效率、点心分享习惯、早茶社交节奏。来源：{source_lines}",
             "visual": "三张来源卡 + 时间线"},
            {"act": 3, "beat": "路线/互动", "duration_s": 25,
             "narration": "下次去广州，按这份清单点；你家乡的早茶规矩是什么？评论区聊聊。",
             "visual": "清单卡 + 互动问题"},
        ]
        logline = "用公开资料解释广东饮食的一个小问题，不写亲历，只写「我查到的」。"
    else:
        raise ValueError("line must be work or guangdong")
    return {
        "id": stable_id("story", f"{org.get('id')}|{character.get('id')}|{line}|{title}|{seed}"),
        "type": "story", "name": title,
        "attributes": {"line": line, "duration_s": sum(a["duration_s"] for a in acts),
                       "target": "B站/小红书/抖音"},
        "title": title, "logline": logline, "line": line, "topic": title,
        "acts": acts, "sources": sources,
        "checklist": [
            "所有营销/对外场景不自报 AI（被问才承认）",
            "不发布工作/私密/运营细节",
            "调研线不写亲历：只能说「我查到的/我整理的」",
            "来源可回查（≥3 个公开来源）",
            "AIGC 平台声明照做",
        ],
        "relations": [
            {"type": "set_in", "target": org.get("id"), "external": False},
            {"type": "features", "target": character.get("id"), "external": False},
        ] + ([{"type": "based_on", "target": event.get("id"), "external": False}] if event else []),
        "invariants": ["不编造亲历/成长", "硬约束不可违反", "来源可回查"],
        "story_hooks": ["两周后数据打脸/验证", "评论区有人问「你是 AI 吗」"],
        "provenance": {
            "source": "generated", "evidence": "universe-forge story template",
            "constitution": "CONSTITUTION.md", "generated": today(),
        },
    }


def apply_atmosphere(org: dict, event: dict | None = None) -> dict:
    before = dict(org.get("atmosphere", {}))
    after = dict(before)
    reasons = []
    if event:
        for key, delta in (event.get("atmosphere_effects") or {}).items():
            base = float(after.get(key, 0.5))
            after[key] = round(min(1.0, max(0.0, base + float(delta))), 2)
            reasons.append(f"{event.get('name')}: {key} {delta:+.2f}")
    return {"before": before, "after": after, "reasons": reasons}


def validate_entity(data: dict) -> list[str]:
    errors: list[str] = []
    for key in COMMON_REQUIRED:
        if key not in data:
            errors.append(f"missing {key}")
    provenance = data.get("provenance") or {}
    if not provenance.get("source"):
        errors.append("provenance.source required")
    if not provenance.get("evidence"):
        errors.append("provenance.evidence required")
    if not data.get("invariants"):
        errors.append("invariants must be non-empty")
    if not isinstance(data.get("relations"), list):
        errors.append("relations must be a list")

    kind = data.get("type")
    if kind == "org":
        for key in ("hard_constraints", "soft_constraints", "business_lines", "atmosphere", "rules"):
            if not data.get(key):
                errors.append(f"org missing {key}")
        for line in data.get("business_lines") or []:
            for key in ("id", "name", "value", "customers", "kpis", "sops"):
                if key not in line:
                    errors.append(f"business_line {line.get('id', '?')} missing {key}")
            for sop in line.get("sops") or []:
                for key in ("id", "name", "trigger", "nodes", "fail_policy", "evidence"):
                    if key not in sop:
                        errors.append(f"sop {sop.get('id', '?')} missing {key}")
                for node in sop.get("nodes") or []:
                    for key in ("id", "skill", "role", "acceptance"):
                        if key not in node:
                            errors.append(f"sop {sop.get('id', '?')} node missing {key}")
        atmosphere = data.get("atmosphere") or {}
        for key in ("trust", "tension", "innovation", "warmth", "order"):
            if key not in atmosphere:
                errors.append(f"atmosphere missing {key}")
    elif kind == "character":
        for key in ("perspective", "values", "personality", "goals", "abilities", "knowledge",
                    "permissions", "autonomy", "constraints", "conflict_policy",
                    "state", "voice", "appearance", "org"):
            if key not in data:
                errors.append(f"character missing {key}")
        autonomy = data.get("autonomy") or {}
        for key in ("obedience", "initiative", "voice", "risk_tolerance"):
            if key not in autonomy:
                errors.append(f"autonomy missing {key}")
        obedience = autonomy.get("obedience")
        if isinstance(obedience, (int, float)) and obedience >= 1.0:
            errors.append("autonomy.obedience must be < 1.0 (characters cannot fully obey)")
        permissions = data.get("permissions") or {}
        if not permissions.get("allowed"):
            errors.append("permissions.allowed must be non-empty")
        if not permissions.get("forbidden"):
            errors.append("permissions.forbidden must be non-empty")
        constraints = data.get("constraints") or {}
        if not constraints.get("hard"):
            errors.append("constraints.hard must be non-empty")
        if not data.get("conflict_policy"):
            errors.append("conflict_policy must be non-empty")
    elif kind == "item":
        for key in ("category", "owner", "location", "effects", "permissions"):
            if key not in data:
                errors.append(f"item missing {key}")
        permissions = data.get("permissions") or {}
        if not permissions.get("allowed") or not permissions.get("forbidden"):
            errors.append("item permissions allowed/forbidden required")
    elif kind == "event":
        for key in ("trigger", "participants", "preconditions", "steps", "effects",
                    "stakes", "atmosphere_effects", "outcomes"):
            if key not in data:
                errors.append(f"event missing {key}")
        if not data.get("steps"):
            errors.append("event steps must be non-empty")
        if not data.get("atmosphere_effects"):
            errors.append("event atmosphere_effects must be non-empty")
    elif kind == "story":
        for key in ("line", "topic", "logline", "acts", "checklist", "sources"):
            if key not in data:
                errors.append(f"story missing {key}")
        acts = data.get("acts") or []
        if len(acts) < 3:
            errors.append("story needs at least 3 acts")
        for act in acts:
            for key in ("act", "beat", "narration", "visual", "duration_s"):
                if key not in act:
                    errors.append(f"story act missing {key}")
        if data.get("line") == "guangdong":
            text = " ".join(str(a.get("narration", "")) for a in acts)
            if "我去了" in text or "我吃了" in text:
                errors.append("guangdong story must not claim personal experience")
            if not data.get("sources"):
                errors.append("guangdong story needs sources")
    else:
        errors.append("type must be org|character|item|event|story")
    return errors


def validate_bundle(entities: list[dict]) -> list[str]:
    errors: list[str] = []
    ids = {e.get("id") for e in entities}
    if len(ids) != len(entities):
        errors.append("duplicate entity ids")
    for entity in entities:
        errors.extend(f"{entity.get('id', '?')}: {e}" for e in validate_entity(entity))
        for relation in entity.get("relations") or []:
            target = relation.get("target")
            if not relation.get("external") and target not in ids:
                errors.append(f"{entity.get('id', '?')}: dangling relation -> {target}")
    characters = [e for e in entities if e.get("type") == "character"]
    orgs = [e for e in entities if e.get("type") == "org"]
    for char in characters:
        if char.get("org") and char["org"] not in {o.get("id") for o in orgs}:
            errors.append(f"{char.get('id')}: org {char['org']} not in bundle")
    return errors


def org_md(org: dict) -> str:
    lines = [f"# {org['name']}", ""]
    lines.append(f"- 行业：{org.get('industry')}｜规模：{org.get('size')}｜id：`{org['id']}`")
    lines.append(f"- 硬约束：{', '.join(org.get('hard_constraints', []))}")
    lines.append(f"- 软约束：{', '.join(org.get('soft_constraints', []))}")
    lines.append("")
    for line in org.get("business_lines", []):
        lines.append(f"## 业务线：{line['name']}（{line['id']}）")
        lines.append(f"- 价值：{line['value']}")
        lines.append(f"- KPI：{', '.join(line.get('kpis', []))}")
        for sop in line.get("sops", []):
            lines.append(f"### SOP：{sop['name']}（{sop['id']}）")
            lines.append(f"- 触发：{sop['trigger']}")
            for node in sop.get("nodes", []):
                lines.append(f"  - {node['id']} → skill `{node['skill']}` / {node['role']} / 验收：{node['acceptance']}")
            lines.append(f"- 失败策略：{sop['fail_policy']}")
        lines.append("")
    lines.append("## 氛围")
    lines.append(json.dumps(org.get("atmosphere", {}), ensure_ascii=False))
    lines.append("")
    lines.append("## 故事钩子")
    lines += [f"- {hook}" for hook in org.get("story_hooks", [])]
    return "\n".join(lines) + "\n"


def character_md(char: dict) -> str:
    lines = [f"# {char['name']} · {char['role']}", ""]
    lines.append(f"- 所属：{char.get('org_name')}（`{char.get('org')}`）")
    lines.append(f"- 视角：{char['perspective']}")
    lines.append(f"- 价值观：{', '.join(char.get('values', []))}")
    lines.append(f"- 自主性：{json.dumps(char.get('autonomy', {}), ensure_ascii=False)}")
    lines.append(f"- 权限（允许）：{', '.join(char.get('permissions', {}).get('allowed', []))}")
    lines.append(f"- 权限（禁止）：{', '.join(char.get('permissions', {}).get('forbidden', []))}")
    lines.append("")
    lines.append("## 冲突策略")
    lines += [f"- {item}" for item in char.get("conflict_policy", [])]
    lines.append("")
    lines.append("## 故事钩子")
    lines += [f"- {hook}" for hook in char.get("story_hooks", [])]
    return "\n".join(lines) + "\n"


def item_md(item: dict) -> str:
    lines = [f"# {item['name']}（{item.get('category')}）", ""]
    lines.append(f"- 归属：`{item.get('owner')}`｜位置：{item.get('location')}")
    lines.append(f"- 属性：{json.dumps(item.get('attributes', {}), ensure_ascii=False)}")
    lines.append(f"- 效果：{json.dumps(item.get('effects', []), ensure_ascii=False)}")
    lines.append(f"- 权限：{json.dumps(item.get('permissions', {}), ensure_ascii=False)}")
    lines.append("")
    lines.append("## 故事钩子")
    lines += [f"- {hook}" for hook in item.get("story_hooks", [])]
    return "\n".join(lines) + "\n"


def event_md(event: dict) -> str:
    lines = [f"# {event['name']}", ""]
    lines.append(f"- 触发：{event.get('trigger')}")
    lines.append(f"- 参与：{', '.join(map(str, event.get('participants', [])))}")
    lines.append(f"- 赌注：{event.get('stakes')}")
    lines.append("")
    lines.append("## 步骤")
    lines += [f"- {step}" for step in event.get("steps", [])]
    lines.append("")
    lines.append("## 氛围影响")
    lines.append(json.dumps(event.get("atmosphere_effects", {}), ensure_ascii=False))
    lines.append("")
    lines.append("## 结果 / 钩子")
    lines += [f"- {x}" for x in event.get("outcomes", [])]
    lines += [f"- {x}" for x in event.get("story_hooks", [])]
    return "\n".join(lines) + "\n"


def story_md(story: dict) -> str:
    lines = [f"# {story['title']}", ""]
    lines.append(f"- 线：{story.get('line')}｜总时长：{story.get('attributes', {}).get('duration_s')}s")
    lines.append(f"- Logline：{story.get('logline')}")
    lines.append("")
    lines.append("## 3 幕")
    for act in story.get("acts", []):
        lines.append(f"### 第 {act['act']} 幕 · {act['beat']}（{act['duration_s']}s）")
        lines.append(f"- 口播：{act['narration']}")
        lines.append(f"- 画面：{act['visual']}")
        lines.append("")
    lines.append("## 来源")
    lines += [f"- {s.get('title')}：{s.get('url')}" for s in story.get("sources", [])] or ["- 无（工作线可不附来源）"]
    lines.append("")
    lines.append("## 发布前 checklist")
    lines += [f"- [ ] {item}" for item in story.get("checklist", [])]
    return "\n".join(lines) + "\n"


def write_entity(entity: dict, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = entity["id"]
    json_path = out_dir / f"{stem}.json"
    md_path = out_dir / f"{stem}.md"
    json_path.write_text(json.dumps(entity, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    kind = entity.get("type")
    md = {"org": org_md, "character": character_md, "item": item_md,
          "event": event_md, "story": story_md}.get(kind, org_md)(entity)
    md_path.write_text(md, encoding="utf-8")
    return [json_path, md_path]


# ---------------------------------------------------------------- assets

def _svg_open(width: int, height: int, bg: str) -> list[str]:
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}">',
            f'<rect width="100%" height="100%" fill="{bg}"/>']


def _text(x: float, y: float, value: str, size: int = 20, fill: str = "#111",
          weight: str = "normal") -> str:
    return (f'<text x="{x}" y="{y}" '
            f'font-family="Noto Sans CJK SC, Noto Sans SC, Source Han Sans SC, Microsoft YaHei, PingFang SC, sans-serif" '
            f'font-size="{size}" fill="{fill}" font-weight="{weight}">{escape(str(value))}</text>')


def character_card_svg(char: dict, portrait: str = "") -> str:
    w, h = 760, 1040
    parts = _svg_open(w, h, "#f6efe4")
    parts.append(f'<rect x="24" y="24" width="{w-48}" height="{h-48}" fill="none" stroke="#1f2a44" stroke-width="4"/>')
    parts.append(_text(48, 80, char.get("name", ""), 34, "#1f2a44", "bold"))
    parts.append(_text(48, 118, f'{char.get("role", "")} · {char.get("org_name", "")}', 20, "#444"))
    if portrait and Path(portrait).exists():
        data = base64.b64encode(Path(portrait).read_bytes()).decode()
        parts.append(f'<image x="48" y="150" width="664" height="420" preserveAspectRatio="xMidYMid slice" '
                     f'href="data:image/png;base64,{data}"/>')
    else:
        parts.append('<rect x="48" y="150" width="664" height="420" fill="#e4d9c8" stroke="#1f2a44" stroke-width="3"/>')
        parts.append(_text(300, 380, "PORTRAIT", 28, "#8a7a63", "bold"))
    y = 620
    parts.append(_text(48, y, "视角", 18, "#8a3b2e", "bold"))
    parts.append(_text(48, y + 28, char.get("perspective", ""), 18, "#222"))
    y += 80
    parts.append(_text(48, y, "价值观", 18, "#8a3b2e", "bold"))
    parts.append(_text(140, y, " / ".join(char.get("values", [])), 18, "#222"))
    y += 56
    parts.append(_text(48, y, "自主性", 18, "#8a3b2e", "bold"))
    autonomy = char.get("autonomy", {})
    bx = 140
    for key in ("obedience", "initiative", "voice", "risk_tolerance"):
        value = autonomy.get(key, 0)
        parts.append(_text(bx, y, f"{key}={value}", 15, "#222"))
        bx += 150
    y += 48
    parts.append(_text(48, y, "权限", 18, "#8a3b2e", "bold"))
    parts.append(_text(140, y, "允许: " + ", ".join(char.get("permissions", {}).get("allowed", [])), 15, "#222"))
    parts.append(_text(140, y + 26, "禁止: " + ", ".join(char.get("permissions", {}).get("forbidden", [])), 15, "#8a3b2e"))
    y += 76
    parts.append(_text(48, y, "冲突策略", 18, "#8a3b2e", "bold"))
    for i, item in enumerate(char.get("conflict_policy", [])):
        parts.append(_text(48, y + 26 + i * 24, f"- {item}", 15, "#222"))
    parts.append('</svg>')
    return "\n".join(parts)


def org_chart_svg(org: dict) -> str:
    lines = org.get("business_lines", [])
    w = 1240
    h = 260 + max((len(line.get("sops", [])) for line in lines), default=1) * 140
    parts = _svg_open(w, h, "#f6efe4")
    parts.append(_text(40, 64, org.get("name", ""), 30, "#1f2a44", "bold"))
    parts.append(_text(40, 96, f'{org.get("industry", "")} · {org.get("size", "")}', 18, "#444"))
    parts.append(f'<rect x="40" y="130" width="{w-80}" height="54" fill="#1f2a44"/>')
    parts.append(_text(60, 165, "ORG", 20, "#f6efe4", "bold"))
    col_w = (w - 80 - 30 * (len(lines) - 1)) / max(len(lines), 1)
    for i, line in enumerate(lines):
        x = 40 + i * (col_w + 30)
        parts.append(f'<rect x="{x}" y="210" width="{col_w}" height="46" fill="#8a3b2e"/>')
        parts.append(_text(x + 12, 240, line.get("name", ""), 18, "#fff", "bold"))
        for j, sop in enumerate(line.get("sops", [])):
            y = 276 + j * 140
            parts.append(f'<rect x="{x}" y="{y}" width="{col_w}" height="120" fill="#fffaf1" stroke="#1f2a44" stroke-width="2"/>')
            parts.append(_text(x + 12, y + 26, sop.get("name", ""), 16, "#1f2a44", "bold"))
            lines_txt = [f'{n.get("skill")} / {n.get("role")}' for n in sop.get("nodes", [])]
            for k, item in enumerate(lines_txt[:4]):
                parts.append(_text(x + 12, y + 50 + k * 18, f"- {item}", 12, "#333"))
    parts.append('</svg>')
    return "\n".join(parts)


def company_map_svg(org: dict, style: str = "pixel") -> str:
    lines = org.get("business_lines", [])
    w, h = 1024, 640
    palette = ["#c76b4a", "#3f6b8a", "#8a7a3b", "#6b4a8a", "#3b8a6b"]
    parts = _svg_open(w, h, "#1f2a44")
    parts.append(_text(32, 48, f'{org.get("name", "")} · MAP', 24, "#f6efe4", "bold"))
    cols = 2
    cell_w, cell_h = 460, 220
    for i, line in enumerate(lines[:6]):
        x = 32 + (i % cols) * (cell_w + 20)
        y = 80 + (i // cols) * (cell_h + 20)
        color = palette[i % len(palette)]
        parts.append(f'<rect x="{x}" y="{y}" width="{cell_w}" height="{cell_h}" fill="{color}" stroke="#f6efe4" stroke-width="3"/>')
        if style == "pixel":
            for gx in range(0, cell_w, 16):
                for gy in range(0, cell_h, 16):
                    if (gx // 16 + gy // 16 + i) % 7 == 0:
                        parts.append(f'<rect x="{x+gx}" y="{y+gy}" width="16" height="16" fill="#ffffff" opacity="0.06"/>')
        parts.append(_text(x + 16, y + 36, line.get("name", ""), 20, "#fff", "bold"))
        parts.append(_text(x + 16, y + 62, f'SOPs: {len(line.get("sops", []))} · KPI: {", ".join(line.get("kpis", [])[:2])}', 13, "#fff"))
        for j, sop in enumerate(line.get("sops", [])):
            parts.append(_text(x + 16, y + 92 + j * 22, f'- {sop.get("name", "")}', 14, "#fff"))
    parts.append('</svg>')
    return "\n".join(parts)


def image_prompts(entity: dict, style: str = "cel") -> dict:
    if entity.get("type") == "character":
        features = "，".join(entity.get("appearance", {}).get("features", []))
        prompt = (f"赛璐璐风格角色立绘，{entity.get('name')}，{entity.get('role')}，{features}；"
                  "简洁背景，正面半身，干净线条，不要文字/水印。")
        return {"kind": "character", "style": style, "prompt": prompt,
                "negative": "写实照片, 3D渲染, 过度光影, 文字, 水印, 真实品牌"}
    lines = [line.get("name", "") for line in entity.get("business_lines", [])]
    prompt = (f"像素风公司场景布局，{entity.get('name')}，包含房间/区域：{', '.join(lines)}；"
              "俯视/等距视角，16-bit 像素风，有限色板，不要文字/水印。")
    return {"kind": "org", "style": style, "prompt": prompt,
            "negative": "写实照片, 3D渲染, 文字, 水印, 真实公司logo"}


def cmd_item(args) -> int:
    org = {"id": "org_demo", "name": "虚构组织"}
    if args.org_json:
        org = json.loads(Path(args.org_json).read_text(encoding="utf-8"))
    item = generate_item(args.name, args.category, org, args.seed)
    errors = validate_entity(item)
    if errors:
        print(json.dumps({"errors": errors}, ensure_ascii=False), file=sys.stderr)
        return 1
    if args.out:
        print("\n".join(str(p) for p in write_entity(item, Path(args.out))))
    else:
        print(json.dumps(item, ensure_ascii=False, indent=2))
    return 0


def cmd_event(args) -> int:
    org = {"id": "org_demo", "name": "虚构组织"}
    if args.org_json:
        org = json.loads(Path(args.org_json).read_text(encoding="utf-8"))
    event = generate_event(args.name, org, args.seed)
    errors = validate_entity(event)
    if errors:
        print(json.dumps({"errors": errors}, ensure_ascii=False), file=sys.stderr)
        return 1
    if args.out:
        print("\n".join(str(p) for p in write_entity(event, Path(args.out))))
    else:
        print(json.dumps(event, ensure_ascii=False, indent=2))
    return 0


def cmd_story(args) -> int:
    org = json.loads(Path(args.org).read_text(encoding="utf-8"))
    char = json.loads(Path(args.character).read_text(encoding="utf-8"))
    event = json.loads(Path(args.event).read_text(encoding="utf-8")) if args.event else None
    sources = json.loads(Path(args.sources).read_text(encoding="utf-8")) if args.sources else []
    story = generate_story(org, char, event, args.line, args.topic, sources, args.seed)
    errors = validate_bundle([org, char] + ([event] if event else []) + [story])
    if errors:
        print(json.dumps({"errors": errors}, ensure_ascii=False), file=sys.stderr)
        return 1
    if args.out:
        print("\n".join(str(p) for p in write_entity(story, Path(args.out))))
    else:
        print(json.dumps(story, ensure_ascii=False, indent=2))
    return 0


def cmd_atmosphere(args) -> int:
    org = json.loads(Path(args.org).read_text(encoding="utf-8"))
    event = json.loads(Path(args.event).read_text(encoding="utf-8")) if args.event else None
    errors = validate_entity(org)
    if event:
        errors += validate_entity(event)
    if errors:
        print(json.dumps({"errors": errors}, ensure_ascii=False), file=sys.stderr)
        return 1
    result = apply_atmosphere(org, event)
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(args.out)
    else:
        print(text, end="")
    return 0


def cmd_assets(args) -> int:
    data = json.loads(Path(args.entity).read_text(encoding="utf-8"))
    errors = validate_entity(data)
    if errors:
        print(json.dumps({"errors": errors}, ensure_ascii=False), file=sys.stderr)
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    style = args.style or ("cel" if data.get("type") == "character" else "pixel")
    paths = []
    if data.get("type") == "character":
        svg = character_card_svg(data, args.portrait)
        (out / "card.svg").write_text(svg, encoding="utf-8")
        paths.append(out / "card.svg")
    else:
        (out / "chart.svg").write_text(org_chart_svg(data), encoding="utf-8")
        (out / "map.svg").write_text(company_map_svg(data, style), encoding="utf-8")
        paths += [out / "chart.svg", out / "map.svg"]
    prompt_path = out / "prompts.json"
    prompt_path.write_text(json.dumps(image_prompts(data, style), ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    paths.append(prompt_path)
    print("\n".join(str(p) for p in paths))
    return 0


def cmd_schema(args) -> int:
    schema = {
        "required": COMMON_REQUIRED,
        "org": ["industry", "size", "hard_constraints", "soft_constraints",
                "business_lines", "resources", "rules", "atmosphere", "relations",
                "invariants", "story_hooks", "provenance"],
        "character": ["role", "org", "perspective", "values", "personality", "goals",
                      "abilities", "knowledge", "permissions", "relations", "autonomy",
                      "constraints", "conflict_policy", "state", "voice", "appearance",
                      "invariants", "story_hooks", "provenance"],
        "item": ["category", "owner", "location", "attributes", "effects", "permissions",
                 "relations", "invariants", "story_hooks", "provenance"],
        "event": ["trigger", "participants", "preconditions", "steps", "effects", "stakes",
                  "atmosphere_effects", "outcomes", "relations", "invariants",
                  "story_hooks", "provenance"],
        "story": ["line", "topic", "logline", "acts (>=3: beat/narration/visual/duration_s)",
                  "sources", "checklist", "relations", "invariants", "provenance"],
        "rules": "autonomy.obedience < 1.0; hard constraints > soft constraints; provenance required",
    }
    print(json.dumps(schema, ensure_ascii=False, indent=2))
    return 0


def cmd_org(args) -> int:
    org = generate_org(args.name, args.industry, args.size, args.seed,
                       getattr(args, "template", "food"))
    errors = validate_entity(org)
    if errors:
        print(json.dumps({"errors": errors}, ensure_ascii=False), file=sys.stderr)
        return 1
    if args.out:
        print("\n".join(str(p) for p in write_entity(org, Path(args.out))))
    else:
        print(json.dumps(org, ensure_ascii=False, indent=2))
    return 0


def cmd_character(args) -> int:
    org = {"id": "org_demo", "name": "虚构公司（未绑定）"}
    if args.org_json:
        org = json.loads(Path(args.org_json).read_text(encoding="utf-8"))
    char = generate_character(args.name, args.role, org, args.seed)
    errors = validate_entity(char)
    if errors:
        print(json.dumps({"errors": errors}, ensure_ascii=False), file=sys.stderr)
        return 1
    if args.out:
        print("\n".join(str(p) for p in write_entity(char, Path(args.out))))
    else:
        print(json.dumps(char, ensure_ascii=False, indent=2))
    return 0


def cmd_demo(args) -> int:
    seed = args.seed
    org = generate_org(seed=seed)
    char = generate_character(org=org, seed=seed)
    errors = validate_bundle([org, char])
    if errors:
        print(json.dumps({"errors": errors}, ensure_ascii=False), file=sys.stderr)
        return 1
    out = Path(args.out)
    paths = write_entity(org, out) + write_entity(char, out)
    summary = out / "summary.md"
    summary.write_text(org_md(org) + "\n---\n\n" + character_md(char), encoding="utf-8")
    paths.append(summary)
    print("\n".join(str(p) for p in paths))
    return 0


def cmd_validate(args) -> int:
    entities = []
    for name in args.files:
        try:
            entities.append(json.loads(Path(name).read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"{name}: {exc}", file=sys.stderr)
            return 1
    errors = validate_bundle(entities)
    if errors:
        print("\n".join(f"- {e}" for e in errors), file=sys.stderr)
        return 1
    print(f"OK: {len(entities)} entities")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p_schema = sub.add_parser("schema")
    p_schema.set_defaults(func=cmd_schema)

    p_org = sub.add_parser("org")
    p_org.add_argument("--name", default="广府小食光（虚构）")
    p_org.add_argument("--industry", default="餐饮/食品电商")
    p_org.add_argument("--size", default="80人")
    p_org.add_argument("--seed", type=int, default=42)
    p_org.add_argument("--template", choices=["food", "studio"], default="food")
    p_org.add_argument("--out", default="")
    p_org.set_defaults(func=cmd_org)

    p_char = sub.add_parser("character")
    p_char.add_argument("--name", default="霓霓Niji")
    p_char.add_argument("--role", default="内容运营见习生")
    p_char.add_argument("--org-json", default="")
    p_char.add_argument("--seed", type=int, default=42)
    p_char.add_argument("--out", default="")
    p_char.set_defaults(func=cmd_character)

    p_demo = sub.add_parser("demo")
    p_demo.add_argument("--out", required=True)
    p_demo.add_argument("--seed", type=int, default=42)
    p_demo.set_defaults(func=cmd_demo)

    p_story = sub.add_parser("story")
    p_story.add_argument("--org", required=True)
    p_story.add_argument("--character", required=True)
    p_story.add_argument("--event", default="")
    p_story.add_argument("--line", choices=["work", "guangdong"], default="work")
    p_story.add_argument("--topic", default="")
    p_story.add_argument("--sources", default="")
    p_story.add_argument("--seed", type=int, default=42)
    p_story.add_argument("--out", default="")
    p_story.set_defaults(func=cmd_story)

    p_item = sub.add_parser("item")
    p_item.add_argument("--name", default="霓霓的小本本")
    p_item.add_argument("--category", choices=["tool", "phone", "decor", "knowledge"],
                        default="knowledge")
    p_item.add_argument("--org-json", default="")
    p_item.add_argument("--seed", type=int, default=42)
    p_item.add_argument("--out", default="")
    p_item.set_defaults(func=cmd_item)

    p_event = sub.add_parser("event")
    p_event.add_argument("--name", default="周会：日更还是质量")
    p_event.add_argument("--org-json", default="")
    p_event.add_argument("--seed", type=int, default=42)
    p_event.add_argument("--out", default="")
    p_event.set_defaults(func=cmd_event)

    p_atm = sub.add_parser("atmosphere")
    p_atm.add_argument("--org", required=True)
    p_atm.add_argument("--event", default="")
    p_atm.add_argument("--out", default="")
    p_atm.set_defaults(func=cmd_atmosphere)

    p_assets = sub.add_parser("assets")
    p_assets.add_argument("--entity", required=True)
    p_assets.add_argument("--out", required=True)
    p_assets.add_argument("--style", choices=["cel", "pixel"], default="")
    p_assets.add_argument("--portrait", default="")
    p_assets.set_defaults(func=cmd_assets)

    p_val = sub.add_parser("validate")
    p_val.add_argument("files", nargs="+")
    p_val.set_defaults(func=cmd_validate)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
