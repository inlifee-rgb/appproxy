"""pywebview 薄壳：界面 + 确保守护在跑。迁 Tauri 时只换这一层。"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psutil  # noqa: E402

from app import server, runtime  # noqa: E402

PORT = server.PORT


def app_alive(port: int) -> bool:
    """确认端口上真的是 AppProxy。

    只测 TCP 是不够的：端口被别的进程占着时 TCP 也通，
    界面会加载出一个连不上的页面（表现为黑屏）。问一句 /api/ping 才作准。
    """
    import json as _json
    import urllib.request
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                f"http://127.0.0.1:{port}/api/ping", timeout=2) as r:
            return _json.loads(r.read(4096)).get("app") == "appproxy"
    except Exception:                                  # noqa: BLE001
        return False


def daemon_status() -> str:
    # 同用户安装的另一份 AppProxy 可能已经在管理默认配置，不能并行接管。
    frozen = getattr(sys, "frozen", False)
    default_dir = ctypes.create_unicode_buffer(32768)
    if sys.platform == "win32":
        ctypes.windll.shell32.SHGetFolderPathW(None, 26, None, 0, default_dir)
    shared = frozen and server.CONFIG.parent.parent == Path(default_dir.value)
    me = psutil.Process()
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info["name"] or "").lower() != Path(sys.executable).name.lower():
                continue
            args = p.cmdline()
            if not ("--daemon" in args or "--tray" in args) or p.username() != me.username():
                continue
            if Path(p.exe()) == Path(sys.executable) and (
                    frozen or str(server.ROOT / "entry.py") in args):
                return "running"
            if shared:
                return "external"
        except (psutil.Error, OSError):
            continue
    return "stopped"


def ensure_daemon() -> None:
    """关掉界面也要继续分流，所以守护跑在独立进程里。"""
    server.guard_status = daemon_status()
    if server.guard_status != "stopped":
        return
    try:
        runtime.spawn("--tray")
        server.guard_status = "running"
    except OSError as e:
        print("守护启动失败:", e, file=sys.stderr)


URL = f"http://127.0.0.1:{PORT}/"


def _message(text, flags=0x10):
    return ctypes.windll.user32.MessageBoxW(0, text, "AppProxy", flags)


def _start_service():
    from app import win_tcp
    # Windows 允许 SO_REUSEADDR 的两个套接字竞争同一端口，先区分活跃监听和 TIME_WAIT。
    if any(r.state == 2 and r.lport == PORT and r.lip in ("127.0.0.1", "0.0.0.0")
           for r in win_tcp.rows()):
        if app_alive(PORT):
            return None
        raise RuntimeError(f"端口 {PORT} 已被其他程序占用，请释放端口后重新打开。")
    try:
        service = server.serve(PORT, block=False)
    except OSError:
        if app_alive(PORT):
            return None
        raise RuntimeError(f"端口 {PORT} 已被其他程序占用，请释放端口后重新打开。") from None
    if not app_alive(PORT):
        service.shutdown()
        service.server_close()
        raise RuntimeError("本地服务未能正常响应，请重新打开 AppProxy。")
    threading.Thread(target=server.bootstrap, daemon=True).start()
    ensure_daemon()
    return service


def _browser(owns_service):
    if not webbrowser.open(URL):
        _message(f"无法打开默认浏览器，请在浏览器访问 {URL}")
    # 浏览器版没有控制台。最后一个标签关闭、轮询停止后释放端口。
    shutdown = runtime.listen("window")
    while owns_service and time.monotonic() - server.last_activity < 120:
        if runtime.kernel.WaitForSingleObject(shutdown, 1500) == 0:
            break


def open_in_browser() -> None:
    try:
        service = _start_service()
        try:
            _browser(bool(service))
        finally:
            if service:
                service.shutdown()
                service.server_close()
    except RuntimeError as exc:
        _message(str(exc))


def main(debug: bool = False) -> None:
    from app import paths
    try:
        service = _start_service()
    except RuntimeError as exc:
        _message(str(exc))
        return
    if not service:
        user = ctypes.windll.user32
        hwnd = user.FindWindowW(None, "AppProxy")
        if hwnd:
            if user.IsIconic(hwnd):
                user.ShowWindow(hwnd, 9)
            user.SetForegroundWindow(hwnd)
        else:
            _browser(False)
        return

    if getattr(sys, "frozen", False) and server.guard_status != "external":
        from app import autostart
        try:
            # 首次安装保持原行为。用户关闭后不再在每次启动时重写。
            if (not autostart.installed() and server.load_config().get("ui", {}).get("autostart", True)
                    and not autostart.registered()):
                autostart.enable()
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass

    closed = threading.Event()
    shutdown = runtime.listen("window")

    def wait_for_shutdown():
        if runtime.kernel.WaitForSingleObject(shutdown, -1) == 0 and not closed.is_set():
            window.destroy()


    def stop_service():
        if not closed.is_set():
            closed.set()
            service.shutdown()
            service.server_close()

    def check_paint():
        # 不能在卡死的 JS 线程上执行 evaluate_js 来判断同一线程是否卡死。
        if not server.painted.wait(12) and not closed.is_set():
            if _message("界面未完成绘制。是否用默认浏览器打开？请保持此窗口开启。", 0x24) == 6:
                _browser(False)

    try:
        import webview
        store = paths.data_dir() / "webview"
        store.mkdir(parents=True, exist_ok=True)
        window = webview.create_window("AppProxy", URL, width=1280, height=820,
                                       min_size=(820, 580), background_color="#F2F3F1")
        window.events.closing += stop_service
        threading.Thread(target=check_paint, daemon=True).start()
        threading.Thread(target=wait_for_shutdown, daemon=True).start()
        webview.start(debug=debug, private_mode=False, storage_path=str(store))
    except Exception:
        if not closed.is_set():
            server.painted.set()
            _browser(True)
    finally:
        stop_service()


if __name__ == "__main__":
    main()
