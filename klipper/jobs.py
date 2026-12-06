"""Очередь нарезок (одна работает, остальные ждут), автонарезка стримов, фоновая отправка в GORI."""
from __future__ import annotations

import logging
import threading
import time
import uuid

from . import events
from .store import get as store

log = logging.getLogger("klipper.jobs")


class Cancelled(Exception):
    pass


class UserError(Exception):
    """Понятная пользователю ошибка (без стека)."""


class Ctx:
    """Что видит движок во время нарезки: прогресс, готовые клипы, отмена."""

    def __init__(self, job: dict, emit=True, quiet=False):
        self.job = job
        self.mode = job["mode"]
        self.cancel = threading.Event()
        self.emit_events = emit
        self.t0 = time.time()
        self.clips: list[dict] = []
        self.quiet = quiet

    def check(self):
        if self.cancel.is_set():
            raise Cancelled()

    def progress(self, text: str, frac: float | None = None):
        self.check()
        eta = None
        if frac and frac > 0.03:
            eta = (time.time() - self.t0) * (1 - frac) / frac
        if self.emit_events:
            events.emit("progress", mode=self.mode, text=text, frac=frac, eta=eta)
        elif not self.quiet:
            pct = f" {int(frac * 100)}%" if frac is not None else ""
            print(f"\r{text}{pct}          ", end="", flush=True)
        else:
            log.info("%s %s", text, frac)

    def clip(self, c: dict):
        self.clips.append(c)
        if self.emit_events:
            from .api import clip_for_ui
            events.emit("clip", mode=self.mode, clip=clip_for_ui(c))


class Runner:
    def __init__(self):
        self.lock = threading.RLock()
        self.items: list[dict] = []
        self.current: dict | None = None
        self.ctx: Ctx | None = None
        self.wake = threading.Event()
        threading.Thread(target=self._loop, daemon=True, name="runner").start()

    def state(self):
        with self.lock:
            return {"items": [{"id": j["id"], "label": j["label"], "mode": j["mode"]} for j in self.items],
                    "busy_mode": self.current["mode"] if self.current else None}

    def _emit_queue(self):
        events.emit("queue", **self.state())

    def start(self, source: str, mode: str, replace_ok: bool, span=None, auto=False, extra: dict | None = None) -> dict:
        """extra: доп. поля задания — overrides (настройки поверх), chat_times (сек. от начала файла),
        source_id (карточка источника), live (клип из live-режима), label."""
        from .engine import sources
        source = (source or "").strip().strip('"')
        if not source:
            return {"error": "Вставь ссылку на запись или видео, либо выбери файл"}
        kind = sources.classify(source)
        if kind["kind"] == "unknown":
            return {"error": "Не понимаю, что это за ссылка. Нужна ссылка на видео или запись стрима, либо файл"}
        if kind["kind"] == "file" and not kind.get("exists"):
            return {"error": "Файл не найден: " + source}
        key = sources.source_key(source)
        s = store().settings()
        no_repeat = s["v_no_repeat" if mode != "twitch" else "no_repeat"]
        if not replace_ok and not no_repeat and not auto:
            old = [c for c in store().cuts_of_source(key) if c["mode"] == mode]
            n = sum(len(c["clips"]) for c in old)
            if n:
                return {"confirm": n}
        job = {"id": uuid.uuid4().hex[:8], "source": source, "mode": mode, "span": span, "replace": replace_ok,
               "label": sources.label(source), "key": key, "kind": kind, "auto": auto}
        if extra:
            job.update(extra)
        with self.lock:
            busy = self.current is not None
            self.items.append(job)
        self._emit_queue()
        self.wake.set()
        return {"queued": True} if busy else {"ok": True}

    def has(self, source: str) -> bool:
        """Эта ссылка сейчас режется или стоит в очереди."""
        with self.lock:
            return any(j.get("source") == source for j in [*self.items, *([self.current] if self.current else [])])

    def stop(self):
        with self.lock:
            self.items.clear()
            if self.ctx:
                self.ctx.cancel.set()
        self._emit_queue()

    def remove(self, qid: str):
        with self.lock:
            self.items = [j for j in self.items if j["id"] != qid]
        self._emit_queue()
        return self.state()

    def _loop(self):
        while True:
            self.wake.wait(2)
            self.wake.clear()
            with self.lock:
                if self.current or not self.items:
                    continue
                job = self.items.pop(0)
                self.current = job
                self.ctx = Ctx(job)
            self._emit_queue()
            self._run(job, self.ctx)
            with self.lock:
                self.current = None
                self.ctx = None
            self._emit_queue()
            self.wake.set()

    def _run(self, job: dict, ctx: Ctx):
        from .engine import pipeline
        mode = job["mode"]
        events.emit("start", mode=mode)
        try:
            res = pipeline.run(job, ctx)
            events.emit("done", mode=mode, folder=res.get("folder"), count=len(ctx.clips),
                        all_used=res.get("all_used", False), note=res.get("note", ""))
            if job.get("auto"):
                from . import osutil
                osutil.notify("Клиппер", f"Стрим нарезан: {len(ctx.clips)} клипов")
        except Cancelled:
            events.emit("stopped", mode=mode)
        except UserError as e:
            # «понятный» текст прячет исходную ошибку (yt-dlp, ffmpeg) — в лог и отчёт пишем её целиком
            log.warning("job error: %s", e, exc_info=True)
            _remember(job, str(e), e)
            events.emit("error", mode=mode, message=str(e), report=True)
        except Exception as e:  # noqa: BLE001
            log.exception("job failed")
            _remember(job, f"Что-то пошло не так: {e}", e)
            events.emit("error", mode=mode, message=f"Что-то пошло не так: {e}", report=True)


def _remember(job: dict, message: str, exc: BaseException) -> None:
    try:
        from . import report
        report.remember_error(job, message, exc)
    except Exception:  # noqa: BLE001
        log.exception("remember_error")


_runner: Runner | None = None


def runner() -> Runner:
    global _runner
    if _runner is None:
        _runner = Runner()
    return _runner


# --- автонарезка -------------------------------------------------------------------------------
_watch_text = ""
_watch_kick = threading.Event()
_live_state: dict[str, dict] = {}


def watch_status() -> str:
    return _watch_text


def watcher_kick():
    _watch_kick.set()


def _set_watch(text: str):
    global _watch_text
    if text != _watch_text:
        _watch_text = text
        events.emit("watch", text=text)


def _watch_loop():
    while True:
        _watch_kick.wait(60)
        _watch_kick.clear()
        try:
            from .engine import sources
            s = store().settings()
            from . import library
            try:
                library.autopilot_tick()
            except Exception:  # noqa: BLE001
                log.exception("autopilot")
            try:
                from . import live
                live.autostart(library.live_channels())
            except Exception:  # noqa: BLE001
                log.debug("live autostart", exc_info=True)
            src_ids = {}
            for nick, sid in library.watch_channels():
                src_ids[nick.lower()] = sid
            chans = [c for c in ([s.get("channel")] + list(s.get("watch_more") or []) if s.get("watch") else []) if c]
            chans += [n for n in src_ids if n not in [c.lower() for c in chans]]
            if not chans:
                _set_watch("")
                continue
            live_now = []
            for ch in chans:
                info = sources.live_status(ch)
                st = _live_state.setdefault(ch.lower(), {"live": False, "ended": 0, "vod": None})
                if info.get("live"):
                    st.update(live=True, ended=0, vod=None)
                    live_now.append(ch)
                elif st["live"]:
                    st.update(live=False, ended=time.time())
                if st["ended"] and time.time() - st["ended"] > 300:
                    vod = sources.latest_vod(ch)
                    st["ended"] = 0
                    if vod:
                        _apply_channel_preset(ch)
                        runner().start(vod, "twitch", True, None, auto=True,
                                       extra={"source_id": src_ids.get(ch.lower())} if src_ids.get(ch.lower()) else None)
            _set_watch(("Идёт стрим: " + ", ".join(live_now) + ". Нарежу через 5 минут после конца")
                       if live_now else "Слежу за каналами: " + ", ".join(chans))
        except Exception:  # noqa: BLE001
            log.exception("watcher")


def _apply_channel_preset(ch: str):
    from . import presets
    pid = (store().settings().get("channel_presets") or {}).get(ch.lower())
    if pid:
        presets.apply(pid)


# --- GORI: отправка накопленного ---------------------------------------------------------------
_gori_kick = threading.Event()


def gori_flush_soon():
    _gori_kick.set()


def _gori_loop():
    while True:
        _gori_kick.wait(60)
        _gori_kick.clear()
        try:
            from .integrations import gori
            if store().settings().get("gori_on"):
                gori.flush()
        except Exception:  # noqa: BLE001
            log.exception("gori flush")


def _startup_check():
    """Первый запуск новой версии: быстрая проверка без сети. Нашлась поломка — сразу говорим, что не так,
    а не через час нарезки."""
    try:
        from . import paths, selfcheck
        prev = selfcheck.last()
        if prev and prev.get("version") == paths.VERSION:
            return
        time.sleep(8)       # окно успеет открыться
        res = selfcheck.run(net=False)
        if res["status"] == "fail":
            events.emit("selfcheck_fail", **res)
    except Exception:  # noqa: BLE001
        log.exception("startup selfcheck")


def start_background():
    runner()
    threading.Thread(target=_startup_check, daemon=True, name="selfcheck").start()
    threading.Thread(target=_watch_loop, daemon=True, name="watch").start()
    def _music_boot():
        try:
            from . import music
            music.ensure_default_library()      # стартовая библиотека, если папка с треками есть на этом компьютере
        except Exception:  # noqa: BLE001
            log.exception("music library")
    threading.Thread(target=_music_boot, daemon=True, name="music").start()
    try:
        from . import publish
        publish.start_scheduler()
    except Exception:  # noqa: BLE001
        log.exception("publish scheduler")
    from .engine.pipeline import gori_available
    if gori_available():
        threading.Thread(target=_gori_loop, daemon=True, name="gori").start()
