#!/usr/bin/env python3
"""auto-evolve 事件门禁（P0-2 调度层）：决定每次定时 tick 是否值得调用 LLM。

背景：auto-evolve 改为每小时触发后，不能每次无脑起 `claude -p`。本脚本在 fetch 之后比较
状态文件 `.agent/data/auto-evolve.last-seen` 与 `origin/main` 的 PROGRESS.md：
  - skip：SHA 未变、无新增/变更的可自动推进未勾选待办、无显式需求标记 → 不拉取不调 LLM
  - sync：有新提交但仅是代码/文档同步，没有新增可自动推进待办 → 只 pull --ff-only 并记录
  - run ：发现新增/变更的可自动推进 `- [ ]` 待办、显式需求标记或 request 文件 → 拉取并调 LLM

可自动推进判据：PROGRESS.md 中未勾选 `- [ ]` 行；排除带 `[manual]` / `[需用户]` / `[需设备]`
或含「需用户确认 / 待用户 / 实机回归 / 实机验证 / 手动安装」等人工依赖关键字的条目。
显式需求标记：PROGRESS.md 中 `auto-evolve-request` 或 `<!-- auto-evolve: run -->`；
以及运行时文件 `.agent/data/auto-evolve.request`（touch 即强制触发一次，tick 完成后删除）。

用法：
  python3 scripts/auto_evolve_gate.py check --repo REPO [--state FILE] [--request-file FILE]
  python3 scripts/auto_evolve_gate.py record --repo REPO [--state FILE] [--action run] [--result ok]
  python3 scripts/auto_evolve_gate.py selftest
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_STATE = REPO / ".agent" / "data" / "auto-evolve.last-seen"
DEFAULT_REQUEST = REPO / ".agent" / "data" / "auto-evolve.request"

_UNCHECKED_RE = re.compile(r"^\s*-\s*\[\s\]\s+(.*\S)\s*$")
_MARKER_RE = re.compile(r"(auto-evolve-request|<!--\s*auto-evolve:\s*run\s*-->)")
# 依赖用户/凭证/手机实机的条目标记（不触发 LLM）
_NON_AUTO_TAGS = ("[manual]", "[需用户]", "[需设备]", "[no-auto]")
_NON_AUTO_KEYWORDS = (
    "需用户确认", "待用户", "用户确认", "实机回归", "实机验证", "手动安装",
)


def parse_progress(text: str) -> tuple[list[str], list[str]]:
    """从 PROGRESS.md 文本提取 (可自动推进未勾选待办, 显式需求标记)。"""
    todos: list[str] = []
    markers: list[str] = []
    for raw in text.splitlines():
        m = _UNCHECKED_RE.match(raw)
        if m:
            line = re.sub(r"\s+", " ", m.group(1)).strip()
            low = line.lower()
            if any(tag in low for tag in _NON_AUTO_TAGS):
                continue
            if any(kw in line for kw in _NON_AUTO_KEYWORDS):
                continue
            if line not in todos:
                todos.append(line)
        if _MARKER_RE.search(raw):
            mk = re.sub(r"\s+", " ", raw).strip()
            if mk not in markers:
                markers.append(mk)
    return sorted(todos), sorted(markers)


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def decide(state: dict | None, cur_sha: str, todos: list[str], markers: list[str],
           request_pending: bool = False) -> tuple[str, str]:
    """纯函数：返回 (action, reason)。action ∈ skip/sync/run。"""
    if request_pending:
        return "run", "explicit request file present"
    if not state:
        if todos or markers:
            return "run", f"baseline: {len(todos)} actionable todo(s), {len(markers)} marker(s)"
        return "sync", "baseline: no actionable todo"
    old_sha = str(state.get("sha") or "")
    old_todos = set(state.get("todos") or [])
    old_markers = set(state.get("markers") or [])
    new_todos = [t for t in todos if t not in old_todos]
    new_markers = [m for m in markers if m not in old_markers]
    if new_todos or new_markers:
        parts = []
        if new_todos:
            parts.append(f"{len(new_todos)} new/changed todo(s)")
        if new_markers:
            parts.append(f"{len(new_markers)} new marker(s)")
        return "run", ", ".join(parts)
    if cur_sha and cur_sha != old_sha:
        return "sync", f"new commits {old_sha[:10]}..{cur_sha[:10]} without actionable todo"
    return "skip", "no new commits and no actionable todo changes"


def load_state(path: Path) -> dict:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _git(repo: Path, *args: str, timeout: float = 15) -> str:
    p = subprocess.run(["git", *args], cwd=str(repo), capture_output=True,
                       text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {p.stderr.strip()[:200]}")
    return p.stdout


def _resolve_ref(repo: Path) -> str:
    try:
        return _git(repo, "rev-parse", "origin/main").strip()
    except Exception:
        return _git(repo, "rev-parse", "HEAD").strip()


def _progress_at(repo: Path, sha: str) -> str:
    try:
        return _git(repo, "show", f"{sha}:PROGRESS.md")
    except Exception:
        p = repo / "PROGRESS.md"
        return p.read_text(encoding="utf-8") if p.exists() else ""


def cmd_check(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    state_path = Path(args.state) if args.state else repo / ".agent/data/auto-evolve.last-seen"
    request_file = (Path(args.request_file) if args.request_file
                    else repo / ".agent/data/auto-evolve.request")
    cur_sha = _resolve_ref(repo)
    todos, markers = parse_progress(_progress_at(repo, cur_sha))
    state = load_state(state_path)
    action, reason = decide(state, cur_sha, todos, markers, request_pending=request_file.exists())
    # 第一行动作、第二行原因（shell 用 head/sed 读取），--json 给测试/调试
    if args.json:
        print(json.dumps({"action": action, "reason": reason, "sha": cur_sha,
                          "todos": todos, "markers": markers}, ensure_ascii=False))
    else:
        print(action)
        print(reason.replace("\n", " "))
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    state_path = Path(args.state) if args.state else repo / ".agent/data/auto-evolve.last-seen"
    sha = args.sha or _git(repo, "rev-parse", "HEAD").strip()
    todos, markers = parse_progress(_progress_at(repo, sha))
    state = load_state(state_path)
    state.update({
        "sha": sha,
        "todos": todos,
        "markers": markers,
        "updated_at": _now_iso(),
        "last_action": args.action,
        "last_result": args.result,
        "last_reason": args.reason or "",
    })
    state["history"] = (state.get("history") or [])[-9:] + [{
        "at": state["updated_at"], "sha": sha[:12],
        "action": args.action, "result": args.result,
    }]
    save_state(state_path, state)
    print(f"recorded {action if (action := args.action) else '?'} sha={sha[:12]} "
          f"todos={len(todos)} markers={len(markers)}")
    return 0


def selftest() -> int:
    fails = 0

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal fails
        if not cond:
            fails += 1
        print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" — {detail}" if detail and not cond else ""))

    text = "\n".join([
        "# P",
        "- [x] done item",
        "- [ ]   **P0-1** do bridge thing",
        "- [ ] [需用户] github private confirm",
        "- [ ] 实机回归验证手机端",
        "- [ ] normal auto todo <!-- auto-evolve-request: please -->",
        "note auto-evolve-request",
    ])
    todos, markers = parse_progress(text)
    check("parse skips checked/manual/user/device", todos == [
        "**P0-1** do bridge thing",
        "normal auto todo <!-- auto-evolve-request: please -->",
    ], str(todos))
    check("parse extracts markers", len(markers) == 2, str(markers))

    a, _ = decide(None, "aaa", todos, markers)
    check("baseline with todos → run", a == "run", a)
    a, _ = decide(None, "aaa", [], [])
    check("baseline empty → sync", a == "sync", a)
    st = {"sha": "aaa", "todos": todos, "markers": markers}
    a, _ = decide(st, "aaa", todos, markers)
    check("same sha same todos → skip", a == "skip", a)
    a, _ = decide(st, "bbb", todos, markers)
    check("new sha no todo change → sync", a == "sync", a)
    a, _ = decide(st, "bbb", todos + ["new auto todo"], markers)
    check("new sha new todo → run", a == "run", a)
    a, _ = decide(st, "bbb", todos[1:], markers)
    check("todo checked off only → sync", a == "sync", a)
    a, _ = decide(st, "aaa", todos, markers + ["new marker"])
    check("new marker → run", a == "run", a)
    a, _ = decide(st, "aaa", todos, markers, request_pending=True)
    check("request file → run", a == "run", a)
    # 文件级 persist
    with tempfile.TemporaryDirectory() as td:
        sp = Path(td) / "state.json"
        save_state(sp, st)
        check("state roundtrip", load_state(sp)["sha"] == "aaa")
    print(f"auto_evolve_gate selftest: {'PASS' if fails == 0 else f'{fails} FAIL'}")
    return 1 if fails else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    pc = sub.add_parser("check")
    pc.add_argument("--repo", default=str(REPO))
    pc.add_argument("--state")
    pc.add_argument("--request-file")
    pc.add_argument("--json", action="store_true")
    pr = sub.add_parser("record")
    pr.add_argument("--repo", default=str(REPO))
    pr.add_argument("--state")
    pr.add_argument("--sha")
    pr.add_argument("--action", default="run")
    pr.add_argument("--result", default="ok")
    pr.add_argument("--reason", default="")
    sub.add_parser("selftest")
    args = ap.parse_args(argv)
    if args.cmd == "check":
        return cmd_check(args)
    if args.cmd == "record":
        return cmd_record(args)
    if args.cmd == "selftest":
        return selftest()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
