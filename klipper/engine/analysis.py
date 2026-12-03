"""Общий шаг анализа: источник → локальный файл → аудио → сигналы → речь → чат. Кэшируется на каждом шаге."""
from __future__ import annotations

import logging
import re
from pathlib import Path

from .. import paths
from . import audio, media, sources, transcribe

log = logging.getLogger("klipper.analysis")


def resolve(source: str, s: dict, ctx=None, span=None) -> dict:
    """-> meta {path, title, duration, uploader, webpage_url, kind, site, vod_id, offset}"""
    c = sources.classify(source)
    if c["kind"] == "file":
        p = Path(source).expanduser()
        return {"path": str(p), "title": p.stem, "duration": media.duration(p), "uploader": "", "webpage_url": "",
                "kind": "file", "site": "", "offset": 0.0}
    if c["kind"] in ("channel", "playlist", "folder"):
        from ..jobs import UserError
        raise UserError("Это ссылка на канал или плейлист: выбери конкретное видео")
    if ctx:
        ctx.progress("Узнаю, что за видео", 0.01)
    section = None
    if span and (span[0] or span[1]):
        section = (float(span[0] or 0), float(span[1] or 10 ** 7))
    meta = sources.download(source, s, ctx, section=section, max_height=int(s.get("max_height", 1080)))
    meta = {**meta, "kind": c["kind"], "site": c.get("site", ""), "offset": section[0] if section else 0.0}
    m = re.search(r"twitch\.tv/videos/(\d+)", source)
    if m:
        meta["vod_id"] = m.group(1)
    meta["duration"] = media.duration(meta["path"]) or meta.get("duration") or 0
    if "heatmap" not in meta and c.get("site") == "youtube":      # видео скачано раньше, чем появились подсказки
        meta.update(sources.fetch_extras(meta.get("webpage_url") or source, s))
    if c.get("site") == "youtube" and s.get("skip_ads", True):     # разметка рекламы от зрителей (SponsorBlock)
        from . import ads
        meta["sponsor"] = ads.sponsorblock(meta.get("webpage_url") or source)
    return meta


def hints(meta: dict) -> dict:
    """Подсказки из самого сервиса: таймкоды автора и места, которые зрители пересматривают (время — внутри файла)."""
    off = float(meta.get("offset", 0.0) or 0.0)
    heat = [[a - off, b - off, v] for a, b, v in meta.get("heatmap") or [] if b - off > 0]
    chapters = [{**c, "s": c["s"] - off} for c in meta.get("chapters") or [] if c["s"] - off >= 0]
    sponsor = [[a - off, b - off] for a, b in meta.get("sponsor") or [] if b - off > 0]
    return {"heat": heat, "chapters": chapters, "ads": sponsor}


def analyze(meta: dict, s: dict, ctx=None, need_speech: bool = True, track: int | None = None,
            prefer_subs: bool = False) -> dict:
    """-> {"wav", "sig", "tr", "chat", "quiet"}"""
    src = Path(meta["path"])
    key = media.file_hash(src, str(track))
    wav = paths.CACHE / f"audio_{key}.wav"
    if ctx:
        ctx.progress("Достаю звук", 0.31)
    if not media.has_audio(src):
        from ..jobs import UserError
        raise UserError("В этом видео нет звука: программе не на что опереться")
    media.extract_audio(src, wav, track=track)
    sig = audio.analyze(wav, ctx, (0.32, 0.4))
    tr = None
    if prefer_subs:
        tr = transcribe.from_subtitles(src)
        if tr and ctx:
            ctx.progress("Беру готовые субтитры фильма", 0.42)
    if tr is None and need_speech:
        tr = transcribe.transcribe(wav, s.get("whisper_model", "small"), s.get("language", "ru"), ctx, (0.4, 0.7))
    chat: list[float] = []
    if meta.get("vod_id"):
        if ctx:
            ctx.progress("Читаю чат стрима", 0.7)
        chat = [t - meta.get("offset", 0.0) for t in sources.twitch_chat(meta["vod_id"], meta["duration"], ctx)]
    return {"wav": wav, "sig": sig, "tr": tr, "chat": chat, "quiet": audio.silences(sig)}
