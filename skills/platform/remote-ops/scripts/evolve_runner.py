#!/usr/bin/env python3
"""后台执行 auto-evolve-tick.sh，并把结果写入飞书 outbox（由 feishu_channel 发送回执）。

由 repo_ops.confirm_pending() 以 detached 进程启动；不直接接受外部请求。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import repo_ops


def _git(*args: str) -> str:
    try:
        return repo_ops._git(*args)
    except Exception:
        return ""


def _log_tail(chars: int = 2200) -> str:
    try:
        text = repo_ops.AUTO_EVOLVE_LOG.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[-chars:].strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chat-id", default="")
    ap.add_argument("--token", default="")
    ap.add_argument("--card-message-id", default="")
    args = ap.parse_args()

    tick = repo_ops.REPO / "scripts/auto-evolve-tick.sh"
    before = _git("rev-parse", "HEAD").strip()
    rc = -1
    runner_err = ""
    try:
        proc = subprocess.run(
            ["bash", str(tick)],
            cwd=str(repo_ops.REPO),
            capture_output=True,
            text=True,
            timeout=2700,
        )
        rc = proc.returncode
        runner_err = (proc.stderr or "")[-500:]
    except subprocess.TimeoutExpired:
        runner_err = "auto-evolve tick 超时（>45 分钟）"
    except Exception as e:  # noqa: BLE001
        runner_err = f"启动 auto-evolve tick 失败: {e}"

    after = _git("rev-parse", "HEAD").strip()
    commits = ""
    if before and after and before != after:
        commits = _git("log", "--oneline", f"{before}..{after}").strip()
    tail = _log_tail()
    ran = "tick done rc=" in tail
    leftover = False
    if repo_ops.REQUEST_FILE.exists():
        leftover = True
        try:
            repo_ops.REQUEST_FILE.unlink()
        except OSError:
            pass

    lines = ["🛠 远程自进化/代码修改任务结束"]
    if args.token:
        lines.append(f"token: {args.token}")
    lines.append(f"执行状态: {'已执行' if ran else '未进入执行'} (rc={rc})")
    if commits:
        lines.append("新提交:\n" + commits[:900])
    else:
        lines.append("新提交: 无")
    if leftover:
        lines.append("请求文件残留已清理（可能是 fetch/门禁/脏树提前跳过）")
    if runner_err.strip():
        lines.append("stderr: " + runner_err.strip()[:400])
    if tail:
        lines.append("日志尾部:\n" + tail[-1400:])
    msg = "\n".join(lines)[:2800]
    consumed = repo_ops._consumed_lookup(args.token) or {}
    card_mid = args.card_message_id or str(consumed.get("card_message_id") or "")
    ok = rc == 0 and ran
    status = "成功" if ok else "失败"
    template = "green" if ok else "red"
    result_card = repo_ops.build_result_card(
        str(consumed.get("action") or "evolve_request"),
        str(consumed.get("task") or ""),
        args.token,
        status,
        msg[:1100],
        template,
    )
    if card_mid:
        repo_ops.append_outbox(
            args.chat_id,
            msg,
            card=result_card,
            token=args.token,
            update_message_id=card_mid,
            send_text=True,
        )
    else:
        repo_ops.append_outbox(args.chat_id, msg)
    repo_ops._audit(
        "evolve_runner_done",
        chat_id=args.chat_id,
        token=args.token,
        rc=rc,
        before=before[:12],
        after=after[:12],
        ran=ran,
        new_commit=bool(commits),
    )
    print(msg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
