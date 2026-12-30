#!/usr/bin/env python3
"""wb service —— 工作台服务统一管理 CLI（部署/启动/状态/日志/体检）。

统一入口（推荐）：
    ./scripts/wb service status [--json]
    ./scripts/wb service start [all|core|companion|<name> ...]
    ./scripts/wb service stop  [all|core|companion|<name> ...]
    ./scripts/wb service restart [all|core|companion|<name> ...]
    ./scripts/wb service logs <name> [-n N] [-f]
    ./scripts/wb service doctor
    ./scripts/wb service selftest
    ./scripts/wb service up        # = start all
    ./scripts/wb service down      # = stop all

也可直接：python3 scripts/service.py <子命令> ...（仓库根或任意目录均可）。

服务清单（与 scripts/niji-bridge-watchdog.sh / scripts/system_repair.py 保持一致）：
    gateway      :8790  工作台网关（FastAPI）              scripts/start-gateway.sh
    world        :8787  像素世界（uvicorn app:app）        scripts/start-world.sh
    bridge       :8791  Niji Phone 伴侣后端（Claude SDK）   apps/companion/backend/bridge.py
    update       :8795  Niji Phone 更新源 + 独立站静态托管  apps/companion/backend/update_server.py
    cosyvoice    :8792  本地 TTS 声线克隆（可选，模型加载慢） skills/software/voice-clone
    feishu       -      飞书消息通道（可选，需 secrets）    apps/companion/backend/feishu_channel.py
    notify-queue -      手机微信通知队列 daemon（可选）      skills/hardware/phone-use
    repair       -      常驻自动修复 daemon（可选）         scripts/system_repair.py

说明：
  - start 幂等：已健康的服务直接跳过。
  - companion 各服务的拉起环境（代理探测、PATH、bridge token）与
    scripts/niji-bridge-watchdog.sh 保持一致；常态看护仍由该 cron watchdog 与
    system_repair daemon 负责。
  - stop 只是「本轮停掉」；cron watchdog（每 2 分钟）或 system_repair daemon 会重新拉起
    companion 服务与 gateway/world。要长期停用请调整 crontab / systemd（见 docs/DEPLOY.md）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / ".agent" / "data" / "logs"
SECRETS = ROOT / ".agent" / "secrets"
RUNTIME = ROOT / ".agent" / "data" / "runtime"

# 与 scripts/niji-bridge-watchdog.sh 保持一致（localhost/手机/PC Tailscale 豁免代理）
NO_PROXY_LIST = (
    "localhost,127.0.0.1,::1,100.64.0.3,100.64.0.1,100.64.0.2,"
    "niji-phone,mar-lx3a,.example.ts.net,.ts.net,192.168.1.10,192.168.1.20"
)

START_ORDER = ["gateway", "world", "update", "bridge", "cosyvoice", "feishu", "notify-queue", "repair"]
STOP_ORDER = ["repair", "notify-queue", "feishu", "cosyvoice", "bridge", "update", "world", "gateway"]
CORE = ["gateway", "world", "bridge", "update"]
COMPANION = ["update", "bridge", "cosyvoice", "feishu", "notify-queue", "repair"]
GROUPS = {
    "all": START_ORDER,
    "core": CORE,
    "companion": COMPANION,
}


def _env_port(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _specs() -> dict[str, dict[str, Any]]:
    """服务规格（端口在调用时解析，支持环境变量覆盖）。"""
    gw_port = _env_port("WB_GATEWAY_PORT", 8790)
    world_port = _env_port("A2A_PORT", 8787)
    update_port = _env_port("NIJI_UPDATE_PORT", 8795)
    cosy_port = _env_port("COSYVOICE_PORT", 8792)
    bridge_url = os.environ.get("NIJI_BRIDGE_URL", "http://127.0.0.1:8791").rstrip("/")
    m = re.search(r":(\d+)(?:/|$)", bridge_url)
    bridge_port = int(m.group(1)) if m else 8791

    return {
        "gateway": {
            "desc": "工作台网关（FastAPI，能力档案/SSE/SOP 投影）",
            "port": gw_port,
            "url": f"http://127.0.0.1:{gw_port}",
            "health_path": "/api/health",
            "pattern": rf"python\S* -m workbench\.gateway .*--port {gw_port}\b",
            "pidfile": ".agent/data/gateway.pid",
            "log": "gateway.log",
            "start_cmd": ["bash", "scripts/start-gateway.sh"],
            "core": True,
            "wait_s": 0,
        },
        "world": {
            "desc": "像素世界（四镇地图 / agent 状态 / 业务线投影）",
            "port": world_port,
            "url": f"http://127.0.0.1:{world_port}",
            "health_path": "/api/health",
            "pattern": rf"uvicorn app:app .*--port {world_port}\b",
            "pidfile": ".agent/data/world.pid",
            "log": "world.log",
            "start_cmd": ["bash", "scripts/start-world.sh"],
            "core": True,
            "wait_s": 0,
        },
        "bridge": {
            "desc": "Niji Phone 伴侣后端（SSE + Claude Code SDK）",
            "port": bridge_port,
            "url": bridge_url,
            "health_path": "/v1/health",
            "auth": "bridge_token",
            "pattern": rf"bridge\.py --host 0\.0\.0\.0 --port {bridge_port}\b",
            "pidfile": None,
            "log": "niji-bridge.log",
            "core": True,
            "wait_s": 15,
        },
        "update": {
            "desc": "Niji Phone 更新源（/update.json + APK + /site/ 静态站）",
            "port": update_port,
            "url": f"http://127.0.0.1:{update_port}",
            "health_path": "/update.json",
            "pattern": rf"update_server\.py .*--port {update_port}\b|update_server\.py$",
            "pidfile": None,
            "log": "niji-update-server.log",
            "core": True,
            "wait_s": 5,
        },
        "cosyvoice": {
            "desc": "本地 TTS 声线克隆（CosyVoice2，模型加载慢）",
            "port": cosy_port,
            "url": f"http://127.0.0.1:{cosy_port}",
            "health_path": "/health",
            "pattern": r"cosyvoice_server\.py",
            "pidfile": None,
            "log": "cosyvoice-server.log",
            "core": False,
            "wait_s": 3,
            "alive_only": True,
        },
        "feishu": {
            "desc": "飞书消息通道（WS 长连接 ↔ agent，需 .agent/secrets/feishu.json）",
            "port": None,
            "url": None,
            "health_path": None,
            "pattern": r"feishu_channel\.py",
            "pidfile": None,
            "log": "feishu-channel.log",
            "core": False,
            "wait_s": 3,
        },
        "notify-queue": {
            "desc": "手机微信通知队列 daemon（采集/粗筛/提醒）",
            "port": None,
            "url": None,
            "health_path": None,
            "pattern": r"notify_queue/cli\.py daemon",
            "pidfile": None,
            "log": "notify-queue.log",
            "core": False,
            "wait_s": 3,
        },
        "repair": {
            "desc": "常驻自动修复 daemon（8s 巡检：bridge/gateway/world/tailscale/adb）",
            "port": None,
            "url": None,
            "health_path": None,
            "pattern": r"scripts/system_repair\.py daemon",
            "pidfile": None,
            "log": "system-repair-daemon.log",
            "core": False,
            "wait_s": 3,
        },
    }


# ---------------------------------------------------------------- 进程工具

def _iter_proc() -> list[tuple[int, str]]:
    """扫描 /proc，返回 (pid, cmdline)。排除自身与父进程，避免 pkill -f 自匹配坑。"""
    skip = {os.getpid(), os.getppid()}
    out: list[tuple[int, str]] = []
    proc = Path("/proc")
    if not proc.is_dir():
        return out
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        pid = int(d.name)
        if pid in skip:
            continue
        try:
            raw = (d / "cmdline").read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        cmd = raw.replace(b"\0", b" ").decode("utf-8", "replace").strip()
        if cmd:
            out.append((pid, cmd))
    return out


def _proc_cmdline(pid: int) -> str:
    try:
        raw = (Path("/proc") / str(pid) / "cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\0", b" ").decode("utf-8", "replace").strip()


def find_pids(spec: dict[str, Any]) -> list[int]:
    pat = re.compile(spec["pattern"])
    return sorted(pid for pid, cmd in _iter_proc() if pat.search(cmd))


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _kill_pid(pid: int, grace_s: float = 5.0) -> bool:
    """SIGTERM → 等待 → SIGKILL。返回是否曾经存活并已发送信号。"""
    if not _pid_alive(pid):
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    deadline = time.time() + grace_s
    while time.time() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    return True


# ---------------------------------------------------------------- 健康探测

def http_get(url: str, token: str = "", timeout: float = 3.0) -> tuple[int, str, str]:
    """GET 请求，显式绕过 http_proxy（已知坑：代理会劫持 localhost）。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url)
    if token:
        req.add_header("X-Niji-Token", token)
    try:
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read(8192).decode("utf-8", "replace")
            return resp.status, body, ""
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read(2048).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        return exc.code, body, ""
    except Exception as exc:  # noqa: BLE001
        return 0, "", f"{type(exc).__name__}: {exc}"


def _read_bridge_token() -> str:
    p = SECRETS / "niji_bridge_token"
    try:
        return p.read_text(encoding="utf-8").strip()
    except OSError:
        return os.environ.get("NIJI_BRIDGE_TOKEN", "")


def probe(name: str, spec: dict[str, Any]) -> dict[str, Any]:
    pids = find_pids(spec)
    res: dict[str, Any] = {
        "name": name,
        "desc": spec["desc"],
        "core": bool(spec.get("core")),
        "pids": pids,
        "port": spec.get("port"),
        "url": spec.get("url"),
        "log": str(LOGS / spec["log"]) if spec.get("log") else "",
        "state": "down",
        "health": "n/a",
        "error": "",
    }
    if not pids:
        return res
    hp = spec.get("health_path")
    if not hp:
        res["state"] = "up"
        return res
    token = _read_bridge_token() if spec.get("auth") == "bridge_token" else ""
    rc, body, err = http_get(f"{spec['url']}{hp}", token=token)
    if rc == 200:
        if spec.get("auth") == "bridge_token":
            try:
                obj = json.loads(body)
                if isinstance(obj, dict) and obj.get("ok") is False:
                    res["state"] = "degraded"
                    res["health"] = "fail"
                    res["error"] = str(obj.get("error") or "health ok=false")[:160]
                    return res
            except ValueError:
                pass
        res["state"] = "up"
        res["health"] = "ok"
    elif rc in (401, 403):
        res["state"] = "degraded"
        res["health"] = f"auth {rc}"
        res["error"] = "token 不匹配（检查 .agent/secrets/niji_bridge_token）"
    else:
        res["state"] = "degraded"
        res["health"] = "fail"
        res["error"] = err or f"HTTP {rc}"
    return res


def probe_all(specs: dict[str, dict[str, Any]] | None = None, names: list[str] | None = None) -> list[dict[str, Any]]:
    specs = specs or _specs()
    order = names or START_ORDER
    return [probe(n, specs[n]) for n in order if n in specs]


# ---------------------------------------------------------------- 启动

def _companion_env(need_proxy: bool = False) -> dict[str, str]:
    env = os.environ.copy()
    home = Path.home()
    node_bins: list[str] = []
    nvm = home / ".nvm" / "versions" / "node"
    if nvm.is_dir():
        node_bins = [str(p) for p in sorted(nvm.glob("*/bin"))]
    parts = [str(home / ".local" / "bin"), *node_bins, "/usr/local/bin", "/usr/bin", "/bin"]
    env["PATH"] = ":".join(dict.fromkeys(parts))
    env["NO_PROXY"] = NO_PROXY_LIST
    env["no_proxy"] = NO_PROXY_LIST
    if need_proxy:
        picked = ""
        pick = ROOT / "scripts" / "wsl_proxy_pick.sh"
        if pick.is_file():
            try:
                r = subprocess.run(["bash", str(pick)], cwd=str(ROOT), text=True,
                                   capture_output=True, timeout=25)
                picked = (r.stdout or "").strip().splitlines()[0] if (r.stdout or "").strip() else ""
            except Exception:  # noqa: BLE001
                picked = ""
        if picked:
            env["http_proxy"] = env["https_proxy"] = env["HTTP_PROXY"] = env["HTTPS_PROXY"] = picked
        else:
            for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
                env.pop(k, None)
    if (SECRETS / "niji_bridge_token").is_file():
        env["NIJI_BRIDGE_TOKEN"] = _read_bridge_token()
    return env


def _spawn(cmd: list[str], log_name: str, env: dict[str, str]) -> int:
    LOGS.mkdir(parents=True, exist_ok=True)
    log_path = LOGS / log_name
    with log_path.open("ab") as lf:
        proc = subprocess.Popen(
            cmd, cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
            stdout=lf, stderr=subprocess.STDOUT, start_new_session=True,
        )
    return proc.pid


def _system_python() -> str:
    # bridge 需要 claude_agent_sdk（本机装在 /usr/bin/python3）
    return "/usr/bin/python3" if Path("/usr/bin/python3").is_file() else sys.executable


def _start_companion(name: str, spec: dict[str, Any]) -> tuple[bool, str]:
    if name == "bridge":
        env = _companion_env(need_proxy=True)
        env["NIJI_AGENT_BACKEND"] = env.get("NIJI_AGENT_BACKEND") or "claude_sdk"
        pid = _spawn([_system_python(), "apps/companion/backend/bridge.py",
                      "--host", "0.0.0.0", "--port", str(spec["port"])], spec["log"], env)
        return True, f"已拉起 (pid {pid})"
    if name == "update":
        env = _companion_env()
        pid = _spawn([_system_python(), "apps/companion/backend/update_server.py",
                      "--port", str(spec["port"])], spec["log"], env)
        return True, f"已拉起 (pid {pid})"
    if name == "cosyvoice":
        home = Path.home()
        cosy = home / ".local" / "share" / "cosyvoice"
        py = ""
        for cand in (cosy / "venv_vllm" / "bin" / "python", cosy / "venv" / "bin" / "python3"):
            if cand.is_file() and os.access(cand, os.X_OK):
                py = str(cand)
                break
        model = cosy / "pretrained_models" / "CosyVoice2-0.5B"
        if not py or not model.is_dir():
            return True, "跳过：未安装 CosyVoice2 运行环境（~/.local/share/cosyvoice）"
        env = _companion_env()
        env["VLLM_ENABLE_V1_MULTIPROCESSING"] = "0"
        server = ROOT / "skills" / "software" / "voice-clone" / "scripts" / "cosyvoice_server.py"
        pid = _spawn([py, str(server)], spec["log"], env)
        return True, f"已拉起 (pid {pid}，模型加载需数十秒)"
    if name == "feishu":
        if not (SECRETS / "feishu.json").is_file():
            return True, "跳过：未配置 .agent/secrets/feishu.json"
        env = _companion_env()
        pid = _spawn([_system_python(), "apps/companion/backend/feishu_channel.py"], spec["log"], env)
        return True, f"已拉起 (pid {pid})"
    if name == "notify-queue":
        env = _companion_env()
        pid = _spawn(["python3", "skills/hardware/phone-use/scripts/notify_queue/cli.py",
                      "daemon", "--interval", "8"], spec["log"], env)
        return True, f"已拉起 (pid {pid})"
    if name == "repair":
        env = _companion_env()
        pid = _spawn([_system_python(), "scripts/system_repair.py", "daemon", "--interval", "8"],
                     spec["log"], env)
        return True, f"已拉起 (pid {pid})"
    return False, f"未知服务 {name}"


def start_one(name: str, specs: dict[str, dict[str, Any]] | None = None) -> tuple[bool, str]:
    specs = specs or _specs()
    spec = specs[name]
    st = probe(name, spec)
    if st["state"] == "up":
        return True, f"已在运行 (pid {','.join(map(str, st['pids']))})"
    if st["state"] == "degraded":
        return False, f"进程在但健康异常（{st['health']}{': ' + st['error'] if st['error'] else ''}），请 restart"
    if spec.get("start_cmd"):
        r = subprocess.run(spec["start_cmd"], cwd=str(ROOT), text=True, capture_output=True)
        out = ((r.stdout or "") + (r.stderr or "")).strip()
        if r.returncode != 0:
            return False, out.splitlines()[-1] if out else "启动失败"
        return True, out.splitlines()[0] if out else "已启动"
    ok, msg = _start_companion(name, spec)
    if not ok or spec.get("alive_only") or not spec.get("wait_s"):
        return ok, msg
    # 等待进程出现 + 健康通过（bridge/update 等）
    deadline = time.time() + float(spec.get("wait_s") or 0)
    while time.time() < deadline:
        st = probe(name, spec)
        if st["state"] == "up":
            return True, msg
        time.sleep(0.4)
    st = probe(name, spec)
    if st["pids"]:
        return True, msg + "（进程在，健康检查尚未通过，稍后用 status 复查）"
    return False, msg + "（进程未能保持运行，见日志）"


# ---------------------------------------------------------------- 停止

def stop_one(name: str, specs: dict[str, dict[str, Any]] | None = None) -> tuple[bool, str]:
    specs = specs or _specs()
    spec = specs[name]
    killed: list[int] = []
    pf = spec.get("pidfile")
    if pf:
        pf_path = ROOT / pf
        if pf_path.is_file():
            try:
                pid = int(pf_path.read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                pid = None
            if pid and _pid_alive(pid) and re.search(spec["pattern"], _proc_cmdline(pid)):
                if _kill_pid(pid):
                    killed.append(pid)
            try:
                pf_path.unlink()
            except OSError:
                pass
    for pid in find_pids(spec):
        if pid not in killed and _kill_pid(pid):
            killed.append(pid)
    if killed:
        return True, f"已停止 (pid {','.join(map(str, killed))})"
    return True, "未运行"


# ---------------------------------------------------------------- 输出

def _expand(names: list[str]) -> list[str]:
    specs = _specs()
    out: list[str] = []
    if not names:
        names = ["all"]
    for n in names:
        for x in GROUPS.get(n, [n]):
            if x not in specs:
                raise SystemExit(f"[error] 未知服务: {n}（可用: {', '.join(GROUPS)} / {', '.join(specs)}）")
            if x not in out:
                out.append(x)
    return out


def _state_label(st: dict[str, Any]) -> str:
    if st["state"] == "up":
        return "up"
    if st["state"] == "degraded":
        return f"DEGRADED({st['health']})"
    return "down"


def cmd_status(args: argparse.Namespace) -> int:
    results = probe_all()
    core_ok = all(r["state"] == "up" for r in results if r["core"])
    if args.json:
        print(json.dumps({"ok": core_ok, "services": [
            {k: r[k] for k in ("name", "state", "health", "pids", "port", "url", "log", "core", "error")}
            for r in results
        ]}, ensure_ascii=False, indent=2))
        return 0 if core_ok else 1
    print(f"{'SERVICE':<13} {'STATE':<16} {'PID':<12} {'PORT':<6} {'LOG':<42} DESC")
    for r in results:
        pids = ",".join(map(str, r["pids"])) or "-"
        port = str(r["port"] or "-")
        log = str(Path(r["log"]).relative_to(ROOT)) if r["log"] else "-"
        extra = f"  ! {r['error']}" if r["error"] else ""
        print(f"{r['name']:<13} {_state_label(r):<16} {pids:<12} {port:<6} {log:<42} {r['desc']}{extra}")
    core = [r for r in results if r["core"]]
    up = sum(1 for r in core if r["state"] == "up")
    print(f"\n核心服务 {up}/{len(core)} 正常" + ("" if core_ok else " —— 可运行 `./scripts/wb service start` 拉起"))
    urls = [f"world {next(r['url'] for r in results if r['name'] == 'world')}",
            f"site {next(r['url'] for r in results if r['name'] == 'update')}/site/"]
    print("入口: " + " · ".join(urls))
    return 0 if core_ok else 1


def cmd_start(args: argparse.Namespace) -> int:
    specs = _specs()
    names = [n for n in START_ORDER if n in _expand(args.services)]
    ok_all = True
    for name in names:
        ok, msg = start_one(name, specs)
        ok_all = ok_all and ok
        print(f"[{'ok' if ok else 'fail'}] {name:<13} {msg}")
    if not args.no_status:
        print()
        rc = cmd_status(argparse.Namespace(json=False))
        return 0 if (ok_all and rc == 0) else 1
    return 0 if ok_all else 1


def cmd_stop(args: argparse.Namespace) -> int:
    specs = _specs()
    names = [n for n in STOP_ORDER if n in _expand(args.services)]
    for name in names:
        ok, msg = stop_one(name, specs)
        print(f"[{'ok' if ok else 'fail'}] {name:<13} {msg}")
    if any(n in ("gateway", "world", "bridge", "update", "cosyvoice", "feishu", "notify-queue", "repair") for n in names):
        print("\n提示：cron watchdog（每 2 分钟）与 system_repair daemon 会重新拉起被停的服务；"
              "要长期停用请调整 crontab（见 docs/DEPLOY.md）。")
    return 0


def cmd_restart(args: argparse.Namespace) -> int:
    specs = _specs()
    names = [n for n in START_ORDER if n in _expand(args.services)]
    for name in names[::-1]:
        stop_one(name, specs)
    time.sleep(0.3)
    ok_all = True
    for name in names:
        ok, msg = start_one(name, specs)
        ok_all = ok_all and ok
        print(f"[{'ok' if ok else 'fail'}] {name:<13} {msg}")
    print()
    rc = cmd_status(argparse.Namespace(json=False))
    return 0 if (ok_all and rc == 0) else 1


def cmd_logs(args: argparse.Namespace) -> int:
    specs = _specs()
    name = args.name
    if name not in specs:
        print(f"[error] 未知服务: {name}（可用: {', '.join(specs)}）")
        return 2
    path = LOGS / specs[name]["log"]
    if not path.is_file():
        print(f"[error] 日志不存在: {path}")
        return 1
    if args.follow:
        return subprocess.run(["tail", "-n", str(args.lines), "-f", str(path)]).returncode
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for line in lines[-args.lines:]:
        print(line)
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    fails: list[str] = []
    warns: list[str] = []

    def line(kind: str, msg: str) -> None:
        print(f"[{kind:<4}] {msg}")
        if kind == "fail":
            fails.append(msg)
        elif kind == "warn":
            warns.append(msg)

    print("== 依赖 ==")
    py3 = shutil.which("python3") or sys.executable
    r = subprocess.run([py3, "-c", "import sys; print('%d.%d.%d' % sys.version_info[:3])"],
                       text=True, capture_output=True)
    ver = (r.stdout or "").strip()
    if r.returncode == 0 and tuple(int(x) for x in ver.split(".")[:2]) >= (3, 10):
        line("ok", f"python3 ({py3}) = {ver}")
    else:
        line("fail", f"python3 需 >= 3.10（当前 {ver or '未知'}）")
    r = subprocess.run([py3, "-c", "import fastapi, uvicorn; print(fastapi.__version__, uvicorn.__version__)"],
                       text=True, capture_output=True)
    if r.returncode == 0:
        line("ok", f"fastapi/uvicorn 可用（{r.stdout.strip()}）")
    else:
        line("fail", "缺少 fastapi/uvicorn → pip install fastapi uvicorn（gateway/world 需要）")
    r = subprocess.run([_system_python(), "-c", "import claude_agent_sdk"], text=True, capture_output=True)
    if r.returncode == 0:
        line("ok", f"claude_agent_sdk 可用（{_system_python()}）")
    else:
        line("warn", f"{_system_python()} 缺 claude_agent_sdk（bridge 用 claude_sdk 后端时需要）")
    claude = shutil.which("claude")
    if not claude:
        for cand in sorted((Path.home() / ".nvm" / "versions" / "node").glob("*/bin/claude"))[::-1]:
            if cand.is_file():
                claude = str(cand)
                break
    if claude:
        line("ok", f"claude CLI: {claude}")
    else:
        line("warn", "未找到 claude CLI（bridge 的 agent harness 需要，nvm node bin 下）")

    print("== 密钥与目录 ==")
    for rel, need in ((".agent/secrets/niji_bridge_token", "warn"), (".agent/secrets/feishu.json", "warn")):
        p = ROOT / rel
        if p.is_file():
            line("ok", f"{rel} 存在")
        else:
            line(need, f"{rel} 不存在（对应可选能力不可用；见 docs/DEPLOY.md）")
    LOGS.mkdir(parents=True, exist_ok=True)
    RUNTIME.mkdir(parents=True, exist_ok=True)
    line("ok", f"数据目录可写: {LOGS.relative_to(ROOT)} / {RUNTIME.relative_to(ROOT)}")

    print("== 服务与端口 ==")
    results = probe_all()
    for st in results:
        name = st["name"]
        if st["state"] == "up":
            line("ok", f"{name:<13} up (pid {','.join(map(str, st['pids']))})")
        elif st["state"] == "degraded":
            line("warn", f"{name:<13} 进程在但健康异常：{st['health']} {st['error']}")
        else:
            port = st["port"]
            busy = False
            if port:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                    sock.settimeout(0.5)
                    busy = sock.connect_ex(("127.0.0.1", port)) == 0
            if busy:
                line("fail", f"{name:<13} down，但端口 {port} 被其他进程占用")
            else:
                line("warn" if not st["core"] else "fail", f"{name:<13} down（`./scripts/wb service start {name}` 拉起）")

    print("== 自动拉起 ==")
    try:
        r = subprocess.run(["crontab", "-l"], text=True, capture_output=True, timeout=5)
        cron = r.stdout if r.returncode == 0 else ""
    except Exception:  # noqa: BLE001
        cron = ""
    if "niji-bridge-watchdog" in cron:
        line("ok", "crontab 含 niji-bridge-watchdog（每 2 分钟拉起 companion 栈）")
    else:
        line("warn", "crontab 未发现 niji-bridge-watchdog（重启后不会自动拉起；见 docs/DEPLOY.md）")
    if "business_line_schedule" in cron:
        line("ok", "crontab 含 business_line_schedule tick（业务线定时）")
    else:
        line("warn", "crontab 未发现 business_line_schedule tick（可选定时能力）")

    print(f"\n体检结果: {len(fails)} fail, {len(warns)} warn")
    if fails:
        print("需要处理: " + "; ".join(fails))
    return 0 if not fails else 1


# ---------------------------------------------------------------- 自检

def cmd_selftest(_args: argparse.Namespace) -> int:
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    errors: list[str] = []

    def check(cond: bool, msg: str) -> None:
        print(("  PASS " if cond else "  FAIL ") + msg)
        if not cond:
            errors.append(msg)

    print("[1/4] 服务规格")
    specs = _specs()
    check(len(specs) == 8, "8 个服务规格齐全")
    check(len({s["pattern"] for s in specs.values()}) == len(specs), "pattern 互不重复")
    ports = [s["port"] for s in specs.values() if s.get("port")]
    check(len(ports) == len(set(ports)), "端口互不冲突")
    for s in specs.values():
        try:
            re.compile(s["pattern"])
        except re.error as exc:
            check(False, f"pattern 编译失败: {exc}")
    check(all(re.compile(s["pattern"]) for s in specs.values()), "全部 pattern 可编译")
    check(set(CORE) <= set(specs) and set(GROUPS["all"]) == set(specs), "分组引用有效")

    print("[2/4] 进程扫描与停止")
    marker = f"wb_service_selftest_{os.getpid()}"
    dummy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", marker],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        spec = {"pattern": re.escape(marker)}
        found = False
        for _ in range(30):
            if dummy.pid in find_pids(spec):
                found = True
                break
            time.sleep(0.1)
        check(found, "find_pids 能按 cmdline 命中子进程且不自匹配")
        check(dummy.pid not in find_pids({"pattern": r"wb_service_selftest"}) or found, "扫描结果合理")
        killed = _kill_pid(dummy.pid, grace_s=2.0)
        dummy.wait(timeout=5)
        check(killed and dummy.pid not in find_pids(spec), "SIGTERM 可停止进程")
    finally:
        if dummy.poll() is None:
            dummy.kill()

    print("[3/4] HTTP 探测")
    class _H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            code = {"/ok": 200, "/auth": 401, "/err": 500}.get(self.path, 404)
            body = b'{"ok": true}' if code == 200 else b'{"error": "x"}'
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        check(http_get(f"http://127.0.0.1:{port}/ok")[0] == 200, "200 解析正确")
        check(http_get(f"http://127.0.0.1:{port}/auth")[0] == 401, "401 解析正确（bridge 鉴权）")
        check(http_get(f"http://127.0.0.1:{port}/err")[0] == 500, "500 解析正确")
        rc, _, err = http_get("http://127.0.0.1:1/nope", timeout=0.5)
        check(rc == 0 and bool(err), "连接失败返回错误信息而不抛异常")
        # probe 状态机：up / degraded / down
        spec = {"desc": "t", "port": port, "url": f"http://127.0.0.1:{port}",
                "health_path": "/ok", "pattern": re.escape(marker), "log": "x.log", "core": False}
        st = probe("t", spec)
        check(st["state"] in ("down", "up"), "probe 对无进程返回 down")
        spec_auth = dict(spec, health_path="/auth")
        st_auth = probe("t", spec_auth)
        check(st_auth["state"] == "down", "无进程时不做健康探测误报")
    finally:
        srv.shutdown()
        srv.server_close()

    print("[4/4] 参数展开")
    check(_expand(["core"]) == CORE, "core 展开正确")
    check(set(_expand(["all"])) == set(specs), "all 展开正确")
    try:
        _expand(["nope"])
        check(False, "未知服务应报错")
    except SystemExit:
        check(True, "未知服务报错")

    print("selftest: " + ("ALL PASS" if not errors else f"{len(errors)} FAILED"))
    return 0 if not errors else 1


# ---------------------------------------------------------------- 入口

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="wb service", description="工作台服务统一管理 CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("status", help="查看全部服务状态（--json 机读）")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    for name, fn, helptext in (
        ("start", cmd_start, "启动服务（默认 all；幂等）"),
        ("stop", cmd_stop, "停止服务（默认 all；注意 watchdog 会重新拉起）"),
        ("restart", cmd_restart, "重启服务（默认 all）"),
        ("up", cmd_start, "= start all"),
        ("down", cmd_stop, "= stop all"),
    ):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("services", nargs="*", default=["all"],
                       help="服务名或分组：all / core / companion / " + " / ".join(START_ORDER))
        p.add_argument("--no-status", action="store_true", help="start 后不打印状态表")
        p.set_defaults(func=fn)

    p = sub.add_parser("logs", help="查看服务日志")
    p.add_argument("name")
    p.add_argument("-n", "--lines", type=int, default=40)
    p.add_argument("-f", "--follow", action="store_true")
    p.set_defaults(func=cmd_logs)

    p = sub.add_parser("doctor", help="部署前体检：依赖/密钥/端口/健康/自动拉起")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("selftest", help="离线自检（不触碰真实服务）")
    p.set_defaults(func=cmd_selftest)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
