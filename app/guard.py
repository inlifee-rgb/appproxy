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

import json
import sys
import time
from datetime import datetime
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import core  # noqa: E402

from app import paths

ROOT = paths.resource_dir()
CONFIG = paths.config_path()
LOG = paths.log_path()

WINDOW = 10       # 只接管 10 秒内新起的进程
COOLDOWN = 45     # 同一应用接管冷却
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
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def main_procs(exe: str) -> list:
    """只看主进程：带 --type= 的是 renderer/gpu/utility，不算。"""
    out = []
    for p in core.find_processes(exe):
        if "--type=" not in p.cmdline:
            out.append(p)
    return out


def has_proxy_arg(cmdline: str, port: int) -> bool:
    return f"--proxy-server=http://127.0.0.1:{port}" in cmdline


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--once":
        return tick(once=True)
    log("守护启动 · 轮询 %.1fs · 接管窗口 %ds" % (INTERVAL, WINDOW))
    while True:
        try:
            tick()
        except Exception as e:                     # noqa: BLE001 守护不许死
            log(f"tick 异常（已忽略）：{e.__class__.__name__}: {e}")
        time.sleep(INTERVAL)


_last_take: dict[str, float] = {}


def tick(once: bool = False) -> int:
    cfg = load_config()
    now = time.time()
    acted = 0

    for app in cfg["apps"]:
        if not app.get("enabled") or not app.get("outlet"):
            continue
        outlet = next((o for o in cfg["outlets"] if o["id"] == app["outlet"]), None)
        if not outlet:
            continue
        port = outlet["port"]

        procs = main_procs(app.get("exe") or "")
        if not procs:
            continue
        # 已经带了参数 → 正常，什么都不做
        if all(has_proxy_arg(p.cmdline, port) for p in procs):
            continue
        # 只处理"刚起来"的，绝不碰在用的实例
        fresh = [p for p in procs if now - p.create_time <= WINDOW]
        if not fresh:
            continue
        if now - _last_take.get(app["id"], 0) < COOLDOWN:
            continue

        # fail-open：端口不通就不接管
        from app import outlets as om
        eff = om.effective(cfg, o) if o else None
        if not eff:
            log(f"{app['name']}：出口不可用，跳过接管（保持原样）")
            _last_take[app["id"]] = now
            continue
        thost, tport = om.probe_target(o)
        # 本地端口先探；远程出口直接试（探测超时会把接管拖慢）
        if thost in ("127.0.0.1", "localhost") and not core.probe_port(tport, timeout=2.0).tcp:
            log(f"{app['name']}：出口 {tport} 不可用，跳过接管（保持原样）")
            _last_take[app["id"]] = now
            continue

        path = app.get("path") or fresh[0].path
        log(f"{app['name']}：检测到裸启动 pid={fresh[0].pid} → 接管到 {eff['port']}")
        _last_take[app["id"]] = now
        res = core.launch_with_outlet(path, eff["port"],
                                      host=eff["host"], ptype=eff["scheme"])
        log(f"{app['name']}：{'已接管 pid=%s' % res.pids if res.ok else '接管失败 · ' + res.message}")
        acted += 1

    if once:
        return acted
    return acted


if __name__ == "__main__":
    raise SystemExit(main())
