"""phone-use 共用工具（仅标准库；技能零平台依赖）。

adb 解析顺序：ADB_BIN 环境变量 > PATH > 本技能 vendor/adb。
图证纪律：截图按内容哈希收进 evidence/figs/（一等公民），动作留 trace 喂 self-evolve。
"""
from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import sys
from datetime import datetime
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
IMG_NOTE = "截图与操作记录是证据（图证一等公民），失败也等权入档"


def adb_bin() -> str:
    """定位 adb；找不到给出安装指引。"""
    env = os.environ.get("ADB_BIN")
    if env and Path(env).exists():
        return env
    from shutil import which
    p = which("adb")
    if p:
        return p
    local = SKILL_DIR / "vendor" / "adb"
    if local.exists():
        return str(local)
    sys.exit("[error] 未找到 adb：安装 platform-tools 后设 ADB_BIN=<adb路径> 或加入 PATH\n"
             "       下载：https://dl.google.com/android/repository/platform-tools-latest-linux.zip")


def run_adb(args: list[str], serial: str | None = None, timeout: float = 15,
            binary_out: bytes | None = None) -> tuple[int, str]:
    """执行 adb 命令；binary_out=调用方读原始 bytes 的回调（截图用）。返回 (exit, text)。"""
    cmd = [adb_bin()] + ([ "-s", serial] if serial else []) + args
    env = dict(os.environ)
    env["ADB_TRACE"] = ""  # 静音
    r = subprocess.run(cmd, capture_output=True, timeout=timeout, env=env)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    return r.returncode, text


def adb_bytes(args: list[str], serial: str | None = None, timeout: float = 15) -> bytes:
    """执行 adb 并返回原始 stdout bytes（screencap 用）。"""
    cmd = [adb_bin()] + (["-s", serial] if serial else []) + args
    r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stdout + r.stderr).decode("utf-8", "replace")[:200])
    return r.stdout


def serial_of() -> str | None:
    """ANDROID_SERIAL 或唯一在线设备；多台且未指定时报错。"""
    if s := os.environ.get("ANDROID_SERIAL"):
        return s
    rc, out = run_adb(["devices"])
    serials = [l.split("\t")[0] for l in out.splitlines()
               if "\tdevice" in l and "List of devices" not in l]
    if not serials:
        return None
    if len(serials) > 1:
        sys.exit(f"[error] 多台设备（{', '.join(serials)}）：export ANDROID_SERIAL=<serial> 指定")
    return serials[0]


# ---------- 时间 / trace / 图证 ----------

def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def today() -> str:
    return f"{datetime.now():%Y-%m-%d}"


def _dir(env: str, default: Path) -> Path:
    v = os.environ.get(env)
    return Path(v).expanduser() if v else default


def trace(action: str, outcome: str, summary: str, artifacts: list[str] | None = None,
          live: bool = True) -> None:
    if not live:
        return
    try:
        rec = {"ts": now_iso(), "skill": "phone-use", "action": action,
               "harness": "workbench", "run_id": f"{today()}-{action}",
               "outcome": outcome, "tokens": 0, "summary": summary, "artifacts": artifacts or []}
        tdir = _dir("WB_TRACE_DIR", SKILL_DIR / "evidence" / "traces")
        tdir.mkdir(parents=True, exist_ok=True)
        with (tdir / f"{today()}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def save_fig(png: bytes, name_hint: str = "shot") -> str:
    """截图按内容哈希落盘 evidence/figs/，返回相对路径（图证一等公民）。

    WB_FIG_DIR 可覆盖目录（考卷/沙盒用，防污染真实图证库）。
    """
    h = hashlib.sha256(png).hexdigest()[:12]
    fname = f"{today().replace('-', '')}-{name_hint}-{h}.png"
    dest = _dir("WB_FIG_DIR", SKILL_DIR / "evidence" / "figs") / fname
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(png)
    return f"figs/{fname}"


def q(s: str) -> str:
    """shell 单引号包裹。"""
    return "'" + s.replace("'", "'\\''") + "'"
