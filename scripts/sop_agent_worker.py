#!/usr/bin/env python3
"""SOP 自动上工 worker：把定时调度停在 agent_ready 的内部节点自动领卡并交付。

定位：
- 定时业务线（默认内容线：趋势日报 / 博主全链路 / 视频创作研习）跑完 script 节点后，
  遇到 agent 节点不再等饲主手动领卡——worker 自动 claim → 调 headless claude 执行节点 →
  deliver，gateway 接着推进下游 script 节点。
- 对外审批节点（SOP node `approval: true` 或注册表 step `approval/kind=approval`）默认不碰：
  停在 agent_ready 等饲主在业务线步骤卡点「通过」；批准后（approved_by 非空）worker 才执行；
  「驳回」会把节点记失败并停住运行（页面可重试）。
- 到审批门时通过手机端通知队列 proactive 提醒饲主（每节点只提醒一次，状态文件去重）。
- 优先走 gateway HTTP（/api/runs* + claim/deliver），gateway 不可达时进程内 SopEngine 回退。

CLI（仓库根目录）：
    python3 scripts/sop_agent_worker.py tick [--dry-run] [--max-nodes N] [--gateway URL] [--sop ID]
    python3 scripts/sop_agent_worker.py status
    python3 scripts/sop_agent_worker.py selftest
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOPS_DIR = ROOT / "knowledge" / "sops"
REGISTRY_PATH = ROOT / "knowledge" / "orgs" / "business-lines.json"
GATEWAY_DEFAULT = os.environ.get("WB_GATEWAY", "http://127.0.0.1:8790")
PROACTIVE_CLI = ROOT / "skills" / "hardware" / "phone-use" / "scripts" / "notify_queue" / "cli.py"
DEFAULT_SOPS = ["sop-trend-daily", "sop-blogger-loop", "sop-video-craft-study"]
WORKER_NAME = os.environ.get("WB_SOP_WORKER_NAME", "niji-agent")
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_ACTIVE_RUN_STATUS = ("running", "waiting_agent")


def _now() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _log(msg: str) -> None:
    print(f"{_now()} {msg}", flush=True)


def _data_dir() -> Path:
    base = ROOT / ".agent" / "data"
    try:
        cfg = json.loads((ROOT / ".agent" / "config.json").read_text(encoding="utf-8"))
        if cfg.get("data_dir"):
            p = Path(cfg["data_dir"])
            base = p if p.is_absolute() else ROOT / p
    except (OSError, ValueError):
        pass
    return base


def _state_path() -> Path:
    env = os.environ.get("WB_SOP_WORKER_STATE")
    return Path(env) if env else (_data_dir() / "runtime" / "sop-worker-state.json")


def _load_state() -> dict:
    try:
        d = json.loads(_state_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def allowed_sops(cli_sop: str = "") -> list[str]:
    if cli_sop:
        return [cli_sop]
    env = (os.environ.get("WB_SOP_WORKER_SOPS") or "").strip()
    if env:
        return [x.strip() for x in env.split(",") if x.strip()]
    out = list(DEFAULT_SOPS)
    # 业务线注册表里的定时工作流（runner=sop 或 run_mode=scheduled）都纳入自动上工；
    # cron 自跑的工作流、手动触发的不纳入。
    try:
        reg = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        reg = {}
    for line in reg.get("lines") or []:
        for wf in line.get("workflows") or []:
            sop_id = str(wf.get("sop_id") or "")
            sch = wf.get("schedule") or {}
            scheduled = wf.get("run_mode") == "scheduled" or sch.get("runner") == "sop"
            if sop_id and scheduled and sch.get("runner") != "cron" and sop_id not in out:
                out.append(sop_id)
    return out


# ------------------------------------------------ 规格 / 注册表

def load_specs() -> dict[str, dict]:
    specs: dict[str, dict] = {}
    if SOPS_DIR.is_dir():
        for f in sorted(SOPS_DIR.glob("*.json")):
            try:
                spec = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            specs[str(spec.get("id") or f.stem)] = spec
    return specs


def load_registry_map() -> dict[str, dict]:
    """sop_id → {line, workflow, steps{sop_node: step}, approvals{sop_node: bool}}。"""
    out: dict[str, dict] = {}
    try:
        reg = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    lines = reg.get("lines") or []
    by_id = {str(l.get("id")): l for l in lines}
    for line in lines:
        lid = str(line.get("id") or "")
        refs = []
        for rid in line.get("knowledge_ref_lines") or []:
            target = by_id.get(str(rid))
            if target and target.get("status") == "connected":
                refs.append({"line_id": str(rid), "name": target.get("name") or str(rid),
                             "dirs": [str(d) for d in (target.get("knowledge_dirs") or [])]})
        for wf in line.get("workflows") or []:
            sid = str(wf.get("sop_id") or "")
            if not sid:
                continue
            steps: dict[str, dict] = {}
            approvals: dict[str, bool] = {}
            for st in wf.get("steps") or []:
                key = str(st.get("sop_node") or st.get("id"))
                steps[key] = st
                approvals[key] = bool(st.get("approval")) or st.get("kind") == "approval"
            out[sid] = {"line_name": line.get("name") or lid,
                        "line_id": lid, "wf_name": wf.get("name") or wf.get("id"),
                        "steps": steps, "approvals": approvals,
                        "knowledge_dirs": [str(d) for d in (line.get("knowledge_dirs") or [])],
                        "knowledge_refs": refs}
    return out


def node_is_approval(spec_node: dict, reg_entry: dict | None, nid: str) -> bool:
    if bool(spec_node.get("approval")):
        return True
    if reg_entry and (reg_entry.get("approvals") or {}).get(nid):
        return True
    return False


# ------------------------------------------------ gateway / 引擎客户端

class EngineClient:
    """同进程内调用 gateway HTTP；不可达/失败时回退到进程内 SopEngine。"""

    def __init__(self, gateway: str = GATEWAY_DEFAULT, timeout: float = 15.0):
        self.gateway = (gateway or GATEWAY_DEFAULT).rstrip("/")
        self.timeout = timeout
        self._local = None
        self._local_failed = False

    def _engine(self):
        if self._local is None:
            sys.path.insert(0, str(ROOT / "runtime" / "src"))
            from workbench import sop as sop_engine  # type: ignore
            self._local = sop_engine.SopEngine()
        return self._local

    def _http(self, method: str, path: str, body: dict | None = None):
        data = json.dumps(body or {}).encode("utf-8") if method == "POST" else None
        req = urllib.request.Request(self.gateway + path, data=data, method=method,
                                     headers={"Accept": "application/json",
                                              "Content-Type": "application/json"})
        with _OPENER.open(req, timeout=self.timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}

    def list_runs(self, limit: int = 50) -> list[dict]:
        if not self._local_failed:
            try:
                rows = self._http("GET", f"/api/runs?limit={int(limit)}&stats=0")
                if isinstance(rows, list):
                    return rows
            except Exception:  # noqa: BLE001 — 回退本地引擎
                self._local_failed = True
        return self._engine().runs(limit=limit, with_stats=False)

    def run_detail(self, rid: str) -> dict | None:
        if not self._local_failed:
            try:
                d = self._http("GET", f"/api/runs/{urllib.parse.quote(rid, safe='')}")
                return d if isinstance(d, dict) else None
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return None
                self._local_failed = True
            except Exception:  # noqa: BLE001
                self._local_failed = True
        return self._engine().run_detail(rid)

    def claim(self, rid: str, nid: str, by: str) -> tuple[bool, str]:
        if not self._local_failed:
            try:
                self._http("POST", f"/api/runs/{urllib.parse.quote(rid, safe='')}/nodes/"
                                   f"{urllib.parse.quote(nid, safe='')}/claim", {"by": by})
                return True, ""
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")[:300]
                try:
                    detail = json.loads(body).get("detail") or body
                except ValueError:
                    detail = body
                return False, str(detail)
            except Exception:  # noqa: BLE001
                self._local_failed = True
        ok, msg = self._engine().claim(rid, nid, by)
        return ok, msg

    def deliver(self, rid: str, nid: str, by: str, outcome: str, summary: str) -> tuple[bool, str, dict | None]:
        if not self._local_failed:
            try:
                d = self._http("POST", f"/api/runs/{urllib.parse.quote(rid, safe='')}/nodes/"
                                     f"{urllib.parse.quote(nid, safe='')}/deliver",
                               {"by": by, "outcome": outcome, "summary": summary})
                return True, "", d if isinstance(d, dict) else None
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")[:300]
                return False, body, None
            except Exception:  # noqa: BLE001
                self._local_failed = True
        eng = self._engine()
        ok, msg = eng.deliver(rid, nid, by, outcome, summary)
        if ok:
            eng.advance(rid)
        return ok, msg, eng.run_detail(rid)


# ------------------------------------------------ 候选节点 / 审批提醒

def select_candidate(detail: dict, spec: dict, reg_entry: dict | None) -> dict | None:
    """挑第一个可自动上工的 agent_ready 节点（审批节点须已获饲主批准）。"""
    if not detail or detail.get("status") not in _ACTIVE_RUN_STATUS:
        return None
    spec_nodes = {str(n.get("id")): n for n in (spec or {}).get("nodes") or []}
    for n in detail.get("nodes") or []:
        if n.get("status") != "agent_ready":
            continue
        nid = str(n.get("node") or "")
        sn = spec_nodes.get(nid)
        if sn is None:
            continue
        approval = node_is_approval(sn, reg_entry, nid)
        if approval and not n.get("approved_by"):
            continue
        return {"run_id": detail.get("id"), "sop_id": detail.get("sop_id"), "node": n,
                "spec_node": sn, "approval": approval}
    return None


def pending_approval_nodes(detail: dict, spec: dict, reg_entry: dict | None) -> list[dict]:
    out = []
    if not detail:
        return out
    spec_nodes = {str(n.get("id")): n for n in (spec or {}).get("nodes") or []}
    for n in detail.get("nodes") or []:
        if n.get("status") != "agent_ready":
            continue
        nid = str(n.get("node") or "")
        sn = spec_nodes.get(nid)
        if sn is None:
            continue
        if node_is_approval(sn, reg_entry, nid) and not n.get("approved_by"):
            out.append(n)
    return out


def approval_notice_text(detail: dict, spec: dict, reg_entry: dict | None, nid: str) -> str:
    line_name = (reg_entry or {}).get("line_name") or "业务线"
    wf_name = (reg_entry or {}).get("wf_name") or spec.get("name") or detail.get("sop_id")
    st = ((reg_entry or {}).get("steps") or {}).get(nid) or {}
    step_name = st.get("name") or nid
    return (f"饲主饲主，{line_name}的「{wf_name}」已经自动跑到「{step_name}」啦，"
            "这一步要你验收审批。去 Niji 应用里的业务线点「通过」或「驳回」就行。")


def send_proactive(text: str, timeout: float = 25.0) -> tuple[bool, str]:
    if os.environ.get("WB_SOP_WORKER_NO_NOTIFY") == "1":
        return True, "skipped"
    if not PROACTIVE_CLI.is_file():
        return False, "proactive cli missing"
    env = {**os.environ, "PHONE_LOCK_TIMEOUT": os.environ.get("PHONE_LOCK_TIMEOUT", "10")}
    try:
        cp = subprocess.run([sys.executable, str(PROACTIVE_CLI), "proactive", "--text", text,
                             "--source", "proactive"],
                            capture_output=True, text=True, timeout=timeout, env=env, cwd=str(ROOT))
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    lines = (cp.stdout or "").strip().splitlines()
    try:
        payload = json.loads(lines[-1]) if lines else {}
    except ValueError:
        payload = {}
    if cp.returncode == 0 and payload.get("ok"):
        return True, "ok"
    return False, (payload.get("note") or payload.get("error") or cp.stderr or "proactive failed")[:200]


def notify_approvals(client: EngineClient, specs: dict, regmap: dict, detail: dict) -> list[str]:
    """到对外审批门时提醒饲主（每 run:node 只发一次）。"""
    sent: list[str] = []
    rid = str(detail.get("id") or "")
    sop_id = str(detail.get("sop_id") or "")
    spec = specs.get(sop_id) or {}
    reg_entry = regmap.get(sop_id)
    pending = pending_approval_nodes(detail, spec, reg_entry)
    if not pending:
        return sent
    state = _load_state()
    notified = state.setdefault("notified_approvals", {})
    dirty = False
    for n in pending:
        nid = str(n.get("node") or "")
        key = f"{rid}:{nid}"
        if key in notified:
            continue
        text = approval_notice_text(detail, spec, reg_entry, nid)
        ok, msg = send_proactive(text)
        if ok:
            notified[key] = _now()
            dirty = True
            sent.append(text)
            _log(f"approval notice sent for {key}")
        else:
            _log(f"approval notice failed for {key}: {msg}")
    if dirty:
        _save_state(state)
    return sent


def notify_delivery(detail: dict, reg_entry: dict | None, spec: dict, nid: str,
                    ok_node: bool, summary: str, new_detail: dict | None) -> list[str]:
    """节点交付后的进展推送：失败提醒（每 run:node 一次）+ 整条流程跑完提醒。"""
    sent: list[str] = []
    rid = str(detail.get("id") or "")
    line_name = (reg_entry or {}).get("line_name") or "业务线"
    wf_name = (reg_entry or {}).get("wf_name") or spec.get("name") or detail.get("sop_id")
    st = ((reg_entry or {}).get("steps") or {}).get(nid) or {}
    step_name = st.get("name") or nid
    items: list[tuple[str, str]] = []
    if not ok_node:
        tail = re.sub(r"\s+", " ", (summary or "").strip())[:100]
        items.append((f"{rid}:{nid}:fail",
                      f"饲主饲主，{line_name}的「{wf_name}」在「{step_name}」这一步自动上工失败了：{tail}。"))
    elif (new_detail or {}).get("status") == "done":
        items.append((f"{rid}:run-done",
                      f"饲主饲主，{line_name}的「{wf_name}」整条流程跑完啦，去 Niji 应用里的业务线看看结果叭。"))
    if not items:
        return sent
    state = _load_state()
    notified = state.setdefault("notified_deliveries", {})
    dirty = False
    for key, text in items:
        if key in notified:
            continue
        ok, msg = send_proactive(text)
        if ok:
            notified[key] = _now()
            dirty = True
            sent.append(text)
            _log(f"delivery notice sent for {key}")
        else:
            _log(f"delivery notice failed for {key}: {msg}")
    if dirty:
        _save_state(state)
    return sent


# ------------------------------------------------ 节点执行（headless claude）

def _claude_bin() -> str:
    env = os.environ.get("WB_SOP_WORKER_CLAUDE")
    if env:
        return env
    found = shutil.which("claude")
    if found:
        return found
    cand = Path.home() / ".nvm" / "versions" / "node" / "v24.14.1" / "bin" / "claude"
    return str(cand)


def _proxy_env(base: dict | None = None) -> dict:
    env = dict(base or os.environ)
    for k in list(env):
        if k.startswith("CLAUDE") or k in ("AI_AGENT", "CLAUDECODE"):
            env.pop(k, None)
    # 每次都重新探测（wsl_proxy_pick 优先本地中继），覆盖继承的过期代理 env
    picker = ROOT / "scripts" / "wsl_proxy_pick.sh"
    line = ""
    if picker.is_file():
        try:
            cp = subprocess.run(["bash", str(picker)], capture_output=True, text=True, timeout=10)
            proxy = (cp.stdout or "").strip().splitlines()
            line = proxy[0].strip() if proxy else ""
        except Exception:  # noqa: BLE001
            line = ""
    for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        if line.startswith("http"):
            env[k] = line
        else:
            env.pop(k, None)
    env["NO_PROXY"] = ("localhost,127.0.0.1,::1,100.64.0.3,100.64.0.1,100.64.0.2,"
                       "niji-phone,mar-lx3a,.example.ts.net,.ts.net,192.168.1.10,192.168.1.20")
    env["no_proxy"] = env["NO_PROXY"]
    return env


def build_prompt(detail: dict, spec: dict, reg_entry: dict | None, cand: dict) -> str:
    rid = str(detail.get("id") or "")
    sop_id = str(detail.get("sop_id") or "")
    nid = str(cand["node"].get("node") or "")
    sn = cand["spec_node"]
    st = sn.get("station") or {}
    skill = str(st.get("skill") or "")
    action = str(st.get("action") or "")
    acceptance = str(sn.get("acceptance") or "")
    date_s = str(detail.get("started") or "")[:10] or datetime.now().strftime("%Y-%m-%d")
    reg_step = ((reg_entry or {}).get("steps") or {}).get(nid) or {}
    step_name = reg_step.get("name") or nid
    skill_dir = ROOT / "skills" / skill if skill else ROOT / "skills"
    approved = bool(cand.get("approval"))
    approval_line = ""
    if approved:
        approval_line = (f"\n【饲主已批准本步】批准人：{cand['node'].get('approved_by')}，"
                         f"批准时间：{cand['node'].get('approved_at')}。本步是对外审批步骤，"
                         "只执行本步验收标准要求的对外动作，其余外部动作一律不要做。\n")
    kd = (reg_entry or {}).get("knowledge_dirs") or []
    refs = (reg_entry or {}).get("knowledge_refs") or []
    knowledge_line = ""
    if kd or refs:
        parts = []
        if kd:
            parts.append("本线知识库（可读，写内容写本线对应目录或 skill 数据目录）：" + "、".join(kd))
        if refs:
            ref_txt = "；".join(f"{r.get('name')}：" + "、".join(r.get("dirs") or []) for r in refs)
            parts.append("其他业务线知识库（只读参考素材，禁止修改）：" + ref_txt)
            parts.append("可把这些其他线的内容/调研成果当素材参考来丰富选题与脚本，"
                         "引用时注明来源，不把参考资料写成亲历，不编造事实。")
        knowledge_line = "\n知识目录参考：\n- " + "\n- ".join(parts) + "\n"
    return f"""你是 open-worlddive 的 SOP 自动上工 agent（工作台定时任务自动执行）。
仓库根目录：{ROOT}
运行 ID：{rid}
SOP：{sop_id}「{(spec or {}).get('name') or sop_id}」
节点：{nid}「{step_name}」
技能：{skill} · 动作：{action}
技能目录：{skill_dir}
节点日期：{date_s}
验收标准：{acceptance}
{approval_line}{knowledge_line}
请严格按本 skill 的文档执行这一个节点：
1. 先读技能目录下的 SKILL.md 与该 action 相关的 references（如 nodes.md / rules.md / e2e-runbook.md 等），补齐必要上下文；可按需读下游/上游数据目录里的输入文件。
2. 完成本节点职责并落盘产出，逐条对照验收标准自检；事实、数字、来源必须可回查，不编造数据/经历。
3. 路径与边界：所有相对路径都从仓库根目录 {ROOT} 解析；项目目录（如 business/<slug>/）直接建在
   {ROOT}/business/ 下，不要使用 .agent/workspaces/ 下的 agent 工作区，也不要调用 mcp__localfiles__workspace；
   一般读写文件用 Bash / Read / Write / Edit 即可。
   不做本节点之外的外部动作（不发布/不投稿/不对外发言/不提交 PR/不发消息/不改系统配置）；
   不改 evals/ 下的冻结考卷；不动仓库外部的参考项目；不执行 git commit / git push；
   运行数据写工作台数据目录（.agent/data/...），知识沉淀写对应 knowledge/ 目录。
4. 完成后在最后单独输出一行 JSON（不要代码块）：{{"ok": true, "summary": "一句话交付说明"}}
   如果确实无法完成或验收不通过，输出 {{"ok": false, "summary": "未完成原因"}}。
"""


def parse_claude_result(stdout: str, rc: int) -> tuple[bool, str]:
    text = (stdout or "").strip()
    for raw in reversed(text.splitlines()):
        line = raw.strip().strip("`").strip()
        if not (line.startswith("{") and line.endswith("}")):
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and "ok" in d:
            summary = str(d.get("summary") or "").strip()[:300]
            return bool(d.get("ok")), summary or ("自动上工完成" if d.get("ok") else "自动上工失败")
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    tail = lines[-1][:200] if lines else ""
    if rc == 0:
        return True, tail or "自动上工完成"
    return False, ("自动上工失败：" + (tail or f"rc={rc}"))[:300]


def invoke_claude(prompt: str, timeout: float) -> tuple[int, str, str]:
    cmd = [_claude_bin(), "-p", prompt, "--output-format", "text",
           "--allowedTools", "Bash,Read,Write,Edit,Glob,Grep,WebFetch,WebSearch"]
    env = _proxy_env()
    env["PATH"] = env.get("PATH", "") + ":~/.local/bin:~/.nvm/versions/node/v24.14.1/bin"
    try:
        cp = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                            timeout=timeout, env=env)
        return cp.returncode, cp.stdout or "", cp.stderr or ""
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        return -1, out, f"超时（>{timeout:g}s）"
    except OSError as exc:
        return -1, "", f"启动失败：{exc}"


def _node_timeout(spec_node: dict) -> float:
    env = os.environ.get("WB_SOP_WORKER_TIMEOUT")
    if env:
        try:
            return max(10.0, float(env))
        except ValueError:
            pass
    st = spec_node.get("station") or {}
    try:
        v = float(st.get("timeout_s") or 0)
    except (TypeError, ValueError):
        v = 0
    return v if v > 0 else 900.0


# ------------------------------------------------ tick

def tick(gateway: str = GATEWAY_DEFAULT, dry_run: bool = False, max_nodes: int = 1,
         sop_filter: str = "") -> dict:
    client = EngineClient(gateway)
    specs = load_specs()
    regmap = load_registry_map()
    allow = set(allowed_sops(sop_filter))
    runs = client.list_runs(limit=50)
    # 每条 SOP 只看最近一次运行：历史遗留的 waiting_agent/running 旧运行不自动消耗 token
    latest: dict[str, dict] = {}
    for r in runs:
        sid = str(r.get("sop_id") or "")
        if sid in allow and sid not in latest:
            latest[sid] = r
    active = [r for r in latest.values() if r.get("status") in _ACTIVE_RUN_STATUS]
    result = {"acted": [], "notices": [], "active_runs": len(active)}

    # 1) 先扫一遍活跃运行的审批门提醒（不依赖本轮是否执行节点）
    details: dict[str, dict] = {}
    for r in active:
        rid = str(r.get("id") or "")
        d = client.run_detail(rid)
        if not d:
            continue
        details[rid] = d
        if not dry_run:
            result["notices"] += notify_approvals(client, specs, regmap, d)

    # 2) 自动上工内部 agent 节点 / 已批准的审批节点（每轮最多 max_nodes 个）
    acted = 0
    while acted < max_nodes:
        picked = None
        for r in active:
            rid = str(r.get("id") or "")
            d = details.get(rid) or client.run_detail(rid)
            if not d or d.get("status") not in _ACTIVE_RUN_STATUS:
                continue
            cand = select_candidate(d, specs.get(d.get("sop_id")), regmap.get(str(d.get("sop_id"))))
            if cand:
                picked = (d, cand)
                break
        if not picked:
            break
        detail, cand = picked
        rid, nid = str(detail.get("id")), str(cand["node"].get("node"))
        spec = specs.get(str(detail.get("sop_id"))) or {}
        reg_entry = regmap.get(str(detail.get("sop_id")))
        tag = f"{detail.get('sop_id')}/{rid}/{nid}" + ("（已批准审批步）" if cand.get("approval") else "")
        if dry_run:
            _log(f"dry-run would run {tag}")
            result["acted"].append({"run": rid, "node": nid, "dry_run": True})
            break
        ok, msg = client.claim(rid, nid, WORKER_NAME)
        if not ok:
            _log(f"claim skipped {tag}: {msg}")
            break
        _log(f"claimed {tag}, running headless claude")
        prompt = build_prompt(detail, spec, reg_entry, cand)
        timeout = _node_timeout(cand["spec_node"])
        rc, out, err = invoke_claude(prompt, timeout)
        ok_node, summary = parse_claude_result(out + ("\n" + err if err and rc != 0 else ""), rc)
        summary = summary[:300]
        dok, dmsg, nd = client.deliver(rid, nid, WORKER_NAME,
                                       "done" if ok_node else "fail", summary)
        if not dok:
            _log(f"deliver failed {tag}: {dmsg}")
            result["acted"].append({"run": rid, "node": nid, "ok": False, "error": dmsg})
            break
        _log(f"delivered {tag} outcome={'done' if ok_node else 'fail'} summary={summary[:120]}")
        result["acted"].append({"run": rid, "node": nid, "ok": ok_node, "summary": summary})
        acted += 1
        if nd:
            details[rid] = nd
            result["notices"] += notify_delivery(detail, reg_entry, spec, nid, ok_node, summary, nd)
            result["notices"] += notify_approvals(client, specs, regmap, nd)
            if nd.get("status") not in _ACTIVE_RUN_STATUS:
                active = [r for r in active if str(r.get("id")) != rid]
    result["ok"] = True
    return result


def status(gateway: str = GATEWAY_DEFAULT) -> dict:
    client = EngineClient(gateway)
    specs = load_specs()
    regmap = load_registry_map()
    allow = set(allowed_sops())
    latest: dict[str, dict] = {}
    stale_dates: dict[str, str] = {}
    for r in client.list_runs(limit=50):
        sid = str(r.get("sop_id") or "")
        if sid not in allow:
            continue
        if sid in latest:
            if r.get("status") in _ACTIVE_RUN_STATUS:
                stale_dates[sid] = str(r.get("started") or "")[:16]
            continue
        latest[sid] = r
    out = []
    for r in latest.values():
        if r.get("status") not in _ACTIVE_RUN_STATUS:
            continue
        d = client.run_detail(str(r.get("id")))
        if not d:
            continue
        sop_id = str(d.get("sop_id"))
        spec = specs.get(sop_id) or {}
        entry = regmap.get(sop_id)
        out.append({
            "run": d.get("id"), "sop": sop_id, "status": d.get("status"),
            "auto_candidate": (select_candidate(d, spec, entry) or {}).get("node", {}).get("node"),
            "pending_approvals": [n.get("node") for n in pending_approval_nodes(d, spec, entry)],
        })
    return {"runs": out, "stale_ignored": stale_dates, "state": _load_state()}


# ------------------------------------------------ selftest

def selftest() -> int:
    import tempfile
    global SOPS_DIR, REGISTRY_PATH
    ok = True

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal ok
        print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" — {detail}" if detail and not cond else ""))
        if not cond:
            ok = False

    # --- 纯函数断言
    check("parse ok json", parse_claude_result('log line\n{"ok": true, "summary": "搞定"}', 0)
          == (True, "搞定"))
    check("parse fail json", parse_claude_result('{"ok": false, "summary": "缺来源"}', 0)
          == (False, "缺来源"))
    check("parse rc nonzero without json", parse_claude_result("boom", 2)[0] is False)

    tmp = Path(tempfile.mkdtemp(prefix="sop_worker_test_"))
    sys.path.insert(0, str(ROOT / "runtime" / "src"))
    from workbench import sop as sop_mod  # type: ignore

    skills_dir = tmp / "skills"
    skill_dir = skills_dir / "demo" / "skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: demo-skill\n---\n# demo\n", encoding="utf-8")
    specs_dir = tmp / "sops"
    specs_dir.mkdir()
    spec = {
        "id": "sop-test", "name": "测试 SOP",
        "nodes": [
            {"id": "n1", "station": {"skill": "demo/skill", "action": "draft", "kind": "agent"},
             "acceptance": "产出草稿"},
            {"id": "n2", "station": {"skill": "demo/skill", "action": "publish", "kind": "agent"},
             "acceptance": "对外发布", "approval": True, "deps": ["n1"]},
        ],
    }
    (specs_dir / "sop-test.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    registry = {"version": 1, "lines": [{"id": "demo", "name": "演示线", "workflows": [{
        "id": "wf-demo", "name": "演示工作流", "run_mode": "scheduled", "sop_id": "sop-test",
        "steps": [
            {"id": "s1", "name": "写草稿", "sop_node": "n1", "kind": "agent", "acceptance": "产出草稿"},
            {"id": "s2", "name": "对外发布", "sop_node": "n2", "kind": "approval",
             "approval": True, "acceptance": "对外发布"},
        ]}]}]}
    reg_path = tmp / "business-lines.json"
    reg_path.write_text(json.dumps(registry, ensure_ascii=False), encoding="utf-8")

    fake_claude = tmp / "fake_claude.sh"
    fake_claude.write_text('#!/bin/sh\necho "working..."\necho \'{"ok": true, "summary": "fake 节点完成"}\'\n',
                           encoding="utf-8")
    fake_claude.chmod(0o755)

    old_globals = (SOPS_DIR, REGISTRY_PATH, sop_mod.SOPS_DIR, sop_mod.DB_PATH, sop_mod.resolve_skill_dir)
    old_env = {k: os.environ.get(k) for k in (
        "WB_SOP_WORKER_GATEWAY", "WB_SOP_WORKER_CLAUDE", "WB_SOP_WORKER_STATE",
        "WB_SOP_WORKER_NO_NOTIFY", "WB_SOP_WORKER_SOPS", "WB_SOP_WORKER_TIMEOUT")}
    try:
        SOPS_DIR = specs_dir  # type: ignore[assignment]
        REGISTRY_PATH = reg_path  # type: ignore[assignment]
        sop_mod.SOPS_DIR = specs_dir
        sop_mod.DB_PATH = tmp / "sop.sqlite"
        sop_mod.resolve_skill_dir = lambda ref: skill_dir  # type: ignore[assignment]
        os.environ.update({
            "WB_SOP_WORKER_GATEWAY": "http://127.0.0.1:9",  # 强制本地引擎回退
            "WB_SOP_WORKER_CLAUDE": str(fake_claude),
            "WB_SOP_WORKER_STATE": str(tmp / "worker-state.json"),
            "WB_SOP_WORKER_NO_NOTIFY": "1",
            "WB_SOP_WORKER_SOPS": "sop-test",
            "WB_SOP_WORKER_TIMEOUT": "30",
        })
        eng = sop_mod.SopEngine()
        rid, err = eng.start("sop-test")
        check("engine start test sop", rid is not None, err)
        eng.advance(rid)
        d = eng.run_detail(rid)
        check("n1 agent_ready initially", d["nodes"][0]["status"] == "agent_ready"
              and d["nodes"][1]["status"] == "pending", str(d["nodes"]))

        res = tick(gateway="http://127.0.0.1:9", max_nodes=2)
        check("worker claimed and delivered n1", len(res["acted"]) == 1 and res["acted"][0]["node"] == "n1"
              and res["acted"][0]["ok"] is True, str(res))
        d = eng.run_detail(rid)
        check("n1 done, n2 waits for owner approval (not auto-run)",
              d["nodes"][0]["status"] == "done" and d["nodes"][1]["status"] == "agent_ready"
              and d["nodes"][1]["approval"] is True and not d["nodes"][1].get("approved_by"),
              str(d["nodes"]))
        check("run waiting_agent at approval gate", d["status"] == "waiting_agent", str(d["status"]))

        spec_cand = select_candidate(d, load_specs()["sop-test"], load_registry_map().get("sop-test"))
        check("approval node skipped by auto worker", spec_cand is None, str(spec_cand))

        ok_ap, msg = eng.approve(rid, "n2", "饲主")
        check("owner approve works", ok_ap, msg)
        d = eng.run_detail(rid)
        check("approved_by recorded", d["nodes"][1].get("approved_by") == "饲主", str(d["nodes"][1]))
        res2 = tick(gateway="http://127.0.0.1:9", max_nodes=1)
        check("worker executes approved n2", len(res2["acted"]) == 1 and res2["acted"][0]["node"] == "n2",
              str(res2))
        d = eng.run_detail(rid)
        check("run done after approved node delivered", d["status"] == "done", str(d["status"]))

        # 驳回 → failed → 重试 → 重新审批
        rid2, _ = eng.start("sop-test")
        eng.advance(rid2)
        tick(gateway="http://127.0.0.1:9", max_nodes=1)
        ok_rj, msg = eng.reject(rid2, "n2", "饲主", "先不发")
        check("owner reject works", ok_rj, msg)
        d2 = eng.run_detail(rid2)
        check("reject marks failed and stops run",
              d2["status"] == "failed" and d2["nodes"][1]["status"] == "failed"
              and "驳回" in (d2["nodes"][1].get("summary") or ""), str(d2))
        check("non-approval node reject refused",
              eng.reject(rid2, "n1", "饲主")[0] is False)
        ok_rt, msg = eng.retry(rid2, "n2", "饲主")
        check("retry approval node clears approval and becomes agent_ready",
              ok_rt and eng.run_detail(rid2)["nodes"][1]["status"] == "agent_ready"
              and not eng.run_detail(rid2)["nodes"][1].get("approved_by"), msg)

        # 审批提醒文案
        text = approval_notice_text(eng.run_detail(rid2), load_specs()["sop-test"],
                                    load_registry_map().get("sop-test"), "n2")
        check("approval notice text mentions step and action",
              "对外发布" in text and "通过" in text and "驳回" in text, text)
        # 提醒去重
        res3 = tick(gateway="http://127.0.0.1:9", max_nodes=0)
        state = json.loads(Path(os.environ["WB_SOP_WORKER_STATE"]).read_text(encoding="utf-8"))
        check("approval notice recorded once in state",
              any(k.endswith(":n2") for k in (state.get("notified_approvals") or {})),
              str(state))
    finally:
        SOPS_DIR, REGISTRY_PATH = old_globals[0], old_globals[1]
        sop_mod.SOPS_DIR, sop_mod.DB_PATH, sop_mod.resolve_skill_dir = old_globals[2], old_globals[3], old_globals[4]
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)

    print("sop_agent_worker selftest:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="SOP 自动上工 worker（内部 agent 节点自动领卡交付；对外审批门等饲主）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("tick", help="扫描活跃运行并自动执行一个可上工节点")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--max-nodes", type=int, default=1)
    p.add_argument("--gateway", default=GATEWAY_DEFAULT)
    p.add_argument("--sop", default="", help="只处理指定 SOP ID（调试用）")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("status", help="查看活跃运行与可上工/待审批节点")
    p.add_argument("--gateway", default=GATEWAY_DEFAULT)
    sub.add_parser("selftest")
    args = ap.parse_args(argv)
    if args.cmd == "selftest":
        return selftest()
    if args.cmd == "status":
        print(json.dumps(status(args.gateway), ensure_ascii=False, indent=2))
        return 0
    res = tick(gateway=args.gateway, dry_run=args.dry_run, max_nodes=max(0, args.max_nodes),
               sop_filter=args.sop)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
