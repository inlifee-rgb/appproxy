"""版本与更新检查。

两种更新来源，各管一件事：
  - GitHub Releases API  → 有没有新版本、下载地址、发布说明
  - 仓库里的 update.json → 策略控制（强制更新的最低版本、公告）

强制更新的判定只看 `min_supported`：当前版本低于它就强制，不看你是不是"最新"。
这样即使你跳过了几个版本，也不会被漏掉。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import requests

APP_VERSION = "0.7.0"

DEFAULT_REPO = "inlifee-rgb/appproxy"   # 打包进 exe，用户开箱即可检查更新
TIMEOUT = 8


def _cfg() -> dict:
    from app import paths
    try:
        cfg = json.loads(paths.config_path().read_text(encoding="utf-8"))
        return cfg.get("update", {}) or {}
    except Exception:                                  # noqa: BLE001
        return {}


def repo() -> str:
    return (os.environ.get("APPPROXY_REPO") or _cfg().get("repo") or DEFAULT_REPO).strip()


def _semver(v: str) -> tuple[int, ...]:
    v = (v or "").lstrip("vV")
    parts = re.findall(r"\d+", v.split("-")[0])
    return tuple(int(p) for p in parts[:4]) if parts else (0,)


def newer(remote: str, local: str) -> bool:
    a, b = _semver(remote), _semver(local)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def _pick_asset(release: dict) -> str | None:
    return next((a.get("browser_download_url") for a in release.get("assets", [])
                 if str(a.get("name", "")).lower() == "appproxy.exe"), None)


def check(current: str | None = None) -> dict[str, Any]:
    """返回检查结果。任何网络失败都降级为"无更新"，不打扰用户。"""
    cur = current or APP_VERSION
    r = repo()
    out: dict[str, Any] = {
        "current": cur, "latest": cur, "hasUpdate": False,
        "mandatory": False, "url": None, "notes": "", "repo": r, "error": None,
    }
    if not r:
        out["error"] = "未配置仓库"
        return out

    # 1) 策略：最低支持版本（强制更新）
    policy: dict[str, Any] = {}
    try:
        raw = requests.get(
            f"https://raw.githubusercontent.com/{r}/main/update.json", timeout=TIMEOUT)
        if raw.ok:
            policy = raw.json()
    except Exception:                                  # noqa: BLE001
        pass

    # 2) 版本与下载地址
    try:
        resp = requests.get(
            f"https://api.github.com/repos/{r}/releases/latest",
            timeout=TIMEOUT,
            headers={"Accept": "application/vnd.github+json"},
        )
        if resp.status_code == 404:
            out["error"] = "仓库尚无 Release"
        elif not resp.ok:
            out["error"] = f"GitHub {resp.status_code}"
        else:
            rel = resp.json()
            tag = rel.get("tag_name") or ""
            out["latest"] = tag.lstrip("vV") or cur
            out["hasUpdate"] = newer(out["latest"], cur)
            out["notes"] = (rel.get("body") or "")[:4000]
            out["url"] = _pick_asset(rel)
    except Exception as e:                             # noqa: BLE001
        out["error"] = f"{e.__class__.__name__}"

    # 3) 强制判定
    min_ok = policy.get("min_supported")
    if min_ok and newer(min_ok, cur) and newer(min_ok, out["latest"]):
        out["error"] = out["error"] or "尚无符合最低版本的安装包"
        out["url"] = None
    if min_ok and newer(min_ok, cur):
        out["mandatory"] = True
        out["hasUpdate"] = True
    if policy.get("mandatory") and out["hasUpdate"]:
        out["mandatory"] = True
    if policy.get("notes"):
        out["notes"] = policy["notes"] + ("\n\n" + out["notes"] if out["notes"] else "")

    return out


def apply(url: str) -> dict[str, Any]:
    """下载新 exe 并由一个批处理在退出后替换、重启。

    运行中的 exe 无法覆盖自身，所以是「先下载，再交给 shell 收尾」。
    """
    if not url:
        return {"ok": False, "message": "没有下载地址"}
    if not getattr(sys, "frozen", False):
        return {"ok": False, "message": "开发模式下不执行自替换"}

    latest = check()
    if not latest["hasUpdate"] or latest["url"] != url or not url.startswith(
            f"https://github.com/{repo()}/releases/download/"):
        return {"ok": False, "message": "下载地址已失效，请重新检查更新"}
    target = Path(sys.executable)
    tmp = Path(tempfile.mkdtemp(prefix="appproxy-")) / "AppProxy-update.exe"
    try:
        import hashlib
        checksum = requests.get(url + ".sha256", timeout=TIMEOUT)
        checksum.raise_for_status()
        expected = checksum.text.strip().split()[0].lower()
        digest = hashlib.sha256()
        with requests.get(url, stream=True, timeout=60) as resp:
            resp.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in resp.iter_content(1 << 16):
                    digest.update(chunk)
                    f.write(chunk)
    except Exception as e:                             # noqa: BLE001
        return {"ok": False, "message": f"下载失败：{e.__class__.__name__}"}

    if tmp.stat().st_size < 1024 * 1024:
        return {"ok": False, "message": "下载文件异常（体积过小）"}

    if digest.hexdigest() != expected:
        return {"ok": False, "message": "安装包校验失败，已取消更新"}
    bat = tmp.with_suffix(".cmd")
    bat.write_text(
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "for /L %%n in (1,1,20) do (\n"
        "  ping -n 2 127.0.0.1 >nul\n"
        f'  move /y "{tmp}" "{target}" >nul && goto restart\n'
        ")\n:restart\n"
        f'start "" "{target}"\r\n'
        "del \"%~f0\"\r\n",
        encoding="utf-8", newline="",
    )
    subprocess.Popen(["cmd", "/c", str(bat)], creationflags=0x08000000)
    return {"ok": True, "message": "已下载，正在重启完成升级"}


if __name__ == "__main__":
    print(json.dumps(check(), ensure_ascii=False, indent=2))
