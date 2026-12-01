"""Режим «Кино»: фильмы и сериалы. Сцены (смена кадра) + диалоги (готовые субтитры или Whisper) вместо чата.
Скоринг: эмоциональные пики голоса, смена интонации, нарастание музыки, яркие сцены, цитируемые реплики, хук."""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import numpy as np

from ..store import get as store
from . import analysis, media, pipeline, scoring, sources

EP_RX = re.compile(r"[Ss](\d{1,2})[ ._-]*[EeЕе](\d{1,3})|(\d{1,2})x(\d{2,3})|[Сс]езон[ ._-]*(\d+).*?[Сс]ери[яи][ ._-]*(\d+)")


def episode_tag(name: str, idx: int | None = None) -> str:
    m = EP_RX.search(name)
    if m:
        g = [x for x in m.groups() if x]
        return f"S{int(g[0]):02d}E{int(g[1]):02d}"
    m = re.search(r"(?:серия|episode|ep|e)[ ._-]*(\d{1,3})", name, re.I)
    if m:
        return f"S01E{int(m.group(1)):02d}"
    return f"S01E{idx:02d}" if idx else ""


def scene_cuts(src: Path, ctx=None, frac=(0.0, 1.0)) -> list[float]:
    """Смены кадра по разнице гистограмм (шаг 0,25 с). Кэш по файлу."""
    from .. import paths
    cache = paths.CACHE / f"scenes_{media.file_hash(src)}.npy"
    if cache.exists():
        return np.load(cache).tolist()
    import cv2
    total = media.duration(src) or 1
    prev = None
    diffs, times = [], []
    for t, g in media.frames_sampled(src, 0.25, 96):
        h = cv2.calcHist([g], [0], None, [32], [0, 256]).ravel()
        h /= h.sum() + 1e-9
        if prev is not None:
            diffs.append(float(np.abs(h - prev).sum()))
            times.append(t)
        prev = h
        if ctx and len(times) % 200 == 0:
            ctx.progress("Ищу смены сцен", frac[0] + (frac[1] - frac[0]) * min(1, t / total))
    if not diffs:
        return []
    d = np.array(diffs)
    thr = max(0.35, float(np.median(d) + 6 * np.median(np.abs(d - np.median(d)))))
    cuts = []
    for t, v in zip(times, d):
        if v > thr and (not cuts or t - cuts[-1] > 0.6):
            cuts.append(round(t, 2))
    np.save(cache, np.array(cuts))
    return cuts


def film_interest(sig: dict, tr: dict | None, cuts: list[float], s: dict) -> tuple[np.ndarray, dict]:
    BIN = scoring.BIN
    n = len(sig["t"])
    parts = {}
    sl = s.get("sliders") or {}

    def w(name, default=5):
        return (sl.get(name, default) or 0) / 5

    voice = np.maximum(sig["shout"], sig["scream"])
    parts["shout"] = scoring._smooth(np.clip(voice, 0, 6), 3) * 1.2 * w("shout")
    parts["laugh"] = scoring._smooth(np.clip(sig["laugh"], 0, 6), 3) * 1.4 * w("laugh")
    parts["impact"] = scoring._smooth(np.clip(sig["impact"] + sig["gun"] * 0.5, 0, 6), 3) * 0.7 * w("impact")
    # смена интонации: резкий скачок громкости речи
    db = sig.get("db", np.zeros(n))
    jump = np.abs(np.diff(scoring._smooth(db, 1.5), prepend=db[:1] if len(db) else 0))
    parts["react"] = scoring._smooth(np.clip(scoring._z(jump) - 1.5, 0, 5), 3) * 0.6 * w("react")
    # нарастание музыки/напряжения: устойчивый рост громкости за ~10 с
    k = int(10 / BIN)
    if n > 2 * k:
        sm = scoring._smooth(db, 4)
        rise = np.zeros(n)
        rise[k:] = sm[k:] - sm[:-k]
        parts["scream"] = np.clip(scoring._z(rise) - 1.0, 0, 4) * 0.8 * w("scream")
    # яркие сцены: частые склейки + громко
    cut_c = np.zeros(n)
    for c in cuts:
        i = int(c / BIN)
        if 0 <= i < n:
            cut_c[i] += 1
    dens = scoring._smooth(cut_c, 6)
    parts["gun"] = np.clip(scoring._z(dens) - 1, 0, 4) * np.clip(sig["loud"], 0.3, 3) * 0.6 * w("gun")
    # цитируемые реплики: короткие законченные фразы, особенно с ! или ?
    quotes = np.zeros(n)
    for seg in (tr or {}).get("segments", []):
        words = seg["text"].split()
        if 3 <= len(words) <= 10 and re.search(r"[.!?…]$", seg["text"].strip()):
            i = int(seg["s"] / BIN)
            if 0 <= i < n:
                quotes[i] += 1.5 if seg["text"].strip()[-1] in "!?" else 0.8
    parts["words"] = scoring._smooth(quotes, 4) * 1.2
    total = sum(parts.values()) if parts else np.zeros(n)
    return total, parts


def run(job: dict, ctx) -> dict:
    kind = job.get("kind") or sources.classify(job["source"])
    s = pipeline.tab_settings({**job, "mode": "video"})
    s = {**s, "clips": s.get("v_clips", 6), "length": s.get("v_length", 50), "min_length": s.get("v_min_length", 20)}
    files = kind.get("files") if kind["kind"] == "folder" else [job["source"]]
    if not files:
        raise pipeline._user_error("В папке нет видеофайлов (mp4, mkv, mov, avi…)")
    series = kind["kind"] == "folder" or len(files) > 1
    base_title = Path(job["source"]).expanduser().name if kind["kind"] in ("file", "folder") else ""
    folder = Path(s["output_dir"]) / f"Кино_{sources.slug(base_title or 'film')[:50]}_{dt.datetime.now():%Y-%m-%d_%H%M}"
    folder.mkdir(parents=True, exist_ok=True)
    if job.get("replace") and not s.get("no_repeat"):
        pipeline._trash_old(job["key"], "video")
    store().add_cut("video", str(folder), ("Сериал: " if series else "Кино: ") + (base_title or "фильм")[:70],
                    job["source"], job["key"])
    all_clips = []
    n_eps = len(files)
    per_ep = max(1, int(s["clips"]) // n_eps) if series and n_eps > 3 else int(s["clips"])
    for ei, f in enumerate(files, 1):
        ctx.check()

        class Sub:     # прогресс серии внутри общего
            def __init__(self, base):
                self.b = base

            def progress(self, text, frac=None):
                lab = f"Серия {ei} из {n_eps}: {text}" if series else text
                ctx.progress(lab, None if frac is None else ((ei - 1) + frac) / n_eps)

            def __getattr__(self, k):
                return getattr(self.b, k)

        sub = Sub(ctx)
        meta = analysis.resolve(f, s, sub)
        tracks = media.audio_tracks(meta["path"])
        ti = int(s.get("film_audio_track") or 0)
        track = tracks[ti]["index"] if 0 < ti < len(tracks) else None
        an = analysis.analyze(meta, s, sub, track=track, prefer_subs=True)
        cuts = scene_cuts(Path(meta["path"]), sub, (0.7, 0.74))
        sub.progress("Ищу лучшие сцены", 0.75)
        total, parts = film_interest(an["sig"], an["tr"], cuts, s)
        quiet = an["quiet"] + [(c - 0.01, c) for c in cuts]
        dur = meta["duration"]
        ss = {**s, "clips": per_ep, "skip_start_seconds": min(90, dur * 0.03), "skip_end_seconds": min(240, dur * 0.06),
              "min_gap_seconds": max(30, s["length"])}
        used = store().used(job["key"]) if s.get("no_repeat") else []
        moments, _ = scoring.pick_moments(total, parts, dur, ss, an["tr"], quiet, used, None, "twitch")
        # хук: первые 2 с клипа должны цеплять — сдвигаем начало к ближайшей реплике/склейке перед пиком
        for m in moments:
            first = [c for c in cuts if m["start"] <= c <= m["start"] + 4]
            if first and (m["peak"] - first[0]) > s["min_length"] * 0.5:
                m["start"] = first[0]
        tag = episode_tag(Path(f).name, ei if series else None)
        title = meta["title"]
        extra = {"rights_gori": "Не проверено — не публиковать", "mode": "film",
                 "series": f"Сериал · {tag}" if series else f"Кино · {title[:40]}", "episode": tag}
        clips = pipeline.produce(meta, an, moments, {**s, "name_template": (f"{tag}_" if tag else "") +
                                                     (s.get("name_template") or "{источник}_{n}")},
                                 "video", folder, job, ctx, extra_meta=extra)
        for c in clips:
            c["meta"]["film"] = {"episode": tag, "timecode": pipeline_time(c["start"]), "title": title}
            store().update_clip(c["file"], meta=c["meta"])
        all_clips += clips
    return {"folder": str(folder)}


def pipeline_time(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}"
