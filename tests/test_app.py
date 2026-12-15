"""Windows regression tests. Run with python -m unittest discover -s tests -v."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch, Mock, MagicMock

import requests

sandbox = tempfile.TemporaryDirectory()
with patch.dict(os.environ, APPDATA=sandbox.name):
    from app import autostart, core, gemini, guard, icons, outlets, paths, relay, server, shell, update, win_tcp


class App(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = patch.dict(os.environ, APPDATA=sandbox.name)
        cls.env.start()
        assert Path(sandbox.name) in server.CONFIG.parents
        cls.httpd = server.serve(0, block=False)
        cls.url = "http://127.0.0.1:%d/api/" % cls.httpd.server_port
        cls.http = requests.Session()
        cls.http.trust_env = False

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.http.close()
        cls.env.stop()

    def setUp(self):
        self.fake = Path(sandbox.name) / "Test App.exe"
        self.fake.touch()
        self.cfg = {"apps": [], "outlets": [], "ui": {}}
        paths.save_config(self.cfg)
        guard._last_take.clear()
        server._tcp_cache.clear()

    def post(self, route, **kw):
        return self.http.post(self.url + route, json=kw, timeout=5).json()

    def get(self, route):
        return self.http.get(self.url + route, timeout=5).json()

    def test_native_icons(self):
        from io import BytesIO
        from PIL import Image
        import shutil
        app = self.fake.with_name("程序 名称.exe")
        shutil.copyfile(sys.executable, app)
        aid = self.post("apps/add", path=str(app))["id"]
        key = self.get("state")["apps"][0]["iconKey"]
        self.assertRegex(key, r"^[0-9a-f]{32}$")
        url = self.url + "icon/" + key
        r = self.http.get(url,timeout=3)
        self.assertEqual(r.headers["Content-Type"],"image/png")
        self.assertIn("private",r.headers["Cache-Control"])
        image = Image.open(BytesIO(r.content))
        self.assertEqual((image.size,image.mode), ((64,64),"RGBA"))
        self.assertIsNotNone(image.getbbox())
        hits = icons._extract.cache_info().hits
        self.assertEqual(r.content,self.http.get(url,timeout=3).content)
        self.assertGreater(icons._extract.cache_info().hits, hits)
        self.assertTrue(self.post("apps/remove",appId=aid)["ok"])
        app.write_bytes(b"empty")
        self.assertNotEqual(key,icons.register(str(app)))

    def test_new_electron_is_automatic(self):
        import shutil
        desktop, _ = self.claude_paths()
        app = Path(desktop).with_name("全新工具 2026.exe")
        shutil.copyfile(sys.executable, app)
        self.assertNotIn(app.name.lower(),core.INJECT_FLAGS)
        with patch.object(server,"_reachable",return_value=True):
            self.post("outlets/add",host="127.0.0.1",port=7897)
            aid = self.post("apps/add",path=str(app))["id"]
            state = self.get("state")["apps"][0]
            self.assertEqual((state["id"],state["engine"],state["port"]), (aid,"--proxy-server",7897))
            self.assertTrue(state["manualOnly"])
            old = state["iconKey"]
            self.assertTrue(icons.lookup(old))
            other = Path(os.environ["WINDIR"]) / "System32" / "notepad.exe"
            shutil.copyfile(other,app)
            new = self.get("state")["apps"][0]["iconKey"]
            self.assertNotEqual(old,new)
            self.assertTrue(icons.lookup(new))
            self.assertNotEqual(icons.lookup(old),icons.lookup(new))

    def test_icon_candidates_and_fallback(self):
        self.assertFalse(icons.register("relative.exe"))
        self.assertFalse(icons.register(str(server.CONFIG)))
        self.assertFalse(icons.register(r"\\example.invalid\test\program.exe"))
        candidate = dict(path=str(self.fake), exe=self.fake.name, name="Test App")
        with patch.object(core,"running_candidates",return_value=[candidate]), patch.object(
                core,"installed_candidates",return_value=[dict(candidate)]):
            groups = self.get("candidates")
            key = groups["installed"][0]["iconKey"]
            self.assertEqual(key, groups["running"][0]["iconKey"])
        for token in [key, "f"*32, "unknown?path=notepad.exe"]:
            self.assertEqual(self.http.get(self.url+"icon/"+token,timeout=3).status_code,204)
        with patch.object(icons,"_extract") as extract:
            self.assertIsNone(icons.lookup(sys.executable))
            extract.assert_not_called()

    def test_identity_assets(self):
        self.assertTrue(shell.app_alive(self.httpd.server_port))
        for file in ("", "real.js", "update.js", "miao-cat.svg", "paws.js", "add.js", "outlet-add.js", "kitty-drag.js"):
            r = self.http.get(self.url[:-4] + file)
            self.assertEqual(r.status_code, 200)
            self.assertGreater(len(r.content), 50)
        self.assertEqual(self.get("state")["apps"], [])
        self.assertTrue(self.post("ready")["ok"])
        self.assertTrue(server.painted.is_set())

    def test_conflict(self):
        with patch.object(shell, "app_alive", return_value=False), patch.object(
                server, "serve", side_effect=OSError), self.assertRaises(RuntimeError):
            shell._start_service()

    def test_errors(self):
        server.CONFIG.write_text("{", encoding="utf-8")
        self.assertFalse(self.get("state")["ok"])
        self.assertEqual(server.CONFIG.read_text(), "{")
        self.assertEqual(self.http.post(self.url + "settings", json=[], timeout=2).status_code, 400)
        self.assertEqual(self.http.post(self.url + "settings", json={},
                                       headers={"Origin": "https://example.org"}).status_code, 403)

    def test_apps(self):
        path = str(self.fake)
        for bad in (sandbox.name, path + "x", str(server.CONFIG)):
            self.assertFalse(self.post("apps/add", path=bad)["ok"])
        aid = self.post("apps/add", path='"' + path + '"')["id"]
        self.assertFalse(self.post("apps/add", path=path)["ok"])
        self.assertFalse(self.post("outlet", appId=aid, outlet="follow")["ok"])
        self.assertTrue(self.post("apps/remove", appId=aid)["ok"])
        self.assertFalse(self.post("apps/remove", appId=aid)["ok"])

    def test_discovery(self):
        app = ("test", "Mock", self.fake.name, [str(self.fake)])
        outlet = {"id": "auto42", "port": 42, "label": "mock"}
        with patch.object(core, "APP_CANDIDATES", [app]), patch.object(
                core, "autodetect_outlets", return_value=[outlet]), patch.object(server, "_tcp_ok", return_value=True):
            server.bootstrap()
            self.assertEqual(self.get("state")["apps"][0]["outlet"], "auto42")
            self.assertTrue(self.post("outlet", appId="test", outlet=None)["ok"])
            server.bootstrap()
            self.assertIsNone(server.load_config()["apps"][0]["outlet"])
            self.post("apps/remove", appId="test")
            self.post("outlets/remove", id="auto42")
            server.bootstrap()
            self.assertFalse(server.load_config()["apps"] or server.load_config()["outlets"])

    def test_outlets(self):
        for host, port in [("", 1), ("http://x", 80), ("a", "12a"), ("999.0.0.1", 2), ("x", 65536)]:
            self.assertFalse(self.post("outlets/add", host=host, port=port)["ok"])
        oid = self.post("outlets/add", host="localhost", port=45112)["id"]
        self.assertFalse(self.post("outlets/add", host="localhost", port=45112)["ok"])
        self.assertFalse(self.post("outlets/update", id=oid, port=0)["ok"])
        self.assertTrue(self.post("outlets/update", id=oid, label="renamed", type="socks5")["ok"])
        self.assertEqual(self.get("state")["outlets"][0]["label"], "renamed")
        aid = self.post("apps/add", path=str(self.fake))["id"]
        self.assertTrue(self.post("outlet", appId=aid, outlet=oid)["ok"])
        self.assertTrue(self.post("settings", master=False)["ok"])
        st = self.get("state")
        self.assertFalse(st["ui"]["master"])
        self.assertEqual(st["apps"][0]["outlet"], oid)
        self.assertIsNone(st["apps"][0]["port"])
        self.post("settings", master=True)
        self.assertEqual(self.get("state")["apps"][0]["port"], 45112)
        self.assertTrue(self.post("outlets/remove", id=oid)["ok"])
        self.assertIsNone(self.get("state")["apps"][0]["outlet"])

    def test_parallel_config(self):
        def add(i):
            return self.post("outlets/add", host="localhost", port=41000+i)["ok"]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(add, i) for i in range(12)]
            for _ in range(50):
                self.assertIn("outlets", guard.load_config())
            self.assertTrue(all(j.result() for j in jobs))
        self.assertEqual(len(server.load_config()["outlets"]), 12)

    def test_commands(self):
        args = ("203.0.113.9", "socks5")
        self.assertEqual(core.build_command("chrome.exe", 88, *args)[1], "--proxy-server=socks5://203.0.113.9:88")
        self.assertIn("-DsocksProxyHost=203.0.113.9", core.build_command("java.exe", 88, *args))
        self.assertEqual(core.build_env(88, *args)["HTTPS_PROXY"], "socks5://203.0.113.9:88")
        self.assertNotIn("ALL_PROXY", core.build_env(None))

    def test_evidence(self):
        rows = [win_tcp.Row(1, 5, "127.0.0.1", 1, h, 8888) for h in ("127.0.0.1", "203.0.113.9", "203.0.113.10")]
        for host, direct in [("127.0.0.1", 2), ("203.0.113.9", 1)]:
            ev = core.evidence_from(rows, [1], 8888, host)
            self.assertEqual((ev.to_port, ev.direct), (1, direct))
        self.assertEqual(core.evidence_from(rows, [2], 8888).total, 0)

    def test_auth_relay(self):
        oid = self.post("outlets/add", type="socks5", host="localhost", port=9987, user="test", **{"pass":"dummy"})["id"]
        cfg = server.load_config()
        o = cfg["outlets"][0]
        self.assertIsNone(outlets.effective(cfg, o))
        relay.sync(cfg)
        self.addCleanup(relay.stop_all)
        eff = outlets.effective(cfg, o)
        self.assertEqual(eff["scheme"], "http")
        state = self.get("state")["outlets"][0]
        self.assertNotIn("pass", state)
        self.assertNotIn("user", state)
        with patch.object(core, "probe_port", return_value=core.OutletProbe(1)) as probe:
            self.get("probe?id=" + oid)
            probe.assert_called_once_with(eff["port"], host="127.0.0.1", scheme="http")

    def test_offline_probe(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.assertFalse(core.probe_port(sock.getsockname()[1], tcp_timeout=.1).tcp)

    def test_guard(self):
        exe = str(Path(sandbox.name) / "chrome.exe")
        app = dict(id="c", name="test", path=exe, exe="chrome.exe", outlet="r", enabled=True)
        cfg = dict(apps=[app], outlets=[dict(id="r", host="127.0.0.1", port=2000, type="http")])
        fresh = core.ProcInfo(123, "chrome.exe", exe, exe, time.time())
        old = core.ProcInfo(124, "chrome.exe", exe, exe, time.time()-100)
        other = core.ProcInfo(125, "chrome.exe", "C:/Elsewhere/chrome.exe", exe, time.time())
        proxied = core.ProcInfo(126, "chrome.exe", exe, exe + " --proxy-server=socks5://localhost:2", time.time())
        with patch.object(guard, "load_config", return_value=cfg), patch.object(
                core, "find_processes") as find, patch.object(socket, "create_connection") as tcp, patch.object(
                core, "launch_with_outlet", return_value=core.LaunchResult(True)) as launch:
            for subset in ([old], [old,fresh], [other], [proxied]):
                find.return_value = subset
                self.assertEqual(guard.tick(True), 0)
            find.return_value = [fresh]
            tcp.side_effect = OSError()
            self.assertEqual(guard.tick(True), 0)
            tcp.side_effect = None
            cfg["ui"] = {"master": False}
            self.assertEqual(guard.tick(True), 0)
            cfg["ui"]["master"] = True
            self.assertEqual(guard.tick(True), 1)
            self.assertEqual(guard.tick(True), 0)
            self.assertEqual(launch.call_count, 1)
            self.assertEqual(launch.call_args.kwargs["expected"], [fresh])

    def claude_paths(self):
        desktop = Path(sandbox.name) / "WindowsApps" / "Claude_6.0_x64__test" / "app" / "claude.exe"
        (desktop.parent / "resources").mkdir(parents=True, exist_ok=True)
        for relative in ["claude.exe", "resources/app.asar", "resources.pak", "icudtl.dat"]:
            (desktop.parent / relative).touch()
        cli = Path(sandbox.name) / "cli" / "claude.exe"
        cli.parent.mkdir(exist_ok=True)
        cli.touch()
        return str(desktop), str(cli)

    def test_candidate_filter(self):
        self.assertFalse(core._usable("Virtual", "vmmemWSL"))
        self.assertTrue(core._usable("Test", str(self.fake)))
        me=self.fake.with_name("AppProxy.exe")
        me.touch()
        self.assertFalse(core._usable("AppProxy", str(me)))
        self.assertFalse(self.post("apps/add", path=str(me))["ok"])

    def test_generic_add_and_switch(self):
        path = str(self.fake)
        with patch.object(server, "_reachable", side_effect=lambda o:o["port"]==8902), patch.object(
                server, "snapshot_cached", return_value=({},[])), patch.object(core, "matching", return_value=[]):
            first = self.post("outlets/add", host="127.0.0.1", port=8901)["id"]
            aid = self.post("apps/add", path=path)["id"]
            self.assertEqual(first, self.get("state")["apps"][0]["outlet"])
            self.assertFalse(self.post("launch", appId=aid)["ok"])
            self.post("apps/remove", appId=aid)
            second = self.post("outlets/add", host="127.0.0.1", port=8902)["id"]
            aid = self.post("apps/add", path=path)["id"]
            app = self.get("state")["apps"][0]
            self.assertTrue(app["generic"] and app["enabled"] and not app["monitorOnly"])
            self.assertEqual((app["port"], app["outlet"]), (8902, second))
            with patch.object(core, "launch_with_outlet", return_value=core.LaunchResult(True)) as run:
                self.assertTrue(self.post("launch", appId=aid, expectedOutlet=second)["ok"])
                self.assertEqual(run.call_args.args, (path,8902))
                self.post("settings", master=False)
                self.assertFalse(self.post("launch", appId=aid, expectedOutlet=second)["ok"])
                self.post("settings", master=True)
                self.post("outlet", appId=aid, outlet=None)
                self.assertFalse(self.post("launch", appId=aid, expectedOutlet=second)["ok"])
                self.assertEqual(run.call_count,1)
                self.assertFalse(server.load_config()["apps"][0]["enabled"])

    def test_generic_env(self):
        flag = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"
        with patch.dict(os.environ, {flag:"--disable-gpu","HTTP_PROXY":"unrelated"}):
            env = core.build_env(8888, "localhost", "socks5", embedded=True)
            url = "socks5://localhost:8888"
            for k in ("HTTP_PROXY","HTTPS_PROXY","ALL_PROXY","http_proxy","https_proxy","all_proxy"):
                self.assertEqual(env[k],url)
            self.assertEqual(env[flag],"--disable-gpu --proxy-server="+url)
            self.assertTrue(env["QTWEBENGINE_CHROMIUM_FLAGS"].endswith("--proxy-server="+url))
            self.assertEqual(os.environ[flag],"--disable-gpu")
            self.assertEqual(os.environ["HTTP_PROXY"],"unrelated")
            self.assertNotIn("HTTP_PROXY",core.build_env(None,embedded=True))
            self.assertEqual(core.build_env(8080)[flag],"--disable-gpu")
        self.assertFalse(core.can_auto_restart(str(self.fake)))
        self.assertEqual(core.inject_kind(r"C:\Windows\System32\svchost.exe"),"hijack")
        folder=self.fake.parent / "unpacked"
        (folder/"resources/app").mkdir(parents=True,exist_ok=True)
        for f in ("resources/app/package.json","resources.pak","icudtl.dat","new.exe"):
            (folder/f).touch()
        self.assertEqual(core.inject_kind(str(folder/"new.exe")), "chromium")

    def test_embedded_ownership(self):
        self.cfg["outlets"]=[dict(id="one",port=7897)]
        self.cfg["apps"]=[dict(id="viewer",name="Viewer",exe=self.fake.name,
                               path=str(self.fake),enabled=True,outlet="one")]
        paths.save_config(self.cfg)
        key="msedgewebview2.exe"
        root=core.ProcInfo(100,self.fake.name,str(self.fake),"",10)
        children=[core.ProcInfo(pid,key,"","",stamp,ppid=ppid)
                  for pid,ppid,stamp in [(8,7,13),(7,100,12),(9,100,5),(12,200,15),(13,12,16)]]
        sources={root.exe.lower():[root],key:children}
        rows=[win_tcp.Row(pid,5,"127.0.0.1",1,"127.0.0.1",7897) for pid in (9,12,13)]
        with patch.object(server,"snapshot_cached",return_value=(sources,rows)), patch.object(
                server, "_reachable", return_value=True), patch.object(core,"matching",return_value=[root]):
            def state():
                return self.get("state")["apps"][0]
            before=state()
            self.assertEqual((before["helperCount"],before["pids"],before["mainPids"]),(2,[100],[100]))
            self.assertEqual(before["evidence"]["to_port"],0)
            self.assertTrue(before["needsRestart"])
            rows.append(win_tcp.Row(8,5,"127.0.0.1",1,"127.0.0.1",7897))
            rows.append(win_tcp.Row(7,5,"127.0.0.1",1,"192.0.2.1",443))
            active=state()
            self.assertFalse(active["needsRestart"])
            self.assertEqual((active["evidence"]["to_port"],active["evidence"]["direct"]),(1,1))
            with patch.object(core,"terminate_selected",return_value=[100]) as stop:
                self.assertFalse(self.post("kill",appId="viewer",pids=[7,8,100])["ok"])
                self.assertTrue(self.post("kill",appId="viewer",pids=[100])["ok"])
                stop.assert_called_once_with([root])

    def test_store_upgrade(self):
        base=Path(sandbox.name)/"WindowsApps"
        old=base/"Vendor.Test_1.0.0.0_x64__test"/"app"/"client.exe"
        new=base/"Vendor.Test_2.0.0.0_x64__test"/"app"/"client.exe"
        new.parent.mkdir(parents=True,exist_ok=True)
        new.touch()
        self.cfg["apps"]=[dict(exe=old.name,path=str(old))]
        paths.save_config(self.cfg)
        with patch.object(paths,"_registered_packages", return_value=[new.parents[1].name]) as packages:
            self.assertEqual(server.load_config()["apps"][0]["path"], str(new))
            packages.assert_called_with("Vendor.Test_test")
            self.assertEqual(guard.load_config()["apps"][0]["path"], str(new))
            packages.return_value=["Vendor.Test_3.0.0.0_x64__other"]
            self.assertEqual(server.load_config()["apps"][0]["path"], str(old))
            self.assertEqual(json.loads(server.CONFIG.read_text())["apps"][0]["path"], str(old))

    def test_tray_uses_latest_settings(self):
        from app import tray, launch
        self.cfg["apps"]=[dict(id="v",name="Viewer",exe=self.fake.name,path=str(self.fake),
                               enabled=True,outlet="a")]
        self.cfg["outlets"]=[dict(id="a",port=8101),dict(id="b",port=8102)]
        paths.save_config(self.cfg)
        self.assertIn("代理启动",str(tray.menu(tray.proxy_apps(self.cfg))))
        with patch.object(server,"_reachable",return_value=True), patch.object(
                core,"launch_with_outlet",return_value=core.LaunchResult(True)) as run:
            self.post("outlet",appId="v",outlet="b")
            self.assertTrue(launch.start_app("v",require_proxy=True).ok)
            self.assertEqual(run.call_args.args,(str(self.fake),8102))
            self.assertFalse(run.call_args.kwargs.get("kill_existing"))
            self.post("settings",master=False)
            self.assertFalse(launch.start_app("v",require_proxy=True).ok)
            self.assertFalse(tray.proxy_apps(server.load_config()))
            self.post("apps/remove",appId="v")
            self.assertFalse(launch.start_app("v",require_proxy=True).ok)
            self.assertEqual(run.call_count,1)

    def test_claude_engines(self):
        desktop, cli = self.claude_paths()
        self.assertEqual(core.inject_kind(desktop.upper()), "chromium")
        self.assertEqual(core.build_command(desktop, 7897), [desktop, "--proxy-server=http://127.0.0.1:7897"])
        self.assertEqual(core.build_command(desktop, None), [desktop])
        self.assertEqual(core.build_command(desktop, 8080, "localhost", "socks5")[1],
                         "--proxy-server=socks5://localhost:8080")
        self.assertEqual(core.inject_kind(cli), "env")
        self.assertEqual(core.build_command(cli, 7897), [cli])
        self.assertEqual(core.inject_kind("unlisted.exe"), "auto")
        procs = [Mock(info={"name":"claude.exe", "exe":p}) for p in (desktop, cli)]
        with patch.object(core.psutil, "process_iter", return_value=procs):
            self.assertEqual({p["path"]:p["engine_key"] for p in core.running_candidates(set())},
                             {desktop:"chromium", cli:"env"})

    def test_claude_api(self):
        desktop, cli = self.claude_paths()
        main = core.ProcInfo(1, "claude.exe", desktop, desktop, 10)
        helper = core.ProcInfo(2, main.exe, desktop, desktop, 11, ("--type=utility",))
        shell_proc = core.ProcInfo(3, main.exe, cli, cli, 12)
        procs = [main, helper, shell_proc]
        network = [win_tcp.Row(3, 5, "127.0.0.1", 1, "127.0.0.1", 7897)]
        with patch.object(server, "_reachable", return_value=True), patch.object(
                server, "snapshot_cached", return_value=({main.exe: procs}, network)), patch.object(
                core, "find_processes", return_value=procs), patch.object(
                core, "launch_with_outlet", return_value=core.LaunchResult(True)) as launch:
            self.post("outlets/add", host="127.0.0.1", port=7897)
            aid = self.post("apps/add", path=desktop)["id"]
            a = self.get("state")["apps"][0]
            self.assertEqual(a["name"], "Claude Desktop")
            self.assertEqual(a["engine"], "--proxy-server")
            self.assertIn("--proxy-server=http://127.0.0.1:7897", a["command"])
            self.assertEqual((a["procCount"], a["mainPids"], a["evidence"]["to_port"]), (2,[1],0))
            self.assertTrue(a["needsRestart"])
            self.assertFalse(a["webApp"])
            with patch.object(server, "_reachable", return_value=False):
                self.assertFalse(self.post("launch", appId=aid, mainPids=[1])["ok"])
                launch.assert_not_called()
            self.assertTrue(self.post("launch", appId=aid, mainPids=[1])["ok"])
            self.assertEqual(launch.call_args.args, (desktop,7897))
            self.assertEqual(launch.call_args.kwargs["expected"], [main])
            main.args = ("--proxy-server=http://127.0.0.1:7897",)
            network.append(win_tcp.Row(2,5,"127.0.0.1",2,"127.0.0.1",7897))
            live = self.get("state")["apps"][0]
            self.assertFalse(live["needsRestart"])
            self.assertEqual(live["evidence"]["to_port"], 1)

    def test_claude_guard(self):
        desktop, cli = self.claude_paths()
        cfg = dict(apps=[dict(id=str(i), name="claude", path=p, exe="claude.exe", outlet="o", enabled=True)
                         for i,p in enumerate([cli,desktop])],
                   outlets=[dict(id="o", host="127.0.0.1", port=7897, type="http")])
        fresh = core.ProcInfo(2,"claude.exe",desktop,desktop,time.time())
        other = core.ProcInfo(1,"claude.exe",cli,cli,time.time())
        with patch.object(guard,"load_config",return_value=cfg), patch.object(
                core,"find_processes",return_value=[other,fresh]), patch.object(socket,"create_connection"), patch.object(
                core,"launch_with_outlet",return_value=core.LaunchResult(True)) as launch:
            self.assertEqual(guard.tick(True),1)
            self.assertEqual(launch.call_args.args[0],desktop)
            self.assertEqual(launch.call_args.kwargs["expected"],[fresh])
            self.assertEqual(guard.tick(True),0)

    def test_electron_and_chatgpt(self):
        desktop, _ = self.claude_paths()
        chat = Path(desktop).with_name("ChatGPT.exe")
        chat.touch()
        path = str(chat)
        for exe in (chat,chat.with_name("NewApp.exe")):
            self.assertEqual(core.inject_kind(str(exe)), "chromium")
            self.assertFalse(core.can_auto_restart(str(exe)))
        self.assertEqual(core.inject_kind(str(chat.with_name("Gemini.exe"))), "gemini")
        self.assertEqual(core.inject_kind(str(chat.with_name("CrashpadHandler.exe"))), "hijack")
        self.assertFalse(core.can_auto_restart("codex.exe"))
        main = core.ProcInfo(1,chat.name,path,path,time.time())
        child = core.ProcInfo(2,chat.name,path,path,time.time(),("--type=utility",))
        rows = [win_tcp.Row(2,5,"127.0.0.1",n,"127.0.0.1",7897) for n in range(8)]
        with patch.object(server,"_reachable",return_value=True), patch.object(
                server,"snapshot_cached",return_value=({chat.name.lower():[main,child]}, rows)):
            self.post("outlets/add",host="127.0.0.1",port=7897)
            self.post("apps/add",path=path)
            a = self.get("state")["apps"][0]
            self.assertTrue(a["manualOnly"])
            self.assertFalse(a["needsRestart"])
            self.assertEqual(a["evidence"]["to_port"],8)
            self.assertEqual(a["evidence"]["direct"],0)
            self.assertIn("--proxy-server=http://127.0.0.1:7897", a["command"])
            rows.clear()
            self.assertFalse(self.get("state")["apps"][0]["needsRestart"])
            rows.append(win_tcp.Row(2,5,"127.0.0.1",6400,"203.0.113.1",443))
            self.assertTrue(self.get("state")["apps"][0]["needsRestart"])
            with patch.object(core,"find_processes",return_value=[main,child]), patch.object(
                    core,"launch_with_outlet") as launch:
                self.assertEqual(guard.tick(True),0)
                launch.assert_not_called()

    def test_service_start(self):
        from app import runtime, tray
        with patch.object(shell,"daemon_status",return_value="stopped"), patch.object(
                server,"guard_status","stopped"), patch.object(runtime,"spawn") as launch:
            self.assertTrue(self.post("service/start")["ok"])
            launch.assert_called_once_with("--tray")
            tray.open_panel()
            self.assertEqual(launch.call_args.args, ())
        with patch.object(runtime,"active",return_value=True) as event:
            tray.stop_background()
            event.assert_called_once_with("background",signal=True)
        self.assertNotEqual(runtime.event_name("window"),runtime.event_name("background"))
        self.assertNotEqual(runtime.event_name("window"),runtime.event_name("window",str(self.fake)))
        with patch.object(sys,"frozen",True,create=True),patch.object(sys,"executable",r"C:\Demo\AppProxy.exe"),patch.object(
                autostart,"registered",return_value=r'"C:\Demo\AppProxy.exe" --tray'):
            self.assertTrue(autostart.is_enabled())

    def test_chromium_children(self):
        exe = Path(sandbox.name) / "msedge.exe"
        exe.touch()
        path = str(exe)
        main = core.ProcInfo(10, exe.name, path, path, 1)
        helper = core.ProcInfo(11, exe.name, path, path + " --type=utility", 2)
        other = core.ProcInfo(12, exe.name, path, path, 3)
        for changed in (other, core.ProcInfo(10, exe.name, path, path, 4)):
            with patch.object(core, "matching", return_value=[changed, helper]), patch.object(
                    core, "terminate_selected") as stop:
                self.assertFalse(core.launch_with_outlet(path, 7897, True, expected=[main]).ok)
                stop.assert_not_called()
        with patch.object(core, "matching", side_effect=[[main, helper], [helper], [other, helper]]), patch.object(
                core, "terminate_selected") as stop, patch.object(subprocess, "Popen") as spawn:
            result = core.launch_with_outlet(path, 7897, True, expected=[main])
            self.assertEqual(result.pids, [12])
            stop.assert_called_once_with([main])
            self.assertIn("--proxy-server=http://127.0.0.1:7897", spawn.call_args.args[0])

    def test_edge_restart(self):
        path = str(Path(sandbox.name) / "msedge.exe")
        main = core.ProcInfo(10, "msedge.exe", path, path, 1)
        helper = core.ProcInfo(12, main.exe, path, path, 2, ("--type=renderer",))
        self.cfg["apps"] = [dict(id="e", name="Edge", exe=main.exe, path=path, outlet="r", enabled=True)]
        self.cfg["outlets"] = [dict(id="r", host="127.0.0.1", port=7897, type="http")]
        paths.save_config(self.cfg)
        with patch.object(server, "_reachable", return_value=True), patch.object(
                server, "snapshot_cached", return_value=({main.exe: [main, helper]}, [])):
            a = self.get("state")["apps"][0]
            self.assertTrue(a["needsRestart"])
            self.assertEqual(a["mainPids"], [10])
            main.args = ("--proxy-server=http://127.0.0.1:7897",)
            self.assertFalse(self.get("state")["apps"][0]["needsRestart"])
            with patch.object(core, "find_processes", return_value=[main, helper]), patch.object(
                    core, "launch_with_outlet", return_value=core.LaunchResult(True)) as launch:
                self.assertFalse(self.post("launch", appId="e", pids=[10], mainPids=[9])["ok"])
                self.assertFalse(self.post("kill", appId="e", pids=[10], mainPids=[10])["ok"])
                self.assertTrue(self.post("launch", appId="e", pids=[10, 11], mainPids=[10])["ok"])
                self.assertEqual(launch.call_args.kwargs["expected"], [main])

    def test_gemini_isolation(self):
        path = str(Path(sandbox.name) / "msedge.exe")
        native = str(Path(sandbox.name) / "Gemini.exe")
        Path(native).touch()
        self.assertEqual(core.build_command(native, 7897), [native])
        self.assertFalse(core.launch_with_outlet(native, 7897).ok)
        eff = dict(host="127.0.0.1", port=7897, scheme="http")
        cmd = gemini.command(path, eff)
        self.assertIn("--app=https://gemini.google.com/app", cmd)
        self.assertIn("--proxy-server=http://127.0.0.1:7897", cmd)
        normal = core.ProcInfo(2, "msedge.exe", path, path, 1)
        web = core.ProcInfo(3, normal.exe, path, path, 1, tuple(cmd[1:]))
        worker = core.ProcInfo(4, normal.exe, path, path, 2, ("--type=utility",), 3)
        stale = core.ProcInfo(5, normal.exe, path, path, 0, ("--type=utility",), 3)
        rows = [normal, worker, web, stale]
        self.assertEqual(core.matching({"path":path}, rows), [normal, stale])
        self.assertEqual(gemini.partition(rows)[0], [worker, web])
        self.cfg["apps"] = [dict(id="g", name="Gemini", exe="Gemini.exe", path=native, outlet="r", enabled=True)]
        self.cfg["outlets"] = [dict(id="r", host="127.0.0.1", port=7897, type="http")]
        paths.save_config(self.cfg)
        self.assertIn("msedge.exe", server._watched_names())
        conns = [win_tcp.Row(4,5,"127.0.0.1",1234,"127.0.0.1",7897),
                 win_tcp.Row(2,5,"127.0.0.1",5678,"203.0.113.1",443)]
        with patch.object(gemini, "browser", return_value=path), patch.object(
                server, "snapshot_cached", return_value=({normal.exe: rows}, conns)), patch.object(
                server, "_reachable", return_value=True):
            state = self.get("state")["apps"][0]
            self.assertTrue(state["webApp"])
            self.assertEqual(state["evidence"]["to_port"], 1)
            self.assertEqual(state["evidence"]["direct"], 0)
            self.assertFalse(state["needsRestart"])
            with patch.object(core, "find_processes", return_value=rows), patch.object(subprocess, "Popen") as spawn:
                self.assertFalse(gemini.launch({**eff, "port":8888}).ok)
                spawn.assert_not_called()
                self.assertTrue(gemini.launch(eff).ok)
                self.assertEqual(spawn.call_args.args[0], cmd)
            with patch.object(gemini, "launch", return_value=core.LaunchResult(True)) as launch, patch.object(
                    core, "terminate_selected") as stop:
                self.assertFalse(self.post("kill", appId="g", pids=[3,4])["ok"])
                self.assertFalse(self.post("launch", appId="g", pids=[])["ok"])
                self.assertTrue(self.post("launch", appId="g", webApp=True)["ok"])
                self.assertEqual(launch.call_count, 1)
                self.post("settings", master=False)
                self.assertFalse(self.post("launch", appId="g", webApp=True)["ok"])
                stop.assert_not_called()

    def test_gemini_guard(self):
        with patch.object(guard, "load_config", return_value={"outlets": [], "apps": [
                dict(id="g", enabled=True, path="Gemini.exe", outlet="r")]}), patch.object(
                core, "matching") as matching, patch.object(gemini,"browser",return_value=""):
            self.assertEqual(guard.tick(True), 0)
            matching.assert_not_called()
            self.assertFalse(gemini.launch({}).ok)

    def test_real_child(self):
        import shutil
        exe = Path(sandbox.name) / "qa-sleep.exe"
        shutil.copy2(Path(os.environ["WINDIR"]) / "System32" / "ping.exe", exe)
        result = core.launch_with_outlet(str(exe), None, args=("-n","10","127.0.0.1"))
        self.assertTrue(result.ok)
        aid = self.post("apps/add", path=str(exe))["id"]
        self.assertFalse(self.post("kill", appId=aid, pids=[])["ok"])
        self.assertEqual(self.post("kill", appId=aid, pids=result.pids)["killed"], result.pids)

    def test_autostart(self):
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", r"C:\My App\AppProxy.exe"):
            self.assertEqual(autostart.command_line(), r'"C:\My App\AppProxy.exe" --tray')
        with patch.object(autostart, "disable", return_value=True) as disable:
            self.assertTrue(self.post("settings", autostart=False)["ok"])
            disable.assert_called_once()

    def test_update(self):
        self.assertFalse(update.newer("v1.0", "1.0.0"))
        self.assertTrue(update.newer("1.10", "1.9"))
        self.assertIsNone(update._pick_asset({"assets":[{"name":"test.zip"}]}))
        with patch.object(requests, "get", side_effect=OSError()):
            self.assertTrue(update.check()["error"])
        with patch.object(sys, "frozen", True, create=True), patch.object(update, "check", return_value={
                "url":"https://example.org", "hasUpdate":True}):
            self.assertFalse(update.apply("https://example.org")["ok"])

    def test_download(self):
        url = "https://github.com/"+update.repo()+"/releases/download/v1.0/AppProxy.exe"
        binary = MagicMock()
        binary.__enter__.return_value.iter_content.return_value = [b"x"*1048577]
        with patch.object(sys, "frozen", True, create=True), patch.object(update, "check", return_value={
                "url":url, "hasUpdate":True}), patch.object(requests, "get", side_effect=[Mock(text="wrong"),binary]), patch.object(
                subprocess,"Popen") as proc, patch.object(tempfile,"mkdtemp",return_value=sandbox.name):
            self.assertIn("校验失败", update.apply(url)["message"])
            proc.assert_not_called()

    def test_follow_migration(self):
        self.cfg["outlets"] = [{"id":"local","port":7897}]
        app = {"id":"a","enabled":True,"outlet":"follow"}
        self.cfg["apps"] = [app]
        paths.save_config(self.cfg)
        with patch.object(server,"_tcp_ok",return_value=False):
            self.assertEqual(server.load_config()["apps"][0]["outlet"],"follow")
        with patch.object(server,"_tcp_ok",return_value=True):
            self.assertEqual(server.load_config()["apps"][0]["outlet"],"local")
            self.cfg["outlets"].append({"id":"other","port":7898})
            paths.save_config(self.cfg)
            self.assertEqual(server.load_config()["apps"][0]["outlet"],"follow")

    def test_http_relay(self):
        # 所有端点都在本机，没有外网请求。
        with socket.socket() as upstream, socket.socket() as client:
            upstream.bind(("127.0.0.1",0))
            upstream.listen()
            upstream.settimeout(3)
            r = relay.Relay(0,"127.0.0.1",upstream.getsockname()[1],"http","demo","dummy")
            self.assertTrue(r.start())
            self.addCleanup(r.stop)
            client.settimeout(3)
            client.connect(r._srv.getsockname())
            client.sendall(b"GET http://example.test/a HTTP/1.1\r\nHost: example.test\r\n\r\n")
            with upstream.accept()[0] as peer:
                peer.settimeout(3)
                req = relay._read_until(peer,b"\r\n\r\n")
                self.assertIn(b"GET http://example.test/a",req)
                self.assertIn(b"Proxy-Authorization: Basic ",req)
                peer.sendall(b"HTTP/1.1 200 OK\r\n\r\nexample")
                self.assertIn(b"example",client.recv(128))

    def test_socks_relay(self):
        with socket.socket() as upstream, socket.socket() as client:
            upstream.bind(("127.0.0.1",0))
            upstream.listen()
            upstream.settimeout(3)
            r=relay.Relay(0,"127.0.0.1",upstream.getsockname()[1],"socks5","demo","dummy")
            self.assertTrue(r.start())
            self.addCleanup(r.stop)
            client.settimeout(3)
            client.connect(r._srv.getsockname())
            client.sendall(b"CONNECT example.test:443 HTTP/1.1\r\n\r\n")
            with upstream.accept()[0] as peer:
                peer.settimeout(3)
                self.assertEqual(relay._exact(peer,4),bytes([5,2,0,2]))
                peer.sendall(bytes([5,2]))
                self.assertEqual(relay._exact(peer,12),b"\x01\x04demo\x05dummy")
                peer.sendall(bytes([1,0]))
                self.assertEqual(relay._exact(peer,5),bytes([5,1,0,3,12]))
                self.assertEqual(relay._exact(peer,14),b"example.test\x01\xbb")
                peer.sendall(bytes([5,0,0,1])+bytes(6))
                self.assertIn(b"200",client.recv(128))
                client.sendall(b"echo")
                self.assertEqual(relay._exact(peer,4),b"echo")

    def test_live_tcp(self):
        with socket.socket() as srv, socket.socket() as client:
            srv.bind(("127.0.0.1",0))
            srv.listen()
            client.connect(srv.getsockname())
            with srv.accept()[0]:
                ev=core.evidence_from(win_tcp.rows(), [os.getpid()],srv.getsockname()[1])
                self.assertGreaterEqual(ev.to_port,1)

    def test_browser_mode(self):
        with patch.object(shell,"_start_service",return_value=False), patch.object(
                shell.webbrowser,"open",return_value=True) as launch:
            shell.open_in_browser()
            launch.assert_called_once_with(shell.URL)
        with patch.object(shell.webbrowser,"open",return_value=True), patch.object(
                server,"last_activity",time.monotonic()-121), patch.object(time,"sleep") as wait:
            shell._browser(True)
            wait.assert_not_called()

    def test_autostart_access(self):
        import winreg
        with patch.object(winreg,"OpenKey") as key, patch.object(winreg,"DeleteValue") as delete:
            self.assertTrue(autostart.disable())
            self.assertTrue(key.call_args.args[3] & winreg.KEY_SET_VALUE)
            delete.assert_called_once()
        with patch.object(autostart,"registered",return_value=autostart.command_line()):
            self.assertTrue(autostart.is_enabled())

    def test_external(self):
        with patch.object(shell,"daemon_status",return_value="external"), patch.object(
                shell.runtime,"spawn") as child, patch.object(server,"guard_status","stopped"):
            shell.ensure_daemon()
            child.assert_not_called()
            self.assertEqual(server.guard_status,"external")

    def test_active_listener(self):
        with socket.socket() as other:
            other.bind(("127.0.0.1",0))
            other.listen()
            with patch.object(shell,"PORT",other.getsockname()[1]), patch.object(
                    shell,"app_alive",return_value=False), patch.object(server,"serve") as serve:
                with self.assertRaises(RuntimeError):
                    shell._start_service()
                serve.assert_not_called()
