"""本地预览登记表：把电脑上的视频/页面预览安全地暴露到手机 WebView。

登记文件：<data_dir>/runtime/previews.json
    {"previews": [{
        "slug": "gh-1485695793-explainer-video",
        "title": "gh-1485695793 · explainer-video 成片预览",
        "port": 45221,                      # 本机 127.0.0.1 上的预览服务端口
        "path": "index.html?preview=1&...", # 相对路径（可带 query）
        "line_id": "content", "workflow_id": "content-blogger-loop", "step_id": "n4_produce",
        "note": "手机点开即播；确认后导出成片", "updated_at": "2026-12-27T12:40:00+08:00"
    }]}

- 业务线快照读这张表，把预览链接挂到对应工作流/步骤/审批待审区；
- update_server (手机 :18795→:8795) 与 world (:8787) 用 /preview/<slug>/<path> 反代到
  127.0.0.1:<port>，手机不用连 VPN / Tailscale 也能在同源 WebView 里点开预览。
- 只用标准库；CLI:
    python3 -m world.previews register --slug ... --port 45221 --path 'index.html?preview=1' \
        --title '...' --line-id content --workflow-id content-blogger-loop --step-id n4_produce
    python3 -m world.previews list
    python3 -m world.previews unregister --slug ...
"""
from __future__ import annotations

import argparse
import json
import re
import socket
import sys
from datetime import datetime
from pathlib import Path

SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_ROOT = Path(__file__).resolve().parents[1]


def previews_path(data_root: Path) -> Path:
    return Path(data_root) / "runtime" / "previews.json"


def _safe_port(value) -> int | None:
    try:
        port = int(value)
    except (TypeError, ValueError):
        return None
    return port if 1024 <= port <= 65535 else None


def _clean_path(value) -> str | None:
    s = str(value or "").strip()
    if not s:
        return "index.html"
    if s.startswith(("http://", "https://", "//")):
        return None
    s = s.lstrip("/")
    path_part = s.partition("?")[0]
    if not path_part or ".." in Path(path_part).parts:
        return None
    return s


def preview_href(rec: dict) -> str:
    path = str(rec.get("path") or "index.html").lstrip("/")
    return f"/preview/{rec.get('slug')}/{path}"


def _port_alive(port: int, timeout: float = 0.15) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _normalize(rec: dict, with_live: bool = False) -> dict | None:
    if not isinstance(rec, dict):
        return None
    slug = str(rec.get("slug") or "").strip()
    if not SLUG_RE.match(slug):
        return None
    port = _safe_port(rec.get("port"))
    path = _clean_path(rec.get("path"))
    if port is None or path is None:
        return None
    out = {
        "slug": slug,
        "title": str(rec.get("title") or slug)[:120],
        "note": (str(rec.get("note") or "").strip()[:240] or None),
        "port": port,
        "path": path,
        "line_id": (str(rec.get("line_id")).strip() if rec.get("line_id") else None),
        "workflow_id": (str(rec.get("workflow_id")).strip() if rec.get("workflow_id") else None),
        "step_id": (str(rec.get("step_id")).strip() if rec.get("step_id") else None),
        "updated_at": rec.get("updated_at"),
    }
    out["href"] = preview_href(out)
    if with_live:
        out["live"] = _port_alive(port)
    return out


def load_previews(data_root: Path, with_live: bool = True) -> list[dict]:
    p = previews_path(data_root)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = raw.get("previews") if isinstance(raw, dict) else raw
    out: list[dict] = []
    seen: set[str] = set()
    for item in items if isinstance(items, list) else []:
        rec = _normalize(item, with_live=with_live)
        if rec is None or rec["slug"] in seen:
            continue
        seen.add(rec["slug"])
        out.append(rec)
    return out


def find_preview(data_root: Path, slug: str, with_live: bool = False) -> dict | None:
    if not SLUG_RE.match(str(slug or "")):
        return None
    for rec in load_previews(data_root, with_live=with_live):
        if rec.get("slug") == slug:
            return rec
    return None


def resolve_target(data_root: Path, slug: str, subpath: str = "",
                   query: str = "") -> tuple[dict | None, str | None]:
    """解析 /preview/<slug>/<subpath>?<query> → (记录, 本机上游 URL)。"""
    rec = find_preview(data_root, slug)
    if rec is None:
        return None, None
    sub = str(subpath or "").lstrip("/")
    if ".." in Path(sub).parts:
        return None, None
    url = f"http://127.0.0.1:{rec['port']}/{sub}"
    if query:
        url += "?" + query
    return rec, url


def _write(data_root: Path, records: list[dict]) -> None:
    p = previews_path(data_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"previews": records}, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    tmp.replace(p)


def register(data_root: Path, rec: dict) -> dict:
    norm = _normalize(rec, with_live=False)
    if norm is None:
        raise ValueError("预览记录无效：需要合法 slug、1024-65535 端口与相对路径")
    norm["updated_at"] = norm.get("updated_at") or datetime.now().astimezone().isoformat(timespec="seconds")
    p = previews_path(data_root)
    raw: list[dict] = []
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
        src = old.get("previews") if isinstance(old, dict) else old
        if isinstance(src, list):
            raw = [x for x in src if isinstance(x, dict) and str(x.get("slug")) != norm["slug"]]
    except (OSError, ValueError):
        pass
    raw.append({k: v for k, v in norm.items() if k not in ("href", "live")})
    _write(data_root, raw)
    return norm


def unregister(data_root: Path, slug: str) -> bool:
    p = previews_path(data_root)
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    src = old.get("previews") if isinstance(old, dict) else old
    if not isinstance(src, list):
        return False
    kept = [x for x in src if isinstance(x, dict) and str(x.get("slug")) != slug]
    if len(kept) == len(src):
        return False
    _write(data_root, kept)
    return True


def _default_data_root() -> Path:
    sys.path.insert(0, str(_ROOT))
    from world.paths import data_dir  # noqa: PLC0415
    return data_dir(_ROOT)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="业务线本地预览登记表（手机 /preview/<slug>/ 反代）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    reg = sub.add_parser("register")
    reg.add_argument("--slug", required=True)
    reg.add_argument("--port", type=int, required=True)
    reg.add_argument("--path", default="index.html")
    reg.add_argument("--title", default="")
    reg.add_argument("--note", default="")
    reg.add_argument("--line-id", dest="line_id", default="")
    reg.add_argument("--workflow-id", dest="workflow_id", default="")
    reg.add_argument("--step-id", dest="step_id", default="")
    unr = sub.add_parser("unregister")
    unr.add_argument("--slug", required=True)
    sub.add_parser("list")
    args = ap.parse_args(argv)
    data_root = _default_data_root()
    if args.cmd == "register":
        rec = register(data_root, {
            "slug": args.slug, "port": args.port, "path": args.path,
            "title": args.title or args.slug, "note": args.note,
            "line_id": args.line_id or None, "workflow_id": args.workflow_id or None,
            "step_id": args.step_id or None,
        })
        print(json.dumps({**rec, "live": _port_alive(rec["port"])}, ensure_ascii=False))
    elif args.cmd == "unregister":
        print(json.dumps({"ok": unregister(data_root, args.slug)}))
    else:
        print(json.dumps(load_previews(data_root), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
