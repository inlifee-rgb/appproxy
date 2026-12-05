"""出口（outlet）的模型、迁移与"有效地址"计算。

数据模型（兼容旧版只有 port 的数据）：
    {
      "id": "r1", "type": "http" | "socks5",
      "host": "gate.example.com", "port": 12321,
      "user": "", "pass": "",
      "label": "住宅代理 · 美国", "kind": "auto" | "manual"
    }

"有效地址"指应用实际该连什么：
    - 本地、无认证          → 127.0.0.1:port
    - 远程、无认证          → host:port（Chromium 支持远程代理）
    - 有账号密码            → 127.0.0.1:relay_port（由 relay.py 注入认证）

为什么带认证必须走中转：Chromium 会丢弃 --proxy-server 里的 userinfo，
然后弹系统认证框。中转是唯一能让"填了密码就生效"成立的做法。
"""
from __future__ import annotations

import json
from typing import Any

from app import paths, relay

RELAY_BASE = 21201          # 中转端口从这开始分配


def _cfg() -> dict:
    return json.loads(paths.config_path().read_text(encoding="utf-8"))


def _save(cfg: dict) -> None:
    paths.config_path().write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def normalize(cfg: dict) -> bool:
    """把旧结构补齐。返回是否有改动。"""
    changed = False
    for o in cfg.get("outlets", []):
        if "host" not in o:
            o["host"] = "127.0.0.1"; changed = True
        if "type" not in o:
            o["type"] = "http"; changed = True
        if "user" not in o:
            o["user"] = ""; changed = True
        if "pass" not in o:
            o["pass"] = ""; changed = True
        if "kind" not in o:
            o["kind"] = "auto"; changed = True
    return changed


def has_auth(o: dict) -> bool:
    return bool(o.get("user"))


def is_local(o: dict) -> bool:
    return (o.get("host") or "127.0.0.1") in ("127.0.0.1", "localhost", "::1")


def relay_port_for(cfg: dict, oid: str) -> int:
    """中转端口一旦分配就写进配置，避免删掉别的出口后端口漂移。"""
    o = next((x for x in cfg.get("outlets", []) if x["id"] == oid), None)
    if o is None:
        return RELAY_BASE
    if o.get("relayPort"):
        return int(o["relayPort"])
    used = {int(x.get("relayPort") or 0) for x in cfg.get("outlets", [])}
    port = RELAY_BASE
    while port in used:
        port += 1
    o["relayPort"] = port
    _save(cfg)
    return port


def effective(cfg: dict, o: dict) -> dict[str, Any] | None:
    """应用实际该连的地址；带认证的会顺手把中转拉起来。"""
    if has_auth(o):
        port = relay_port_for(cfg, o["id"])
        ok = relay.ensure(o["id"], port, o.get("host") or "127.0.0.1",
                          int(o.get("port") or 0), o.get("type") or "http",
                          o.get("user") or "", o.get("pass") or "")
        if not ok:
            return None
        return {"scheme": o.get("type") or "http", "host": "127.0.0.1",
                "port": port, "viaRelay": True}
    return {"scheme": o.get("type") or "http",
            "host": o.get("host") or "127.0.0.1",
            "port": int(o.get("port") or 0), "viaRelay": False}


def probe_target(o: dict) -> tuple[str, int]:
    """探测时该连哪里：本地端口直接连，远程连 host:port。"""
    return (o.get("host") or "127.0.0.1"), int(o.get("port") or 0)


def describe(o: dict) -> str:
    host = o.get("host") or "127.0.0.1"
    port = o.get("port")
    t = o.get("type") or "http"
    auth = " · 已认证" if has_auth(o) else ""
    return f"{t}://{host}:{port}{auth}"


def add(cfg: dict, body: dict) -> dict:
    label = (body.get("label") or "").strip() or "新出口"
    host = (body.get("host") or "").strip()
    port = int(body.get("port") or 0)
    if not host:
        return {"ok": False, "message": "代理地址不能为空"}
    if not (0 < port < 65536):
        return {"ok": False, "message": "端口需在 1–65535"}
    if any((o.get("host"), o.get("port")) == (host, port) for o in cfg.get("outlets", [])):
        return {"ok": False, "message": "这个地址已经在池里"}

    base = "r"; n = 1
    ids = {o["id"] for o in cfg.get("outlets", [])}
    while f"{base}{n}" in ids:
        n += 1
    o = {"id": f"{base}{n}", "type": (body.get("type") or "http").lower(),
         "host": host, "port": port, "user": (body.get("user") or "").strip(),
         "pass": body.get("pass") or "", "label": label,
         "node": "", "ms": None, "egress": "", "kind": "manual"}
    cfg.setdefault("outlets", []).append(o)
    _save(cfg)
    return {"ok": True, "id": o["id"]}


def update(cfg: dict, oid: str, body: dict) -> dict:
    o = next((x for x in cfg.get("outlets", []) if x["id"] == oid), None)
    if not o:
        return {"ok": False, "message": "出口不存在"}
    for k in ("label", "host", "user", "pass", "type"):
        if k in body:
            o[k] = body[k]
    if "port" in body:
        o["port"] = int(body["port"] or 0)
    relay.stop(oid)                              # 参数变了必须重建
    _save(cfg)
    return {"ok": True}


def remove(cfg: dict, oid: str) -> dict:
    before = len(cfg.get("outlets", []))
    cfg["outlets"] = [o for o in cfg.get("outlets", []) if o["id"] != oid]
    if len(cfg["outlets"]) == before:
        return {"ok": False, "message": "出口不存在"}
    # 用到它的应用解绑
    for a in cfg.get("apps", []):
        if a.get("outlet") == oid:
            a["outlet"] = None
            a["enabled"] = False
    relay.stop(oid)
    _save(cfg)
    return {"ok": True}
