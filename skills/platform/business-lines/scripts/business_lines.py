#!/usr/bin/env python3
"""业务线共享底座 CLI（stdlib）：读注册表、校验、列线/工作流、生成条线专家简报。

只读：不改任何文件、不发网络请求。运行时数据与网关由世界侧投影（world/business.py）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ROOT = SKILL_DIR.parents[2]
REGISTRY_REL = Path("knowledge/orgs/business-lines.json")
ALLOWED_STATUS = ("connected", "pending")
ALLOWED_KINDS = ("script", "agent", "approval")
ALLOWED_RUN_MODES = ("scheduled", "manual")
ALLOWED_SCHEDULE_KINDS = ("daily", "every_n_days")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RESERVED_KNOWLEDGE_DIRS = ("knowledge/inbox", "knowledge/sops", "knowledge/assets")
APPROVAL_ACTION_WORDS = ("发布", "投稿", "PR", "发消息", "评论", "回复")


def find_root(start: Path | None = None) -> Path:
    if start is not None:
        return Path(start).resolve()
    env = None
    try:
        import os
        env = os.environ.get("WB_ROOT")
    except Exception:  # noqa: BLE001
        env = None
    if env:
        return Path(env).resolve()
    return DEFAULT_ROOT


def load_registry(root: Path) -> dict:
    p = root / REGISTRY_REL
    return json.loads(p.read_text(encoding="utf-8"))


def skill_exists(root: Path, skill: str) -> bool:
    return (root / "skills" / skill).is_dir()


def _slug_ok(s: str) -> bool:
    return bool(re.fullmatch(r"[a-z][a-z0-9-]*", s or ""))


EXPERT_SPEC_SCHEMA = "expert-agent-spec/v1"
EXPERT_SPEC_REQUIRED = ("schema", "version", "id", "name", "line", "status", "updated", "persona",
                        "goal", "objectives", "tools", "inputs", "workflow", "outputs",
                        "standards", "approval_gates", "boundaries")


def load_expert_spec(root: Path, path: str) -> tuple[dict | None, str | None]:
    if not path:
        return None, "缺少 spec"
    p = root / str(path)
    if not p.is_file():
        return None, f"spec 文件不存在 {path}"
    try:
        spec = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return None, f"spec JSON 解析失败 {path}: {exc}"
    if not isinstance(spec, dict):
        return None, f"spec 必须是对象 {path}"
    return spec, None


def _nonempty_str(v) -> bool:
    return isinstance(v, str) and bool(v.strip())


def validate_expert(root: Path, line: dict, expert: dict, where: str, errors: list[str]) -> dict | None:
    """校验标准专家配置（注册表 expert + brief + JSON spec）并返回 spec。"""
    for key in ("id", "name", "role", "brief", "spec"):
        if not _nonempty_str(expert.get(key)):
            errors.append(f"{where}: expert 缺少 {key}（标准格式需 id/name/role/brief/spec）")
    brief = root / str(expert.get("brief") or "")
    if not str(expert.get("brief") or "") or not brief.is_file():
        errors.append(f"{where}: expert.brief 不存在 {expert.get('brief')}")
    spec, err = load_expert_spec(root, str(expert.get("spec") or ""))
    if err:
        errors.append(f"{where}: {err}")
        return None
    assert spec is not None
    for key in EXPERT_SPEC_REQUIRED:
        if key not in spec:
            errors.append(f"{where}: expert spec 缺少 {key}")
    if spec.get("schema") != EXPERT_SPEC_SCHEMA:
        errors.append(f"{where}: expert spec schema 需为 {EXPERT_SPEC_SCHEMA}")
    if spec.get("id") != expert.get("id"):
        errors.append(f"{where}: expert spec id 与注册表不一致")
    if spec.get("line") != line.get("id"):
        errors.append(f"{where}: expert spec line 与业务线不一致")
    if not _nonempty_str(spec.get("goal")):
        errors.append(f"{where}: expert spec 缺少 goal（任务目标）")
    objs = spec.get("objectives")
    if not isinstance(objs, list) or not objs or not all(_nonempty_str(x) for x in objs):
        errors.append(f"{where}: expert spec objectives 需为非空字符串列表")
    persona = spec.get("persona")
    if not isinstance(persona, dict) or not _nonempty_str(persona.get("summary")):
        errors.append(f"{where}: expert spec persona 需含 summary")
    else:
        refs = persona.get("refs")
        if not isinstance(refs, list) or not all(_nonempty_str(x) for x in refs):
            errors.append(f"{where}: expert spec persona.refs 需为路径列表")
        else:
            for ref in refs:
                if not (root / str(ref)).exists():
                    errors.append(f"{where}: persona.refs 不存在 {ref}")
    tools = spec.get("tools")
    if not isinstance(tools, dict) or not isinstance(tools.get("skills"), list):
        errors.append(f"{where}: expert spec tools 需含 skills 列表")
    else:
        for sk in tools.get("skills") or []:
            if not skill_exists(root, str(sk)):
                errors.append(f"{where}: expert spec tools.skills 引用不存在 {sk}")
        if line.get("status") == "connected":
            for sk in line.get("skills") or []:
                if str(sk) not in [str(x) for x in tools.get("skills") or []]:
                    errors.append(f"{where}: expert spec tools.skills 未包含本线技能 {sk}")
        for key in ("devices", "mcp"):
            if key in tools and not isinstance(tools.get(key), list):
                errors.append(f"{where}: expert spec tools.{key} 需为列表")
    inputs = spec.get("inputs")
    if not isinstance(inputs, dict) or not isinstance(inputs.get("knowledge_dirs"), list):
        errors.append(f"{where}: expert spec inputs 需含 knowledge_dirs 列表")
    else:
        want = sorted(str(x) for x in (line.get("knowledge_dirs") or []))
        got = sorted(str(x) for x in (inputs.get("knowledge_dirs") or []))
        if got != want:
            errors.append(f"{where}: expert spec inputs.knowledge_dirs 需与注册表 knowledge_dirs 一致（{want}）")
    wf = spec.get("workflow")
    if not isinstance(wf, list) or not wf or not all(_nonempty_str(x) for x in wf):
        errors.append(f"{where}: expert spec workflow 需为非空步骤列表")
    outputs = spec.get("outputs")
    if not isinstance(outputs, list) or not outputs:
        errors.append(f"{where}: expert spec outputs 需为非空列表（输出格式与标准）")
    else:
        for i, out in enumerate(outputs):
            if not isinstance(out, dict) or not all(_nonempty_str(out.get(k)) for k in ("name", "path", "format", "standard")):
                errors.append(f"{where}: expert spec outputs[{i}] 需含 name/path/format/standard")
    for key in ("standards", "boundaries"):
        val = spec.get(key)
        if not isinstance(val, list) or not val or not all(_nonempty_str(x) for x in val):
            errors.append(f"{where}: expert spec {key} 需为非空字符串列表")
    gates = spec.get("approval_gates")
    if not isinstance(gates, list) or not all(_nonempty_str(x) for x in gates):
        errors.append(f"{where}: expert spec approval_gates 需为字符串列表")
    elif line.get("status") == "connected" and any(
            s.get("approval") or s.get("kind") == "approval"
            for w in (line.get("workflows") or []) for s in (w.get("steps") or [])):
        if not gates:
            errors.append(f"{where}: 含对外审批步骤的业务线 expert spec 必须声明 approval_gates")
    return spec


def validate(root: Path, registry: dict | None = None) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    try:
        reg = registry if registry is not None else load_registry(root)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "errors": [f"注册表读取失败：{exc}"], "warnings": [], "lines": 0}

    lines = reg.get("lines")
    if not isinstance(lines, list) or not lines:
        return {"ok": False, "errors": ["注册表缺 lines 或为空"], "warnings": [], "lines": 0}

    seen_lines: set[str] = set()
    seen_wf: set[str] = set()
    dir_owner: dict[str, str] = {}
    approval_total = 0
    line_by_id = {str(l.get("id")): l for l in lines}

    for li, line in enumerate(lines):
        where = f"lines[{li}]"
        lid = line.get("id") or "?"
        where = f"业务线 {lid}"
        if not _slug_ok(lid):
            errors.append(f"{where}: id 需为小写 slug")
        if lid in seen_lines:
            errors.append(f"{where}: id 重复")
        seen_lines.add(lid)
        for key in ("name", "icon", "status", "summary"):
            if not str(line.get(key) or "").strip():
                errors.append(f"{where}: 缺少 {key}")
        status = line.get("status")
        if status not in ALLOWED_STATUS:
            errors.append(f"{where}: status 必须是 {ALLOWED_STATUS}")

        kds = line.get("knowledge_dirs")
        if not isinstance(kds, list):
            errors.append(f"{where}: knowledge_dirs 必须是列表（指向已有 canonical 知识域）")
            kds = []
        if len(set(kds)) != len(kds):
            errors.append(f"{where}: knowledge_dirs 有重复")
        for kd in kds:
            kd = str(kd)
            if not kd.startswith("knowledge/") or kd.rstrip("/") in RESERVED_KNOWLEDGE_DIRS:
                errors.append(f"{where}: knowledge_dirs 不能指向 {kd}（须是知识域目录，排除 inbox/sops/assets）")
                continue
            if not (root / kd).is_dir():
                errors.append(f"{where}: knowledge_dirs 指向的目录不存在 {kd}")
            owner = dir_owner.get(kd)
            if owner and owner != lid:
                errors.append(f"{where}: 知识域 {kd} 已被业务线 {owner} 认领——同一领域只留一份 canonical，不要重复分层")
            dir_owner[kd] = lid
        if status == "connected" and not kds:
            errors.append(f"{where}: 已接通线必须有 knowledge_dirs（指向已有知识域）")
        if status == "pending" and kds:
            warnings.append(f"{where}: 未接入线暂不预建/认领知识目录（当前 {kds}）")

        refs = line.get("knowledge_ref_lines")
        if refs is not None:
            if not isinstance(refs, list) or not all(isinstance(x, str) and x.strip() for x in refs):
                errors.append(f"{where}: knowledge_ref_lines 必须是其他业务线 id 的字符串列表")
            else:
                if len(set(refs)) != len(refs):
                    errors.append(f"{where}: knowledge_ref_lines 有重复")
                for rid in refs:
                    if rid == lid:
                        errors.append(f"{where}: knowledge_ref_lines 不能引用自己")
                        continue
                    target = line_by_id.get(rid)
                    if target is None:
                        errors.append(f"{where}: knowledge_ref_lines 引用了不存在的业务线 {rid}")
                        continue
                    if target.get("status") != "connected":
                        errors.append(f"{where}: knowledge_ref_lines 引用的业务线 {rid} 未接通")
                    target_kds = [str(x) for x in (target.get("knowledge_dirs") or [])]
                    if not target_kds:
                        warnings.append(f"{where}: knowledge_ref_lines 引用的业务线 {rid} 没有 knowledge_dirs")
                    overlap = sorted(set(str(x) for x in kds) & set(target_kds))
                    if overlap:
                        errors.append(f"{where}: knowledge_ref_lines 引用 {rid} 与自身 knowledge_dirs 重叠 {overlap}")

        for sk in line.get("skills") or []:
            if not skill_exists(root, str(sk)):
                errors.append(f"{where}: skills 引用不存在 {sk}")

        workflows = line.get("workflows") or []
        expert = line.get("expert")
        if status == "connected":
            if not isinstance(expert, dict):
                errors.append(f"{where}: 已接通线必须有标准 expert（id/name/role/brief/spec）")
            else:
                validate_expert(root, line, expert, where, errors)
            if not workflows:
                errors.append(f"{where}: 已接通线必须至少有一条工作流")
        elif status == "pending":
            if expert is not None:
                if not isinstance(expert, dict):
                    errors.append(f"{where}: 未接入线 expert 需为标准对象（id/name/role/brief/spec）")
                else:
                    validate_expert(root, line, expert, where, errors)
            if workflows:
                warnings.append(f"{where}: 未接入线带了 {len(workflows)} 条工作流（页面标未接入，不展示进度）")
            if not str(line.get("note") or "").strip():
                warnings.append(f"{where}: 未接入线建议写 note 说明")

        for wi, wf in enumerate(workflows):
            wid = wf.get("id") or "?"
            wwhere = f"{where} / 工作流 {wid}"
            if not _slug_ok(wid):
                errors.append(f"{wwhere}: id 需为小写 slug")
            if wid in seen_wf:
                errors.append(f"{wwhere}: 工作流 id 全局重复")
            seen_wf.add(wid)
            for key in ("name", "desc", "trigger", "run_mode"):
                if not str(wf.get(key) or "").strip():
                    errors.append(f"{wwhere}: 缺少 {key}")
            run_mode = wf.get("run_mode")
            if run_mode not in ALLOWED_RUN_MODES:
                errors.append(f"{wwhere}: run_mode 必须是 {ALLOWED_RUN_MODES}")
            sched = wf.get("schedule")
            if sched is not None:
                if not isinstance(sched, dict):
                    errors.append(f"{wwhere}: schedule 需为对象")
                else:
                    kind = sched.get("kind")
                    if kind not in ALLOWED_SCHEDULE_KINDS:
                        errors.append(f"{wwhere}: schedule.kind 必须是 {ALLOWED_SCHEDULE_KINDS}")
                    if not TIME_RE.fullmatch(str(sched.get("time") or "")):
                        errors.append(f"{wwhere}: schedule.time 需为 HH:MM（如 12:00）")
                    if kind == "every_n_days":
                        days = sched.get("days")
                        if not isinstance(days, int) or isinstance(days, bool) or days < 1:
                            errors.append(f"{wwhere}: schedule.days 需为正整数")
                        if not DATE_RE.fullmatch(str(sched.get("anchor") or "")):
                            errors.append(f"{wwhere}: schedule.anchor 需为 YYYY-MM-DD")
                    if run_mode != "scheduled":
                        errors.append(f"{wwhere}: 带 schedule 的工作流 run_mode 应为 scheduled")
            sop_id = wf.get("sop_id")
            sop_nodes: set[str] = set()
            if sop_id:
                sop_file = root / "knowledge" / "sops" / f"{sop_id}.json"
                if not sop_file.is_file():
                    errors.append(f"{wwhere}: sop_id 不存在 knowledge/sops/{sop_id}.json")
                else:
                    try:
                        sop = json.loads(sop_file.read_text(encoding="utf-8"))
                        sop_nodes = {n.get("id") for n in sop.get("nodes") or []}
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"{wwhere}: SOP 解析失败：{exc}")
            elif run_mode == "scheduled":
                errors.append(f"{wwhere}: scheduled 工作流必须绑定 sop_id（没有可执行 SOP 不能自动跑）")

            steps = wf.get("steps") or []
            if not steps:
                errors.append(f"{wwhere}: 缺少 steps")
            seen_steps: set[str] = set()
            for si, st in enumerate(steps):
                swhere = f"{wwhere} / 步骤 {st.get('id') or si}"
                sid = st.get("id") or "?"
                if not sid or sid in seen_steps:
                    errors.append(f"{swhere}: id 缺失或重复")
                seen_steps.add(sid)
                for key in ("name", "skill", "kind", "acceptance"):
                    if not str(st.get(key) or "").strip():
                        errors.append(f"{swhere}: 缺少 {key}")
                if st.get("kind") not in ALLOWED_KINDS:
                    errors.append(f"{swhere}: kind 必须是 {ALLOWED_KINDS}")
                if not skill_exists(root, str(st.get("skill") or "")):
                    errors.append(f"{swhere}: skill 不存在 {st.get('skill')}")
                is_approval = bool(st.get("approval")) or st.get("kind") == "approval"
                if st.get("approval") and st.get("kind") != "approval":
                    errors.append(f"{swhere}: approval=true 的步骤 kind 应为 approval")
                if st.get("kind") == "approval" and not st.get("approval"):
                    errors.append(f"{swhere}: kind=approval 必须显式 approval=true")
                if is_approval:
                    approval_total += 1
                name = str(st.get("name") or "")
                if any(w in name for w in APPROVAL_ACTION_WORDS) and not is_approval:
                    # 仅提示：内部产出的「发布日报」不含对外动作语义，这里只对明显对外写入做提醒
                    if any(w in name for w in ("（对外）", "提交 PR", "提 PR", "对外回复", "投稿")):
                        errors.append(f"{swhere}: 对外动作步骤必须标 approval=true")
                outs = st.get("outputs")
                if outs is not None:
                    if not isinstance(outs, list) or not all(isinstance(x, str) and x.strip() for x in outs):
                        errors.append(f"{swhere}: outputs 必须是相对路径模式字符串列表")
                    else:
                        for pat in outs:
                            probe = pat.replace("{date}", "2000-01-01")
                            if probe.startswith("/") or ".." in Path(probe).parts:
                                errors.append(f"{swhere}: outputs 不能是绝对路径或含 ..：{pat}")
                if sop_id and sop_nodes:
                    node = st.get("sop_node")
                    if node and node not in sop_nodes:
                        errors.append(f"{swhere}: sop_node={node} 不在 {sop_id} 的节点中")
                    if not node and sop_id:
                        warnings.append(f"{swhere}: 绑定了 sop_id 但未写 sop_node，进度无法映射")

    if approval_total == 0:
        warnings.append("注册表没有任何 approval 步骤：对外动作审批门未体现")
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "lines": len(lines), "connected": sum(1 for l in lines if l.get("status") == "connected"),
            "pending": sum(1 for l in lines if l.get("status") == "pending")}


def _fmt_progress_line(line: dict) -> str:
    wfs = line.get("workflows") or []
    return (f"{line.get('icon', '')} {line.get('name')} ({line.get('id')}) · "
            f"{'已接通' if line.get('status') == 'connected' else '未接入'} · 工作流 {len(wfs)} 条")


def cmd_list(root: Path, as_json: bool) -> int:
    reg = load_registry(root)
    lines = reg.get("lines") or []
    if as_json:
        print(json.dumps({"lines": [
            {"id": l.get("id"), "name": l.get("name"), "icon": l.get("icon"),
             "status": l.get("status"), "summary": l.get("summary"),
             "expert": l.get("expert"), "knowledge_dirs": l.get("knowledge_dirs") or [],
             "knowledge_ref_lines": l.get("knowledge_ref_lines") or [],
             "workflow_count": len(l.get("workflows") or [])}
            for l in lines]}, ensure_ascii=False, indent=2))
        return 0
    for l in lines:
        print(_fmt_progress_line(l))
        print(f"    {l.get('summary', '')}")
        exp = l.get("expert") or {}
        if exp:
            print(f"    专家：{exp.get('name')} · {exp.get('role')}")
        for wf in l.get("workflows") or []:
            marks = []
            if wf.get("sop_id"):
                marks.append(f"sop={wf['sop_id']}")
            if any(s.get("approval") for s in wf.get("steps") or []):
                marks.append("含审批步骤")
            tail = f" [{', '.join(marks)}]" if marks else ""
            print(f"    - {wf.get('name')} ({wf.get('id')}) · {wf.get('trigger')}{tail}")
    return 0


def cmd_show(root: Path, line_id: str, as_json: bool) -> int:
    reg = load_registry(root)
    line = next((l for l in reg.get("lines") or [] if l.get("id") == line_id), None)
    if line is None:
        print(f"error: 未找到业务线 {line_id}", file=sys.stderr)
        return 2
    if as_json:
        print(json.dumps(line, ensure_ascii=False, indent=2))
        return 0
    print(f"{line.get('icon', '')} {line.get('name')} ({line.get('id')}) · "
          f"{'已接通' if line.get('status') == 'connected' else '未接入'}")
    print(f"定位：{line.get('summary', '')}")
    exp = line.get("expert")
    if exp:
        print(f"专家：{exp.get('name')} ({exp.get('id')}) · {exp.get('role')}")
        print(f"专家口径：{exp.get('brief')}")
    kds = line.get("knowledge_dirs") or []
    print(f"知识目录：{', '.join(kds) if kds else '—（未接入，不预建目录）'}")
    print(f"技能：{', '.join(line.get('skills') or []) or '—'}")
    if line.get("note"):
        print(f"备注：{line.get('note')}")
    for wf in line.get("workflows") or []:
        print(f"\n▶ {wf.get('name')} ({wf.get('id')}) · {wf.get('run_mode')} · {wf.get('trigger')}")
        print(f"  {wf.get('desc', '')}")
        if wf.get("sop_id"):
            print(f"  SOP：{wf['sop_id']}")
        for i, st in enumerate(wf.get("steps") or [], 1):
            lock = " 🔒审批" if st.get("approval") else ""
            print(f"  {i}. [{st.get('kind')}] {st.get('name')}{lock} · {st.get('skill')}")
            print(f"     验收：{st.get('acceptance')}")
    return 0


def cmd_expert(root: Path, line_id: str, as_json: bool) -> int:
    reg = load_registry(root)
    line = next((l for l in reg.get("lines") or [] if l.get("id") == line_id), None)
    if line is None:
        print(f"error: 未找到业务线 {line_id}", file=sys.stderr)
        return 2
    exp = line.get("expert")
    if not exp:
        print(f"error: 业务线 {line_id} 未接入，没有条线专家", file=sys.stderr)
        return 2
    brief_path = root / str(exp.get("brief"))
    if not brief_path.is_file():
        print(f"error: 专家口径文件不存在 {exp.get('brief')}", file=sys.stderr)
        return 2
    kds = [str(x) for x in (line.get("knowledge_dirs") or [])]
    knowledge_files = []
    for kd in kds:
        kdir = root / kd
        if not kdir.is_dir():
            continue
        knowledge_files.extend(
            p.relative_to(root).as_posix() for p in kdir.rglob("*.md")
            if not p.name.startswith("_"))
    knowledge_files = sorted(set(knowledge_files))
    bullets = []
    for wf in line.get("workflows") or []:
        steps = wf.get("steps") or []
        approvals = [s.get("name") for s in steps if s.get("approval")]
        bullets.append({"id": wf.get("id"), "name": wf.get("name"), "trigger": wf.get("trigger"),
                        "run_mode": wf.get("run_mode"), "sop_id": wf.get("sop_id"),
                        "steps": len(steps), "approvals": approvals})
    spec, spec_err = load_expert_spec(root, str(exp.get("spec") or ""))
    data = {
        "line": {"id": line.get("id"), "name": line.get("name"), "summary": line.get("summary")},
        "expert": exp,
        "spec": spec,
        "spec_error": spec_err,
        "brief_text": brief_path.read_text(encoding="utf-8"),
        "knowledge_dirs": kds,
        "knowledge_files": knowledge_files,
        "workflows": bullets,
        "rules": reg.get("rules") or {},
    }
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    print(f"# 条线专家简报 · {exp.get('name')}（{line.get('name')}）\n")
    print(f"- 角色：{exp.get('role')}")
    if isinstance(spec, dict):
        tools = spec.get("tools") or {}
        print(f"- 目标：{spec.get('goal')}")
        print("- 任务目标：" + "；".join(str(x) for x in spec.get("objectives") or []))
        print("- 工具：skills=" + (", ".join(tools.get("skills") or []) or "—")
              + " · devices=" + (", ".join(tools.get("devices") or []) or "—")
              + " · mcp=" + (", ".join(tools.get("mcp") or []) or "—"))
        for i, out in enumerate(spec.get("outputs") or [], 1):
            print(f"- 输出 {i}：{out.get('name')}（{out.get('format')}）→ {out.get('path')}；标准：{out.get('standard')}")
        print("- 标准：" + "；".join(str(x) for x in spec.get("standards") or []))
        print("- 审批门：" + ("；".join(str(x) for x in spec.get("approval_gates") or []) or "—"))
        print("- 边界：" + "；".join(str(x) for x in spec.get("boundaries") or []))
    print(f"- 本线知识目录：{', '.join(kds) or '—'}（{len(knowledge_files)} 篇 Markdown）")
    print(f"- 工作流：{', '.join(w['name'] for w in bullets) or '—'}")
    print(f"- 审批门：所有标 🔒 的步骤必须停下等饲主确认\n")
    print(brief_path.read_text(encoding="utf-8").strip(), "\n")
    print("## 本线知识文件（专家可读取）\n")
    for f in knowledge_files:
        print(f"- {f}")
    return 0


def cmd_check(root: Path, as_json: bool) -> int:
    res = validate(root)
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"business-lines check: {len(res['errors'])} errors, {len(res['warnings'])} warnings · "
              f"{res.get('lines', 0)} lines ({res.get('connected', 0)} connected / {res.get('pending', 0)} pending)")
        for e in res["errors"]:
            print(f"  ERROR: {e}")
        for w in res["warnings"]:
            print(f"  WARN:  {w}")
        if res["ok"]:
            print("OK")
    return 0 if res["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="business_lines", description="业务线共享底座（只读 CLI）")
    p.add_argument("--root", default=None, help="仓库根（默认自动定位）")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="校验注册表与知识/技能引用")
    sub.add_parser("list", help="列出业务线")
    sp = sub.add_parser("show", help="查看业务线工作流与步骤")
    sp.add_argument("line")
    ep = sub.add_parser("expert", help="生成条线专家简报（吃本线知识子目录）")
    ep.add_argument("line")
    args = p.parse_args(argv)
    root = find_root(Path(args.root) if args.root else None)
    if args.cmd == "check":
        return cmd_check(root, args.json)
    if args.cmd == "list":
        return cmd_list(root, args.json)
    if args.cmd == "show":
        return cmd_show(root, args.line, args.json)
    if args.cmd == "expert":
        return cmd_expert(root, args.line, args.json)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
