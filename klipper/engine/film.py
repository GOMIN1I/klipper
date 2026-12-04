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
    return visual(src, ctx, frac)["cuts"]


def visual(src: Path, ctx=None, frac=(0.0, 1.0)) -> dict:
    """Один проход по кадрам (4 в секунду, 96 px): смены кадра, движение в кадре и яркость.
    -> {"cuts": [t], "t": array, "motion": array (0..1), "bright": array (0..1)}. Кэш по файлу."""
    from .. import paths
    h = media.file_hash(src)
    cache = paths.CACHE / f"vis_{h}.npz"
    if cache.exists():
        try:
            z = np.load(cache)
            return {"cuts": z["cuts"].tolist(), "t": z["t"], "motion": z["motion"], "bright": z["bright"]}
        except Exception:  # noqa: BLE001
            pass
    import cv2
    total = media.duration(src) or 1
    prev = prevg = None
    diffs, times, motion, bright, ts = [], [], [], [], []
    for t, g in media.frames_sampled(src, 0.25, 96):
        hst = cv2.calcHist([g], [0], None, [32], [0, 256]).ravel()
        hst /= hst.sum() + 1e-9
        gf = g.astype(np.float32)
        ts.append(t)
        bright.append(float(gf.mean() / 255))
        motion.append(float(np.abs(gf - prevg).mean() / 255) if prevg is not None and prevg.shape == gf.shape else 0.0)
        if prev is not None:
            diffs.append(float(np.abs(hst - prev).sum()))
            times.append(t)
        prev, prevg = hst, gf
        if ctx and len(ts) % 200 == 0:
            ctx.progress("Ищу смены сцен", frac[0] + (frac[1] - frac[0]) * min(1, t / total))
    cuts = []
    if diffs:
        d = np.array(diffs)
        thr = max(0.35, float(np.median(d) + 6 * np.median(np.abs(d - np.median(d)))))
        for t, v in zip(times, d):
            if v > thr and (not cuts or t - cuts[-1] > 0.6):
                cuts.append(round(t, 2))
    out = {"cuts": cuts, "t": np.array(ts), "motion": np.array(motion), "bright": np.array(bright)}
    try:
        np.savez(cache, cuts=np.array(cuts), t=out["t"], motion=out["motion"], bright=out["bright"])
    except Exception:  # noqa: BLE001
        pass
    return out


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
    s = {**s, "clips": s.get("v_clips", 6), "length": s.get("v_length", 50), "min_length": s.get("v_min_length", 20),
         "max_height": max(int(s.get("max_height") or 1080), 2160)}     # кадр 9:16/4:5 из фильма — нужен запас по пикселям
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
        vis = visual(Path(meta["path"]), sub, (0.7, 0.74))
        cuts = vis["cuts"]
        sub.progress("Ищу лучшие сцены", 0.75)
        dur = meta["duration"]
        used = store().used(job["key"]) if s.get("no_repeat") else []
        tag = episode_tag(Path(f).name, ei if series else None)
        title = meta["title"]
        extra = {"rights_gori": "Не проверено — не публиковать", "mode": "film",
                 "series": f"Сериал · {tag}" if series else f"Кино · {title[:40]}", "episode": tag}
        moments = []
        if _dialog_preset(job, s, extra, meta):
            # эдит: сцена-диалог с хуком → развязка → дроп (docs/EPIC_EDIT_STANDARD.md)
            moments = dialog_moments(an["tr"], an["sig"], vis, dur, per_ep, used,
                                     float(s.get("v_min_length") or 40), float(s.get("v_length") or 55))
        if not moments:
            total, parts = film_interest(an["sig"], an["tr"], cuts, s)
            quiet = an["quiet"] + [(c - 0.01, c) for c in cuts]
            ss = {**s, "clips": per_ep, "skip_start_seconds": min(90, dur * 0.03), "skip_end_seconds": min(240, dur * 0.06),
                  "min_gap_seconds": max(30, s["length"])}
            moments, _ = scoring.pick_moments(total, parts, dur, ss, an["tr"], quiet, used, None, "twitch")
            # хук: первые 2 с клипа должны цеплять — сдвигаем начало к ближайшей реплике/склейке перед пиком
            for m in moments:
                first = [c for c in cuts if m["start"] <= c <= m["start"] + 4]
                if first and (m["peak"] - first[0]) > s["min_length"] * 0.5:
                    m["start"] = first[0]
        clips = pipeline.produce(meta, an, moments, {**s, "name_template": (f"{tag}_" if tag else "") +
                                                     (s.get("name_template") or "{источник}_{n}")},
                                 "video", folder, job, ctx, extra_meta=extra)
        for c in clips:
            c["meta"]["film"] = {"episode": tag, "timecode": pipeline_time(c["start"]), "title": title}
            store().update_clip(c["file"], meta=c["meta"])
        all_clips += clips
    return {"folder": str(folder)}


def _dialog_preset(job: dict, s: dict, extra: dict, meta: dict) -> bool:
    from . import montage
    if not montage.enabled(s) or job.get("no_montage"):
        return False
    cat = montage.category_of("film", job, extra, meta.get("title", ""))
    pid = job.get("montage_preset") or montage.preset_for(cat, s)
    return (montage._resolved(pid, cat).get("cuts") or {}).get("mode") == "dialog"


def pipeline_time(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}"


# --- эдит по диалогу ------------------------------------------------------------------------------
HOOK_RX = re.compile(r"^(почему|зачем|что|как|кто|где|когда|сколько|никто|если|ты|вы|стой|стоп|нет|прости|простите|"
                     r"послушай|слушай|знаешь|помнишь|я знаю|я думал|я видел|мы|он|она|скажи|ну что)\b", re.I)
WEAK_START = re.compile(r"^(и|а|но|потому|поэтому|так что|то есть|ну|да|ага|угу|это)\b", re.I)


def lines_of(tr: dict | None) -> list[dict]:
    """Слова транскрипта → реплики: рвём на конце предложения или паузе > 0,8 с."""
    words = []
    for seg in (tr or {}).get("segments", []):
        words += [[float(w[0]), float(w[1]), str(w[2]).strip()] for w in seg.get("words") or [] if str(w[2]).strip()]
    words.sort(key=lambda w: w[0])
    out, cur = [], []
    for i, w in enumerate(words):
        if cur and w[0] - cur[-1][1] > 0.8:
            out.append(cur)
            cur = []
        cur.append(w)
        if re.search(r"[.!?…]$", w[2]):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return [{"a": ln[0][0], "b": ln[-1][1], "text": " ".join(x[2] for x in ln), "words": ln} for ln in out]


def _hook_score(text: str) -> float:
    t = text.strip()
    n = len(t.split())
    sc = 0.0
    if t.endswith("?"):
        sc += 2.0
    elif t.endswith("!"):
        sc += 1.0
    if n <= 8:
        sc += 0.8
    if HOOK_RX.search(t):
        sc += 0.8
    if WEAK_START.search(t):
        sc -= 2.0
    if n <= 1:
        sc -= 1.0
    return sc


def _payoff_score(text: str) -> float:
    t = text.strip()
    n = len(t.split())
    sc = 0.0
    if 1 <= n <= 6:
        sc += 1.5
    elif n > 12:
        sc -= 1.0
    if t.endswith("!"):
        sc += 1.0
    elif t.endswith("."):
        sc += 0.5
    elif t.endswith("?"):
        sc += 0.2
    else:
        sc -= 1.0
    if re.search(r"\d|один|никогда|всё|конец|умр|смерт|победа|проиграл", t.lower()):
        sc += 0.6
    return sc


def _arr_mean(t: np.ndarray, v: np.ndarray, a: float, b: float) -> float:
    sel = (t >= a) & (t <= b)
    return float(v[sel].mean()) if sel.any() else 0.0


def edited_length(lines: list[dict], tail: float) -> float:
    """Длина после монтажа: реплики + паузы, ужатые до 0,5 с, + хвост-кульминация."""
    if not lines:
        return 0.0
    tot = sum(x["b"] - x["a"] for x in lines)
    for x, y in zip(lines, lines[1:]):
        tot += min(0.5, max(0.0, y["a"] - x["b"])) if y["a"] - x["b"] < 3 else 2.0
    return tot + tail + 0.6


def dialog_moments(tr: dict | None, sig: dict | None, vis: dict, dur: float, n: int, used: list | None = None,
                   lmin: float = 40.0, lmax: float = 55.0) -> list[dict]:
    """Моменты для эдита по фильму (как у топовых эдиторов): сцена-диалог, которая начинается с цепляющей
    реплики (вопрос, интрига), раскручивается и заканчивается короткой сильной фразой, после которой идёт
    экшен — туда ставится дроп трека. -> [{start, end, peak, score, why, text, payoff, tail}]"""
    lines = lines_of(tr)
    if len(lines) < 4:
        return []
    vt = np.asarray(vis.get("t", []), dtype=float)
    vm = np.asarray(vis.get("motion", []), dtype=float)
    mref = float(np.percentile(vm[vm > 0], 85)) if (vm > 0).any() else 1.0
    st = np.asarray((sig or {}).get("t", []), dtype=float)
    loud = np.asarray((sig or {}).get("loud", []), dtype=float)
    skip_a, skip_b = min(20.0, dur * 0.02), dur - min(30.0, dur * 0.04)
    cands = []
    for i, first in enumerate(lines):
        if first["a"] < skip_a:
            continue
        h = _hook_score(first["text"])
        if h < 0.5:
            continue
        for j in range(i + 1, len(lines)):
            last = lines[j]
            if last["b"] > skip_b:
                break
            if not re.search(r"[.!?…]$", last["text"]) or len(last["text"].split()) < 2 and not last["text"].endswith("!"):
                continue                         # развязка — законченная фраза, не обрывок
            gaps = [lines[k + 1]["a"] - lines[k]["b"] for k in range(i, j)]
            if gaps and max(gaps) > 12:          # сцена кончилась
                break
            # хвост: экшен после развязки до следующей реплики — под дроп трека (3–25 с, сколько нужно до 40+)
            nxt = next((x["a"] for x in lines[j + 1:] if len(x["text"].split()) >= 2), skip_b)
            free = max(0.0, min(nxt - last["b"] - 0.3, 25.0))
            talk = edited_length(lines[i:j + 1], 0.0)
            want = min(free, max(4.0, lmin + 3 - talk))
            tail = want if want >= 2.5 else 0.0
            act = _arr_mean(vt, vm, last["b"], last["b"] + max(tail, 1.0)) / max(mref, 1e-6)
            ln = edited_length(lines[i:j + 1], tail)
            if ln > lmax:
                break
            if ln < lmin - 3:
                continue
            p = _payoff_score(last["text"])
            speech = sum(x["b"] - x["a"] for x in lines[i:j + 1])
            span = last["b"] - first["a"]
            dens = speech / max(span, 1.0)
            qs = sum(1 for x in lines[i:j + 1] if x["text"].endswith("?"))
            emo = _arr_mean(st, loud, first["a"], last["b"] + tail) if len(st) else 0.0
            sc = (h * 1.2 + p * 1.2 + min(2.0, act * 1.5) * (1.0 if tail else 0.3) + min(1.5, qs * 0.4)
                  + (1.0 if 0.35 <= dens <= 0.9 else 0.0) + 0.3 * float(np.clip(emo, 0, 3)))
            if lmin <= ln <= lmax:
                sc += 1.0
            cands.append({"start": first["a"], "end": last["b"] + tail, "speech_end": last["b"], "tail": round(tail, 2),
                          "score": round(float(sc), 3), "hook": first["text"], "payoff": last["text"], "len": ln,
                          "text": " ".join(x["text"] for x in lines[i:j + 1])})
    cands.sort(key=lambda c: -c["score"])
    out: list[dict] = []
    for c in cands:
        if any(c["start"] < o["end"] + 5 and o["start"] < c["end"] + 5 for o in out):
            continue
        if used and any(c["start"] < b and a < c["end"] for a, b in used):
            continue
        out.append(c)
        if len(out) >= n:
            break
    out.sort(key=lambda c: c["start"])
    return [{"start": round(c["start"], 3), "end": round(c["end"], 3), "peak": c["speech_end"], "score": c["score"],
             "why": f"хук «{c['hook'][:40]}» → «{c['payoff'][:30]}»", "text": c["text"][:600],
             "payoff_end": round(c["speech_end"], 3), "tail": c["tail"], "epic": True} for c in out]
