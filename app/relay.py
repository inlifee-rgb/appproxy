"""本地认证中转。

为什么必须有这个：
  Chromium 的 `--proxy-server` **不接受 URL 里内嵌的用户名密码**
  （`http://user:pass@host:port` 中的 userinfo 会被丢弃，然后弹系统认证框）。
  而住宅代理绝大多数是"账号+密码"认证，光填表单是没用的。

  所以带认证的出口由本模块在 127.0.0.1 起一个中转：
  应用只连本地端口（无需密码），中转连上游代理并补上
  `Proxy-Authorization: Basic ...`（或 SOCKS5 的用户名密码握手）。

支持：
  - HTTP / HTTPS 代理（CONNECT 隧道 + 绝对 URI 转发）
  - SOCKS5 代理（含用户名密码认证）
"""
from __future__ import annotations

import base64
import select
import socket
import struct
import threading
from typing import Callable

BUFSIZE = 1 << 16


def _pipe(a: socket.socket, b: socket.socket) -> None:
    """双向转发直到任一方向关闭。"""
    try:
        while True:
            r, _, _ = select.select([a, b], [], [], 30)
            if not r:
                break
            for s in r:
                other = b if s is a else a
                data = s.recv(BUFSIZE)
                if not data:
                    return
                other.sendall(data)
    except (OSError, ValueError):
        return


def _read_until(sock: socket.socket, marker: bytes, limit: int = 65536) -> bytes:
    data = b""
    while marker not in data and len(data) < limit:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
    return data


# ---------------------------------------------------------------- SOCKS5

def _socks5_handshake(sock: socket.socket, user: str, pwd: str) -> bool:
    if user:
        sock.sendall(b"\x05\x02\x00\x02")
    else:
        sock.sendall(b"\x05\x01\x00")
    resp = sock.recv(2)
    if len(resp) < 2 or resp[0] != 5:
        return False
    if resp[1] == 0x02:                       # 服务端要求用户名密码
        u = user.encode()
        p = pwd.encode()
        sock.sendall(b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p)
        ok = sock.recv(2)
        return len(ok) == 2 and ok[1] == 0
    return resp[1] == 0x00


def _socks5_connect(sock: socket.socket, host: str, port: int) -> bool:
    try:
        socket.inet_aton(host)
        addr = b"\x01" + socket.inet_aton(host)
    except OSError:
        h = host.encode()
        addr = b"\x03" + bytes([len(h)]) + h
    sock.sendall(b"\x05\x01\x00" + addr + struct.pack(">H", port))
    resp = sock.recv(10)
    return len(resp) >= 2 and resp[1] == 0x00


# ---------------------------------------------------------------- 中转

class Relay:
    """一个本地端口 → 一个上游代理。"""

    def __init__(self, listen_port: int, up_host: str, up_port: int,
                 up_type: str = "http", user: str = "", pwd: str = ""):
        self.listen_port = listen_port
        self.up_host = up_host
        self.up_port = up_port
        self.up_type = up_type
        self.user = user or ""
        self.pwd = pwd or ""
        self._srv: socket.socket | None = None
        self._stop = threading.Event()

    # ---- 上游建立 ----
    def _open_upstream(self, dest_host: str, dest_port: int) -> socket.socket | None:
        try:
            up = socket.create_connection((self.up_host, self.up_port), timeout=15)
        except OSError:
            return None

        if self.up_type == "socks5":
            if not _socks5_handshake(up, self.user, self.pwd):
                up.close(); return None
            if not _socks5_connect(up, dest_host, dest_port):
                up.close(); return None
            return up

        # HTTP 代理：CONNECT 建隧道
        lines = [f"CONNECT {dest_host}:{dest_port} HTTP/1.1",
                 f"Host: {dest_host}:{dest_port}"]
        if self.user:
            tok = base64.b64encode(f"{self.user}:{self.pwd}".encode()).decode()
            lines.append(f"Proxy-Authorization: Basic {tok}")
        up.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        head = _read_until(up, b"\r\n\r\n", 8192)
        if b" 200 " not in head.split(b"\r\n")[0]:
            up.close(); return None
        return up

    # ---- 单条连接 ----
    def _handle(self, cli: socket.socket) -> None:
        try:
            cli.settimeout(20)
            head = _read_until(cli, b"\r\n\r\n", 16384)
            if not head:
                return
            try:
                first = head.split(b"\r\n")[0].decode("latin1")
            except Exception:
                return
            parts = first.split()
            if len(parts) < 2:
                return

            if parts[0].upper() == "CONNECT":
                host, _, port_s = parts[1].rpartition(":")
                port = int(port_s) if port_s.isdigit() else 443
                up = self._open_upstream(host, port)
                if not up:
                    cli.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                    return
                cli.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                cli.settimeout(None)
                up.settimeout(None)
                _pipe(cli, up)
                up.close()
            else:
                # 普通 HTTP：把绝对 URI 交给上游，补认证头
                try:
                    target = parts[1]
                    host, _, port_s = target.split("//", 1)[1].partition("/")[0].rpartition(":")
                    port = int(port_s) if port_s.isdigit() else 80
                except Exception:
                    host, port = parts[1], 80
                up = self._open_upstream(host, port)
                if not up:
                    cli.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                    return
                req = head
                if self.user:
                    tok = base64.b64encode(f"{self.user}:{self.pwd}".encode()).decode()
                    req = req.replace(b"\r\n\r\n",
                                      f"\r\nProxy-Authorization: Basic {tok}\r\n\r\n".encode())
                up.sendall(req)
                cli.settimeout(None)
                up.settimeout(None)
                _pipe(cli, up)
                up.close()
        except (OSError, ValueError):
            pass
        finally:
            try: cli.close()
            except OSError: pass

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._srv.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def start(self) -> bool:
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", self.listen_port))
            srv.listen(64)
        except OSError:
            return False
        self._srv = srv
        threading.Thread(target=self._loop, daemon=True).start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._srv:
            try: self._srv.close()
            except OSError: pass


# ---------------------------------------------------------------- 管理器

_relays: dict[str, Relay] = {}
_lock = threading.Lock()


def ensure(oid: str, listen_port: int, up_host: str, up_port: int,
           up_type: str, user: str, pwd: str) -> bool:
    """确保某出口的中转在跑；参数变了就重启。"""
    key = f"{up_type}|{up_host}|{up_port}|{user}|{pwd}|{listen_port}"
    with _lock:
        cur = _relays.get(oid)
        if cur and getattr(cur, "_key", None) == key:
            return True
        if cur:
            cur.stop()
        r = Relay(listen_port, up_host, up_port, up_type, user, pwd)
        if not r.start():
            return False
        r._key = key                                 # type: ignore[attr-defined]
        _relays[oid] = r
        return True


def stop(oid: str) -> None:
    with _lock:
        r = _relays.pop(oid, None)
    if r:
        r.stop()


def stop_all() -> None:
    with _lock:
        items = list(_relays.values())
        _relays.clear()
    for r in items:
        r.stop()
