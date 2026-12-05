"""按 appId 启动应用并挂到它配置的出口。

用法：python -m app.launch antigravity
端口从 config.json 读，所以以后换出口不用改任何快捷方式。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from app import core

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config.json"


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python -m app.launch <appId>")
        return 2
    app_id = sys.argv[1]
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    app = next((a for a in cfg["apps"] if a["id"] == app_id), None)
    if not app:
        print(f"未知应用：{app_id}")
        return 3

    outlet = next((o for o in cfg["outlets"] if o["id"] == app.get("outlet")), None)
    port = outlet["port"] if outlet else None

    path = app.get("path") or ""
    if not path:
        procs = core.find_processes(app["exe"])
        path = procs[0].path if procs else ""
    if not path:
        print(f"找不到 exe：{app['exe']}")
        return 4

    if port is not None:
        probe = core.probe_port(port)
        if not probe.tcp:
            print(f"出口 {port} 未监听，拒绝启动（避免挂到一个死端口）")
            return 5

    res = core.launch_with_outlet(path, port)
    print(json.dumps({
        "ok": res.ok, "pids": res.pids,
        "command": res.command, "message": res.message,
    }, ensure_ascii=False, indent=2))
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
