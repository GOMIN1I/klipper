"""Горячая вставка: увидел в буфере ссылку на видео/стрим — предлагаем «Нарезать?»."""
from __future__ import annotations

import threading
import time

from . import events, osutil
from .store import get as store

_started = False


def _loop():
    from .engine import sources
    last = osutil.clipboard_get().strip()
    while True:
        time.sleep(1.5)
        try:
            if not store().settings().get("clipboard_watch", True):
                continue
            t = osutil.clipboard_get().strip()
            if t == last or not t.startswith("http") or len(t) > 500 or "\n" in t:
                last = t
                continue
            last = t
            k = sources.classify(t)
            if k["kind"] in ("video", "stream", "playlist"):
                events.emit("clip_link", link=t, site=k.get("site"), link_kind=k["kind"],
                            mode="twitch" if k["kind"] == "stream" else "video")
        except Exception:  # noqa: BLE001
            pass


def start():
    global _started
    if not _started:
        _started = True
        threading.Thread(target=_loop, daemon=True, name="clipwatch").start()
