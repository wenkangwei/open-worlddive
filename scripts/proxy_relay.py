#!/usr/bin/env python3
"""WSL 本地稳定代理中继（默认 127.0.0.1:17890，纯标准库）。

为什么需要它：
  - 依赖 Windows 代理软件端口/系统代理的本机进程（bridge/claude/飞书/定时任务）经常
    因为「启动时的 proxy env 过期」「代理软件端口变化/关闭」「不同启动路径 env 不一致」
    出现 ECONNREFUSED 或长连接抖动；每次修 env 都治标不治本。
  - 本中继在 WSL 侧提供**固定地址**：所有本机进程只需要 http://127.0.0.1:17890。
    它后台持续探测上游候选（Clash 7897/7890、Windows 注册表系统代理[只读]、WSL 网关、
    DIRECT 直连），自动选健康上游并支持单请求级故障切换。代理软件换端口/重启/关闭时，
    中继自己切过去，已启动的长驻进程（Claude SDK、飞书 WS、bridge）无需重启或改 env。
  - 不修改任何 Windows 环境变量/系统代理设置，只做只读探测；无代理时自动直连兜底。

协议：HTTP 代理（CONNECT 隧道 + 基础明文 HTTP 转发）。本地仅监听 loopback。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import socketserver
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[1]
DEFAULT_PORT = int(os.environ.get("WB_PROXY_RELAY_PORT", "17890"))
LOG_PATH = REPO / ".agent/data/logs/proxy-relay.log"
STATUS_PATH = REPO / ".agent/data/runtime/proxy-relay-status.json"
PROBE_HOST = "api.deepseek.com"
PROBE_PORT = 443
PROBE_TIMEOUT = 3.0
REFRESH_INTERVAL = 10.0
REGISTRY_REFRESH_INTERVAL = 60.0
CONNECT_TIMEOUT = 4.0

_log_lock = threading.Lock()


def log(msg: str) -> None:
    line = f"{datetime.now().strftime('%F %T')} {msg}"
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _log_lock:
            with LOG_PATH.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
    except OSError:
        pass


def _default_gateway() -> str:
    try:
        for line in Path("/proc/net/route").read_text().splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 3 and parts[1] == "00000000":
                gw = int(parts[2], 16)
                return socket.inet_ntoa(gw.to_bytes(4, "little"))
    except (OSError, ValueError):
        pass
    return ""


def _win_sys_proxy() -> str:
    """只读 Windows 注册表的系统代理（ProxyEnable/ProxyServer）；不改任何设置。"""
    reg = "/mnt/c/Windows/System32/reg.exe"
    if not os.path.exists(reg):
        return ""
    key = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    try:
        en = subprocess.run([reg, "query", key, "/v", "ProxyEnable"],
                            capture_output=True, text=True, timeout=3).stdout
        if "0x1" not in en:
            return ""
        srv = subprocess.run([reg, "query", key, "/v", "ProxyServer"],
                             capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    # 取包含 ProxyServer 的行尾值
    val = ""
    for line in srv.splitlines():
        if "ProxyServer" in line:
            val = line.strip().split()[-1]
            break
    if not val:
        return ""
    if "http=" in val:
        for part in val.split(";"):
            if part.startswith("http="):
                val = part[len("http="):]
                break
    if ":" not in val:
        return ""
    host, port = val.rsplit(":", 1)
    host = host.replace("localhost", "127.0.0.1")
    if not port.isdigit():
        return ""
    return f"http://{host}:{port}"


def discover_candidates(include_registry: bool = True) -> list[str]:
    """按优先级列出上游候选；最后永远是 direct。"""
    out: list[str] = []

    def add(url: str) -> None:
        if url and url not in out:
            out.append(url)

    add("http://127.0.0.1:7897")
    if include_registry:
        add(_win_sys_proxy())
    add("http://127.0.0.1:7890")
    gw = _default_gateway()
    if gw:
        add(f"http://{gw}:7897")
        add(f"http://{gw}:7890")
    add("direct")
    return out


def _recv_headers(sock: socket.socket, limit: int = 65536) -> tuple[bytes, bytes]:
    """读到 \\r\\n\\r\\n 为止，返回 (headers, leftover)。"""
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
        if len(data) > limit:
            break
    idx = data.find(b"\r\n\r\n")
    if idx < 0:
        return data, b""
    return data[:idx + 4], data[idx + 4:]


def _probe(upstream: str, timeout: float = PROBE_TIMEOUT) -> bool:
    if upstream == "direct":
        try:
            with socket.create_connection((PROBE_HOST, PROBE_PORT), timeout=timeout):
                return True
        except OSError:
            return False
    u = urlsplit(upstream)
    if not u.hostname or not u.port:
        return False
    try:
        with socket.create_connection((u.hostname, u.port), timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall(
                f"CONNECT {PROBE_HOST}:{PROBE_PORT} HTTP/1.1\r\n"
                f"Host: {PROBE_HOST}:{PROBE_PORT}\r\n\r\n".encode()
            )
            head, _ = _recv_headers(s)
            line = head.split(b"\r\n", 1)[0].split()
            return len(line) >= 2 and line[0].startswith(b"HTTP/") and line[1][:1] == b"2"
    except OSError:
        return False


class UpstreamManager:
    def __init__(self, registry_refresh: bool = True):
        self._lock = threading.Lock()
        # 初始化不读注册表（避免启动时等 Windows reg.exe 拖慢 accept）；首轮后台刷新再补
        self.candidates: list[str] = discover_candidates(False)
        self.healthy: list[str] = []
        self.current: str | None = None
        self._last_registry = 0.0
        self._registry_refresh = registry_refresh
        self._stop = threading.Event()

    def refresh(self) -> None:
        now = time.monotonic()
        use_reg = self._registry_refresh and (
            self._last_registry == 0.0 or now - self._last_registry >= REGISTRY_REFRESH_INTERVAL)
        if use_reg:
            self._last_registry = now
            cands = discover_candidates(True)
        else:
            with self._lock:
                known = set(self.candidates)
            cands = discover_candidates(False)
            # 保留 registry 发现的候选
            with self._lock:
                for c in known:
                    if c not in cands:
                        cands.insert(-1, c)
        healthy = [c for c in cands if _probe(c)]
        with self._lock:
            changed = (healthy != self.healthy) or (cands != self.candidates)
            old = self.current
            self.candidates = cands
            self.healthy = healthy
            if self.current not in healthy:
                self.current = healthy[0] if healthy else None
            cur = self.current
        if changed or cur != old:
            log(f"upstream current={cur or 'none'} healthy={healthy}")
        self._write_status()

    def start_monitor(self) -> None:
        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.refresh()
                except Exception as e:  # noqa: BLE001
                    log(f"refresh error: {e!r}")
                self._stop.wait(REFRESH_INTERVAL)

        threading.Thread(target=loop, name="proxy-relay-monitor", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _write_status(self) -> None:
        with self._lock:
            status = {
                "updated": datetime.now().isoformat(timespec="seconds"),
                "port": DEFAULT_PORT,
                "current": self.current,
                "healthy": list(self.healthy),
                "candidates": list(self.candidates),
            }
        try:
            STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = STATUS_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(STATUS_PATH)
        except OSError:
            pass

    def ordered(self) -> list[str]:
        with self._lock:
            cur = self.current
            healthy = list(self.healthy)
            cands = list(self.candidates)
        out: list[str] = []
        for c in ([cur] if cur else []) + healthy + cands + ["direct"]:
            if c and c not in out:
                out.append(c)
        return out

    def mark_success(self, upstream: str) -> None:
        with self._lock:
            if upstream != "direct" and self.current != upstream:
                old = self.current
                self.current = upstream
            else:
                old = None
        if old is not None:
            log(f"upstream switched {old} -> {upstream}")
            self._write_status()

    def mark_failed(self, upstream: str) -> None:
        with self._lock:
            if upstream in self.healthy:
                self.healthy.remove(upstream)
            if self.current == upstream:
                self.current = self.healthy[0] if self.healthy else None
                had_current = True
            else:
                had_current = False
        if had_current:
            log(f"upstream failed {upstream}; fallback current={self.current or 'none'}")
            self._write_status()
            # 立即后台刷新一次，修复/发现端口变化
            threading.Thread(target=self._safe_refresh, daemon=True).start()

    def _safe_refresh(self) -> None:
        try:
            self.refresh()
        except Exception as e:  # noqa: BLE001
            log(f"refresh error: {e!r}")


def _connect_via(upstream: str, host: str, port: int,
                 timeout: float = CONNECT_TIMEOUT) -> tuple[socket.socket, bytes]:
    if upstream == "direct":
        s = socket.create_connection((host, port), timeout=timeout)
        s.settimeout(None)
        return s, b""
    u = urlsplit(upstream)
    if not u.hostname or not u.port:
        raise OSError(f"bad upstream {upstream}")
    s = socket.create_connection((u.hostname, u.port), timeout=timeout)
    try:
        s.settimeout(timeout)
        s.sendall(
            f"CONNECT {host}:{port} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Proxy-Connection: keep-alive\r\n\r\n".encode()
        )
        head, leftover = _recv_headers(s)
        first = head.split(b"\r\n", 1)[0].split()
        if len(first) < 2 or not first[0].startswith(b"HTTP/") or first[1][:1] != b"2":
            raise OSError(f"upstream CONNECT rejected: {first[:2]!r}")
        s.settimeout(None)
        return s, leftover
    except Exception:
        try:
            s.close()
        except OSError:
            pass
        raise


def _relay_sockets(a: socket.socket, b: socket.socket) -> None:
    """双向转发直到任一端关闭。"""
    try:
        a.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        b.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass

    def pump(src: socket.socket, dst: socket.socket) -> None:
        try:
            while True:
                data = src.recv(65536)
                if not data:
                    break
                dst.sendall(data)
        except OSError:
            pass
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    t = threading.Thread(target=pump, args=(b, a), daemon=True)
    t.start()
    pump(a, b)
    t.join(timeout=10)
    for s in (a, b):
        try:
            s.close()
        except OSError:
            pass


def _parse_hostport(target: str, default_port: int) -> tuple[str, int]:
    target = target.strip()
    if target.startswith("["):
        host, _, rest = target[1:].partition("]")
        return host, int(rest.lstrip(":") or default_port)
    if ":" in target:
        host, port = target.rsplit(":", 1)
        return host, int(port)
    return target, default_port


def _read_exact(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(min(65536, n - len(buf)))
        if not chunk:
            break
        buf += chunk
    return buf


def _read_chunked(sock: socket.socket) -> bytes:
    out = b""
    while True:
        line = b""
        while not line.endswith(b"\r\n"):
            c = sock.recv(1)
            if not c:
                return out
            line += c
        out += line
        size_s = line.strip().split(b";", 1)[0]
        try:
            size = int(size_s, 16)
        except ValueError:
            return out
        if size == 0:
            # 尾部 headers 直到空行
            while True:
                try:
                    h, _ = _recv_headers(sock, 65536)
                    out += h
                except OSError:
                    pass
                break
            return out
        body = _read_exact(sock, size + 2)
        out += body
        if len(body) < size + 2:
            return out


class RelayTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    manager: UpstreamManager = None  # type: ignore[assignment]

    def handle_error(self, request, client_address):  # noqa: ANN001
        # 客户端断连等噪音不打印整段 traceback
        log(f"handler error from {client_address}: {sys.exc_info()[1]!r}")


class RelayHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        client: socket.socket = self.request
        client.settimeout(30)
        try:
            head, leftover = _recv_headers(client)
        except OSError:
            return
        if not head:
            return
        first_line = head.split(b"\r\n", 1)[0].decode("latin1", "replace")
        parts = first_line.split()
        if len(parts) < 2:
            return
        method, target = parts[0].upper(), parts[1]
        try:
            if method == "CONNECT":
                host, port = _parse_hostport(target, 443)
                self._handle_connect(head, host, port)
            else:
                self._handle_http(head, leftover)
        except Exception as e:  # noqa: BLE001
            log(f"request error {method} {target}: {e!r}")
            try:
                client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
            except OSError:
                pass

    def _handle_connect(self, head: bytes, host: str, port: int) -> None:
        client: socket.socket = self.request
        mgr = self.server.manager  # type: ignore[attr-defined]
        errors: list[str] = []
        for cand in mgr.ordered():
            try:
                upstream, leftover = _connect_via(cand, host, port)
            except OSError as e:
                errors.append(f"{cand}:{e}")
                if cand != "direct":
                    mgr.mark_failed(cand)
                continue
            mgr.mark_success(cand)
            try:
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n"
                               b"Proxy-Agent: wb-proxy-relay\r\n\r\n")
                if leftover:
                    client.sendall(leftover)
            except OSError:
                upstream.close()
                return
            _relay_sockets(client, upstream)
            return
        log(f"CONNECT {host}:{port} failed all upstreams: {'; '.join(errors[:4])}")
        try:
            client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
        except OSError:
            pass
        client.close()

    def _handle_http(self, head: bytes, leftover: bytes) -> None:
        """基础明文 HTTP 转发（单请求，Connection: close）。HTTPS 走 CONNECT。"""
        client: socket.socket = self.request
        mgr = self.server.manager  # type: ignore[attr-defined]
        lines = head.decode("latin1", "replace").split("\r\n")
        req_parts = lines[0].split()
        if len(req_parts) < 3:
            client.sendall(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n")
            return
        method, target, version = req_parts[0], req_parts[1], req_parts[2]
        headers: list[str] = []
        host_header = ""
        content_length = 0
        chunked = False
        for line in lines[1:]:
            if not line:
                continue
            if ":" in line:
                k, v = line.split(":", 1)
                kl = k.strip().lower()
                if kl == "host":
                    host_header = v.strip()
                elif kl == "content-length":
                    try:
                        content_length = int(v.strip())
                    except ValueError:
                        content_length = 0
                elif kl == "transfer-encoding" and "chunked" in v.lower():
                    chunked = True
                if kl in ("proxy-connection", "connection"):
                    continue
            headers.append(line)

        if target.startswith("http://"):
            u = urlsplit(target)
            host = u.hostname or ""
            port = u.port or 80
            path = u.path or "/"
            if u.query:
                path += "?" + u.query
        else:
            hostport = host_header
            if not hostport:
                client.sendall(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n")
                return
            host, port = _parse_hostport(hostport, 80)
            path = target

        if chunked:
            body = leftover + _read_chunked(client)
        elif content_length > 0:
            body = leftover + _read_exact(client, max(0, content_length - len(leftover)))
        else:
            body = b""

        errors: list[str] = []
        for cand in mgr.ordered():
            try:
                if cand == "direct":
                    sock = socket.create_connection((host, port), timeout=CONNECT_TIMEOUT)
                    absolute = False
                else:
                    up = urlsplit(cand)
                    if not up.hostname or not up.port:
                        raise OSError(f"bad upstream {cand}")
                    sock = socket.create_connection((up.hostname, up.port), timeout=CONNECT_TIMEOUT)
                    absolute = True
                sock.settimeout(30)
                req_line = (f"{method} http://{host}{'' if port == 80 else ':' + str(port)}{path} {version}"
                            if absolute else f"{method} {path} {version}")
                hdrs = [f"Host: {host_header or (host if port == 80 else f'{host}:{port}')}"]
                hdrs += headers
                hdrs.append("Connection: close")
                req = (req_line + "\r\n" + "\r\n".join(hdrs) + "\r\n\r\n").encode("latin1")
                sock.sendall(req + body)
                # 读取响应直到 EOF/Content-Length，边读边转发
                resp_buf = b""
                try:
                    head_r, rest = _recv_headers(sock)
                except OSError:
                    sock.close()
                    raise
                if not head_r:
                    sock.close()
                    raise OSError("empty upstream response")
                # 解析响应长度
                cl = None
                is_chunked = False
                for line in head_r.decode("latin1", "replace").split("\r\n")[1:]:
                    if ":" in line:
                        k, v = line.split(":", 1)
                        kl = k.strip().lower()
                        if kl == "content-length":
                            try:
                                cl = int(v.strip())
                            except ValueError:
                                pass
                        elif kl == "transfer-encoding" and "chunked" in v.lower():
                            is_chunked = True
                client.sendall(head_r + rest)
                if is_chunked:
                    # 原样转发 chunked 数据直到结束（简化：透传直到 EOF）
                    while True:
                        chunk = sock.recv(65536)
                        if not chunk:
                            break
                        client.sendall(chunk)
                elif cl is not None:
                    sent = len(rest)
                    while sent < cl:
                        chunk = sock.recv(min(65536, cl - sent))
                        if not chunk:
                            break
                        client.sendall(chunk)
                        sent += len(chunk)
                else:
                    while True:
                        chunk = sock.recv(65536)
                        if not chunk:
                            break
                        client.sendall(chunk)
                sock.close()
                mgr.mark_success(cand)
                return
            except Exception as e:  # noqa: BLE001
                errors.append(f"{cand}:{e}")
                if cand != "direct":
                    mgr.mark_failed(cand)
                continue
        log(f"HTTP {method} {target} failed all upstreams: {'; '.join(errors[:4])}")
        client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")


def main() -> int:
    global DEFAULT_PORT
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--no-registry", action="store_true")
    args = ap.parse_args()
    try:
        srv = RelayTCPServer((args.host, args.port), RelayHandler)
    except OSError as e:
        # 已有实例在跑（多次并发拉起时正常情况）
        log(f"bind {args.host}:{args.port} failed (already running?): {e}")
        return 0
    DEFAULT_PORT = args.port
    mgr = UpstreamManager(registry_refresh=not args.no_registry)
    srv.manager = mgr
    mgr.start_monitor()
    log(f"listening on {args.host}:{args.port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        mgr.stop()
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
