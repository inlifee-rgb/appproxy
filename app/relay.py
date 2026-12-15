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
from urllib.parse import urlsplit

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

def _exact(sock, length):
    data = bytearray()
    while len(data) < length:
        chunk = sock.recv(length - len(data))
        if not chunk:
            raise ConnectionError("中转握手中断")
        data.extend(chunk)
    return bytes(data)


def _socks5_handshake(sock: socket.socket, user: str, pwd: str) -> bool:
    if user:
        sock.sendall(b"\x05\x02\x00\x02")
    else:
        sock.sendall(b"\x05\x01\x00")
    resp = _exact(sock, 2)
    if len(resp) < 2 or resp[0] != 5:
        return False
    if resp[1] == 0x02:                       # 服务端要求用户名密码
        u = user.encode()
        p = pwd.encode()
        sock.sendall(b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p)
        ok = _exact(sock, 2)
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
    resp = _exact(sock, 4)
    if resp[:2] != b"\x05\x00":
        return False
    length = _exact(sock, 1)[0] if resp[3] == 3 else {1: 4, 4: 16}.get(resp[3])
    if not length:
        return False
    _exact(sock, length + 2)
    return True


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

            headers, _, body = head.partition(b"\r\n\r\n")
            tunnel = parts[0].upper() == "CONNECT"
            dest = urlsplit("//" + parts[1] if tunnel else parts[1])
            if not dest.hostname:
                return
            port = dest.port or (443 if tunnel else 80)
            forward = not tunnel and self.up_type == "http"
            if forward:
                up = socket.create_connection((self.up_host, self.up_port), timeout=15)
            else:
                up = self._open_upstream(dest.hostname, port)
            if not up:
                cli.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                return
            with up:
                if tunnel:
                    cli.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                else:
                    lines = [line for line in headers.split(b"\r\n")
                             if not line.lower().startswith((b"proxy-authorization:", b"proxy-connection:", b"connection:"))]
                    if forward and self.user:
                        token = base64.b64encode(f"{self.user}:{self.pwd}".encode())
                        lines.append(b"Proxy-Authorization: Basic " + token)
                    if not forward:
                        uri = dest.path or "/"
                        if dest.query:
                            uri += "?" + dest.query
                        lines[0] = f"{parts[0]} {uri} HTTP/1.1".encode("latin1")
                    lines.append(b"Connection: close")
                    up.sendall(b"\r\n".join(lines) + b"\r\n\r\n")
                if body:
                    up.sendall(body)
                cli.settimeout(None)
                up.settimeout(None)
                _pipe(cli, up)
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
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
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
            _relays.pop(oid)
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

def sync(cfg):
    """中转只由常驻守护持有，避免关窗断开和两进程抢占端口。"""
    desired = {o["id"]: o for o in cfg["outlets"] if o.get("user") and o.get("relayPort")}
    for oid in set(_relays) - desired.keys():
        stop(oid)
    for oid, o in desired.items():
        ensure(oid, o["relayPort"], o["host"], o["port"], o["type"], o["user"], o["pass"])


def ready(o):
    # 只有本程序的守护实例拥有该监听端口时才允许把应用交给它。
    import psutil
    from app import win_tcp
    for row in win_tcp.rows():
        if row.state == 2 and row.lip == "127.0.0.1" and row.lport == o["relayPort"]:
            try:
                owner = psutil.Process(row.pid)
                return (owner.pid == psutil.Process().pid or
                        (owner.exe() == psutil.Process().exe()
                         and any(a in owner.cmdline() for a in ("--daemon", "--tray"))))
            except psutil.Error:
                return False
    return False
