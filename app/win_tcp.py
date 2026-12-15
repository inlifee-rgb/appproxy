"""Windows 原生 TCP 连接表。

为什么不用 psutil.net_connections()：
  在 Windows 上它要遍历 400+ 条连接，一次约 2–3 秒；
  GetExtendedTcpTable 是内核直接返回一张表，同样的数据约 20–40ms，快两个数量级。
  这个差异直接决定界面是否跟手 —— 每 5 秒一次的轮询付不起 3 秒。

非 Windows 或调用失败时回退到 psutil。
"""
from __future__ import annotations

import ctypes
import socket
import struct
import sys
from typing import Iterable, NamedTuple

AF_INET = 2
TCP_TABLE_OWNER_PID_ALL = 5
MIB_TCP_STATE_ESTAB = 5


class Row(NamedTuple):
    pid: int
    state: int
    lip: str
    lport: int
    rip: str
    rport: int


class _MIB_TCPROW_OWNER_PID(ctypes.Structure):
    _fields_ = [
        ("dwState", ctypes.c_ulong),
        ("dwLocalAddr", ctypes.c_ulong),
        ("dwLocalPort", ctypes.c_ulong),
        ("dwRemoteAddr", ctypes.c_ulong),
        ("dwRemotePort", ctypes.c_ulong),
        ("dwOwningPid", ctypes.c_ulong),
    ]


def _ntohs(v: int) -> int:
    return socket.ntohs(v & 0xFFFF)


def _ip(addr: int) -> str:
    return socket.inet_ntoa(struct.pack("<L", addr & 0xFFFFFFFF))


def rows() -> list[Row]:
    if not sys.platform.startswith("win"):
        return _rows_psutil()
    try:
        iphlpapi = ctypes.WinDLL("iphlpapi.dll")
        size = ctypes.c_ulong(0)
        # 第一次调用只为拿到所需缓冲区大小（返回 ERROR_INSUFFICIENT_BUFFER=122）
        iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False,
                                     AF_INET, TCP_TABLE_OWNER_PID_ALL, 0)
        if size.value == 0:
            return _rows_psutil()
        buf = ctypes.create_string_buffer(size.value)
        rc = iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), False,
                                          AF_INET, TCP_TABLE_OWNER_PID_ALL, 0)
        if rc != 0:
            return _rows_psutil()
        n = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ulong)).contents.value
        if not n:
            return []
        arr = ctypes.cast(ctypes.byref(buf, ctypes.sizeof(ctypes.c_ulong)),
                          ctypes.POINTER(_MIB_TCPROW_OWNER_PID * n)).contents
        return [
            Row(r.dwOwningPid, r.dwState, _ip(r.dwLocalAddr), _ntohs(r.dwLocalPort),
                _ip(r.dwRemoteAddr), _ntohs(r.dwRemotePort))
            for r in arr
        ]
    except Exception:                                  # noqa: BLE001 回退不报错
        return _rows_psutil()


def _rows_psutil() -> list[Row]:
    import psutil
    out: list[Row] = []
    try:
        for c in psutil.net_connections(kind="tcp"):
            if not c.pid:
                continue
            out.append(Row(
                c.pid, MIB_TCP_STATE_ESTAB if c.status == psutil.CONN_ESTABLISHED else 0,
                c.laddr.ip if c.laddr else "", c.laddr.port if c.laddr else 0,
                c.raddr.ip if c.raddr else "", c.raddr.port if c.raddr else 0,
            ))
    except (psutil.AccessDenied, OSError):
        pass
    return out


def evidence(all_rows: Iterable[Row], pids: set[int], port: int | None, host: str = "127.0.0.1") -> dict:
    """按 pid 统计连接走向：走了目标端口的、直连外部泄漏的。"""
    total = to_port = direct = 0
    remote_ports: dict[int, int] = {}
    sample: list[str] = []
    addresses = set()
    if port is not None:
        try:
            addresses = set(socket.gethostbyname_ex(host)[2])
        except OSError:
            pass
    for r in all_rows:
        if r.pid not in pids or r.state != MIB_TCP_STATE_ESTAB:
            continue
        total += 1
        remote_ports[r.rport] = remote_ports.get(r.rport, 0) + 1
        if port is not None and r.rport == port and r.rip in addresses:
            to_port += 1
        elif r.rip and not (r.rip.startswith("127.") or r.rip == "0.0.0.0"):
            direct += 1
        if len(sample) < 6:
            sample.append(f"{r.lip}:{r.lport} → {r.rip}:{r.rport}")
    return {"total": total, "to_port": to_port, "direct": direct,
            "remote_ports": remote_ports, "sample": sample}


if __name__ == "__main__":
    import time
    t = time.time()
    rs = rows()
    print(f"{len(rs)} 条连接，耗时 {(time.time()-t)*1000:.0f} ms")
