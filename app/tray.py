"""任务栏通知区域入口。管理窗口独立运行，关闭它不影响守护。"""
from app import paths, runtime


def open_panel():
    runtime.spawn()


def stop_background():
    runtime.active("background", signal=True)


def _launch_action(app_id):
    def launch(icon, item):
        from app.launch import start_app
        import threading

        def run():
            try:
                result = start_app(app_id, require_proxy=True)
                if not result.ok:
                    icon.notify(result.message, str(item.text))
            except Exception:
                icon.notify("启动失败，请打开 AppProxy 检查配置", "AppProxy")

        threading.Thread(target=run, daemon=True).start()
    return launch


def proxy_apps(cfg):
    from app import core
    if not cfg.get("ui", {}).get("master", True):
        return []
    return [(a["id"], core.display_name(a["path"]) if a["name"].lower() == "claude" else a["name"])
            for a in cfg["apps"]
            if a.get("enabled") and a.get("outlet") and a.get("path")
            and core.inject_kind(a["path"]) != "hijack"]


def menu(apps):
    import pystray
    commands = [pystray.MenuItem("打开 AppProxy", open_panel, default=True)]
    if apps:
        choices = [pystray.MenuItem(name, _launch_action(aid)) for aid, name in apps]
        commands.append(pystray.MenuItem("代理启动", pystray.Menu(*choices)))
    return pystray.Menu(*commands, pystray.Menu.SEPARATOR,
                        pystray.MenuItem("停止后台服务", stop_background))


def start():
    import pystray
    from PIL import Image

    with Image.open(paths.resource_dir() / "assets" / "app.ico") as source:
        image = source.convert("RGBA")
    icon = pystray.Icon("AppProxy", image, "AppProxy · 单击打开管理窗口", menu=menu([]))

    def ready(item):
        item.visible = True
        item.ready_event = runtime.listen("tray")

    icon.run_detached(setup=ready)
    return icon
