"""Windows integration. Real clients, temporary configuration and a loopback-only HTTP proxy."""
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

import requests
import webview

from app import core, paths, server, tray

WIN = Path(os.environ.get("WINDIR", r"C:\Windows"))
LIB = Path(webview.__file__).parent / "lib"


class Compatibility(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.dict(os.environ, APPDATA=tmp.name, NO_PROXY="127.0.0.1,localhost"))
        self.enterContext(patch.object(server, "CONFIG", paths.config_path()))
        got, done = threading.Event(), threading.Event()
        self.got = got
        self.seen = seen = []

        class Proxy(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path.startswith("http://appproxy-proof.invalid/"):
                    seen.append(self.path)
                    got.set()
                    done.wait(22)
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

        self.proxy = self.serve(ThreadingHTTPServer(("127.0.0.1", 0), Proxy))
        self.addCleanup(done.set)
        paths.save_config({"apps": [], "outlets": [
            {"id":"local", "port":self.proxy.server_port, "label":"QA"}], "ui":{}})
        self.url = "http://127.0.0.1:%d/api/" % self.serve(server.serve(0, block=False), False).server_port
        self.http = requests.Session()
        self.http.trust_env = False
        self.addCleanup(self.http.close)

    def serve(self, service, start=True):
        if start:
            threading.Thread(target=service.serve_forever, daemon=True).start()
        self.addCleanup(service.server_close)
        self.addCleanup(service.shutdown)
        return service

    def add(self, exe):
        self.assertEqual(core.inject_kind(str(exe)), "auto")
        self.assertFalse(core.can_auto_restart(str(exe)))
        res = self.http.post(self.url+"apps/add", json={"path":str(exe)}, timeout=5).json()
        self.assertTrue(res["ok"], res)
        app = server.load_config()["apps"][0]
        self.assertTrue(app["enabled"])
        self.assertEqual(app["outlet"], "local")
        return res["id"]

    def prove(self, endpoint):
        self.assertTrue(self.got.wait(16), "The proxy did not receive the test request")
        self.assertIn("http://appproxy-proof.invalid/"+endpoint, self.seen)
        snapshot = core.snapshot(server._watched_names())
        with patch.object(server, "snapshot_cached", return_value=snapshot):
            state = server.build_state()["apps"][0]
        self.assertFalse(state["monitorOnly"] or state["needsRestart"])
        self.assertGreater(state["evidence"]["to_port"], 0)
        self.assertEqual(state["evidence"]["direct"], 0)
        print(endpoint, state["engine"], "helpers", state["helperCount"],
              "proxy", state["evidence"]["to_port"], "direct", state["evidence"]["direct"])
        return state

    def test_unlisted_curl(self):
        exe = self.root / "Custom Reader.exe"
        shutil.copy2(WIN / "System32/curl.exe", exe)
        self.add(exe)
        result = core.launch_with_outlet(str(exe), self.proxy.server_port,
            args=("-q", "-s", "--max-time", "24", "http://appproxy-proof.invalid/native"))
        self.assertTrue(result.ok, result)
        state = self.prove("native")
        self.assertEqual(state["helperCount"], 0)
        procs = core.matching(state)
        self.assertTrue(core.launched_for(str(exe), procs, "http://127.0.0.1:%d" % self.proxy.server_port))
        self.assertFalse(core.launched_for(str(exe), procs, "http://127.0.0.1:1"))

    def test_unlisted_webview(self):
        exe = self.root / "Custom Viewer.exe"
        refs = []
        for api in ("Core", "WinForms"):
            dll = "Microsoft.Web.WebView2." + api + ".dll"
            shutil.copy2(LIB / dll, self.root)
            refs.append("/r:" + str(self.root / dll))
        shutil.copy2(LIB / "runtimes/win-x64/native/WebView2Loader.dll", self.root)
        subprocess.run([WIN / "Microsoft.NET/Framework64/v4.0.30319/csc.exe",
                        "/nologo", "/target:winexe", "/out:"+str(exe), *refs,
                        Path(__file__).with_name("embedded.cs")], check=True, timeout=15)
        self.add(exe)
        menu = tray.menu(tray.proxy_apps(server.load_config()))
        choices = next(item.submenu for item in menu.items if item.text == "代理启动")
        icon = Mock()
        next(item for item in choices.items if item.text == exe.stem)(icon)
        state = self.prove("web")
        icon.notify.assert_not_called()
        self.assertIn("WebView2", state["engine"])
        self.assertGreater(state["helperCount"], 0)
        self.assertEqual(len(state["pids"]), 1)
        self.assertEqual(state["pids"], state["mainPids"])
