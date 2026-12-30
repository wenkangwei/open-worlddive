#!/usr/bin/env python3
"""system_repair.py 自检（纯标准库，临时目录 + 本地假 bridge HTTP 服务）。

覆盖：bridge 卡死 cancel/重启/耗尽升级、health 连续失败重启、鉴权失败升级、
incident 通知去重/重试/最多 3 次、审批前重校验+白名单、拒绝/稍后/过期、
运行中恢复自动关闭、Tailscale/ADB 自愈、APK 人工升级 incident、僵尸检测、冷却/上限。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import system_repair as sr  # noqa: E402

FAILS = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global FAILS
    if not cond:
        FAILS += 1
    print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" — {detail}" if not cond and detail else ""))


class FakeBridge:
    def __init__(self):
        self.health = {"ok": True}
        self.health_status = 200
        self.busy = {"streams": [], "stalled": [], "stalled_threshold_s": 600}
        self.cancel_calls = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/v1/health":
                    if outer.health_status != 200:
                        self._send(outer.health_status, {"error": "fail"})
                    else:
                        self._send(200, outer.health)
                elif self.path == "/v1/busy":
                    self._send(200, outer.busy)
                else:
                    self._send(404, {"error": "nf"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b"{}"
                if self.path == "/v1/cancel":
                    outer.cancel_calls.append(json.loads(raw or b"{}"))
                    self._send(200, {"ok": True})
                else:
                    self._send(404, {"error": "nf"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class FakeSystem:
    def __init__(self, bridge_url: str | None = None, bridge_running: bool = True):
        self.bridge_running = bridge_running
        self.bridge_url = bridge_url or "http://127.0.0.1:1"
        self.tailscale_online = True
        self.tailscale_error = False
        self.adb_state = "offline"
        self.adb_reverse_ok = True
        self.zombies: list[str] = []
        self.calls: list[list[str]] = []

    def run(self, cmd, *, timeout=10.0, env=None, cwd=None):
        self.calls.append(list(cmd))
        if cmd[0] == "pgrep":
            if "bridge" in cmd[-1] and self.bridge_running:
                return 0, "4242\n", ""
            return 1, "", ""
        if cmd[0] == "ps":
            return 0, "\n".join(self.zombies), ""
        if cmd[0] == "/usr/bin/tailscale":
            if self.tailscale_error:
                return 1, "", "boom"
            return 0, json.dumps({"Self": {"Online": self.tailscale_online}}), ""
        if cmd[0].endswith("/adb"):
            if cmd[3] == "get-state":
                return (0, self.adb_state + "\n", "") if self.adb_state == "device" else (1, "", "offline")
            if cmd[3:5] == ["reverse", "--list"]:
                out = "UsbFfs tcp:8791 tcp:8791\n" if self.adb_reverse_ok else ""
                return 0, out, ""
            if cmd[3:5] == ["reverse", "tcp:8791"]:
                self.adb_reverse_ok = True
                return 0, "", ""
        if cmd[0] == "/mnt/c/Windows/System32/wsl.exe":
            self.tailscale_online = True
            return 0, "", ""
        if cmd[0] == "bash":
            return 0, "started", ""
        return 0, "", ""


class TestDaemon(sr.RepairDaemon):
    """记录被批准的自动动作，不真正操作系统。"""

    def __init__(self, root: Path, fs: FakeSystem, *, now: float = 1_000_000.0,
                 action_ok: bool = True):
        self._now = now
        super().__init__(root, runner=fs.run, clock=lambda: self._now)
        self.fs = fs
        self.recorded_actions: list[tuple[str, dict]] = []
        self.action_ok = action_ok
        self.probe_override = None

    def advance(self, seconds: float) -> None:
        self._now += seconds

    def probe_bridge(self):
        if self.probe_override is not None:
            return self.probe_override
        return super().probe_bridge()

    def execute_action(self, action, params=None):
        if action not in ("start_bridge", "restart_bridge", "cancel_stuck_sessions",
                          "restart_tailscaled", "adb_reverse", "start_gateway",
                          "start_world", "manual_apk_upgrade", "evil_shell"):
            return super().execute_action(action, params)
        self.recorded_actions.append((action, dict(params or {})))
        if action == "cancel_stuck_sessions":
            # 发真实 HTTP cancel 到假服务
            base = super().execute_action(action, params)
            if not base.get("ok"):
                return base
        if action == "manual_apk_upgrade":
            return super().execute_action(action, params)
        if not self.action_ok:
            return {"ok": False, "error": "fake failure"}
        return {"ok": True, "message": f"fake {action}"}


def make_env(tmp: str, bridge: FakeBridge, fs: FakeSystem, **cfg) -> TestDaemon:
    root = Path(tmp)
    d = TestDaemon(root, fs)
    d.cfg.bridge_url = bridge.url
    d.cfg.cooldown_s = cfg.get("cooldown", 60)
    d.cfg.hourly_cap = cfg.get("hourly_cap", 20)
    d.cfg.max_attempts = cfg.get("max_attempts", 2)
    d.cfg.health_fail_limit = cfg.get("health_fail_limit", 2)
    d.cfg.stuck_verify_s = cfg.get("stuck_verify_s", 15)
    d.cfg.notify_interval_s = cfg.get("notify_interval_s", 1800)
    d.cfg.notify_retry_s = cfg.get("notify_retry_s", 60)
    d.cfg.notify_max = cfg.get("notify_max", 3)
    d.cfg.snooze_s = cfg.get("snooze_s", 1800)
    d.cfg.expiry_s = cfg.get("expiry_s", 86400)
    d.cfg.tailscale_interval_s = 0
    d.cfg.adb_interval_s = 0
    d.cfg.phoenix_interval_s = 0
    return d


def main() -> int:
    # 1) bridge 卡死：cancel → 仍未恢复→restart→耗尽→incident
    with tempfile.TemporaryDirectory() as td:
        br, fs = FakeBridge(), FakeSystem()
        br.busy = {"streams": [{"session_id": "s1", "last_event_age_s": 700}],
                   "stalled": [], "stalled_threshold_s": 600}
        d = make_env(td, br, fs, cooldown=1, max_attempts=2)
        d.tick()
        check("stuck → cancel action", any(a == "cancel_stuck_sessions" for a, _ in d.recorded_actions),
              str(d.recorded_actions))
        check("stuck cancel HTTP called", len(br.cancel_calls) == 1)
        d.advance(20)
        d.tick()
        check("still stuck → restart bridge", any(a == "restart_bridge" for a, _ in d.recorded_actions),
              str(d.recorded_actions))
        d.advance(5)
        d.tick()
        restart_count = sum(1 for a, _ in d.recorded_actions if a == "restart_bridge")
        check("persist attempt limited/retried", restart_count == 2, str(d.recorded_actions))
        d.advance(5)
        d.tick()
        incs = d._load_incidents()
        check("exhausted attempts → incident escalated",
              len(incs) == 1 and incs[0][1]["needs_human"] is True
              and incs[0][1]["service"] == "niji-bridge", str(incs))
        check("incident has suggested restart_bridge",
              incs and any(a["action"] == "restart_bridge"
                           for a in incs[0][1]["suggested_actions"]))
        # 审计日志存在
        audit = d.cfg.audit_log.read_text(encoding="utf-8")
        check("audit log records auto_repair + incident_created",
              "auto_repair" in audit and "incident_created" in audit)
        br.close()

    # 2) bridge health 连续失败 → 重启；鉴权失败 → incident 不重启
    with tempfile.TemporaryDirectory() as td:
        br, fs = FakeBridge(), FakeSystem()
        br.health_status = 500
        d = make_env(td, br, fs, cooldown=1)
        d.tick()
        check("health fail 1/2 no action", not d.recorded_actions)
        d.tick()
        check("health fail 2/2 restart_bridge", any(a == "restart_bridge" for a, _ in d.recorded_actions))
        br.close()
    with tempfile.TemporaryDirectory() as td:
        br, fs = FakeBridge(), FakeSystem()
        br.health_status = 401
        d = make_env(td, br, fs)
        d.tick(); d.tick()
        incs = d._load_incidents()
        check("auth fail → incident no auto restart",
              not d.recorded_actions and len(incs) == 1
              and incs[0][1]["fingerprint"] == "bridge_auth_fail", str(incs))
        br.close()

    # 3) incident 通知：失败保留队列重试、成功后每 30min 最多 3 次
    with tempfile.TemporaryDirectory() as td:
        br, fs = FakeBridge(), FakeSystem()
        d = make_env(td, br, fs, notify_interval_s=1800, notify_retry_s=60, notify_max=3)
        sent = []
        state = d.load_state()
        d._escalate(state, "unknown_x", "svc", "t", "detail",
                    [{"action": "restart_bridge", "params": {}, "risk": "medium",
                      "description": "重启"}],
                    {"kind": "manual"}, d.clock())
        d.save_state(state)
        fail_mode = {"on": True}

        def fake_send(text):
            if fail_mode["on"]:
                return False, "network down"
            sent.append(text)
            return True, ""

        d.send_feishu = fake_send
        d.tick()
        inc = d._load_incidents()[0][1]
        check("notify failure queued (count 0, attempts 1, pending)",
              inc["notify_count"] == 0 and inc["notify_attempts"] == 1
              and inc["last_notify_error"] == "network down" and len(d._load_incidents()) == 1)
        d.advance(61)
        fail_mode["on"] = False
        d.tick()
        inc = d._load_incidents()[0][1]
        check("notify retry success count=1", inc["notify_count"] == 1 and len(sent) == 1)
        check("incident message has reply instructions",
              "同意 " in sent[0] and "拒绝 " in sent[0] and "稍后 " in sent[0], sent[0])
        for _ in range(3):
            d.advance(1801)
            d.tick()
        check("notify capped at 3", len(sent) == 3,
              f"{len(sent)} {d._load_incidents()[0][1]['notify_count']}")
        br.close()

    # 4) 审批前重校验 + 白名单 + 拒绝/稍后/过期 + 运行中自动恢复
    with tempfile.TemporaryDirectory() as td:
        br, fs = FakeBridge(), FakeSystem()
        d = make_env(td, br, fs)
        state = d.load_state()
        inc = d._escalate(state, "fp1", "niji-bridge", "t1", "d",
                          [{"action": "restart_bridge", "params": {}, "risk": "medium",
                            "description": "重启"}],
                          {"kind": "manual"}, d.clock())
        d.save_state(state)
        d.send_feishu = lambda text: (True, "")
        # 现状已恢复 → 不执行
        fake_probe = {"pids": [1], "alive": True, "health_ok": True, "auth_fail": False,
                      "error": "", "stuck": [], "busy": {}}
        d.probe_override = fake_probe
        ok, msg = d.approve(inc["id"])
        check("approve revalidates → precondition cleared", ok and "现状已恢复" in msg
              and not d.recorded_actions, msg)
        resolved = json.loads((d.cfg.resolved_dir / f"{inc['id']}.json").read_text())
        check("precondition cleared resolution", resolved["resolution"] == "precondition_cleared")
        # 仍不健康 → 执行预先声明动作
        d.probe_override = {"pids": [1], "alive": True, "health_ok": False,
                            "auth_fail": False, "error": "down", "stuck": [], "busy": {}}
        inc2 = d._escalate(state, "fp2", "niji-bridge", "t2", "d",
                           [{"action": "restart_bridge", "params": {}, "risk": "medium",
                             "description": "重启"}],
                           {"kind": "manual"}, d.clock())
        d.save_state(state)
        ok, msg = d.approve(inc2["id"])
        check("approve executes declared action", ok and any(
            a == "restart_bridge" for a, _ in d.recorded_actions), msg)
        # 未知动作拒绝
        inc3 = d._escalate(state, "fp3", "svc", "t3", "d",
                           [{"action": "evil_shell", "params": {"cmd": "rm -rf /"},
                             "risk": "high", "description": "x"}],
                           {"kind": "manual"}, d.clock())
        d.save_state(state)
        ok, msg = d.approve(inc3["id"])
        check("approve rejects undeclared/unknown action", not ok, msg)
        # 基础 execute_action 拒绝未知动作
        ok_exec = sr.RepairDaemon(d.root, runner=fs.run, clock=d.clock).execute_action("evil_shell", {})
        check("execute_action allowlist blocks unknown", not ok_exec["ok"])
        # 拒绝
        ok, _ = d.reject(inc3["id"])
        r3 = json.loads((d.cfg.resolved_dir / f"{inc3['id']}.json").read_text())
        check("reject → dismissed/rejected_by_human",
              ok and r3["status"] == "dismissed" and r3["resolution"] == "rejected_by_human")
        # 稍后
        inc4 = d._escalate(state, "fp4", "svc", "t4", "d", [], {"kind": "manual"}, d.clock())
        d.save_state(state)
        ok, msg = d.snooze(inc4["id"])
        inc4_now = d._load_incidents()[0][1]
        check("snooze sets snoozed_until", ok and inc4_now["snoozed_until"] > d.clock())
        # 过期
        inc4_now["expires_at"] = d.clock() - 1
        d._save_incident(inc4_now)
        d.tick()
        r4 = json.loads((d.cfg.resolved_dir / f"{inc4['id']}.json").read_text())
        check("expired → dismissed/expired",
              r4["status"] == "dismissed" and r4["resolution"] == "expired")
        # 运行中自动恢复
        inc5 = d._escalate(state, "fp5", "niji-bridge", "t5", "d", [],
                           {"kind": "bridge_health"}, d.clock())
        d.save_state(state)
        d.probe_override = {"pids": [1], "alive": True, "health_ok": True,
                            "auth_fail": False, "error": "", "stuck": [], "busy": {}}
        d.tick()
        r5 = json.loads((d.cfg.resolved_dir / f"{inc5['id']}.json").read_text())
        check("auto recovery closes incident",
              r5["status"] == "resolved" and r5["resolution"] == "auto_recovered")
        br.close()

    # 5) Tailscale 离线自愈 + ADB reverse 补建
    with tempfile.TemporaryDirectory() as td:
        br, fs = FakeBridge(), FakeSystem()
        fs.tailscale_online = False
        fs.adb_state = "device"
        fs.adb_reverse_ok = False
        d = make_env(td, br, fs)
        adb_path = d.cfg.adb_bin
        adb_path.parent.mkdir(parents=True, exist_ok=True)
        adb_path.write_text("#!/bin/sh\nexit 0\n")
        adb_path.chmod(0o755)
        d.tick()
        acts = [a for a, _ in d.recorded_actions]
        check("tailscale offline → restart_tailscaled", "restart_tailscaled" in acts, str(acts))
        check("adb reverse missing → adb_reverse", "adb_reverse" in acts, str(acts))
        d.advance(40)
        d.tick()
        acts = [a for a, _ in d.recorded_actions]
        check("tailscale online recovered → no repeat", acts.count("restart_tailscaled") == 1, str(acts))
        br.close()

    # 6) APK 人工升级 incident（版本/文件名/链接）+ approve 确认
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        gradle = root / sr.GRADLE_REL
        gradle.parent.mkdir(parents=True, exist_ok=True)
        gradle.write_text('versionCode = 18\nversionName = "1.0.0-beta.18"\n')
        apk = root / sr.APK_REL
        apk.parent.mkdir(parents=True, exist_ok=True)
        apk.write_bytes(b"x")
        br, fs = FakeBridge(), FakeSystem()
        d = make_env(td, br, fs)
        d.send_feishu = lambda text: (True, "")
        state = d.load_state()
        d.save_state(state)
        inc = d._escalate(
            state, "manual_apk_upgrade", "niji-android-app", "需要人工安装 APK",
            "原因: 测试；" + json.dumps(sr.describe_apk_upgrade(root), ensure_ascii=False),
            [d._action_desc("manual_apk_upgrade")], {"kind": "manual"}, d.clock())
        d.save_state(state)
        msg = d._incident_message(inc)
        check("APK incident carries version/file/link",
              "1.0.0-beta.18" in msg and "18" in msg and "app-debug.apk" in msg
              and ("releases" in msg or "http" in msg or "未配置" in msg), msg)
        # 用 probe_apk_notification 在真实版本文件上也能生成 detail 字段
        inc_apk = d.probe_apk_notification("test bug")
        check("apk-incident detail includes manual install info",
              inc_apk is not None and "versionName=" in inc_apk["detail"]
              and "app-debug.apk" in inc_apk["detail"])
        ok, msg2 = d.approve(inc["id"])
        check("approve manual_apk_upgrade returns manual instructions", ok and "手动" in msg2, msg2)
        br.close()

    # 7) 僵尸进程：bridge 子进程 → 自动重启；其他 → incident；瞬时僵尸不误报
    with tempfile.TemporaryDirectory() as td:
        br, fs = FakeBridge(), FakeSystem()
        fs.zombies = ["Z 4242 9999 claude\n"]
        d = make_env(td, br, fs)
        d.tick()
        check("transient zombie (1 tick) no action", not d.recorded_actions)
        d.tick()
        check("bridge zombie persists → restart_bridge",
              any(a == "restart_bridge" for a, _ in d.recorded_actions))
        br.close()
    with tempfile.TemporaryDirectory() as td:
        br, fs = FakeBridge(), FakeSystem()
        fs.zombies = ["Z 1 8888 weird\n"]
        d = make_env(td, br, fs)
        d.tick(); d.tick()
        incs = d._load_incidents()
        check("non-bridge zombie persists → incident needs_human",
              len(incs) == 1 and incs[0][1]["fingerprint"] == "zombie_processes"
              and incs[0][1]["needs_human"] is True, str(incs))
        br.close()

    # 8) 每小时动作上限
    with tempfile.TemporaryDirectory() as td:
        br, fs = FakeBridge(), FakeSystem()
        fs.tailscale_online = False
        fs.adb_state = "device"
        fs.adb_reverse_ok = False
        d = make_env(td, br, fs, hourly_cap=1)
        adb_path = d.cfg.adb_bin
        adb_path.parent.mkdir(parents=True, exist_ok=True)
        adb_path.write_text("#!/bin/sh\nexit 0\n")
        adb_path.chmod(0o755)
        d.tick()
        first_count = len(d.recorded_actions)
        check("hourly cap: only 1 action executed", first_count == 1, str(d.recorded_actions))
        audit = d.cfg.audit_log.read_text(encoding="utf-8")
        check("hourly cap audit recorded", "hourly cap reached" in audit)
        br.close()

    # 9) dry-run 不执行也不改状态
    with tempfile.TemporaryDirectory() as td:
        br, fs = FakeBridge(), FakeSystem()
        fs.tailscale_online = False
        d = make_env(td, br, fs)
        d.dry_run = True
        d.tick()
        check("dry-run no actions executed", not d.recorded_actions)
        check("dry-run no state written", not d.cfg.state_path.exists())
        br.close()

    # 10) 飞书回复解析路由
    handled, ok, reply = sr.handle_human_reply("今天开心吗")
    check("normal chat not intercepted as repair command", not handled)
    handled, ok, reply = sr.handle_human_reply("同意 inc-does-not-exist")
    check("repair reply intercepted and reports missing incident",
          handled and not ok and "不存在" in reply, reply)

    # 11) 默认 runner 遇非 UTF-8 输出（wsl.exe UTF-16 告警）不抛解码异常
    rc, out, err = sr._default_runner(
        [sys.executable, "-c",
         "import sys; sys.stderr.buffer.write(b'w\\x00s\\x00l\\x00\\xff'); "
         "sys.stdout.buffer.write(b'ok\\x00')"],
        timeout=10)
    check("default runner tolerates non-UTF8 output",
          rc == 0 and "ok" in out, f"rc={rc} out={out!r} err={err!r}")

    # 12) bridge 拉起时必须用实测代理覆盖继承的过期代理（2026-12-27 ECONNREFUSED 回归）
    with tempfile.TemporaryDirectory() as td:
        br, fs = FakeBridge(), FakeSystem()
        d = make_env(td, br, fs)
        captured = {}
        old_pick, old_popen, old_sleep = sr._pick_proxy, sr.subprocess.Popen, sr.time.sleep

        class FakeProc:
            pid = 4321

        def fake_popen(cmd, **kw):
            captured["env"] = dict(kw.get("env") or {})
            captured["cmd"] = list(cmd)
            return FakeProc()

        try:
            sr._pick_proxy = lambda root, timeout=20.0: "http://127.0.0.1:7897"
            sr.subprocess.Popen = fake_popen
            sr.time.sleep = lambda s: None
            import os as _os
            _os.environ["http_proxy"] = "http://192.168.1.1:7890"
            _os.environ["HTTP_PROXY"] = "http://192.168.1.1:7890"
            res = d._spawn_bridge()
            env = captured.get("env", {})
            check("spawn_bridge overrides stale inherited proxy",
                  res.get("ok") and env.get("http_proxy") == "http://127.0.0.1:7897"
                  and env.get("HTTP_PROXY") == "http://127.0.0.1:7897"
                  and env.get("https_proxy") == "http://127.0.0.1:7897",
                  str({k: env.get(k) for k in sr.PROXY_ENV_KEYS}))
            # 无可用代理 → 清掉失效变量
            sr._pick_proxy = lambda root, timeout=20.0: ""
            captured.clear()
            d._spawn_bridge()
            env = captured.get("env", {})
            check("spawn_bridge clears proxy when none alive",
                  not any(k in env for k in sr.PROXY_ENV_KEYS),
                  str({k: env.get(k) for k in sr.PROXY_ENV_KEYS}))
        finally:
            sr._pick_proxy, sr.subprocess.Popen, sr.time.sleep = old_pick, old_popen, old_sleep
            os.environ.pop("http_proxy", None)
            os.environ.pop("HTTP_PROXY", None)
        br.close()

    print(f"system_repair selftest: {'PASS' if FAILS == 0 else f'{FAILS} FAIL'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
