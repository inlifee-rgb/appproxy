"""按 appId 启动应用并挂到它配置的出口。

用法：python -m app.launch antigravity
端口从 config.json 读，所以以后换出口不用改任何快捷方式。
"""
from __future__ import annotations

import json
import sys

from app import core, gemini, outlets, server


def start_app(app_id: str, *, require_proxy: bool = False) -> core.LaunchResult:
    """仅启动未运行的应用，每次重读配置，托盘操作不回退到直连。"""
    cfg = server.load_config()
    app = next((a for a in cfg["apps"] if a["id"] == app_id), None)
    if not app:
        return core.LaunchResult(False, message="应用已移除")
    eff = {}
    if app.get("enabled") and cfg.get("ui", {}).get("master", True):
        outlet = server.outlet_by_id(cfg, app.get("outlet"))
        eff = outlets.effective(cfg, outlet) if outlet else None
        if not eff or not server._reachable(outlet):
            return core.LaunchResult(False, message="出口不可用，请在 AppProxy 中检查配置")
    elif require_proxy:
        return core.LaunchResult(False, message="已暂停或切换为直连，请在 AppProxy 中检查配置")
    if eff and core.inject_kind(app.get("path") or app["exe"]) == "gemini":
        return gemini.launch(eff)
    return core.launch_with_outlet(app.get("path") or "", eff.get("port"),
                                   host=eff.get("host", "127.0.0.1"),
                                   ptype=eff.get("scheme", "http"))


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python -m app.launch <appId>")
        return 2
    res = start_app(sys.argv[1])
    print(json.dumps({
        "ok": res.ok, "pids": res.pids,
        "command": res.command, "message": res.message,
    }, ensure_ascii=False, indent=2))
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
