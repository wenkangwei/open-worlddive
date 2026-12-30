#!/usr/bin/env python3
"""collect —— self-evolve 第一步：trace → 未验证草稿证据条目（只追加）。

扫描各技能 evidence/traces/*.jsonl，为尚无条目覆盖的 trace 行追加 EV-*.md 草稿
（verified: false，低置信度）。幂等：条目 ID 由 trace 的 ts+run_id 派生，重跑不重建。

红线（硬编码在行为里）：
- 原始层只读：trace 文件一个字节都不改（坏行只告警，请修写入侧）。
- 证据层只追加：collect 从不修改/删除既有条目（--prune 只归档已过期未验证草稿）。
- 数量上限：--max-drafts 单技能单轮新增草稿上限。

用法：
    python3 collect.py [--workspace DIR] [--skill ID] [--max-drafts N]
                       [--confidence F] [--expiry-days D] [--prune] [--dry-run]
退出码：0 正常；1 参数/路径错误。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

ENTRY_FIELD_ORDER = [
    "id", "skill", "domain", "platform", "stage", "kind", "claim",
    "confidence", "verified", "trace", "figures", "created", "expires", "tags",
]


def derive_ev_id(rec: dict, lineno: int, trace_path: Path) -> tuple[str, datetime]:
    """EV-YYYYMMDD-HHMMSS-<run_id|L行号>；ts 缺失时回退文件 mtime。"""
    ts = common.parse_ts(rec.get("ts"))
    if ts is None:
        ts = datetime.fromtimestamp(trace_path.stat().st_mtime)
    raw = str(rec.get("run_id") or f"L{lineno}")
    suffix = re.sub(r"[^A-Za-z0-9_-]+", "-", raw).strip("-")[:32] or f"L{lineno}"
    return f"EV-{ts:%Y%m%d}-{ts:%H%M%S}-{suffix}", ts


def collect_figures(rec: dict, skill_dir: Path, workspace: Path, dry: bool) -> list[str]:
    """把 trace.artifacts 里的图片按内容哈希收进 evidence/figs/（图证一等公民）。

    返回相对 evidence/ 的路径列表（figs/xxx.png）；缺失/非图片跳过。
    """
    figs: list[str] = []
    for a in rec.get("artifacts") or []:
        if not isinstance(a, str) or not a:
            continue
        p = Path(a).expanduser()
        if not p.is_absolute():
            for base in (workspace, skill_dir, Path.cwd()):
                cand = base / p
                if cand.exists():
                    p = cand
                    break
        if not p.exists() or p.suffix.lower() not in common.IMG_EXTS:
            continue
        h = hashlib.sha256(p.read_bytes()).hexdigest()[:12]
        dest = skill_dir / "evidence" / "figs" / f"{h}{p.suffix.lower()}"
        if not dest.exists() and not dry:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(p.read_bytes())
        figs.append(f"figs/{dest.name}")
    return sorted(set(figs))


def draft_body(rec: dict, outcome: str, lineno: int, figs: list[str]) -> tuple[list[str], str]:
    """机器草稿正文（现象→数据→结论→反例）+ frontmatter 用 claim。"""
    summary = str(rec.get("summary") or "").strip() or "（trace 无 summary，待人工归纳）"
    claim = summary if len(summary) <= 80 else summary[:79] + "…"
    if outcome == "fail":
        claim = f"[badcase] {claim}"
    n_art = len([a for a in (rec.get("artifacts") or []) if isinstance(a, str)])
    body = [
        f"- 现象：{summary}",
        f"- 数据：outcome={outcome}，tokens={rec.get('tokens', 'n/a')}，"
        f"artifacts={n_art}（图证 {len(figs)}），trace 第 {lineno} 行",
        f"- 结论（机器草稿，未验证）：{claim}",
        "- 反例：未观察（机器草稿，未复核；人工请补充反例或写明「未观察到」）",
    ]
    return body, claim


def render_entry(meta: dict, body: list[str]) -> str:
    fm = [f"{k}: {common.fmt_scalar(meta[k])}" for k in ENTRY_FIELD_ORDER
          if meta.get(k) not in (None, [], "")]
    return "---\n" + "\n".join(fm) + "\n---\n\n" + "\n".join(body) + "\n"


def process_skill(d: Path, ws: Path, args: argparse.Namespace) -> tuple[int, ...]:
    sid = common.skill_id(d, ws / "skills")
    mf = common.load_manifest(d) or {}
    domains = mf.get("domains") or []
    domain = domains[0] if isinstance(domains, list) and domains else "unknown"

    entries = common.load_entries(d)
    existing = {e["meta"].get("id") for e in entries}
    n_new = n_skip = n_bad = 0
    capped = False

    tdir = d / "evidence" / "traces"
    tfiles = sorted(tdir.glob("*.jsonl")) if tdir.is_dir() else []

    for tf in tfiles:
        if capped:
            break
        try:
            lines = tf.read_text(encoding="utf-8").splitlines()
        except OSError as e:
            print(f"[warn] {sid}: 读 {tf.name} 失败：{e}")
            continue
        for i, ln in enumerate(lines, 1):
            if not ln.strip():
                continue
            try:
                rec = json.loads(ln)
            except json.JSONDecodeError:
                n_bad += 1
                print(f"[warn] {sid}: {tf.name}:{i} 非 JSON，跳过（原始层只读，请修写入侧）")
                continue
            if not isinstance(rec, dict):
                n_bad += 1
                continue
            outcome = rec.get("outcome")
            if outcome not in ("done", "fail"):
                n_bad += 1
                print(f"[warn] {sid}: {tf.name}:{i} outcome={outcome!r} 非法（须 done|fail），跳过")
                continue
            ev_id, _ts = derive_ev_id(rec, i, tf)
            if ev_id in existing:
                n_skip += 1
                continue
            if n_new >= args.max_drafts:
                capped = True
                print(f"[guard] {sid}: 单轮草稿上限 {args.max_drafts} 已满，其余 trace 留待下轮")
                break
            figs = collect_figures(rec, d, ws, args.dry_run)
            body, claim = draft_body(rec, outcome, i, figs)
            meta = {
                "id": ev_id, "skill": d.name, "domain": domain,
                "kind": "success" if outcome == "done" else "badcase",
                "claim": claim, "confidence": args.confidence, "verified": False,
                "trace": f"traces/{tf.name}", "figures": figs,
                "created": common.now_iso(),
                "expires": (common.now_local() + timedelta(days=args.expiry_days)).date().isoformat(),
                "tags": [],
            }
            if not args.dry_run:
                ed = common.entries_dir(d)
                ed.mkdir(parents=True, exist_ok=True)
                (ed / f"{ev_id}.md").write_text(render_entry(meta, body), encoding="utf-8")
            existing.add(ev_id)
            n_new += 1

    print(f"[{sid}] trace 文件 {len(tfiles)} · 新增草稿 {n_new} · 已有跳过 {n_skip} · 坏行 {n_bad}")

    n_pruned = 0
    if args.prune:
        today = common.now_local().date().isoformat()
        archive = d / "evidence" / "archive"
        for e in entries:
            exp = str(e["meta"].get("expires") or "")
            if exp and exp < today and not e["meta"].get("verified"):
                if args.dry_run:
                    n_pruned += 1
                    continue
                archive.mkdir(parents=True, exist_ok=True)
                shutil.move(str(e["path"]), archive / e["path"].name)
                n_pruned += 1
        if n_pruned:
            print(f"[prune] {sid}: 归档过期未验证条目 {n_pruned} → evidence/archive/")
    return len(tfiles), n_new, n_skip, n_bad, n_pruned


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="collect", description="trace → 未验证草稿证据条目（幂等、只追加）")
    ap.add_argument("--workspace", help="工作台根目录（默认自动发现）")
    ap.add_argument("--skill", help="只处理指定技能（ID 或目录名）")
    ap.add_argument("--max-drafts", type=int, default=200, help="单技能单轮新增草稿上限（默认 200）")
    ap.add_argument("--confidence", type=float, default=0.4, help="机器草稿默认置信度（默认 0.4）")
    ap.add_argument("--expiry-days", type=int, default=90, help="草稿 expires 天数（默认 90，Pruner 依据）")
    ap.add_argument("--prune", action="store_true", help="归档已过期且未验证的条目到 evidence/archive/")
    ap.add_argument("--dry-run", action="store_true", help="只报告不落盘")
    args = ap.parse_args(argv)

    ws = common.find_workspace(args.workspace)
    dirs = common.resolve_skills(ws, args.skill)
    if args.skill and not dirs:
        print(f"[error] 未找到技能 {args.skill}（workspace={ws}）")
        return 1

    totals = [0, 0, 0, 0, 0]
    for d in dirs:
        for i, n in enumerate(process_skill(d, ws, args)):
            totals[i] += n
    tf, new, skip, bad, pruned = totals
    mode = "（dry-run，未落盘）" if args.dry_run else ""
    print(f"\n汇总：{len(dirs)} 技能 · trace 文件 {tf} · 新增草稿 {new} · 跳过 {skip} · "
          f"坏行 {bad} · 归档 {pruned}{mode}")
    print(f"workspace: {ws}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
