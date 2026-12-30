#!/usr/bin/env python3
"""PC 侧常驻自动修复服务（P0-2 健康监控/修复层）。

能力：
  - 常驻 daemon（默认 8s 循环）监控：bridge 进程/HTTP 健康/卡死会话、Tailscale、ADB reverse、
    gateway/world（已通过 pidfile 启动的服务）、僵尸进程。
  - 已知故障确定性自愈（白名单动作，不执行任意 shell）：start/restart bridge、cancel 卡死会话、
    重启 tailscaled、补 ADB reverse、拉起 gateway/world。同指纹冷却（默认 30min）+ 每小时全局上限 +
    单指纹最多自动尝试 2 次，连续失败停止重试。
  - 未知/高风险/自动修复耗尽 → incident 写入 `.agent/data/incidents/pending/<id>.json`
    （needs_human=true），经飞书通道（不依赖 bridge）通知；支持回复「同意/拒绝/稍后 <id>」
    或本机 `wb repair approve|reject|snooze <id>`。批准只执行 incident 预先声明的白名单动作，
    执行前重新校验现状；拒绝/过期标记 dismissed；运行中恢复自动关闭事件。
  - 手机 App 侧故障走 APK 人工升级闭环：incident 必须带 versionName/versionCode/文件名/安装链接，
    由用户手动安装（不静默 adb 强装）。
  - 所有动作审计到 `.agent/data/logs/system-repair.log`。
  - 禁止自动修改业务数据、密钥或外部配置。

CLI：
  python3 scripts/system_repair.py daemon [--interval 8] [--once] [--dry-run]
  python3 scripts/system_repair.py approve <id>
  python3 scripts/system_repair.py reject <id>
  python3 scripts/system_repair.py snooze <id>
  python3 scripts/system_repair.py list
  python3 scripts/system_repair.py status
  python3 scripts/system_repair.py apk-incident --reason "..."
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BRIDGE_PATTERN = r"bridge\.py --host 0\.0\.0\.0 --port 8791"
BRIDGE_SCRIPT = "apps/companion/backend/bridge.py"
APK_REL = "apps/companion/pocketmcp/app/build/outputs/apk/debug/app-debug.apk"
GRADLE_REL = "apps/companion/pocketmcp/app/build.gradle.kts"
ADB_REL = "vendor/android-platform-tools/platform-tools/adb"
WSL_EXE = "/mnt/c/Windows/System32/wsl.exe"
TAILSCALE_BIN = "/usr/bin/tailscale"
DEFAULT_SERIALS = "100.64.0.1:5555 192.168.1.10:5555 192.168.1.20:5555"


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(float(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


def _iso(ts: float | None = None) -> str:
    if ts is None:
        ts = time.time()
    return datetime.fromtimestamp(ts, timezone.utc).astimezone().isoformat(timespec="seconds")


def _fingerprint_hash(fp: str) -> str:
    return hashlib.sha1(fp.encode("utf-8")).hexdigest()[:6]


def _default_runner(cmd: list[str], *, timeout: float = 10.0, env: dict | None = None,
                    cwd: str | None = None) -> tuple[int, str, str]:
    try:
        # errors="replace"：wsl.exe 等工具会向 stderr 输出 UTF-16 告警（如 localhost 代理提示），
        # 严格 UTF-8 解码会抛 UnicodeDecodeError 导致动作被误判失败（2026-12-22 实跑发现）。
        p = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                           timeout=timeout, env=env, cwd=cwd)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except Exception as e:  # noqa: BLE001
        return 127, "", repr(e)


PROXY_ENV_KEYS = ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")


def _pick_proxy(root: Path, timeout: float = 20.0) -> str:
    """调用共享探测脚本，返回实测可通的代理 URL；无可用代理返回空串。"""
    try:
        r = subprocess.run(
            ["bash", str(root / "scripts/wsl_proxy_pick.sh")],
            timeout=timeout, capture_output=True, text=True,
        )
        out = (r.stdout or "").strip()
        return out.splitlines()[0].strip() if out else ""
    except Exception:  # noqa: BLE001
        return ""


def _apply_proxy(env: dict, picked: str) -> dict:
    """用实测结果覆盖进程环境中的代理变量；无可用代理时清掉失效变量。

    2026-12-27 事故：常驻 daemon 自身继承了过期代理（192.168.1.1:7890），
    旧逻辑只在 env 为空时才探测，导致它拉起的 bridge 全部 ECONNREFUSED。
    """
    if picked:
        for k in PROXY_ENV_KEYS:
            env[k] = picked
    else:
        for k in PROXY_ENV_KEYS:
            env.pop(k, None)
    return env


def _http_opener():
    # http_proxy 劫持 localhost 是已知坑：显式绕过
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_json(method: str, url: str, token: str = "", payload: dict | None = None,
               timeout: float = 5.0) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if payload is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-Niji-Token", token)
    try:
        with _http_opener().open(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(body) if body else {}
            except ValueError:
                parsed = {}
            return {"ok": resp.status == 200, "status": resp.status, "data": parsed}
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "status": e.code, "auth_fail": e.code in (401, 403),
                "error": f"HTTP {e.code}: {body}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "status": 0, "error": repr(e)}


def describe_apk_upgrade(root: Path = REPO) -> dict:
    """读取 APK 版本与分发信息（人工升级闭环用，不执行安装）。"""
    version_code = ""
    version_name = ""
    gradle = root / GRADLE_REL
    if gradle.exists():
        txt = gradle.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"versionCode\s*=\s*(\d+)", txt)
        if m:
            version_code = m.group(1)
        m = re.search(r'versionName\s*=\s*"([^"]+)"', txt)
        if m:
            version_name = m.group(1)
    apk = root / APK_REL
    filename = apk.name
    slug = ""
    try:
        p = subprocess.run(["git", "remote", "get-url", "origin"], cwd=str(root),
                           capture_output=True, text=True, errors="replace", timeout=5)
        url = p.stdout.strip()
        m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url)
        if m:
            slug = m.group(1)
    except Exception:  # noqa: BLE001
        pass
    install_link = os.environ.get("WB_APK_INSTALL_URL") or (
        f"https://github.com/{slug}/releases/latest/download/{filename}" if slug else ""
    )
    return {
        "version_name": version_name,
        "version_code": version_code,
        "filename": filename,
        "apk_path": str(apk),
        "apk_exists": apk.exists(),
        "install_link": install_link,
        "distribution_dir": str(apk.parent),
    }


class RepairConfig:
    def __init__(self, root: Path = REPO):
        self.root = Path(root)
        self.bridge_url = os.environ.get("NIJI_BRIDGE_URL", "http://127.0.0.1:8791").rstrip("/")
        self.gateway_url = os.environ.get("WB_GATEWAY_URL", "http://127.0.0.1:8790")
        self.world_url = os.environ.get("WB_WORLD_URL", "http://127.0.0.1:8787")
        self.interval_s = _env_float("WB_REPAIR_INTERVAL_S", 8)
        self.cooldown_s = _env_float("WB_REPAIR_COOLDOWN_S", 1800)
        self.hourly_cap = _env_int("WB_REPAIR_HOURLY_CAP", 6)
        self.max_attempts = _env_int("WB_REPAIR_MAX_ATTEMPTS", 2)
        self.health_fail_limit = _env_int("WB_REPAIR_HEALTH_FAIL_LIMIT", 2)
        self.stuck_timeout_s = _env_float("WB_REPAIR_STUCK_TIMEOUT_S", 600)
        self.stuck_verify_s = _env_float("WB_REPAIR_STUCK_VERIFY_S", 15)
        self.notify_interval_s = _env_float("WB_REPAIR_NOTIFY_INTERVAL_S", 1800)
        self.notify_max = _env_int("WB_REPAIR_NOTIFY_MAX", 3)
        self.notify_retry_s = _env_float("WB_REPAIR_NOTIFY_RETRY_S", 60)
        self.snooze_s = _env_float("WB_REPAIR_SNOOZE_S", 1800)
        self.expiry_s = _env_float("WB_REPAIR_EXPIRY_S", 86400)
        self.adb_interval_s = _env_float("WB_REPAIR_ADB_INTERVAL_S", 60)
        self.tailscale_interval_s = _env_float("WB_REPAIR_TAILSCALE_INTERVAL_S", 30)
        self.phoenix_interval_s = _env_float("WB_REPAIR_UPSTREAM_INTERVAL_S", 20)
        self.zombie_fail_limit = _env_int("WB_REPAIR_ZOMBIE_FAIL_LIMIT", 2)
        self.state_path = self.root / ".agent/data/runtime/system_repair_state.json"
        self.pending_dir = self.root / ".agent/data/incidents/pending"
        self.resolved_dir = self.root / ".agent/data/incidents/resolved"
        self.audit_log = self.root / ".agent/data/logs/system-repair.log"
        self.feishu_chat_file = self.root / ".agent/data/runtime/feishu_chat_id"
        self.feishu_secrets = self.root / ".agent/secrets/feishu.json"
        self.bridge_token_file = self.root / ".agent/secrets/niji_bridge_token"
        self.adb_bin = self.root / ADB_REL
        self.adb_serials = [s for s in os.environ.get("NIJI_PHONE_ADB_SERIAL", DEFAULT_SERIALS)
                            .replace(",", " ").split() if s]


class RepairDaemon:
    def __init__(self, root: Path = REPO, *, dry_run: bool = False, runner=None,
                 clock=None, config: RepairConfig | None = None):
        self.cfg = config or RepairConfig(root)
        self.root = self.cfg.root
        self.dry_run = dry_run
        self.runner = runner or _default_runner
        self.clock = clock or time.time
        self._feishu_token = ""
        self._feishu_token_exp = 0.0

    # ---------------- state / audit ----------------
    def load_state(self) -> dict:
        try:
            obj = json.loads(self.cfg.state_path.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                return obj
        except Exception:  # noqa: BLE001
            pass
        return {}

    def save_state(self, state: dict) -> None:
        if self.dry_run:
            return
        self.cfg.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cfg.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.cfg.state_path)

    def audit(self, event: str, **fields) -> None:
        rec = {"ts": _iso(self.clock()), "event": event, **fields}
        line = json.dumps(rec, ensure_ascii=False)
        try:
            self.cfg.audit_log.parent.mkdir(parents=True, exist_ok=True)
            with self.cfg.audit_log.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:  # noqa: BLE001
            pass

    # ---------------- probes ----------------
    def _run(self, cmd: list[str], timeout: float = 10.0,
             env: dict | None = None) -> tuple[int, str, str]:
        return self.runner(cmd, timeout=timeout, env=env, cwd=str(self.root))

    def _pgrep(self, pattern: str) -> list[int]:
        rc, out, _ = self._run(["pgrep", "-f", pattern], timeout=5)
        if rc != 0:
            return []
        return [int(x) for x in out.split() if x.strip().isdigit()]

    def _bridge_token(self) -> str:
        try:
            return self.cfg.bridge_token_file.read_text(encoding="utf-8").strip()
        except Exception:  # noqa: BLE001
            return os.environ.get("NIJI_BRIDGE_TOKEN", "")

    def probe_bridge(self) -> dict:
        pids = self._pgrep(BRIDGE_PATTERN)
        res: dict = {"pids": pids, "alive": bool(pids), "health_ok": False,
                     "auth_fail": False, "error": "", "stuck": [], "busy": {}}
        if not pids:
            res["error"] = "bridge process not running"
            return res
        token = self._bridge_token()
        h = _http_json("GET", f"{self.cfg.bridge_url}/v1/health", token, timeout=5)
        if h.get("auth_fail"):
            res["auth_fail"] = True
            res["error"] = h.get("error", "auth failed")
            return res
        if not h.get("ok") or not isinstance(h.get("data"), dict) or not h["data"].get("ok"):
            res["error"] = h.get("error") or f"health not ok: {str(h.get('data'))[:120]}"
            return res
        res["health_ok"] = True
        b = _http_json("GET", f"{self.cfg.bridge_url}/v1/busy", token, timeout=5)
        if not b.get("ok") or not isinstance(b.get("data"), dict):
            return res
        busy = b["data"]
        res["busy"] = busy
        stuck: dict[str, float] = {}
        threshold = busy.get("stalled_threshold_s", self.cfg.stuck_timeout_s)
        if not isinstance(threshold, (int, float)):
            threshold = self.cfg.stuck_timeout_s
        streams = busy.get("streams")
        if isinstance(streams, list):
            for rec in streams:
                if not isinstance(rec, dict):
                    continue
                age = rec.get("last_event_age_s")
                if isinstance(age, (int, float)) and age >= self.cfg.stuck_timeout_s:
                    sid = str(rec.get("session_id") or "?")
                    stuck[sid] = max(stuck.get(sid, 0.0), float(age))
        if isinstance(busy.get("stalled"), list):
            for sid_raw in busy.get("stalled") or []:
                sid = str(sid_raw)
                if sid not in stuck:
                    stuck[sid] = float(threshold)
        res["stuck"] = sorted(stuck.items(), key=lambda kv: -kv[1])
        return res

    def probe_tailscale(self) -> dict:
        if not (os.path.exists(WSL_EXE) or os.path.exists(TAILSCALE_BIN)):
            return {"available": False}
        rc, out, err = self._run([TAILSCALE_BIN, "status", "--json"], timeout=15)
        if rc != 0 or not out.strip():
            return {"available": True, "ok": False, "online": None,
                    "error": f"tailscale status rc={rc}: {(err or out)[:200]}"}
        try:
            data = json.loads(out)
            online = ((data.get("Self") or {}).get("Online"))
        except Exception as e:  # noqa: BLE001
            return {"available": True, "ok": False, "online": None, "error": repr(e)}
        res = {"available": True, "ok": True, "online": online is True}
        # 控制面 long-poll 超时会让 Self.Online=false，但手机↔PC 数据面可能仍正常；
        # 此时重启 tailscaled 反而打断 bridge，所以再探测一次数据面。
        if online is not True:
            peer = os.environ.get("NIJI_TS_PEER", "100.64.0.1")
            rc2, out2, err2 = self._run(
                ["timeout", "5", TAILSCALE_BIN, "ping", peer], timeout=8
            )
            res["data_plane_ok"] = "pong" in ((out2 or "") + (err2 or "")).lower()
            res["peer"] = peer
        else:
            res["data_plane_ok"] = True
        return res

    def _adb_probe(self, serial: str) -> dict:
        if not self.cfg.adb_bin.exists():
            return {"available": False}
        rc, out, err = self._run([str(self.cfg.adb_bin), "-s", serial, "get-state"], timeout=5)
        if rc != 0 or out.strip() != "device":
            return {"available": True, "connected": False, "error": (err or out).strip()[:120]}
        rc2, out2, _ = self._run([str(self.cfg.adb_bin), "-s", serial, "reverse", "--list"],
                                 timeout=5)
        has_reverse = rc2 == 0 and any(
            line.startswith("Usb") is False and "tcp:8791 tcp:8791" in line
            for line in out2.splitlines()
        )
        return {"available": True, "connected": True, "reverse_ok": has_reverse}

    def _health_probe(self, url: str) -> bool:
        r = _http_json("GET", url.rstrip("/") + "/api/health", timeout=3)
        return bool(r.get("ok"))

    def _zombies(self) -> list[dict]:
        rc, out, _ = self._run(["ps", "-eo", "stat=,ppid=,pid=,comm="], timeout=5)
        if rc != 0:
            return []
        zombies = []
        for line in out.splitlines():
            parts = line.split(None, 3)
            if len(parts) < 4:
                continue
            stat, ppid, pid, comm = parts
            if stat.startswith("Z"):
                try:
                    zombies.append({"ppid": int(ppid), "pid": int(pid), "comm": comm})
                except ValueError:
                    continue
        return zombies

    def _pid_alive(self, pid: int) -> bool:
        try:
            os.kill(pid, 0)
            return True
        except Exception:  # noqa: BLE001
            return False

    # ---------------- action allowlist / preconditions ----------------
    def _action_desc(self, action: str, params: dict | None = None) -> dict:
        descs = {
            "start_bridge": ("low", "拉起 Niji bridge 进程"),
            "restart_bridge": ("medium", "重启 Niji bridge（会中断当前会话）"),
            "cancel_stuck_sessions": ("low", "取消 bridge 上无心跳的卡死会话"),
            "restart_tailscaled": ("medium", "通过 WSL root 重启 tailscaled"),
            "adb_reverse": ("low", "重新建立手机 ADB reverse tcp:8791"),
            "start_gateway": ("low", "拉起本地 gateway（:8790）"),
            "start_world": ("low", "拉起本地 world（:8787）"),
            "manual_apk_upgrade": ("manual", "人工安装新版 Niji Android APK"),
        }
        risk, desc = descs.get(action, ("unknown", action))
        out = {"action": action, "params": params or {}, "risk": risk, "description": desc}
        return out

    def preconditions(self, action: str, params: dict | None = None) -> tuple[bool, str]:
        """执行前重新校验现状：返回 (是否仍需执行, 原因/说明)。"""
        params = params or {}
        if action == "restart_bridge":
            p = self.probe_bridge()
            if not p["pids"]:
                return True, "bridge 进程不存在"
            if p["auth_fail"]:
                return False, "bridge 鉴权失败（token 配置问题），重启无效"
            if not p["health_ok"]:
                return True, "bridge health 仍异常"
            if p["stuck"]:
                return True, "bridge 仍有卡死会话"
            return False, "bridge 当前健康且无卡死会话"
        if action == "start_bridge":
            p = self.probe_bridge()
            return (not p["pids"]), ("bridge 未运行" if not p["pids"] else "bridge 已在运行")
        if action == "cancel_stuck_sessions":
            p = self.probe_bridge()
            if not p["health_ok"]:
                return False, "bridge health 不可用，无法 cancel"
            return bool(p["stuck"]), (f"仍有卡死会话 {len(p['stuck'])} 个"
                                      if p["stuck"] else "当前无卡死会话")
        if action == "restart_tailscaled":
            t = self.probe_tailscale()
            if not t.get("available"):
                return False, "tailscale 不可用"
            if not t.get("ok"):
                return False, f"tailscale 状态读取失败: {t.get('error')}"
            bad = (t.get("online") is False) and not t.get("data_plane_ok")
            if t.get("online") is False and t.get("data_plane_ok"):
                return False, "控制面 Offline 但数据面 tailscale ping 正常，无需重启"
            return bad, ("tailscale 仍离线" if bad else "tailscale 在线")
        if action == "adb_reverse":
            serial = str(params.get("serial") or "")
            if not serial:
                return False, "缺少 serial 参数"
            a = self._adb_probe(serial)
            if not a.get("available") or not a.get("connected"):
                return False, f"设备 {serial} 未连接"
            return (not a.get("reverse_ok")), ("reverse 仍缺失" if not a.get("reverse_ok")
                                               else "reverse 已存在")
        if action in ("start_gateway", "start_world"):
            url = self.cfg.gateway_url if action == "start_gateway" else self.cfg.world_url
            ok = self._health_probe(url)
            return (not ok), ("健康检查失败" if not ok else "服务已健康")
        if action == "manual_apk_upgrade":
            return True, "需人工安装 APK"
        return False, f"未知动作: {action}"

    def _spawn_bridge(self) -> dict:
        py = "/usr/bin/python3"
        if not os.path.exists(py):
            py = "python3"
        env = os.environ.copy()
        env["PATH"] = ("~/.local/bin:~/.nvm/versions/node/v24.14.1/bin:"
                       "/usr/local/bin:/usr/bin:/bin")
        # 每次拉起 bridge 都重新实测代理（wsl_proxy_pick 会先测现有 env、再读 Windows 注册表、
        # 再试本地端口），并覆盖继承来的变量：daemon 自己是长驻进程，环境可能已过期。
        _apply_proxy(env, _pick_proxy(self.root))
        env.setdefault("NO_PROXY",
                       "localhost,127.0.0.1,::1,100.64.0.3,100.64.0.1,100.64.0.2,"
                       "niji-phone,mar-lx3a,.example.ts.net,.ts.net,192.168.1.10,192.168.1.20")
        env.setdefault("no_proxy", env["NO_PROXY"])
        env.setdefault("NIJI_AGENT_BACKEND", "claude_sdk")
        token = self._bridge_token()
        if token:
            env["NIJI_BRIDGE_TOKEN"] = token
        log_path = self.root / ".agent/data/logs/niji-bridge.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as lf:
            proc = subprocess.Popen(
                [py, BRIDGE_SCRIPT, "--host", "0.0.0.0", "--port", "8791"],
                cwd=str(self.root), env=env, stdout=lf, stderr=lf,
                stdin=subprocess.DEVNULL, start_new_session=True,
            )
        time.sleep(1.0)
        return {"ok": True, "pid": proc.pid}

    def _kill_bridge(self) -> None:
        pids = self._pgrep(BRIDGE_PATTERN)
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:  # noqa: BLE001
                pass
        for _ in range(5):
            if not self._pgrep(BRIDGE_PATTERN):
                return
            time.sleep(1.0)
        for pid in self._pgrep(BRIDGE_PATTERN):
            try:
                os.kill(pid, signal.SIGKILL)
            except Exception:  # noqa: BLE001
                pass

    def execute_action(self, action: str, params: dict | None = None) -> dict:
        """白名单执行；返回 {"ok": bool, ...}。未知动作一律拒绝。"""
        params = params or {}
        if self.dry_run:
            self.audit("auto_repair_dry_run", action=action, params=params)
            return {"ok": True, "dry_run": True}
        if action in ("start_bridge", "restart_bridge"):
            if action == "restart_bridge":
                self._kill_bridge()
            return self._spawn_bridge()
        if action == "cancel_stuck_sessions":
            r = _http_json("POST", f"{self.cfg.bridge_url}/v1/cancel",
                           self._bridge_token(), {"all": True}, timeout=8)
            return {"ok": bool(r.get("ok")), "response": r.get("data") or r.get("error")}
        if action == "restart_tailscaled":
            if not os.path.exists(WSL_EXE):
                return {"ok": False, "error": f"{WSL_EXE} 不存在"}
            rc, out, err = self._run(
                [WSL_EXE, "-u", "root", "-d", "Ubuntu-22.04", "systemctl", "restart", "tailscaled"],
                timeout=30)
            return {"ok": rc == 0, "rc": rc, "output": (out + err)[:200]}
        if action == "adb_reverse":
            serial = str(params.get("serial") or "")
            if not serial or not self.cfg.adb_bin.exists():
                return {"ok": False, "error": "missing serial or adb binary"}
            rc, out, err = self._run(
                [str(self.cfg.adb_bin), "-s", serial, "reverse", "tcp:8791", "tcp:8791"],
                timeout=8)
            return {"ok": rc == 0, "rc": rc, "output": (out + err)[:200]}
        if action in ("start_gateway", "start_world"):
            script = "scripts/start-gateway.sh" if action == "start_gateway" else "scripts/start-world.sh"
            rc, out, err = self._run(["bash", str(self.root / script)], timeout=60)
            return {"ok": rc == 0, "rc": rc, "output": (out + err)[:200]}
        if action == "manual_apk_upgrade":
            info = describe_apk_upgrade(self.root)
            return {"ok": True, "manual": True, "apk": info,
                    "message": (f"请手动安装 APK：versionName={info['version_name']} "
                                f"versionCode={info['version_code']} 文件={info['filename']} "
                                f"链接={info['install_link']}")}
        return {"ok": False, "error": f"action not allowed: {action}"}

    # ---------------- incidents ----------------
    def _pending_path(self, inc_id: str) -> Path:
        return self.cfg.pending_dir / f"{inc_id}.json"

    def _load_incidents(self) -> list[tuple[Path, dict]]:
        out = []
        if not self.cfg.pending_dir.exists():
            return out
        for p in sorted(self.cfg.pending_dir.glob("*.json")):
            try:
                obj = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(obj, dict):
                    out.append((p, obj))
            except Exception:  # noqa: BLE001
                continue
        return out

    def _save_incident(self, inc: dict) -> None:
        if self.dry_run:
            return
        path = self._pending_path(inc["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(inc, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def _move_resolved(self, inc: dict) -> None:
        if self.dry_run:
            return
        self.cfg.resolved_dir.mkdir(parents=True, exist_ok=True)
        dst = self.cfg.resolved_dir / f"{inc['id']}.json"
        tmp = dst.with_suffix(".tmp")
        tmp.write_text(json.dumps(inc, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(dst)
        src = self._pending_path(inc["id"])
        try:
            src.unlink()
        except FileNotFoundError:
            pass

    def _escalate(self, state: dict, fp: str, service: str, title: str, detail: str,
                  suggested_actions: list[dict], recovery_check: dict | None,
                  now: float, attempts: list[dict] | None = None) -> dict | None:
        existing = None
        for _, inc in self._load_incidents():
            if inc.get("fingerprint") == fp and inc.get("status") not in (
                    "resolved", "dismissed", "rejected"):
                existing = inc
                break
        if existing:
            changed = False
            if existing.get("detail") != detail:
                existing["detail"] = detail
                changed = True
            if attempts:
                new_attempts = list(attempts)
                if existing.get("attempts") != new_attempts:
                    existing["attempts"] = new_attempts
                    changed = True
            if recovery_check and existing.get("recovery_check") != recovery_check:
                existing["recovery_check"] = recovery_check
                changed = True
            if suggested_actions and not existing.get("suggested_actions"):
                existing["suggested_actions"] = suggested_actions
                changed = True
            existing["last_seen"] = _iso(now)
            if changed:
                self._save_incident(existing)
                self.audit("incident_update", incident_id=existing["id"], fingerprint=fp)
            return existing
        fps = state.setdefault("fingerprints", {})
        entry = fps.setdefault(fp, {})
        last_esc = float(entry.get("last_escalated_at") or 0)
        if last_esc and now - last_esc < self.cfg.cooldown_s:
            self.audit("incident_dedup_skip", fingerprint=fp,
                       cooldown_left=int(self.cfg.cooldown_s - (now - last_esc)))
            return None
        inc_id = f"inc-{datetime.fromtimestamp(now).strftime('%Y%m%d-%H%M%S')}-{_fingerprint_hash(fp)}"
        inc = {
            "id": inc_id,
            "fingerprint": fp,
            "service": service,
            "title": title,
            "detail": detail,
            "severity": "warning",
            "status": "escalated",
            "needs_human": True,
            "first_seen": _iso(now),
            "last_seen": _iso(now),
            "attempts": attempts or [],
            "suggested_actions": suggested_actions,
            "recovery_check": recovery_check or {"kind": "manual"},
            "notified_at": None,
            "notify_count": 0,
            "notify_attempts": 0,
            "last_notify_error": "",
            "next_notify_at": now,
            "snoozed_until": 0,
            "expires_at": now + self.cfg.expiry_s,
        }
        entry["last_escalated_at"] = now
        entry["incident_id"] = inc_id
        self._save_incident(inc)
        self.audit("incident_created", incident_id=inc_id, fingerprint=fp, service=service,
                   detail=detail, suggested_actions=suggested_actions)
        return inc

    def _feishu_chat_id(self) -> str:
        cid = os.environ.get("WB_FEISHU_CHAT_ID", "").strip()
        if cid:
            return cid
        try:
            return self.cfg.feishu_chat_file.read_text(encoding="utf-8").strip()
        except Exception:  # noqa: BLE001
            return ""

    def _feishu_get_token(self) -> str:
        if self._feishu_token and self.clock() < self._feishu_token_exp:
            return self._feishu_token
        import urllib.parse  # noqa: F401  (stdlib; 保持与 feishu_kb 一致的直连方式)
        cfg = json.loads(self.cfg.feishu_secrets.read_text(encoding="utf-8"))
        app_id, app_secret = cfg.get("app_id"), cfg.get("app_secret")
        if not app_id or not app_secret:
            raise RuntimeError("feishu.json 缺少 app_id/app_secret")
        req = urllib.request.Request(
            "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
            data=json.dumps({"app_id": app_id, "app_secret": app_secret}).encode(),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with _http_opener().open(req, timeout=15) as r:
            d = json.load(r)
        if d.get("code") != 0:
            raise RuntimeError(f"token 获取失败: {d}")
        self._feishu_token = d["tenant_access_token"]
        self._feishu_token_exp = self.clock() + float(d.get("expire", 7200)) - 120
        return self._feishu_token

    def _incident_message(self, inc: dict) -> str:
        lines = [
            f"【Niji 系统修复】事件 {inc['id']} 需要处理",
            f"服务: {inc.get('service')}",
            f"问题: {inc.get('title')}",
            f"详情: {inc.get('detail')}",
        ]
        acts = inc.get("suggested_actions") or []
        if acts:
            lines.append("可执行动作:")
            for a in acts:
                lines.append(f"  - {a.get('action')} ({a.get('risk')}): {a.get('description')} "
                             f"params={json.dumps(a.get('params') or {}, ensure_ascii=False)}")
        if inc.get("attempts"):
            lines.append(f"已尝试: {len(inc['attempts'])} 次（最近: {inc['attempts'][-1]}）")
        if any(isinstance(a, dict) and a.get("action") == "manual_apk_upgrade"
               for a in acts):
            info = describe_apk_upgrade(self.root)
            lines += [
                "APK 人工升级信息:",
                f"  versionName={info['version_name']} versionCode={info['version_code']}",
                f"  文件名={info['filename']} 分发目录={info['distribution_dir']}"
                f"（本地存在={info['apk_exists']}）",
                f"  安装链接={info['install_link'] or '未配置（需上传到 GitHub Release 资产并设置 WB_APK_INSTALL_URL）'}",
                "  请用户手动安装，不静默 adb 强装。",
            ]
        lines += [
            f"回复「同意 {inc['id']}」执行建议动作 / 「拒绝 {inc['id']}」关闭 / "
            f"「稍后 {inc['id']}」稍后提醒",
            f"或本机: scripts/wb repair approve {inc['id']} / reject {inc['id']}",
        ]
        return "\n".join(lines)

    def send_feishu(self, text: str) -> tuple[bool, str]:
        chat_id = self._feishu_chat_id()
        if not chat_id:
            return False, "未配置飞书通知 chat_id（等待 feishu_channel 收到消息后记录或设置 WB_FEISHU_CHAT_ID）"
        try:
            token = self._feishu_get_token()
            req = urllib.request.Request(
                "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id",
                data=json.dumps({
                    "receive_id": chat_id,
                    "msg_type": "text",
                    "content": json.dumps({"text": text[:2800]}, ensure_ascii=False),
                }).encode(),
                headers={"Authorization": f"Bearer {token}",
                         "Content-Type": "application/json"},
                method="POST",
            )
            with _http_opener().open(req, timeout=15) as r:
                d = json.load(r)
            if d.get("code") != 0:
                return False, f"feishu send failed: {d.get('code')} {d.get('msg')}"
            return True, ""
        except Exception as e:  # noqa: BLE001
            return False, repr(e)

    def probe_apk_notification(self, reason: str = "") -> dict | None:
        """生成 APK 人工升级 incident（含版本号/文件名/安装链接，不静默安装）。"""
        info = describe_apk_upgrade(self.root)
        now = self.clock()
        state = self.load_state()
        detail = (
            f"原因: {reason or '手机 App 侧 bug 且远程无法修复'}；"
            f"versionName={info['version_name']} versionCode={info['version_code']}；"
            f"APK 文件={info['filename']}；分发目录={info['distribution_dir']}"
            f"（本地存在={info['apk_exists']}）；"
            f"安装链接={info['install_link'] or '未配置 WB_APK_INSTALL_URL'}；"
            "需用户手动安装，不静默 adb 强装。"
        )
        fp = "manual_apk_upgrade"
        inc = self._escalate(
            state, fp, "niji-android-app", "手机 App 需要人工安装新版 APK", detail,
            [self._action_desc("manual_apk_upgrade", {"version_code": info["version_code"]})],
            {"kind": "manual"}, now,
        )
        self.save_state(state)
        return inc

    # ---------------- auto repair scheduling ----------------
    def _auto_allowed(self, state: dict, fp: str, now: float) -> tuple[bool, str, bool]:
        hourly = [t for t in (state.get("hourly_actions") or []) if now - float(t) < 3600]
        state["hourly_actions"] = hourly
        entry = state.setdefault("fingerprints", {}).setdefault(fp, {})
        if len(hourly) >= self.cfg.hourly_cap:
            return False, f"hourly cap reached ({self.cfg.hourly_cap}/h)", False
        if int(entry.get("attempts") or 0) >= self.cfg.max_attempts:
            return False, f"max auto attempts reached ({self.cfg.max_attempts})", True
        last = float(entry.get("last_attempt_at") or 0)
        if last and now - last < self.cfg.cooldown_s:
            left = int(self.cfg.cooldown_s - (now - last))
            return False, f"cooldown ({left}s left)", False
        return True, "", False

    def _attempt_auto(self, state: dict, fp: str, service: str, action: str,
                      params: dict | None, reason: str, now: float,
                      recovery_check: dict | None = None,
                      title: str = "已知故障自动修复失败，需人工确认") -> bool:
        allowed, why, exhausted = self._auto_allowed(state, fp, now)
        entry = state.setdefault("fingerprints", {}).setdefault(fp, {})
        if not allowed:
            last_skip = float(entry.get("last_skip_at") or 0)
            if entry.get("last_skip_reason") != why or now - last_skip >= 60:
                self.audit("auto_repair_skipped", fingerprint=fp, action=action, reason=why)
                entry["last_skip_reason"] = why
                entry["last_skip_at"] = now
            if exhausted:
                self._escalate(state, fp, service, title, reason,
                               [self._action_desc(action, params)],
                               recovery_check, now,
                               attempts=entry.get("attempt_history") or [])
            return False
        if self.dry_run:
            self.audit("auto_repair_would_execute", fingerprint=fp, action=action,
                       params=params or {}, reason=reason)
            return False
        entry["attempts"] = int(entry.get("attempts") or 0) + 1
        entry["last_attempt_at"] = now
        state.setdefault("hourly_actions", []).append(now)
        self.audit("auto_repair", fingerprint=fp, service=service, action=action,
                   params=params or {}, reason=reason, attempt=entry["attempts"])
        result = self.execute_action(action, params)
        rec = {"at": _iso(now), "action": action, "params": params or {},
               "ok": bool(result.get("ok")), "result": str(result)[:300]}
        entry.setdefault("attempt_history", []).append(rec)
        entry["attempt_history"] = entry["attempt_history"][-5:]
        if result.get("ok"):
            entry["fail_streak"] = 0
            self.audit("auto_repair_result", fingerprint=fp, action=action, ok=True)
        else:
            entry["fail_streak"] = int(entry.get("fail_streak") or 0) + 1
            self.audit("auto_repair_result", fingerprint=fp, action=action, ok=False,
                       error=str(result.get("error") or result)[:300])
            if entry["fail_streak"] >= self.cfg.max_attempts:
                self._escalate(state, fp, service, title,
                               f"自动动作 {action} 连续失败: {str(result)[:300]}",
                               [self._action_desc(action, params)],
                               recovery_check, now, attempts=entry["attempt_history"])
        return bool(result.get("ok"))

    def _mark_recovered(self, state: dict, fp_prefixes: tuple[str, ...]) -> None:
        fps = state.setdefault("fingerprints", {})
        for fp in list(fps.keys()):
            if any(fp == p or fp.startswith(p) for p in fp_prefixes):
                fps[fp]["attempts"] = 0
                fps[fp]["fail_streak"] = 0

    # ---------------- recovery checks ----------------
    def _recovery_ok(self, inc: dict) -> bool | None:
        spec = inc.get("recovery_check") or {}
        kind = spec.get("kind")
        if kind in ("bridge_alive",):
            p = self.probe_bridge()
            return bool(p["pids"] and p["health_ok"])
        if kind == "bridge_health":
            p = self.probe_bridge()
            if p["auth_fail"]:
                return False
            if not p["pids"]:
                return None
            return bool(p["health_ok"])
        if kind == "bridge_stuck":
            p = self.probe_bridge()
            if not p["health_ok"]:
                return None
            sessions = set(spec.get("sessions") or [])
            cur = {sid for sid, _ in p["stuck"]}
            if not sessions:
                return not cur
            return not (sessions & cur)
        if kind == "bridge_zombie_clear":
            pids = set(self._pgrep(BRIDGE_PATTERN))
            if not pids:
                return None
            return not any(z["ppid"] in pids for z in self._zombies())
        if kind == "tailscale_online":
            t = self.probe_tailscale()
            if not t.get("available") or not t.get("ok"):
                return None
            return t.get("online") is True
        if kind == "adb_reverse":
            serial = str(spec.get("serial") or "")
            a = self._adb_probe(serial)
            if not a.get("available") or not a.get("connected"):
                return None
            return bool(a.get("reverse_ok"))
        if kind in ("gateway_health", "world_health"):
            url = self.cfg.gateway_url if kind == "gateway_health" else self.cfg.world_url
            return self._health_probe(url)
        return None

    def _process_pending(self, state: dict, now: float) -> None:
        for _, inc in self._load_incidents():
            status = inc.get("status")
            if status in ("resolved", "dismissed", "rejected"):
                continue
            if now >= float(inc.get("expires_at") or 0):
                inc["status"] = "dismissed"
                inc["resolution"] = "expired"
                inc["resolved_at"] = _iso(now)
                self.audit("incident_expired", incident_id=inc["id"],
                           fingerprint=inc.get("fingerprint"))
                self._move_resolved(inc)
                continue
            try:
                recovered = self._recovery_ok(inc)
            except Exception as e:  # noqa: BLE001
                recovered = None
                self.audit("recovery_check_error", incident_id=inc["id"], error=repr(e))
            if recovered is True:
                inc["status"] = "resolved"
                inc["resolution"] = "auto_recovered"
                inc["resolved_at"] = _iso(now)
                self.audit("incident_auto_recovered", incident_id=inc["id"],
                           fingerprint=inc.get("fingerprint"))
                self._move_resolved(inc)
                self._mark_recovered(state, (str(inc.get("fingerprint") or ""),))
                continue
            if not inc.get("needs_human"):
                continue
            if now < float(inc.get("snoozed_until") or 0):
                continue
            if int(inc.get("notify_count") or 0) >= self.cfg.notify_max:
                continue
            if now < float(inc.get("next_notify_at") or 0):
                continue
            msg = self._incident_message(inc)
            ok, err = self.send_feishu(msg)
            inc["notify_attempts"] = int(inc.get("notify_attempts") or 0) + 1
            inc["last_notify_attempt_at"] = _iso(now)
            if ok:
                inc["notify_count"] = int(inc.get("notify_count") or 0) + 1
                inc["notified_at"] = _iso(now)
                inc["last_notify_error"] = ""
                inc["next_notify_at"] = now + self.cfg.notify_interval_s
                self.audit("notify_sent", incident_id=inc["id"], count=inc["notify_count"])
            else:
                inc["last_notify_error"] = str(err)[:300]
                delay = (self.cfg.notify_retry_s if inc["notify_attempts"] < 5
                         else self.cfg.notify_interval_s)
                inc["next_notify_at"] = now + delay
                self.audit("notify_failed", incident_id=inc["id"], error=str(err)[:300],
                           queued=True)
            self._save_incident(inc)

    # ---------------- monitors ----------------
    def _check_bridge(self, state: dict, now: float) -> None:
        p = self.probe_bridge()
        if not p["pids"]:
            state["bridge_health_fails"] = 0
            self._attempt_auto(
                state, "bridge_down", "niji-bridge", "start_bridge", {},
                "bridge 进程不存在", now,
                recovery_check={"kind": "bridge_alive"},
                title="bridge 反复无法拉起，需人工确认",
            )
            return
        if p["auth_fail"]:
            state["bridge_health_fails"] = 0
            self._escalate(
                state, "bridge_auth_fail", "niji-bridge", "bridge 鉴权失败",
                f"健康检查返回 401/403：{p['error'][:200]}；请检查 .agent/secrets/niji_bridge_token "
                "与调用方 token 是否一致（自动修复不修改密钥）",
                [], {"kind": "manual"}, now,
            )
            return
        if not p["health_ok"]:
            fails = int(state.get("bridge_health_fails") or 0) + 1
            state["bridge_health_fails"] = fails
            self.audit("bridge_health_fail", fails=fails, error=p["error"][:200])
            if fails >= self.cfg.health_fail_limit:
                self._attempt_auto(
                    state, "bridge_health_fail", "niji-bridge", "restart_bridge", {},
                    f"health 连续 {fails} 次失败: {p['error'][:160]}", now,
                    recovery_check={"kind": "bridge_alive"},
                    title="bridge health 连续失败且自动重启未恢复",
                )
                state["bridge_health_fails"] = 0
            return
        # health ok
        state["bridge_health_fails"] = 0
        self._mark_recovered(state, ("bridge_down", "bridge_health_fail", "bridge_auth_fail"))
        stuck_cancels = state.setdefault("stuck_cancels", {})
        cur_sids = {sid for sid, _ in p["stuck"]}
        # 清理已恢复会话记录
        for sid in list(stuck_cancels.keys()):
            if sid not in cur_sids:
                stuck_cancels.pop(sid, None)
                self._mark_recovered(state, (f"bridge_stuck:{sid}", f"bridge_stuck_persist:{sid}"))
        if not p["stuck"]:
            self._mark_recovered(state, ("bridge_stuck", "bridge_stuck_persist"))
            return
        detail = ", ".join(f"{sid} age={round(age, 1)}s" for sid, age in p["stuck"])
        for sid, _age in p["stuck"]:
            ts = float(stuck_cancels.get(sid) or 0)
            if ts and now - ts >= self.cfg.stuck_verify_s:
                # cancel 后仍未恢复 → 升级为重启 bridge
                self._attempt_auto(
                    state, f"bridge_stuck_persist:{sid}", "niji-bridge",
                    "restart_bridge", {},
                    f"卡死会话 cancel 后仍未恢复: {detail}", now,
                    recovery_check={"kind": "bridge_stuck", "sessions": [sid]},
                    title="卡死会话 cancel 后仍未恢复，重启 bridge 也失败",
                )
            elif not ts:
                ok = self._attempt_auto(
                    state, f"bridge_stuck:{sid}", "niji-bridge",
                    "cancel_stuck_sessions", {},
                    f"检测到无心跳卡死会话: {detail}", now,
                    recovery_check={"kind": "bridge_stuck", "sessions": [sid]},
                    title="卡死会话自动 cancel 失败",
                )
                if ok:
                    stuck_cancels[sid] = now

    def _check_tailscale(self, state: dict, now: float) -> None:
        last = float(state.get("last_tailscale_check") or 0)
        if last and now - last < self.cfg.tailscale_interval_s:
            return
        state["last_tailscale_check"] = now
        t = self.probe_tailscale()
        if not t.get("available"):
            return
        if not t.get("ok"):
            fails = int(state.get("tailscale_fails") or 0) + 1
            state["tailscale_fails"] = fails
            self.audit("tailscale_status_error", fails=fails, error=t.get("error"))
            if fails >= 2:
                self._escalate(
                    state, "tailscale_status_error", "tailscale", "Tailscale 状态读取失败",
                    str(t.get("error"))[:300], [], {"kind": "manual"}, now,
                )
            return
        state["tailscale_fails"] = 0
        if t.get("online") is False and not t.get("data_plane_ok"):
            self._attempt_auto(
                state, "tailscale_offline", "tailscale", "restart_tailscaled", {},
                "Tailscale Self.Online=false 且数据面 ping 不通", now,
                recovery_check={"kind": "tailscale_online"},
                title="Tailscale 离线且自动重启失败",
            )
        elif t.get("online") is False:
            # 控制面抖动但数据面正常：不重启（重启会打断现有 bridge 连接）
            self._mark_recovered(state, ("tailscale_offline",))
        else:
            self._mark_recovered(state, ("tailscale_offline",))

    def _check_adb(self, state: dict, now: float) -> None:
        if not self.cfg.adb_bin.exists():
            return
        last = float(state.get("last_adb_check") or 0)
        if last and now - last < self.cfg.adb_interval_s:
            return
        state["last_adb_check"] = now
        for serial in self.cfg.adb_serials:
            a = self._adb_probe(serial)
            if not a.get("available") or not a.get("connected"):
                continue
            if a.get("reverse_ok"):
                self._mark_recovered(state, (f"adb_reverse_missing:{serial}",))
                continue
            self._attempt_auto(
                state, f"adb_reverse_missing:{serial}", "adb", "adb_reverse",
                {"serial": serial}, f"设备 {serial} 在线但缺少 reverse tcp:8791", now,
                recovery_check={"kind": "adb_reverse", "serial": serial},
                title="ADB reverse 自动补建失败",
            )

    def _check_upstream(self, state: dict, now: float) -> None:
        last = float(state.get("last_upstream_check") or 0)
        if last and now - last < self.cfg.phoenix_interval_s:
            return
        state["last_upstream_check"] = now
        for name, port, key, pidfile_name, action in (
            ("gateway", 8790, "gateway_fails", "gateway.pid", "start_gateway"),
            ("world", 8787, "world_fails", "world.pid", "start_world"),
        ):
            pidfile = self.root / ".agent/data" / pidfile_name
            if not pidfile.exists():
                continue  # 未通过 scripts 启动的服务不接管
            pid_alive = False
            try:
                pid_alive = self._pid_alive(int(pidfile.read_text().strip()))
            except Exception:  # noqa: BLE001
                pass
            url = self.cfg.gateway_url if name == "gateway" else self.cfg.world_url
            if pid_alive and self._health_probe(url):
                state[key] = 0
                self._mark_recovered(state, (f"{name}_down",))
                continue
            fails = int(state.get(key) or 0) + 1
            state[key] = fails
            if fails >= self.cfg.health_fail_limit:
                self._attempt_auto(
                    state, f"{name}_down", name, action, {},
                    f"{name} 进程/健康异常 (pid_alive={pid_alive})", now,
                    recovery_check={"kind": f"{name}_health"},
                    title=f"{name} 自动拉起失败",
                )
                state[key] = 0

    def _check_zombies(self, state: dict, now: float) -> None:
        zombies = self._zombies()
        if not zombies:
            state["zombie_streak"] = 0
            self._mark_recovered(state, ("bridge_zombie", "zombie_processes"))
            return
        streak = int(state.get("zombie_streak") or 0) + 1
        state["zombie_streak"] = streak
        if streak < self.cfg.zombie_fail_limit:
            self.audit("zombie_observed", streak=streak, zombies=zombies[:5])
            return
        bridge_pids = set(self._pgrep(BRIDGE_PATTERN))
        bridge_children = [z for z in zombies if z["ppid"] in bridge_pids]
        others = [z for z in zombies if z["ppid"] not in bridge_pids]
        if bridge_children:
            self._attempt_auto(
                state, "bridge_zombie", "niji-bridge", "restart_bridge", {},
                f"bridge 子进程僵尸: {bridge_children[:5]}", now,
                recovery_check={"kind": "bridge_zombie_clear"},
                title="bridge 僵尸进程自动回收失败",
            )
        if others:
            self._escalate(
                state, "zombie_processes", "system", "检测到僵尸进程",
                f"僵尸进程: {others[:5]}（父进程非 bridge，需人工排查父进程）",
                [], {"kind": "manual"}, now,
            )

    def tick(self) -> dict:
        now = self.clock()
        state = self.load_state()
        self._process_pending(state, now)
        self._check_bridge(state, now)
        self._check_tailscale(state, now)
        self._check_adb(state, now)
        self._check_upstream(state, now)
        self._check_zombies(state, now)
        self.save_state(state)
        return {"ts": _iso(now), "dry_run": self.dry_run,
                "pending_incidents": len(self._load_incidents())}

    # ---------------- human decisions ----------------
    def _find_pending(self, inc_id: str) -> tuple[Path | None, dict | None]:
        path = self._pending_path(inc_id)
        if not path.exists():
            return None, None
        try:
            return path, json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return path, None

    def approve(self, inc_id: str) -> tuple[bool, str]:
        now = self.clock()
        _, inc = self._find_pending(inc_id)
        if not inc:
            return False, f"事件 {inc_id} 不存在或已处理"
        acts = [a for a in (inc.get("suggested_actions") or [])
                if isinstance(a, dict) and a.get("action") in (
                    "start_bridge", "restart_bridge", "cancel_stuck_sessions",
                    "restart_tailscaled", "adb_reverse", "start_gateway",
                    "start_world", "manual_apk_upgrade")]
        if not acts:
            return False, f"事件 {inc_id} 没有预先声明的可执行动作，请按说明人工处理"
        chosen = acts[0]
        action, params = chosen["action"], chosen.get("params") or {}
        need, why = self.preconditions(action, params)
        self.audit("human_decision", incident_id=inc_id, decision="approve",
                   action=action, params=params, precondition=why, need=need)
        if not need:
            inc["status"] = "resolved"
            inc["resolution"] = "precondition_cleared"
            inc["resolved_at"] = _iso(now)
            inc["decisions"] = (inc.get("decisions") or []) + [{
                "at": _iso(now), "decision": "approve", "action": action,
                "note": why, "executed": False,
            }]
            self._move_resolved(inc)
            return True, f"现状已恢复（{why}），未执行动作，事件已关闭"
        result = self.execute_action(action, params)
        inc.setdefault("attempts", []).append({
            "at": _iso(now), "action": action, "params": params,
            "ok": bool(result.get("ok")), "result": str(result)[:300], "source": "human",
        })
        inc.setdefault("decisions", []).append({
            "at": _iso(now), "decision": "approve", "action": action,
            "executed": True, "ok": bool(result.get("ok")), "result": str(result)[:300],
        })
        inc["last_seen"] = _iso(now)
        if result.get("ok"):
            inc["status"] = "resolved"
            inc["resolution"] = ("approved_manual" if action == "manual_apk_upgrade"
                                 else "approved_executed")
            inc["resolved_at"] = _iso(now)
            self._move_resolved(inc)
            msg = result.get("message") or str(result.get("response") or "已执行")
            return True, f"已执行 {action}: {msg}"
        inc["status"] = "escalated"
        inc["next_notify_at"] = now + self.cfg.notify_retry_s
        self._save_incident(inc)
        return False, f"执行 {action} 失败: {result.get('error') or str(result)[:200]}"

    def reject(self, inc_id: str) -> tuple[bool, str]:
        now = self.clock()
        _, inc = self._find_pending(inc_id)
        if not inc:
            return False, f"事件 {inc_id} 不存在或已处理"
        inc["status"] = "dismissed"
        inc["resolution"] = "rejected_by_human"
        inc["resolved_at"] = _iso(now)
        inc.setdefault("decisions", []).append({"at": _iso(now), "decision": "reject"})
        self.audit("human_decision", incident_id=inc_id, decision="reject")
        self._move_resolved(inc)
        return True, f"事件 {inc_id} 已拒绝关闭"

    def snooze(self, inc_id: str) -> tuple[bool, str]:
        now = self.clock()
        _, inc = self._find_pending(inc_id)
        if not inc:
            return False, f"事件 {inc_id} 不存在或已处理"
        until = now + self.cfg.snooze_s
        inc["snoozed_until"] = until
        inc["next_notify_at"] = max(float(inc.get("next_notify_at") or 0), until)
        inc.setdefault("decisions", []).append({
            "at": _iso(now), "decision": "snooze", "until": _iso(until)})
        self.audit("human_decision", incident_id=inc_id, decision="snooze",
                   until=_iso(until))
        self._save_incident(inc)
        return True, f"事件 {inc_id} 已稍后，将于 {_iso(until)} 再提醒"


# ---------------- CLI ----------------
def handle_human_reply(text: str) -> tuple[bool, str, str]:
    """解析飞书回复「同意/拒绝/稍后 <id>」，返回 (是否命中, ok, 回复文案)。"""
    m = re.match(r"^\s*(同意|拒绝|稍后)\s+(\S+)\s*$", text)
    if not m:
        return False, False, ""
    verb, inc_id = m.group(1), m.group(2)
    d = RepairDaemon(REPO)
    if verb == "同意":
        ok, msg = d.approve(inc_id)
    elif verb == "拒绝":
        ok, msg = d.reject(inc_id)
    else:
        ok, msg = d.snooze(inc_id)
    return True, ok, msg


def cmd_daemon(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    d = RepairDaemon(root, dry_run=args.dry_run, config=RepairConfig(root))
    interval = args.interval if args.interval is not None else d.cfg.interval_s
    if args.once:
        summary = d.tick()
        print(json.dumps(summary, ensure_ascii=False))
        return 0
    pidfile = root / ".agent/data/runtime/system_repair_daemon.pid"
    pidfile.parent.mkdir(parents=True, exist_ok=True)
    if not args.dry_run:
        try:
            old = int(pidfile.read_text().strip())
            if old != os.getpid() and d._pid_alive(old):
                print(f"another system_repair daemon running (pid {old})", file=sys.stderr)
                return 0
        except Exception:  # noqa: BLE001
            pass
        pidfile.write_text(str(os.getpid()), encoding="utf-8")
    d.audit("daemon_start", interval_s=interval, dry_run=args.dry_run)
    stop = {"flag": False}

    def _stop(*_a):
        stop["flag"] = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        while not stop["flag"]:
            try:
                d.tick()
            except Exception as e:  # noqa: BLE001
                d.audit("daemon_tick_error", error=repr(e))
            end = time.time() + interval
            while not stop["flag"] and time.time() < end:
                time.sleep(min(0.5, max(0.0, end - time.time())))
    finally:
        d.audit("daemon_stop")
        if not args.dry_run:
            try:
                if pidfile.read_text().strip() == str(os.getpid()):
                    pidfile.unlink()
            except Exception:  # noqa: BLE001
                pass
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    d = RepairDaemon(root, config=RepairConfig(root))
    items = []
    for _, inc in d._load_incidents():
        items.append({k: inc.get(k) for k in
                      ("id", "fingerprint", "service", "title", "status", "needs_human",
                       "first_seen", "last_seen", "notify_count", "notify_attempts",
                       "last_notify_error", "suggested_actions")})
    print(json.dumps(items, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PC 侧常驻自动修复服务（P0-2）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pd = sub.add_parser("daemon")
    pd.add_argument("--root", default=str(REPO))
    pd.add_argument("--interval", type=float)
    pd.add_argument("--once", action="store_true")
    pd.add_argument("--dry-run", action="store_true")
    pl = sub.add_parser("list")
    pl.add_argument("--root", default=str(REPO))
    ps = sub.add_parser("status")
    ps.add_argument("--root", default=str(REPO))
    for verb in ("approve", "reject", "snooze"):
        p = sub.add_parser(verb)
        p.add_argument("incident_id")
        p.add_argument("--root", default=str(REPO))
        p.add_argument("--json", action="store_true")
    pa = sub.add_parser("apk-incident")
    pa.add_argument("--reason", default="")
    pa.add_argument("--root", default=str(REPO))
    args = ap.parse_args(argv)

    if args.cmd == "daemon":
        return cmd_daemon(args)
    if args.cmd == "list":
        return cmd_list(args)
    if args.cmd == "status":
        root = Path(args.root).resolve()
        d = RepairDaemon(root, config=RepairConfig(root))
        print(json.dumps({"state": d.load_state(),
                          "pending": [i.get("id") for _, i in d._load_incidents()]},
                         ensure_ascii=False, indent=2))
        return 0
    if args.cmd in ("approve", "reject", "snooze"):
        root = Path(args.root).resolve()
        d = RepairDaemon(root, config=RepairConfig(root))
        fn = {"approve": d.approve, "reject": d.reject, "snooze": d.snooze}[args.cmd]
        ok, msg = fn(args.incident_id)
        print(json.dumps({"ok": ok, "message": msg}, ensure_ascii=False)
              if args.json else msg)
        return 0 if ok else 1
    if args.cmd == "apk-incident":
        root = Path(args.root).resolve()
        d = RepairDaemon(root, config=RepairConfig(root))
        inc = d.probe_apk_notification(args.reason)
        print(json.dumps(inc, ensure_ascii=False, indent=2) if inc else "{}")
        return 0 if inc else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
