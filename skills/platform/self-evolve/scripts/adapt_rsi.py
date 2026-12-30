#!/usr/bin/env python3
"""RSI → self-evolve adapter (phone-use fast-loop knowledge → trace/EV/gene proposal).

Reads agent-scoped phone-use RSI JSON:
  .agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/knowledge/{task,common,device}/*.json
and exports:
  1. append-only trace lines into target skill's evidence/traces/rsi-YYYY-MM-DD.jsonl
  2. runs self-evolve collect.py to create unverified EV draft entries
  3. writes a proposal JSON (candidates with if/then/because) for evaluate/merge

Default filter: confidence=stable only (use --include-candidates for candidates).
Target skill: entry.subskill -> hardware/phone-use/subskills/<subskill> when it
exists in the framework; otherwise hardware/phone-use.

This script NEVER edits SKILL.md/experience.md and never calls merge/evaluate;
experiments (frozen evals + retained-gain) remain a separate explicit step.

Usage:
  python3 scripts/adapt_rsi.py --workspace . --skill hardware/phone-use \
      --workspace-id niji --agent-id niji-phone [--include-candidates] [--all-agents]
      [--dry-run] [--out FILE]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

SCOPES = ("task", "common", "device")
_SAFE = re.compile(r"[^A-Za-z0-9_.-]+")


def _safe_scope(value: str, label: str) -> str:
    v = str(value or "").strip()
    if not v or len(v) > 80 or v in (".", "..") or "/" in v or "\\" in v or "\x00" in v:
        raise ValueError(f"invalid {label}: {value!r}")
    return v


def _scrub(text: str) -> str:
    s = str(text or "")
    s = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[email]", s)
    s = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "[phone]", s)
    s = re.sub(r"https?://\S+", "[url]", s)
    return re.sub(r"\s+", " ", s).strip()


def _entry_hash(entry: dict, wsid: str, agid: str) -> str:
    payload = json.dumps({
        "workspace_id": wsid, "agent_id": agid,
        "id": entry.get("id"), "subskill": entry.get("subskill"),
        "problem": entry.get("problem_l0"), "solution": entry.get("solution_l0"),
        "detail": entry.get("detail_l1"), "conditions": entry.get("conditions"),
    }, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]


def _run_id(entry: dict, wsid: str, agid: str) -> str:
    raw = f"rsi-{entry.get('id') or 'kb'}-{_entry_hash(entry, wsid, agid)}"
    return re.sub(r"[^A-Za-z0-9_-]+", "-", raw).strip("-")[:60]


def _ev_id(rec: dict) -> str:
    ts = common.parse_ts(rec.get("ts")) or common.now_local()
    raw = str(rec.get("run_id") or "")
    suffix = re.sub(r"[^A-Za-z0-9_-]+", "-", raw).strip("-")[:32] or "rsi"
    return f"EV-{ts:%Y%m%d-%H%M%S}-{suffix}"


def _target_skill(base_dir: Path, base_sid: str, entry: dict) -> tuple[Path, str]:
    sub = str(entry.get("subskill") or "").strip()
    if sub:
        cand = base_dir / "subskills" / sub
        if (cand / "SKILL.md").is_file() and (cand / "manifest.json").is_file():
            return cand, f"{base_sid}/subskills/{sub}"
    return base_dir, base_sid


def _source_dirs(ws: Path, base_rel: str, args, base_sid: str) -> list[tuple[Path, str, str]]:
    if args.source_dir:
        return [(Path(args.source_dir).expanduser().resolve(), args.workspace_id, args.agent_id)]
    root = common.data_dir(ws) / "skills" / base_rel / "agents"
    if args.all_agents:
        out: list[tuple[Path, str, str]] = []
        if root.is_dir():
            for wsdir in sorted(root.iterdir()):
                if not wsdir.is_dir():
                    continue
                for agdir in sorted(wsdir.iterdir()):
                    kdir = agdir / "knowledge"
                    if agdir.is_dir() and kdir.is_dir():
                        out.append((kdir, wsdir.name, agdir.name))
        return out
    return [(root / args.workspace_id / args.agent_id / "knowledge",
             args.workspace_id, args.agent_id)]


def _load_rsi_entries(kdir: Path) -> list[dict]:
    out: list[dict] = []
    for scope in SCOPES:
        d = kdir / scope
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, list):
                out.extend(e for e in data if isinstance(e, dict))
    return out


def _existing_traces(target_dir: Path) -> dict[str, tuple[Path, dict]]:
    found: dict[str, tuple[Path, dict]] = {}
    tdir = target_dir / "evidence" / "traces"
    if not tdir.is_dir():
        return found
    for f in sorted(tdir.glob("*.jsonl")):
        try:
            for ln in f.read_text(encoding="utf-8", errors="replace").splitlines():
                if not ln.strip():
                    continue
                rec = json.loads(ln)
                if isinstance(rec, dict) and rec.get("run_id"):
                    found[str(rec["run_id"])] = (f, rec)
        except (OSError, json.JSONDecodeError):
            continue
    return found


def _trace_record(entry: dict, wsid: str, agid: str, base_rel: str) -> dict:
    summary = _scrub(f"{entry.get('problem_l0', '')} ⇒ {entry.get('solution_l0', '')}")
    detail = _scrub(entry.get("detail_l1") or "")
    if detail:
        summary = f"{summary}；细节：{detail}"[:1500]
    return {
        "ts": common.now_iso(),
        "skill": base_rel,
        "action": "rsi-export",
        "harness": "workbench",
        "run_id": _run_id(entry, wsid, agid),
        "outcome": "done",
        "tokens": 0,
        "summary": summary,
        "artifacts": [],
        "rsi_id": entry.get("id"),
        "rsi_scope": entry.get("scope"),
        "subskill": entry.get("subskill"),
        "confidence": entry.get("confidence"),
        "verified_count": entry.get("verified_count"),
        "workspace_id": wsid,
        "agent_id": agid,
        "tags": entry.get("tags") or [],
        "conditions": entry.get("conditions") or {},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="adapt_rsi",
                                 description="phone-use RSI JSON → traces/EV/gene proposal")
    ap.add_argument("--workspace", help="工作台根目录（默认自动发现）")
    ap.add_argument("--skill", default="hardware/phone-use", help="基础技能 ID（默认 hardware/phone-use）")
    ap.add_argument("--workspace-id", default=os.environ.get("NIJI_MEMORY_WORKSPACE_ID") or "niji")
    ap.add_argument("--agent-id", default=os.environ.get("NIJI_MEMORY_AGENT_ID") or "niji-phone")
    ap.add_argument("--source-dir", help="覆盖 RSI knowledge 目录（测试/迁移用）")
    ap.add_argument("--all-agents", action="store_true", help="扫描所有 agents/<ws>/<agent>/knowledge")
    ap.add_argument("--include-candidates", action="store_true", help="同时导出 candidate（默认仅 stable）")
    ap.add_argument("--out", help="proposal 输出文件（默认 .agent/data/skills/platform/self-evolve/distill/...）")
    ap.add_argument("--dry-run", action="store_true", help="只报告，不写 trace/EV/proposal")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = ap.parse_args(argv)

    ws = common.find_workspace(args.workspace)
    try:
        wsid = _safe_scope(args.workspace_id, "workspace_id")
        agid = _safe_scope(args.agent_id, "agent_id")
    except ValueError as e:
        print(f"[error] {e}")
        return 1
    base_dir, err = common.pick_skill(ws, args.skill)
    if base_dir is None:
        print(f"[error] {err}")
        return 1
    base_sid = common.skill_id(base_dir, ws / "skills")
    base_rel = base_sid
    source_dirs = _source_dirs(ws, base_rel, args, base_sid)
    if not source_dirs:
        print(f"[warn] 未找到 RSI knowledge 目录（skill={base_rel} ws={wsid} agent={agid}）")

    selected: list[tuple[dict, Path, str, str, str]] = []
    skipped = 0
    for kdir, src_ws, src_ag in source_dirs:
        for e in _load_rsi_entries(kdir):
            if e.get("status") == "expired":
                skipped += 1
                continue
            conf = str(e.get("confidence") or "candidate")
            if not args.include_candidates and conf != "stable":
                skipped += 1
                continue
            if not str(e.get("problem_l0") or "").strip() or not str(e.get("solution_l0") or "").strip():
                skipped += 1
                continue
            target_dir, target_sid = _target_skill(base_dir, base_sid, e)
            selected.append((e, target_dir, target_sid, src_ws, src_ag))

    # Prepare/appends traces per target.
    traces_written = 0
    target_ev_ids: dict[str, dict[str, str]] = {}  # target_sid -> run_id -> ev_id
    target_dirs: dict[str, Path] = {}
    prepared: list[dict] = []
    for entry, target_dir, target_sid, src_ws, src_ag in selected:
        rec = _trace_record(entry, src_ws, src_ag, base_rel)
        run_id = rec["run_id"]
        ev_id = _ev_id(rec)
        target_dirs[target_sid] = target_dir
        existing = _existing_traces(target_dir)
        if run_id in existing:
            tf, old_rec = existing[run_id]
            ev_id = _ev_id(old_rec)
        elif not args.dry_run:
            tf = target_dir / "evidence" / "traces" / f"rsi-{datetime.now():%Y-%m-%d}.jsonl"
            tf.parent.mkdir(parents=True, exist_ok=True)
            with tf.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            traces_written += 1
        else:
            tf = target_dir / "evidence" / "traces" / f"rsi-{datetime.now():%Y-%m-%d}.jsonl"
        target_ev_ids.setdefault(target_sid, {})[run_id] = ev_id
        prepared.append({
            "entry": entry, "target_dir": target_dir, "target_sid": target_sid,
            "workspace_id": src_ws, "agent_id": src_ag, "trace_file": tf,
            "run_id": run_id, "ev_id": ev_id, "record": rec,
        })

    # Run collect.py for touched targets so EV drafts exist (unless dry-run).
    collect_path = Path(__file__).resolve().with_name("collect.py")
    collect_notes: list[str] = []
    if not args.dry_run:
        for target_sid in sorted(target_dirs):
            try:
                cp = subprocess.run(
                    [sys.executable, str(collect_path), "--workspace", str(ws),
                     "--skill", target_sid],
                    capture_output=True, text=True, timeout=120)
                lines = (cp.stdout or cp.stderr or "").strip().splitlines()
                collect_notes.append(lines[-1] if lines else f"collect rc={cp.returncode}")
                if cp.returncode != 0:
                    print(f"[warn] collect 失败 target={target_sid}: {(cp.stderr or cp.stdout)[-300:]}")
            except Exception as e:  # noqa: BLE001
                collect_notes.append(f"{type(e).__name__}: {e}")

    # Build proposal candidates from trace/EV pairs.
    ev_cache: dict[str, dict[str, dict]] = {}
    candidates: list[dict] = []
    missing_ev = 0
    for item in prepared:
        target_dir, target_sid = item["target_dir"], item["target_sid"]
        if target_sid not in ev_cache:
            ev_cache[target_sid] = {str(x["meta"].get("id")): x for x in common.load_entries(target_dir)}
        ev = ev_cache[target_sid].get(item["ev_id"])
        if ev is None:
            missing_ev += 1
            if args.dry_run:
                pass
            else:
                continue
        entry = item["entry"]
        candidates.append({
            "skill": target_sid,
            "kind": "success-pattern",
            "if": _scrub(entry.get("problem_l0") or "")[:400],
            "then": _scrub(entry.get("solution_l0") or "")[:600],
            "because": [item["ev_id"]],
            "samples": [item["record"]["summary"][:300]],
            "support": 1,
            "confidence": round(min(1.0, max(0.1, (int(entry.get("verified_count") or 0) + 1) / 3)), 2),
            "tags": entry.get("tags") or [],
            "rsi_id": entry.get("id"),
            "rsi_scope": entry.get("scope"),
            "subskill": entry.get("subskill"),
            "conditions": entry.get("conditions") or {},
            "workspace_id": item["workspace_id"],
            "agent_id": item["agent_id"],
            "trace": str(item["trace_file"].relative_to(target_dir)) if item["trace_file"].exists() else "",
        })

    proposal = {
        "generated": common.now_iso(),
        "workspace": str(ws),
        "source": {
            "kind": "phone_rsi", "skill": base_rel,
            "workspace_id": wsid, "agent_id": agid,
            "all_agents": bool(args.all_agents),
            "include_candidates": bool(args.include_candidates),
            "source_dirs": [str(p) for p, _, _ in source_dirs],
        },
        "stats": {
            "scanned_dirs": len(source_dirs), "selected": len(selected), "skipped": skipped,
            "traces_written": traces_written, "candidates": len(candidates),
            "missing_ev": missing_ev,
        },
        "candidates": candidates,
    }
    out_path: Path | None = None
    if not args.dry_run and candidates:
        if args.out:
            out_path = Path(args.out).expanduser().resolve()
        else:
            tag = f"{base_rel.replace('/', '-')}-{wsid}-{agid}" if not args.all_agents else f"{base_rel.replace('/', '-')}-all"
            out_path = common.data_dir(ws) / "skills" / "platform" / "self-evolve" / "distill" / f"rsi-{tag}.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(proposal, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    summary = {
        "ok": True,
        "dry_run": bool(args.dry_run),
        "skill": base_rel,
        "stats": proposal["stats"],
        "proposal": str(out_path) if out_path else "",
        "collect": collect_notes,
    }
    if candidates:
        summary["targets"] = sorted({c["skill"] for c in candidates})
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        st = proposal["stats"]
        print(f"[rsi→evolve] skill={base_rel} dirs={st['scanned_dirs']} selected={st['selected']} "
              f"skipped={st['skipped']} traces_written={st['traces_written']} "
              f"candidates={st['candidates']} missing_ev={st['missing_ev']}"
              + (" (dry-run)" if args.dry_run else ""))
        if out_path:
            print(f"proposal: {out_path}")
        for note in collect_notes:
            print(f"collect: {note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
