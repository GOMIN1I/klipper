"""События для интерфейса: App.onEvent(...) в окне pywebview и SSE в режиме браузера."""
from __future__ import annotations

import json
import logging
import threading

from . import server

log = logging.getLogger("klipper.events")
_window = None
_lock = threading.Lock()
_hooks: list = []   # меню-бар и прочие слушатели в том же процессе


def set_window(w) -> None:
    global _window
    _window = w


def on(fn) -> None:
    _hooks.append(fn)


def emit(kind: str, **data) -> None:
    ev = {"kind": kind, **data}
    server.broadcast(ev)
    for fn in list(_hooks):
        try:
            fn(ev)
        except Exception:  # noqa: BLE001
            log.exception("hook")
    w = _window
    if w is not None:
        js = "window.App && App.onEvent(%s)" % json.dumps(ev, ensure_ascii=False, default=str)
        try:
            with _lock:
                w.evaluate_js(js)
        except Exception:  # noqa: BLE001
            log.debug("evaluate_js failed", exc_info=True)
