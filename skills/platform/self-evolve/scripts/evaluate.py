#!/usr/bin/env python3
"""evaluate —— self-evolve 第三步：跑冻结考卷，记录 eval_run。

考卷 = 技能包 evals/ 目录（jsonl 题集 + runner/judge）。纪律（硬编码）：
- 无考卷 → 拒绝（评估门禁未建只采集不合入，retained-gain 铁律），退出码 2。
- 冻结：首次运行对 evals/ 全目录建 sha256 指纹（.freeze.json）；此后任何改动 →
  拒绝运行，退出码 3（考卷冻结谁也不许动；--refreeze 显式重建并在输出留痕）。
- 未提供 --runner → 只做完整性检查，不产生任何通过/分数结论（防假繁荣），退出码 0。

runner 契约：`runner CASE.json SKILL_DIR`，stdout 末行 JSON
  {"passed": bool, "score": number?, "cost": number?, "detail": str?}
超时按 case.timeout_s（默认 300s）。相对路径的 --runner 相对技能目录解析。

--record 时写 .agent/data/runtime/scoreboard.sqlite 的 eval_run 表，并在 detail 里存
experience.md / SKILL.md 指纹（供 merge 做泄漏审查：candidate 必须真的注入了 gene）。

用法：
    python3 evaluate.py --skill ID [--workspace DIR] [--suite test|train]
                        [--runner PATH] [--tag baseline|candidate] [--record] [--refreeze]
退出码：0 通过；1 有题未过/参数错；2 无考卷；3 考卷被改动。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

FREEZE_NAME = ".freeze.json"


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def sha_or_absent(p: Path) -> str:
    return sha256_file(p) if p.exists() else "absent"


def freeze_hashes(evals: Path) -> dict[str, str]:
    return {
        f.relative_to(evals).as_posix(): sha256_file(f)
        for f in sorted(evals.rglob("*"))
        if f.is_file() and f.name != FREEZE_NAME
    }


def load_suite(path: Path) -> tuple[list[dict], int]:
    cases: list[dict] = []
    bad = 0
    for ln in path.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        try:
            case = json.loads(ln)
        except json.JSONDecodeError:
            bad += 1
            continue
        if isinstance(case, dict) and case.get("id"):
            cases.append(case)
        else:
            bad += 1
    return cases, bad


def check_freeze(evals: Path, refreeze: bool) -> int:
    """建立/校验考卷指纹。0=通过；3=被改动。"""
    freeze = evals / FREEZE_NAME
    hashes = freeze_hashes(evals)
    if freeze.exists():
        try:
            saved = json.loads(freeze.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            saved = None
        if saved and saved.get("files") == hashes:
            return 0
        if not refreeze:
            old = set((saved or {}).get("files", {}))
            new = set(hashes)
            changed = sorted(old ^ new) or sorted(new)
            print("[拒] 考卷与冻结指纹不一致：" + ", ".join(changed))
            print("     考卷冻结，谁也不许动（仪器层铁律）。确认题目确需更换：--refreeze 显式重建。")
            return 3
    freeze.write_text(json.dumps({"frozen_at": common.now_iso(), "files": hashes},
                                 ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[冻结] {'重建' if refreeze else '已建立'}考卷指纹：{FREEZE_NAME}（{len(hashes)} 个文件）"
          + ("（--refreeze 留痕）" if refreeze else ""))
    return 0


def run_cases(runner: Path, skill_dir: Path, cases: list[dict]) -> list[dict]:
    cmd0 = [sys.executable, str(runner)] if runner.suffix == ".py" and not os.access(runner, os.X_OK) else [str(runner)]
    results = []
    for case in cases:
        timeout = float(case.get("timeout_s") or 300)
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        try:
            json.dump(case, tmp, ensure_ascii=False)
            tmp.close()
            try:
                r = subprocess.run([*cmd0, tmp.name, str(skill_dir)],
                                   capture_output=True, text=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                results.append({"id": case.get("id"), "passed": False, "score": None,
                                "cost": None, "detail": f"超时（>{timeout:g}s）"})
                continue
            out = (r.stdout or "").strip().splitlines()
            verdict = None
            if out:
                try:
                    verdict = json.loads(out[-1])
                except json.JSONDecodeError:
                    verdict = None
            if not isinstance(verdict, dict) or not isinstance(verdict.get("passed"), bool):
                results.append({"id": case.get("id"), "passed": False, "score": None, "cost": None,
                                "detail": f"runner 输出非法（exit={r.returncode}）：{(r.stdout or r.stderr)[:120]!r}"})
                continue
            score = verdict.get("score")
            cost = verdict.get("cost")
            results.append({
                "id": case.get("id"), "passed": verdict["passed"],
                "score": float(score) if isinstance(score, (int, float)) else None,
                "cost": float(cost) if isinstance(cost, (int, float)) else None,
                "detail": str(verdict.get("detail") or "")[:200],
            })
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="evaluate", description="跑冻结考卷（无考卷即拒；无 runner 只查完整性）")
    ap.add_argument("--workspace", help="工作台根目录（默认自动发现）")
    ap.add_argument("--skill", required=True, help="技能 ID 或目录名")
    ap.add_argument("--suite", default="test", help="考卷文件名（默认 test；可 train 校准或 behavior 等自定义 suite）")
    ap.add_argument("--runner", help="runner 可执行文件（相对路径按技能目录解析）")
    ap.add_argument("--tag", default="baseline", help="评估标记：baseline | candidate（记入 scoreboard）")
    ap.add_argument("--record", action="store_true", help="把本次 eval_run 写入 .agent/data/runtime/scoreboard.sqlite")
    ap.add_argument("--refreeze", action="store_true", help="显式重建考卷指纹（会留痕，慎用）")
    args = ap.parse_args(argv)

    ws = common.find_workspace(args.workspace)
    d, err = common.pick_skill(ws, args.skill)
    if d is None:
        print(f"[error] {err}")
        return 1
    sid = common.skill_id(d, ws / "skills")

    evals = d / "evals"
    if not __import__("re").fullmatch(r"[A-Za-z0-9_-]+", str(args.suite or "")):
        print(f"[error] 非法 suite 名：{args.suite!r}")
        return 1
    suite = evals / f"{args.suite}.jsonl"
    if not suite.exists():
        print(f"[拒] {sid} 无 evals/{args.suite}.jsonl —— 评估门禁未建：只采集，不合入（retained-gain 铁律）")
        return 2

    rc = check_freeze(evals, args.refreeze)
    if rc:
        return rc

    cases, bad = load_suite(suite)
    if bad:
        print(f"[error] {suite.name} 有 {bad} 行非法（缺 id 或非 JSON），先修考卷再评估")
        return 1
    if not cases:
        print(f"[error] {suite.name} 为空考卷")
        return 1

    if not args.runner:
        print(f"[dry] 未提供 --runner：完整性检查通过（{len(cases)} 题），不产生通过/分数结论（防假繁荣）")
        print(f"      runner 契约：runner CASE.json SKILL_DIR → stdout 末行 JSON {{passed, score?, cost?, detail?}}")
        return 0

    runner = Path(args.runner).expanduser()
    if not runner.is_absolute():
        runner = d / runner
    if not runner.exists():
        print(f"[error] runner 不存在：{runner}")
        return 1

    started = common.now_iso()
    print(f"评估 {sid} · suite={args.suite} · tag={args.tag} · {len(cases)} 题 · runner={runner}")
    results = run_cases(runner, d, cases)

    passed_all = all(r["passed"] for r in results)
    scores = [r["score"] for r in results if r["score"] is not None]
    score = round(sum(scores) / len(scores), 4) if scores else None
    cost = round(sum(r["cost"] for r in results if r["cost"] is not None), 2) or None

    for r in results:
        mark = "✓" if r["passed"] else "✗"
        sc = f"{r['score']:g}" if r["score"] is not None else "-"
        print(f"  {mark} {r['id']:8} score={sc:6} {r['detail']}")
    print(f"结果：{sum(r['passed'] for r in results)}/{len(results)} 通过 · score={score if score is not None else 'n/a'}")

    if args.record:
        conn, db = common.open_scoreboard(ws)
        rid = f"ER-{common.now_local():%Y%m%d-%H%M%S}-{sid.replace('/', '-')}-{args.tag}"
        n = 1
        while conn.execute("SELECT 1 FROM eval_run WHERE id=?", (rid,)).fetchone():
            n += 1
            rid = f"ER-{common.now_local():%Y%m%d-%H%M%S}-{sid.replace('/', '-')}-{args.tag}-{n}"
        detail = json.dumps({
            "suite": args.suite, "runner": str(runner),
            "exp_sha": sha_or_absent(d / "experience.md"),
            "skill_md_sha": sha_or_absent(d / "SKILL.md"),
            "cases": [{"id": r["id"], "passed": r["passed"], "score": r["score"]} for r in results],
        }, ensure_ascii=False)
        conn.execute(
            "INSERT INTO eval_run(id, skill, started, passed, tag, finished, score, cost, detail)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (rid, sid, started, int(passed_all), args.tag, common.now_iso(), score, cost, detail))
        conn.commit()
        conn.close()
        print(f"[record] eval_run {rid} → {db}（tag={args.tag}）")

    return 0 if passed_all else 1


if __name__ == "__main__":
    sys.exit(main())
