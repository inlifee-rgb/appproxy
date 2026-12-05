"""MVP-0 链路验证：把 Chrome 挂到指定出口，用证据证明真的走了代理。

为什么用独立 user-data-dir：
  Chromium 系有单实例锁，如果同 user-data-dir 已有进程在跑，新进程会把命令行
  转交给老实例然后自己退出 —— 参数就丢了。这也是 AppProxy 挂载 Electron 应用
  时最容易出错的地方。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import core  # noqa: E402

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def pids_by_profile(profile: str) -> list[int]:
    out = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if (p.info.get("name") or "").lower() != "chrome.exe":
                continue
            if any(profile in (c or "") for c in (p.info.get("cmdline") or [])):
                out.append(p.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return out


def main() -> dict:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 7897

    probe = core.probe_port(port)
    if not probe.tcp:
        return {"ok": False, "stage": "outlet", "detail": f"{port} 未监听"}

    profile = os.path.join(tempfile.gettempdir(), "appproxy-mvp0")
    Path(profile).mkdir(parents=True, exist_ok=True)

    # 清掉上一次残留的同 profile 实例
    for pid in pids_by_profile(profile):
        try:
            psutil.Process(pid).terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    time.sleep(0.6)

    cmd = [
        CHROME,
        f"--proxy-server=http://127.0.0.1:{port}",
        f"--user-data-dir={profile}",
        "--no-first-run", "--no-default-browser-check",
        "--disable-features=Translate",
        "http://example.com/",
    ]
    proc = subprocess.Popen(cmd, creationflags=0x08000000)

    # 等进程出现
    pids: list[int] = []
    deadline = time.time() + 12
    while time.time() < deadline:
        pids = pids_by_profile(profile)
        if pids:
            break
        time.sleep(0.4)

    if not pids:
        return {"ok": False, "stage": "launch", "command": " ".join(cmd),
                "detail": "进程未出现", "rc": proc.poll()}

    # 给页面时间发起请求
    time.sleep(4)

    ev = core.connections_for_pids(pids, port)
    real_ip = core.local_egress_ip()

    result = {
        "ok": ev.to_port > 0,
        "stage": "verify",
        "port": port,
        "pids": pids,
        "processCount": len(pids),
        "outlet": probe.__dict__,
        "localEgressIp": real_ip,
        "evidence": {
            "total": ev.total,
            "toPort": ev.to_port,
            "direct": ev.direct,
            "remotePorts": ev.remote_ports,
            "sample": ev.sample,
        },
        "command": " ".join(cmd),
    }
    return result


if __name__ == "__main__":
    r = main()
    print(json.dumps(r, ensure_ascii=False, indent=2))
