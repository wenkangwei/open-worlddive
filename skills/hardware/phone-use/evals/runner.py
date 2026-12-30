#!/usr/bin/env python3
"""phone-use 冻结考卷 runner。

契约：runner CASE.json SKILL_DIR → stdout 末行 JSON {"passed":bool,"score":0|1,"detail":str}。

考卷内容（mock adb，不碰真机；冻结后不得改动）：
  P-001 device status：devices -l 解析（device/unauthorized 两种状态与提示）
  P-002 ui dump：uiautomator XML → 可交互元素中心坐标（clickable 过滤）
  P-003 交互命令构造：tap/key 的 adb argv 精确匹配
  P-004 screenshot：PNG 落图证库（内容哈希命名）+ trace 留档
  P-005 check：无设备时退出码 3

环境隔离：ADB_BIN 指向 mock；WB_TRACE_DIR/WB_FIG_DIR 指向临时目录（不污染真实 evidence）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS: Path | None = None
SERIAL = "192.168.1.22:5555"

DEVICES_OUT = (
    "List of devices attached\n"
    f"{SERIAL}\tdevice product:oriole model:Pixel_8a device:oriole transport_id:1\n"
    "ABC123\tunauthorized transport_id:2\n"
)

DUMP_XML = (
    '<?xml version="1.0" encoding="UTF-8"?><hierarchy rotation="0">'
    '<node bounds="[0,0][1080,2340]" class="android.widget.FrameLayout" clickable="false" '
    'resource-id="" text="" content-desc="">'
    '<node bounds="[100,200][300,280]" class="android.widget.Button" clickable="true" '
    'resource-id="com.example:id/btn_ok" text="确定" content-desc="" />'
    '<node bounds="[0,300][1080,360]" class="android.widget.TextView" clickable="false" '
    'resource-id="" text="标题文字" content-desc="" />'
    '<node bounds="[900,2200][1040,2340]" class="android.widget.ImageButton" clickable="true" '
    'resource-id="" text="" content-desc="更多选项" />'
    "</node></hierarchy>"
)


def sh(script: str, *args: str, env_extra: dict | None = None) -> tuple[int, str]:
    env = dict(os.environ)
    env.update(env_extra or {})
    r = subprocess.run([sys.executable, str(SCRIPTS / script), *args],
                       capture_output=True, text=True, timeout=60, env=env)
    return r.returncode, r.stdout + r.stderr


def mock_env(td: Path, state: dict) -> dict:
    (td / "state.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    return {
        "ADB_BIN": str(SCRIPTS.parent / "evals" / "fake_adb.py"),
        "FAKE_STATE": str(td / "state.json"),
        "FAKE_LOG": str(td / "calls.log"),
        "ANDROID_SERIAL": SERIAL,
        "WB_TRACE_DIR": str(td / "traces"),
        "WB_FIG_DIR": str(td / "figs"),
        "WB_PHONE_EXAM": "1",
    }


def calls(td: Path) -> list[list[str]]:
    p = td / "calls.log"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def case_p001(td: Path):
    env = mock_env(td, {"devices": DEVICES_OUT})
    rc, out = sh("device.py", "status", env_extra=env)
    ok = [rc == 0]
    ok.append("192.168.1.22:5555" in out and "device" in out and "Pixel_8a" in out)
    ok.append("ABC123" in out and "unauthorized" in out and "允许 USB 调试" in out)
    tr = (td / "traces").glob("*.jsonl")
    lines = [l for f in tr for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
    ok.append(lines and json.loads(lines[-1])["outcome"] == "done" and "2 台" in json.loads(lines[-1])["summary"])
    return all(ok), f"device status 解析 {sum(ok)}/4"


def case_p002(td: Path):
    env = mock_env(td, {"devices": DEVICES_OUT, "dump_out": DUMP_XML})
    rc, out = sh("ui.py", "dump", env_extra=env)
    items = json.loads(out)
    by_text = {i.get("text"): i for i in items}
    ok = [rc == 0]
    ok.append(len(items) == 3)  # 纯装饰节点被过滤；带 text 的不可点节点保留（读屏）
    ok.append(by_text.get("确定", {}).get("center") == [200, 240])
    ok.append(by_text.get("标题文字", {}).get("center") == [540, 330]
              and by_text.get("标题文字", {}).get("clickable") is False)
    more = next((i for i in items if i.get("desc") == "更多选项"), {})
    ok.append(more.get("center") == [970, 2270] and more.get("clickable") is True)
    ok.append(any("uiautomator" in " ".join(c) for c in calls(td)))
    return all(ok), f"ui dump 解析 {sum(ok)}/6"


def case_p003(td: Path):
    env = mock_env(td, {"devices": DEVICES_OUT, "dump_out": DUMP_XML})
    rc1, _ = sh("ui.py", "tap", "540", "1200", env_extra=env)
    rc2, _ = sh("ui.py", "key", "back", env_extra=env)
    rc3, _ = sh("ui.py", "type", "hello world", env_extra=env)
    cmds = [" ".join(c[c.index("shell") + 1:]) for c in calls(td) if "shell" in c]
    ok = [rc1 == 0 and rc2 == 0 and rc3 == 0]
    ok.append("input tap 540 1200" in cmds)
    ok.append("input keyevent 4" in cmds)
    ok.append("input text hello%sworld" in cmds)  # 空格转义 %s
    return all(ok), f"交互命令构造 {sum(ok)}/4"


def case_p004(td: Path):
    env = mock_env(td, {"devices": DEVICES_OUT})
    rc, out = sh("ui.py", "screenshot", env_extra=env)
    figs = list((td / "figs").glob("*.png"))
    ok = [rc == 0]
    ok.append(bool(figs) and figs[0].read_bytes().startswith(b"\x89PNG"))
    ok.append(figs[0].name.split("-")[0].isdigit())  # 日期前缀的内容哈希命名
    lines = [l for f in (td / "traces").glob("*.jsonl")
             for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
    rec = json.loads(lines[-1]) if lines else {}
    ok.append(rec.get("action") == "screenshot" and rec.get("outcome") == "done"
              and rec.get("artifacts") and rec["artifacts"][0].startswith("figs/"))
    return all(ok), f"screenshot 图证+trace {sum(ok)}/4"


def case_p005(td: Path):
    env = mock_env(td, {"devices": "List of devices attached\n\n"})
    rc, out = sh("check.py", env_extra=env)
    return rc == 3 and "无在线设备" in out, f"check 无设备 exit={rc}"


HANDLERS = {"P-001": case_p001, "P-002": case_p002, "P-003": case_p003,
            "P-004": case_p004, "P-005": case_p005}


def main() -> int:
    global SCRIPTS
    if len(sys.argv) != 3:
        print(json.dumps({"passed": False, "detail": "用法：runner CASE.json SKILL_DIR"}, ensure_ascii=False))
        return 1
    case = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    SCRIPTS = Path(sys.argv[2]).resolve() / "scripts"
    handler = HANDLERS.get(case.get("id"))
    if handler is None:
        verdict = (False, f"未知考题 {case.get('id')}")
    else:
        with tempfile.TemporaryDirectory(prefix="wb-phone-exam-") as t:
            try:
                verdict = handler(Path(t))
            except Exception as e:  # noqa: BLE001
                verdict = (False, f"runner 异常：{e!r}")
    print(json.dumps({"passed": bool(verdict[0]), "score": 1.0 if verdict[0] else 0.0,
                      "detail": verdict[1]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
