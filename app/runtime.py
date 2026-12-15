"""同一用户下的进程协调。升级和卸载只通知当前路径下的程序。"""
import ctypes
import hashlib
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from app import paths

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.OpenEventW.restype = kernel.CreateEventW.restype = ctypes.c_void_p
kernel.CreateMutexW.restype = ctypes.c_void_p


def event_name(role, exe=None):
    identity = str(Path(exe or sys.executable)).casefold() + "|" + str(paths.data_dir()).casefold()
    return "Local\\AppProxy-" + hashlib.sha256(identity.encode()).hexdigest()[:20] + "-" + role


def listen(role):
    h = kernel.CreateEventW(None, True, False, event_name(role))
    if not h:
        raise ctypes.WinError(ctypes.get_last_error())
    return ctypes.c_void_p(h)


def active(role, signal=False, exe=None):
    h = kernel.OpenEventW(2 if signal else 0x100000, False, event_name(role, exe))
    if not h:
        return False
    try:
        return not signal or bool(kernel.SetEvent(ctypes.c_void_p(h)))
    finally:
        kernel.CloseHandle(ctypes.c_void_p(h))


def shutdown():
    # 同一安装位置的界面与后台分别监听，避免影响便携版或其他应用。
    roles = ("window", "background")
    for role in roles:
        active(role, signal=True)
    deadline = time.monotonic() + 12
    while any(active(role) for role in roles):
        if time.monotonic() > deadline:
            return 1
        time.sleep(0.1)
    return 0


def spawn(*args):
    cmd = [sys.executable]
    if not getattr(sys, "frozen", False):
        cmd.append(str(paths.resource_dir() / "entry.py"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI")}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    child = subprocess.Popen([*cmd, *args], creationflags=0x08000000, env=env,
                             cwd=str(Path(sys.executable).parent),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    threading.Thread(target=child.wait, daemon=True).start()
