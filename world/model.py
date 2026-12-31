"""Open Worlddive · 地图模型与寻路。

瓦片语义（与前端约定一致）:
  0 GRASS 草地  1 PATH 石路  2 PLAZA 广场  3 WATER 水面  4 TREE 树
  5 BUILDING 建筑  6 FLOWER 花  7 GATE 传送台  8 FENCE 栅栏
"""
from __future__ import annotations

import heapq

GRASS, PATH, PLAZA, WATER, TREE, BUILDING, FLOWER, GATE, FENCE = range(9)
WALKABLE_CODES = {GRASS, PATH, PLAZA, GATE, FLOWER}
BLOCKED_CODES = {WATER, TREE, BUILDING, FENCE}


class District:
    def __init__(self, did: str, name: str, org: str, accent: str, width: int, height: int,
                 company: dict | None = None):
        self.id = did
        self.name = name
        self.org = org
        self.accent = accent
        self.width = width
        self.height = height
        self.company = company or {}
        self.tiles = [[GRASS for _ in range(width)] for _ in range(height)]
        self.buildings: list[dict] = []
        self.props: list[dict] = []
        self._blocked: set[tuple[int, int]] = set()

    # ---- 地形 ----
    def rect(self, x0: int, y0: int, w: int, h: int, code: int) -> None:
        for y in range(y0, y0 + h):
            for x in range(x0, x0 + w):
                if 0 <= x < self.width and 0 <= y < self.height:
                    self.tiles[y][x] = code
                    if code in BLOCKED_CODES:
                        self._blocked.add((x, y))
                    else:
                        self._blocked.discard((x, y))

    def add_building(self, bid: str, name: str, sub: str, kind: str,
                     x0: int, y0: int, w: int, h: int, door: tuple[int, int],
                     color: str, icon: str, **extra) -> dict:
        self.rect(x0, y0, w, h, BUILDING)
        dx, dy = door
        if 0 <= dx < self.width and 0 <= dy < self.height:
            self.tiles[dy][dx] = PATH
            self._blocked.discard((dx, dy))
        b = {
            "id": bid, "name": name, "sub": sub, "kind": kind,
            "x": x0, "y": y0, "w": w, "h": h,
            "door": [dx, dy], "color": color, "icon": icon,
        }
        b.update(extra)
        self.buildings.append(b)
        return b

    def building(self, bid: str) -> dict | None:
        for b in self.buildings:
            if b["id"] == bid:
                return b
        return None

    def portal_to(self, district_id: str) -> dict | None:
        for b in self.buildings:
            if b.get("kind") == "portal" and b.get("to", {}).get("district") == district_id:
                return b
        return None

    # ---- 查询 ----
    def walkable(self, x: float, y: float) -> bool:
        xi, yi = int(x), int(y)
        return (0 <= xi < self.width and 0 <= yi < self.height
                and (xi, yi) not in self._blocked)

    def zone_at(self, x: float, y: float) -> str:
        ix, iy = int(x), int(y)
        for b in self.buildings:
            if b["kind"] == "portal":
                continue
            if b["x"] - 1 <= ix <= b["x"] + b["w"] and b["y"] - 1 <= iy <= b["y"] + b["h"]:
                return b["name"]
        if 0 <= iy < self.height and 0 <= ix < self.width and self.tiles[iy][ix] == PLAZA:
            return "中央广场"
        return "街道"

    # ---- 寻路 (A*) ----
    def astar(self, start: tuple[int, int], goal: tuple[int, int],
              blocked_extra: set[tuple[int, int]] | None = None) -> list[tuple[int, int]]:
        sx, sy = start
        gx, gy = goal
        if not self.walkable(gx + 0.5, gy + 0.5):
            gx, gy = self._nearest_walkable(gx, gy)
            if gx is None:
                return []
        if (sx, sy) == (gx, gy):
            return []
        extra = blocked_extra or set()
        heap: list[tuple[int, int, int, int]] = [(abs(sx - gx) + abs(sy - gy), 0, sx, sy)]
        counter = 1
        came: dict[tuple[int, int], tuple[int, int] | None] = {(sx, sy): None}
        gscore = {(sx, sy): 0}
        while heap:
            _, _, x, y = heapq.heappop(heap)
            if (x, y) == (gx, gy):
                path: list[tuple[int, int]] = []
                node: tuple[int, int] | None = (x, y)
                while node is not None and node != (sx, sy):
                    path.append(node)
                    node = came[node]
                return list(reversed(path))
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if (nx, ny) in extra or not self.walkable(nx + 0.5, ny + 0.5):
                    continue
                ng = gscore[(x, y)] + 1
                if ng < gscore.get((nx, ny), 1 << 30):
                    gscore[(nx, ny)] = ng
                    came[(nx, ny)] = (x, y)
                    heapq.heappush(heap, (ng + abs(nx - gx) + abs(ny - gy), counter, nx, ny))
                    counter += 1
        return []

    def _nearest_walkable(self, x: int, y: int) -> tuple[int | None, int | None]:
        for r in range(1, 7):
            for dy in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    if max(abs(dx), abs(dy)) != r:
                        continue
                    if self.walkable(x + dx + 0.5, y + dy + 0.5):
                        return x + dx, y + dy
        return None, None

    def random_point(self, rng, around: tuple[float, float] | None = None,
                     radius: int = 12) -> tuple[int, int]:
        for _ in range(80):
            if around is not None:
                x = int(around[0]) + rng.randint(-radius, radius)
                y = int(around[1]) + rng.randint(-radius, radius)
            else:
                x = rng.randint(1, self.width - 2)
                y = rng.randint(1, self.height - 2)
            if self.walkable(x + 0.5, y + 0.5) and self.tiles[y][x] != GATE:
                return x, y
        return self.width // 2, self.height // 2

    def to_json(self) -> dict:
        return {
            "id": self.id, "name": self.name, "org": self.org, "accent": self.accent,
            "w": self.width, "h": self.height,
            "company": self.company,
            "tiles": self.tiles,
            "buildings": self.buildings,
            "props": self.props,
        }

    def to_live(self) -> dict:
        return {
            "id": self.id, "name": self.name, "org": self.org, "accent": self.accent,
            "w": self.width, "h": self.height, "company": self.company,
        }
