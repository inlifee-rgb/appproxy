"""AppProxy 内核：进程识别 / 出口探测 / 连接取证 / 注入启动。

设计约束（来自实际需求）：
- 不依赖 Clash 的系统代理或 TUN。工具只把指定 exe 的流量指向一个本地端口。
- 端口是主键：出口 = 127.0.0.1:<port>，节点名只是标签。
- 注入方式按 exe 类型选：Chromium/Electron → --proxy-server；CLI → 环境变量。
- 所有结论都要能被复核：任何"已生效"都必须给出该 PID 实际连接指向端口的证据。
"""
from __future__ import annotations

import json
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
    "env": "环境变量",
    "jvm": "JVM 参数",
    "hijack": "劫持引擎",
}


def inject_kind(exe_name: str) -> str:
    n = exe_name.lower()
    if n in INJECT_FLAGS:
        return INJECT_FLAGS[n]
    # Electron 系常见命名：*Helper.exe 不单独处理，主进程已是 chromium
    return "hijack"  # 未知 = 需要驱动劫持，MVP 不覆盖


def build_command(exe_path: str, port: int | None,
                  host: str = "127.0.0.1", ptype: str = "http") -> list[str]:
    """返回实际要执行的命令行。界面写的必须和这里完全一致。"""
    kind = inject_kind(Path(exe_path).name)
    scheme = "socks5" if ptype == "socks5" else "http"
    if port is None or kind == "hijack":
        return [exe_path]
    if kind == "chromium":
        return [exe_path, f"--proxy-server={scheme}://{host}:{port}"]
    if kind == "jvm":
        return [
            exe_path,
            f"-Dhttp.proxyHost=127.0.0.1", f"-Dhttp.proxyPort={port}",
            f"-Dhttps.proxyHost=127.0.0.1", f"-Dhttps.proxyPort={port}",
        ]
    return [exe_path]


def build_env(port: int | None, host: str = "127.0.0.1", ptype: str = "http") -> dict[str, str]:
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
    return env


# ---------------------------------------------------------------- 进程

@dataclass
class ProcInfo:
    pid: int
    exe: str
    path: str
    cmdline: str
    create_time: float


def find_processes(exe_name: str) -> list[ProcInfo]:
    """按 exe 名找进程，返回带路径与启动命令的清单。"""
    want = exe_name.lower()
    out: list[ProcInfo] = []
    for p in psutil.process_iter(["pid", "name", "exe", "cmdline", "create_time"]):
        try:
            info = p.info
            name = (info.get("name") or "").lower()
            if name != want:
                continue
            out.append(ProcInfo(
                pid=info["pid"],
                exe=info.get("name") or exe_name,
                path=info.get("exe") or "",
                cmdline=" ".join(info.get("cmdline") or []),
                create_time=info.get("create_time") or 0.0,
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


def probe_port(port: int, timeout: float = 4.0, tcp_timeout: float = 1.2) -> OutletProbe:
    """两级探测：先 TCP 是否监听，再经它访问外网并取出口 IP。

    「端口通」不等于「应用已生效」——这里只证明通道可用。
    """
    r = OutletProbe(port=port, checked_at=time.time())
    # 1) TCP
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=tcp_timeout):
            r.tcp = True
    except OSError as e:
        r.error = f"端口未监听：{e.__class__.__name__}"
        return r
    # 2) HTTP over proxy
    try:
        import requests
        proxy = f"http://127.0.0.1:{port}"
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
    pid_set = set(pids)
    ev = ConnEvidence(pid=next(iter(pid_set), 0))
    try:
        conns = psutil.net_connections(kind="tcp")
    except psutil.AccessDenied:
        return ev
    for c in conns:
        if c.pid not in pid_set:
            continue
        if c.status != psutil.CONN_ESTABLISHED:
            continue
        ev.total += 1
        rport = c.raddr.port if c.raddr else 0
        ev.remote_ports[rport] = ev.remote_ports.get(rport, 0) + 1
        if port is not None and rport == port:
            ev.to_port += 1
        elif c.raddr and not (c.raddr.ip.startswith("127.") or c.raddr.ip == "::1"):
            ev.direct += 1
        if c.raddr and len(ev.sample) < 6:
            ev.sample.append(f"{c.laddr.ip}:{c.laddr.port} → {c.raddr.ip}:{rport}")
    return ev


# ---------------------------------------------------------------- 启动/重启

@dataclass
class LaunchResult:
    ok: bool
    pids: list[int] = field(default_factory=list)
    command: str = ""
    message: str = ""


def launch_with_outlet(exe_path: str, port: int | None, kill_existing: bool = True,
                       host: str = "127.0.0.1", ptype: str = "http") -> LaunchResult:
    """带注入参数启动。Chromium 系必须先退干净，否则新参数会被已有实例吞掉。"""
    if not Path(exe_path).exists():
        return LaunchResult(False, message=f"exe 不存在：{exe_path}")
    name = Path(exe_path).name
    before = {p.pid for p in find_processes(name)}

    if kill_existing and before:
        for p in find_processes(name):
            try:
                psutil.Process(p.pid).terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        deadline = time.time() + 8
        while time.time() < deadline:
            if not find_processes(name):
                break
            time.sleep(0.25)

    cmd = build_command(exe_path, port, host, ptype)
    try:
        subprocess.Popen(cmd, env=build_env(port, host, ptype), cwd=str(Path(exe_path).parent),
                         creationflags=0x08000000)
    except OSError as e:
        return LaunchResult(False, command=" ".join(cmd), message=f"启动失败：{e}")

    # 等待主进程出现
    pids: list[int] = []
    deadline = time.time() + 10
    while time.time() < deadline:
        pids = [p.pid for p in find_processes(name)]
        if pids:
            break
        time.sleep(0.3)
    return LaunchResult(bool(pids), pids=pids, command=" ".join(cmd),
                        message="已拉起" if pids else "进程未出现")


# ---------------------------------------------------------------- 自检

def self_check(port: int, exe_name: str) -> dict[str, Any]:
    procs = find_processes(exe_name)
    pr = probe_port(port)
    ev = connections_for_pids([p.pid for p in procs], port)
    return {
        "exe": exe_name,
        "processes": [asdict(p) for p in procs],
        "proc_count": len(procs),
        "inject": inject_kind(exe_name),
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
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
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

# 可自动化程度排序：能直接挂的排前面，需要驱动劫持的排后面
_ENGINE_ORDER = {"chromium": 0, "env": 1, "jvm": 2, "hijack": 3}


def _usable(name: str, path: str) -> bool:
    stem = Path(path).stem.lower()
    if any(h in stem for h in _SKIP_HINTS):
        return False
    return True


def _display_name(path: str) -> str:
    """从 exe 文件名推一个好看的名字。"""
    stem = Path(path).stem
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
            if exe.lower().startswith("c:////windows////"):
                continue
            key = exe.lower()
            if key in exclude:
                continue
            if key in seen:
                seen[key]["procs"] += 1
                continue
            seen[key] = {
                "path": exe, "exe": info.get("name") or Path(exe).name,
                "name": _display_name(exe), "procs": 1,
                "engine": ENGINE_LABEL.get(inject_kind(info.get("name") or ""), "需劫持"),
                "engine_key": inject_kind(info.get("name") or ""),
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
                            if path.lower().startswith("c:////windows////"):
                                continue
                            key = path.lower()
                            if key in exclude or key in out:
                                continue
                            out[key] = {
                                "path": path, "exe": Path(path).name,
                                "name": dn or _display_name(path), "procs": 0,
                                "engine": ENGINE_LABEL.get(inject_kind(Path(path).name), "需劫持"),
                                "engine_key": inject_kind(Path(path).name),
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
    want = {n.lower() for n in names} if names else None
    for p in psutil.process_iter(["pid", "name"]):
        try:
            name = (p.info.get("name") or "").lower()
            if not name or (want is not None and name not in want):
                continue
            with p.oneshot():
                procs.setdefault(name, []).append(ProcInfo(
                    pid=p.info["pid"], exe=p.info.get("name") or "",
                    path=p.exe(), cmdline=" ".join(p.cmdline()),
                    create_time=p.create_time(),
                ))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    from app import win_tcp
    return procs, win_tcp.rows()


def evidence_from(conns, pids: Iterable[int], port: int | None) -> ConnEvidence:
    """conns 可以是 win_tcp 的行（快）或 psutil 连接对象（回退）。"""
    from app import win_tcp
    pid_set = set(pids)
    d = win_tcp.evidence(conns, pid_set, port)
    return ConnEvidence(pid=next(iter(pid_set), 0), **d)
