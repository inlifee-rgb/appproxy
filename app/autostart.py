"""开机自启：写 HKCU\\...\\Run，普通权限即可。

不用 COM、不用管理员——避免和朋友机器的安全软件打架。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

RUN_KEY = r"Software\\Microsoft\\Windows\\CurrentVersion\\Run"
VALUE_NAME = "AppProxy"


def command_line() -> str:
    args = [sys.executable]
    if not getattr(sys, "frozen", False):
        args.append(str(Path(__file__).resolve().parent.parent / "entry.py"))
    return subprocess.list2cmdline([*args, "--tray"])


def registered() -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            v, _ = winreg.QueryValueEx(k, VALUE_NAME)
            return v
    except OSError:
        return ""


def installed() -> bool:
    return getattr(sys, "frozen", False) and Path(sys.executable).with_name("AppProxy.install").is_file()


def is_enabled() -> bool:
    value = registered().strip().casefold()
    return value == command_line().casefold() or (
        getattr(sys, "frozen", False) and value == f'"{sys.executable}" --tray'.casefold())


def enable() -> bool:
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.SetValueEx(k, VALUE_NAME, 0, winreg.REG_SZ, command_line())
        return True
    except OSError:
        return False


def disable() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            try:
                winreg.DeleteValue(k, VALUE_NAME)
            except FileNotFoundError:
                pass
        return True
    except OSError:
        return False
