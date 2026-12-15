"""AppProxy 内核：进程识别 / 出口探测 / 连接取证 / 注入启动。

设计约束（来自实际需求）：
- 不依赖 Clash 的系统代理或 TUN。工具只把指定 exe 的流量指向一个本地端口。
- 端口是主键：出口 = 127.0.0.1:<port>，节点名只是标签。
- 注入方式按 exe 类型选：Chromium/Electron → --proxy-server；CLI → 环境变量。
- 所有结论都要能被复核：任何"已生效"都必须给出该 PID 实际连接指向端口的证据。
"""
from __future__ import annotations

import json
import hashlib
import os
import socket
import subprocess
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Iterable

import psutil

try:
    import winreg
except ImportError:                       # 非 Windows 平台占位
    winreg = None  # type: ignore

# ---------------------------------------------------------------- 出口与注入

INJECT_FLAGS = {
    # exe 名（小写）→ 注入类型
    "antigravity.exe": "chromium",
    "gemini.exe": "gemini",
    "chrome.exe": "chromium",
    "msedge.exe": "chromium",
    "cursor.exe": "chromium",
    "code.exe": "chromium",
    "discord.exe": "chromium",
    "telegram.exe": "chromium",
    "slack.exe": "chromium",
    "codex.exe": "chromium",
    "python.exe": "env",
    "pythonw.exe": "env",
    "node.exe": "env",
    "java.exe": "jvm",
}

ENGINE_LABEL = {
    "chromium": "--proxy-server",
    "gemini": "官方网页版",
    "env": "环境变量",
    "jvm": "JVM 参数",
    "auto": "通用代理",
    "hijack": "仅检测连接",
}


def inject_kind(exe_name: str) -> str:
    path = Path(exe_name)
    name = path.name.lower()
    # 例外优先。Gemini 虽有 Electron 资源，但会拒绝网络覆盖参数。
    if name in INJECT_FLAGS:
        return INJECT_FLAGS[name]
    if (path.is_absolute() and not path.drive.startswith("\\\\")
            and path.suffix.lower() == ".exe"
            and not name.endswith(("helper.exe", "launcher.exe", "updater.exe", "crashpadhandler.exe"))
            and ((path.parent / "resources" / "app.asar").is_file()
                 or (path.parent / "resources" / "app" / "package.json").is_file())
            and (path.parent / "resources.pak").is_file()
            and (path.parent / "icudtl.dat").is_file()):
        return "chromium"
    if name == "claude.exe":
        return "env"
    if (path.suffix.lower() != ".exe" or path.drive.startswith("\\\\")
            or name in _SKIP_NAMES or name in WEB_HELPERS
            or name.endswith(("helper.exe", "updater.exe", "crashpadhandler.exe", "uninstall.exe"))
            or path.is_relative_to(os.environ.get("WINDIR", r"C:\Windows"))):
        return "hijack"
    return "auto"


def can_auto_restart(path: str) -> bool:
    # 自动重启仅限明确支持的程序，通用启动不能结束新发现的工作进程。
    name = Path(path).name.lower()
    if name in ("chatgpt.exe", "codex.exe"):
        return False
    return (name == "claude.exe" or name in INJECT_FLAGS) and inject_kind(path) == "chromium"


def build_command(exe_path: str, port: int | None,
                  host: str = "127.0.0.1", ptype: str = "http") -> list[str]:
    """返回实际要执行的命令行。界面写的必须和这里完全一致。"""
    kind = inject_kind(exe_path)
    scheme = "socks5" if ptype == "socks5" else "http"
    if port is None or kind == "hijack":
        return [exe_path]
    if kind == "chromium":
        return [exe_path, f"--proxy-server={scheme}://{host}:{port}"]
    if kind == "jvm":
        if scheme == "socks5":
            return [exe_path, f"-DsocksProxyHost={host}", f"-DsocksProxyPort={port}"]
        return [
            exe_path,
            f"-Dhttp.proxyHost={host}", f"-Dhttp.proxyPort={port}",
            f"-Dhttps.proxyHost={host}", f"-Dhttps.proxyPort={port}",
        ]
    return [exe_path]


def build_env(port: int | None, host: str = "127.0.0.1", ptype: str = "http",
              *, embedded: bool = False) -> dict[str, str]:
    env = dict(os.environ)
    if port is None:
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                  "http_proxy", "https_proxy", "all_proxy"):
            env.pop(k, None)
        return env
    url = f"{'socks5' if ptype == 'socks5' else 'http'}://{host}:{port}"
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
              "http_proxy", "https_proxy", "all_proxy"):
        env[k] = url
    if embedded:
        # 只传给目标应用的进程树，不给未知 exe 拼接可能不支持的命令行参数。
        for key in ("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "QTWEBENGINE_CHROMIUM_FLAGS"):
            flags = env.get(key, "")
            env[key] = (flags + " --proxy-server=" + url).strip()
    return env


# ---------------------------------------------------------------- 进程

@dataclass
class ProcInfo:
    pid: int
    exe: str
    path: str
    cmdline: str
    create_time: float
    args: tuple[str, ...] = ()
    ppid: int = 0


WEB_HELPERS = {"msedgewebview2.exe", "qtwebengineprocess.exe", "cefsharp.browsersubprocess.exe"}


def web_children(roots: list[ProcInfo], snapshot: dict[str, list[ProcInfo]]) -> list[ProcInfo]:
    """仅用于统计。只沿已知内嵌浏览器的父子链，排除无关窗口和复用的 PID。"""
    if not roots:
        return []
    children = {}
    for name in WEB_HELPERS:
        for p in snapshot.get(name, []):
            children.setdefault(p.ppid, []).append(p)
    seen = {p.pid for p in roots}
    queue = roots.copy()
    result = []
    while queue:
        parent = queue.pop()
        for p in children.get(parent.pid, []):
            if p.pid not in seen and 0 < parent.create_time <= p.create_time:
                seen.add(p.pid)
                queue.append(p)
                result.append(p)
    return result


def _parent_map():
    # Windows 下逐个 p.ppid() 每次都会重新枚举整张进程表。
    query = getattr(psutil, "_ppid_map", None)
    return query() if os.name == "nt" and query else None


def find_processes(exe_name: str) -> list[ProcInfo]:
    """按 exe 名找进程，返回带路径与启动命令的清单。"""
    want = exe_name.lower()
    parents = _parent_map()
    out: list[ProcInfo] = []
    for p in psutil.process_iter(["pid", "name"]):
        try:
            info = p.info
            name = (info.get("name") or "").lower()
            if name != want:
                continue
            with p.oneshot():
                attrs = ["pid", "name", "exe", "cmdline", "create_time"]
                info = p.as_dict(attrs=attrs)
                info["ppid"] = parents.get(p.pid) if parents is not None else p.ppid()
            out.append(ProcInfo(
                pid=info["pid"], ppid=info.get("ppid") or 0,
                exe=info.get("name") or exe_name,
                path=info.get("exe") or "",
                cmdline=" ".join(info.get("cmdline") or []),
                create_time=info.get("create_time") or 0.0,
                args=tuple((info.get("cmdline") or [])[1:]),
            ))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return sorted(out, key=lambda x: x.create_time)


# ---------------------------------------------------------------- 出口探测

@dataclass
class OutletProbe:
    port: int
    tcp: bool = False          # 端口是否监听
    http: bool = False         # 经它能否访问外网
    ms: int | None = None      # 延迟
    egress_ip: str | None = None
    error: str | None = None
    checked_at: float = 0.0


def probe_port(port: int, timeout: float = 4.0, tcp_timeout: float = 1.2,
               host: str = "127.0.0.1", scheme: str = "http") -> OutletProbe:
    """两级探测：先 TCP 是否监听，再经它访问外网并取出口 IP。

    「端口通」不等于「应用已生效」——这里只证明通道可用。
    """
    r = OutletProbe(port=port, checked_at=time.time())
    # 1) TCP
    try:
        with socket.create_connection((host, port), timeout=tcp_timeout):
            r.tcp = True
    except OSError as e:
        r.error = f"端口未监听：{e.__class__.__name__}"
        return r
    # 2) HTTP over proxy
    try:
        import requests
        proxy = f"{scheme}://{host}:{port}"
        t0 = time.perf_counter()
        resp = requests.get(
            "https://api.ipify.org?format=json",
            proxies={"http": proxy, "https": proxy},
            timeout=timeout,
        )
        r.ms = int((time.perf_counter() - t0) * 1000)
        if resp.ok:
            r.http = True
            try:
                r.egress_ip = resp.json().get("ip")
            except ValueError:
                r.egress_ip = resp.text.strip()[:64]
        else:
            r.error = f"HTTP {resp.status_code}"
    except Exception as e:                      # noqa: BLE001 网络异常要全收
        r.error = f"{e.__class__.__name__}: {str(e)[:80]}"
    return r


def local_egress_ip(timeout: float = 4.0) -> str | None:
    """不经代理的真实出口 IP，用于和代理出口对比（有没有真的走代理）。"""
    try:
        import requests
        return requests.get("https://api.ipify.org?format=json", timeout=timeout).json().get("ip")
    except Exception:                            # noqa: BLE001
        return None


# ---------------------------------------------------------------- 连接取证

@dataclass
class ConnEvidence:
    pid: int
    total: int = 0
    to_port: int = 0           # 指向目标端口的连接数
    direct: int = 0            # 直接连外网（泄漏）
    remote_ports: dict[int, int] = field(default_factory=dict)
    sample: list[str] = field(default_factory=list)


def connections_for_pids(pids: Iterable[int], port: int | None) -> ConnEvidence:
    """统计这些 PID 的实际 TCP 连接走向。

    这是「到底有没有生效」的唯一硬证据：
    Chromium 系挂了 --proxy-server 之后，出站连接的目标应是本地端口。
    """
    from app import win_tcp
    return evidence_from(win_tcp.rows(), pids, port)


# ---------------------------------------------------------------- 启动/重启

@dataclass
class LaunchResult:
    ok: bool
    pids: list[int] = field(default_factory=list)
    command: str = ""
    message: str = ""


def matching(app: dict, processes=None) -> list[ProcInfo]:
    path = app.get("path")
    if processes is None:
        processes = find_processes(app["exe"])
    result = [p for p in processes if path and p.path and Path(p.path) == Path(path)]
    if Path(path or "").name.lower() in ("msedge.exe", "chrome.exe"):
        from app import gemini
        return gemini.partition(result)[1]
    return result


def main_processes(processes: list[ProcInfo]) -> list[ProcInfo]:
    """Chromium 的 GPU、网络服务和渲染进程会随时增减，不能把它们当作新主实例。"""
    return [p for p in processes if not any(
        arg.startswith("--type=") for arg in (p.args or p.cmdline.split()))]


def terminate_selected(processes: list[ProcInfo]) -> list[int]:
    killed = []
    for p in processes:
        try:
            target = psutil.Process(p.pid)
            if (p.pid != os.getpid() and target.create_time() == p.create_time
                    and p.path and Path(target.exe()) == Path(p.path)):
                target.terminate()
                killed.append(p.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return killed


def _launch_record(path: str) -> Path:
    from app import paths
    key = hashlib.sha256(os.path.normcase(path).encode()).hexdigest()[:24]
    return paths.data_dir() / ("launch-" + key + ".json")


def launched_for(path: str, procs: list[ProcInfo], url: str) -> bool:
    # 托盘和面板共享启动记录，只用于建议是否重启，不能作为代理生效的证据。
    try:
        record = json.loads(_launch_record(path).read_text(encoding="utf-8"))
        return any(record == [p.pid, p.create_time, url] for p in procs)
    except (OSError, ValueError):
        return False


def launch_with_outlet(exe_path: str, port: int | None, kill_existing: bool = False,
                       host: str = "127.0.0.1", ptype: str = "http",
                       expected: list[ProcInfo] | None = None,
                       args: tuple[str, ...] = ()) -> LaunchResult:
    """仅重启调用方已核实的进程。检查后新出现的同名程序不在范围内。"""
    path = Path(exe_path)
    if not path.is_file() or path.suffix.lower() != ".exe":
        return LaunchResult(False, message="请确认程序路径仍有效")
    kind = inject_kind(exe_path)
    if port and kind == "gemini":
        return LaunchResult(False, message="Gemini 客户端拒绝代理参数，请使用独立网页版")
    if port and kind == "hijack":
        return LaunchResult(False, message="暂不支持此应用的代理参数，请选择直连")
    app = {"path": exe_path, "exe": path.name}
    chromium = kind == "chromium"

    def instances():
        procs = matching(app)
        return main_processes(procs) if chromium else procs

    before = instances()
    if before:
        confirmed = {(p.pid, p.create_time) for p in expected or []}
        if not kill_existing:
            return LaunchResult(False, message="应用已运行，请先退出，或在 AppProxy 中确认重启")
        if any((p.pid, p.create_time) not in confirmed for p in before):
            return LaunchResult(False, message="运行状态已变化，请刷新后确认重启")
        terminate_selected(before)
        deadline = time.monotonic() + 5
        while instances():
            if time.monotonic() >= deadline:
                return LaunchResult(False, message="原进程未退出，已取消启动")
            time.sleep(0.15)
    cmd = build_command(exe_path, port, host, ptype)
    try:
        env = build_env(port, host, ptype, embedded=kind == "auto")
        child = subprocess.Popen([*cmd, *args], env=env,
                                 cwd=str(path.parent), creationflags=0x08000000)
    except OSError as e:
        return LaunchResult(False, message=f"启动失败：{e}")
    try:
        child.wait(timeout=0.35)
        pids = [p.pid for p in instances()]
    except subprocess.TimeoutExpired:
        import threading
        threading.Thread(target=child.wait, daemon=True).start()
        pids = [child.pid]
    if port and kind in ("auto", "env", "jvm") and child.pid in pids:
        try:
            stamp = psutil.Process(child.pid).create_time()
            _launch_record(exe_path).write_text(json.dumps([child.pid, stamp, env["HTTP_PROXY"]]),
                                                encoding="utf-8")
        except (psutil.Error, OSError):
            pass
    return LaunchResult(bool(pids), pids=pids, command=subprocess.list2cmdline(cmd),
                        message="已启动，请核对连接" if pids else "程序启动后已退出")


def self_check(port: int, exe_name: str) -> dict[str, Any]:
    procs = find_processes(exe_name)
    pr = probe_port(port)
    ev = connections_for_pids([p.pid for p in procs], port)
    return {
        "exe": exe_name,
        "processes": [asdict(p) for p in procs],
        "proc_count": len(procs),
        "inject": inject_kind(procs[0].path if procs else exe_name),
        "command": " ".join(build_command(procs[0].path if procs else exe_name, port)),
        "outlet": asdict(pr),
        "evidence": asdict(ev),
    }


if __name__ == "__main__":
    import sys
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 7897
    exe = sys.argv[2] if len(sys.argv) > 2 else "Antigravity.exe"
    print(json.dumps(self_check(port, exe), ensure_ascii=False, indent=2))

# ---------------------------------------------------------------- 自动发现

# 常见代理客户端的本地端口。朋友机器上不一定是哪个，所以按顺序试。
COMMON_PORTS = [
    (7897, "Clash Verge"), (7890, "Clash"), (7891, "Clash SOCKS"),
    (10808, "v2rayN"), (10809, "v2rayN HTTP"), (2080, "v2rayN"),
    (1080, "SOCKS"), (8889, "Mihomo"), (8118, "Privoxy"), (12334, "Surge"),
]


def autodetect_outlets(max_probe: int = 2, tcp_timeout: float = 0.35) -> list[dict]:
    """扫本机常见代理端口，返回真正能出网的那几个。

    对朋友来说这一步必须自动：他不知道自己的客户端占哪个端口，
    也不该被要求去查。
    """
    found = []
    for port, client in COMMON_PORTS:
        if len(found) >= max_probe:
            break
        r = probe_port(port, timeout=5.0, tcp_timeout=tcp_timeout)
        if r.tcp and r.http:
            found.append({
                "id": f"auto{port}",
                "port": port,
                "label": f"{client}",
                "node": f"当前节点 · {r.egress_ip or '未知出口'}",
                "ms": r.ms,
                "egress": r.egress_ip,
            })
    return found

# ---------------------------------------------------------------- 应用发现

# 常见可挂代理的应用与安装位置。朋友机器上装了什么就列什么，不用他填。
APP_CANDIDATES = [
    ("chrome", "Google Chrome", "chrome.exe", [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]),
    ("edge", "Microsoft Edge", "msedge.exe", [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]),
    ("code", "VS Code", "Code.exe", [
        r"C:\Users\%USERNAME%\AppData\Local\Programs\Microsoft VS Code\Code.exe",
    ]),
    ("cursor", "Cursor", "Cursor.exe", [
        r"C:\Users\%USERNAME%\AppData\Local\Programs\cursor\Cursor.exe",
        r"C:\Users\%USERNAME%\AppData\Local\Programs\Cursor\Cursor.exe",
    ]),
    ("antigravity", "Antigravity", "Antigravity.exe", [
        r"C:\Users\%USERNAME%\AppData\Local\Programs\antigravity\Antigravity.exe",
    ]),
    ("discord", "Discord", "Discord.exe", [
        r"C:\Users\%USERNAME%\AppData\Local\Discord\Update.exe",
    ]),
    ("telegram", "Telegram", "Telegram.exe", [
        r"C:\Users\%USERNAME%\AppData\Roaming\Telegram Desktop\Telegram.exe",
    ]),
]


def expand(path: str) -> str:
    return path.replace("%USERNAME%", os.environ.get("USERNAME", ""))


def discover_apps() -> list[dict]:
    out = []
    for aid, name, exe, cands in APP_CANDIDATES:
        for c in cands:
            p = expand(c)
            if Path(p).exists():
                out.append({"id": aid, "name": name, "exe": exe, "path": p,
                            "outlet": None, "enabled": False})
                break
    return out

# ---------------------------------------------------------------- 候选应用

# 明显不该出现在"可挂代理"列表里的系统进程
_SKIP_NAMES = {
    "appproxy.exe", "qtwebengineprocess.exe", "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
    "services.exe", "lsass.exe", "svchost.exe", "fontdrvhost.exe", "dwm.exe",
    "explorer.exe", "taskhostw.exe", "conhost.exe", "runtimebroker.exe",
    "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe",
    "ctfmon.exe", "audiodg.exe", "spoolsv.exe", "dllhost.exe", "sihost.exe",
    "msmpeng.exe", "securityhealthservice.exe", "widgets.exe", "textinputhost.exe",
    # 开发运行时不算"应用"：普通用户不会想给解释器挂代理
    "python.exe", "pythonw.exe", "node.exe", "nodejs.exe", "cmd.exe",
    "pwsh.exe", "windowsterminal.exe", "mintty.exe", "bash.exe",
}


# 明显不是"用户想挂代理"的 exe 命名特征
_SKIP_HINTS = (
    "service", "setup", "update", "updater", "helper", "crash", "uninstall",
    "webview2", "broker", "elevate", "reporter", "telemetry", "driver",
    "vcredist", "dotnet", "installer", "maintenancetool", "notification",
)

# 优先列出有明确启动方式的程序
_ENGINE_ORDER = {"chromium": 0, "env": 1, "jvm": 2, "auto": 3, "hijack": 4}


def _usable(name: str, path: str) -> bool:
    exe = Path(path)
    if not exe.is_absolute() or exe.suffix.lower() != ".exe" or exe.name.lower() == "appproxy.exe":
        return False
    stem = exe.stem.lower()
    if any(h in stem for h in _SKIP_HINTS):
        return False
    return True


def display_name(path: str) -> str:
    """从 exe 文件名推一个好看的名字。"""
    stem = Path(path).stem
    if stem.lower() == "claude":
        return "Claude Desktop" if inject_kind(path) == "chromium" else "Claude（命令行）"
    known = {
        "chrome": "Google Chrome", "msedge": "Microsoft Edge", "firefox": "Firefox",
        "code": "VS Code", "cursor": "Cursor", "antigravity": "Antigravity",
        "discord": "Discord", "telegram": "Telegram", "steam": "Steam",
        "spotify": "Spotify", "slack": "Slack", "notion": "Notion",
        "wechat": "微信", "weixin": "微信", "qq": "QQ", "wxwork": "企业微信",
        "dingtalk": "钉钉", "feishu": "飞书", "lark": "飞书",
        "idea64": "IntelliJ IDEA", "pycharm64": "PyCharm", "devenv": "Visual Studio",
    }
    return known.get(stem.lower(), stem)


def running_candidates(exclude: set[str]) -> list[dict]:
    """正在运行、可以挂代理的程序（按 exe 路径去重）。

    这是最贴近真实需求的入口：想给某个软件挂代理时，它一般正开着。
    """
    seen: dict[str, dict] = {}
    for p in psutil.process_iter(["pid", "name", "exe"]):
        try:
            info = p.info
            exe = info.get("exe") or ""
            name = (info.get("name") or "").lower()
            if not exe or name in _SKIP_NAMES:
                continue
            if not _usable(name, exe):
                continue
            if Path(exe).is_relative_to(os.environ.get("WINDIR", r"C:\Windows")):
                continue
            key = exe.lower()
            if key in exclude:
                continue
            if key in seen:
                seen[key]["procs"] += 1
                continue
            seen[key] = {
                "path": exe, "exe": info.get("name") or Path(exe).name,
                "name": display_name(exe), "procs": 1,
                "engine": ENGINE_LABEL.get(inject_kind(exe), "需劫持"),
                "engine_key": inject_kind(exe),
            }
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return sorted(seen.values(), key=lambda x: (
        _ENGINE_ORDER.get(x["engine_key"], 4), -x["procs"], x["name"].lower()))


def _engine_key(kind: str) -> str:
    return kind


def installed_candidates(exclude: set[str]) -> list[dict]:
    """已安装程序：读注册表 Uninstall 项，从 DisplayIcon 取 exe 路径。

    不用 COM 解析开始菜单快捷方式——那个在这台机器上被安全策略拦。
    """
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall"),
    ]
    out: dict[str, dict] = {}
    for hive, sub in roots:
        try:
            with winreg.OpenKey(hive, sub) as k:
                for i in range(winreg.QueryInfoKey(k)[0]):
                    try:
                        name = winreg.EnumKey(k, i)
                        with winreg.OpenKey(k, name) as sk:
                            try:
                                dn, _ = winreg.QueryValueEx(sk, "DisplayName")
                                icon, _ = winreg.QueryValueEx(sk, "DisplayIcon")
                            except OSError:
                                continue
                            path = icon.split(",")[0].strip().strip('"')
                            if not path.lower().endswith(".exe"):
                                continue
                            if not Path(path).exists():
                                continue
                            if not _usable(dn or "", path):
                                continue
                            if Path(path).is_relative_to(os.environ.get("WINDIR", r"C:\Windows")):
                                continue
                            key = path.lower()
                            if key in exclude or key in out:
                                continue
                            out[key] = {
                                "path": path, "exe": Path(path).name,
                                "name": dn or display_name(path), "procs": 0,
                                "engine": ENGINE_LABEL.get(inject_kind(path), "需劫持"),
                                "engine_key": inject_kind(path),
                            }
                    except OSError:
                        continue
        except OSError:
            continue
    return sorted(out.values(), key=lambda x: (
        _ENGINE_ORDER.get(x["engine_key"], 4), x["name"].lower()))

# ---------------------------------------------------------------- 批量快照

def snapshot(names: set[str] | None = None):
    """一次扫进程表 + 连接表，供所有应用共用。

    两个性能陷阱（实测）：
      - psutil.net_connections() 全表 ~3s ⇒ 换 win_tcp 原生表（2ms）
      - psutil.process_iter 取 exe/cmdline 也慢 ⇒ 只对关心的进程名取详情，
        其余仅读 name。配合 oneshot() 减少系统调用。
    """
    procs: dict[str, list[ProcInfo]] = {}
    parents = _parent_map()
    want = {n.lower() for n in names} if names is not None else None
    for p in psutil.process_iter(["pid", "name"]):
        try:
            name = (p.info.get("name") or "").lower()
            if not name or (want is not None and name not in want):
                continue
            with p.oneshot():
                path = "" if name in WEB_HELPERS else p.exe()
                args = p.cmdline() if path and inject_kind(path) == "chromium" else []
                parent = parents.get(p.pid, 0) if parents is not None else p.ppid()
                procs.setdefault(name, []).append(ProcInfo(
                    pid=p.info["pid"], ppid=parent, exe=p.info.get("name") or "",
                    path=path, cmdline=" ".join(args), args=tuple(args[1:]),
                    create_time=p.create_time(),
                ))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    from app import win_tcp
    return procs, win_tcp.rows()


def evidence_from(conns, pids: Iterable[int], port: int | None, host="127.0.0.1") -> ConnEvidence:
    """conns 可以是 win_tcp 的行（快）或 psutil 连接对象（回退）。"""
    from app import win_tcp
    pid_set = set(pids)
    d = win_tcp.evidence(conns, pid_set, port, host)
    return ConnEvidence(pid=next(iter(pid_set), 0), **d)
