"""本地 API 服务。

为什么不直接在 pywebview 里绑 JS 桥：
- 前端用 fetch 调 HTTP，浏览器里也能跑（可截图验证），迁 Tauri 时前端零改动，只换壳。
- 端口固定 127.0.0.1，不对外开放。
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import psutil

from . import core

from app import paths

ROOT = paths.resource_dir()
WEB = paths.web_dir()
CONFIG = paths.config_path()
PORT = 18105

_lock = threading.Lock()
_hits: list = []          # 最近请求（诊断"页面到底有没有加载"）


def _log_hit(path: str, ua: str = "") -> None:
    _hits.append({"t": round(time.time(), 1), "path": path,
                  "ua": (ua or "")[:48]})
    if len(_hits) > 60:
        del _hits[:-60]
_snap = {"t": 0.0, "procs": {}, "conns": []}
_warm_started = False


def _watched_names() -> set[str]:
    try:
        cfg = load_config()
        return {(a.get("exe") or "").lower() for a in cfg.get("apps", []) if a.get("exe")}
    except Exception:                                  # noqa: BLE001
        return set()


def _warm_loop(interval: float = 2.0) -> None:
    """后台常驻快照。

    Windows 上一次全表扫描要 3 秒（418 条连接），同步做会让每个请求都卡 3 秒。
    改成后台每 4 秒刷新一次，请求只读缓存 ⇒ 响应 <50ms。
    """
    while True:
        try:
            procs, conns = core.snapshot(_watched_names())
            _snap.update({"t": time.time(), "procs": procs, "conns": conns})
        except Exception:                              # noqa: BLE001 预热线程不许死
            pass
        time.sleep(interval)


def start_warm() -> None:
    global _warm_started
    if _warm_started:
        return
    _warm_started = True
    threading.Thread(target=_warm_loop, daemon=True).start()


def snapshot_cached():
    """优先读缓存；缓存还没就绪时才同步扫一次。"""
    start_warm()
    if not _snap["procs"]:
        procs, conns = core.snapshot(_watched_names())
        _snap.update({"t": time.time(), "procs": procs, "conns": conns})
    return _snap["procs"], _snap["conns"]


def load_config() -> dict:
    with CONFIG.open(encoding="utf-8") as f:
        cfg = json.load(f)
    from app import outlets as om
    if om.normalize(cfg):                     # 旧配置补 host / type / user / pass / kind
        save_config(cfg)
    return cfg


def bootstrap() -> None:
    """首次/换机器运行时的自动配置：朋友不需要填任何东西。

    - 出口：若所有端口都不通，扫本机常见代理端口，把能出网的写进配置
    - 应用：把本机实际装了的常见应用列出来（路径找得到才算）
    """
    cfg = load_config()
    changed = False

    from app import outlets as om
    manual = [o for o in cfg.get("outlets", []) if o.get("kind") == "manual"]
    usable = [o for o in cfg.get("outlets", [])
              if _tcp_ok(om.probe_target(o)[1], om.probe_target(o)[0])]
    # 手动加的出口（住宅代理等）永远不覆盖；只在池子里根本没有可用本地端口时才自动发现
    if not usable and not manual:
        found = core.autodetect_outlets()
        if found:
            kept = [o for o in cfg.get("outlets", [])
                    if o["port"] not in {f["port"] for f in found}]
            cfg["outlets"] = found + kept
            changed = True

    have = {a["id"]: a for a in cfg.get("apps", [])}
    for aid, name, exe, cands in core.APP_CANDIDATES:
        if aid in have:
            # 已有但路径是空的（换机器/重装），补全
            if not have[aid].get("path"):
                p = next((core.expand(c) for c in cands if Path(core.expand(c)).exists()), None)
                if p:
                    have[aid]["path"] = p
                    changed = True
            continue
        p = next((core.expand(c) for c in cands if Path(core.expand(c)).exists()), None)
        if not p:
            continue
        cfg["apps"].append({"id": aid, "name": name, "exe": exe, "path": p,
                            "outlet": None, "enabled": False})
        changed = True

    # 开箱即用：有可用出口就把发现的应用直接挂上，朋友打开就能看到"已生效"
    if cfg.get("apps"):
        usable = [o for o in cfg.get("outlets", []) if _tcp_ok(o["port"])]
        if usable:
            first = usable[0]["id"]
            for a in cfg["apps"]:
                if not a.get("outlet"):
                    a["outlet"] = first
                    a["enabled"] = True
                    changed = True

    if changed:
        save_config(cfg)


def save_config(cfg: dict) -> None:
    with CONFIG.open("w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def outlet_by_id(cfg: dict, oid: str | None) -> dict | None:
    if not oid:
        return None
    return next((o for o in cfg["outlets"] if o["id"] == oid), None)


def build_state() -> dict:
    """前端一次拉全量：应用 + 出口 + 全局环境。"""
    cfg = load_config()
    procs_by_name, conns = snapshot_cached()
    apps = []
    for a in cfg["apps"]:
        procs = procs_by_name.get((a.get("exe") or "").lower(), [])
        o = outlet_by_id(cfg, a.get("outlet"))
        port = o["port"] if o else None
        ev = core.evidence_from(conns, [p.pid for p in procs], port) if procs else None
        apps.append({
            "id": a["id"],
            "name": a["name"],
            "exe": a["exe"],
            "path": a.get("path") or (procs[0].path if procs else ""),
            "enabled": bool(a.get("enabled")),
            "outlet": a.get("outlet"),
            "port": port,
            "engine": core.ENGINE_LABEL.get(core.inject_kind(a.get("exe") or ""), "未知"),
            "procCount": len(procs),
            "pids": [p.pid for p in procs],
            "command": " ".join(core.build_command(
                a.get("path") or (procs[0].path if procs else a.get("exe") or ""), port)),
            "evidence": asdict(ev) if ev else None,
        })
    # 出口：只做 TCP 快探，延迟另由 /api/probe 触发，避免每次刷新都打外网
    from app import outlets as outlets_mod
    outlets = []
    for o in cfg["outlets"]:
        host, pport = outlets_mod.probe_target(o)
        eff = outlets_mod.effective(cfg, o)
        outlets.append({
            **o,
            "ok": _tcp_ok(pport, host),
            "tcp": _tcp_ok(pport, host),
            "addr": outlets_mod.describe(o),
            "useHost": (eff or {}).get("host"),
            "usePort": (eff or {}).get("port"),
            "viaRelay": (eff or {}).get("viaRelay", False),
            "scheme": (eff or {}).get("scheme"),
        })
    return {
        "apps": apps,
        "outlets": outlets,
        "env": env_flags(),
        "ui": cfg.get("ui", {}),
        "apiPort": PORT,
        "version": core_version(),
    }


def core_version() -> str:
    try:
        from app import update
        return update.APP_VERSION
    except Exception:                                  # noqa: BLE001
        return "0.0.0"


_tcp_cache: dict[tuple, tuple[float, bool]] = {}


def _tcp_ok(port: int, host: str = "127.0.0.1", ttl: float = 10.0) -> bool:
    """带缓存的端口探测。

    未监听的端口每次要等满超时（4 个出口里 3 个是死的 ⇒ 每次 1.8 秒），
    所以这里既降超时又缓存，避免每次刷新都重付这笔账。
    """
    import socket
    now = time.time()
    key = (host, port)
    hit = _tcp_cache.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        with socket.create_connection((host, port), timeout=0.2):
            ok = True
    except OSError:
        ok = False
    _tcp_cache[key] = (now, ok)
    return ok


def env_flags() -> dict:
    """三个必须一直可见的事实：内核、TUN、系统代理。"""
    kernel = None
    for p in psutil.process_iter(["name"]):
        n = (p.info.get("name") or "").lower()
        if n in ("verge-mihomo.exe", "mihomo.exe", "clash.exe", "clash-win64.exe"):
            kernel = p.info["name"]
            break
    return {
        "kernel": kernel,
        "tun": _tun_enabled(),
        "systemProxy": _sys_proxy_enabled(),
    }


def _tun_enabled() -> bool:
    """TUN = 存在 mihomo 的虚拟网卡。"""
    try:
        for name in psutil.net_if_addrs():
            if "mihomo" in name.lower() or "clash" in name.lower() or "utun" in name.lower():
                return True
    except Exception:                     # noqa: BLE001
        pass
    return False


def _sys_proxy_enabled() -> bool:
    """读注册表 Internet Settings 的 ProxyEnable。"""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        val, _ = winreg.QueryValueEx(key, "ProxyEnable")
        return bool(val)
    except OSError:
        return False


class Handler(BaseHTTPRequestHandler):
    server_version = "AppProxy/0.1"

    def log_message(self, fmt, *args):     # 静默，避免刷屏
        pass

    # -------------------------------------------------- 工具
    def _json(self, obj, code: int = 200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: Path):
        if not path.exists() or not path.is_file():
            self._json({"error": "not found"}, 404)
            return
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".svg": "image/svg+xml",
        }.get(path.suffix.lower(), "application/octet-stream")
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except ValueError:
            return {}

    # -------------------------------------------------- 路由
    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        p = u.path
        try:
            _log_hit(p, self.headers.get("User-Agent", ""))
        except Exception:                              # noqa: BLE001
            pass

        if p == "/api/state":
            return self._json(build_state())
        if p == "/api/probe":
            port = int(q.get("port", ["7897"])[0])
            return self._json(asdict(core.probe_port(port)))
        if p == "/api/hits":
            return self._json({"hits": _hits[-30:]})

        if p == "/api/ping":
            return self._json({"ok": True, "app": "appproxy", "version": core_version()})

        if p == "/api/update":
            from app import update
            return self._json(update.check())

        if p == "/api/candidates":
            cfg = load_config()
            have = {(a.get("path") or "").lower() for a in cfg.get("apps", []) if a.get("path")}
            return self._json({
                "running": core.running_candidates(have),
                "installed": core.installed_candidates(have),
            })

        if p == "/api/evidence":
            aid = q.get("appId", [""])[0]
            cfg = load_config()
            a = next((x for x in cfg["apps"] if x["id"] == aid), None)
            if not a:
                return self._json({"error": "unknown app"}, 404)
            procs = core.find_processes(a["exe"])
            o = outlet_by_id(cfg, a.get("outlet"))
            return self._json(asdict(core.connections_for_pids(
                [x.pid for x in procs], o["port"] if o else None)))
        if p in ("/", "/index.html"):
            return self._file(WEB / "index.html")
        # 静态资源
        rel = p.lstrip("/")
        target = (WEB / rel).resolve()
        if WEB.resolve() in target.parents or target == WEB.resolve():
            return self._file(target)
        return self._json({"error": "forbidden"}, 403)

    def do_POST(self):
        u = urlparse(self.path)
        p = u.path
        body = self._body()

        if p == "/api/outlets/add":
            with _lock:
                from app import outlets as om
                return self._json(om.add(load_config(), body))

        if p == "/api/outlets/update":
            with _lock:
                from app import outlets as om
                return self._json(om.update(load_config(), body.get("id") or "", body))

        if p == "/api/outlets/remove":
            with _lock:
                from app import outlets as om
                return self._json(om.remove(load_config(), body.get("id") or ""))

        if p == "/api/launch":
            with _lock:
                cfg = load_config()
                a = next((x for x in cfg["apps"] if x["id"] == body.get("appId")), None)
                if not a:
                    return self._json({"ok": False, "message": "unknown app"}, 404)
                o = outlet_by_id(cfg, body.get("outlet") or a.get("outlet"))
                path = a.get("path") or (core.find_processes(a["exe"]) or [None])[0]
                path = path.path if hasattr(path, "path") else (a.get("path") or "")
                if not path:
                    return self._json({"ok": False, "message": "未配置 exe 路径"})
                from app import outlets as om
                eff = om.effective(cfg, o) if o else None
                res = core.launch_with_outlet(
                    path, (eff or {}).get("port"),
                    host=(eff or {}).get("host", "127.0.0.1"),
                    ptype=(eff or {}).get("scheme", "http"))
                return self._json(asdict(res))

        if p == "/api/outlet":
            with _lock:
                cfg = load_config()
                a = next((x for x in cfg["apps"] if x["id"] == body.get("appId")), None)
                if not a:
                    return self._json({"ok": False}, 404)
                a["outlet"] = body.get("outlet")
                a["enabled"] = bool(body.get("outlet"))
                save_config(cfg)
            return self._json({"ok": True})

        if p == "/api/kill":
            with _lock:
                cfg = load_config()
                a = next((x for x in cfg["apps"] if x["id"] == body.get("appId")), None)
                if not a:
                    return self._json({"ok": False}, 404)
                killed = []
                for proc in core.find_processes(a["exe"]):
                    try:
                        psutil.Process(proc.pid).terminate()
                        killed.append(proc.pid)
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
            return self._json({"ok": True, "killed": killed})

        if p == "/api/update/apply":
            from app import update
            res = update.apply(body.get("url") or "")
            if res.get("ok"):
                # 让批处理能替换文件：本进程稍后退出
                threading.Timer(0.8, lambda: os._exit(0)).start()
            return self._json(res)

        if p == "/api/apps/add":
            with _lock:
                cfg = load_config()
                path = (body.get("path") or "").strip()
                if not path or not Path(path).exists():
                    return self._json({"ok": False, "message": "exe 路径无效"})
                if any((a.get("path") or "").lower() == path.lower() for a in cfg["apps"]):
                    return self._json({"ok": False, "message": "已在列表中"})
                aid = Path(path).stem.lower().replace(" ", "-")
                base, n = aid, 2
                while any(a["id"] == aid for a in cfg["apps"]):
                    aid = f"{base}{n}"; n += 1
                usable = [o for o in cfg.get("outlets", []) if _tcp_ok(o["port"])]
                cfg["apps"].append({
                    "id": aid,
                    "name": body.get("name") or Path(path).stem,
                    "exe": Path(path).name,
                    "path": path,
                    "outlet": usable[0]["id"] if usable else None,
                    "enabled": bool(usable),
                })
                save_config(cfg)
            return self._json({"ok": True, "id": aid})

        if p == "/api/apps/remove":
            with _lock:
                cfg = load_config()
                aid = body.get("appId")
                before = len(cfg["apps"])
                cfg["apps"] = [a for a in cfg["apps"] if a["id"] != aid]
                if len(cfg["apps"]) == before:
                    return self._json({"ok": False, "message": "未找到"})
                save_config(cfg)
            return self._json({"ok": True})

        return self._json({"error": "not found"}, 404)


def serve(port: int = PORT, block: bool = True):
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    if block:
        httpd.serve_forever()
    else:
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        return httpd


if __name__ == "__main__":
    print(f"AppProxy API on http://127.0.0.1:{PORT}/")
    serve()
