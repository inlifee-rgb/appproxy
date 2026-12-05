"""pywebview 薄壳：界面 + 确保守护在跑。迁 Tauri 时只换这一层。"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psutil  # noqa: E402

from app import server  # noqa: E402

PORT = server.PORT


def port_open(port: int) -> bool:
    """只测 TCP 连通 —— 仅用于"等端口就绪"。"""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def app_alive(port: int) -> bool:
    """确认端口上真的是 AppProxy。

    只测 TCP 是不够的：端口被别的进程占着时 TCP 也通，
    界面会加载出一个连不上的页面（表现为黑屏）。问一句 /api/ping 才作准。
    """
    import json as _json
    import urllib.request
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/ping", timeout=2) as r:
            return _json.loads(r.read()).get("app") == "appproxy"
    except Exception:                                  # noqa: BLE001
        return False


def daemon_running() -> bool:
    """找一个进程：命令行含 --daemon，且与我们同名。"""
    me = Path(sys.executable).name.lower()
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if (p.info.get("name") or "").lower() != me:
                continue
            if "--daemon" in (p.info.get("cmdline") or []):
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def ensure_daemon() -> None:
    """关掉界面也要继续分流，所以守护跑在独立进程里。"""
    if daemon_running():
        return
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--daemon"]
    else:
        cmd = [sys.executable,
               str(Path(__file__).resolve().parent.parent / "entry.py"), "--daemon"]
    # PyInstaller onefile 会把 _PYI_* 变量传给子进程，子进程会误判自己
    # 是解压阶段的辅助进程而立刻退出。必须清掉。
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI")}
    try:
        subprocess.Popen(cmd, creationflags=0x08000000, env=env,
                         cwd=str(Path(sys.executable).parent),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        print("守护启动失败:", e, file=sys.stderr)


def main() -> None:
    import webview

    if not app_alive(PORT):
        try:
            server.serve(PORT, block=False)
        except OSError as e:
            # 端口被别的进程占着：不弹黑窗口，直接说清楚
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                0,
                f"端口 {PORT} 被占用，AppProxy 无法启动界面。\n\n"
                "请先关掉已有的 AppProxy 实例（任务管理器里结束 AppProxy.exe），再重试。",
                "AppProxy", 0x10)
            return
        # 等服务真的就绪（并且确认是本程序在应答）
        for _ in range(80):
            if app_alive(PORT):
                break
            time.sleep(0.1)
    # 自动发现放后台：先让界面出来，探到端口再刷新，别让朋友对着白屏等
    import threading
    threading.Thread(target=server.bootstrap, daemon=True).start()
    ensure_daemon()
    if getattr(sys, "frozen", False):
        try:
            from app import autostart
            if not autostart.is_enabled():
                autostart.enable()
        except Exception:                      # noqa: BLE001 自启失败不影响主功能
            pass

    webview.create_window(
        "AppProxy",
        f"http://127.0.0.1:{PORT}/",
        width=1280,
        height=820,
        min_size=(1180, 720),
        background_color="#F2F3F1",
        text_select=False,
    )
    webview.start(debug=False)


if __name__ == "__main__":
    main()
