#!/usr/bin/env python3
"""self-evolve 冻结考卷 runner。

契约：runner CASE.json SKILL_DIR → stdout 末行 JSON {"passed":bool,"score":0|1,"detail":str}。

考卷内容（冻结后本文件与题集均不得改动，指纹由 evaluate.py 的 .freeze.json 看守）：
  T-001 collect 幂等 + 草稿字段完备（verified:false / trace 挂钩 / 反例行 / badcase 标记）
  T-002 无评估记录时 merge 拒绝（只采集不合入）
  T-003 负 retained gain 拒绝合入，experience.md 不被触碰
  T-004 考卷被篡改后 evaluate 拒绝运行（冻结铁律）
  T-005 正 retained gain + 候选评估时已预注入 gene → merge 去重合入
  T-006 无预注入：merge 自建 gene 追加合入

本文件自洽（不 import scripts/common：考卷不依赖被考代码的共享工具）。
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS: Path | None = None

# 与 scripts/common.py 的 DDL 保持一致（此处内联：考卷自洽）
DDL = """
CREATE TABLE IF NOT EXISTS skill_version(
  skill TEXT NOT NULL, version TEXT NOT NULL, "commit" TEXT,
  test_score REAL, cost REAL, eval_run TEXT, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS eval_run(
  id TEXT PRIMARY KEY, skill TEXT NOT NULL, started TEXT NOT NULL,
  passed INTEGER NOT NULL, tag TEXT NOT NULL DEFAULT 'baseline',
  finished TEXT, score REAL, cost REAL, detail TEXT);
"""


def sh(*args) -> tuple[int, str]:
    r = subprocess.run([sys.executable, *args], capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr


def make_ws(td: Path) -> Path:
    sk = td / "skills" / "software" / "toy"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: toy\ndescription: 玩具技能\n---\n# toy\n", encoding="utf-8")
    (sk / "manifest.json").write_text(
        json.dumps({"name": "toy", "version": "0.1.0"}, ensure_ascii=False), encoding="utf-8")
    return sk


def write_trace(sk: Path) -> None:
    tdir = sk / "evidence" / "traces"
    tdir.mkdir(parents=True, exist_ok=True)
    rows = [
        {"ts": "2026-12-05T09:00:00+08:00", "skill": "toy", "action": "demo",
         "harness": "claude-code", "run_id": "r1", "outcome": "done", "tokens": 120,
         "summary": "封面人脸+大字完播率更高", "artifacts": []},
        {"ts": "2026-12-05T09:05:00+08:00", "skill": "toy", "action": "demo",
         "harness": "claude-code", "run_id": "r2", "outcome": "fail", "tokens": 80,
         "summary": "纯文字封面完播率低", "artifacts": []},
    ]
    (tdir / "2026-12-05-090000.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def write_gene(td: Path, because: str = "EV-20261205-090000-r1") -> Path:
    gene = td / "gene.json"
    gene.write_text(json.dumps(
        {"if": "执行 toy", "then": "封面人脸+大字", "because": because},
        ensure_ascii=False), encoding="utf-8")
    return gene


def seed_eval_runs(td: Path, base: float, cand: float) -> None:
    (td / "data").mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(td / "data" / "scoreboard.sqlite")
    conn.executescript(DDL)
    for i, (tag, score, sha) in enumerate((("baseline", base, "aaaa"), ("candidate", cand, "bbbb"))):
        conn.execute(
            "INSERT INTO eval_run(id,skill,started,passed,tag,finished,score,cost,detail)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (f"ER-seed{i}", "software/toy", f"2026-12-06T0{i + 1}:00:00+08:00", 1, tag,
             f"2026-12-06T0{i + 1}:00:10+08:00", score, 0,
             json.dumps({"exp_sha": sha, "skill_md_sha": sha})))
    conn.commit()
    conn.close()


def merge_cmd(td: Path, gene: Path) -> tuple[int, str]:
    return sh(SCRIPTS / "merge.py", "--workspace", str(td), "--skill", "software/toy",
              "--gene", str(gene), "--no-commit")


def case_t001(td: Path):
    sk = make_ws(td)
    write_trace(sk)
    ok = []
    rc, _ = sh(SCRIPTS / "collect.py", "--workspace", str(td))
    ok.append(rc == 0)
    entries = sorted((sk / "evidence" / "entries").glob("EV-*.md"))
    ok.append(len(entries) == 2)
    texts = [e.read_text(encoding="utf-8") for e in entries]
    ok.append(all("verified: false" in t for t in texts))
    ok.append(all("trace: traces/2026-12-05-090000.jsonl" in t for t in texts))
    ok.append(all("反例" in t for t in texts))
    ok.append(sum("kind: badcase" in t for t in texts) == 1)
    rc2, _ = sh(SCRIPTS / "collect.py", "--workspace", str(td))
    ok.append(rc2 == 0 and len(sorted((sk / "evidence" / "entries").glob("EV-*.md"))) == 2)
    return all(ok), f"collect 幂等/字段 {sum(ok)}/7"


def case_t002(td: Path):
    make_ws(td)
    rc, out = merge_cmd(td, write_gene(td))
    return rc != 0 and ("只采集" in out or "retained-gain" in out), f"merge 无评估拒合入 exit={rc}"


def case_t003(td: Path):
    sk = make_ws(td)
    seed_eval_runs(td, base=0.8, cand=0.7)
    rc, out = merge_cmd(td, write_gene(td))
    untouched = not (sk / "experience.md").exists() or "G-001" not in (sk / "experience.md").read_text(encoding="utf-8")
    return rc != 0 and "retained gain" in out and untouched, f"负 gain 拒绝 exit={rc}"


def case_t004(td: Path):
    sk = make_ws(td)
    ev = sk / "evals"
    ev.mkdir(parents=True)
    (ev / "test.jsonl").write_text('{"id":"T-1","input":{},"expect":{}}\n', encoding="utf-8")
    rc1, out1 = sh(SCRIPTS / "evaluate.py", "--workspace", str(td), "--skill", "software/toy")
    ok1 = rc1 == 0 and "冻结" in out1 and "[dry]" in out1
    (ev / "test.jsonl").write_text('{"id":"T-1","input":{},"expect":{},"x":1}\n', encoding="utf-8")
    rc2, out2 = sh(SCRIPTS / "evaluate.py", "--workspace", str(td), "--skill", "software/toy")
    ok2 = rc2 == 3 and "冻结" in out2
    return ok1 and ok2, f"冻结建档/篡改拦截 first={rc1} second={rc2}"


def case_t005(td: Path):
    """真实流程：候选评估前 agent 已预注入 gene → merge 去重，不重复追加。"""
    sk = make_ws(td)
    write_trace(sk)
    sh(SCRIPTS / "collect.py", "--workspace", str(td))
    seed_eval_runs(td, base=0.6, cand=0.8)
    (sk / "experience.md").write_text(
        "# experience\n\n- id: G-001\n  if: 执行 toy\n  then: 封面人脸+大字\n"
        "  because: EV-20261205-090000-r1\n  added_in: v0.1.1\n", encoding="utf-8")
    rc, out = merge_cmd(td, write_gene(td))
    exp = (sk / "experience.md").read_text(encoding="utf-8")
    ok = [rc == 0 and "去重" in out]
    ok.append(exp.count("- id: G-") == 1)
    ok.append(json.loads((sk / "manifest.json").read_text(encoding="utf-8"))["version"] == "0.1.1")
    ev_file = sk / "evidence" / "entries" / "EV-20261205-090000-r1.md"
    ok.append("verified: true" in ev_file.read_text(encoding="utf-8"))
    conn = sqlite3.connect(td / "data" / "scoreboard.sqlite")
    rows = conn.execute('SELECT version, test_score, "commit" FROM skill_version').fetchall()
    conn.close()
    ok.append(rows == [("0.1.1", 0.8, "")])
    return all(ok), f"merge 去重合入 {sum(ok)}/5"


def case_t006(td: Path):
    """无预注入的追加路径：merge 自建 G-001 写入 experience.md。"""
    sk = make_ws(td)
    write_trace(sk)
    sh(SCRIPTS / "collect.py", "--workspace", str(td))
    seed_eval_runs(td, base=0.6, cand=0.8)
    rc, out = merge_cmd(td, write_gene(td))
    exp = (sk / "experience.md").read_text(encoding="utf-8") if (sk / "experience.md").exists() else ""
    ok = [rc == 0]
    ok.append("id: G-001" in exp and "because: EV-20261205-090000-r1" in exp and exp.count("- id: G-") == 1)
    ok.append(json.loads((sk / "manifest.json").read_text(encoding="utf-8"))["version"] == "0.1.1")
    ev_file = sk / "evidence" / "entries" / "EV-20261205-090000-r1.md"
    ok.append("verified: true" in ev_file.read_text(encoding="utf-8"))
    return all(ok), f"merge 追加合入 {sum(ok)}/4"


HANDLERS = {"T-001": case_t001, "T-002": case_t002, "T-003": case_t003,
            "T-004": case_t004, "T-005": case_t005, "T-006": case_t006}


def main() -> int:
    global SCRIPTS
    if len(sys.argv) != 3:
        print(json.dumps({"passed": False, "detail": "用法：runner CASE.json SKILL_DIR"}, ensure_ascii=False))
        return 1
    case = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    SCRIPTS = Path(sys.argv[2]).resolve() / "scripts"
    handler = HANDLERS.get(case.get("id"))
    if handler is None:
        verdict = (False, f"未知考题 {case.get('id')}")
    else:
        with tempfile.TemporaryDirectory(prefix="wb-evolve-exam-") as t:
            try:
                verdict = handler(Path(t))
            except Exception as e:  # noqa: BLE001 — 考卷把异常也当判分依据
                verdict = (False, f"runner 异常：{e!r}")
    print(json.dumps({"passed": bool(verdict[0]), "score": 1.0 if verdict[0] else 0.0,
                      "detail": verdict[1]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
