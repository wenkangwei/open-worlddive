#!/usr/bin/env python3
"""Niji bridge 健康/卡死会话检查（供 scripts/niji-bridge-watchdog.sh 调用）。

退出码：
  0  正常（或本轮已发送 cancel 等待恢复）
  12 bridge HTTP 健康检查连续失败 → 调用方重启 bridge
  13 卡死会话 cancel 后下一轮仍未恢复 → 调用方重启 bridge
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_STATE = REPO / ".agent" / "data" / "runtime" / "bridge_watchdog_state.json"
HEALTH_FAIL_LIMIT = 2


def _opener():
    # http_proxy 会劫持 localhost（已知坑），显式绕过
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get_json(url: str, token: str, timeout: float) -> dict:
    req = urllib.request.Request(url)
    if token:
        req.add_header("X-Niji-Token", token)
    with _opener().open(req, timeout=timeout) as resp:
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status}")
        return json.loads(resp.read().decode("utf-8"))


def _post_json(url: str, token: str, payload: dict, timeout: float) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    if token:
        req.add_header("X-Niji-Token", token)
    with _opener().open(req, timeout=timeout) as resp:
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status}")
        return json.loads(resp.read().decode("utf-8"))


def _load_state(path: Path) -> dict:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _save_state(path: Path, state: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.environ.get("NIJI_BRIDGE_URL", "http://127.0.0.1:8791"))
    ap.add_argument("--token", default=os.environ.get("NIJI_BRIDGE_TOKEN", ""))
    ap.add_argument("--state", default=os.environ.get("NIJI_WATCHDOG_STATE", str(DEFAULT_STATE)))
    args = ap.parse_args()
    url = args.url.rstrip("/")
    state_path = Path(args.state)
    try:
        stuck_timeout = float(os.environ.get("NIJI_WATCHDOG_STUCK_TIMEOUT_S", "600"))
    except ValueError:
        stuck_timeout = 600.0
    state = _load_state(state_path)

    try:
        health = _get_json(f"{url}/v1/health", args.token, timeout=5)
        if not isinstance(health, dict) or not health.get("ok"):
            raise RuntimeError(f"health not ok: {str(health)[:120]}")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            # 鉴权失败不是 bridge 故障：不累计失败、不触发重启（检查 NIJI_BRIDGE_TOKEN）
            print(f"bridge health auth failed (HTTP {e.code}): check NIJI_BRIDGE_TOKEN")
            return 0
        fails = int(state.get("health_fails") or 0) + 1
        state["health_fails"] = fails
        _save_state(state_path, state)
        print(f"bridge health check failed ({fails}/{HEALTH_FAIL_LIMIT}): {e}")
        if fails >= HEALTH_FAIL_LIMIT:
            state["health_fails"] = 0
            _save_state(state_path, state)
            return 12
        return 0
    except Exception as e:  # noqa: BLE001
        fails = int(state.get("health_fails") or 0) + 1
        state["health_fails"] = fails
        _save_state(state_path, state)
        print(f"bridge health check failed ({fails}/{HEALTH_FAIL_LIMIT}): {e}")
        if fails >= HEALTH_FAIL_LIMIT:
            state["health_fails"] = 0
            _save_state(state_path, state)
            return 12
        return 0
    if state.get("health_fails"):
        state["health_fails"] = 0
        _save_state(state_path, state)

    try:
        busy = _get_json(f"{url}/v1/busy", args.token, timeout=5)
    except Exception as e:  # noqa: BLE001
        print(f"bridge busy check failed: {e}")
        _save_state(state_path, state)
        return 0

    stuck: list[tuple[str, float]] = []
    streams = busy.get("streams") if isinstance(busy, dict) else None
    if isinstance(streams, list):
        for rec in streams:
            if not isinstance(rec, dict):
                continue
            age = rec.get("last_event_age_s")
            if isinstance(age, (int, float)) and age >= stuck_timeout:
                stuck.append((str(rec.get("session_id") or "?"), float(age)))
    if isinstance(busy, dict) and isinstance(busy.get("stalled"), list):
        seen = {sid for sid, _ in stuck}
        threshold = busy.get("stalled_threshold_s", stuck_timeout)
        for sid in busy.get("stalled") or []:
            sid_s = str(sid)
            if sid_s not in seen:
                stuck.append((sid_s, float(threshold) if isinstance(threshold, (int, float)) else stuck_timeout))

    prev = state.get("stuck_cancels")
    prev = prev if isinstance(prev, dict) else {}
    if not stuck:
        if prev:
            state["stuck_cancels"] = {}
        _save_state(state_path, state)
        return 0

    repeated = [sid for sid, _ in stuck if sid in prev]
    if repeated:
        print("stuck session(s) still not recovering after cancel: "
              + ", ".join(repeated))
        state["stuck_cancels"] = {}
        _save_state(state_path, state)
        return 13

    detail = ", ".join(f"{sid} age={round(age, 1)}s" for sid, age in stuck)
    try:
        resp = _post_json(f"{url}/v1/cancel", args.token, {"all": True}, timeout=8)
        print(f"stuck session(s) detected ({detail}); cancel sent: {str(resp)[:160]}")
    except Exception as e:  # noqa: BLE001
        print(f"stuck session(s) detected ({detail}) but cancel failed: {e}")
    state["stuck_cancels"] = {sid: time.time() for sid, _ in stuck}
    _save_state(state_path, state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
