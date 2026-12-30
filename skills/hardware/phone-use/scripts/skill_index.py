#!/usr/bin/env python3
"""phone-use 子 skill 索引：扫描 subskills/*/SKILL.md frontmatter，生成索引并检索。

用法：
  python3 scripts/skill_index.py build          # 重建 references/subskills.index.json + SKILL.md 索引块
  python3 scripts/skill_index.py check          # 索引是否最新（不写文件；过期 exit 1）
  python3 scripts/skill_index.py search "微信 发图" [--top 3]
  python3 scripts/skill_index.py show wechat-chat
  python3 scripts/skill_index.py index

所有命令输出 JSON（一行），方便 localfiles MCP 的 phone_skill 工具调用。
仅标准库；frontmatter 是唯一事实源。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
SUBSKILLS = SKILL_ROOT / "subskills"
SKILL_MD = SKILL_ROOT / "SKILL.md"
INDEX_JSON = SKILL_ROOT / "references" / "subskills.index.json"
BEGIN = "<!-- BEGIN SUB-SKILL INDEX -->"
END = "<!-- END SUB-SKILL INDEX -->"
FENCE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.S)


def _parse_list(raw: str) -> list[str]:
    raw = (raw or "").strip()
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    return [x.strip().strip("\"'") for x in raw.split(",") if x.strip()]


def parse_frontmatter(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    m = FENCE.match(text)
    if not m:
        return {}
    meta: dict = {}
    for line in m.group(1).splitlines():
        s = line.strip()
        if not s or s.startswith("#") or ":" not in s:
            continue
        key, value = s.split(":", 1)
        meta[key.strip()] = value.strip().strip("\"'")
    return meta


def collect() -> list[dict]:
    items: list[dict] = []
    if not SUBSKILLS.is_dir():
        return items
    for d in sorted(SUBSKILLS.iterdir()):
        if not d.is_dir():
            continue
        md = d / "SKILL.md"
        if not md.is_file():
            continue
        meta = parse_frontmatter(md)
        items.append({
            "name": meta.get("name") or d.name,
            "dir": d.name,
            "path": str(md.relative_to(SKILL_ROOT)),
            "description": meta.get("description", ""),
            "apps": _parse_list(meta.get("apps", "")),
            "aliases": _parse_list(meta.get("aliases", "")),
            "triggers": _parse_list(meta.get("triggers", "")),
            "intent": _parse_list(meta.get("intent", "")),
            "risk": meta.get("risk", ""),
            "knowledge_in": meta.get("knowledge_in", ""),
            "knowledge_out": meta.get("knowledge_out", ""),
        })
    items.sort(key=lambda x: x["name"].lower())
    return items


def _render_index(items: list[dict]) -> str:
    lines = ["| 子 skill | 适用 | 用途 |", "|---|---|---|"]
    for it in items:
        apps = ", ".join(it["apps"]) or "—"
        desc = re.sub(r"\s+", " ", it["description"]).replace("|", "\\|")
        if len(desc) > 110:
            desc = desc[:109] + "…"
        lines.append(f"| `{it['name']}` | {apps} | {desc} |")
    lines.append("")
    lines.append("> 加载方式：`mcp__localfiles__phone_skill({\"action\":\"search\",\"query\":\"...\"})` 或 "
                 "`{\"action\":\"show\",\"name\":\"<子skill>\"}`；CLI: `python3 scripts/skill_index.py search/show`。")
    return "\n".join(lines)


def _update_skill_md(block: str) -> bool:
    text = SKILL_MD.read_text(encoding="utf-8")
    if BEGIN not in text or END not in text:
        raise SystemExit(f"{SKILL_MD} 缺少索引标记 {BEGIN} / {END}")
    pattern = re.compile(re.escape(BEGIN) + r".*?" + re.escape(END), re.S)
    new = pattern.sub(lambda _: f"{BEGIN}\n{block}\n{END}", text, count=1)
    if new != text:
        SKILL_MD.write_text(new, encoding="utf-8")
        return True
    return False


def cmd_build(_args) -> int:
    items = collect()
    INDEX_JSON.parent.mkdir(parents=True, exist_ok=True)
    payload = {"ok": True, "count": len(items), "subskills": items}
    new_json = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    json_changed = (not INDEX_JSON.exists()) or INDEX_JSON.read_text(encoding="utf-8") != new_json
    if json_changed:
        INDEX_JSON.write_text(new_json, encoding="utf-8")
    md_changed = _update_skill_md(_render_index(items))
    print(json.dumps({"ok": True, "count": len(items), "json_changed": json_changed,
                      "skill_md_changed": md_changed}, ensure_ascii=False))
    return 0


def cmd_check(_args) -> int:
    items = collect()
    expected = json.dumps({"ok": True, "count": len(items), "subskills": items},
                          ensure_ascii=False, indent=2) + "\n"
    problems = []
    if not INDEX_JSON.exists():
        problems.append("references/subskills.index.json 不存在")
    elif INDEX_JSON.read_text(encoding="utf-8") != expected:
        problems.append("references/subskills.index.json 过期")
    text = SKILL_MD.read_text(encoding="utf-8")
    block = _render_index(items)
    m = re.search(re.escape(BEGIN) + r"(.*?)" + re.escape(END), text, re.S)
    if not m or m.group(1).strip() != block.strip():
        problems.append("SKILL.md 子 skill 索引表过期")
    print(json.dumps({"ok": not problems, "count": len(items), "problems": problems},
                     ensure_ascii=False))
    return 0 if not problems else 1


def _tokens(text: str) -> set[str]:
    return {t.lower() for t in re.findall(r"[A-Za-z0-9_]+|[一-鿿]+", text or "") if t}


def cmd_search(args) -> int:
    items = collect()
    q = (args.query or "").strip()
    ql = q.lower()
    q_tokens = _tokens(q)
    scored = []
    for it in items:
        score = 0.0
        name = it["name"].lower()
        if ql == name or ql in name:
            score += 10
        for field, w in (("apps", 5), ("aliases", 5), ("triggers", 4), ("intent", 2)):
            for val in it[field]:
                vl = val.lower()
                if vl and (vl in ql or (len(vl) > 1 and ql in vl)):
                    score += w
                elif _tokens(val) & q_tokens:
                    score += w * 0.6
        desc = it["description"].lower()
        if _tokens(desc) & q_tokens:
            score += 2 + len(_tokens(desc) & q_tokens) * 0.4
        if ql and ql in desc:
            score += 3
        if score > 0:
            scored.append((score, it))
    scored.sort(key=lambda x: (-x[0], x[1]["name"]))
    top = [dict(it, score=round(sc, 2)) for sc, it in scored[: max(1, args.top)]]
    if not top:
        top = [dict(it, score=0) for it in items[: max(1, args.top)]]
    print(json.dumps({"ok": True, "query": q, "count": len(top), "subskills": top},
                     ensure_ascii=False))
    return 0


def cmd_show(args) -> int:
    name = (args.name or "").strip()
    items = {it["name"]: it for it in collect()}
    it = items.get(name)
    if it is None:
        # 允许用目录名/模糊匹配
        hits = [v for k, v in items.items() if name.lower() in k.lower() or name.lower() in v["dir"].lower()]
        if len(hits) == 1:
            it = hits[0]
        else:
            print(json.dumps({"ok": False, "error": f"子 skill 不存在: {name}",
                              "available": list(items)}, ensure_ascii=False))
            return 1
    body = (SKILL_ROOT / it["path"]).read_text(encoding="utf-8")
    print(json.dumps({"ok": True, "name": it["name"], "path": it["path"],
                      "meta": it, "content": body}, ensure_ascii=False))
    return 0


def cmd_index(_args) -> int:
    items = collect()
    print(json.dumps({"ok": True, "count": len(items), "subskills": items}, ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="skill_index")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build").set_defaults(func=cmd_build)
    sub.add_parser("check").set_defaults(func=cmd_check)
    sub.add_parser("index").set_defaults(func=cmd_index)
    p = sub.add_parser("search")
    p.add_argument("query")
    p.add_argument("--top", type=int, default=3)
    p.set_defaults(func=cmd_search)
    p = sub.add_parser("show")
    p.add_argument("name")
    p.set_defaults(func=cmd_show)
    args = ap.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
