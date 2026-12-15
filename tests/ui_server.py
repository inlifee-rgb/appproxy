"""Isolated HTTP service with deterministic programs, probes, updates and settings."""
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock

tmp = tempfile.TemporaryDirectory()
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ["APPDATA"] = tmp.name
from app import server, paths, core, autostart, update

def program(name):
    p = Path(tmp.name) / name
    if name in ("chrome.exe", "Example App.exe"):
        shutil.copyfile(sys.executable, p)
    else:
        p.touch()
    return str(p)

apps = [
    {"id":str(i),"name":name,"exe":exe,"enabled":i!=2,"path":program(exe),
     "outlet":"office" if i!=2 else None}
    for i,(name,exe) in enumerate([("Chrome","chrome.exe"),("Visual Studio Code","Code.exe"),
                                   ("Edge","msedge.exe"),("Cursor","Cursor.exe")])]
paths.save_config({"apps":apps,"outlets":[{"id":"office","port":7897,"label":"本地代理"}],"ui":{}})
extra=program("Example App.exe")
manual=program("Manual.exe")
core.running_candidates=lambda exclude: [] if extra.lower() in exclude else [
    dict(name="Example App",exe="Example App.exe",path=extra,engine="通用代理",procs=1)]
core.installed_candidates=core.running_candidates
core.matching=lambda a,*args: ([core.ProcInfo(8124,a["exe"],a["path"],"",0)] if a["id"]=="0" else [])
server.snapshot_cached=lambda: ({},[])
core.evidence_from=lambda *args:core.ConnEvidence(8124,total=4,to_port=4)
core.launch_with_outlet=lambda *args,**kw:core.LaunchResult(True,message="已启动，请核对连接")
core.terminate_selected=lambda procs:[p.pid for p in procs]
server._tcp_ok=lambda port,*args:port==7897
server.env_flags=lambda:dict(kernel="mihomo.exe",tun=False,systemProxy=False)
core.probe_port=lambda port,**kw:core.OutletProbe(port,tcp=port==7897,http=port==7897,ms=42)
autostart.is_enabled=Mock(return_value=False)
autostart.registered=lambda:""
server.guard_status="running"
def switch(on):
    autostart.is_enabled.return_value=on
    return True
autostart.enable=lambda:switch(True)
autostart.disable=lambda:switch(False)
update.check=lambda:dict(current=update.APP_VERSION,hasUpdate=False)
httpd=server.serve(0,block=False)
import json
print(json.dumps({"url":f"http://127.0.0.1:{httpd.server_port}/","manual":manual}),flush=True)
try:
    sys.stdin.readline()
finally:
    httpd.shutdown()
    httpd.server_close()
