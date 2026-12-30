#!/usr/bin/env python3
"""merge —— self-evolve 第四步：过 retained-gain 门禁才合入 gene（策展层唯一机器写入口）。

门禁（全部满足才动笔，否则拒绝）：
  1) scoreboard 里同技能存在 tag=baseline 与 tag=candidate 的 eval_run（且 score 非空）；
  2) retained gain = candidate.score − baseline.score > --min-gain（默认 0：必须严格更优）；
  3) 泄漏审查：两次评估的 experience.md / SKILL.md 指纹至少一项不同
     （防「candidate 没注入 gene 就拿基线分数充数」）；
  4) 一轮一改：一次恰合入一条 gene；experience.md 条目数受 --max-genes 编辑预算约束。

合入动作（原子顺序）：gene 追加 experience.md → manifest 版本 bump → 源头 EV 条目
置 verified: true → git commit（--no-commit 跳过；非 git 工作台自动跳过）→
scoreboard 记 skill_version → 给 self-evolve 自己的 evidence/traces/ 追加一行（吃狗粮）。

用法：
    python3 merge.py --skill ID (--proposal FILE --index N | --gene FILE)
                     [--workspace DIR] [--min-gain F] [--max-genes N]
                     [--dry-run] [--no-commit]
退出码：0 合入；1 参数错；4 门禁不满足；5 泄漏审查失败。
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

EXP_HEADER = """# experience · 已验证 gene 列表

> 由 merge 过 retained-gain 门禁后写入；条目必带 because（EV 出处），无出处 gene 不存在。
> 格式：- id / if / then / because / added_in
"""


def load_gene(args: argparse.Namespace) -> tuple[dict | None, str]:
    """从 --gene（单条）或 --proposal --index（distill 提案）读取一条 gene。"""
    if bool(args.gene) == bool(args.proposal):
        return None, "须且仅须 --gene FILE 或 --proposal FILE + --index N 之一"
    try:
        data = json.loads(Path(args.gene or args.proposal).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return None, f"读取失败：{e}"
    if args.gene:
        if isinstance(data, list):
            if len(data) != 1:
                return None, f"--gene 文件含 {len(data)} 条，一轮一改：只许一条"
            data = data[0]
        if not isinstance(data, dict):
            return None, "--gene 文件须为对象或单元素数组"
        return data, ""
    cands = data.get("candidates") if isinstance(data, dict) else None
    if not isinstance(cands, list) or not cands:
        return None, "proposal 文件无 candidates（先跑 distill --out）"
    if not 0 <= args.index < len(cands):
        return None, f"--index 越界：0..{len(cands) - 1}"
    return cands[args.index], ""


def normalize_gene(g: dict, sid: str) -> tuple[dict | None, str]:
    if not isinstance(g, dict):
        return None, "gene 须为对象"
    for key in ("if", "then"):
        if not str(g.get(key) or "").strip():
            return None, f"gene 缺必填字段 {key}"
    because = g.get("because")
    if isinstance(because, str):
        because = [because]
    if not because or not all(str(b).strip() for b in because):
        return None, "gene 缺 because（EV 出处必填：无出处 gene 不存在）"
    if g.get("skill") and str(g["skill"]) != sid:
        return None, f"gene.skill={g['skill']} 与目标 {sid} 不符"
    return {"if": str(g["if"]).strip(), "then": str(g["then"]).strip(),
            "because": [str(b).strip() for b in because],
            "kind": g.get("kind", "gene")}, ""


def gate(conn: sqlite3.Connection, sid: str, min_gain: float, suite: str = "test"):
    """retained-gain 门禁。返回 (baseline, candidate, 拒绝消息)。"""
    raw_rows = conn.execute(
        "SELECT id, started, passed, tag, score, cost, detail FROM eval_run"
        " WHERE skill=? AND score IS NOT NULL ORDER BY started DESC, id DESC", (sid,)).fetchall()
    def _suite_of(detail: str) -> str:
        try:
            d = json.loads(detail or "{}")
            return str(d.get("suite") or "test") if isinstance(d, dict) else "test"
        except (json.JSONDecodeError, TypeError):
            return "test"
    rows = [r for r in raw_rows if _suite_of(r[6]) == suite]
    base = next((r for r in rows if r[3] == "baseline"), None)
    cand = next((r for r in rows if r[3] == "candidate"), None)
    if not base or not cand:
        have = ", ".join(sorted({r[3] for r in rows})) or "无记录"
        return None, None, (f"缺少 baseline/candidate 评估记录（suite={suite}，现有 tag：{have}）——"
                            "门禁未建只采集不合入（retained-gain 铁律）")
    gain = cand[4] - base[4]
    if gain <= min_gain:
        return None, None, (f"retained gain {gain:.4f} ≤ 阈值 {min_gain:g}"
                            f"（baseline={base[4]:g} → candidate={cand[4]:g}）：分高才收，不合入")
    if cand[1] < base[1]:
        print(f"[warn] candidate 评估（{cand[1]}）早于 baseline（{base[1]}），请确认对比顺序")
    return base, cand, ""


def leak_check(base: tuple, cand: tuple) -> str:
    def fingerprints(detail: str) -> dict:
        try:
            d = json.loads(detail or "{}")
        except json.JSONDecodeError:
            return {}
        return {"exp_sha": d.get("exp_sha"), "skill_md_sha": d.get("skill_md_sha")}

    fb, fc = fingerprints(base[6]), fingerprints(cand[6])
    if not fb or not fc:
        return "评估记录缺 experience/SKILL 指纹（evaluate --record 才会记录）：无法做泄漏审查，拒绝"
    if fb == fc:
        return ("两次评估的 experience.md 与 SKILL.md 指纹完全相同——"
                "candidate 评估可能没有注入 gene（泄漏审查），拒绝")
    return ""


def bump_version(v: str) -> str:
    parts = str(v).split(".")
    if parts and parts[-1].isdigit():
        parts[-1] = str(int(parts[-1]) + 1)
        return ".".join(parts)
    return f"{v}.1"


def parse_gene_blocks(text: str) -> list[dict]:
    """粗解析 experience.md 里的 gene 块（- id 起，到下一个 - id 或文末）。"""
    blocks: list[dict] = []
    cur: dict | None = None
    for ln in text.splitlines():
        m = re.match(r"^\s*-\s*id:\s*(G-\d+)\s*$", ln)
        if m:
            if cur:
                blocks.append(cur)
            cur = {"id": m.group(1)}
        elif cur:
            kv = re.match(r"^\s+([\w-]+):\s*(.*)$", ln)
            if kv:
                cur[kv.group(1)] = kv.group(2).strip()
    if cur:
        blocks.append(cur)
    for b in blocks:
        b["because_list"] = [x.strip() for x in str(b.get("because", "")).split(",") if x.strip()]
    return blocks


def flip_verified(entry_file: Path) -> bool:
    try:
        lines = entry_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    for i in range(min(len(lines), 40)):
        if lines[i].strip() == "verified: false":
            lines[i] = lines[i].replace("verified: false", "verified: true")
            entry_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return True
    return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="merge", description="retained-gain 门禁合入 gene（策展层唯一机器写入口）")
    ap.add_argument("--workspace", help="工作台根目录（默认自动发现）")
    ap.add_argument("--skill", required=True, help="技能 ID 或目录名")
    ap.add_argument("--gene", help="单条 gene JSON 文件")
    ap.add_argument("--proposal", help="distill 提案文件（配合 --index）")
    ap.add_argument("--index", type=int, default=0, help="proposal 内候选序号（默认 0）")
    ap.add_argument("--min-gain", type=float, default=0.0, help="retained gain 门槛（默认 0=严格更优）")
    ap.add_argument("--max-genes", type=int, default=200, help="experience.md 编辑预算（默认 200 条）")
    ap.add_argument("--suite", default="test", help="对照的考卷 suite（默认 test；behavior 等分开评估）")
    ap.add_argument("--dry-run", action="store_true", help="只打印将发生的改动")
    ap.add_argument("--no-commit", action="store_true", help="不产生 git 提交")
    args = ap.parse_args(argv)

    ws = common.find_workspace(args.workspace)
    d, err = common.pick_skill(ws, args.skill)
    if d is None:
        print(f"[error] {err}")
        return 1
    sid = common.skill_id(d, ws / "skills")

    raw, err = load_gene(args)
    if raw is None:
        print(f"[error] {err}")
        return 1
    gene, err = normalize_gene(raw, sid)
    if gene is None:
        print(f"[error] {err}")
        return 1

    conn, db = common.open_scoreboard(ws)
    base, cand, deny = gate(conn, sid, args.min_gain, args.suite)
    if deny:
        print(f"[拒] {deny}")
        conn.close()
        return 4
    gain = cand[4] - base[4]

    deny = leak_check(base, cand)
    if deny:
        print(f"[拒] {deny}")
        conn.close()
        return 5

    mf_path = d / "manifest.json"
    mf = common.load_manifest(d)
    if mf is None:
        print(f"[error] {sid} 无可用 manifest.json（版本号无处可记）")
        conn.close()
        return 1
    old_ver = str(mf.get("version") or "0.0.0")
    new_ver = bump_version(old_ver)

    exp_path = d / "experience.md"
    exp_text = exp_path.read_text(encoding="utf-8") if exp_path.exists() else EXP_HEADER
    blocks = parse_gene_blocks(exp_text)
    ids = [b["id"] for b in blocks]
    if len(ids) >= args.max_genes:
        print(f"[拒] experience.md 已有 {len(ids)} 条 gene，超出编辑预算 {args.max_genes}")
        conn.close()
        return 4
    # 去重：候选评估时 agent 已把 gene 注入 experience.md，同内容（then+because）不再追加
    dup = next((b for b in blocks
                if b.get("then") == gene["then"] and set(b["because_list"]) == set(gene["because"])), None)
    if dup:
        gid, append_needed = dup["id"], False
    else:
        gid = f"G-{(max(int(i[2:]) for i in ids) + 1) if ids else 1:03d}"
        append_needed = True
    block = (f"- id: {gid}\n"
             f"  if: {gene['if']}\n"
             f"  then: {gene['then']}\n"
             f"  because: {', '.join(gene['because'])}\n"
             f"  added_in: v{new_ver}\n")

    print(f"目标：{sid} · {old_ver} → {new_ver}")
    print(f"门禁：baseline={base[4]:g} → candidate={cand[4]:g} · retained +{gain:.4f}（>{args.min_gain:g}）· "
          f"eval_run {base[0]} vs {cand[0]}")
    if dup:
        print(f"[去重] experience.md 已有同内容 {gid}（候选评估时注入），不重复追加")
    print("将合入：")
    print(block.rstrip())
    touched = [exp_path, mf_path] + [common.entries_dir(d) / f"{b}.md" for b in gene["because"]]
    # 证据条目挂的 trace 也随 merge 一起提交（原始层只追加，merge 不改其内容）
    freeze_path = d / "evals" / ".freeze.json"
    if freeze_path.exists() and freeze_path not in touched:
        touched.append(freeze_path)
    for b in gene["because"]:
        ef = common.entries_dir(d) / f"{b}.md"
        if not ef.exists():
            continue
        try:
            meta, _ = common.parse_frontmatter(ef.read_text(encoding="utf-8"))
            tr = str(meta.get("trace") or "").strip()
        except OSError:
            tr = ""
        if tr:
            tp = d / "evidence" / tr
            if tp.exists() and tp not in touched:
                touched.append(tp)

    if args.dry_run:
        print("[dry-run] 不落盘。将改动：" + "、".join(str(t.relative_to(ws)) for t in touched))
        conn.close()
        return 0

    # 1) experience.md 追加 gene（与前文空一行分隔；预注入过则跳过）
    if append_needed:
        if not exp_path.exists():
            exp_path.write_text(EXP_HEADER, encoding="utf-8")
        cur = exp_path.read_text(encoding="utf-8")
        with exp_path.open("a", encoding="utf-8") as f:
            if cur and not cur.endswith("\n\n"):
                f.write("\n")
            f.write(block)
    # 2) manifest 版本 bump
    mf["version"] = new_ver
    mf_path.write_text(json.dumps(mf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # 3) 源头 EV 置 verified
    flipped = 0
    for b in gene["because"]:
        ef = common.entries_dir(d) / f"{b}.md"
        if ef.exists() and flip_verified(ef):
            flipped += 1
        else:
            print(f"[warn] 源头条目 {b} 不存在或无 verified: false 行（gene 仍合入，请补证据链）")
    # 4) 狗粮：self-evolve 自己也留 trace（先写，随 merge 一起提交，避免脏树）
    dogfood_path: Path | None = None
    try:
        skill_root = Path(__file__).resolve().parents[1]
        # 考卷夹具会用真实脚本跑临时 workspace：仅当本 skill 位于目标 workspace 内才写狗粮 trace
        skill_root.resolve().relative_to(ws.resolve())
        tdir = skill_root / "evidence" / "traces"
        tdir.mkdir(parents=True, exist_ok=True)
        rec = {"ts": common.now_iso(), "skill": "self-evolve", "action": "merge",
               "harness": "workbench", "run_id": cand[0], "outcome": "done", "tokens": 0,
               "summary": f"{sid} +{gid} retained +{gain:.4f}", "artifacts": []}
        dogfood_path = tdir / f"{common.now_local():%Y-%m-%d}.jsonl"
        with dogfood_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if dogfood_path not in touched:
            touched.append(dogfood_path)
    except (OSError, ValueError):
        dogfood_path = None
    # 5) git commit
    commit = ""
    if not args.no_commit:
        try:
            r = subprocess.run(["git", "-C", str(ws), "rev-parse", "--is-inside-work-tree"],
                               capture_output=True, text=True, timeout=10)
            if r.returncode == 0:
                rels = []
                for t in touched:
                    if not t.exists():
                        continue
                    try:
                        rels.append(str(t.relative_to(ws)))
                    except ValueError:
                        continue
                subprocess.run(["git", "-C", str(ws), "add", "--", *rels],
                               capture_output=True, text=True, timeout=30)
                msg = (f"evolve({sid}): +{gid} {gene['then'][:40]}"
                       f"（retained +{gain:.4f}）")
                c = subprocess.run(["git", "-C", str(ws), "commit", "-m", msg],
                                   capture_output=True, text=True, timeout=30)
                if c.returncode == 0:
                    h = subprocess.run(["git", "-C", str(ws), "rev-parse", "--short", "HEAD"],
                                       capture_output=True, text=True, timeout=10)
                    commit = h.stdout.strip()
                else:
                    print(f"[warn] git commit 失败：{c.stderr.strip()[:120]}")
        except (OSError, subprocess.TimeoutExpired) as e:
            print(f"[warn] git 操作跳过：{e}")
    # 6) scoreboard 记 skill_version
    conn.execute('INSERT INTO skill_version(skill, version, "commit", test_score, cost, eval_run, created)'
                 ' VALUES(?,?,?,?,?,?,?)',
                 (sid, new_ver, commit, cand[4], cand[5], cand[0], common.now_iso()))
    conn.commit()
    conn.close()

    print(f"[合入] {gid} · 版本 v{new_ver} · commit {commit or '（无 git 提交）'} · "
          f"verified {flipped}/{len(gene['because'])} 条 EV · scoreboard 已记 skill_version")
    print(f"[scoreboard] {db}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
