"""常驻守护：发现目标应用"裸启动"就接管。

无感的定义：你像平常一样打开它，不用记得点任何东西。

做法：轮询进程表，发现目标应用的主进程刚起来、且命令行里没有代理参数，
就带参数重启它。用户视角只是"启动稍慢一点"。

安全边界（必须遵守）：
- 只接管 create_time 在 WINDOW 秒内新起的进程，绝不碰你已经在用的实例
- 同一应用 COOLDOWN 秒内只接管一次，避免失败时反复杀
- 出口端口不通时**不接管**（fail-open：宁可直连，也不能让你断网）
- 只杀"主进程"（命令行不含 --type=），子进程随主进程一起走
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import sys
import time
from datetime import datetime
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import core  # noqa: E402

from app import paths

ROOT = paths.resource_dir()
CONFIG = paths.config_path()
LOG = paths.log_path()

WINDOW = 10       # 只接管 10 秒内新起的进程
COOLDOWN = 45     # 同一应用接管冷却
STARTED = time.time()
INTERVAL = 1.0    # 轮询间隔


def log(msg: str) -> None:
    line = f"[{datetime.now():%H:%M:%S}] {msg}"
    print(line, flush=True)
    try:
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def load_config() -> dict:
    for attempt in range(6):
        try:
            return paths.current_packages(json.loads(CONFIG.read_text(encoding="utf-8-sig")))
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.03)


def _name():
    return "Local\\AppProxy-" + hashlib.sha256(str(CONFIG).lower().encode()).hexdigest()[:20]


def request_exit():
    kernel = ctypes.windll.kernel32
    kernel.OpenEventW.restype = ctypes.c_void_p
    handle = kernel.OpenEventW(2, False, _name() + "-stop")
    if handle:
        kernel.SetEvent(ctypes.c_void_p(handle))
        kernel.CloseHandle(ctypes.c_void_p(handle))


def main() -> int:
    # 同一个配置只运行一份守护，包含 --tray 和 --daemon 两种入口。
    name = _name()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    mutex = kernel.CreateMutexW(None, False, name)
    if not mutex or ctypes.get_last_error() == 183:
        return 0
    kernel.CreateEventW.restype = ctypes.c_void_p
    stop = ctypes.c_void_p(kernel.CreateEventW(None, True, False, name + "-stop"))
    if "--once" in sys.argv:
        return tick(once=True)
    from app import runtime, tray
    local_stop = runtime.listen("background")
    icon = None
    menu_stamp = None
    try:
        icon = tray.start()
    except Exception as exc:
        log(f"托盘启动失败：{type(exc).__name__}")
    log("守护启动 · 轮询 %.1fs · 接管窗口 %ds" % (INTERVAL, WINDOW))
    try:
        while kernel.WaitForSingleObject(local_stop, 0) != 0:
            try:
                tick()
                if icon and menu_stamp != (stamp := CONFIG.stat().st_mtime_ns):
                    icon.menu = tray.menu(tray.proxy_apps(load_config()))
                    menu_stamp = stamp
            except Exception as e:
                log(f"tick 异常（已忽略）：{e.__class__.__name__}: {e}")
            if kernel.WaitForSingleObject(stop, int(1000 * INTERVAL)) == 0:
                break
    finally:
        if icon:
            icon.stop()
    return 0


_last_take: dict[str, float] = {}


def tick(once: bool = False) -> int:
    cfg = load_config()
    from app import outlets as om, relay
    import socket
    relay.sync(cfg)
    if not cfg.get("ui", {}).get("master", True):
        return 0
    acted = 0
    for app in cfg["apps"]:
        if not app.get("enabled") or not app.get("outlet") or not app.get("path"):
            continue
        # Python / JVM 可能是用户的工作进程，不能靠命令行判断环境变量。
        if not core.can_auto_restart(app["path"]):
            continue
        outlet = next((o for o in cfg["outlets"] if o["id"] == app["outlet"]), None)
        if not outlet:
            continue
        procs = core.main_processes(core.matching(app))
        if len(procs) != 1:
            continue
        p = procs[0]
        now = time.time()
        if (p.create_time < STARTED or not p.cmdline or "--proxy-server" in p.cmdline or "--no-proxy-server" in p.cmdline
                or "--user-data-dir" in p.cmdline or not 0 <= now - p.create_time <= WINDOW
                or now - _last_take.get(app["id"], 0) < COOLDOWN):
            continue
        eff = om.effective(cfg, outlet)
        if not eff:
            continue
        try:
            with socket.create_connection(om.probe_target(outlet), timeout=0.6):
                pass
        except OSError:
            continue
        if time.time() - p.create_time > WINDOW:
            continue
        _last_take[app["id"]] = now
        res = core.launch_with_outlet(app["path"], eff["port"], host=eff["host"],
                                      ptype=eff["scheme"], kill_existing=True,
                                      expected=[p], args=p.args)
        log(f"{app['name']}：{res.message}")
        acted += int(res.ok)
    return acted


if __name__ == "__main__":
    raise SystemExit(main())
