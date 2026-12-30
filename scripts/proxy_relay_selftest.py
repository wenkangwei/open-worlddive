#!/usr/bin/env python3
"""proxy_relay.py 自检（纯本地假上游/假目标，不触达外网）。

覆盖：CONNECT 经假上游隧道转发；上游故障单请求级切 direct；新上游出现直接切换；
基础明文 HTTP 转发；全部上游失败返回 502；择优顺序 current→healthy→candidates→direct。
"""
from __future__ import annotations

import socket
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import proxy_relay as pr  # noqa: E402

FAILS = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global FAILS
    if not cond:
        FAILS += 1
    print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" — {detail}" if not cond and detail else ""))


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class FakeProxy:
    """最小 HTTP CONNECT 代理：解析目标后直连并双向转发。"""

    def __init__(self):
        self.hits = 0
        outer = self

        class H(socketserver.BaseRequestHandler):
            def handle(self):
                outer.hits += 1
                buf = b""
                self.request.settimeout(5)
                while b"\r\n\r\n" not in buf:
                    c = self.request.recv(4096)
                    if not c:
                        return
                    buf += c
                first = buf.split(b"\r\n", 1)[0].decode()
                parts = first.split()
                if len(parts) < 2 or parts[0].upper() != "CONNECT":
                    self.request.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
                    return
                host, port_s = parts[1].rsplit(":", 1)
                try:
                    upstream = socket.create_connection((host, int(port_s)), timeout=3)
                except OSError:
                    self.request.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                    return
                self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                pr._relay_sockets(self.request, upstream)

        self.srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class EchoServer:
    def __init__(self):
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(16)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._echo, args=(c,), daemon=True).start()

    def _echo(self, c: socket.socket):
        try:
            while True:
                d = c.recv(4096)
                if not d:
                    break
                c.sendall(d)
        except OSError:
            pass
        finally:
            c.close()

    def close(self):
        try:
            self.srv.close()
        except OSError:
            pass


class TestManager(pr.UpstreamManager):
    def refresh(self):  # 不探测真实网络/注册表
        return None


def connect_relay(port: int, host: str, target_port: int, timeout: float = 3.0):
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    s.sendall(f"CONNECT {host}:{target_port} HTTP/1.1\r\nHost: {host}:{target_port}\r\n\r\n".encode())
    head, rest = pr._recv_headers(s)
    return s, head, rest


def main() -> int:
    echo = EchoServer()
    proxy_a = FakeProxy()
    relay_port = _free_port()
    mgr = TestManager(registry_refresh=False)
    mgr.candidates = [proxy_a.url, "direct"]
    mgr.healthy = [proxy_a.url]
    mgr.current = proxy_a.url
    srv = pr.RelayTCPServer(("127.0.0.1", relay_port), pr.RelayHandler)
    srv.manager = mgr
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    pr.DEFAULT_PORT = relay_port

    # 1) CONNECT 经当前健康上游
    s, head, _ = connect_relay(relay_port, "127.0.0.1", echo.port)
    check("CONNECT via healthy upstream 200", b" 200 " in head.split(b"\r\n", 1)[0], head[:80].decode("latin1"))
    s.sendall(b"ping-1")
    s.settimeout(3)
    got = s.recv(64)
    s.close()
    check("echo through upstream tunnel", got == b"ping-1", repr(got))
    check("fake proxy was used", proxy_a.hits >= 1, str(proxy_a.hits))

    # 2) 上游挂掉 → 单请求级 fallback 到 direct（中继不重启）
    proxy_a.close()
    time.sleep(0.1)
    s, head, _ = connect_relay(relay_port, "127.0.0.1", echo.port)
    check("upstream down → fallback direct 200", b" 200 " in head.split(b"\r\n", 1)[0],
          head[:80].decode("latin1"))
    s.sendall(b"ping-direct")
    s.settimeout(3)
    got = s.recv(64)
    s.close()
    check("echo through direct fallback", got == b"ping-direct", repr(got))
    check("current demoted after failure", mgr.current != proxy_a.url, str(mgr.current))

    # 3) 新端口上游出现 → 无需重启中继直接切回代理
    proxy_b = FakeProxy()
    mgr.candidates = [proxy_b.url, "direct"]
    mgr.healthy = [proxy_b.url]
    mgr.current = proxy_b.url
    s, head, _ = connect_relay(relay_port, "127.0.0.1", echo.port)
    s.sendall(b"ping-b")
    s.settimeout(3)
    got = s.recv(64)
    s.close()
    check("new upstream port picked without restart",
          got == b"ping-b" and proxy_b.hits >= 1, f"got={got!r} hits={proxy_b.hits}")

    # 4) 明文 HTTP 转发（走直连上游，验证 HTTP 转发本身）
    mgr.current = "direct"
    mgr.healthy = ["direct"]
    mgr.candidates = ["direct"]
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = b"hello-relay"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
    hp = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    c = socket.create_connection(("127.0.0.1", relay_port), timeout=3)
    c.sendall(f"GET http://127.0.0.1:{hp}/x HTTP/1.1\r\nHost: 127.0.0.1:{hp}\r\n\r\n".encode())
    resp = b""
    c.settimeout(3)
    try:
        while b"hello-relay" not in resp:
            d = c.recv(4096)
            if not d:
                break
            resp += d
    except OSError:
        pass
    c.close()
    check("plain HTTP GET forwarded through relay", b"hello-relay" in resp, repr(resp[:120]))
    httpd.shutdown()
    httpd.server_close()

    # 5) 全部上游不可用 → 502
    mgr.candidates = ["http://127.0.0.1:1", "direct"]
    mgr.healthy = ["http://127.0.0.1:1"]
    mgr.current = "http://127.0.0.1:1"
    dead_port = _free_port()
    # 死代理可能连接超时而非立刻拒绝（WSL 对部分端口 drop），等满中继切换周期
    s, head, _ = connect_relay(relay_port, "127.0.0.1", dead_port, timeout=8.0)
    s.close()
    check("all upstreams dead → 502", b" 502 " in head.split(b"\r\n", 1)[0], head[:80].decode("latin1"))

    # 6) 择优顺序
    m2 = TestManager(registry_refresh=False)
    m2.candidates = ["http://a", "http://b", "direct"]
    m2.healthy = ["http://b", "direct"]
    m2.current = "http://b"
    order = m2.ordered()
    check("ordered prefers current → healthy → candidates",
          order[0] == "http://b" and order[1] == "direct" and order[2] == "http://a", str(order))

    srv.shutdown()
    srv.server_close()
    proxy_b.close()
    echo.close()
    print(f"proxy_relay selftest: {'PASS' if FAILS == 0 else f'{FAILS} FAIL'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
