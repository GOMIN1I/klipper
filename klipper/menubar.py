"""Значок в меню-баре (Mac) или в трее (Windows): прогресс очереди, «Нарезать ссылку из буфера»,
показать окно, остановить."""
from __future__ import annotations

import logging
import threading

from . import IS_MAC, IS_WIN, events

log = logging.getLogger("klipper.menubar")
_item = None
_target = None
_tray = None


def _paste_and_cut(api):
    from . import osutil
    from .engine import sources
    t = osutil.clipboard_get().strip()
    k = sources.classify(t)
    if k["kind"] in ("video", "stream", "file"):
        api.start(t, "twitch" if k["kind"] == "stream" else "video", True, None)
    else:
        osutil.notify("Клиппер", "В буфере нет ссылки на видео или запись стрима")


def _show(win):
    try:
        win.restore()
        win.show()
    except Exception:  # noqa: BLE001
        pass


def start(win, api):
    if IS_MAC:
        _start_mac(win, api)
    elif IS_WIN:
        _start_win(win, api)


def _start_mac(win, api):
    try:
        from AppKit import NSMenu, NSMenuItem, NSStatusBar, NSVariableStatusItemLength
        from Foundation import NSObject
        from PyObjCTools import AppHelper
    except ImportError:
        return

    class Target(NSObject):
        def paste_(self, _):
            _paste_and_cut(api)

        def show_(self, _):
            _show(win)

        def stop_(self, _):
            api.stop()

    def build():
        global _item, _target
        _target = Target.alloc().init()
        _item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        _item.button().setTitle_("✂︎")
        menu = NSMenu.alloc().init()
        for title, sel in (("Нарезать ссылку из буфера", "paste:"), ("Показать Клиппер", "show:"),
                           ("Остановить нарезку", "stop:")):
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, sel, "")
            it.setTarget_(_target)
            menu.addItem_(it)
        _item.setMenu_(menu)

    AppHelper.callAfter(build)

    def on_event(e):
        if _item is None:
            return
        text = _title(e)
        if text:
            AppHelper.callAfter(lambda: _item.button().setTitle_(text))

    events.on(on_event)


def _title(e) -> str | None:
    if e["kind"] == "progress" and e.get("frac") is not None:
        return f"✂︎ {int(e['frac'] * 100)}%"
    if e["kind"] in ("done", "stopped", "error"):
        return "✂︎"
    if e["kind"] == "start":
        return "✂︎ 0%"
    return None


def _start_win(win, api):
    try:
        import pystray
        from PIL import Image
        from . import paths
    except ImportError:
        return
    global _tray
    img = Image.open(paths.UI_DIR / "icon.png")
    menu = pystray.Menu(
        pystray.MenuItem("Показать Клиппер", lambda: _show(win), default=True),
        pystray.MenuItem("Нарезать ссылку из буфера", lambda: _paste_and_cut(api)),
        pystray.MenuItem("Остановить нарезку", lambda: api.stop()),
    )
    _tray = pystray.Icon("Klipper", img, "Клиппер", menu)
    threading.Thread(target=_tray.run, daemon=True, name="tray").start()

    def on_event(e):
        t = _title(e)
        if t and _tray is not None:
            _tray.title = "Клиппер " + t.replace("✂︎", "").strip()

    events.on(on_event)


def notify(title: str, text: str) -> bool:
    """Всплывашка из трея Windows. -> True, если показали."""
    if _tray is not None:
        try:
            _tray.notify(text, title)
            return True
        except Exception:  # noqa: BLE001
            return False
    return False
