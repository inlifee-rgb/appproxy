"""开机自启：写 HKCU\\...\\Run，普通权限即可。

不用 COM、不用管理员——避免和朋友机器的安全软件打架。
"""
from __future__ import annotations

import sys
from pathlib import Path

RUN_KEY = r"Software\\Microsoft\\Windows\\CurrentVersion\\Run"
VALUE_NAME = "AppProxy"


def command_line() -> str:
    if getattr(sys, "frozen", False):
        return f'"\\"{sys.executable}\\" --tray"'
    entry = Path(__file__).resolve().parent.parent / "entry.py"
    return f'"\\"{sys.executable}\\" \\"{entry}\\" --tray"'


def is_enabled() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            v, _ = winreg.QueryValueEx(k, VALUE_NAME)
            return bool(v)
    except OSError:
        return False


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
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.DeleteValue(k, VALUE_NAME)
        return True
    except OSError:
        return False
