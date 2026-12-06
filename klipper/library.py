"""Библиотека: карточки источников (стример, канал, сериал, фильм) и все клипы одним списком с фильтрами.
Плюс автопилот: поиск новых записей/видео у источников и запуск нарезки без участия человека."""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from . import events, paths
from .store import get as store

log = logging.getLogger("klipper.library")

KINDS = {"streamer": "Стример", "channel": "Канал", "series": "Сериал", "film": "Фильм", "files": "Файлы", "quiz": "Квизы"}
SOURCE_DEFAULTS = {"preset_id": "", "category": "", "watch": False, "live_auto": False, "autopilot": False, "accounts": [],
                   "clips_per_run": 0, "min_viral": 0, "note": "", "color": "", "seen": [], "check_every_min": 20, "last_check": 0}

_ready = False
_lock = threading.Lock()


def _init():
    global _ready
    if _ready:
        return
    with _lock:
        store().q("""CREATE TABLE IF NOT EXISTS sources (id TEXT PRIMARY KEY, kind TEXT, name TEXT, platform TEXT,
                     url TEXT, key TEXT UNIQUE, avatar TEXT, created REAL, settings TEXT)""")
        _ready = True


def _row(r) -> dict:
    d = dict(r)
    d["settings"] = {**SOURCE_DEFAULTS, **json.loads(d.get("settings") or "{}")}
    return d


def _get(sid: str) -> dict | None:
    _init()
    r = store().q("SELECT * FROM sources WHERE id=?", sid)
    return _row(r[0]) if r else None


def _by_key(key: str) -> dict | None:
    _init()
    r = store().q("SELECT * FROM sources WHERE key=?", key)
    return _row(r[0]) if r else None


def _create(kind: str, name: str, platform: str, url: str, key: str, avatar: str = "") -> dict:
    _init()
    old = _by_key(key)
    if old:
        return old
    sid = uuid.uuid4().hex[:10]
    store().q("INSERT INTO sources (id, kind, name, platform, url, key, avatar, created, settings) VALUES (?,?,?,?,?,?,?,?,?)",
              sid, kind, name[:80], platform, url, key, avatar, time.time(), json.dumps({}))
    if not avatar and kind == "streamer":
        threading.Thread(target=_fetch_avatar, args=(sid,), daemon=True).start()
    return _get(sid)


# --- определение источника по ссылке / метаданным ------------------------------------------------------
def _streamer_from(text: str) -> tuple[str, str] | None:
    m = re.search(r"(twitch\.tv|kick\.com)/([A-Za-z0-9_-]{2,30})", text or "")
    if m and m.group(2).lower() not in ("videos", "video", "directory"):
        return ("kick" if "kick" in m.group(1) else "twitch"), m.group(2)
    return None


def _clean_title(t: str) -> str:
    t = re.sub(r"[._]", " ", t or "")
    t = re.sub(r"\b[Ss]\d{1,2}[Ee]\d{1,3}\b.*$", "", t)
    t = re.sub(r"\b(19|20)\d{2}\b.*$", "", t)
    t = re.sub(r"\b(1080p|720p|2160p|WEB|BDRip|HDRip|x264|x265|HEVC).*$", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" -") or (t or "Без названия")


def source_for_meta(meta: dict, mode: str, job: dict, extra_meta: dict | None = None) -> str | None:
    if job.get("source_id"):
        return job["source_id"]
    src = job.get("source", "")
    url = meta.get("webpage_url") or src
    series = (extra_meta or {}).get("series", "")
    if series.startswith("Сериал"):
        p = Path(src).expanduser()
        name = p.name if p.is_dir() else _clean_title(Path(meta.get("path", "")).stem)
        return _create("series", name, "file", str(p if p.is_dir() else p.parent), "series:" + name.lower())["id"]
    if series.startswith("Кино"):
        name = _clean_title(meta.get("title") or Path(src).stem)
        return _create("film", name, "file", src, "film:" + name.lower())["id"]
    st = _streamer_from(url) or _streamer_from(src)
    if mode == "twitch":
        if not st and meta.get("uploader"):
            st = ("kick" if "kick" in url else "twitch", meta["uploader"])
        if st:
            plat, nick = st
            return _create("streamer", nick, plat, f"https://{'kick.com' if plat == 'kick' else 'www.twitch.tv'}/{nick}",
                           f"{plat}:{nick.lower()}")["id"]
    up = meta.get("uploader") or meta.get("channel")
    if up:
        site = (meta.get("extractor") or meta.get("site") or "web").split(":")[0].lower()
        ch_url = meta.get("channel_url") or meta.get("uploader_url") or url
        return _create("channel", up, site, ch_url, f"{site}:{up.lower()}")["id"]
    if meta.get("kind") == "file" or Path(src).expanduser().exists():
        return _create("files", "Файлы с компьютера", "file", "", "files")["id"]
    return None


def _fetch_avatar(sid: str):
    s = _get(sid)
    if not s:
        return
    try:
        if s["platform"] == "twitch":
            from .engine.sources import _gql
            d = _gql({"query": 'query{user(login:"%s"){displayName profileImageURL(width:150)}}' % s["name"]})
            u = ((d or {}).get("data") or {}).get("user") or {}
            if u.get("profileImageURL"):
                store().q("UPDATE sources SET avatar=?, name=? WHERE id=?", u["profileImageURL"],
                          u.get("displayName") or s["name"], sid)
        elif s["platform"] == "kick":
            import urllib.request
            req = urllib.request.Request(f"https://kick.com/api/v2/channels/{s['name']}",
                                         headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                d = json.loads(r.read())
            pic = (d.get("user") or {}).get("profile_pic")
            if pic:
                store().q("UPDATE sources SET avatar=? WHERE id=?", pic, sid)
    except Exception:  # noqa: BLE001
        log.debug("avatar", exc_info=True)


# --- API карточек -------------------------------------------------------------------------------------
def add_source(text: str) -> dict:
    from .engine import sources
    t = (text or "").strip()
    if not t:
        return {"error": "Вставь ссылку на канал или ник стримера"}
    st = _streamer_from(t)
    if st or re.fullmatch(r"[A-Za-z0-9_]{2,25}", t):
        plat, nick = st or ("twitch", t)
        return {"source": _create("streamer", nick, plat, f"https://{'kick.com' if plat == 'kick' else 'www.twitch.tv'}/{nick}",
                                  f"{plat}:{nick.lower()}")}
    c = sources.classify(t)
    if c["kind"] == "folder":
        p = Path(t).expanduser()
        return {"source": _create("series", p.name, "file", str(p), "series:" + p.name.lower())}
    if c["kind"] in ("channel", "playlist", "video"):
        try:
            d = sources.info(t)
        except Exception as e:  # noqa: BLE001
            return {"error": sources.friendly(e)}
        name = d.get("channel") or d.get("uploader") or d.get("title") or t
        site = (d.get("extractor_key") or c.get("site") or "web").lower()
        url = d.get("channel_url") or d.get("uploader_url") or t
        thumbs = d.get("thumbnails") or []
        av = next((x.get("url") for x in thumbs if "avatar" in str(x.get("id", "")).lower()), "") or (thumbs[-1]["url"] if thumbs else "")
        return {"source": _create("channel", name, site, url, f"{site}:{name.lower()}", av)}
    return {"error": "Не понимаю ссылку. Нужен ник стримера, ссылка на канал или папка сериала"}


def update_source(sid: str, patch: dict) -> dict:
    s = _get(sid)
    if not s:
        return {"error": "Источник не найден"}
    sets = {**s["settings"], **{k: v for k, v in (patch.get("settings") or {}).items() if k in SOURCE_DEFAULTS}}
    name = (patch.get("name") or s["name"]).strip()[:80]
    store().q("UPDATE sources SET settings=?, name=? WHERE id=?", json.dumps(sets, ensure_ascii=False), name, sid)
    if "watch" in (patch.get("settings") or {}) or "live_auto" in (patch.get("settings") or {}):
        from . import jobs
        jobs.watcher_kick()
    return {"source": _get(sid)}


def remove_source(sid: str) -> dict:
    _init()
    store().q("DELETE FROM sources WHERE id=?", sid)
    return {"ok": True}


def all_clips() -> list[tuple[dict, dict]]:
    out = []
    for cut in store().cuts(limit=2000):
        for c in cut["clips"]:
            if c.get("file") and Path(c["file"]).exists():
                out.append((cut, c))
    return out


def list_sources() -> list[dict]:
    _init()
    rows = [_row(r) for r in store().q("SELECT * FROM sources ORDER BY created DESC")]
    stats: dict[str, dict] = {r["id"]: {"clips": 0, "score_sum": 0, "published": 0, "planned": 0, "last": 0, "best": None,
                                        "mat": 0} for r in rows}
    for cut, c in all_clips():
        st = stats.get(c.get("source_id") or "")
        if not st:
            continue
        st["clips"] += 1
        sc = (c.get("viral") or {}).get("score", c.get("score", 0)) or 0
        st["score_sum"] += sc
        st["mat"] += 1 if c.get("mat") else 0
        posts = c.get("posts") or []
        if any(p.get("status") == "done" for p in posts):
            st["published"] += 1
        elif any(p.get("status") in ("planned", "rendering", "uploading") for p in posts):
            st["planned"] += 1
        st["last"] = max(st["last"], cut.get("created") or 0)
        if not st["best"] or sc > st["best"][0]:
            st["best"] = (sc, c)
    from .api import clip_for_ui
    out = []
    for r in rows:
        st = stats[r["id"]]
        best = clip_for_ui(st["best"][1]) if st["best"] else None
        out.append({**r, "kind_name": KINDS.get(r["kind"], r["kind"]), "clips": st["clips"],
                    "avg_score": int(round(st["score_sum"] / st["clips"])) if st["clips"] else 0,
                    "published": st["published"], "planned": st["planned"], "mat": st["mat"],
                    "last": dt.datetime.fromtimestamp(st["last"]).strftime("%d.%m %H:%M") if st["last"] else "",
                    "best_thumb": (best or {}).get("thumb", "")})
    return out


# --- библиотека клипов ----------------------------------------------------------------------------
def _status(c: dict) -> str:
    posts = c.get("posts") or []
    if any(p.get("status") == "done" for p in posts):
        return "published"
    if any(p.get("status") in ("planned", "rendering", "uploading") for p in posts):
        return "planned"
    if any(p.get("status") == "error" for p in posts):
        return "error"
    return "new"


def clips(f: dict | None = None) -> dict:
    from .api import clip_for_ui
    f = f or {}
    q = (f.get("q") or "").lower().strip()
    srcs = {s["id"]: s for s in (_row(r) for r in (_init() or store().q("SELECT * FROM sources")))}
    items = []
    for cut, c in all_clips():
        sc = (c.get("viral") or {}).get("score", int(c.get("score", 0) or 0))
        st = _status(c)
        if f.get("source_id") and c.get("source_id") != f["source_id"]:
            continue
        if f.get("mode") and (c.get("mode") or cut.get("mode")) != f["mode"]:
            continue
        if f.get("mat") == "yes" and not c.get("mat"):
            continue
        if f.get("mat") == "no" and c.get("mat"):
            continue
        if f.get("status") and f["status"] != "all" and st != f["status"]:
            continue
        if f.get("min_score") and sc < int(f["min_score"]):
            continue
        if f.get("live") and not c.get("live"):
            continue
        if q:
            hay = " ".join([c.get("title") or "", (c.get("meta") or {}).get("title", ""), c.get("text") or "",
                            c.get("src_title") or "", " ".join(c.get("tags") or [])]).lower()
            if q not in hay:
                continue
        u = clip_for_ui(c)
        src = srcs.get(c.get("source_id") or "")
        u.update({"status": st, "score100": sc, "cut_title": cut.get("title"), "folder": cut.get("folder"),
                  "source_name": src["name"] if src else (c.get("series") or ""),
                  "date": dt.datetime.fromtimestamp(c.get("created") or cut.get("created") or 0).strftime("%d.%m %H:%M")})
        u.pop("words", None)
        items.append(u)
    sort = f.get("sort") or "new"
    if sort == "score":
        items.sort(key=lambda x: -x["score100"])
    elif sort == "length":
        items.sort(key=lambda x: x.get("length", 0))
    else:
        items.sort(key=lambda x: -(x.get("created") or 0))
    total = len(items)
    lim = int(f.get("limit") or 300)
    return {"items": items[:lim], "total": total,
            "counts": {k: sum(1 for x in items if x["status"] == k) for k in ("new", "planned", "published", "error")}}


def clip_update(file: str, patch: dict) -> dict:
    from .api import clip_for_ui
    upd = {}
    if "title" in patch:
        upd["title"] = str(patch["title"]).strip()[:150]
    if "mat" in patch:
        upd["mat"] = bool(patch["mat"])
        upd["mat_auto"] = False
    if "tags" in patch:
        upd["tags"] = [str(t).strip()[:30] for t in patch["tags"] if str(t).strip()][:12]
    if "source_id" in patch:
        upd["source_id"] = patch["source_id"] or None
    c = store().update_clip(file, **upd)
    if not c:
        return {"error": "Клип не найден"}
    return {"clip": clip_for_ui(c)}


def export(file: str) -> dict:
    """«Скачать»: копия клипа с понятным именем в Загрузки/Клиппер."""
    from .engine.sources import slug
    from . import osutil
    hit = store().find_clip(file)
    if not hit:
        return {"error": "Клип не найден"}
    _, c = hit
    dst_dir = Path.home() / "Downloads" / "Клиппер"
    dst_dir.mkdir(parents=True, exist_ok=True)
    name = slug(c.get("title") or Path(file).stem)[:70] or Path(file).stem
    dst = dst_dir / f"{name}.mp4"
    k = 2
    while dst.exists():
        dst = dst_dir / f"{name}_{k}.mp4"
        k += 1
    shutil.copy2(file, dst)
    osutil.reveal(str(dst))
    return {"ok": True, "path": str(dst)}


def reuniq(file: str, profile: str | None = None) -> dict:
    """Пересобрать клип с новой случайной уникализацией (из исходника, надписи остаются ровными)."""
    import random as _r
    from .api import clip_for_ui
    from .engine import editor, media, pipeline, render, uniq
    hit = store().find_clip(file)
    if not hit:
        return {"error": "Клип не найден"}
    _, c = hit
    if not Path(c.get("src") or "").exists():
        # исходника уже нет — вторая ступень по готовому файлу
        seed = _r.randrange(1 << 30)
        s = {**store().settings(), "uq_profile": profile or store().settings().get("uq_profile", "medium")}
        p = uniq.params(uniq.levels_of(s), seed)
        tmp = Path(file).with_name(Path(file).stem + ".u.mp4")
        uniq.transform_file(Path(file), tmp, p)
        tmp.replace(file)
        c = store().update_clip(file, uniq=p, uniq_info=uniq.describe(p), uniq_strength=uniq.strength(p))
        return {"clip": clip_for_ui(c)}
    mode = c.get("mode") or "twitch"
    s = editor._settings_for(c, mode)
    if profile:
        s = {**s, "uq_profile": profile}
    seed = _r.randrange(1 << 30)
    p = uniq.params(uniq.levels_of(s), seed)
    meta = {"path": c["src"], "title": c.get("src_title", ""), "duration": media.duration(c["src"])}
    tmp = Path(file).with_name(Path(file).stem + ".new.mp4")
    pipeline.render_clip(meta, None, {"start": c["start"], "end": c["end"], "peak": c.get("peak", c["start"])}, s,
                         "twitch" if mode == "twitch" else "video", tmp, c.get("seed", seed),
                         top_text=c.get("top_text", ""), bottom_text=c.get("bottom_text", ""), look=c.get("look") or {},
                         words_override=c.get("words") or [], beats=c.get("beats"), uniq_p=p)
    tmp.replace(file)
    render.thumb(Path(file), 1.0, Path(c["thumb"]))
    c = store().update_clip(file, uniq=p, uniq_info=uniq.describe(p), uniq_strength=uniq.strength(p), ad=None)
    from .api import _readd_ad
    return {"clip": clip_for_ui(_readd_ad(c))}


# --- автопилот: новые видео у каналов, стримы у стримеров ---------------------------------------------------
def watch_channels() -> list[tuple[str, str]]:
    """Стримеры с включённой автонарезкой после стрима: [(ник, source_id)]."""
    _init()
    out = []
    for r in store().q("SELECT * FROM sources WHERE kind='streamer'"):
        s = _row(r)
        if s["settings"].get("watch"):
            out.append((s["name"], s["id"]))
    return out


def live_channels() -> list[tuple[str, str]]:
    _init()
    out = []
    for r in store().q("SELECT * FROM sources WHERE kind='streamer'"):
        s = _row(r)
        if s["settings"].get("live_auto"):
            out.append(((s["url"] or s["name"]), s["id"]))
    return out


def preset_for(source_id: str | None) -> str:
    s = _get(source_id) if source_id else None
    return (s or {}).get("settings", {}).get("preset_id", "") if s else ""


# Правила автопилота: так нарезается каждое новое видео канала (поверх обычных настроек).
AUTOPILOT_RULES = {"v_min_length": 40, "v_length": 55, "min_viral": 75}
AUTOPILOT_CLIPS = 15           # столько клипов с видео, если у источника не задано своё число
AUTOPILOT_MIN_VIDEO_MIN = 8    # ролики короче (шортсы, анонсы) не режем


def autopilot_overrides(st: dict) -> dict:
    """Настройки задания автопилота поверх общих. Стрим с вебкой (категория «Стрим») режется «вебка сверху, игра
    снизу»; общий футаж снизу (v_split, Subway Surfers) нужен подкастам и закрывал бы вебку."""
    o = {**AUTOPILOT_RULES, "v_clips": int(st.get("clips_per_run") or AUTOPILOT_CLIPS)}
    if int(st.get("min_viral") or 0) > 0:
        o["min_viral"] = int(st["min_viral"])
    if (st.get("category") or "") == "stream":
        o["v_split"] = False
    return o


def autopilot_pick(items: list[dict], seen: list[str], first_run: bool, min_video_min: float = AUTOPILOT_MIN_VIDEO_MIN,
                   already_cut=lambda url: False) -> tuple[list[dict], list[str]]:
    """Какие видео из списка канала (новые сверху) резать и что пометить просмотренным.
    Возвращает (очередь от старого к новому, обновлённый seen). Прямые эфиры и премьеры не трогаем, пока не закончатся."""
    seen = list(seen)
    todo: list[dict] = []
    for it in reversed(items):
        url = it["url"]
        if not url or url in seen:
            continue
        if it.get("live"):
            continue                                       # вернёмся, когда эфир станет обычным видео
        seen.append(url)
        if first_run:
            continue                                       # при включении не режем весь архив — только то, что выйдет дальше
        dur = it.get("duration")
        if dur and dur < min_video_min * 60:
            continue
        if already_cut(url):
            continue
        todo.append(it)
    return todo, seen


def autopilot_tick() -> None:
    """Раз в несколько минут: каналы с автопилотом — новые видео сразу в очередь нарезки."""
    from . import jobs
    from .engine import sources
    _init()
    now = time.time()
    for r in store().q("SELECT * FROM sources WHERE kind='channel'"):
        s = _row(r)
        st = s["settings"]
        if not st.get("autopilot") or now - (st.get("last_check") or 0) < max(5, st.get("check_every_min", 20)) * 60:
            continue
        st["last_check"] = now
        feed = st.get("feed_url") or ""
        items: list[dict] = []
        try:
            if not feed:
                feed = st["feed_url"] = sources.feed_url(s["url"], store().settings())
            items = sources.playlist(feed, store().settings(), limit=10)
            st["last_error"] = "" if items else "Список видео канала пуст"
        except Exception as e:  # noqa: BLE001
            log.warning("autopilot: %s недоступен: %s", s["url"], e)
            st["last_error"] = f"Канал недоступен: {e}"[:200]
        seen = list(st.get("seen") or [])
        first_run = not seen and bool(items)

        def already_cut(url: str) -> bool:
            try:
                return bool(store().cuts_of_source(sources.source_key(url)))
            except Exception:  # noqa: BLE001
                return False
        todo, seen = autopilot_pick(items, seen, first_run, float(st.get("min_video_min") or AUTOPILOT_MIN_VIDEO_MIN),
                                    already_cut)
        # очередь нарезки живёт в памяти: если программу закрыли до нарезки, видео не должно потеряться
        pending = dict(st.get("pending") or {})
        run = jobs.runner()
        for url in list(pending):
            if already_cut(url) or pending[url] >= 3:
                pending.pop(url)
            elif not run.has(url):
                pending[url] += 1
                todo.insert(0, {"url": url})
        for it in todo:
            log.info("autopilot: новое видео %s", it["url"])
            pending.setdefault(it["url"], 0)
            extra = {"source_id": s["id"], "overrides": autopilot_overrides(st)}
            run.start(it["url"], "video", True, None, auto=True, extra=extra)
        st["pending"] = pending
        st["seen"] = seen[-200:]
        store().q("UPDATE sources SET settings=? WHERE id=?", json.dumps(st, ensure_ascii=False), s["id"])
    events.emit("sources")
