"""Api для ui/app.js (window.pywebview.api.*). Имена и смысл — как у оригинала.
Ни один метод не бросает исключение наружу: ошибки — {"error": "понятный текст"}."""
from __future__ import annotations

import base64
import io
import datetime as dt
import functools
import json
import logging
import shutil
import time
import uuid
from pathlib import Path

from . import assets, events, jobs, osutil, paths, server, settings as st
from .store import get as store

log = logging.getLogger("klipper.api")

IMAGE_TYPES = ["png", "jpg", "jpeg", "webp", "gif", "mp4", "mov", "webm"]
VIDEO_TYPES = ["mp4", "mkv", "mov", "avi", "webm", "m4v", "ts", "flv", "wmv"]


def safe(fn):
    @functools.wraps(fn)
    def wrap(*a, **kw):
        try:
            return fn(*a, **kw)
        except Exception as e:  # noqa: BLE001
            log.exception("api.%s", fn.__name__)
            return {"error": f"Что-то пошло не так: {e}"}
    return wrap


def data_url(path: str | Path, mime: str = "image/jpeg") -> str:
    return f"data:{mime};base64," + base64.b64encode(Path(path).read_bytes()).decode()


def clip_for_ui(c: dict) -> dict:
    out = dict(c)
    th = Path(c.get("thumb") or "")
    out["thumb"] = f"{server.media_url(th)}&v={int(th.stat().st_mtime)}" if c.get("thumb") and th.exists() else ""
    out.setdefault("editable", True)
    return out


def last_for_ui(cut: dict | None) -> dict | None:
    if not cut:
        return None
    clips = [clip_for_ui(c) for c in cut["clips"] if Path(c.get("file", "")).exists()]
    return {"folder": cut["folder"], "title": cut["title"], "clips": clips}


def _sponsor() -> dict:
    from .engine import adbreak
    cfg = adbreak.active()
    return {"on": bool(cfg), "name": Path(cfg["file"]).stem if cfg else ""}


def _readd_ad(c: dict | None) -> dict | None:
    """Клип пересобран — рекламная пауза пропала: ставим заново (если реклама включена и клип подходит)."""
    if not c:
        return c
    try:
        from .engine import adbreak
        c = dict(c)
        c.pop("ad", None)
        return adbreak.apply_clip(c)
    except Exception:  # noqa: BLE001
        log.exception("adbreak readd")
        return c


class Api:
    # --- старт и настройки -------------------------------------------------------------------
    @safe
    def init(self):
        s = store().settings()
        last = store().cuts(s["mode"] if s["mode"] in ("twitch", "video") else "twitch", 1)
        q = jobs.runner().state()
        return {
            "settings": s, "autostart": osutil.autostart(), "fonts": self._fonts(), "size_range": assets.SIZE_RANGE,
            "presets": self._presets(s), "anims": assets.ANIMS, "particles": assets.PARTICLES, "sims": assets.SIMS,
            "palettes": assets.PALETTES, "live": self._live(), "watch": jobs.watch_status(),
            "queue": {"items": q["items"]}, "busy_mode": q["busy_mode"], "last": last_for_ui(last[0] if last else None),
        }

    def _fonts(self):
        return [{k: v for k, v in f.items() if k != "path"} for f in assets.fonts()]

    @safe
    def save_settings(self, patch):
        old = store().settings()
        s = store().save_settings(patch or {})
        if "watch" in (patch or {}) or "watch_more" in (patch or {}):
            jobs.watcher_kick()
        if s.get("gori_on") and not old.get("gori_on"):
            jobs.gori_flush_soon()
        return {"settings": s, "presets": self._presets(s)}

    @safe
    def last_results(self, mode):
        cuts = store().cuts(mode, 1)
        return {"busy_mode": jobs.runner().state()["busy_mode"], "last": last_for_ui(cuts[0] if cuts else None)}

    @safe
    def history(self, mode):
        items = []
        for c in store().cuts(mode, 30):
            n = sum(1 for x in c["clips"] if Path(x.get("file", "")).exists())
            if not n:
                continue
            items.append({"folder": c["folder"], "title": c["title"], "count": n,
                          "date": dt.datetime.fromtimestamp(c["created"]).strftime("%d.%m %H:%M")})
        return {"items": items}

    @safe
    def open_results(self, folder):
        cut = store().cut(folder)
        if not cut:
            return {"error": "Эта нарезка не найдена"}
        last = last_for_ui(cut)
        if not last["clips"]:
            return {"error": "Клипов этой нарезки больше нет на диске"}
        return {"last": last}

    # --- нарезка -----------------------------------------------------------------------------
    @safe
    def start(self, source, mode, replace_ok=False, span=None):
        return jobs.runner().start(source, mode, bool(replace_ok), span)

    @safe
    def stop(self):
        jobs.runner().stop()
        return {}

    @safe
    def remove_queued(self, qid):
        return jobs.runner().remove(qid)

    @safe
    def parts_info(self, source, span=None):
        from .engine import sources
        info = sources.quick_duration(source)
        if not info:
            return {"none": True}
        s = store().settings()
        dur = info
        rng = False
        if span and isinstance(span, (list, tuple)):
            a, b = span[0] or 0, span[1] or dur
            dur, rng = max(0, min(b, dur) - a), True
        from .engine import scoring
        parts = scoring.split_parts(0, dur, s)
        length = int(round(sum(b - a for a, b in parts) / max(1, len(parts))))
        return {"duration": int(dur), "parts": len(parts), "length": length, "range": rng}

    # --- файлы и папки -----------------------------------------------------------------------
    @safe
    def open_output(self, folder=None, mode="twitch"):
        s = store().settings()
        p = folder if folder and Path(folder).exists() else s[st.tab_key(mode, "output_dir")]
        Path(p).mkdir(parents=True, exist_ok=True)
        osutil.open_path(p)
        return {}

    @safe
    def open_path(self, p):
        if p and Path(p).exists():
            osutil.open_path(p)
        return {}

    @safe
    def open_url(self, u):
        osutil.open_url(u or "")
        return {}

    @safe
    def reveal(self, p):
        osutil.reveal(p or "")
        return {}

    def pick_file(self):
        return osutil.pick_file(VIDEO_TYPES, str(paths.MOVIES.parent))

    def pick_folder(self, mode="twitch"):
        return osutil.pick_folder(str(paths.MOVIES))

    def pick_image(self):
        return osutil.pick_file(IMAGE_TYPES, str(Path.home() / "Pictures"))

    def pick_video(self):
        return osutil.pick_file(VIDEO_TYPES + ["gif"], str(paths.MOVIES.parent))

    @safe
    def copy_text(self, text):
        return {} if osutil.clipboard_set(text or "") else {"error": "Не получилось скопировать"}

    @safe
    def delete_clip(self, file):
        hit = store().find_clip(file)
        if Path(file).exists() and not osutil.trash(file):
            return {"error": "Не получилось переместить файл в Корзину"}
        if hit:
            cut, clip = hit
            cut["clips"] = [c for c in cut["clips"] if c.get("file") != file]
            store().set_clips(cut["folder"], cut["clips"])
            store().add_used(cut["source_key"], clip.get("start", 0), clip.get("end", 0))
        return {}

    # --- превью и рендер ---------------------------------------------------------------------
    @safe
    def test_render(self, mode, source=""):
        from .engine import pipeline
        return pipeline.test_render(mode, source)

    @safe
    def preview(self, source):
        from .engine import pipeline
        return pipeline.preview_frame(source)

    @safe
    def preview_geo(self, patch):
        from .engine import layout
        s = {**store().settings(), **st.clean_patch(patch or {})}
        return layout.preview_geo(s)

    def _live(self):
        p = paths.CACHE / "live.mp4"
        if p.exists():
            from .engine import media
            w, h, d = media.probe_video(p)
            return {"url": server.media_url(p), "w": w, "h": h, "duration": d}
        return None

    @safe
    def live_preview(self):
        return {"live": self._live()}

    @safe
    def frame_layout(self, patch):
        from .engine import layout
        s = {**store().settings(), **st.clean_patch(patch or {})}
        return layout.frame_layout(s, (patch or {}).get("_source") or "")

    @safe
    def stream_frame(self):
        p = paths.CACHE / "stream_frame.jpg"
        return {"img": data_url(p)} if p.exists() else {}

    @safe
    def facecam_frame(self, source, find=True):
        from .engine import pipeline
        return pipeline.facecam_frame(source, find)

    @safe
    def save_facecam(self, rect):
        r = {k: float(rect[k]) for k in ("x", "y", "w", "h")}
        s = store().save_settings({"facecam": r, "facecam_set": True})
        return {"settings": s}

    @safe
    def blur_frame(self, key):
        from .engine import pipeline
        return pipeline.blur_frame(key, find=False)

    @safe
    def blur_find(self, key):
        from .engine import pipeline
        return pipeline.blur_frame(key, find=True)

    @safe
    def save_blur(self, key, areas):
        s = store().settings()
        b = dict(s.get("blur_areas") or {})
        clean = [[round(float(v), 4) for v in a[:4]] for a in (areas or []) if len(a) >= 4]
        if clean:
            b[key or "*"] = clean
        else:
            b.pop(key or "*", None)
        return {"settings": store().save_settings({"blur_areas": b})}

    # --- редактор клипа ----------------------------------------------------------------------
    @safe
    def edit_open(self, file, mode):
        from .engine import editor
        return editor.open_clip(file)

    @safe
    def edit_frame(self, file, t):
        from .engine import editor
        return editor.frame(file, float(t))

    @safe
    def edit_still(self, file, mode, look, t, top, bottom, words, cam):
        from .engine import editor
        return editor.still(file, mode, look or {}, float(t), top or "", bottom or "", words, cam)

    @safe
    def edit_words(self, file):
        from .engine import editor
        return editor.words(file)

    @safe
    def edit_ad(self, file, mode, s, e, words):
        return {"none": True}

    @safe
    def rerender(self, file, top, bottom, mode, s=None, e=None, look=None, words=None, ad=None, cam=None):
        from .engine import editor
        r = editor.rerender(file, top or "", bottom or "", mode, s, e, look, words, cam)
        if r.get("clip"):
            c = store().update_clip(file, ad=None)
            r["clip"] = clip_for_ui(_readd_ad(c))
        return r

    # --- пресеты и каналы --------------------------------------------------------------------
    def _presets(self, s=None):
        from . import presets
        return presets.state(s or store().settings())

    @safe
    def preset_new(self, name):
        from . import presets
        return presets.new(name)

    @safe
    def preset_save(self, pid):
        from . import presets
        return presets.save(pid)

    @safe
    def preset_rename(self, pid, name):
        from . import presets
        return presets.rename(pid, name)

    @safe
    def preset_delete(self, pid):
        from . import presets
        return presets.delete(pid)

    @safe
    def preset_apply(self, pid):
        from . import presets
        return presets.apply(pid)

    @safe
    def channel_preset(self, channel, pid):
        s = store().settings()
        cp = dict(s.get("channel_presets") or {})
        if pid:
            cp[channel.lower()] = pid
        else:
            cp.pop(channel.lower(), None)
        s = store().save_settings({"channel_presets": cp})
        return {"settings": s, "presets": self._presets(s)}

    @safe
    def add_channel(self, text):
        from .engine import sources
        name = sources.channel_name(text or "")
        if not name:
            return {"error": "Вставь ссылку на канал, например twitch.tv/ник или kick.com/ник"}
        s = store().settings()
        more = list(s.get("watch_more") or [])
        if name.lower() in [m.lower() for m in more] or name.lower() == (s.get("channel") or "").lower():
            return {"error": "Этот канал уже есть"}
        more.append(name)
        s = store().save_settings({"watch_more": more})
        jobs.watcher_kick()
        return {"settings": s, "presets": self._presets(s)}

    @safe
    def remove_channel(self, name):
        s = store().settings()
        more = [m for m in (s.get("watch_more") or []) if m.lower() != (name or "").lower()]
        s = store().save_settings({"watch_more": more})
        return {"settings": s, "presets": self._presets(s)}

    # --- шрифты ------------------------------------------------------------------------------
    @safe
    def add_font(self):
        f = osutil.pick_file(["ttf", "otf"])
        if not f:
            return {"none": True}
        r = assets.add_font(f)
        if r.get("error"):
            return r
        return {"fonts": self._fonts()}

    @safe
    def remove_font(self, fid):
        for f in assets.fonts():
            if f["id"] == fid and f["user"]:
                Path(f["path"]).unlink(missing_ok=True)
        s = store().settings()
        patch = {k: "montserrat" for k in ("sub_font", "v_sub_font", "title_font", "v_title_font") if s.get(k) == fid}
        s = store().save_settings(patch) if patch else s
        return {"settings": s, "fonts": self._fonts()}

    # --- анимации, картинки, реклама ---------------------------------------------------------
    @safe
    def anim_thumbs(self):
        from .engine import anims
        return anims.thumbs()

    @safe
    def anim_groups(self):
        from . import footage
        return footage.groups()

    @safe
    def anim_url(self, anim, mode="twitch", small=False):
        from .engine import anims
        s = st.tab_view(store().settings(), mode)
        p = anims.sample(anim, s, small=bool(small))
        return {"url": server.media_url(p)} if p else {}

    @safe
    def particles_url(self, pid):
        from .engine import anims
        p = anims.particles_sample(pid)
        return {"url": server.media_url(p)} if p else {}

    @safe
    def image_thumb(self, path):
        from .engine import media
        p = media.thumb_of(path)
        return {"img": data_url(p)} if p else {}

    @safe
    def free_picture(self, patch):
        from .engine import media
        w, h = media.media_size(patch.get("image", ""))
        if not w:
            return {"error": "Не читается"}
        return {"box": [0, 0, w, h]}

    @safe
    def ad_info(self, mode):
        from .engine import media
        s = st.tab_view(store().settings(), mode)
        f = s.get("ad_file")
        if not f or not Path(f).exists():
            return {"error": "Файл рекламы не найден", "kind": "still", "length": 0}
        kind = media.media_kind(f)
        if kind == "still":
            return {"kind": "still", "length": float(s["ad_seconds"]), "sound": False}
        dur = media.duration(f) / max(1.0, float(s["ad_speed"]))
        return {"kind": kind, "length": round(min(dur, 15), 1), "cut": dur > 15, "long": dur > 4,
                "sound": kind == "video" and media.has_audio(f)}

    # --- программа ---------------------------------------------------------------------------
    @safe
    def storage_info(self):
        def size(p: Path) -> int:
            return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0
        return {"program": str(paths.ROOT), "program_size": size(paths.ROOT / ".venv") + size(paths.ROOT / "klipper"),
                "data": str(paths.DATA), "data_size": size(paths.DATA), "disks": []}

    @safe
    def move_storage(self, disk):
        return {"error": "На Mac данные лежат в ~/Library/Application Support/Klipper. Переносить не нужно."}

    @safe
    def set_autostart(self, on):
        return {"autostart": osutil.set_autostart(bool(on))}

    @safe
    def support_info(self):
        return {"version": paths.VERSION, "contact": {}}

    @safe
    def make_report(self, note=""):
        from . import report
        out = report.make(note)
        osutil.reveal(str(out))
        return {"name": out.name, "path": str(out), "where": str(out.parent), "text": report.summary_text()}

    @safe
    def selfcheck(self, net=True):
        from . import selfcheck
        res = selfcheck.run(net=bool(net), progress=lambda name, f: events.emit("selfcheck_progress", name=name, frac=f))
        return {**res, "text": selfcheck.as_text(res)}

    @safe
    def selfcheck_last(self):
        from . import selfcheck
        res = selfcheck.last()
        return {**res, "text": selfcheck.as_text(res)} if res else {}

    @safe
    def report_text(self):
        from . import report
        return {"text": report.summary_text()}

    @safe
    def update_info(self):
        from . import updater
        return {"enabled": bool(updater.repo()), "version": updater.version(), "auto": True, "upd": updater.state()}

    @safe
    def update_check(self):
        import threading
        from . import updater
        if not updater.repo():
            return {"error": "Не задан адрес обновлений"}
        threading.Thread(target=updater.check, kwargs={"force": True}, daemon=True).start()
        return {"ok": True}

    @safe
    def update_restart(self):
        from . import updater
        return updater.restart_now()

    # --- новое: GORI, кино, буфер ------------------------------------------------------------
    @safe
    def platform(self):
        from . import PLATFORM
        from .engine.pipeline import gori_available
        return {"platform": PLATFORM, "gori": gori_available(), "version": paths.VERSION}

    @safe
    def gori_status(self):
        try:
            from .integrations import gori
        except ImportError:
            return {"online": False, "queued": 0, "disabled": True}
        return gori.status()

    @safe
    def gori_channels(self):
        try:
            from .integrations import gori
        except ImportError:
            return {"brands": [], "channels": []}
        return gori.channels()

    @safe
    def gori_send(self, file):
        try:
            from .integrations import gori
        except ImportError:
            return {"error": "GORI Studio есть только в версии для Mac"}
        return gori.send_clip_file(file)

    @safe
    def gori_flush(self):
        jobs.gori_flush_soon()
        return {}

    @safe
    def model_ready(self, name):
        from .engine import transcribe
        return {"ready": transcribe.model_present(name)}

    @safe
    def set_claude_key(self, key):
        key = (key or "").strip()
        if key and not key.startswith("sk-ant-"):
            return {"error": "Это не похоже на ключ Anthropic API (он начинается с sk-ant-)"}
        if key:
            ok = osutil.keychain_set("anthropic", key)
            return {"has": ok} if ok else {"error": "Не получилось сохранить в Связку ключей"}
        osutil.keychain_delete("anthropic")
        return {"has": False}

    @safe
    def claude_key_state(self):
        return {"has": bool(osutil.keychain_get("anthropic"))}

    @safe
    def clip_meta(self, file):
        hit = store().find_clip(file)
        return {"meta": (hit[1].get("meta") if hit else None) or {}}

    @safe
    def source_kind(self, text):
        from .engine import sources
        return sources.classify(text or "")

    @safe
    def playlist_items(self, url):
        from .engine import sources
        return {"items": sources.playlist(url)}

    @safe
    def clipboard_link(self):
        from .engine import sources
        t = osutil.clipboard_get().strip()
        k = sources.classify(t)
        return {"link": t, **k} if k.get("kind") not in (None, "unknown", "file") and t.startswith("http") else {}

    # --- Студия: библиотека клипов, карточки источников ----------------------------------------------
    @safe
    def lib_clips(self, f=None):
        from . import library
        return library.clips(f or {})

    @safe
    def lib_clip_update(self, file, patch):
        from . import library
        return library.clip_update(file, patch or {})

    @safe
    def lib_export(self, file):
        from . import library
        return library.export(file)

    @safe
    def lib_reuniq(self, file, profile=None):
        from . import library
        return library.reuniq(file, profile)

    @safe
    def lib_delete(self, files):
        for f in files or []:
            self.delete_clip(f)
        return {"ok": True}

    @safe
    def src_list(self):
        from . import library
        return {"items": library.list_sources(), "presets": self._presets()["items"]}

    @safe
    def src_add(self, text):
        from . import library
        return library.add_source(text)

    @safe
    def src_update(self, sid, patch):
        from . import library
        return library.update_source(sid, patch or {})

    @safe
    def src_remove(self, sid):
        from . import library
        return library.remove_source(sid)

    @safe
    def src_cut_latest(self, sid):
        """«Нарезать последнее»: последняя запись стримера или последнее видео канала."""
        from . import library
        from .engine import sources
        s = library._get(sid)
        if not s:
            return {"error": "Источник не найден"}
        if s["kind"] == "streamer":
            vod = sources.latest_vod(s["name"])
            if not vod:
                return {"error": "Не нашёл записей стримов у " + s["name"]}
            return jobs.runner().start(vod, "twitch", True, None, extra={"source_id": sid})
        if s["kind"] == "channel":
            items = sources.playlist(s["url"])
            if not items:
                return {"error": "На канале не нашлось видео"}
            return jobs.runner().start(items[0]["url"], "video", True, None, extra={"source_id": sid})
        if s["kind"] in ("series", "film") and s.get("url"):
            return jobs.runner().start(s["url"], "film", True, None, extra={"source_id": sid})
        return {"error": "Для этого источника нарезка запускается с главного экрана"}

    # --- уникализация ------------------------------------------------------------------------------
    @safe
    def uniq_info(self):
        from .engine import uniq
        s = store().settings()
        p = uniq.params(uniq.levels_of(s), 7)
        return {"profiles": uniq.PROFILE_NAMES, "levels": uniq.levels_of(s), "presets": uniq.PROFILES,
                "example": uniq.describe(p), "strength": uniq.strength(p)}

    # --- live-режим ----------------------------------------------------------------------------------
    @safe
    def live_start(self, channel, source_id=None):
        from . import library, live
        if not source_id and channel:
            try:
                source_id = (library.add_source(channel).get("source") or {}).get("id")
            except Exception:  # noqa: BLE001
                source_id = None
        return live.start(channel, source_id)

    @safe
    def live_stop(self, sid):
        from . import live
        return live.stop(sid)

    @safe
    def live_list(self):
        from . import live
        return {"sessions": live.sessions()}

    @safe
    def live_mark(self, sid):
        from . import live
        return live.mark_moment(sid)

    @safe
    def live_clear(self):
        from . import live
        live.clear_ended()
        return {"sessions": live.sessions()}

    # --- аккаунты и публикация --------------------------------------------------------------------------
    @safe
    def acc_list(self):
        from . import publish
        return {"items": publish.accounts()}

    @safe
    def acc_add(self, platform, name):
        from . import publish
        return publish.account_add(platform, name)

    @safe
    def acc_update(self, aid, patch):
        from . import publish
        return publish.account_update(aid, patch or {})

    @safe
    def acc_remove(self, aid):
        from . import publish
        return publish.account_remove(aid)

    @safe
    def acc_login(self, aid):
        from . import publish
        return publish.account_login(aid)

    @safe
    def acc_check(self, aid):
        from . import publish
        return publish.account_check(aid)

    @safe
    def posts_list(self, status=None, account_id=None):
        from . import publish
        return {"items": publish.posts(status or None, account_id or None)}

    @safe
    def posts_schedule(self, files, account_ids, when="auto", caption=None):
        from . import publish
        return publish.schedule(list(files or []), list(account_ids or []), when, caption or None)

    @safe
    def post_action(self, pid, action):
        from . import publish
        fn = {"cancel": publish.cancel, "retry": publish.retry, "now": publish.post_now,
              "remove": publish.remove_post}.get(action)
        return fn(pid) if fn else {"error": "неизвестное действие"}

    # --- команды: фразы с выпадающими списками (без ИИ) ---------------------------------------------------
    @safe
    def cmd_catalog(self):
        from . import commands
        return commands.catalog()

    @safe
    def cmd_preview(self, cmd, params=None):
        from . import commands
        return commands.preview(cmd, params or {})

    @safe
    def cmd_run(self, cmd, params=None):
        from . import commands
        return commands.run(cmd, params or {})

    @safe
    def cmd_undo(self, run_id):
        from . import commands
        return commands.undo(run_id)

    # --- монтаж по пресетам и таймлайн ----------------------------------------------------------------
    @safe
    def montage_presets(self):
        from .engine import montage, subrender
        s = store().settings()
        return {"items": [{k: p.get(k) for k in ("id", "name", "desc", "order", "builtin", "categories")}
                          for p in montage.presets().values()],
                "looks": {k: {"name": v.get("name", k)} for k, v in montage.looks().items()},
                "styles": subrender.styles(), "categories": montage.CATEGORY_NAMES,
                "default_for": {c: montage.preset_for(c) for c in montage.CATEGORY_NAMES},
                "force": s.get("montage_force", ""), "platform": s.get("montage_platform", "")}

    def _clip(self, file):
        hit = store().find_clip(file)
        if not hit:
            raise ValueError("Клип не найден")
        return hit[1]

    @safe
    def montage_apply(self, file, preset_id, keep_manual=True):
        """«Другой пресет» одной кнопкой: перемонтаж без потери ручных правок."""
        from .engine import montage
        c = self._clip(file)
        old = c.get("edit")
        cat = c.get("category") or "video"
        if not old:
            base = montage.ensure_base(c)
            if not base:
                return {"error": "Исходник клипа удалён: перемонтировать не из чего"}
            offset = max(0.0, c["start"] - montage.PAD)
        else:
            base, offset = old["src"], old.get("offset", max(0.0, c["start"] - montage.PAD))
        if old and old.get("preset") != preset_id:
            montage.record(cat, "switched_from", old.get("preset"))
        montage.record(cat, "switched_to", preset_id)
        edit = montage.build_edit(base=base, offset=offset, clip_start=c["start"], clip_end=c["end"],
                                  words=c.get("words") or [], category=cat, preset_id=preset_id, seed=c.get("seed", 1), payoff_end=c.get("payoff_end"),
                                  keep=old if keep_manual else None)
        events.emit("edit", file=file, state="rendering", frac=0)
        montage.rerender(c, edit)
        c = store().update_clip(file, edit=edit, montage={"preset": preset_id, "category": cat,
                                "preset_name": montage.presets().get(preset_id, {}).get("name", preset_id)},
                                length=int(round(montage.tl_duration(edit) / edit.get("speed", 1))))
        events.emit("edit", file=file, state="done", frac=1)
        return {"clip": clip_for_ui(c)}

    @safe
    def edit_load(self, file):
        from .engine import montage, subrender
        c = self._clip(file)
        edit = c.get("edit")
        if not edit or not Path(edit.get("src", "")).exists():
            base = montage.ensure_base(c)
            if not base:
                return {"error": "Исходник клипа удалён: открыть в редакторе не получится"}
            cat = c.get("category") or ("stream" if c.get("mode") == "twitch" else "video")
            edit = montage.build_edit(base=base, offset=max(0.0, c["start"] - montage.PAD), clip_start=c["start"],
                                      clip_end=c["end"], words=c.get("words") or [], category=cat,
                                      preset_id=montage.preset_for(cat), seed=c.get("seed", 1))
        base = Path(edit["src"])
        mus = None
        try:
            from . import music
            mus = _track_ui(music.get(edit.get("music", {}).get("track"))) if edit.get("music", {}).get("track") else None
        except Exception:  # noqa: BLE001
            mus = None
        return {"clip": {"file": file, "title": c.get("title") or (c.get("meta") or {}).get("title", ""),
                         "thumb": clip_for_ui(c).get("thumb", "")},
                "edit": edit, "proxy_url": server.media_url(montage.proxy(base)), "proxy_start": 0,
                "waveform": montage.waveform(base), "beats": edit.get("beats", []), "music": mus,
                "presets": [{"id": p["id"], "name": p["name"], "desc": p.get("desc", "")} for p in montage.presets().values()],
                "styles": subrender.styles(), "looks": {k: {"name": v.get("name", k)} for k, v in montage.looks().items()},
                "sfx": _sfx_ui()}

    @safe
    def edit_preset(self, file, preset_id, keep_manual=True, edit=None):
        """edit — текущий (ещё не сохранённый) монтаж из редактора: его ручные правки тоже сохраняются."""
        from .engine import montage
        c = self._clip(file)
        old = edit or c.get("edit") or {}
        base = old.get("src") or montage.ensure_base(c)
        cat = c.get("category") or "video"
        edit = montage.build_edit(base=base, offset=old.get("offset", max(0.0, c["start"] - montage.PAD)),
                                  clip_start=c["start"], clip_end=c["end"], words=c.get("words") or [], category=cat,
                                  preset_id=preset_id, seed=c.get("seed", 1), payoff_end=c.get("payoff_end"), keep=old if keep_manual else None)
        lost = montage.manual_parts(old) if not keep_manual else []
        warn = [f"Ручные правки ({', '.join(lost)}) заменятся автоматическими"] if lost else []
        mus = None
        try:
            from . import music
            mus = _track_ui(music.get(edit["music"]["track"])) if edit["music"].get("track") else None
        except Exception:  # noqa: BLE001
            pass
        return {"edit": edit, "warnings": warn, "beats": edit.get("beats", []), "music": mus}

    @safe
    def edit_save(self, file, edit):
        from .engine import media as med, montage
        c = self._clip(file)
        old = c.get("edit") or {}
        e = montage.sanitize(edit, med.duration(edit.get("src", "")))
        cat = c.get("category") or e.get("category") or "video"
        old_ids = {f["id"]: f["type"] for f in old.get("fx", [])}
        new_ids = {f.get("id"): f["type"] for f in e.get("fx", [])}
        for fid, t in old_ids.items():
            if fid not in new_ids:
                montage.record(cat, "fx_deleted", fx_type=t)
        for fid, t in new_ids.items():
            if fid not in old_ids:
                montage.record(cat, "fx_added", fx_type=t)
        montage.record(cat, "kept", e.get("preset"))
        if e.get("music", {}).get("track") and e["music"]["track"] != (old.get("music") or {}).get("track"):
            try:
                from . import music
                if (old.get("music") or {}).get("track"):
                    music.record_choice(old["music"]["track"], False)
                music.record_choice(e["music"]["track"], True)
            except Exception:  # noqa: BLE001
                pass
        events.emit("edit", file=file, state="rendering", frac=0)
        try:
            montage.rerender(c, e)
        except Exception as ex:  # noqa: BLE001
            events.emit("edit", file=file, state="error", message=str(ex)[:300])
            raise
        c = store().update_clip(file, edit=e, length=int(round(montage.tl_duration(e) / e.get("speed", 1))),
                                montage={**(c.get("montage") or {}), "preset": e.get("preset"), "edited": True}, ad=None)
        c = _readd_ad(c)
        events.emit("edit", file=file, state="done", frac=1)
        return {"clip": clip_for_ui(c)}

    @safe
    def montage_music(self, file, track_id):
        """Сменить музыку в смонтированном клипе (трек становится «ручным» и переживает смену пресета)."""
        from . import music
        from .engine import montage
        c = self._clip(file)
        e = c.get("edit")
        if not e:
            return {"error": "Этот клип собран без монтажа. Открой его в редакторе или выбери пресет"}
        t = music.get(track_id)
        if not t:
            return {"error": "Трек не найден в библиотеке"}
        old = (e.get("music") or {}).get("track")
        e = {**e, "music": {**e.get("music", {}), "track": t["id"], "title": t.get("title", ""),
                            "start": float(t.get("drop") or 0), "manual": True}}
        if old:
            music.record_choice(old, False)
        music.record_choice(t["id"], True)
        events.emit("edit", file=file, state="rendering", frac=0)
        montage.rerender(c, e)
        c = store().update_clip(file, edit=e)
        events.emit("edit", file=file, state="done", frac=1)
        return {"clip": clip_for_ui(c)}

    # --- музыка ----------------------------------------------------------------------------------------
    @safe
    def music_list(self, f=None):
        from . import music
        music.ensure_default_library()
        return music.catalog(f or {})

    @safe
    def music_pick(self, category, platform=None, preset=None):
        from . import music
        return music.pick(category or "video", platform or None, preset or None) or {"error": "В библиотеке нет подходящих треков"}

    @safe
    def music_import(self, path=None):
        from . import music
        if not path:
            path = osutil.pick_folder(str(Path.home() / "Music"))
            if not path:
                return {"cancel": True}
        return music.import_folder(path)

    @safe
    def music_update(self, track_id, patch):
        from . import music
        return music.update(track_id, patch or {})

    @safe
    def music_remove(self, track_id):
        from . import music
        return music.remove(track_id)

    # --- мем-звуки -------------------------------------------------------------------------------------
    @safe
    def sfx_list(self):
        from . import sfxlib
        return {"items": [{**{k: v for k, v in s.items() if k != "file"}, "url": server.media_url(s["file"])}
                          for s in sfxlib.items()], "auto": bool(store().settings().get("sfx_auto", True))}

    @safe
    def sfx_set(self, sid, on=None, auto=None, words=None):
        from . import sfxlib
        return sfxlib.set_flags(sid, on, auto, words)

    @safe
    def sfx_add(self, path=None, words=""):
        from . import sfxlib
        if not path:
            path = osutil.pick_file(["mp3", "m4a", "wav", "ogg", "flac", "aac"], str(Path.home() / "Music"))
            if not path:
                return {"cancel": True}
        return sfxlib.add_file(path, None, words or "")

    @safe
    def sfx_add_folder(self, path=None):
        from . import sfxlib
        if not path:
            path = osutil.pick_folder(str(Path.home() / "Music"))
            if not path:
                return {"cancel": True}
        return sfxlib.add_folder(path)

    @safe
    def sfx_remove(self, sid):
        from . import sfxlib
        return sfxlib.remove(sid)

    # --- футажи (низ кадра под интервью/подкасты, вебка «смотрит вместе») ------------------------------
    @safe
    def footage_list(self):
        from . import footage
        footage.ensure_builtin_async()
        out = {}
        for kind, title in footage.KINDS.items():
            its = []
            for it in footage.items(kind):
                th = footage.thumb(it["id"], kind)
                its.append({**{k: v for k, v in it.items() if k != "file"}, "url": server.media_url(it["file"]),
                            "thumb": server.media_url(th) if th else ""})
            out[kind] = {"title": title, "items": its}
        building = not all((footage.folder("gameplay") / f"builtin_{b}.mp4").exists() for b in footage.BUILTIN)
        return {"kinds": out, "building": building}

    @safe
    def footage_set(self, kind, fid, on):
        from . import footage
        footage.set_on(kind, fid, bool(on))
        return {"ok": True}

    @safe
    def footage_remove(self, kind, fid):
        from . import footage
        footage.remove(kind, fid)
        return {"ok": True}

    @safe
    def footage_add(self, kind, path=None, name=""):
        from . import footage
        if not path:
            path = osutil.pick_file(["mp4", "mov", "m4v", "webm", "mkv"], str(Path.home() / "Movies"))
            if not path:
                return {"cancel": True}
        return {"ok": True, "item": footage.add_file(kind, path, name)}

    @safe
    def footage_add_url(self, kind, url, start=0, name=""):
        from . import footage
        if not (url or "").startswith("http"):
            return {"error": "Нужна ссылка на видео"}
        return {"ok": True, "item": footage.add_url(kind, url.strip(), name, float(start or 0))}

    # --- спонсорский баннер ---------------------------------------------------------------------------
    @safe
    def ad_apply_all(self):
        import threading
        from .engine import adbreak

        def work():
            r = adbreak.apply_all(lambda f, t: events.emit("adbreak", text=t, frac=f))
            events.emit("adbreak", text=r.get("error") or f"Реклама добавлена в клипов: {r.get('done', 0)}", frac=None, end=True)
        threading.Thread(target=work, daemon=True, name="ad-apply").start()
        return {"ok": True}

    # --- квизы: английский, проверка, тест на … -------------------------------------------------------
    @safe
    def quiz_init(self):
        from . import publish, quiz
        from .quiz import bg
        accs = [{"id": a["id"], "name": a.get("name") or a.get("handle") or a["platform"], "platform": a["platform"],
                 "handle": a.get("handle", "")} for a in publish.accounts()]
        return {"sections": quiz.SECTIONS, "settings": quiz.settings(), "topics": quiz.topics(), "levels": quiz.LEVELS,
                "accounts": accs, "photos": [{"id": p.name, "url": server.media_url(p)} for p in bg.photos()],
                "videos": [{"id": Path(v).name, "name": Path(v).stem} for v in bg.own_backgrounds()],
                "jobs": quiz.jobs(), "sponsor": _sponsor()}

    @safe
    def quiz_save(self, section, patch):
        from . import quiz
        return quiz.save_settings(section, patch or {})

    @safe
    def quiz_autofill(self, section, opts=None):
        from . import quiz
        r = quiz.autofill(section, opts or {})
        return {k: v for k, v in r.items() if k not in ("_ids", "_key")} | ({"_ids": r["_ids"], "_key": r["_key"]} if "_key" in r else {})

    @safe
    def quiz_parse(self, section, text):
        from . import quiz
        return quiz.parse_text(section, text or "")

    @safe
    def quiz_preview(self, section, spec, t=None):
        from . import quiz
        from .quiz.render import preview
        sp = {**quiz.settings().get(section, {}), **(spec or {}), "format": quiz.SECTIONS[section]["format"]}
        sp["questions"] = quiz._norm_questions(section, sp.get("questions") or [])
        if not sp["questions"]:
            return {"error": "Заполни хотя бы один вопрос"}
        if section == "test" and len([r for r in sp.get("results") or [] if str(r).strip()]) < 2:
            sp["results"] = ["…", "…"]
        img = preview(sp, t)
        img.thumbnail((432, 768))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=86)
        from .quiz.render import build
        return {"image": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(), "duration": round(build(sp).duration, 1)}

    @safe
    def quiz_render(self, section, spec):
        from . import quiz
        return quiz.start(section, spec or {})

    @safe
    def quiz_batch(self, section, spec, count):
        from . import quiz
        return quiz.batch(section, spec or {}, count)

    @safe
    def quiz_jobs(self):
        from . import quiz
        return {"jobs": quiz.jobs()}

    @safe
    def quiz_photo_add(self, path=None):
        from .quiz import bg
        if not path:
            path = osutil.pick_file(["jpg", "jpeg", "png", "webp", "heic"], str(Path.home() / "Pictures"))
            if not path:
                return {"cancel": True}
        p = bg.add_photo(path)
        return {"ok": True, "photo": {"id": p.name, "url": server.media_url(p)}}

    @safe
    def quiz_photo_remove(self, pid):
        from .quiz import bg
        bg.remove_photo(pid)
        return {"ok": True}

    # --- сводка для главной ---------------------------------------------------------------------------
    @safe
    def dashboard(self):
        from . import library
        lib = library.clips({"limit": 8})
        out = {"recent": lib["items"][:8], "total": lib["total"], "counts": lib["counts"],
               "sources": len(library.list_sources()), "queue": jobs.runner().state()}
        try:
            from . import publish
            ps = publish.posts(None, None)
            out["upcoming"] = [p for p in ps if p.get("status") == "planned"][:6]
            out["accounts"] = len(publish.accounts())
        except Exception:  # noqa: BLE001
            out["upcoming"], out["accounts"] = [], 0
        try:
            from . import live
            out["live"] = [x for x in live.sessions() if x.get("state") in ("connecting", "recording")]
        except Exception:  # noqa: BLE001
            out["live"] = []
        return out


def _sfx_ui() -> list[dict]:
    try:
        from . import sfxlib
        return [{"id": x["id"], "name": x["name"], "len": x["len"], "group": x.get("group", ""),
                 "url": server.media_url(x["file"])} for x in sfxlib.items() if x["on"]]
    except Exception:  # noqa: BLE001
        log.exception("sfx list")
        return []


def _track_ui(t: dict | None) -> dict | None:
    """Трек для редактора: без тяжёлых массивов, с адресом для прослушивания."""
    if not t:
        return None
    out = {k: v for k, v in t.items() if k not in ("energy_curve",)}
    if not out.get("url") and out.get("path"):
        out["url"] = server.media_url(out["path"])
    return out


def new_id() -> str:
    return uuid.uuid4().hex[:10]


def now() -> float:
    return time.time()


def copy_into(src: str, folder: Path) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    dst = folder / Path(src).name
    shutil.copy2(src, dst)
    return str(dst)
