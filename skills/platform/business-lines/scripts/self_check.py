#!/usr/bin/env python3
"""business-lines 自检：真实注册表校验 + CLI + 非法样例应报错（只用标准库）。"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import business_lines as bl  # noqa: E402
import repair_summary as rs  # noqa: E402

ROOT = bl.DEFAULT_ROOT
CLI = HERE / "business_lines.py"


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, cwd=ROOT)


def demo_expert_spec() -> dict:
    return {
        "schema": "expert-agent-spec/v1", "version": "1.0.0", "id": "expert-demo",
        "name": "演示专家", "line": "demo", "status": "active", "updated": "2026-12-25",
        "persona": {"role_title": "演示", "summary": "演示专家", "tone": "简洁",
                    "refs": ["knowledge/orgs/experts/demo-expert.md"]},
        "goal": "演示目标", "objectives": ["演示任务"],
        "tools": {"skills": ["platform/demo-skill"], "devices": [], "mcp": []},
        "inputs": {"knowledge_dirs": ["knowledge/demo"], "references": [], "inbox": "knowledge/inbox/organized"},
        "workflow": ["演示步骤"],
        "outputs": [{"name": "演示产出", "path": "knowledge/demo/out.md", "format": "markdown", "standard": "可回查"}],
        "standards": ["可回查"], "approval_gates": ["发布前审批"], "boundaries": ["不编造"],
        "handoff": {"upstream": [], "downstream": []},
    }


def make_fixture(base: Path) -> dict:
    (base / "skills/platform/demo-skill/scripts").mkdir(parents=True)
    (base / "skills/platform/demo-skill/SKILL.md").write_text("---\nname: demo-skill\n---\n", encoding="utf-8")
    (base / "skills/business/demo/sop-skill").mkdir(parents=True)
    (base / "skills/business/demo/sop-skill/SKILL.md").write_text("---\nname: sop-skill\n---\n", encoding="utf-8")
    (base / "knowledge/demo").mkdir(parents=True)
    (base / "knowledge/demo/README.md").write_text("# demo\n", encoding="utf-8")
    (base / "knowledge/orgs/experts").mkdir(parents=True)
    (base / "knowledge/orgs/experts/demo-expert.md").write_text("# 专家口径\n- 看这里\n", encoding="utf-8")
    demo_spec = demo_expert_spec()
    (base / "knowledge/orgs/experts/demo-expert.json").write_text(
        json.dumps(demo_spec, ensure_ascii=False), encoding="utf-8")
    (base / "knowledge/other").mkdir(parents=True)
    (base / "knowledge/other/README.md").write_text("# other\n", encoding="utf-8")
    (base / "knowledge/inbox").mkdir(parents=True)
    (base / "knowledge/sops").mkdir(parents=True)
    (base / "knowledge/sops/sop-demo.json").write_text(json.dumps({
        "id": "sop-demo", "name": "演示 SOP",
        "nodes": [{"id": "n1", "station": {"skill": "business/demo/sop-skill", "action": "run"},
                   "acceptance": "产出"},
                  {"id": "n2", "station": {"skill": "business/demo/sop-skill", "action": "publish"},
                   "acceptance": "发布"}]}, ensure_ascii=False), encoding="utf-8")
    return {
        "version": 1,
        "rules": {"shared_kb": "knowledge/kb"},
        "lines": [
            {
                "id": "demo", "name": "演示线", "icon": "🧪", "status": "connected",
                "summary": "演示用", "knowledge_dirs": ["knowledge/demo"],
                "expert": {"id": "expert-demo", "name": "演示专家", "role": "演示",
                           "brief": "knowledge/orgs/experts/demo-expert.md",
                           "spec": "knowledge/orgs/experts/demo-expert.json"},
                "skills": ["platform/demo-skill"],
                "workflows": [{
                    "id": "wf-demo", "name": "演示工作流", "desc": "d", "trigger": "每日",
                    "run_mode": "scheduled", "sop_id": "sop-demo",
                    "steps": [
                        {"id": "s1", "name": "第一步", "skill": "business/demo/sop-skill",
                         "kind": "script", "sop_node": "n1", "acceptance": "产出"},
                        {"id": "s2", "name": "发布（对外）", "skill": "business/demo/sop-skill",
                         "kind": "approval", "approval": True, "sop_node": "n2", "acceptance": "审批后发布"},
                    ],
                }],
            },
            {
                "id": "other", "name": "未接入线", "icon": "🧩", "status": "pending",
                "summary": "占位", "knowledge_dirs": [],
                "expert": None, "skills": [], "workflows": [], "note": "未接入",
            },
        ],
    }


def check(name: str, cond: bool, fails: list[str], detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'} {name}{(' — ' + detail) if (detail and not cond) else ''}")
    if not cond:
        fails.append(name)


def main() -> int:
    fails: list[str] = []

    # 1) 真实注册表
    res = bl.validate(ROOT)
    check("real registry valid", res["ok"], fails, "; ".join(res["errors"]))
    check("real registry 6 lines", res.get("lines") == 6, fails, str(res))
    check("real registry 6 connected / 0 pending",
          res.get("connected") == 6 and res.get("pending") == 0, fails, str(res))

    reg = bl.load_registry(ROOT)
    by_id = {l["id"]: l for l in reg["lines"]}
    check("six connected lines", all(by_id[x]["status"] == "connected" for x in ("content", "opensource", "growth", "life", "world", "hardware")), fails)
    check("world+hardware workflows bound",
          bool(by_id["world"].get("workflows")) and bool(by_id["hardware"].get("workflows")), fails)
    approval_steps = [s for l in reg["lines"] for w in l.get("workflows", [])
                      for s in w.get("steps", []) if s.get("approval")]
    check("approval gates exist", len(approval_steps) >= 3, fails, str(len(approval_steps)))
    for lid in ("content", "opensource", "growth", "life", "world", "hardware"):
        line = by_id[lid]
        exp_line = line.get("expert") or {}
        check(f"{lid} expert brief exists", bool(exp_line.get("brief")) and (ROOT / exp_line["brief"]).is_file(), fails)
        spec_ok = False
        if exp_line.get("spec") and (ROOT / exp_line["spec"]).is_file():
            try:
                sp = json.loads((ROOT / exp_line["spec"]).read_text(encoding="utf-8"))
                spec_ok = (sp.get("schema") == "expert-agent-spec/v1" and bool(sp.get("goal"))
                           and bool(sp.get("objectives")) and bool(sp.get("tools", {}).get("skills"))
                           and bool(sp.get("outputs")) and bool(sp.get("standards")))
            except Exception:  # noqa: BLE001
                spec_ok = False
        check(f"{lid} expert spec standard fields", spec_ok, fails, str(exp_line.get("spec")))
    for lid in ("content", "opensource", "growth", "life", "world", "hardware"):
        line = by_id[lid]
        check(f"{lid} knowledge_dirs non-empty", bool(line.get("knowledge_dirs")), fails)
        for kd in line.get("knowledge_dirs") or []:
            check(f"{lid} knowledge dir exists: {kd}", (ROOT / kd).is_dir(), fails)
    check("content maps to existing blogger+marketing+video-craft",
          by_id["content"]["knowledge_dirs"] == ["knowledge/blogger", "knowledge/marketing", "knowledge/video-craft"], fails,
          str(by_id["content"]["knowledge_dirs"]))
    check("no parallel knowledge/lines layer", not (ROOT / "knowledge/lines").exists(), fails)
    check("world+hardware knowledge indexes exist",
          (ROOT / "knowledge/world/README.md").is_file()
          and (ROOT / "knowledge/world/reports/README.md").is_file()
          and (ROOT / "knowledge/world/reports/_TEMPLATE.md").is_file()
          and (ROOT / "knowledge/hardware/README.md").is_file()
          and (ROOT / "knowledge/hardware/verifications/README.md").is_file()
          and (ROOT / "knowledge/hardware/verifications/_TEMPLATE.md").is_file(), fails)
    check("growth papers template exists",
          (ROOT / "knowledge/growth/papers/_TEMPLATE.md").is_file(), fails)
    check("growth papers index exists",
          (ROOT / "knowledge/growth/papers/README.md").is_file(), fails)
    check("opensource knowledge index exists",
          (ROOT / "knowledge/opensource/README.md").is_file(), fails)
    check("life knowledge index exists",
          (ROOT / "knowledge/life/README.md").is_file()
          and (ROOT / "knowledge/life/voices/README.md").is_file(), fails)
    check("life circle voice SOP exists",
          (ROOT / "knowledge/sops/sop-life-circle-language.json").is_file(), fails)
    check("world+hardware SOPs exist",
          (ROOT / "knowledge/sops/sop-world-foundation-check.json").is_file()
          and (ROOT / "knowledge/sops/sop-hardware-device-audit.json").is_file(), fails)

    # 1b) 系统自愈事件只读摘要（纯函数 + 降级）
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / ".agent/data/incidents/pending").mkdir(parents=True)
        (root / ".agent/data/incidents/resolved").mkdir(parents=True)
        (root / ".agent/data/logs").mkdir(parents=True)
        (root / ".agent/data/incidents/pending/inc-p1.json").write_text(json.dumps({
            "id": "inc-p1", "fingerprint": "bridge_down", "status": "pending",
            "title": "桥接异常", "service": "bridge", "severity": "high",
            "needs_human": True, "first_seen": "2026-12-25T01:00:00+08:00",
            "detail": "SHOULD_NOT_LEAK_DETAIL", "suggested_actions": ["restart_bridge"]}, ensure_ascii=False),
            encoding="utf-8")
        (root / ".agent/data/incidents/resolved/inc-r1.json").write_text(json.dumps({
            "id": "inc-r1", "fingerprint": "world_down", "status": "resolved",
            "title": "world 自动拉起失败", "resolved_at": "2026-12-25T01:45:18+08:00",
            "resolution": "auto_recovered", "needs_human": True}, ensure_ascii=False), encoding="utf-8")
        (root / ".agent/data/logs/system-repair.log").write_text(
            json.dumps({"ts": "2026-12-25T01:00:00+08:00", "event": "auto_repair",
                        "fingerprint": "bridge_down", "action": "restart_bridge", "ok": True,
                        "result": "SHOULD_NOT_LEAK_RESULT"}, ensure_ascii=False) + "\n"
            + json.dumps({"ts": "2026-12-25T01:01:00+08:00", "event": "auto_repair_skipped",
                          "fingerprint": "world_down", "action": "start_world",
                          "reason": "cooldown (60s left)"}, ensure_ascii=False) + "\n",
            encoding="utf-8")
        summ = rs.collect_summary(root, limit=5)
        blob = json.dumps(summ, ensure_ascii=False)
        md = "\n".join(rs.format_markdown(summ))
        check("repair summary counts incidents + log events",
              summ["pending_total"] == 1 and summ["resolved_total"] == 1
              and summ["log"]["present"] is True and summ["log"]["total_events"] == 2
              and summ["log"]["event_counts"].get("auto_repair") == 1
              and summ["log"]["event_counts"].get("auto_repair_skipped") == 1
              and summ["pending"][0]["id"] == "inc-p1" and summ["resolved_recent"][0]["id"] == "inc-r1",
              fails, blob)
        check("repair summary whitelists fields (no detail/result leak)",
              "SHOULD_NOT_LEAK" not in blob and "SHOULD_NOT_LEAK" not in md
              and "桥接异常" in md and "运行态自愈事件摘要" in md and "auto_recovered" in md,
              fails, blob[:200])
    with tempfile.TemporaryDirectory() as td:
        empty = Path(td)
        summ = rs.collect_summary(empty, limit=5)
        md = "\n".join(rs.format_markdown(summ))
        check("repair summary degrades when no data",
              summ["pending_total"] == 0 and summ["resolved_total"] == 0
              and summ["log"]["present"] is False and "不存在" in md,
              fails, md)

    # 2) CLI
    r = run_cli("check")
    check("cli check exit 0", r.returncode == 0 and "OK" in r.stdout, fails, r.stdout + r.stderr)
    r = run_cli("--json", "list")
    try:
        listed = json.loads(r.stdout)
        check("cli list json 6 lines", len(listed["lines"]) == 6, fails, r.stdout[:200])
    except Exception as exc:  # noqa: BLE001
        check("cli list json parse", False, fails, str(exc))
    r = run_cli("show", "content")
    check("cli show content", r.returncode == 0 and "博主全链路" in r.stdout and "审批" in r.stdout, fails, r.stdout[:200])
    r = run_cli("--json", "expert", "growth")
    try:
        exp = json.loads(r.stdout)
        check("cli expert growth json", exp["expert"]["id"] == "expert-growth" and
              exp["knowledge_files"] and exp["brief_text"]
              and (exp.get("spec") or {}).get("goal")
              and (exp.get("spec") or {}).get("outputs"), fails, r.stdout[:200])
        check("growth expert reads knowledge/growth files",
              any(f.startswith("knowledge/growth/") for f in exp["knowledge_files"]), fails,
              str(exp["knowledge_files"]))
        check("cli expert knows papers template? (excludes _ files)",
              all("_TEMPLATE" not in f for f in exp["knowledge_files"]), fails, str(exp["knowledge_files"]))
    except Exception as exc:  # noqa: BLE001
        check("cli expert growth parse", False, fails, str(exc))
    r = run_cli("--json", "expert", "life")
    try:
        exp = json.loads(r.stdout)
        check("cli expert life connected briefing",
              r.returncode == 0 and exp["expert"]["id"] == "expert-life"
              and bool(exp["workflows"]) and bool(exp["knowledge_files"])
              and (exp.get("spec") or {}).get("status") == "active",
              fails, r.stdout[:200] + r.stderr[:200])
    except Exception as exc:  # noqa: BLE001
        check("cli expert life parse", False, fails, str(exc))
    r = run_cli("--json", "expert", "world")
    try:
        exp = json.loads(r.stdout)
        check("cli expert world connected briefing",
              r.returncode == 0 and exp["expert"]["id"] == "expert-world"
              and bool(exp["workflows"]) and bool(exp["knowledge_files"])
              and (exp.get("spec") or {}).get("status") == "active",
              fails, r.stdout[:200] + r.stderr[:200])
    except Exception as exc:  # noqa: BLE001
        check("cli expert world parse", False, fails, str(exc))
    r = run_cli("--json", "expert", "hardware")
    try:
        exp = json.loads(r.stdout)
        check("cli expert hardware connected briefing",
              r.returncode == 0 and exp["expert"]["id"] == "expert-hardware"
              and bool(exp["workflows"]) and bool(exp["knowledge_files"])
              and (exp.get("spec") or {}).get("status") == "active",
              fails, r.stdout[:200] + r.stderr[:200])
    except Exception as exc:  # noqa: BLE001
        check("cli expert hardware parse", False, fails, str(exc))

    # 3) fixture + 非法样例
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        fixture = make_fixture(base)
        ok = bl.validate(base, fixture)
        check("fixture valid", ok["ok"], fails, "; ".join(ok["errors"]))

        bad = copy.deepcopy(fixture)
        bad["lines"][0]["expert"] = None
        check("missing expert rejected", not bl.validate(base, bad)["ok"], fails)

        bad = copy.deepcopy(fixture)
        bad["lines"][0]["expert"]["spec"] = "knowledge/orgs/experts/missing.json"
        check("missing expert spec rejected", not bl.validate(base, bad)["ok"], fails)

        bad_spec = copy.deepcopy(demo_expert_spec())
        bad_spec.pop("goal")
        (base / "knowledge/orgs/experts/bad-gap.json").write_text(
            json.dumps(bad_spec, ensure_ascii=False), encoding="utf-8")
        bad = copy.deepcopy(fixture)
        bad["lines"][0]["expert"]["spec"] = "knowledge/orgs/experts/bad-gap.json"
        check("expert spec missing goal rejected", not bl.validate(base, bad)["ok"], fails)

        bad_spec = copy.deepcopy(demo_expert_spec())
        bad_spec["tools"]["skills"] = ["platform/no-such-skill"]
        (base / "knowledge/orgs/experts/bad-tool.json").write_text(
            json.dumps(bad_spec, ensure_ascii=False), encoding="utf-8")
        bad = copy.deepcopy(fixture)
        bad["lines"][0]["expert"]["spec"] = "knowledge/orgs/experts/bad-tool.json"
        check("expert spec unknown tool skill rejected", not bl.validate(base, bad)["ok"], fails)

        bad_spec = copy.deepcopy(demo_expert_spec())
        bad_spec["outputs"] = [{"name": "x", "path": "y", "format": "markdown"}]
        (base / "knowledge/orgs/experts/bad-out.json").write_text(
            json.dumps(bad_spec, ensure_ascii=False), encoding="utf-8")
        bad = copy.deepcopy(fixture)
        bad["lines"][0]["expert"]["spec"] = "knowledge/orgs/experts/bad-out.json"
        check("expert spec output without standard rejected", not bl.validate(base, bad)["ok"], fails)

        bad_spec = copy.deepcopy(demo_expert_spec())
        bad_spec["approval_gates"] = []
        (base / "knowledge/orgs/experts/bad-gate.json").write_text(
            json.dumps(bad_spec, ensure_ascii=False), encoding="utf-8")
        bad = copy.deepcopy(fixture)
        bad["lines"][0]["expert"]["spec"] = "knowledge/orgs/experts/bad-gate.json"
        check("connected expert with approval steps but no gates rejected",
              not bl.validate(base, bad)["ok"], fails)

        bad_spec = copy.deepcopy(demo_expert_spec())
        bad_spec["id"] = "expert-other"
        (base / "knowledge/orgs/experts/bad-id.json").write_text(
            json.dumps(bad_spec, ensure_ascii=False), encoding="utf-8")
        bad = copy.deepcopy(fixture)
        bad["lines"][0]["expert"]["spec"] = "knowledge/orgs/experts/bad-id.json"
        check("expert spec id mismatch rejected", not bl.validate(base, bad)["ok"], fails)

        bad = copy.deepcopy(fixture)
        bad["lines"][0]["workflows"][0]["steps"][1].pop("approval")
        check("approval step without flag rejected", not bl.validate(base, bad)["ok"], fails)

        bad = copy.deepcopy(fixture)
        bad["lines"][0]["workflows"][0]["steps"][0]["kind"] = "approval"
        check("kind=approval without approval=true rejected", not bl.validate(base, bad)["ok"], fails)

        bad = copy.deepcopy(fixture)
        bad["lines"][0]["workflows"][0].pop("sop_id")
        check("scheduled without sop rejected", not bl.validate(base, bad)["ok"], fails)

        bad = copy.deepcopy(fixture)
        bad["lines"][0]["workflows"][0]["steps"][0]["skill"] = "business/does-not-exist"
        check("unknown skill rejected", not bl.validate(base, bad)["ok"], fails)

        bad = copy.deepcopy(fixture)
        bad["lines"][0]["workflows"][0]["steps"][0]["sop_node"] = "nX"
        check("unknown sop_node rejected", not bl.validate(base, bad)["ok"], fails)

        bad = copy.deepcopy(fixture)
        bad["lines"][0]["knowledge_dirs"] = []
        check("connected without knowledge_dirs rejected", not bl.validate(base, bad)["ok"], fails)

        bad = copy.deepcopy(fixture)
        bad["lines"][0]["knowledge_dirs"] = ["knowledge/nope"]
        check("nonexistent knowledge dir rejected", not bl.validate(base, bad)["ok"], fails)

        bad = copy.deepcopy(fixture)
        bad["lines"][1]["knowledge_dirs"] = ["knowledge/demo"]
        check("shared knowledge dir across lines rejected", not bl.validate(base, bad)["ok"], fails)

        bad = copy.deepcopy(fixture)
        bad["lines"][1]["expert"] = {"id": "expert-other", "name": "未接入专家", "role": "筹备",
                                     "brief": "knowledge/orgs/experts/missing.md"}
        check("pending line with missing expert brief rejected", not bl.validate(base, bad)["ok"], fails)

        # 未接入线无专家时，expert 命令应拒绝
        (base / "knowledge/orgs/business-lines.json").write_text(
            json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
        r = run_cli("--root", str(base), "expert", "other")
        check("cli expert line without expert rejected", r.returncode == 2, fails, r.stdout + r.stderr)

        bad = copy.deepcopy(fixture)
        bad["lines"][0]["knowledge_dirs"] = ["knowledge/inbox"]
        check("reserved knowledge dir rejected", not bl.validate(base, bad)["ok"], fails)

        bad = copy.deepcopy(fixture)
        bad["lines"][1]["id"] = "demo"
        check("duplicate line id rejected", not bl.validate(base, bad)["ok"], fails)

        bad = copy.deepcopy(fixture)
        bad["lines"].append({**copy.deepcopy(fixture["lines"][1]), "id": "other2"})
        bad["lines"][-1]["workflows"] = copy.deepcopy(fixture["lines"][0]["workflows"])
        bad["lines"][-1]["workflows"][0]["id"] = "wf-demo2"
        w = bl.validate(base, bad)
        check("pending line with workflows warns", w["ok"] and any("未接入线带了" in x for x in w["warnings"]), fails, str(w))

        # expert brief 合并本线知识文件（真实线：content -> blogger + marketing）
        r = run_cli("--json", "expert", "content")
        exp = json.loads(r.stdout)
        check("content expert reads blogger+marketing+video-craft",
              exp["knowledge_dirs"] == ["knowledge/blogger", "knowledge/marketing", "knowledge/video-craft"] and
              any(f.startswith("knowledge/blogger/") for f in exp["knowledge_files"]) and
              any(f.startswith("knowledge/marketing/") for f in exp["knowledge_files"]) and
              any(f.startswith("knowledge/video-craft/") for f in exp["knowledge_files"]), fails,
              str(exp.get("knowledge_dirs")))

    print(f"\n{len(fails)} failed" if fails else "\nALL PASS")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
