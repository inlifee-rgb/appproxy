"""本地 API 服务。

为什么不直接在 pywebview 里绑 JS 桥：
- 前端用 fetch 调 HTTP，浏览器里也能跑（可截图验证），迁 Tauri 时前端零改动，只换壳。
- 端口固定 127.0.0.1，不对外开放。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import psutil

from . import core, gemini, icons, runtime

from app import paths, autostart, outlets as om

ROOT = paths.resource_dir()
WEB = paths.web_dir()
CONFIG = paths.config_path()
PORT = 18105

_lock = threading.RLock()
last_activity = time.monotonic()
painted = threading.Event()
guard_status = "stopped"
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
        names = {a["exe"].lower() for a in cfg.get("apps", []) if a.get("exe")}
        if "gemini.exe" in names:
            names.update(("msedge.exe", "chrome.exe"))
        return names | core.WEB_HELPERS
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
    if not _snap["t"] or time.time() - _snap["t"] > 6:
        procs, conns = core.snapshot(_watched_names())
        _snap.update({"t": time.time(), "procs": procs, "conns": conns})
    return _snap["procs"], _snap["conns"]


def load_config() -> dict:
    with _lock:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
        if not isinstance(cfg, dict) or not all(isinstance(cfg.get(k), list) for k in ("apps", "outlets")):
            raise ValueError("配置必须包含应用和出口列表")
        changed = om.normalize(cfg)
        # 旧开关曾写入虚构的 follow。仅在唯一可用本地出口时恢复原有开启意图。
        if any(a.get("outlet") == "follow" for a in cfg["apps"]) and not outlet_by_id(cfg, "follow"):
            local = [o for o in cfg["outlets"] if om.is_local(o) and _reachable(o)]
            if len(local) == 1:
                for a in cfg["apps"]:
                    if a.get("enabled") and a.get("outlet") == "follow":
                        a["outlet"] = local[0]["id"]
                        changed = True
        if changed:
            paths.save_config(cfg)
        return paths.current_packages(cfg)


def bootstrap() -> None:
    cfg = load_config()
    found = []
    if not any(o.get("kind") == "manual" or _reachable(o) for o in cfg["outlets"]):
        found = core.autodetect_outlets()
    # 自动发现期间用户仍可操作。重新读取，保留直连、删除和刚保存的选择。
    with _lock:
        cfg = load_config()
        known = {o["id"] for o in cfg["outlets"]} | set(cfg.get("removedOutlets", []))
        added = [o for o in found if o["id"] not in known and not any(
            om.is_local(x) and x["port"] == o["port"] for x in cfg["outlets"])]
        cfg["outlets"] = added + cfg["outlets"]
        changed = bool(added)
        om.normalize(cfg)
        have = {a["id"]: a for a in cfg["apps"]}
        first = next((o["id"] for o in cfg["outlets"] if _reachable(o)), None)
        for aid, name, exe, candidates in core.APP_CANDIDATES:
            if aid in cfg.get("removedApps", []):
                continue
            path = next((core.expand(c) for c in candidates if Path(core.expand(c)).is_file()
                         and Path(c).name.lower() == exe.lower()), None)
            if not path or any((a.get("path") or "").lower() == path.lower() for a in cfg["apps"]):
                continue
            if aid in have:
                if not have[aid].get("path"):
                    have[aid]["path"] = path
                    changed = True
                continue
            cfg["apps"].append({"id": aid, "name": name, "exe": exe, "path": path,
                                "outlet": first, "enabled": bool(first)})
            changed = True
        if changed:
            paths.save_config(cfg)
            _snap["t"] = 0


def _reachable(o):
    host, port = om.probe_target(o)
    return _tcp_ok(port, host)


def outlet_by_id(cfg: dict, oid: str | None) -> dict | None:
    if not oid:
        return None
    return next((o for o in cfg["outlets"] if o["id"] == oid), None)


def build_state() -> dict:
    """前端一次拉全量：应用 + 出口 + 全局环境。"""
    cfg = load_config()
    procs_by_name, conns = snapshot_cached()
    master = cfg.get("ui", {}).get("master", True)
    apps = []
    outlets = []
    for o in cfg["outlets"]:
        eff = om.endpoint(o)
        tcp = _reachable(o)
        ready = not eff["viaRelay"] or bool(om.effective(cfg, o))
        outlets.append({
            "id": o["id"], "label": o.get("label") or o["host"], "type": o["type"],
            "host": o["host"], "port": o["port"], "tcp": tcp, "ok": tcp and ready,
            "addr": om.describe(o), "useHost": eff["host"], "usePort": eff["port"],
            "viaRelay": eff["viaRelay"], "relayReady": ready, "scheme": eff["scheme"],
        })
    for a in cfg["apps"]:
        procs = core.matching(a, procs_by_name.get(a["exe"].lower(), []))
        o = outlet_by_id(cfg, a.get("outlet")) if master and a.get("enabled") else None
        eff = om.endpoint(o) if o else {}
        host, port = eff.get("host", "127.0.0.1"), eff.get("port")
        path = a.get("path") or ""
        kind = core.inject_kind(path or a["exe"])
        web = kind == "gemini" and bool(port)
        native_count = len(procs)
        if web:
            browser = gemini.browser()
            args = gemini.command(browser, eff)
            candidates = procs_by_name.get(Path(browser).name.lower(), [])
            procs, _ = gemini.partition([p for p in candidates if Path(p.path) == Path(browser)])
        else:
            args = core.build_command(path or a["exe"], port, host, eff.get("scheme"))
        pids = [p.pid for p in procs]
        helpers = core.web_children(procs, procs_by_name)
        network_pids = pids + [p.pid for p in helpers]
        ev = core.evidence_from(conns, network_pids, port, host) if pids else None
        chromium = kind == "chromium" or web
        mains = core.main_processes(procs) if chromium else procs
        # 只传判断结果，不把现有进程命令行交给前端。
        manual = kind == "chromium" and not core.can_auto_restart(path)
        needs_restart = bool(port and chromium and args and not (ev and ev.to_port)
                             and (not manual or (ev and ev.direct)) and any(
            p.cmdline and args[1] not in p.args for p in mains))
        generic = kind in ("auto", "env", "jvm")
        if generic and port and pids and not ev.to_port:
            needs_restart = not core.launched_for(path, procs, f"{eff['scheme']}://{host}:{port}")
        engine = core.ENGINE_LABEL[kind]
        if kind == "auto":
            if any(p.exe.lower() == "msedgewebview2.exe" for p in helpers):
                engine = "WebView2 + 环境变量"
            elif any(p.exe.lower() == "qtwebengineprocess.exe" for p in helpers):
                engine = "Qt WebEngine + 环境变量"
        name = a["name"]
        if path and name.lower() == "claude" and a["exe"].lower() == "claude.exe":
            name = core.display_name(path)
        apps.append({
            "id": a["id"], "name": name, "exe": a["exe"], "path": path,
            "iconKey": icons.register(path),
            "enabled": bool(a.get("enabled")), "outlet": a.get("outlet"), "port": port,
            "engine": engine, "generic": generic, "helperCount": len(helpers),
            "webApp": web, "nativeCount": native_count if web else None,
            "needsRestart": needs_restart, "manualOnly": manual,
            "monitorOnly": kind == "hijack",
            "mainPids": [p.pid for p in mains],
            "procCount": len(pids), "pids": pids,
            "command": subprocess.list2cmdline(args),
            "evidence": asdict(ev) if ev else None,
        })
    startup = autostart.is_enabled()
    status = guard_status
    if getattr(sys, "frozen", False):
        if runtime.active("background"):
            status = "running"
        elif status == "running":
            status = "stopped"
    return {
        "apps": apps,
        "outlets": outlets,
        "env": env_flags(),
        "ui": {**cfg.get("ui", {}), "master": master, "autostart": startup,
               "otherStartup": bool(autostart.registered()) and not startup},
        "guard": status, "trayReady": runtime.active("tray"),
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
        if self.headers.get_content_type() != "application/json":
            raise ValueError("需要 JSON 请求")
        n = int(self.headers.get("Content-Length") or 0)
        if n < 1 or n > 65536:
            raise ValueError("请求长度无效")
        body = json.loads(self.rfile.read(n))
        if not isinstance(body, dict):
            raise ValueError("需要 JSON 对象")
        return body

    # -------------------------------------------------- 路由
    def _dispatch(self, handler):
        global last_activity
        try:
            host = self.headers.get("Host", "")
            allowed = {f"{name}:{self.server.server_port}" for name in ("127.0.0.1", "localhost")}
            if host not in allowed or self.headers.get("Origin") not in (None, "http://" + host):
                return self._json({"ok": False, "message": "仅支持本地界面访问"}, 403)
            last_activity = time.monotonic()
            return handler()
        except (ConnectionError, BrokenPipeError):
            pass
        except json.JSONDecodeError:
            self._json({"ok": False, "message": "JSON 格式错误，请检查配置后重试"}, 400)
        except ValueError as e:
            self._json({"ok": False, "message": str(e)}, 400)
        except (OSError, KeyError, TypeError, AttributeError, OverflowError) as e:
            self._json({"ok": False, "message": f"操作失败，请检查本地配置 ({type(e).__name__})"}, 500)

    def do_GET(self):
        self._dispatch(self._get)

    def _get(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        p = u.path
        try:
            _log_hit(p, self.headers.get("User-Agent", ""))
        except Exception:                              # noqa: BLE001
            pass

        if p == "/api/state":
            return self._json(build_state())
        if p.startswith("/api/icon/"):
            key = p.removeprefix("/api/icon/")
            data = icons.lookup(key)
            if data is None:
                self.send_response(204)
            else:
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, max-age=3600")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if data:
                self.wfile.write(data)
            return
        if p == "/api/probe":
            cfg = load_config()
            o = outlet_by_id(cfg, q.get("id", [""])[0])
            if not o:
                return self._json({"message": "找不到出口"}, 404)
            eff = om.effective(cfg, o)
            if not eff:
                return self._json({"message": "认证中转尚未就绪"}, 503)
            result = core.probe_port(eff["port"], host=eff["host"], scheme=eff["scheme"])
            _tcp_cache.pop(om.probe_target(o), None)
            return self._json(asdict(result))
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
            groups = {"running": core.running_candidates(have),
                      "installed": core.installed_candidates(have)}
            for candidates in groups.values():
                for item in candidates:
                    item["iconKey"] = icons.register(item["path"])
            return self._json(groups)

        if p == "/api/evidence":
            aid = q.get("appId", [""])[0]
            app = next((a for a in build_state()["apps"] if a["id"] == aid), None)
            if not app:
                return self._json({"error": "unknown app"}, 404)
            return self._json(app["evidence"] or asdict(core.ConnEvidence(0)))
        if p == "/favicon.ico":
            return self._file(WEB / "miao-cat.svg")
        if p in ("/", "/index.html"):
            return self._file(WEB / "index.html")
        # 静态资源
        rel = p.lstrip("/")
        target = (WEB / rel).resolve()
        if WEB.resolve() in target.parents or target == WEB.resolve():
            return self._file(target)
        return self._json({"error": "forbidden"}, 403)

    def do_POST(self):
        self._dispatch(self._post)

    def _post(self):
        u = urlparse(self.path)
        p = u.path
        body = self._body()

        if p == "/api/service/start":
            from app import shell
            with _lock:
                shell.ensure_daemon()
                return self._json({"ok": guard_status == "running", "message": "请检查现有守护状态"})

        if p == "/api/outlets/add":
            with _lock:
                return self._json(om.add(load_config(), body))

        if p == "/api/outlets/update":
            with _lock:
                return self._json(om.update(load_config(), body.get("id") or "", body))

        if p == "/api/outlets/remove":
            with _lock:
                return self._json(om.remove(load_config(), body.get("id") or ""))

        if p == "/api/ready":
            painted.set()
            return self._json({"ok": True})

        if p == "/api/settings":
            with _lock:
                cfg = load_config()
                ui = cfg.setdefault("ui", {})
                if "master" in body and isinstance(body["master"], bool):
                    ui["master"] = body["master"]
                elif body.get("probeIntervalMs") in (5000, 10000, 30000):
                    ui["probeIntervalMs"] = body["probeIntervalMs"]
                elif isinstance(body.get("autostart"), bool):
                    enabled = body["autostart"]
                    if not (autostart.enable() if enabled else autostart.disable()):
                        raise ValueError("无法写入开机启动设置")
                    ui["autostart"] = enabled
                else:
                    raise ValueError("设置值无效")
                paths.save_config(cfg)
            return self._json({"ok": True})

        if p in ("/api/launch", "/api/kill", "/api/outlet"):
            with _lock:
                cfg = load_config()
                a = next((x for x in cfg["apps"] if x["id"] == body.get("appId")), None)
                if not a:
                    return self._json({"ok": False, "message": "应用不存在"}, 404)
                if p == "/api/outlet":
                    oid = body.get("outlet")
                    if oid is not None and not outlet_by_id(cfg, oid):
                        raise ValueError("出口不存在，请重新选择")
                    a.update(outlet=oid, enabled=bool(oid))
                    paths.save_config(cfg)
                    return self._json({"ok": True})
            enabled = cfg.get("ui", {}).get("master", True) and a.get("enabled")
            if (p == "/api/launch" and "expectedOutlet" in body
                    and body["expectedOutlet"] != (a.get("outlet") if enabled else None)):
                raise ValueError("出口设置已变化，请刷新后重试")
            web = enabled and core.inject_kind(a.get("path") or a["exe"]) == "gemini"
            if web:
                if p != "/api/launch" or body.get("webApp") is not True:
                    raise ValueError("请在应用详情中打开独立网页版，原生客户端保持不变")
                o = outlet_by_id(cfg, a.get("outlet"))
                eff = om.effective(cfg, o) if o else None
                if not eff or not _reachable(o):
                    raise ValueError("出口不可用，请先检查代理")
                res = gemini.launch(eff)
                _snap["t"] = 0
                return self._json(asdict(res))
            if body.get("webApp"):
                raise ValueError("应用模式已变化，请刷新后重试")
            procs = core.matching(a)
            confirmed = body.get("pids", [])
            if (p == "/api/launch" and core.inject_kind(a.get("path") or a["exe"]) == "chromium"
                    and "mainPids" in body):
                procs = core.main_processes(procs)
                confirmed = body["mainPids"]
            if sorted(confirmed) != sorted(x.pid for x in procs):
                raise ValueError("运行状态已变化，请刷新后重试")
            if p == "/api/kill":
                if not procs:
                    raise ValueError("当前没有运行中的进程")
                killed = core.terminate_selected(procs)
                _snap["t"] = 0
                return self._json({"ok": len(killed) == len(procs), "killed": killed,
                                   "message": f"已结束 {len(killed)} / {len(procs)} 个进程"})
            eff = {}
            if enabled:
                o = outlet_by_id(cfg, a.get("outlet"))
                eff = om.effective(cfg, o) if o else None
                if not eff or not _reachable(o):
                    raise ValueError("出口不可用，原进程保持不变")
            res = core.launch_with_outlet(a.get("path") or "", eff.get("port"),
                                          host=eff.get("host", "127.0.0.1"),
                                          ptype=eff.get("scheme", "http"),
                                          kill_existing=bool(procs), expected=procs)
            _snap["t"] = 0
            return self._json(asdict(res))

        if p == "/api/update/apply":
            from app import update
            res = update.apply(body.get("url") or "")
            if res.get("ok"):
                from app import guard
                guard.request_exit()
                # 让批处理能替换文件：本进程稍后退出
                threading.Timer(0.8, lambda: os._exit(0)).start()
            return self._json(res)

        if p == "/api/apps/add":
            with _lock:
                cfg = load_config()
                path = (body.get("path") or "").strip().strip(chr(34))
                if not Path(path).is_absolute() or Path(path).suffix.lower() != ".exe" or not Path(path).is_file():
                    return self._json({"ok": False, "message": "exe 路径无效"})
                if Path(path).name.lower() == "appproxy.exe":
                    return self._json({"ok": False, "message": "无需添加 AppProxy 自身"})
                if any((a.get("path") or "").lower() == path.lower() for a in cfg["apps"]):
                    return self._json({"ok": False, "message": "已在列表中"})
                aid = Path(path).stem.lower().replace(" ", "-")
                base, n = aid, 2
                while any(a["id"] == aid for a in cfg["apps"]):
                    aid = f"{base}{n}"; n += 1
                chosen = None
                if core.inject_kind(path) != "hijack":
                    chosen = next((o["id"] for o in cfg["outlets"]
                                   if _reachable(o) and om.effective(cfg, o)), None)
                    if not chosen and len(cfg["outlets"]) == 1:
                        chosen = cfg["outlets"][0]["id"]
                cfg["apps"].append({
                    "id": aid,
                    "name": body.get("name") or Path(path).stem,
                    "exe": Path(path).name,
                    "path": path,
                    "outlet": chosen,
                    "enabled": bool(chosen),
                })
                paths.save_config(cfg)
                _snap["t"] = 0
            return self._json({"ok": True, "id": aid})

        if p == "/api/apps/remove":
            with _lock:
                cfg = load_config()
                aid = body.get("appId")
                before = len(cfg["apps"])
                cfg["apps"] = [a for a in cfg["apps"] if a["id"] != aid]
                if len(cfg["apps"]) == before:
                    return self._json({"ok": False, "message": "未找到"})
                cfg["removedApps"] = sorted(set(cfg.get("removedApps", [])) | {aid})
                paths.save_config(cfg)
                _snap["t"] = 0
            return self._json({"ok": True})

        return self._json({"error": "not found"}, 404)


def serve(port: int = PORT, block: bool = True):
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    if block:
        httpd.serve_forever()
    else:
        t = threading.Thread(target=httpd.serve_forever, args=(0.05,), daemon=True)
        t.start()
        return httpd


if __name__ == "__main__":
    print(f"AppProxy API on http://127.0.0.1:{PORT}/")
    serve()
