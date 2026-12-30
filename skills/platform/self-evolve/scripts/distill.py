#!/usr/bin/env python3
"""distill —— self-evolve 第二步：审草稿，蒸馏 gene 候选（只读，输出提案）。

把各技能未验证证据条目按 claim 归一化聚簇，产出三类东西：
  - success-pattern 候选：多次成功支持的经验（gene 候选）
  - guardrail-candidate：反复出现的 badcase（护栏 gene 候选，防附和——失败等权入档）
  - observation：单条记录（待人工判断，不合流）
同时报告红线违规（条目无 trace 挂钩 / trace 文件缺失）。

本脚本不写任何技能文件——提案经人工/agent 审阅后，交 evaluate（对比基线）
与 merge（retained-gain 门禁）。

用法：
    python3 distill.py [--workspace DIR] [--skill ID] [--min-support N]
                       [--min-confidence F] [--out FILE] [--format json|md]
退出码：0 正常；1 参数错误。
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402


def norm_key(claim: str) -> str:
    """claim 归一化：小写、去标点、压空白（中文保留）。"""
    s = re.sub(r"[^\w一-鿿]+", " ", str(claim).lower())
    return re.sub(r"\s+", " ", s).strip()


def load_drafts(ws: Path, skill_filter: str | None) -> tuple[list[dict], list[dict], int]:
    """返回 (草稿条目列表, 红线违规列表, 技能数)。"""
    dirs = common.resolve_skills(ws, skill_filter)
    drafts: list[dict] = []
    violations: list[dict] = []
    for d in dirs:
        sid = common.skill_id(d, ws / "skills")
        for e in common.load_entries(d):
            meta = e["meta"]
            if meta.get("verified"):
                continue
            trace = meta.get("trace")
            trace_ok = bool(trace) and (d / "evidence" / str(trace)).exists()
            item = {
                "skill": sid,
                "id": str(meta.get("id") or e["path"].stem),
                "claim": str(meta.get("claim") or "").strip(),
                "kind": str(meta.get("kind") or "observation"),
                "confidence": float(meta.get("confidence") or 0),
                "tags": [t for t in (meta.get("tags") or []) if isinstance(t, str)],
                "platform": meta.get("platform"),
                "figures": [f for f in (meta.get("figures") or []) if isinstance(f, str) and f],
                "expires": meta.get("expires"),
                "trace": trace,
            }
            if not trace_ok:
                violations.append({**item, "问题": "trace 缺失或文件不存在（条目必挂 trace）"})
            drafts.append(item)
    return drafts, violations, len(dirs)


def distill(drafts: list[dict], min_support: int, min_confidence: float):
    groups: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
    for e in drafts:
        if not e["claim"]:
            continue
        groups[(e["skill"], norm_key(e["claim"]))].append(e)

    candidates: list[dict] = []
    observations: list[dict] = []
    for (sid, _key), members in sorted(groups.items()):
        if len(members) < min_support:
            e = members[0]
            if e["confidence"] >= min_confidence:
                observations.append({k: e[k] for k in ("skill", "id", "kind", "claim", "confidence", "figures")})
            continue
        claims = collections.Counter(m["claim"] for m in members)
        top_claim = claims.most_common(1)[0][0]
        succ = [m for m in members if m["kind"] == "success"]
        bad = [m for m in members if m["kind"] == "badcase"]
        if succ and len(succ) >= len(bad) and len(succ) >= min_support:
            kind, then = "success-pattern", top_claim
        elif bad and len(bad) > len(succ):
            kind, then = "guardrail-candidate", f"避免：{top_claim}"
        else:
            continue
        platforms = sorted({str(m["platform"]) for m in members if m["platform"]})
        tags = sorted({t for m in members for t in m["tags"]})
        if platforms:
            cond = f"platform ∈ [{', '.join(platforms)}]"
        elif tags:
            cond = f"任务涉及「{tags[0]}」"
        else:
            cond = f"执行 {sid}"
        candidates.append({
            "skill": sid,
            "kind": kind,
            "if": cond,
            "then": then,
            "because": sorted(m["id"] for m in members),
            "samples": [c for c, _ in claims.most_common(5)],
            "support": len(members),
            "confidence": round(sum(m["confidence"] for m in members) / len(members), 2),
            "tags": tags,
            "figures": sorted({f for m in members for f in m["figures"]}),
        })
    candidates.sort(key=lambda c: (-c["support"], -c["confidence"], c["skill"]))
    observations.sort(key=lambda o: (-o["confidence"], o["skill"]))
    return candidates, observations


LLM_SYSTEM_PROMPT = (
    "你是技能进化蒸馏器。输入是若干 gene 候选（skill/kind/support/confidence/tags/样本 claim）。"
    "请把每条候选的 if（触发条件）和 then（做法/禁忌）改写成更清晰、可泛化、可执行的一句话；"
    "不得发明输入中没有的事实，不得改变 kind 的语义（guardrail-candidate 是护栏/禁忌）。"
    "必须去掉不可迁移的机器细节：绝对路径、用户名、临时目录、具体日期/本机端口；"
    "数字只能作为示例，不能写进条件。then 用祈使句、尽量 ≤60 字。"
    "只输出 JSON 数组，每项 {\"index\": 整数, \"if\": 字符串, \"then\": 字符串}，"
    "不要输出 markdown、解释或多余字段。"
)

_LLM_ENV = {
    "base": os.getenv("WB_LLM_BASE_URL", ""),
    "key": os.getenv("WB_LLM_API_KEY", ""),
    "model": os.getenv("WB_LLM_MODEL", "glm-5.1"),
}


def _chat(base: str, key: str, model: str, messages: list[dict], timeout: float) -> str:
    url = base.rstrip("/") + "/chat/completions"
    body = json.dumps({"model": model, "messages": messages, "temperature": 0.2},
                      ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + key,
    })
    # 本机 mock/回环地址必须绕过 http_proxy（否则被劫持成 502）；外部地址沿用环境代理
    host = urllib.parse.urlparse(url).hostname or ""
    if host in ("127.0.0.1", "localhost", "::1"):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    else:
        opener = urllib.request.build_opener()
    with opener.open(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    return str(data["choices"][0]["message"]["content"])


def _extract_json_array(text: str) -> list:
    cleaned = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text.strip())
    start, end = cleaned.find("["), cleaned.rfind("]")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("LLM 输出不是 JSON 数组")
    value = json.loads(cleaned[start:end + 1])
    if not isinstance(value, list):
        raise ValueError("LLM 输出不是 JSON 数组")
    return value


def refine_with_llm(candidates: list[dict], base: str, key: str, model: str,
                    timeout: float = 60) -> tuple[list[dict], dict]:
    """LLM 只重写 if/then；失败返回原候选并报告原因（不静默）。"""
    if not candidates:
        return candidates, {"ok": True, "refined": 0, "model": model}
    payload = [{
        "index": i,
        "skill": c["skill"],
        "kind": c["kind"],
        "support": c["support"],
        "confidence": c["confidence"],
        "tags": c.get("tags", []),
        "samples": c.get("samples", []),
        "if": c["if"],
        "then": c["then"],
    } for i, c in enumerate(candidates)]
    messages = [{"role": "system", "content": LLM_SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]
    content = _chat(base, key, model, messages, timeout)
    items = _extract_json_array(content)
    refined = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        if not (0 <= index < len(candidates)):
            continue
        changed = False
        for field in ("if", "then"):
            value = item.get(field)
            if isinstance(value, str) and value.strip():
                candidates[index][field] = value.strip()
                changed = True
        if changed:
            candidates[index]["llm_refined"] = True
            refined += 1
    return candidates, {"ok": True, "refined": refined, "model": model}


def render_md(result: dict) -> str:
    lines = [f"# distill 提案 · {result['generated']}（workspace {result['workspace']}）", ""]
    st = result["stats"]
    lines.append(f"统计：{st['skills']} 技能 · {st['drafts']} 草稿 · "
                 f"{st['candidates']} 候选 · {st['observations']} 观测 · {st['violations']} 违规")
    if result.get("llm"):
        lines.append(f"LLM：{result['llm']}")
    lines.append("")
    if result["violations"]:
        lines.append("## ⚠ 红线违规（条目必挂 trace）")
        lines += [f"- {v['skill']} / {v['id']}: {v['问题']}" for v in result["violations"]]
        lines.append("")
    lines.append("## gene 候选")
    if not result["candidates"]:
        lines.append("（无——支持度不足，或草稿尚未积累）")
    for i, c in enumerate(result["candidates"]):
        lines.append(
            f"{i}. [{c['kind']}] {c['skill']} · support={c['support']} conf={c['confidence']}\n"
            f"   - if: {c['if']}\n"
            f"   - then: {c['then']}\n"
            f"   - because: {', '.join(c['because'])}\n"
            f"   - 图证: {', '.join(c['figures']) or '无'}"
        )
    lines.append("")
    lines.append("## observation（待人工）")
    lines += [f"- {o['skill']} / {o['id']}（conf={o['confidence']}）: {o['claim']}"
              for o in result["observations"]] or ["（无）"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="distill", description="审草稿 → gene 候选提案（只读不写技能文件）")
    ap.add_argument("--workspace", help="工作台根目录（默认自动发现）")
    ap.add_argument("--skill", help="只蒸馏指定技能（ID 或目录名）")
    ap.add_argument("--min-support", type=int, default=2, help="成簇最低支持条数（默认 2）")
    ap.add_argument("--min-confidence", type=float, default=0.75, help="单条观测入列置信度（默认 0.75）")
    ap.add_argument("--out", help="提案输出文件（建议 .agent/data/skills/platform/self-evolve/distill/<ts>.json；默认打 stdout）")
    ap.add_argument("--format", choices=("json", "md"), default="json")
    ap.add_argument("--llm", action="store_true",
                    help="用 OpenAI 兼容 LLM 精炼 if/then（需 WB_LLM_BASE_URL/WB_LLM_API_KEY）")
    ap.add_argument("--llm-base-url", default=_LLM_ENV["base"])
    ap.add_argument("--llm-api-key", default=_LLM_ENV["key"])
    ap.add_argument("--llm-model", default=_LLM_ENV["model"])
    ap.add_argument("--llm-timeout", type=float, default=60)
    ap.add_argument("--llm-max-candidates", type=int, default=40,
                    help="单次送给 LLM 的候选上限（其余保留确定性结果）")
    ap.add_argument("--strict-llm", action="store_true", help="LLM 失败时退出码 1（默认回退继续）")
    args = ap.parse_args(argv)

    ws = common.find_workspace(args.workspace)
    if args.skill and not common.resolve_skills(ws, args.skill):
        print(f"[error] 未找到技能 {args.skill}（workspace={ws}）")
        return 1

    drafts, violations, n_skills = load_drafts(ws, args.skill)
    candidates, observations = distill(drafts, args.min_support, args.min_confidence)

    llm_info = None
    if args.llm:
        if not args.llm_base_url or not args.llm_api_key:
            print("[error] --llm 需要 WB_LLM_BASE_URL 与 WB_LLM_API_KEY"
                  "（或 --llm-base-url / --llm-api-key）", file=sys.stderr)
            return 1
        subset = candidates[:max(args.llm_max_candidates, 0)]
        try:
            refined, llm_info = refine_with_llm(
                subset, args.llm_base_url, args.llm_api_key, args.llm_model, args.llm_timeout)
            candidates[:len(refined)] = refined
        except Exception as exc:  # noqa: BLE001 - 任何 LLM/网络/格式失败都回退
            llm_info = {"ok": False, "error": str(exc)[:300], "model": args.llm_model}
            print(f"[llm] 精炼失败，保留确定性结果：{llm_info['error']}", file=sys.stderr)
            if args.strict_llm:
                return 1

    result = {
        "generated": common.now_iso(),
        "workspace": str(ws),
        "min_support": args.min_support,
        "stats": {"skills": n_skills, "drafts": len(drafts), "candidates": len(candidates),
                  "observations": len(observations), "violations": len(violations)},
        "llm": llm_info,
        "candidates": candidates,
        "observations": observations,
        "violations": violations,
    }

    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n" if args.format == "json" else render_md(result)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        st = result["stats"]
        print(f"提案已写入 {out}：候选 {st['candidates']} · 观测 {st['observations']} · "
              f"违规 {st['violations']}（候选经审阅后 → evaluate --tag candidate → merge）")
    else:
        print(text, end="")
    if violations:
        print("[红线] 存在无 trace 挂钩的条目，请先补 trace 或清理（条目必挂 trace）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
