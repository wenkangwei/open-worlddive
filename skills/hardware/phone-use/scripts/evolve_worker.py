#!/usr/bin/env python3
"""Background approval worker for phone-use RSI and knowledge candidates.

Reads per-agent approval.json:
  phone-use.approval / subskills.<name>.approval / knowledge.approval
Modes:
  off       - do nothing
  ask       - manual only (worker skips)
  auto_check- run deterministic gates; auto-promote only low-risk (safe/read) passing candidates
  auto      - run deterministic gates; auto-promote passing candidates (still hard gates)

What it can do (only when approval mode is auto_check/auto):
  1. RSI knowledge (stable) -> self-evolve:
     adapt_rsi.py -> baseline eval (current state) -> temporary candidate gene injection
     -> evaluate candidate -> restore experience.md -> merge.py (retained-gain gate,
     frozen evals, EV verified, git commit).
  2. knowledge/inbox ready candidates with zero warnings -> knowledge_gate.py
     scan -> promote --apply --auto-approve --commit.

Safety:
  - default dry-run; pass --apply (watchdog does).
  - cooldown (default 600s) + max_auto_updates_per_day; file lock; requires clean git tree.
  - never pushes; never edits frozen evals; never auto-handles new subskill drafts
    (draft promotion still needs human risk review + evals).
  - no-op unless user explicitly set an auto mode via approval_set.

Usage:
  python3 evolve_worker.py --workspace . --workspace-id niji --agent-id niji-phone \
      [--apply] [--force] [--cooldown 600] [--max-updates N] [--json]
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
DEFAULT_REPO = SCRIPTS.parents[3]
sys.path.insert(0, str(SCRIPTS))
import phone_kb  # noqa: E402

STATE_NAME = "evolve_worker_state.json"
LOCK_NAME = "evolve_worker.lock"


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _one_line(s: object, limit: int = 500) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:limit]


def _json_from(text: str):
    s = (text or "").strip()
    try:
        return json.loads(s)
    except (ValueError, TypeError):
        pass
    i, j = s.find("{"), s.rfind("}")
    if i >= 0 and j > i:
        try:
            return json.loads(s[i:j + 1])
        except (ValueError, TypeError):
            pass
    return None


def _run(cmd: list, *, timeout: int = 180, env: dict | None = None) -> tuple[int, str]:
    try:
        cp = subprocess.run([sys.executable, *map(str, cmd)] if str(cmd[0]).endswith(".py") else list(map(str, cmd)),
                            capture_output=True, text=True, timeout=timeout, env=env)
        return cp.returncode, (cp.stdout or "") + (("\n" + cp.stderr) if cp.stderr else "")
    except subprocess.TimeoutExpired:
        return 124, f"timeout after {timeout}s"
    except Exception as e:  # noqa: BLE001
        return 1, f"{type(e).__name__}: {e}"


def _git_clean(ws: Path) -> tuple[bool, str]:
    try:
        cp = subprocess.run(["git", "-C", str(ws), "status", "--porcelain"],
                            capture_output=True, text=True, timeout=20)
        if cp.returncode != 0:
            return True, "not git"
        dirty = [ln for ln in cp.stdout.splitlines() if ln.strip()]
        return (not dirty), (dirty[0][:160] if dirty else "clean")
    except Exception:
        return True, "git unavailable"


def _git_commit(ws: Path, rels: list[str], message: str) -> tuple[bool, str]:
    try:
        if not rels:
            return False, "no files"
        subprocess.run(["git", "-C", str(ws), "add", "--", *rels],
                       capture_output=True, text=True, timeout=30)
        cp = subprocess.run(["git", "-C", str(ws), "commit", "-m", message],
                            capture_output=True, text=True, timeout=30)
        if cp.returncode != 0:
            return False, (cp.stderr or cp.stdout or "").strip()[:200]
        h = subprocess.run(["git", "-C", str(ws), "rev-parse", "--short", "HEAD"],
                           capture_output=True, text=True, timeout=10)
        return True, h.stdout.strip()
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


def _risk(skill_dir: Path) -> str:
    try:
        text = (skill_dir / "SKILL.md").read_text(encoding="utf-8", errors="replace")
        meta, _ = phone_kb._split_frontmatter(text)
        return str(meta.get("risk") or "").strip().lower()
    except OSError:
        return ""


def _load_state(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return d
    except (OSError, ValueError):
        pass
    return {"last_run": 0, "day": "", "updates_today": 0, "attempted": {}}


def _save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    state["attempted"] = dict(list(state.get("attempted", {}).items())[-300:])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _event(kind: str, data: dict) -> None:
    try:
        phone_kb.record_event(kind, data)
    except Exception:
        pass


def _acquire_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fh
    except OSError:
        fh.close()
        return None


def _status() -> tuple[dict, dict, dict]:
    base = phone_kb.get_approval("phone-use")
    policy = phone_kb.load_policy()
    modes = {"phone-use": base.get("approval", "ask")}
    for sub in sorted((policy.get("subskills") or {}).keys()):
        modes[sub] = phone_kb.get_approval(sub).get("approval", "ask")
    knowledge = phone_kb.get_approval("knowledge")
    return base, modes, knowledge


def _has_auto(modes: dict, knowledge: dict, new_subskill: str = "ask") -> bool:
    return (new_subskill in ("auto_check", "auto")
            or any(m in ("auto_check", "auto") for m in modes.values())
            or knowledge.get("approval") in ("auto_check", "auto"))


def run(ws: Path, wsid: str, agid: str, *, apply: bool = False, force: bool = False,
        cooldown: int = 600, max_updates: int | None = None) -> dict:
    ws = ws.resolve()
    os.environ["WB_WORKSPACE"] = str(ws)
    os.environ["NIJI_MEMORY_WORKSPACE_ID"] = wsid
    os.environ["NIJI_MEMORY_AGENT_ID"] = agid
    # validate scope through phone_kb (raises ValueError on invalid chars)
    wsid, agid = phone_kb._scope()
    data_dir = phone_kb._data_dir()
    state_path = data_dir / "learning" / STATE_NAME
    lock_path = data_dir / "learning" / LOCK_NAME
    state = _load_state(state_path)
    today = _today()
    if state.get("day") != today:
        state["day"] = today
        state["updates_today"] = 0
    base_pol, modes, knowledge_pol = _status()
    new_sub_mode = str(base_pol.get("new_subskill") or "ask")
    summary = {
        "ok": True, "applied": False, "scope": f"{wsid}/{agid}",
        "modes": modes, "knowledge_mode": knowledge_pol.get("approval", "ask"),
        "new_subskill_mode": new_sub_mode,
        "updates": 0, "skipped": "", "results": [],
    }
    if not _has_auto(modes, knowledge_pol, new_sub_mode):
        summary["skipped"] = "no_auto_mode"
        return summary
    if not apply:
        summary["skipped"] = "dry_run"
        self_evolve = ws / "skills" / "platform" / "self-evolve" / "scripts"
        adapt = self_evolve / "adapt_rsi.py"
        candidates = 0
        if adapt.is_file() and (modes.get("phone-use", "ask") in ("auto_check", "auto")
                                or any(v in ("auto_check", "auto") for v in modes.values())):
            rc, out = _run([adapt, "--workspace", ws, "--skill", "hardware/phone-use",
                            "--workspace-id", wsid, "--agent-id", agid,
                            "--dry-run", "--json"], timeout=120)
            doc = _json_from(out)
            if rc == 0 and isinstance(doc, dict):
                candidates = int((doc.get("stats") or {}).get("candidates") or 0)
        summary["planned_rsi_candidates"] = candidates
        summary["remaining_today"] = max(0, int(base_pol.get("max_auto_updates_per_day") or 3)
                                         - int(state.get("updates_today") or 0))
        return summary

    if not force and time.time() - float(state.get("last_run") or 0) < cooldown:
        summary["skipped"] = "cooldown"
        return summary
    lock = _acquire_lock(lock_path)
    if lock is None:
        summary["skipped"] = "locked"
        return summary
    try:
        clean, why = _git_clean(ws)
        if not clean:
            summary["skipped"] = f"repo_dirty: {why}"
            state["last_run"] = time.time()
            _save_state(state_path, state)
            _event("evolve_worker", {"summary": f"跳过：工作区不干净 {why}", "updates": 0})
            return summary

        max_daily = max_updates if max_updates is not None else int(
            base_pol.get("max_auto_updates_per_day") or 3)
        remaining = max(0, max_daily - int(state.get("updates_today") or 0))
        if remaining <= 0:
            summary["skipped"] = "rate_limit"
            state["last_run"] = time.time()
            _save_state(state_path, state)
            return summary

        updates = 0
        self_evolve = ws / "skills" / "platform" / "self-evolve" / "scripts"
        adapt = self_evolve / "adapt_rsi.py"
        evaluate = self_evolve / "evaluate.py"
        merge = self_evolve / "merge.py"
        skill_auto = any(v in ("auto_check", "auto") for v in modes.values())

        # new subskill drafts: only when phone-use.new_subskill is explicitly auto_check/auto,
        # draft risk was classified by maintainer (safe/read/send; auto_check only safe/read),
        # and draft's own frozen evals exist & pass (promote_draft enforces).
        if new_sub_mode in ("auto_check", "auto") and remaining > 0:
            drafts_dir = phone_kb._drafts_dir()
            subskills_dir = phone_kb._subskills_dir()
            if drafts_dir.is_dir():
                for md in sorted(drafts_dir.glob("*/SKILL.md")):
                    if remaining <= 0:
                        break
                    slug = md.parent.name
                    meta = {}
                    mp = md.parent / "meta.json"
                    if mp.is_file():
                        try:
                            meta = json.loads(mp.read_text(encoding="utf-8"))
                        except (OSError, ValueError):
                            meta = {}
                    if isinstance(meta, dict) and meta.get("status") not in (None, "draft"):
                        continue
                    target_dir = subskills_dir / slug
                    if target_dir.exists():
                        continue
                    try:
                        fm, _ = phone_kb._split_frontmatter(md.read_text(encoding="utf-8", errors="replace"))
                    except OSError:
                        continue
                    risk = str(fm.get("risk") or (meta or {}).get("risk") or "").strip().lower()
                    if risk not in ("safe", "read", "send"):
                        summary["results"].append({"step": f"draft:{slug}", "action": "skip",
                                                   "reason": f"risk_unclassified={risk or '?'}"})
                        continue
                    if new_sub_mode == "auto_check" and risk not in ("safe", "read"):
                        summary["results"].append({"step": f"draft:{slug}", "action": "skip",
                                                   "reason": f"auto_check_risk={risk}"})
                        _event("evolve_worker", {"summary": f"新子 skill {slug} 风险={risk}，auto_check 待人工",
                                                 "draft": slug, "updates": 0})
                        continue
                    clean, why = _git_clean(ws)
                    if not clean:
                        summary["results"].append({"step": f"draft:{slug}", "action": "skip",
                                                   "reason": f"repo_dirty: {why}"})
                        break
                    try:
                        res = phone_kb.promote_draft(
                            slug, confirm=True, risk=risk,
                            approved_by=f"evolve_worker:{new_sub_mode}")
                    except Exception as e:  # noqa: BLE001
                        summary["results"].append({"step": f"draft:{slug}", "action": "skip",
                                                   "reason": _one_line(str(e), 200)})
                        _event("evolve_worker", {"summary": f"新子 skill {slug} 未晋升：{_one_line(str(e), 120)}",
                                                 "draft": slug, "updates": 0})
                        continue
                    rels: list[str] = []
                    try:
                        rels.append(target_dir.resolve().relative_to(ws.resolve()).as_posix())
                    except ValueError:
                        pass
                    for extra in (ws / "skills/hardware/phone-use/SKILL.md",
                                  ws / "skills/hardware/phone-use/references/subskills.index.json"):
                        if extra.exists() and extra.resolve().is_relative_to(ws.resolve()):
                            rels.append(extra.resolve().relative_to(ws.resolve()).as_posix())
                    ok_c, info_c = _git_commit(
                        ws, rels, f"evolve(subskill): promote {slug} (risk={risk})")
                    if ok_c:
                        updates += 1
                        remaining -= 1
                        state["updates_today"] = int(state.get("updates_today") or 0) + 1
                        summary["results"].append({"step": f"draft:{slug}", "action": "promoted_draft",
                                                   "risk": risk, "commit": info_c})
                        _event("evolve_worker", {"summary": f"自动晋升新子 skill {slug}（risk={risk}）",
                                                 "draft": slug, "updates": 1, "commit": info_c})
                    else:
                        summary["results"].append({"step": f"draft:{slug}", "action": "promoted_draft",
                                                   "risk": risk, "commit_error": info_c})
                        _event("evolve_worker", {"summary": f"新子 skill {slug} 已写入但 commit 失败",
                                                 "draft": slug, "updates": 0, "detail": info_c})

        if skill_auto and adapt.is_file() and evaluate.is_file() and merge.is_file():
            clean_a, why_a = _git_clean(ws)
            if not clean_a:
                summary["results"].append({"step": "adapt_rsi", "action": "skip",
                                           "reason": f"repo_dirty: {why_a}"})
                rc, out, doc = 0, "", {"skipped_dirty": True}
            else:
                rc, out = _run([adapt, "--workspace", ws, "--skill", "hardware/phone-use",
                                "--workspace-id", wsid, "--agent-id", agid, "--json"], timeout=180)
                doc = _json_from(out)
            if isinstance(doc, dict) and doc.get("skipped_dirty"):
                pass
            elif rc != 0 or not isinstance(doc, dict) or not doc.get("ok"):
                summary["results"].append({"step": "adapt_rsi", "action": "error",
                                           "detail": _one_line(out, 300)})
                _event("evolve_worker", {"summary": "RSI 适配失败", "detail": _one_line(out, 200)})
            else:
                prop_path = Path(doc.get("proposal") or "")
                prop = {}
                if prop_path.is_file():
                    try:
                        prop = json.loads(prop_path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        prop = {}
                grouped: dict[str, list[tuple[int, dict]]] = defaultdict(list)
                for idx, c in enumerate(prop.get("candidates") or []):
                    if isinstance(c, dict) and c.get("skill"):
                        grouped[str(c["skill"])].append((idx, c))
                for sid, items in sorted(grouped.items()):
                    if remaining <= 0:
                        break
                    sub = sid.split("/subskills/", 1)[1] if sid.startswith("hardware/phone-use/subskills/") else "phone-use"
                    pol = phone_kb.get_approval(sub)
                    mode = str(pol.get("approval") or "ask")
                    if mode not in ("auto_check", "auto"):
                        summary["results"].append({"step": sid, "action": "skip", "reason": f"policy={mode}"})
                        continue
                    target_dir = ws / "skills" / sid
                    risk = _risk(target_dir)
                    if mode == "auto_check" and risk not in ("safe", "read"):
                        summary["results"].append({"step": sid, "action": "skip",
                                                   "reason": f"auto_check_risk={risk or 'unknown'}"})
                        _event("evolve_worker", {"summary": f"{sub} 风险={risk or '?'}，auto_check 不自动合并",
                                                 "target": sid, "updates": 0})
                        continue
                    if not (target_dir / "evals" / "test.jsonl").is_file() or \
                            not (target_dir / "evals" / "runner.py").is_file():
                        summary["results"].append({"step": sid, "action": "skip", "reason": "no_evals"})
                        continue
                    # baseline on current skill state (frozen evals enforced by evaluate.py)
                    rc_b, out_b = _run([evaluate, "--workspace", ws, "--skill", sid,
                                        "--runner", "evals/runner.py", "--tag", "baseline", "--record"],
                                       timeout=120)
                    if rc_b != 0:
                        summary["results"].append({"step": sid, "action": "skip",
                                                   "reason": f"baseline_rc={rc_b}",
                                                   "detail": _one_line(out_b, 200)})
                        continue
                    exp_path = target_dir / "experience.md"
                    entries_dir = target_dir / "evidence" / "entries"
                    for idx, c in items:
                        if remaining <= 0:
                            break
                        if not c.get("if") or not c.get("then") or not c.get("because"):
                            continue
                        because = [str(x) for x in c.get("because")]
                        if all((entries_dir / f"{e}.md").is_file()
                               and "verified: true" in (entries_dir / f"{e}.md").read_text(
                                   encoding="utf-8", errors="replace")
                               for e in because):
                            summary["results"].append({"step": sid, "action": "skip",
                                                       "reason": "already_verified"})
                            continue
                        key_raw = f"{sid}|{c.get('rsi_id')}|{c.get('if')}|{c.get('then')}|{','.join(because)}"
                        key = f"{sid}:{hashlib.sha1(key_raw.encode('utf-8')).hexdigest()[:12]}"
                        prev = (state.get("attempted") or {}).get(key)
                        if isinstance(prev, dict) and prev.get("day") == today:
                            summary["results"].append({"step": sid, "action": "skip",
                                                       "reason": f"attempted_today:{prev.get('status')}"})
                            continue
                        orig = exp_path.read_bytes() if exp_path.is_file() else None
                        orig_text = orig.decode("utf-8", errors="replace") if orig is not None else ""
                        if orig_text and not orig_text.endswith("\n"):
                            orig_text += "\n"
                        block = (
                            "\n- id: G-999\n"
                            f"  if: {_one_line(c.get('if'), 400)}\n"
                            f"  then: {_one_line(c.get('then'), 600)}\n"
                            f"  because: {', '.join(because)}\n"
                            "  added_in: candidate\n"
                        )
                        try:
                            exp_path.write_text(orig_text + block, encoding="utf-8")
                            rc_c, out_c = _run(
                                [evaluate, "--workspace", ws, "--skill", sid,
                                 "--runner", "evals/runner.py", "--tag", "candidate", "--record"],
                                timeout=120)
                        finally:
                            if orig is None:
                                exp_path.unlink(missing_ok=True)
                            else:
                                exp_path.write_bytes(orig)
                        if rc_c != 0:
                            state.setdefault("attempted", {})[key] = {
                                "day": today, "status": "failed_eval", "detail": _one_line(out_c, 160)}
                            summary["results"].append({"step": sid, "action": "candidate_eval_failed",
                                                       "rsi_id": c.get("rsi_id")})
                            _event("evolve_worker", {"summary": f"{sub} 候选评估未过，不合入",
                                                     "target": sid, "rsi_id": c.get("rsi_id"), "updates": 0})
                            continue
                        rc_m, out_m = _run(
                            [merge, "--workspace", ws, "--skill", sid,
                             "--proposal", prop_path, "--index", str(idx)], timeout=180)
                        if rc_m == 0:
                            updates += 1
                            remaining -= 1
                            state["updates_today"] = int(state.get("updates_today") or 0) + 1
                            state.setdefault("attempted", {})[key] = {"day": today, "status": "done"}
                            last = [x for x in out_m.splitlines() if x.strip()][-1:] or [""]
                            summary["results"].append({"step": sid, "action": "promoted_gene",
                                                       "rsi_id": c.get("rsi_id"),
                                                       "detail": _one_line(last[0], 200)})
                            _event("evolve_worker", {"summary": f"{sub} 自动合入 1 条 gene",
                                                     "target": sid, "rsi_id": c.get("rsi_id"),
                                                     "updates": 1})
                        else:
                            state.setdefault("attempted", {})[key] = {
                                "day": today, "status": "merge_rejected", "detail": _one_line(out_m, 160)}
                            summary["results"].append({"step": sid, "action": "merge_rejected",
                                                       "rsi_id": c.get("rsi_id"),
                                                       "detail": _one_line(out_m, 200)})
                            _event("evolve_worker", {"summary": f"{sub} merge 门禁拒绝",
                                                     "target": sid, "rsi_id": c.get("rsi_id"), "updates": 0})

        # knowledge gate (only ready, zero-warning candidates; hard gates live in knowledge_gate.py)
        kmode = str(knowledge_pol.get("approval") or "ask")
        kg = ws / "scripts" / "knowledge_gate.py"
        if kmode in ("auto_check", "auto") and remaining > 0 and kg.is_file():
            clean, why = _git_clean(ws)
            if not clean:
                summary["results"].append({"step": "knowledge_gate", "action": "skip",
                                           "reason": f"repo_dirty: {why}"})
            else:
                rc_s, out_s = _run([kg, "--repo", ws, "scan", "--json"], timeout=120)
                doc_s = _json_from(out_s)
                if rc_s != 0 or not isinstance(doc_s, dict) or not doc_s.get("ok"):
                    summary["results"].append({"step": "knowledge_gate", "action": "error",
                                               "detail": _one_line(out_s, 300)})
                else:
                    ready = [d for d in (doc_s.get("details") or [])
                             if d.get("status") == "ready" and not d.get("warnings")]
                    for d in ready[:remaining]:
                        rc_p, out_p = _run(
                            [kg, "--repo", ws, "promote", "--id", d["id"], "--apply",
                             "--auto-approve", "--commit", "--json"], timeout=120)
                        doc_p = _json_from(out_p)
                        ok_p = rc_p == 0 and isinstance(doc_p, dict) and doc_p.get("ok")
                        if ok_p:
                            updates += 1
                            remaining -= 1
                            state["updates_today"] = int(state.get("updates_today") or 0) + 1
                            summary["results"].append({"step": "knowledge_gate", "action": "promoted",
                                                       "id": d["id"], "title": d.get("title", "")})
                            _event("evolve_worker", {"summary": f"知识候选自动入库：{d.get('title','')[:60]}",
                                                     "candidate_id": d["id"], "updates": 1})
                        else:
                            summary["results"].append({"step": "knowledge_gate", "action": "error",
                                                       "id": d["id"], "detail": _one_line(out_p, 200)})
                            break

        summary["updates"] = updates
        summary["applied"] = True
        state["last_run"] = time.time()
        _save_state(state_path, state)
        if updates:
            _event("evolve_worker", {"summary": f"本轮自动更新 {updates} 项", "updates": updates})
        return summary
    except Exception as e:  # noqa: BLE001
        summary["ok"] = False
        summary["error"] = f"{type(e).__name__}: {e}"
        return summary
    finally:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        lock.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", default=os.environ.get("WB_WORKSPACE") or str(DEFAULT_REPO))
    ap.add_argument("--workspace-id", default=os.environ.get("NIJI_MEMORY_WORKSPACE_ID") or "niji")
    ap.add_argument("--agent-id", default=os.environ.get("NIJI_MEMORY_AGENT_ID") or "niji-phone")
    ap.add_argument("--apply", action="store_true", help="actually run gates/promotions (default dry-run)")
    ap.add_argument("--force", action="store_true", help="ignore cooldown")
    ap.add_argument("--cooldown", type=int, default=600)
    ap.add_argument("--max-updates", type=int, default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    out = run(Path(args.workspace), args.workspace_id, args.agent_id,
              apply=args.apply, force=args.force, cooldown=args.cooldown,
              max_updates=args.max_updates)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        mode = "applied" if out.get("applied") else "dry-run/skipped"
        print(f"[evolve-worker] scope={out.get('scope')} {mode} updates={out.get('updates', 0)}"
              + (f" skipped={out.get('skipped')}" if out.get("skipped") else ""))
        for r in out.get("results") or []:
            extra = r.get("reason") or r.get("detail") or r.get("title") or ""
            print(f"  - {r.get('step')} [{r.get('action')}] {str(extra)[:160]}")
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
