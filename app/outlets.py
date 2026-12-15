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

import re
import socket
from typing import Any

from app import paths, relay

RELAY_BASE = 21201          # 中转端口从这开始分配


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
        if has_auth(o) and not o.get("relayPort"):
            relay_port_for(cfg, o["id"])
            changed = True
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
    used = {int(x.get("relayPort") or 0) for x in cfg["outlets"]}
    used.update(x["port"] for x in cfg["outlets"] if is_local(x))
    port = RELAY_BASE
    while port in used:
        port += 1
    o["relayPort"] = port
    return port


def endpoint(o: dict) -> dict:
    if has_auth(o):
        # 本机中转的入口协议始终是 HTTP CONNECT，SOCKS5 仅用于上游。
        return {"scheme": "http", "host": "127.0.0.1",
                "port": o.get("relayPort"), "viaRelay": True}
    host, port = probe_target(o)
    return {"scheme": o.get("type") or "http", "host": host, "port": port, "viaRelay": False}


def effective(cfg: dict, o: dict) -> dict[str, Any] | None:
    eff = endpoint(o)
    if eff["viaRelay"]:
        if not eff["port"] or not relay.ready(o):
            return None
    return eff


def probe_target(o: dict) -> tuple[str, int]:
    """探测时该连哪里：本地端口直接连，远程连 host:port。"""
    return (o.get("host") or "127.0.0.1"), int(o.get("port") or 0)


def describe(o: dict) -> str:
    host = o.get("host") or "127.0.0.1"
    port = o.get("port")
    t = o.get("type") or "http"
    auth = " · 已认证" if has_auth(o) else ""
    return f"{t}://{host}:{port}{auth}"


def validated(cfg, body, oid=None):
    host = str(body.get("host") or "").strip().lower()
    port = str(body.get("port") or "")
    scheme = str(body.get("type") or "http").lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,252}", host) or ".." in host:
        raise ValueError("请填写 IPv4 地址或域名，不含协议和端口")
    if re.fullmatch(r"[0-9.]+", host):
        try:
            socket.inet_pton(socket.AF_INET, host)
        except OSError:
            raise ValueError("IPv4 地址格式不正确") from None
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 0 < int(port) < 65536:
        raise ValueError("端口需在 1–65535")
    if scheme not in ("http", "socks5"):
        raise ValueError("仅支持 HTTP 和 SOCKS5")
    for item in cfg["outlets"]:
        if item["id"] != oid and (item["host"].lower(), item["port"]) == (host, int(port)):
            raise ValueError("这个地址已经在池里")
    user, pwd = str(body.get("user") or "").strip(), str(body.get("pass") or "")
    if pwd and not user:
        raise ValueError("请输入用户名")
    if max(len(user.encode()), len(pwd.encode())) > 255:
        raise ValueError("用户名或密码过长")
    return {"type": scheme, "host": host, "port": int(port), "user": user, "pass": pwd,
            "label": str(body.get("label") or "").strip() or host, "kind": "manual"}


def add(cfg: dict, body: dict) -> dict:
    ids = {o["id"] for o in cfg["outlets"]}
    n = 1
    while f"r{n}" in ids:
        n += 1
    oid = f"r{n}"
    o = {"id": oid, **validated(cfg, body)}
    cfg["outlets"].append(o)
    normalize(cfg)
    paths.save_config(cfg)
    return {"ok": True, "id": oid}


def update(cfg: dict, oid: str, body: dict) -> dict:
    o = next((x for x in cfg["outlets"] if x["id"] == oid), None)
    if not o:
        return {"ok": False, "message": "出口不存在"}
    o.update(validated(cfg, {**o, **body}, oid))
    o.update(node="", ms=None, egress="")
    normalize(cfg)
    paths.save_config(cfg)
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
    cfg["removedOutlets"] = sorted(set(cfg.get("removedOutlets", [])) | {oid})
    paths.save_config(cfg)
    return {"ok": True}
