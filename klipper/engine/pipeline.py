"""Нарезка целиком: источник → анализ → моменты → рендер клипов → метаданные → история (+ GORI).
Плюс вспомогательное для UI: тест-рендер, кадр превью, кадр для вебки/рекламы."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import logging
import random
import re
import shutil
from pathlib import Path

from PIL import Image

from .. import paths, server, settings as st
from ..store import get as store
from . import analysis, curate, layout, media, meta as metamod, render, scoring, sources, text, transcribe

log = logging.getLogger("klipper.pipeline")

EDIT_PAD = 60


def _user_error(msg: str):
    from ..jobs import UserError
    return UserError(msg)


def tab_settings(job: dict) -> dict:
    s = store().settings()
    mode = job["mode"]
    if mode == "twitch":
        ch = sources.channel_name(job["source"]) or ""
        m = __import__("re").search(r"(?:twitch\.tv|kick\.com)/([A-Za-z0-9_]+)", job["source"])
        if m and m.group(1).lower() not in ("videos",):
            ch = m.group(1)
        from .. import presets
        pid = (s.get("channel_presets") or {}).get(ch.lower()) if ch else None
        if pid:
            s = {**s, **(presets.look_of(pid) or {})}
    if job.get("source_id"):
        from .. import library, presets
        pid = library.preset_for(job["source_id"])
        if pid:
            s = {**s, **(presets.look_of(pid) or {})}
    s = {**s, **(job.get("overrides") or {})}
    v = st.tab_view(s, "video" if mode in ("video", "film") else "twitch")
    if mode in ("video", "film"):
        v["min_gap_seconds"] = max(15, v.get("v_min_length", 20))
    return v


def _fmt_name(tpl: str, src: str, n: int, score: float) -> str:
    name = (tpl or "{источник}_{дата}_{n}_{score}").replace("{источник}", sources.slug(src)[:40]) \
        .replace("{дата}", dt.datetime.now().strftime("%Y%m%d")).replace("{n}", f"{n:02d}") \
        .replace("{score}", f"{score:.0f}")
    return sources.slug(name) or f"clip_{n:02d}"


def dhash(src: Path, a: float, b: float) -> str:
    out = []
    for i in range(5):
        t = a + (b - a) * (i + 0.5) / 5
        f = media.frame_at(src, t, width=64)
        if f is None:
            continue
        import cv2
        g = cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (9, 8))
        bits = (g[:, 1:] > g[:, :-1]).flatten()
        out.append("%016x" % int("".join("1" if x else "0" for x in bits), 2))
    return "".join(out)


def is_dup(h: str, known: list[str]) -> bool:
    if not h:
        return False
    parts = [h[i:i + 16] for i in range(0, len(h), 16)]
    for k in known:
        kp = [k[i:i + 16] for i in range(0, len(k), 16)]
        if len(kp) != len(parts) or not parts:
            continue
        dist = sum(bin(int(x, 16) ^ int(y, 16)).count("1") for x, y in zip(parts, kp)) / len(parts)
        if dist <= 5:
            return True
    return False


# --- сборка одного клипа ---------------------------------------------------------------------------
def clip_geometry(src: Path, s: dict, mode: str, a: float, b: float, rnd: random.Random, cam_override=None,
                  look: dict | None = None):
    w, h, _ = media.probe_video(src)
    aspect = (w / h) if w and h else 16 / 9
    fx = layout.random_fx(s, rnd)
    look = look or {}
    info: dict = {"aspect": aspect, "fx": fx}
    if mode == "twitch":
        s2 = dict(s)
        if cam_override:
            s2.update({k: v for k, v in cam_override.items() if k != "box"})
            if cam_override.get("box"):
                s2["facecam"] = cam_override["box"]
        elif s.get("frame") in ("cam", "stack") and s.get("facecam_auto"):
            from . import facecam
            frames = [f for f in (media.frame_at(src, a + (b - a) * k / 6, 640) for k in range(1, 6)) if f is not None]
            found = facecam.find_cam(frames)
            if found:
                s2["facecam"] = found
        g = layout.stream_geo(s2, aspect, fx)
        areas = list((s.get("blur_areas") or {}).get("*") or [])
        layout.add_hide(g, areas)
        info.update(geo=g, cam=g.get("cam"), facecam=s2.get("facecam"), layout="facecam" if s2.get("frame") == "cam" else s2.get("frame"),
                    style={"cam": {k: s2.get(k) for k in ("cam_pos", "cam_height", "cam_width", "cam_bands")}})
        info["style"]["cam"]["cam_height"] = (s2.get("cam_height") or 0) / 100
        info["style"]["cam"]["cam_width"] = (s2.get("cam_width") or 100) / 100
    else:
        img = media.media_size(s.get("v_bottom_image", "")) if s.get("v_bottom_image") else (0, 0)
        s2 = {**s, **{("v_" + k if not k.startswith("v_") else k): v for k, v in look.items()}}
        lay = layout.video_layout(s2, aspect, img)
        g = layout.video_geo(s2, aspect, lay, fx)
        layout.add_hide(g, list((s.get("blur_areas") or {}).get("*") or []))
        info.update(geo=g, lay=lay, layout="video", split=lay.get("split"))
    return info


def make_text_layer(s: dict, mode: str, info: dict, top_text: str, bottom_text: str, look: dict) -> tuple[Image.Image | None, int | None]:
    base = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    used = False
    sub_y = None
    if mode == "twitch":
        cam = info.get("cam")
        cap = None
        if s.get("top_mode") != "off" and top_text:
            ch = text.measure_caption(top_text, s.get("title_font", "montserrat"), s.get("top_size", 84))
            cy = layout.clamp_y(layout.caption_base(s, cam, ch), look.get("top_shift", s.get("top_shift", 0)),
                                s.get("top_size", 84))
            text.draw_block(base, top_text, s.get("title_font", "montserrat"), int(s.get("top_size", 84)), cy,
                            stroke=s.get("caption_color", "#E0242B"), stroke_k=0.13)
            cap = (cy, ch)
            used = True
        if s.get("subtitles"):
            sub_y = layout.clamp_y(layout.subtitle_base(s, cam, cap), look.get("sub_shift", s.get("sub_shift", 0)),
                                   s.get("sub_size", 78))
    else:
        lay = info["lay"]
        color = s.get("caption_color", "#E0242B")
        font = s.get("title_font", "montserrat")
        if lay.get("top_y") is not None and top_text:
            text.draw_block(base, top_text, font, int(s.get("v_top_size", 84)), lay["top_y"], stroke=color, stroke_k=0.13)
            used = True
        if lay.get("bottom_y") is not None and bottom_text:
            text.draw_block(base, bottom_text, font, int(s.get("v_bottom_size", 64)), lay["bottom_y"], stroke=color,
                            stroke_k=0.13)
            used = True
        if s.get("v_subtitles", s.get("subtitles")):
            sub_y = layout.clamp_y(lay["sub_base"], look.get("sub_shift", s.get("sub_shift", 0)), s.get("sub_size", 78))
    return (base if used else None), sub_y


def render_clip(meta: dict, tr: dict | None, m: dict, s: dict, mode: str, out: Path, seed: int, ctx=None,
                frac=(0.0, 1.0), top_text: str = "", bottom_text: str = "", look: dict | None = None,
                cam_override=None, words_override=None, label: str = "Собираю клип", sig: dict | None = None,
                chat: list[float] | None = None, beats: list[dict] | None = None, uniq_p: dict | None = None) -> dict:
    """beats — сильные точки с абсолютным временем "at" (для правки клипа берутся сохранённые)."""
    from . import dopamine, uniq
    src = Path(meta["path"])
    a, b = m["start"], m["end"]
    rnd = random.Random(seed)
    look = look or {}
    up = uniq_p if uniq_p is not None else uniq.params(uniq.levels_of(s), seed)
    speed = float(up.get("speed", 1.0) or 1.0)
    dur = (b - a) / speed
    info = clip_geometry(src, s, mode, a, b, rnd, cam_override, look)
    words = words_override if words_override is not None else (transcribe.words_in(tr, a, b) if tr else [])
    rel = [[max(0.0, (w[0] - a) / speed), max(0.0, (w[1] - a) / speed), w[2]] for w in words]
    base, sub_y = make_text_layer(s, mode, info, top_text, bottom_text, look)
    work = paths.TEMP / f"r_{out.stem}_{seed}"
    shutil.rmtree(work, ignore_errors=True)
    track = text.build_track(work, dur, base, rel if sub_y is not None else None, s, sub_y)
    dopa = None
    if dopamine.enabled(s):
        if beats is None:
            n = max(1, min(6, int(round(1 + int(s.get("dp_intensity", 6)) / 3))))
            beats = [{**bt, "at": round(a + bt["t"], 2)} for bt in dopamine.beats(sig, chat, words, a, b, max_n=n)]
        rel_b = [{**bt, "t": bt["at"] - a} for bt in beats if a + 0.3 <= bt.get("at", -1) <= b - 0.5]
        dopa = dopamine.from_beats(rel_b, s, seed, speed)
        hook = dopamine.hook_text(s, seed)
        if hook:
            dopa["hook"] = dopamine.hook_png(hook, s, work)
            dopa["hook_y"] = 1290
    filler = None
    g = info["geo"]
    if g.get("filler"):
        from . import anims
        fw, fh = int(g["filler"][2]), int(g["filler"][3])
        sat = _satisfying(s, seed)
        filler = sat or anims.make(s.get("anim", "random"), s, fw, fh, dur, seed)
    picture = None
    if mode == "twitch" and s.get("image") and Path(s["image"]).exists():
        iw, ih = media.media_size(s["image"])
        lk = {**s, **{k: v for k, v in look.items() if k.startswith("image_")}}
        box = layout.picture_box(lk, iw, ih)
        if box:
            picture = (s["image"], box)
    elif mode != "twitch" and info.get("lay", {}).get("picture") and s.get("v_bottom_image"):
        picture = (s["v_bottom_image"], info["lay"]["picture"])
    particles = None
    if info["fx"].get("particles"):
        from . import anims
        particles = anims.particles(info["fx"]["particles"])
    render.render(src, a, dur, g, out, ctx, frac, label, track=track, filler=filler, picture=picture, particles=particles,
                  enhance=bool(s.get("enhance", True)),
                  bitrate=s.get("bitrate", "high"), uniq=up, dopa=dopa)
    shutil.rmtree(work, ignore_errors=True)
    return {**info, "words": words, "uniq": up, "beats": beats or [], "out_dur": dur}


def _satisfying(s: dict, seed: int) -> Path | None:
    """Случайное «залипательное» видео из папки пользователя для нижней половины кадра."""
    folder = s.get("dp_sat_folder") or ""
    if folder and Path(folder).is_dir():
        vids = sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in (".mp4", ".mov", ".webm", ".mkv", ".m4v"))
        if vids:
            return random.Random(seed).choice(vids)
    if str(s.get("anim", "")).startswith("fg:"):               # выбрана группа футажей (Subway, Doodle Jump…)
        from .. import footage
        return footage.pick_group(s["anim"], seed)
    if s.get("anim", "random") in ("random", "library"):      # встроенная библиотека футажей (вкладка «Футажи»)
        from .. import footage
        return footage.pick("gameplay", seed)
    return None


def export_variant(meta: dict, tr, m: dict, s: dict, out: Path, size: tuple[int, int]) -> Path:
    src = Path(meta["path"])
    w, h, _ = media.probe_video(src)
    g = layout.plain_geo((w / h) if w and h else 16 / 9, *size)
    words = transcribe.words_in(tr, m["start"], m["end"]) if tr else []
    rel = [[max(0.0, x[0] - m["start"]), max(0.0, x[1] - m["start"]), x[2]] for x in words]
    work = paths.TEMP / f"v_{out.stem}"
    shutil.rmtree(work, ignore_errors=True)
    scale = size[0] / 1080 * (0.8 if size[0] > size[1] else 0.9)
    track = text.build_track(work, m["end"] - m["start"], None, rel if s.get("subtitles") else None, s,
                             int(size[1] * 0.82), size=size, scale=scale)
    render.render(src, m["start"], m["end"] - m["start"], g, out, track=track, size=size, bitrate=s.get("bitrate", "high"))
    shutil.rmtree(work, ignore_errors=True)
    return out


# --- нарезка ---------------------------------------------------------------------------------------
def run(job: dict, ctx) -> dict:
    mode = job["mode"]
    kind = job.get("kind") or sources.classify(job["source"])
    film = (job.get("overrides") or {}).get("film", store().settings().get("film"))
    if kind["kind"] == "folder" or mode == "film" or (mode == "video" and film):
        from . import film
        return film.run(job, ctx)
    s = tab_settings(job)
    span = job.get("span")
    meta = analysis.resolve(job["source"], s, ctx, span if kind["kind"] != "file" else None)
    an = analysis.analyze(meta, s, ctx)
    if job.get("chat_times") and not an["chat"]:
        an["chat"] = [float(t) for t in job["chat_times"]]
    dur = meta["duration"]
    local_span = None
    if span and kind["kind"] == "file":
        local_span = (float(span[0] or 0), float(span[1] or dur))
    ctx.progress("Ищу лучшие моменты", 0.72)
    used = store().used(job["key"]) if s.get("no_repeat") else []
    tab = "twitch" if mode == "twitch" else "video"
    hints = analysis.hints(meta)
    total, parts = scoring.interest(an["sig"], an["chat"], an["tr"], s, tab, hints)
    all_used = False
    rated = False
    pick_info: dict = {}
    if mode == "video" and s.get("v_cut") == "parts":
        a0, b0 = local_span or (0.0, dur)
        chunks = scoring.split_parts(a0, b0, s, an["quiet"], an["tr"])
        moments = []
        for i, (a, b) in enumerate(chunks, 1):
            r = scoring.rate_part(a, b, an["sig"], total, an["tr"]) if s.get("v_rate_parts", True) else {}
            moments.append({"start": a, "end": b, "peak": a, "score": float(r.get("rating", 0)), "part": i,
                            "why": r.get("why", f"часть {i}"), **r,
                            "text": transcribe.text_in(an["tr"], a, b) if an["tr"] else ""})
        rated = s.get("v_rate_parts", True)
    else:
        if mode == "video":
            s = {**s, "clips": s.get("v_clips", s.get("clips")), "length": s.get("v_length", s.get("length")),
                 "min_length": s.get("v_min_length", s.get("min_length"))}
        moments, all_used, pick_info = curate.pick(total, parts, dur, s, an, hints, used, local_span, tab)
    if not moments:
        return {"folder": None, "all_used": all_used, "note": pick_info.get("note", "")}
    folder = Path(s["output_dir"]) / f"{sources.slug(meta['title'])[:50]}_{dt.datetime.now():%Y-%m-%d_%H%M}"
    folder.mkdir(parents=True, exist_ok=True)
    if job.get("replace") and not s.get("no_repeat"):
        _trash_old(job["key"], mode)
    store().add_cut(mode, str(folder), meta["title"][:80], job["source"], job["key"])
    produce(meta, an, moments, s, mode, folder, job, ctx, rated=rated)
    return {"folder": str(folder), "all_used": all_used, "note": pick_info.get("note", "")}


def _screen_hook(s: dict, pm: dict, m: dict, words, meta: dict, job: dict, category: str,
                 used: set[str] | None = None) -> dict | None:
    """Надпись-хук над видео («Братишкин проверяет баги ГТА 6»). top_mode: off — нет, fixed — свой текст, auto — по клипу."""
    mode = s.get("top_mode", "auto")
    if mode == "off":
        return None
    from . import titles
    if mode == "fixed" and (s.get("top_text") or "").strip():
        return {"text": (s.get("top_text") or "").strip(), "accent_words": 0}
    up = meta.get("uploader") or sources.channel_name(job.get("source", "")) or ""
    from . import headline, naming
    speech = " ".join(str(w[2]) for w in words)
    t = ""
    post: dict = {}
    sc = (pm.get("screen_title") or "").strip()                 # название от Claude (если у пользователя есть ключ)
    if sc and headline.title_ok(sc, speech)[0] and sc not in (used or set()):
        t = sc
    talk = _is_talk(meta, words, category, job)
    sp = naming.speaker_of(meta, s) if talk else None
    if not t and category in ("stream", "game") and not talk:
        # стример разговаривает / смотрит / играет: шаблоны дают обрывки речи («Хочешь попробовать нужно все проговорить
        # где») — называем по смыслу (локальная модель); игру подсказываем, чтобы название было про происходящее в ней
        from . import llmtitle
        st0 = titles.streamer(meta.get("title", ""), up)
        who0 = st0[0] if st0 else (up if up and len(up) < 25 else "")
        g0 = titles.game(meta.get("title", ""), speech)
        ctx0 = (f"Игра: {g0[0]}. Название про то, что происходит в игре или что герой делает, говорит о ней.\n"
                if g0 else "")
        r = llmtitle.suggest(words=words, source_title=meta.get("title", ""), who=who0, settings=s, context=ctx0,
                             avoid=used)
        if r:
            em = titles.EMOJI[titles.mood_of(words) or "laugh"][0]
            acc = len(who0.split()) if who0 and r["screen"].startswith(who0) else 0
            if used is not None:
                used.add(r["screen"])
            site0 = "kick" if "kick" in f"{meta.get('webpage_url', '')} {job.get('source', '')}".lower() else "twitch"
            tags0 = titles.stream_hashtags(streamer=st0, who=who0, game_row=g0, topics=r.get("tags"), site=site0,
                                           source_title=meta.get("title", ""))
            return {"text": r["screen"], "accent_words": acc, "hashtags": ["#" + x for x in tags0],
                    "post_title": f"{r['title']}".strip() if re.search(
                "[\U0001F000-\U0001FFFF\u2600-\u27BF]", r["title"]) else f"{r['title']} {em}", "tags": []}
    if not t and talk:        # подкаст/интервью/разговор: «Отар про Канье Уэста и Моргенштерна»
        post = naming.talk_title(words=words, meta=meta, settings=s, avoid=used) or {}
        t = post.get("text", "")
    if not t and not talk:
        t = titles.hook(words=words, chapter=m.get("chapter", ""), chapter_len=float(m.get("chapter_len") or 0),
                        source_title=meta.get("title", ""), uploader=up, category=category, phrase=pm.get("top_text", ""),
                        avoid=used)
    if not t:       # тема не нашлась — самая цепляющая законченная мысль клипа (с именем говорящего впереди)
        t = headline.make(words=words, source_title=meta.get("title", ""), uploader=up, avoid=used,
                          speaker=(sp.short if sp else ""))
    if not t:       # название на экране есть в КАЖДОМ клипе: запасное (заголовок клипа / источника)
        t = titles.fallback_hook(title=pm.get("title", ""), phrase=pm.get("top_text", ""), words=words,
                                 source_title=meta.get("title", ""))
        if t in (used or set()):
            t = titles.fallback_hook(phrase=pm.get("top_text", ""), words=words, source_title=meta.get("title", "")) or t
    if used is not None and t:
        used.add(t)
    st = titles.streamer(meta.get("title", ""), up)
    acc = post.get("accent_words") if post else (len(st[0].split()) if st and t.startswith(st[0]) else 0)
    return {"text": t, "accent_words": acc or 0, "post_title": post.get("post_title", ""), "tags": post.get("tags", [])}


def _is_talk(meta: dict, words, category: str, job: dict) -> bool:
    """Разговорное видео (подкаст, интервью, ток-шоу): название «кто про что». Стримы и игры — свои шаблоны."""
    from . import titles
    if job.get("mode") == "twitch" or category in ("stream", "react", "film", "series", "game"):
        return False
    speech = " ".join(str(w[2]) for w in words)
    return titles.game(meta.get("title", ""), speech) is None


def _trash_old(key: str, mode: str):
    from ..osutil import trash
    for cut in store().cuts_of_source(key):
        if cut["mode"] != mode:
            continue
        for c in cut["clips"]:
            for f in [c.get("file")] + list((c.get("exports") or {}).values()):
                if f and Path(f).exists():
                    trash(f)
        store().delete_cut(cut["folder"])
    store().drop_hashes(key)


def produce(meta, an, moments, s, mode, folder: Path, job, ctx, rated=False, extra_meta: dict | None = None):
    clips: list[dict] = []
    before = (store().cut(str(folder)) or {}).get("clips") or []
    n = len(moments)
    known = store().hashes()
    used_hooks: set[str] = set()
    from . import virality
    heat = virality.Heat(analysis.hints(meta)["heat"])
    for i, m in enumerate(moments, 1):
        ctx.check()
        f0 = 0.75 + 0.24 * (i - 1) / n
        f1 = 0.75 + 0.24 * i / n
        h = dhash(Path(meta["path"]), m["start"], m["end"])
        if is_dup(h, known):
            log.info("dup skipped %s", m)
            continue
        words = transcribe.words_in(an["tr"], m["start"], m["end"]) if an["tr"] else []
        link, site = sources.moment_link(meta, m["start"] + meta.get("offset", 0))
        from . import montage
        category = montage.category_of(mode, job, extra_meta, f"{meta.get('title', '')} {meta.get('uploader') or ''}".strip())
        mpreset = (job.get("montage_preset") or montage.preset_for(category, s)) if montage.enabled(s) and not job.get("no_montage") else ""
        pm = metamod.make(m, words, meta["title"], site or meta.get("site", ""), link or meta.get("webpage_url", ""), s,
                          category=category, preset=mpreset, uploader=meta.get("uploader") or sources.channel_name(job.get("source", "")) or "",
                          url=meta.get("webpage_url") or job.get("source", ""), seed=i + int(m["start"]))
        pm["lang"] = (an["tr"] or {}).get("lang") or s.get("language", "ru")
        top = ""
        if s.get("top_mode") == "fixed":
            top = s.get("top_text", "")
        elif s.get("top_mode") == "auto":
            top = pm["top_text"]
        bottom = s.get("v_bottom_text", "") if mode != "twitch" else ""
        name = _fmt_name(s.get("name_template", ""), meta["title"], i, m.get("score", 0))
        out = folder / f"{name}.mp4"
        k = 2
        while out.exists():
            out = folder / f"{name}_{k}.mp4"
            k += 1
        seed = random.randrange(1 << 30)
        if montage.enabled(s) and not job.get("no_montage"):
            hk = _screen_hook(s, pm, m, words, meta, job, category, used_hooks)
            if hk and hk.get("hashtags"):                    # набор тегов целиком: стример, площадка, темы, «нарезки»
                pm["hashtags"] = list(hk["hashtags"])
                if pm.get("description"):
                    pm["description"] = re.sub(r"(\n\n)(?:#\S+\s?)+$", lambda mm: mm.group(1) + " ".join(pm["hashtags"]),
                                               pm["description"].rstrip())
            if hk and hk.get("post_title"):                  # для публикации: «Отар Кушанашвили про …» + теги людей
                pm["title"] = hk["post_title"]
                new = [("#" + x) for x in hk.get("tags", []) if x and ("#" + x) not in (pm.get("hashtags") or [])]
                if new:
                    pm["hashtags"] = list(pm.get("hashtags") or []) + new
                    pm["description"] = (pm.get("description") or "") + " " + " ".join(new)
            info = montage.make(meta, an["tr"], m, s, mode, out, seed, ctx, (f0, f0 + (f1 - f0) * 0.8), category,
                                job.get("montage_preset"), sig=an.get("sig"), hook=hk)
            info.setdefault("words", words)
        else:
            info = render_clip(meta, an["tr"], m, s, mode, out, seed, ctx, (f0, f0 + (f1 - f0) * 0.8),
                               top_text=top, bottom_text=bottom, label=f"Собираю клип {i} из {n}",
                               sig=an.get("sig"), chat=an.get("chat"))
        if str(s.get("out_res", "1080")) == "1440":
            try:
                render.upscale_file(out)
            except Exception:  # noqa: BLE001
                log.exception("qhd upscale")
        from . import uniq as uqm
        viral = virality.rate(an.get("sig"), words, an.get("chat"), m["start"], m["end"], mode=mode,
                              audience=heat.level(m["start"], m["end"]) if heat.ok else None)
        exports = {}
        if s.get("export_square"):
            exports["1:1"] = str(export_variant(meta, an["tr"], m, s, out.with_name(out.stem + "_1x1.mp4"), (1080, 1080)))
        if s.get("export_wide"):
            exports["16:9"] = str(export_variant(meta, an["tr"], m, s, out.with_name(out.stem + "_16x9.mp4"), (1920, 1080)))
        th = out.with_suffix(".jpg")
        thumb_dir = paths.CACHE / "thumbs"
        thumb_dir.mkdir(exist_ok=True)
        th = thumb_dir / (hashlib.md5(str(out).encode()).hexdigest()[:16] + ".jpg")
        if info.get("edit"):
            render.thumb(out, min(2.0, max(0.3, montage.tl_duration(info["edit"]) / 3)), th)
        else:
            render.thumb(out, min(m["end"] - m["start"] - 0.2, max(0.5, m.get("peak", m["start"]) - m["start"])), th)
        c = {"file": str(out), "start": m["start"], "end": m["end"], "t": m["start"], "length": int(round(m["end"] - m["start"])),
             "score": m.get("score", 0), "why": m.get("why", "момент"), "text": m.get("text", "")[:600],
             "thumb": str(th), "link": link, "site": site, "editable": True, "top_text": top, "bottom_text": bottom,
             "look": {}, "frame": {"layout": info.get("layout"), "split": bool(info.get("split"))},
             "facecam": info.get("facecam"), "style": info.get("style") or {}, "src": meta["path"],
             "src_title": meta["title"], "src_url": meta.get("webpage_url", ""), "mode": mode, "peak": m.get("peak"),
             "meta": pm, "words": words, "seed": seed, "exports": exports, "gori": None,
             "rights_gori": (extra_meta or {}).get("rights_gori") or _rights(meta, mode, s),
             "series": (extra_meta or {}).get("series") or _series(meta, mode),
             "title": pm.get("title") or name, "created": dt.datetime.now().timestamp(), "viral": viral,
             "mat": bool(viral.get("mat", 0) >= 1), "mat_auto": True, "uniq": info.get("uniq") or {},
             "uniq_info": uqm.describe(info.get("uniq") or {}), "uniq_strength": uqm.strength(info.get("uniq") or {}),
             "beats": info.get("beats") or [], "edit": info.get("edit"), "montage": info.get("montage"),
             "category": category, "source_id": job.get("source_id") or _source_for(meta, mode, job, extra_meta),
             "live": bool(job.get("live")), "tags": [], "posts": []}
        if extra_meta:
            c.update({k: v for k, v in extra_meta.items() if k not in ("rights_gori", "series")})
        if info.get("edit"):
            c["length"] = int(round(montage.tl_duration(info["edit"]) / float(info["edit"].get("speed") or 1)))
        if m.get("payoff_end") is not None:
            c["payoff_end"] = m["payoff_end"]
        if rated:
            c.update({k: m[k] for k in ("rating", "grade", "verdict", "part") if k in m})
            c["why"] = m.get("why", "")
        _quality_gate(c, s)
        try:                                     # спонсорский баннер в середине (кроме фильмов и реакций)
            from . import adbreak
            adbreak.apply_clip(c, save=False)
        except Exception:  # noqa: BLE001
            log.exception("adbreak")
        store().add_hash(job["key"], str(out), h)
        known.append(h)
        store().add_used(job["key"], m["start"], m["end"])
        clips.append(c)
        store().set_clips(str(folder), before + clips)
        ctx.clip(c)
        try:
            from .. import publish
            publish.auto_plan_new_clip(c)
        except Exception:  # noqa: BLE001
            log.debug("autopublish skipped", exc_info=True)
        if s.get("gori_on") and gori_available():
            try:
                from ..integrations import gori
                gori.enqueue(c)
            except Exception:  # noqa: BLE001
                log.exception("gori enqueue")
    if rated and ctx.emit_events:
        from ..api import clip_for_ui
        from .. import events
        events.emit("rated", mode=ctx.mode, clips=[clip_for_ui(c) for c in clips])
    return clips


def _quality_gate(c: dict, s: dict) -> None:
    """Чек-лист по готовому клипу (engine/qa.py, klipper/playbook.json): настоящие кадры против настроек пользователя.
    Название не прошло — один раз исправляем (запасное название + перерисовка); остальное пишем в лог и в клип."""
    from . import headline, montage, qa, titles
    try:
        res = qa.check_clip(c, s)
        if "title" in res["failed"] and c.get("edit") and (c["edit"].get("hook") is not None):
            words = c.get("words") or []
            t = titles.fallback_hook(source_title=c.get("src_title", ""))
            if t and headline.title_ok(t)[0]:
                c["edit"]["hook"]["text"] = t
                montage.rerender(c, c["edit"])
                res = qa.check_clip(c, s)
                log.info("quality gate: название исправлено → %s", t)
        c["qa"] = {"ok": res["ok"], "failed": res["failed"], "checks": res["checks"]}
        if res["ok"]:
            log.info("quality gate: %s — всё по чек-листу", Path(c["file"]).name)
        else:
            log.warning("quality gate: %s не прошёл:\n%s", Path(c["file"]).name, qa.summary(res))
    except Exception:  # noqa: BLE001
        log.exception("quality gate")


def _source_for(meta: dict, mode: str, job: dict, extra_meta: dict | None = None) -> str | None:
    """Карточка источника для клипа: находит или создаёт (стример / канал / сериал / файл)."""
    try:
        from .. import library
        sid = library.source_for_meta(meta, mode, job, extra_meta)
        job["source_id"] = sid
        return sid
    except Exception:  # noqa: BLE001
        log.debug("source_for", exc_info=True)
        return None


def gori_available() -> bool:
    from .. import IS_WIN
    if IS_WIN:
        return False
    try:
        from ..integrations import gori  # noqa: F401  (в Windows-сборке модуля нет)
        return True
    except ImportError:
        return False


def _rights(meta: dict, mode: str, s: dict) -> str:
    own = (s.get("channel") or "").lower()
    if mode == "twitch" and own and own in (meta.get("webpage_url") or "").lower() + (meta.get("uploader") or "").lower():
        return "Свой геймплей"
    return "Не проверено — не публиковать"


def _series(meta: dict, mode: str) -> str:
    if mode == "twitch":
        site = "Kick" if "kick" in (meta.get("webpage_url") or "") else "Twitch"
        return f"{site} · {meta.get('uploader') or ''}".strip(" ·")
    site = meta.get("extractor") or meta.get("site") or "файл"
    return f"{site.capitalize()} · {meta.get('uploader') or meta['title'][:30]}".strip(" ·")


# --- вспомогательное для UI ------------------------------------------------------------------------
def _local_for_preview(source: str, s: dict, length: float = 40) -> dict | None:
    c = sources.classify(source)
    if c["kind"] == "file" and c.get("exists"):
        p = Path(source).expanduser()
        return {"path": str(p), "title": p.stem, "duration": media.duration(p), "webpage_url": ""}
    if c["kind"] in ("video", "stream"):
        start = 600.0 if c["kind"] == "stream" else 0.0
        try:
            return sources.download(source, s, None, section=(start, start + length), max_height=720)
        except Exception:  # noqa: BLE001
            try:
                return sources.download(source, s, None, section=(0, length), max_height=720)
            except Exception:  # noqa: BLE001
                return None
    return None


def _sample_video() -> Path:
    p = paths.CACHE / "sample_stream.mp4"
    if not p.exists():
        media.ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=12", "-f", "lavfi", "-i",
                     "sine=f=330:d=12", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                     "-c:a", "aac", "-shortest", str(p))
    return p


def test_render(mode: str, source: str = "") -> dict:
    s = st.tab_view(store().settings(), mode)
    meta = _local_for_preview(source, s) if source else None
    if not meta:
        p = _sample_video()
        meta = {"path": str(p), "title": "test", "duration": 12.0}
    src = Path(meta["path"])
    d = meta["duration"] or media.duration(src)
    a = max(0.0, min(d - 8, d * 0.3))
    words = [[a + 0.3 + i * 0.45, a + 0.7 + i * 0.45, w] for i, w in
             enumerate("вот это поворот смотри что сейчас будет ого жесть".split())]
    tr = None
    out = paths.TEMP / f"test_{random.randrange(1 << 20)}.mp4"
    m = {"start": a, "end": min(d, a + 8), "peak": a + 4}
    top = s.get("top_text") if s.get("top_mode") == "fixed" else "надпись из клипа"
    tab = "twitch" if mode == "twitch" else "video"
    demo_beats = [{"at": a + 2.2, "t": 2.2, "kind": "laugh", "power": 0.8}, {"at": a + 5.6, "t": 5.6, "kind": "loud", "power": 0.6}]
    render_clip(meta, tr, m, s, tab, out, random.randrange(1 << 30), top_text=top if s.get("top_mode") != "off" else "",
                bottom_text=s.get("v_bottom_text", "") if tab == "video" else "", words_override=words, beats=demo_beats)
    return {"file": str(out), "url": server.media_url(out)}


def _png_data(path: Path) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode()


def preview_frame(source: str) -> dict:
    s = st.tab_view(store().settings(), "video")
    meta = _local_for_preview(source, s)
    if not meta:
        return {"error": "не получилось открыть видео"}
    src = Path(meta["path"])
    d = meta["duration"] or media.duration(src)
    t = d * 0.35
    out = paths.TEMP / "preview.mp4"
    words = [[t + 0.0, t + 0.6, "вот"], [t + 0.0, t + 0.6, "это"], [t, t + 2, "поворот"]]
    top = s.get("top_text") if s.get("top_mode") == "fixed" else "надпись из клипа"
    render_clip(meta, None, {"start": t, "end": t + 0.5, "peak": t}, s, "video", out, 7,
                top_text=top if s.get("top_mode") != "off" else "", bottom_text=s.get("v_bottom_text", ""),
                words_override=words)
    jpg = paths.TEMP / "preview.jpg"
    media.ffmpeg("-i", str(out), "-frames:v", "1", "-vf", "scale=540:-2", "-q:v", "3", str(jpg))
    return {"img": _png_data(jpg)}


def facecam_frame(source: str, find: bool = True) -> dict:
    s = store().settings()
    meta = _local_for_preview(source, s, 60) if source else None
    if not meta:
        if not source:
            return {"error": "Вставь на главном экране ссылку на запись стрима или выбери файл"}
        return {"error": "Не получилось загрузить кусок стрима"}
    src = Path(meta["path"])
    d = meta["duration"] or media.duration(src)
    t = d * 0.4
    f = media.frame_at(src, t, 1280)
    if f is None:
        return {"error": "Не получилось достать кадр"}
    import cv2
    jpg = paths.CACHE / "stream_frame.jpg"
    cv2.imwrite(str(jpg), f, [cv2.IMWRITE_JPEG_QUALITY, 85])
    live = paths.CACHE / "live.mp4"
    try:
        media.ffmpeg("-ss", f"{max(0, t - 5):.2f}", "-t", "12", "-i", str(src), "-vf", "scale=960:-2", *render.encoder_args("2M"),
                     "-an", str(live))
    except Exception:  # noqa: BLE001
        pass
    auto = None
    if find:
        from . import facecam
        frames = [x for x in (media.frame_at(src, d * k / 8, 640) for k in range(2, 7)) if x is not None]
        auto = facecam.find_cam(frames)
    return {"img": _png_data(jpg), "auto": auto, "facecam": s["facecam"], "facecam_set": s.get("facecam_set")}


def blur_frame(key: str, find: bool) -> dict:
    jpg = paths.CACHE / "stream_frame.jpg"
    if not jpg.exists():
        return {"error": "Сначала покажи кадр со стрима: «Кадр» → «Показать кадр со стрима»"}
    res = {"img": _png_data(jpg)}
    if find:
        from .. import IS_MAC
        if not IS_MAC:
            return {"error": "Автопоиск надписей работает только на Mac. Выдели рекламу мышкой."}
        from . import ocr
        res["areas"] = ocr.find_ads(jpg)
    return res
