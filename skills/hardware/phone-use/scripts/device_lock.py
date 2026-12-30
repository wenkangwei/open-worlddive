#!/usr/bin/env python3
"""手机设备全局锁：同一时间只允许一个调用方操作手机（ADB / PocketMCP / UI 原语）。

为什么：手机只有一块屏。hardware（真机探测）、life（App 读群）、content（B站投稿/评论区）、
通知队列 daemon、伴侣对话如果同时驱动 ADB 或 PocketMCP，会互相切屏/点错/打断输入。
本模块用独占 flock 做跨进程互斥，所有控制入口（ui.py / pocketmcp.py / pocketmcp_mcp.py /
notify_queue / bili_draft.py / bili_publish.py）调用前后都过这把锁。

用法（Python）：
    from device_lock import lock, DeviceBusy
    with lock(owner="hardware-audit", timeout=15):
        ...

用法（CLI）：
    python3 device_lock.py status
    python3 device_lock.py run --owner my-task --timeout 30 -- python3 ui.py dump
    python3 device_lock.py selftest

环境变量：
    PHONE_LOCK_DIR       覆盖锁文件目录（测试用；默认 <data_dir>/runtime）
    PHONE_LOCK_OWNER     调用方标识（默认按入口自动命名）
    PHONE_LOCK_TIMEOUT   等待秒数（默认 15；0 = 不等直接报占用）

锁文件只记录当前持有者（owner/pid/since/argv），进程异常退出时 flock 由内核释放，不会死锁。
嵌套调用（持有者启动的子进程）通过继承环境变量 PHONE_LOCK_HELD 自动放行。
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


class DeviceBusy(RuntimeError):
    """手机当前被另一个调用方占用。"""

    def __init__(self, holder: dict | None = None):
        self.holder = holder or {}
        who = self.holder.get("owner") or "unknown"
        since = self.holder.get("since") or "?"
        extra = f"，argv={self.holder.get('argv')}" if self.holder.get("argv") else ""
        super().__init__(f"手机被占用：{who}（自 {since}{extra}）；请稍后重试")


def repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def lock_path() -> Path:
    env = os.environ.get("PHONE_LOCK_DIR")
    if env:
        d = Path(env).expanduser()
        d.mkdir(parents=True, exist_ok=True)
        return d / "phone-device.lock"
    root = repo_root()
    base = root / ".agent" / "data"
    try:
        cfg = json.loads((root / ".agent" / "config.json").read_text(encoding="utf-8"))
        if cfg.get("data_dir"):
            p = Path(cfg["data_dir"])
            base = p if p.is_absolute() else root / p
    except (OSError, ValueError):
        pass
    d = base / "runtime"
    d.mkdir(parents=True, exist_ok=True)
    return d / "phone-device.lock"


def _read_holder(fh) -> dict:
    try:
        fh.seek(0)
        raw = fh.read().strip()
        return json.loads(raw) if raw else {}
    except (OSError, ValueError):
        return {}


def status() -> dict:
    p = lock_path()
    if not p.exists():
        return {"locked": False, "lock_path": str(p)}
    with open(p, "a+", encoding="utf-8") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"locked": True, "holder": _read_holder(fh), "lock_path": str(p)}
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return {"locked": False, "lock_path": str(p)}


def _resolve_owner(owner: str | None, default: str = "") -> str:
    return (owner or os.environ.get("PHONE_LOCK_OWNER")
            or os.environ.get("PHONE_LOCK_HELD_OWNER") or default
            or f"pid:{os.getpid()}")


def _timeout(timeout: float | None) -> float:
    if timeout is not None:
        return float(timeout)
    try:
        return float(os.environ.get("PHONE_LOCK_TIMEOUT", "15"))
    except ValueError:
        return 15.0


@contextmanager
def lock(owner: str | None = None, timeout: float | None = None, poll: float = 0.2):
    """独占手机锁；超时抛 DeviceBusy（带当前持有者信息）。"""
    p = lock_path()
    token = str(p.resolve())
    if os.environ.get("PHONE_LOCK_HELD") == token:
        yield _resolve_owner(owner, "nested")
        return
    owner_s = _resolve_owner(owner)
    wait = max(0.0, _timeout(timeout))
    deadline = time.monotonic() + wait
    fh = open(p, "a+", encoding="utf-8")
    acquired = False
    old_held = os.environ.get("PHONE_LOCK_HELD")
    old_owner = os.environ.get("PHONE_LOCK_HELD_OWNER")
    try:
        while True:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except (BlockingIOError, OSError):
                if time.monotonic() >= deadline:
                    raise DeviceBusy(_read_holder(fh))
                time.sleep(poll)
        info = {
            "owner": owner_s,
            "pid": os.getpid(),
            "since": time.strftime("%Y-%m-%d %H:%M:%S"),
            "argv": " ".join(sys.argv[1:])[:160],
        }
        fh.seek(0)
        fh.truncate()
        fh.write(json.dumps(info, ensure_ascii=False))
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass
        os.environ["PHONE_LOCK_HELD"] = token
        os.environ["PHONE_LOCK_HELD_OWNER"] = owner_s
        try:
            yield owner_s
        finally:
            if old_held is None:
                os.environ.pop("PHONE_LOCK_HELD", None)
            else:
                os.environ["PHONE_LOCK_HELD"] = old_held
            if old_owner is None:
                os.environ.pop("PHONE_LOCK_HELD_OWNER", None)
            else:
                os.environ["PHONE_LOCK_HELD_OWNER"] = old_owner
            try:
                fh.seek(0)
                fh.truncate()
                fh.flush()
            except OSError:
                pass
    finally:
        if acquired:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def selftest() -> int:
    """独立临时目录自测：占用互斥 / 超时报占用 / 子进程嵌套放行 / 释放后可获取。"""
    tmp = tempfile.mkdtemp(prefix="phone_lock_test_")
    base_env = {k: v for k, v in os.environ.items()
                if k not in ("PHONE_LOCK_HELD", "PHONE_LOCK_HELD_OWNER", "PHONE_LOCK_OWNER")}
    base_env["PHONE_LOCK_DIR"] = tmp
    old = os.environ.get("PHONE_LOCK_DIR")
    os.environ["PHONE_LOCK_DIR"] = tmp
    ok = True
    try:
        with lock(owner="holder", timeout=0):
            st = status()
            if not (st["locked"] and st["holder"].get("owner") == "holder"):
                print("FAIL status", st)
                ok = False
            # 另一个独立进程（不继承占位标记）必须拿不到锁
            other = subprocess.run(
                [sys.executable, __file__, "run", "--owner", "other", "--timeout", "0", "--",
                 sys.executable, "-c", "print('should-not-run')"],
                capture_output=True, text=True, env=base_env)
            if other.returncode != 3 or "holder" not in other.stderr:
                print("FAIL busy other", other.returncode, other.stdout, other.stderr)
                ok = False
            # 持有者派生的子进程继承 PHONE_LOCK_HELD → 允许嵌套
            child = subprocess.run(
                [sys.executable, __file__, "run", "--owner", "child", "--timeout", "0", "--",
                 sys.executable, "-c", "print('child-ok')"],
                capture_output=True, text=True, env={**os.environ})
            if child.returncode != 0 or "child-ok" not in child.stdout:
                print("FAIL nested child", child.returncode, child.stdout, child.stderr)
                ok = False
        st = status()
        if st["locked"]:
            print("FAIL released still locked", st)
            ok = False
        with lock(owner="after", timeout=0):
            pass
    except Exception as exc:  # noqa: BLE001
        print("FAIL exception", type(exc).__name__, exc)
        ok = False
    finally:
        if old is None:
            os.environ.pop("PHONE_LOCK_DIR", None)
        else:
            os.environ["PHONE_LOCK_DIR"] = old
    print("device_lock selftest:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="手机设备全局锁（ADB/PocketMCP 互斥）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("selftest")
    p = sub.add_parser("run")
    p.add_argument("--owner", default="")
    p.add_argument("--timeout", type=float, default=None)
    p.add_argument("argv", nargs=argparse.REMAINDER)
    args = ap.parse_args(argv)
    if args.cmd == "status":
        print(json.dumps(status(), ensure_ascii=False))
        return 0
    if args.cmd == "selftest":
        return selftest()
    cmd = list(args.argv)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        ap.error("run 需要命令，例如：device_lock.py run --owner x -- python3 ui.py dump")
    try:
        with lock(owner=args.owner or None, timeout=args.timeout):
            return subprocess.run(cmd).returncode
    except DeviceBusy as exc:
        print(f"[device_lock] {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
