"""AI Universe · 四镇布局。

星际之外总部镇: 图书馆 / 编排塔 / 工厂 / 技能工坊 / 中央银行 / 通讯塔 / 任务悬赏榜 / 两个传送门
星际城镇（星际跃动集团）: 跃动战略塔 / 跃动工厂 / 跃动学堂 / 跃动交易所 / 传送门
AllyCorp 友商镇: 合作资料馆 / 合作车间 / 友商交易所 / 两个传送门
BetaLabs 研究所: 联合实验室 / 观测台 / 传送门

每个镇对应一家公司/组织；COMPANY_LINKS 表示企业合作通路（前端“企业合作路网”）。
"""
from __future__ import annotations

import random

from .model import (District, GRASS, PATH, PLAZA, WATER, TREE, FLOWER, FENCE, GATE)

LAMPS = "#ffe6a3"

COMPANY = {
    "hq_town": {
        "company": "星际之外",
        "role": "总部",
        "business": "AI 智能体组织 · 远程协作网络",
        "address": "上海 · 张江科学城",
        "website": "https://example.com/xingji-zhiwai",
        "town": "星际之外总部镇",
        "intro": "把人、agent 与任务编排接成一张远程协作网络。",
    },
    "star_town": {
        "company": "星际跃动集团",
        "role": "集团总部",
        "business": "城市级智能体调度 · 跃动网络",
        "address": "北京 · 望京",
        "website": "https://example.com/xingjiyuedong",
        "town": "星际城镇",
        "intro": "集团总部所在，负责跨组织调度与跃动产线。",
    },
    "ally_town": {
        "company": "AllyCorp",
        "role": "合作企业",
        "business": "联合生产 · 供应链协作",
        "address": "深圳 · 南山智园",
        "website": "https://example.com/allycorp",
        "town": "AllyCorp 友商镇",
        "intro": "承接联合产能，与总部共享交付通路。",
    },
    "beta_town": {
        "company": "BetaLabs",
        "role": "合作企业",
        "business": "数据观测 · 联合研究",
        "address": "杭州 · 云栖小镇",
        "website": "https://example.com/betalabs",
        "town": "BetaLabs 研究所",
        "intro": "提供观测数据与实验能力，和友商镇打通数据合作。",
    },
}

# 企业合作通路：a ↔ b
COMPANY_LINKS = [
    {"a": "hq_town", "b": "ally_town", "label": "联合交付通路"},
    {"a": "ally_town", "b": "beta_town", "label": "数据合作通路"},
    {"a": "hq_town", "b": "star_town", "label": "跃动合作通路"},
]


def _border(d: District) -> None:
    for x in range(d.width):
        d.rect(x, 0, 1, 1, FENCE)
        d.rect(x, d.height - 1, 1, 1, FENCE)
    for y in range(d.height):
        d.rect(0, y, 1, 1, FENCE)
        d.rect(d.width - 1, y, 1, 1, FENCE)


def _scatter_flowers(d: District, rng: random.Random, count: int) -> None:
    for _ in range(count * 3):
        if count <= 0:
            break
        x, y = rng.randint(1, d.width - 2), rng.randint(1, d.height - 2)
        if d.tiles[y][x] == GRASS:
            d.tiles[y][x] = FLOWER
            count -= 1


def _tree(d: District, x: int, y: int) -> None:
    if d.walkable(x + 0.5, y + 0.5):
        d.rect(x, y, 1, 1, TREE)


def build_hq() -> District:
    d = District("hq_town", "星际之外总部镇", "星际之外", "#4fd1c5", 46, 26,
                 company=COMPANY["hq_town"])
    _border(d)
    # 主路
    d.rect(1, 13, 44, 2, PATH)
    d.rect(22, 1, 2, 24, PATH)
    # 中央广场 + 喷泉
    d.rect(17, 9, 11, 9, PLAZA)
    d.rect(21, 12, 2, 2, WATER)

    d.add_building("library", "图书馆", "知识库 · Knowledge", "library",
                   3, 3, 8, 6, (6, 9), "#4f7cff", "📚")
    d.add_building("tower", "编排塔", "组织 · Orchestration", "tower",
                   13, 2, 6, 7, (15, 9), "#b98cff", "🏢")
    d.add_building("factory", "工厂", "执行 · Factory", "factory",
                   26, 2, 9, 7, (30, 9), "#ff9a62", "🏭")
    d.add_building("workshop", "技能工坊", "Skill Forge", "workshop",
                   37, 2, 7, 7, (40, 9), "#f6c453", "🛠️")
    d.add_building("comms", "通讯塔", "飞书网关 · Feishu", "comms",
                   3, 17, 7, 6, (6, 16), "#5bd6ff", "📡")
    d.add_building("bank", "中央银行", "Token Bank", "bank",
                   13, 18, 8, 6, (16, 17), "#ffd166", "🏦")
    d.rect(28, 17, 8, 5, WATER)  # 池塘
    d.add_building("portal_ally", "传送门", "→ AllyCorp 友商镇", "portal",
                   39, 16, 4, 4, (40, 20), "#78f7d1", "🌀",
                   to={"district": "ally_town", "landing": [4, 16], "label": "AllyCorp 友商镇"})
    d.add_building("portal_star", "传送门", "→ 星际城镇", "portal",
                   33, 9, 4, 3, (35, 12), "#ff6b9d", "🌀",
                   to={"district": "star_town", "landing": [3, 16], "label": "星际城镇"})
    d.add_building("bounty", "任务悬赏榜", "Bounty Board · 广播悬赏", "bounty",
                   37, 9, 5, 3, (40, 12), "#ffcf5b", "📜")

    for x in range(6, 44, 8):
        d.props.append({"kind": "lamp", "x": x, "y": 12})
        d.props.append({"kind": "lamp", "x": x, "y": 15})
    for y in range(4, 22, 8):
        d.props.append({"kind": "lamp", "x": 21, "y": y})
        d.props.append({"kind": "lamp", "x": 24, "y": y})
    d.props += [
        {"kind": "bench", "x": 19, "y": 10, "dir": "h"},
        {"kind": "bench", "x": 25, "y": 10, "dir": "h"},
        {"kind": "bench", "x": 19, "y": 16, "dir": "h"},
        {"kind": "bench", "x": 25, "y": 16, "dir": "h"},
    ]
    for x, y in [(2, 2), (2, 6), (2, 11), (2, 24), (11, 2), (20, 1), (35, 1),
                 (44, 2), (44, 8), (44, 12), (44, 22), (44, 24), (35, 24),
                 (27, 24), (10, 24), (2, 23), (11, 24), (36, 23)]:
        _tree(d, x, y)
    rng = random.Random(7)
    for _ in range(8):
        _tree(d, rng.choice([27, 28, 29, 30, 31, 32, 33, 34, 36]), rng.choice([16, 22, 23]))
    _scatter_flowers(d, rng, 34)
    return d


def build_star() -> District:
    d = District("star_town", "星际城镇", "星际跃动", "#ff6b9d", 36, 24,
                 company=COMPANY["star_town"])
    _border(d)
    d.rect(1, 11, 34, 2, PATH)
    d.rect(20, 1, 2, 22, PATH)
    d.rect(16, 9, 9, 6, PLAZA)
    d.rect(19, 11, 2, 2, WATER)

    d.add_building("leap_tower", "跃动战略塔", "集团调度 · Dispatch", "tower",
                   4, 3, 7, 6, (7, 9), "#ff6b9d", "🏢")
    d.add_building("leap_shipyard", "跃动工厂", "跃动产线 · Line", "factory",
                   24, 3, 8, 6, (28, 9), "#ff9a62", "🏭")
    d.add_building("leap_academy", "跃动学堂", "共享知识库", "library",
                   6, 15, 7, 5, (9, 14), "#5b8cff", "🎓")
    d.add_building("leap_exchange", "跃动交易所", "Token Exchange", "bank",
                   24, 15, 7, 5, (27, 14), "#ffd166", "💱")
    d.add_building("portal_hq", "传送门", "→ 星际之外总部镇", "portal",
                   2, 13, 3, 3, (3, 16), "#4fd1c5", "🌀",
                   to={"district": "hq_town", "landing": [36, 14], "label": "星际之外总部镇"})
    d.add_building("portal_beta", "传送门", "→ BetaLabs 研究所", "portal",
                   32, 13, 3, 3, (33, 16), "#c08bff", "🌀",
                   to={"district": "beta_town", "landing": [3, 13], "label": "BetaLabs 研究所"})
    d.rect(13, 17, 4, 4, WATER)

    for x in range(4, 34, 8):
        d.props.append({"kind": "lamp", "x": x, "y": 10})
        d.props.append({"kind": "lamp", "x": x, "y": 13})
    d.props += [{"kind": "bench", "x": 17, "y": 6, "dir": "v"},
                {"kind": "bench", "x": 22, "y": 16, "dir": "v"}]
    rng = random.Random(31)
    for x, y in [(2, 2), (2, 5), (12, 2), (14, 1), (18, 2), (22, 1), (34, 2),
                 (34, 6), (34, 10), (34, 21), (29, 21), (22, 21), (17, 21), (7, 21)]:
        _tree(d, x, y)
    for _ in range(4):
        _tree(d, rng.choice([14, 18, 22, 27]), rng.choice([17, 20, 21]))
    _scatter_flowers(d, rng, 22)
    return d


def build_ally() -> District:
    d = District("ally_town", "AllyCorp 友商镇", "AllyCorp", "#ffb86b", 36, 24,
                 company=COMPANY["ally_town"])
    _border(d)
    d.rect(1, 11, 34, 2, PATH)
    d.rect(18, 1, 2, 22, PATH)

    d.add_building("archive", "合作资料馆", "共享知识库", "library",
                   4, 3, 7, 5, (7, 8), "#5b8cff", "📚")
    d.add_building("coop_factory", "合作车间", "联合生产", "factory",
                   25, 3, 7, 5, (28, 8), "#ff9a62", "🏭")
    d.add_building("partner_bank", "友商交易所", "Token Exchange", "bank",
                   25, 15, 7, 5, (28, 14), "#ffd166", "🏦")
    d.add_building("portal_hq", "传送门", "→ 星际之外总部镇", "portal",
                   2, 13, 3, 3, (3, 16), "#4fd1c5", "🌀",
                   to={"district": "hq_town", "landing": [40, 21], "label": "星际之外总部镇"})
    d.add_building("portal_beta", "传送门", "→ BetaLabs 研究所", "portal",
                   8, 16, 3, 3, (9, 19), "#c08bff", "🌀",
                   to={"district": "beta_town", "landing": [3, 13], "label": "BetaLabs 研究所"})
    d.rect(13, 17, 4, 4, WATER)

    for x in range(4, 34, 8):
        d.props.append({"kind": "lamp", "x": x, "y": 10})
        d.props.append({"kind": "lamp", "x": x, "y": 13})
    d.props += [{"kind": "bench", "x": 17, "y": 6, "dir": "v"},
                {"kind": "bench", "x": 20, "y": 17, "dir": "v"}]
    rng = random.Random(11)
    for x, y in [(2, 2), (2, 5), (2, 21), (7, 21), (12, 2), (16, 3), (22, 2),
                 (33, 2), (34, 6), (34, 10), (34, 21), (22, 21), (29, 21)]:
        _tree(d, x, y)
    for _ in range(5):
        _tree(d, rng.choice([12, 17, 21]), rng.choice([17, 20, 21]))
    _scatter_flowers(d, rng, 24)
    return d


def build_beta() -> District:
    d = District("beta_town", "BetaLabs 研究所", "BetaLabs", "#c08bff", 32, 22,
                 company=COMPANY["beta_town"])
    _border(d)
    d.rect(1, 10, 30, 2, PATH)
    d.rect(16, 1, 2, 20, PATH)

    d.add_building("lab", "联合实验室", "Research Lab", "factory",
                   5, 3, 8, 5, (9, 8), "#5bd6ff", "🧪")
    d.add_building("observatory", "观测台", "Data Observatory", "library",
                   21, 3, 8, 6, (25, 9), "#b98cff", "🔭")
    d.add_building("portal_home", "传送门", "→ AllyCorp 友商镇", "portal",
                   2, 9, 3, 3, (3, 12), "#78f7d1", "🌀",
                   to={"district": "ally_town", "landing": [9, 20], "label": "AllyCorp 友商镇"})
    d.rect(11, 16, 5, 3, WATER)

    for x in range(4, 30, 8):
        d.props.append({"kind": "lamp", "x": x, "y": 9})
        d.props.append({"kind": "lamp", "x": x, "y": 12})
    d.props += [{"kind": "bench", "x": 15, "y": 7, "dir": "v"},
                {"kind": "bench", "x": 19, "y": 15, "dir": "v"}]
    rng = random.Random(23)
    for x, y in [(2, 2), (2, 5), (13, 1), (20, 2), (30, 2), (30, 6), (30, 9),
                 (30, 20), (25, 20), (19, 20), (7, 20), (3, 20)]:
        _tree(d, x, y)
    _scatter_flowers(d, rng, 20)
    return d


def build_all() -> dict[str, District]:
    return {d.id: d for d in (build_hq(), build_star(), build_ally(), build_beta())}
