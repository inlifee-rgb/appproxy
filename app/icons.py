"""只为应用列表及本机候选项提供图标，浏览器不能提交文件路径。"""
import ctypes as c
import hashlib
import io
import threading
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path

from PIL import Image

_paths = OrderedDict()
_lock = threading.Lock()
_SIZE = 64


def register(path: str) -> str:
    file = Path(path or "")
    if not file.is_absolute() or file.drive.startswith("\\\\") or file.suffix.lower() != ".exe":
        return ""
    try:
        info = file.stat()
    except (OSError, ValueError):
        return ""
    token = hashlib.sha256(f"{file}:{info.st_size}:{info.st_mtime_ns}".encode()).hexdigest()[:32]
    with _lock:
        _paths[token] = str(file)
        _paths.move_to_end(token)
        if len(_paths) > 2048:
            _paths.popitem(last=False)
    return token


def lookup(token: str) -> bytes | None:
    with _lock:
        path = _paths.get(token)
    if path:
        return _extract(path, token)
    return None


# HICON 和 GDI 对象均为指针，不能用 ctypes 默认的 32 位整数接收。
_shell = c.WinDLL("shell32")
_user = c.WinDLL("user32")
_gdi = c.WinDLL("gdi32")
_handle = c.c_void_p
_gdi.CreateCompatibleDC.restype = _handle
_gdi.CreateDIBSection.restype = _handle
_gdi.SelectObject.restype = _handle


@lru_cache(maxsize=256)
def _extract(path: str, token: str) -> bytes | None:
    icon = _handle()
    result = _shell.SHDefExtractIconW(path, 0, 0, c.byref(icon), None, _SIZE)
    if result != 0 or not icon:
        return None
    dc = bitmap = previous = None
    try:
        dc = _handle(_gdi.CreateCompatibleDC(None))
        if not dc:
            return None
        # BITMAPINFOHEADER，负高度表示像素从顶向下排列，32 位 BGRA。
        header = (c.c_int32 * 10)(40, _SIZE, -_SIZE, 1 | (32 << 16))
        bits = _handle()
        bitmap = _handle(_gdi.CreateDIBSection(dc, header, 0, c.byref(bits), None, 0))
        if not bitmap or not bits:
            return None
        previous = _handle(_gdi.SelectObject(dc, bitmap))
        if not previous:
            return None
        c.memset(bits, 0, _SIZE * _SIZE * 4)
        if not _user.DrawIconEx(dc, 0, 0, icon, _SIZE, _SIZE, 0, None, 3):
            return None
        _gdi.GdiFlush()
        raw = c.string_at(bits, _SIZE * _SIZE * 4)
        image = Image.frombytes("RGBA", (_SIZE, _SIZE), raw, "raw", "BGRa")
        if not image.getbbox():
            return None
        png = io.BytesIO()
        image.save(png, "PNG")
        return png.getvalue()
    finally:
        if previous:
            _gdi.SelectObject(dc, previous)
        if bitmap:
            _gdi.DeleteObject(bitmap)
        if dc:
            _gdi.DeleteDC(dc)
        _user.DestroyIcon(icon)
