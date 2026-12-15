"""Gemini 1.26 拒绝网络覆盖参数。仅在用户点击时打开独立的官方网页版。"""
import os
import subprocess
import threading
from pathlib import Path

from app import core, paths


def browser():
    for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if not base:
            continue
        for rel in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
            exe = Path(base) / rel
            if exe.is_file():
                return str(exe)
    return ""


def profile_arg():
    return f"--user-data-dir={paths.data_dir() / 'WebApps' / 'Gemini'}"


def partition(processes):
    """只归属专用目录的进程及其同路径子进程，普通浏览器不计入、也不受操作影响。"""
    key = profile_arg().casefold()
    owned = {p.pid for p in processes if any(arg.casefold() == key for arg in p.args)}
    by_pid = {p.pid: p for p in processes}
    while owned:
        children = {p.pid for p in processes if p.pid not in owned and p.ppid in owned
                    and p.create_time >= by_pid[p.ppid].create_time}
        if not children:
            break
        owned.update(children)
    return ([p for p in processes if p.pid in owned],
            [p for p in processes if p.pid not in owned])


def command(exe, eff):
    if not exe:
        return []
    return [*core.build_command(exe, eff["port"], eff["host"], eff["scheme"]),
            profile_arg(), "--no-first-run", "--no-default-browser-check",
            "--disable-background-mode", "--app=https://gemini.google.com/app"]


def launch(eff):
    exe = browser()
    if not exe:
        return core.LaunchResult(False, message="未找到 Edge 或 Chrome，无法打开 Gemini 网页版")
    cmd = command(exe, eff)
    name = Path(exe).name

    def running():
        return core.main_processes(partition(
            [p for p in core.find_processes(name) if Path(p.path) == Path(exe)])[0])

    if any(cmd[1] not in p.args for p in running()):
        return core.LaunchResult(False, message="出口已切换，请保存并关闭原 Gemini 网页窗口后重试")
    try:
        proc = subprocess.Popen(cmd, cwd=str(Path(exe).parent),
                                env=core.build_env(eff["port"], eff["host"], eff["scheme"]))
    except OSError:
        return core.LaunchResult(False, message="浏览器启动失败，请检查安装路径")
    try:
        proc.wait(timeout=0.5)
        pids = [p.pid for p in running() if cmd[1] in p.args]
    except subprocess.TimeoutExpired:
        threading.Thread(target=proc.wait, daemon=True).start()
        pids = [proc.pid]
    return core.LaunchResult(bool(pids), pids=pids, command=subprocess.list2cmdline(cmd),
                             message="已打开 Gemini 网页版，请核对连接" if pids else "浏览器已退出，请重试")
