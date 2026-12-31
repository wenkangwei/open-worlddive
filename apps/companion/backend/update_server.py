#!/usr/bin/env python3
"""Niji Phone 常驻更新源（纯静态、无鉴权，供手机 App 内更新器使用）。

端点：
  GET /health        健康检查（watchdog / 自检）
  GET /update.json   manifest：versionCode/versionName/apkUrl/notes（按 build.gradle.kts 实时生成）
  GET /niji-phone.apk 最新 debug APK（流式返回，支持 HEAD 与 Range 请求）

设计要点：
  - 不携带/不校验 bridge token：URL 里不落任何凭据，手机只在本地保存该静态 URL；
    暴露面靠 Tailscale/LAN（与 bridge 相同的网络边界）。
  - apkUrl 使用请求的 Host（手机用 100.64.0.3:8795 访问时返回同源地址），也可用
    NIJI_UPDATE_PUBLIC_HOST 覆盖。
  - 由 scripts/niji-bridge-watchdog.sh 每 2 分钟幂等拉起（pgrep 探活）。

用法：
  python3 apps/companion/backend/update_server.py [--host 0.0.0.0] [--port 8795]
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import urllib.error
import urllib.request

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
from world.paths import data_dir as _data_dir  # noqa: E402
from world.previews import resolve_target as _resolve_preview  # noqa: E402

DATA_ROOT = _data_dir(REPO)
APK_REL = "apps/companion/pocketmcp/app/build/outputs/apk/debug/app-debug.apk"
GRADLE_REL = "apps/companion/pocketmcp/app/build.gradle.kts"
DEFAULT_NOTES = "OCR 引导 beta.73：每次操作都显示青色文字高亮框；点击时在落点显示鼠标指针+圆环标记（含 tap 工具）"
WORLD_BASE = os.environ.get("NIJI_WORLD_BASE", "http://127.0.0.1:8787").rstrip("/")
WEB_DIR = Path(os.environ.get("NIJI_WORLD_WEB") or (REPO / "web")).resolve()
SITE_DIR = Path(os.environ.get("NIJI_SITE_DIR") or (REPO / "site")).resolve()
STATIC_MIME = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".svg": "image/svg+xml", ".ico": "image/x-icon",
    ".woff": "font/woff", ".woff2": "font/woff2", ".mp3": "audio/mpeg", ".wav": "audio/wav",
    ".webp": "image/webp", ".mp4": "video/mp4", ".webm": "video/webm",
}
_STATIC_ROOTS = {"/", "/index.html", "/about.html", "/style.css", "/app.js"}
_STATIC_CACHE: dict = {}


def _apk_path() -> Path:
    return Path(os.environ.get("NIJI_UPDATE_APK") or (REPO / APK_REL))


def _gradle_path() -> Path:
    return Path(os.environ.get("NIJI_UPDATE_GRADLE") or (REPO / GRADLE_REL))


def read_version() -> tuple[int, str]:
    """从 build.gradle.kts 读取 versionCode/versionName（实时，不缓存）。"""
    try:
        g = _gradle_path().read_text(encoding="utf-8")
    except OSError:
        return 0, "unknown"
    m_code = re.search(r"versionCode\s*=\s*(\d+)", g)
    m_name = re.search(r'versionName\s*=\s*"([^"]+)"', g)
    code = int(m_code.group(1)) if m_code else 0
    name = m_name.group(1) if m_name else "unknown"
    return code, name


class UpdateHandler(BaseHTTPRequestHandler):
    server_version = "NijiUpdate/1.1"
    protocol_version = "HTTP/1.1"  # 长连接：手机经 tsnet 代理时每条新连接建立成本高，复用连接可消除轮询/加载延迟
    timeout = 120  # 回收空闲 keep-alive 连接

    # ---- helpers -----------------------------------------------------
    def _accepts_gzip(self) -> bool:
        return "gzip" in (self.headers.get("Accept-Encoding") or "").lower()

    def _gzip_if_ok(self, data: bytes, ctype: str) -> tuple[bytes, bool]:
        if len(data) >= 512 and any(ctype.startswith(t) for t in
                                    ("text/", "application/json", "application/javascript", "image/svg+xml")):
            if self._accepts_gzip():
                return gzip.compress(data, compresslevel=5), True
        return data, False

    def _json(self, code: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        data, zipped = self._gzip_if_ok(data, "application/json")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if zipped:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _base_url(self) -> str:
        override = os.environ.get("NIJI_UPDATE_PUBLIC_HOST", "").strip().rstrip("/")
        if override:
            return override if "://" in override else f"http://{override}"
        host = (self.headers.get("Host") or f"127.0.0.1:{self.server.server_port}").strip()
        return f"http://{host}"

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        sys.stdout.write("%s [update] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), fmt % args))
        sys.stdout.flush()

    def _serve_static(self, path: str) -> bool:
        """Serve the Open Worlddive web world (pixel map UI) and /site/ landing preview."""
        root_dir = WEB_DIR
        if path == "/site" or path == "/site/":
            rel = "index.html"
            root_dir = SITE_DIR
        elif path.startswith("/site/"):
            rel = path[len("/site/"):]
            root_dir = SITE_DIR
        else:
            rel = path.lstrip("/") or "index.html"
            if path in ("/world", "/world/"):
                rel = "index.html"
        if not rel or rel.endswith("/"):
            rel = rel + "index.html"
        target = (root_dir / rel).resolve()
        if not str(target).startswith(str(root_dir) + os.sep) or not target.is_file():
            return False
        st = target.stat()
        etag = f'W/"{st.st_mtime_ns:x}-{st.st_size:x}"'
        is_asset = path.startswith("/assets/")
        cache = "public, max-age=86400" if is_asset else "no-cache"
        if etag in (self.headers.get("If-None-Match") or ""):
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache)
            self.end_headers()
            return True
        ctype = STATIC_MIME.get(target.suffix.lower(), "application/octet-stream")
        cache_key = (str(target), st.st_mtime_ns, st.st_size, self._accepts_gzip())
        hit = _STATIC_CACHE.get(cache_key)
        if hit is None:
            raw = target.read_bytes()
            body, zipped = self._gzip_if_ok(raw, ctype)
            hit = (body, zipped)
            if len(_STATIC_CACHE) > 128:
                _STATIC_CACHE.clear()
            _STATIC_CACHE[cache_key] = hit
        body, zipped = hit
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        if zipped:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        return True

    def _proxy_world_stream(self, url: str) -> None:
        """SSE 流式转发：逐事件 flush，不能等整包读完（服务端 10s 一次心跳，长连接常驻）。"""
        headers = {"Accept": "text/event-stream"}
        last_id = self.headers.get("Last-Event-ID")
        if last_id:
            headers["Last-Event-ID"] = last_id
        req = urllib.request.Request(url, headers=headers, method="GET")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            resp = opener.open(req, timeout=30)
        except Exception as exc:  # noqa: BLE001
            self._json(502, {"ok": False, "error": f"world stream unreachable: {str(exc)[:120]}"})
            return
        try:
            self.send_response(resp.status)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            buf = []
            while True:
                line = resp.readline()
                if not line:
                    break
                buf.append(line)
                if line in (b"\n", b"\r\n"):
                    self.wfile.write(b"".join(buf))
                    self.wfile.flush()
                    buf = []
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with contextlib.suppress(Exception):
                resp.close()

    def _proxy_world(self) -> None:
        """Proxy /api/* requests to the local Open Worlddive world server (:8787)."""
        url = WORLD_BASE + self.path
        if urlsplit(self.path).path == "/api/stream":
            self._proxy_world_stream(url)
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length > 0 else None
        headers = {}
        if body is not None:
            headers["Content-Type"] = self.headers.get("Content-Type")
        req = urllib.request.Request(url, data=body, headers=headers, method=self.command)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=15) as resp:
                data = resp.read()
                ctype = resp.headers.get("Content-Type", "application/json; charset=utf-8")
                status = resp.status
        except urllib.error.HTTPError as exc:
            data = exc.read()
            ctype = exc.headers.get("Content-Type", "application/json; charset=utf-8")
            status = exc.code
        except Exception as exc:  # noqa: BLE001
            self._json(502, {"ok": False, "error": f"world unreachable: {str(exc)[:120]}"})
            return
        data, zipped = self._gzip_if_ok(data, ctype)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if zipped:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _proxy_preview(self, path: str) -> None:
        """Proxy /preview/<slug>/... to a local 127.0.0.1 preview server (video/audio/image)."""
        rest = path[len("/preview/"):]
        slug, _, sub = rest.partition("/")
        query = urlsplit(self.path).query
        rec, target = _resolve_preview(DATA_ROOT, urllib.parse.unquote(slug), sub, query)
        if rec is None or not target:
            self._json(404, {"ok": False, "error": "preview not found"})
            return
        headers = {}
        rng = self.headers.get("Range")
        if rng:
            headers["Range"] = rng
        is_head = self.command == "HEAD"
        req = urllib.request.Request(target, headers=headers, method="HEAD" if is_head else "GET")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            resp = opener.open(req, timeout=30)
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read()
            except Exception:  # noqa: BLE001
                body = b""
            ctype = (exc.headers.get("Content-Type") if exc.headers else None) or "text/plain; charset=utf-8"
            self.send_response(exc.code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if not is_head and body:
                with contextlib.suppress(BrokenPipeError, ConnectionResetError, OSError):
                    self.wfile.write(body)
            return
        except Exception as exc:  # noqa: BLE001
            self._json(502, {"ok": False, "error": f"preview server unreachable: {str(exc)[:120]}"})
            return
        try:
            self.send_response(resp.status)
            for name in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges",
                         "Last-Modified", "ETag"):
                val = resp.headers.get(name)
                if val is not None:
                    self.send_header(name, val)
            if not resp.headers.get("Cache-Control"):
                self.send_header("Cache-Control", "no-cache")
            length = resp.headers.get("Content-Length")
            if length is None:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            if is_head:
                return
            while True:
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                if length is None:
                    self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii") + chunk + b"\r\n")
                else:
                    self.wfile.write(chunk)
                self.wfile.flush()
            if length is None:
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True
        finally:
            with contextlib.suppress(Exception):
                resp.close()

    # ---- routes ------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/health":
            code, name = read_version()
            apk = _apk_path()
            self._json(200, {
                "ok": True,
                "versionCode": code,
                "versionName": name,
                "apk_present": apk.is_file(),
                "apk_bytes": apk.stat().st_size if apk.is_file() else 0,
            })
            return
        if path == "/update.json":
            code, name = read_version()
            apk = _apk_path()
            if not apk.is_file() or code <= 0:
                self._json(404, {"error": "apk not built"})
                return
            self._json(200, {
                "versionName": name,
                "versionCode": code,
                "apkUrl": f"{self._base_url()}/niji-phone.apk",
                "notes": os.environ.get("NIJI_UPDATE_NOTES") or DEFAULT_NOTES,
            })
            return
        if path == "/niji-phone.apk":
            apk = _apk_path()
            if not apk.is_file():
                self._json(404, {"error": "apk not built"})
                return
            size = apk.stat().st_size
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.android.package-archive")
            self.send_header("Content-Disposition", 'attachment; filename="niji-phone.apk"')
            self.send_header("Content-Length", str(size))
            self.end_headers()
            if self.command == "HEAD":
                return
            try:
                with apk.open("rb") as fh:
                    while True:
                        chunk = fh.read(256 * 1024)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                return
            return
        if path.startswith("/preview/"):
            self._proxy_preview(path)
            return
        if path.startswith("/api/"):
            self._proxy_world()
            return
        if (path in _STATIC_ROOTS or path.startswith("/assets/") or path.startswith("/world/")
                or path == "/site" or path.startswith("/site/")):
            rel = "/" + path[len("/world/"):] if path.startswith("/world/") else path
            if self._serve_static(rel):
                return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path.startswith("/api/"):
            self._proxy_world()
            return
        self._json(404, {"error": "not found"})

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()


class UpdateServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("NIJI_UPDATE_HOST", "0.0.0.0"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("NIJI_UPDATE_PORT", "8795")))
    args = ap.parse_args()
    code, name = read_version()
    srv = UpdateServer((args.host, args.port), UpdateHandler)
    print(
        f"update_server: http://{args.host}:{args.port} "
        f"(manifest v{name} code={code}, apk={_apk_path()})",
        flush=True,
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
