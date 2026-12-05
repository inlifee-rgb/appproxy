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


def main(debug: bool = False) -> None:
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

    # WebView2 的 user data folder 必须固定：
    #   默认每次启动都用临时目录 ⇒ 多实例会争抢、且 localStorage 每次清空
    #   （猫的停驻位置就是靠 localStorage 记的，必须持久化）
    from app import paths as _paths
    store = _paths.data_dir() / "webview"
    store.mkdir(parents=True, exist_ok=True)

    webview.create_window(
        "AppProxy",
        f"http://127.0.0.1:{PORT}/",
        width=1280,
        height=820,
        min_size=(1180, 720),
        background_color="#F2F3F1",
        text_select=False,
    )
    def _guard_blank() -> None:
        """页面若没渲染出来，在窗口里给出可读的原因，而不是一块白板。"""
        import time as _t
        _t.sleep(4)
        try:
            ok = webview.windows[0].evaluate_js(
                "!!document.getElementById('kitty') && document.readyState")
        except Exception:                              # noqa: BLE001
            ok = None
        if ok:
            return
        try:
            webview.windows[0].load_html(
                "<body style='font:14px/1.8 system-ui;padding:40px;color:#4B3943;"
                "background:#F2F3F1'><h3>界面没能加载</h3>"
                "<p>本地服务地址 http://127.0.0.1:18105/ 没有正常返回。</p>"
                "<p>请关闭所有 AppProxy 进程后重新打开；若仍不行，"
                "删除 %APPDATA%\\AppProxy\\webview 再试。</p>"
                "<p style='color:#8A969B'>AppProxy 自带本地服务，"
                "不需要联网。</p></body>")
        except Exception:                              # noqa: BLE001
            pass

    webview.start(_guard_blank, debug=debug, private_mode=False, storage_path=str(store))


if __name__ == "__main__":
    main()


def open_in_browser() -> None:
    """在系统浏览器里打开界面（不创建 WebView2 窗口）。

    用途：分辨"白板"是本地服务没起来，还是 WebView2 渲染不出来。
    浏览器里能正常显示 ⇒ 服务与前端没问题，问题在 WebView2。
    """
    import webbrowser
    if not app_alive(PORT):
        server.serve(PORT, block=False)
        for _ in range(80):
            if app_alive(PORT):
                break
            time.sleep(0.1)
    import threading
    threading.Thread(target=server.bootstrap, daemon=True).start()
    ensure_daemon()
    webbrowser.open(f"http://127.0.0.1:{PORT}/")
    print(f"已在浏览器打开 http://127.0.0.1:{PORT}/  （关闭此窗口即停止服务）")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
