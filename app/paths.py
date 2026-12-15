"""路径解析：打包成 exe 后资源在 _MEIPASS，数据必须放 %APPDATA%。

朋友拿到的是单 exe，解压目录是临时的 —— 配置和日志不能写在那里，
否则每次运行都重置。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_NAME = "AppProxy"


def resource_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    base = Path(os.environ.get("APPDATA") or Path.home())
    d = base / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def config_path() -> Path:
    """首次运行把默认配置从资源目录复制到数据目录。"""
    cfg = data_dir() / "config.json"
    src = resource_dir() / "config.default.json"
    if not src.exists():                       # 开发环境回退
        src = resource_dir() / "assets" / "config.default.json"
    if not cfg.exists() and src.exists():
        shutil.copyfile(src, cfg)
    return cfg


def web_dir() -> Path:
    return resource_dir() / "app" / "web"


def log_path() -> Path:
    return data_dir() / "guard.log"


def _registered_packages(family: str) -> list[str]:
    import ctypes as c
    count, length = c.c_uint(), c.c_uint()
    query = c.windll.kernel32.GetPackagesByPackageFamily
    if query(family, c.byref(count), None, c.byref(length), None) != 122:
        return []
    names = (c.c_wchar_p * count.value)()
    buf = c.create_unicode_buffer(length.value)
    if query(family, c.byref(count), names, c.byref(length), buf):
        return []
    return list(names[:count.value])


def current_packages(cfg: dict) -> dict:
    """原路径失效时只匹配当前用户注册的同包、同平台、相对路径相同的程序。"""
    for app in cfg.get("apps", []):
        old = Path(app.get("path") or "")
        if os.name != "nt" or "windowsapps" not in str(old).lower() or old.is_file():
            continue
        folder = next((p for p in old.parents if p.parent.name.lower() == "windowsapps"), None)
        if not folder or not old.is_absolute() or ".." in old.parts:
            continue
        fields = folder.name.split("_")
        if len(fields) != 5 or old.name.lower() != app["exe"].lower():
            continue
        try:
            packages = _registered_packages(fields[0] + "_" + fields[4])
            matches = [folder.parent / name / old.relative_to(folder) for name in packages
                       if name.split("_")[0] == fields[0] and name.split("_")[2:] == fields[2:]]
            valid = [p for p in matches if p.is_file()]
            if len(valid) == 1:
                app["path"] = str(valid[0])
        except (AttributeError, OSError):
            continue
    return cfg


def save_config(cfg: dict) -> None:
    """守护和界面共享配置，不让另一个进程读到半个 JSON。"""
    import json
    import tempfile
    import time

    dest = config_path()
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=dest.parent,
                                     delete=False) as tmp:
        json.dump(cfg, tmp, ensure_ascii=False, indent=2)
    try:
        for attempt in range(6):
            try:
                os.replace(tmp.name, dest)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.03)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
