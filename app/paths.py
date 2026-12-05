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
        src = resource_dir() / "config.json"
    if not cfg.exists() and src.exists():
        shutil.copyfile(src, cfg)
    return cfg


def web_dir() -> Path:
    return resource_dir() / "app" / "web"


def log_path() -> Path:
    return data_dir() / "guard.log"
