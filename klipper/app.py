"""Окно программы: pywebview (WKWebView) с ui/ и Api. Режим --browser — тот же UI в обычном браузере (отладка)."""
from __future__ import annotations

import argparse
import logging
import sys
import webbrowser

from . import events, jobs, osutil, paths, server
from .api import Api


def main(argv=None):
    ap = argparse.ArgumentParser(prog="klipper-app")
    ap.add_argument("--browser", action="store_true", help="открыть UI в браузере вместо окна (отладка)")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--hidden", action="store_true", help="запуститься свёрнутым (автозапуск)")
    ap.add_argument("--no-tray", action="store_true")
    a = ap.parse_args(argv)

    log = paths.setup_logging()
    from . import updater
    if updater.apply_staged():          # новая версия скачана в прошлый раз — ставим и перезапускаемся
        log.info("update applied, restarting")
        updater.restart()
    log.info("start %s", paths.VERSION)
    api = Api()
    port = server.start(api, a.port)
    jobs.start_background()
    updater.start_background()
    try:                                # встроенные футажи рисуются один раз в фоне (первый запуск)
        from . import footage
        footage.ensure_builtin_async()
    except Exception:  # noqa: BLE001
        log.exception("footage")
    url = f"http://127.0.0.1:{port}/index.html"

    if a.browser:
        print(f"Клиппер: {url}?browser=1  (Ctrl+C — выход)")
        webbrowser.open(url + "?browser=1")
        try:
            import threading
            threading.Event().wait()
        except KeyboardInterrupt:
            return 0

    import webview
    win = webview.create_window("Клиппер", url, js_api=api, width=1280, height=860, min_size=(980, 640),
                                minimized=a.hidden, text_select=False)
    events.set_window(win)
    osutil.set_window(win)

    def on_drop(e):
        files = (e.get("dataTransfer") or {}).get("files") or []
        ps = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
        if ps:
            events.emit("dropped", path=ps[0], paths=ps)

    started = {"tray": False}

    def loaded():
        try:
            from webview.dom import DOMEventHandler
            win.dom.document.events.drop += DOMEventHandler(on_drop, prevent_default=False)
        except Exception:  # noqa: BLE001
            log.debug("drop handler unavailable", exc_info=True)
        if not a.no_tray and not started["tray"]:
            started["tray"] = True
            try:
                from . import menubar
                menubar.start(win, api)
            except Exception:  # noqa: BLE001
                log.debug("menubar unavailable", exc_info=True)
        from . import clipwatch
        clipwatch.start()

    win.events.loaded += loaded
    _brand_mac()
    webview.start(debug=bool(__import__("os").environ.get("KLIPPER_DEBUG")), private_mode=False)
    return 0


def _brand_mac():
    """Имя «Клиппер» в меню и Dock, иконка программы (иначе macOS показывает «Python»)."""
    from . import IS_MAC
    if not IS_MAC:
        return
    try:
        from AppKit import NSApplication, NSImage
        from Foundation import NSBundle
        info = NSBundle.mainBundle().infoDictionary()
        if info is not None:
            info["CFBundleName"] = "Клиппер"
            info["CFBundleDisplayName"] = "Клиппер"
        img = NSImage.alloc().initWithContentsOfFile_(str(paths.UI_DIR / "icon.png"))
        if img is not None:
            NSApplication.sharedApplication().setApplicationIconImage_(img)
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    sys.exit(main())
