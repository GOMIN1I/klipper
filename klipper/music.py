"""Музыкальная библиотека: копии треков, анализ звука (BPM, биты, дроп, энергия), классификация и автоподбор.

Всё локально: ffmpeg декодирует трек в моно 22050 Гц, дальше numpy. Без сети и ключей.

Где лежит:
  <DATA>/music/files/<id>.<ext>   — копии треков (оригиналы пользователя не трогаем)
  <DATA>/music/catalog.json       — список карточек треков (атомарная запись)
  <DATA>/music/waves/<id>.json    — пики волны (2000 точек) для waveform()

Публичные функции возвращают простые dict/list и не бросают исключений: ошибка — {"error": "..."}.
"""
from __future__ import annotations

import functools
import hashlib
import json
import logging
import os
import random
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from . import paths

log = logging.getLogger("klipper.music")

ANALYSIS_VERSION = 1
SR = 22050
N_FFT = 1024
HOP = 256
FPS = SR / HOP                       # ~86.13 кадров огибающей в секунду
ONSET_LAG = 0.0113                   # окно STFT центрировано: пик flux на ~11 мс раньше атаки (замерено на щелчках)
AUDIO_EXT = {".mp3", ".m4a", ".wav", ".ogg", ".flac"}
DEFAULT_FOLDER = Path.home() / "Music" / "FOR SHORTS"
WAVE_POINTS = 2000

GENRES = ["phonk", "brazilian phonk / funk", "slowed + reverb", "instrumental hip-hop", "rock",
          "lofi/indie", "comedy background (Kevin MacLeod)", "comedy/game background", "pop instrumental",
          "darkwave / synth", "hip-hop / soul"]
MOODS = ["агрессивный", "эпичный", "грустный", "спокойный", "дурашливый/goofy", "бодрый"]
CATEGORIES = ["film", "series", "game", "stream", "universal"]
PLATFORMS = ["shorts", "tiktok"]
VIBES = ["sad_chill", "goofy"]
CLASS_FIELDS = ("genre", "mood", "categories", "platforms", "universal", "stream_vibe")

_lock = threading.RLock()
_import_lock = threading.Lock()


# --------------------------------------------------------------------------------------------
# пути и каталог
# --------------------------------------------------------------------------------------------
def _root() -> Path:
    return Path(paths.DATA) / "music"


def _files_dir() -> Path:
    return _root() / "files"


def _waves_dir() -> Path:
    return _root() / "waves"


def _catalog_path() -> Path:
    return _root() / "catalog.json"


def _load() -> list[dict]:
    p = _catalog_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save(tracks: list[dict]) -> None:
    p = _catalog_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".tmp{os.getpid()}_{threading.get_ident()}")
    tmp.write_text(json.dumps(tracks, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, p)


def _emit(text: str, frac: float | None = None) -> None:
    try:
        from . import events
        events.emit("music", text=text, frac=frac)
    except Exception:  # noqa: BLE001
        pass


def _safe(default):
    """Публичные функции не бросают: ошибка -> default (или {"error": ...} для dict-ответов)."""
    def deco(fn):
        @functools.wraps(fn)
        def wrap(*a, **kw):
            try:
                return fn(*a, **kw)
            except Exception as e:  # noqa: BLE001
                log.exception("music.%s", fn.__name__)
                if default == "error":
                    return {"error": f"Музыка: {e}"}
                return default() if callable(default) else default
        return wrap
    return deco


# --------------------------------------------------------------------------------------------
# декодирование и признаки
# --------------------------------------------------------------------------------------------
def _decode(path: Path) -> tuple[np.ndarray, dict]:
    """Моно 22050 Гц float32 + интегральная громкость (EBU R128) из той же команды ffmpeg."""
    cmd = [paths.FFMPEG, "-hide_banner", "-nostats", "-nostdin", "-i", str(path), "-vn",
           "-af", "ebur128=framelog=quiet", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=600)
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError("не удалось декодировать звук: " + r.stderr.decode("utf-8", "replace")[-300:])
    y = np.frombuffer(r.stdout, dtype=np.float32).copy()
    err = r.stderr.decode("utf-8", "replace")
    loud = {}
    m = re.search(r"Integrated loudness:\s*I:\s*(-?[\d.]+|-inf)\s*LUFS", err)
    if m and m.group(1) != "-inf":
        loud["lufs"] = float(m.group(1))
    m = re.search(r"LRA:\s*(-?[\d.]+)\s*LU", err)
    if m:
        loud["lra"] = float(m.group(1))
    return y, loud


def _probe_tags(path: Path) -> dict:
    try:
        r = subprocess.run([paths.FFPROBE, "-v", "error", "-print_format", "json", "-show_format", str(path)],
                           capture_output=True, timeout=60)
        tags = (json.loads(r.stdout or b"{}").get("format") or {}).get("tags") or {}
    except Exception:  # noqa: BLE001
        return {}
    low = {str(k).lower(): str(v).strip() for k, v in tags.items()}
    return {k: low[k] for k in ("title", "artist", "genre", "album", "album_artist") if low.get(k)}


def _mel_fb(n_mels: int = 64, fmin: float = 30.0, fmax: float = 8000.0) -> tuple[np.ndarray, np.ndarray]:
    freqs = np.arange(N_FFT // 2 + 1) * SR / N_FFT
    mel = lambda f: 2595.0 * np.log10(1.0 + np.asarray(f) / 700.0)  # noqa: E731
    imel = lambda m: 700.0 * (10 ** (np.asarray(m) / 2595.0) - 1.0)  # noqa: E731
    pts = imel(np.linspace(mel(fmin), mel(fmax), n_mels + 2))
    fb = np.zeros((n_mels, len(freqs)), dtype=np.float32)
    for i in range(n_mels):
        lo, c, hi = pts[i], pts[i + 1], pts[i + 2]
        up = (freqs - lo) / max(c - lo, 1e-9)
        dn = (hi - freqs) / max(hi - c, 1e-9)
        fb[i] = np.maximum(0, np.minimum(up, dn))
    return fb, pts[1:-1]


def features(y: np.ndarray) -> dict:
    """Покадровые признаки: огибающая атак (spectral flux по мел-полосам), её низкочастотная версия
    (бочка), RMS, спектральный центроид, доля баса."""
    y = np.asarray(y, dtype=np.float32)
    if len(y) < N_FFT * 4:
        y = np.pad(y, (0, N_FFT * 4 - len(y)))
    pad = np.pad(y, (N_FFT // 2, N_FFT // 2))
    frames = np.lib.stride_tricks.sliding_window_view(pad, N_FFT)[::HOP]
    n = len(frames)
    win = np.hanning(N_FFT).astype(np.float32)
    fb, centers = _mel_fb()
    freqs = (np.arange(N_FFT // 2 + 1) * SR / N_FFT).astype(np.float32)
    low_bins = freqs < 150
    mel = np.empty((n, fb.shape[0]), dtype=np.float32)
    cen = np.empty(n, dtype=np.float32)
    bass = np.empty(n, dtype=np.float32)
    tot = np.empty(n, dtype=np.float32)
    for i in range(0, n, 2048):
        blk = frames[i:i + 2048] * win
        P = np.abs(np.fft.rfft(blk, axis=1)).astype(np.float32) ** 2
        mel[i:i + 2048] = P @ fb.T
        mag = np.sqrt(P)
        s = mag.sum(axis=1) + 1e-9
        cen[i:i + 2048] = (mag @ freqs) / s
        bass[i:i + 2048] = P[:, low_bins].sum(axis=1)
        tot[i:i + 2048] = P.sum(axis=1) + 1e-12
    cs = np.concatenate([[0.0], np.cumsum(pad.astype(np.float64) ** 2)])
    idx = np.arange(n) * HOP
    rms = np.sqrt(np.maximum(0, (cs[idx + N_FFT] - cs[idx]) / N_FFT)).astype(np.float32)

    S = 10 * np.log10(mel + 1e-10)
    S = np.maximum(S, S.max() - 80.0)
    d = np.maximum(0, np.diff(S, axis=0))
    oe = np.concatenate([[0.0], d.mean(axis=1)]).astype(np.float32)
    low = centers < 200
    oe_low = np.concatenate([[0.0], d[:, low].mean(axis=1)]).astype(np.float32)
    return {"oe": oe, "oe_low": oe_low, "rms": rms, "centroid": cen, "bass": bass, "total": tot}


def _smooth(x: np.ndarray, n: int) -> np.ndarray:
    if n <= 1:
        return x
    k = np.ones(n) / n
    return np.convolve(x, k, mode="same")


def _autocorr(x: np.ndarray, max_lag: int) -> np.ndarray:
    x = x - x.mean()
    n = len(x)
    F = np.fft.rfft(x, 2 * n)
    ac = np.fft.irfft(F * np.conj(F))[:max(max_lag + 1, 2)]
    return ac / (ac[0] + 1e-12)


def tempo(oe: np.ndarray, fps: float = FPS, lo: float = 60.0, hi: float = 200.0) -> dict:
    """Темп по автокорреляции огибающей атак. Оценка кандидата T = сумма автокорреляции на лагах
    k·(период), k=1..4 (это и уточняет темп до долей BPM, и подавляет случайные пики).
    Октавная неоднозначность: сравниваем T и 2T/T/2 и берём сильнейший с мягким априори около 120.
    Возвращает raw (60–200), bpm для показа (80–160), альтернативу и уверенность."""
    oe = np.asarray(oe, dtype=np.float64)
    if len(oe) < fps * 4 or oe.std() < 1e-9:
        return {"bpm_raw": 0.0, "bpm": 0.0, "bpm_alt": 0.0, "confidence": 0.0, "pulse": 0.0,
                "alt_ratio": 0.0, "octave_ambiguous": False}
    # высокочастотная часть огибающей: убираем медленный дрейф громкости
    x = oe - _smooth(oe, int(fps))
    x = np.maximum(x, 0)
    max_lag = int(4 * 60 * fps / lo) + 4
    ac = _autocorr(x, min(max_lag, len(x) - 1))
    lags = np.arange(len(ac))

    def acv(lag):
        return np.interp(lag, lags, ac, right=0.0)

    def score(b):
        L = 60.0 * fps / b
        return sum(w * acv(k * L) for k, w in ((1, 1.0), (2, 0.8), (3, 0.6), (4, 0.5)))

    grid = np.arange(lo, hi + 0.001, 0.25)
    sc = np.array([score(b) for b in grid])
    prior = np.exp(-0.5 * (np.log2(grid / 120.0) / 1.2) ** 2)
    weighted = sc * prior
    best = float(grid[int(np.argmax(weighted))])
    # уточнение до 0.02 BPM
    fine = np.arange(best - 0.6, best + 0.6, 0.02)
    best = float(fine[int(np.argmax([score(b) for b in fine]))])

    raw = best
    L = 60.0 * fps / raw
    # пульс: сила периодичности (0..1) на найденном периоде
    pulse = float(np.clip(acv(L), 0, 1))
    conf = float(np.clip(pulse / 0.6, 0, 1))
    # октавная неоднозначность: насколько силён пик автокорреляции на ПОЛОВИНЕ периода (двойной темп).
    # У щелчков на четвертях он ~0, у музыки с явными восьмыми — сравним с основным.
    half = float(max(acv(L / 2), 0) / (max(acv(L), 1e-9)))
    if raw * 2 <= hi and half >= 0.5:
        alt = raw * 2
    else:
        alt = raw / 2 if raw / 2 >= 40 else raw * 2
    ambiguous = bool(half >= 0.5 or not (80 <= raw <= 160))
    ratio = half
    disp = raw
    while disp < 80:
        disp *= 2
    while disp > 160:
        disp /= 2
    return {"bpm_raw": round(raw, 2), "bpm": round(disp, 1), "bpm_alt": round(alt, 1),
            "confidence": round(conf, 3), "pulse": round(pulse, 3), "alt_ratio": round(ratio, 3),
            "octave_ambiguous": ambiguous}


def track_beats(oe: np.ndarray, bpm: float, fps: float = FPS, tightness: float = 100.0) -> np.ndarray:
    """Динамическое программирование по Эллису (2007): максимизируем сумму силы атак на битах
    минус штраф за отклонение межбитового интервала от периода. Возвращает номера кадров."""
    oe = np.asarray(oe, dtype=np.float64)
    if bpm <= 0 or len(oe) < 8 or oe.std() < 1e-9:
        return np.array([], dtype=int)
    period = 60.0 * fps / bpm
    x = oe / (oe.std() + 1e-9)
    # локальная оценка: огибающая, сглаженная гауссом шириной ~период/32
    sig = max(period / 32.0, 0.5)
    t = np.arange(-int(4 * sig) - 1, int(4 * sig) + 2)
    g = np.exp(-0.5 * (t / sig) ** 2)
    local = np.convolve(x, g / g.sum(), mode="same")
    d = np.arange(max(1, int(round(period / 2))), int(round(period * 2)) + 1)
    txcost = -tightness * np.log(d / period) ** 2
    n = len(local)
    cum = np.zeros(n)
    back = -np.ones(n, dtype=int)
    for i in range(n):
        prev = i - d
        ok = prev >= 0
        if ok.any():
            cand = cum[prev[ok]] + txcost[ok]
            j = int(np.argmax(cand))
            if cand[j] > 0:
                cum[i] = local[i] + cand[j]
                back[i] = prev[ok][j]
                continue
        cum[i] = local[i]
    # последний бит: последний локальный максимум кумулятивной оценки, не слабее половины медианы
    pk = np.flatnonzero((cum[1:-1] > cum[:-2]) & (cum[1:-1] >= cum[2:])) + 1
    if len(pk) == 0:
        return np.array([], dtype=int)
    thr = 0.5 * np.median(cum[pk])
    last = int(pk[cum[pk] >= thr][-1])
    beats = [last]
    while back[beats[-1]] >= 0:
        beats.append(int(back[beats[-1]]))
    beats = np.array(beats[::-1], dtype=int)
    # срезаем слабые биты в тишине в начале и в конце
    strength = local[beats]
    thr = 0.5 * np.sqrt(np.mean(strength ** 2))
    good = np.flatnonzero(strength >= thr)
    if len(good):
        beats = beats[good[0]:good[-1] + 1]
    return beats


def _beat_strength(env: np.ndarray, beats: np.ndarray, w: int = 2) -> np.ndarray:
    if len(beats) == 0:
        return np.array([])
    n = len(env)
    return np.array([env[max(0, b - w):min(n, b + w + 1)].max() for b in beats])


def strong_beat_frames(oe: np.ndarray, oe_low: np.ndarray, beats: np.ndarray) -> np.ndarray:
    """«Сильные доли»: фаза такта из 4 битов, на которой сильнее всего атаки (особенно бочка)."""
    if len(beats) < 8:
        return beats[::4] if len(beats) else beats
    s_low = _beat_strength(oe_low, beats)
    s_all = _beat_strength(oe, beats)
    s_low = s_low / (s_low.mean() + 1e-9)
    s_all = s_all / (s_all.mean() + 1e-9)
    sc = [s_low[p::4].mean() + 0.5 * s_all[p::4].mean() for p in range(4)]
    return beats[int(np.argmax(sc))::4]


def _per_second(x: np.ndarray, fps: float, fn=np.mean) -> np.ndarray:
    k = int(round(fps))
    n = len(x) // k
    if n == 0:
        return np.array([float(fn(x))]) if len(x) else np.array([0.0])
    return fn(x[:n * k].reshape(n, k), axis=1)


def find_drop(rms: np.ndarray, oe: np.ndarray, strong: list[float], fps: float = FPS,
              win: int = 20) -> tuple[float, float]:
    """Самый энергичный участок 15–30 с: окно 20 с с наибольшей громкостью+плотностью атак, потом
    уточняем начало по самому резкому подъёму энергии рядом и прилипаем к сильной доле."""
    e_db = 20 * np.log10(_per_second(rms, fps, lambda a, axis: np.sqrt(np.mean(a ** 2, axis=axis))) + 1e-6)
    on = _per_second(oe, fps)
    dur = len(e_db)
    if dur < win + 4:
        return 0.0, float(dur)

    def z(a):
        return (a - a.mean()) / (a.std() + 1e-9)
    s = z(e_db) + 0.5 * z(on)
    cs = np.concatenate([[0.0], np.cumsum(s)])
    means = (cs[win:] - cs[:-win]) / win
    t0 = int(np.argmax(means))
    best_t, best_rise = t0, 0.0
    for t in range(max(3, t0 - 6), min(dur - 3, t0 + 6) + 1):
        rise = s[t:t + 3].mean() - s[t - 3:t].mean()
        if rise > best_rise:
            best_t, best_rise = t, rise
    drop = float(best_t if best_rise > 0.8 else t0)
    # конец участка: от drop+15 до drop+30, пока энергия держится
    level = s[int(drop):int(drop) + win].mean()
    end = min(dur, int(drop) + 30)
    for t in range(int(drop) + 15, min(dur, int(drop) + 30)):
        if s[t:t + 2].mean() < level - 1.0:
            end = t
            break
    if strong:
        near = [b for b in strong if drop - 1.5 <= b <= drop + 1.0]
        if near:
            drop = min(near, key=lambda b: abs(b - drop))
    return round(float(drop), 3), round(float(max(end, drop + 15)), 3)


def _peaks(y: np.ndarray, n: int = WAVE_POINTS) -> list[float]:
    if len(y) == 0:
        return [0.0] * n
    k = max(1, len(y) // n)
    m = len(y) // k
    a = np.abs(y[:m * k]).reshape(m, k).max(axis=1)
    if len(a) > n:
        a = a[:n]
    top = float(a.max()) or 1.0
    return [round(float(v) / top, 3) for v in a]


def analyze_signal(y: np.ndarray, loud: dict | None = None) -> dict:
    """Все звуковые признаки трека (без классификации)."""
    loud = loud or {}
    f = features(y)
    oe, rms = f["oe"], f["rms"]
    dur = len(y) / SR
    t = tempo(oe)
    bf = track_beats(oe, t["bpm_raw"])
    sb = strong_beat_frames(oe, f["oe_low"], bf)
    beats = [round(float(b) / FPS + ONSET_LAG, 3) for b in bf]
    strong = [round(float(b) / FPS + ONSET_LAG, 3) for b in sb]
    loud_fr = rms > (np.percentile(rms, 90) * 0.1 if len(rms) else 0)
    w = rms[loud_fr] if loud_fr.any() else rms
    brightness = float(np.sum(f["centroid"][loud_fr] * w) / (w.sum() + 1e-9)) if loud_fr.any() else 0.0
    bass_ratio = float(np.mean(f["bass"][loud_fr] / f["total"][loud_fr])) if loud_fr.any() else 0.0
    rms_db = float(20 * np.log10(np.sqrt(np.mean(rms ** 2)) + 1e-9))
    drop, drop_end = find_drop(rms, oe, strong)
    # плотность атак: пики огибающей выше локального уровня, в секунду
    xo = oe - _smooth(oe, int(FPS / 2))
    pk = np.flatnonzero((xo[1:-1] > xo[:-2]) & (xo[1:-1] >= xo[2:]) & (xo[1:-1] > 1.5 * (xo.std() + 1e-9))) + 1
    onset_rate = len(pk) / max(dur, 1e-6)
    # регулярность ритма: сила пульса + стабильность межбитовых интервалов
    if len(bf) > 8:
        ibi = np.diff(bf).astype(float)
        stab = float(np.clip(1.0 - ibi.std() / (ibi.mean() + 1e-9) * 4, 0, 1))
        sal = _beat_strength(oe, bf).mean() / (oe.mean() + 1e-9)       # атаки на битах vs в среднем
        salience = float(np.clip((sal - 1.0) / 2.0, 0, 1))
    else:
        stab, salience = 0.0, 0.0
    regularity = round(0.4 * min(t["pulse"] / 0.7, 1.0) + 0.3 * stab + 0.3 * salience, 3)
    regularity = float(np.clip(regularity, 0, 1))
    curve = _per_second(rms, FPS, lambda a, axis: np.sqrt(np.mean(a ** 2, axis=axis)))
    curve = curve / (curve.max() + 1e-9)
    lufs = loud.get("lufs", rms_db)
    # «сырая» энергия: громкость + плотность атак + яркость (+ темп слегка); нормируется по библиотеке
    energy_raw = (0.45 * (lufs + 30) / 20 + 0.30 * min(onset_rate / 4.0, 1.5)
                  + 0.15 * min(brightness / 3000.0, 1.5) + 0.10 * min(t["bpm_raw"] / 140.0, 1.5))
    return {
        "duration": round(dur, 2), "lufs": round(float(lufs), 1), "lra": loud.get("lra"),
        "rms_db": round(rms_db, 1), "brightness": round(brightness), "bass_ratio": round(bass_ratio, 3),
        "onset_rate": round(onset_rate, 2),
        "bpm": t["bpm"], "bpm_raw": t["bpm_raw"], "bpm_alt": t["bpm_alt"], "tempo_confidence": t["confidence"],
        "octave_ambiguous": t["octave_ambiguous"], "alt_ratio": t["alt_ratio"],
        "pulse": t["pulse"], "regularity": round(regularity, 3), "beat_stability": round(stab, 3),
        "energy_raw": round(float(energy_raw), 4),
        "beats": beats, "strong_beats": strong, "drop": drop, "drop_end": drop_end,
        "energy_curve": [round(float(v), 3) for v in curve],
    }


# --------------------------------------------------------------------------------------------
# классификация
# --------------------------------------------------------------------------------------------
def _norm_name(s: str) -> str:
    return re.sub(r"[^0-9a-zа-яё]+", "", s.lower())


def _words(*parts: str) -> str:
    return " ".join(p for p in parts if p).lower()


MACLEOD_TITLES = ("monkeys spinning monkeys", "sneaky snitch", "fluffing a duck", "investigations")


def classify_auto(t: dict) -> dict:
    """Автоматическая классификация: ключевые слова (имя файла, теги) + признаки звука.
    Звук решает темп/энергию/настроение, слова — жанровые ярлыки, которые по звуку не отличить
    надёжно (phonk vs funk, «tiktok version», Kevin MacLeod)."""
    kw = _words(t.get("filename", ""), t.get("title", ""), t.get("artist", ""), t.get("tag_genre", ""),
                t.get("album", ""))
    e = t.get("energy", 0.5)
    reg = t.get("regularity", 0.5)
    bpm = t.get("bpm", 0) or 0
    bright = t.get("brightness", 0) or 0
    bass = t.get("bass_ratio", 0) or 0
    slowed = bool(re.search(r"slowed|reverb", kw))
    macleod = "kevin macleod" in kw or "macleod" in kw or any(m in kw for m in MACLEOD_TITLES)
    goofy = macleod or "background music" in kw
    sad = bool(re.search(r"\bsad\b|sad edit|lonely|lost soul|temporary|sleepless", kw))
    tiktok = "tiktok" in kw
    if macleod:
        genre = "comedy background (Kevin MacLeod)"
    elif goofy:
        genre = "comedy/game background"
    elif re.search(r"\bfunk\b|brazil|\bbrega\b|\bmtg\b", kw):
        genre = "brazilian phonk / funk"
    elif "phonk" in kw:
        genre = "phonk"
    elif re.search(r"type beat|\bbeat\b", kw):
        genre = "instrumental hip-hop"
    elif slowed:
        genre = "slowed + reverb"
    elif e >= 0.6 and bass >= 0.25 and 120 <= bpm <= 170 and reg >= 0.5:
        genre = "phonk"              # по звуку: мощный бас, быстрый ровный ритм
    elif e >= 0.6 and bright >= 2600 and bass < 0.2:
        genre = "rock"               # громко, ярко, мало суббаса — гитары
    elif e < 0.4:
        genre = "lofi/indie"
    elif "instrumental" in kw:
        genre = "pop instrumental"
    else:
        genre = "pop instrumental"

    if goofy:
        mood = "дурашливый/goofy"
    elif sad or (slowed and e < 0.55):
        mood = "грустный"
    elif genre in ("phonk", "brazilian phonk / funk") and e >= 0.5:
        mood = "агрессивный"
    elif e >= 0.7 and (t.get("lra") or 0) >= 6:
        mood = "эпичный"
    elif e >= 0.6:
        mood = "бодрый"
    elif e < 0.35:
        mood = "спокойный" if not slowed else "грустный"
    else:
        mood = "спокойный"

    cats: list[str] = []
    vibe = None
    if genre in ("phonk", "brazilian phonk / funk", "rock") or mood in ("агрессивный", "эпичный"):
        cats += ["film", "series", "game"]
    if mood == "дурашливый/goofy":
        cats += ["stream"]
        vibe = "goofy"
    if mood in ("грустный", "спокойный"):
        cats += ["film", "series", "stream"]
        vibe = "sad_chill"
    universal = (0.35 <= e <= 0.75 and reg >= 0.45 and not goofy and genre not in ("phonk",))
    if universal:
        cats += ["universal"]
    cats = [c for c in CATEGORIES if c in set(cats)] or ["universal"]

    if tiktok or goofy or (slowed and genre not in ("phonk", "brazilian phonk / funk")):
        plats = ["tiktok"]
    else:
        plats = ["shorts", "tiktok"]
    return {"genre": genre, "mood": mood, "categories": cats, "platforms": plats,
            "universal": bool(universal or "universal" in cats), "stream_vibe": vibe}


# Ручная разметка для треков из папки «FOR SHORTS» (моё суждение после прослушивания-эквивалента:
# признаки звука + знание этих треков). Ключ — нормализованное имя файла. Только поля, где суждение
# расходится с авто или уточняет его; остальное остаётся автоматическим.
_F, _S, _G, _ST, _U = "film", "series", "game", "stream", "universal"
_BOTH, _TT = ["shorts", "tiktok"], ["tiktok"]
_PH_CATS = [_F, _S, _G]
_SAD_CATS = [_F, _S, _ST]


def _j(genre, mood, cats, plats, universal=False, vibe=None):
    cats = list(cats) + ([_U] if universal else [])
    return {"genre": genre, "mood": mood, "categories": [c for c in CATEGORIES if c in cats],
            "platforms": plats, "universal": universal, "stream_vibe": vibe}


_JUDGEMENT_BY_STEM = {
    "Bedroom - In My Head (Official Audio)": _j("lofi/indie", "грустный", _SAD_CATS, _BOTH, vibe="sad_chill"),
    "Billie Eilish - Hotline Bling (InstrumentalTikTok Version Looped) Lyrics":
        _j("lofi/indie", "грустный", _SAD_CATS, _TT, vibe="sad_chill"),
    "Bring Me The Horizon - Can You Feel My Heart": _j("rock", "эпичный", _PH_CATS, _BOTH),
    "CLIMA DO PRIMAVERA": _j("brazilian phonk / funk", "агрессивный", _PH_CATS, _BOTH),
    "Champagne Coast - Instrumental": _j("lofi/indie", "спокойный", _SAD_CATS, _BOTH, True, "sad_chill"),
    "DJ Asul - MATADORA (Lyrics)": _j("brazilian phonk / funk", "агрессивный", _PH_CATS, _BOTH),
    "DVRST - Close Eyes": _j("phonk", "агрессивный", _PH_CATS, _BOTH),
    "FUNK ABNORMAL (Slowed) - DJ V12": _j("brazilian phonk / funk", "агрессивный", _PH_CATS, _BOTH),
    "Fluffing a Duck - Background Music (HD)":
        _j("comedy background (Kevin MacLeod)", "дурашливый/goofy", [_ST], _TT, vibe="goofy"),
    "IMPXSTR - GALAXY!": _j("phonk", "агрессивный", _PH_CATS, _BOTH),
    "Investigations (Kevin MacLeod) - Gaming Background Music (HD)":
        _j("comedy background (Kevin MacLeod)", "дурашливый/goofy", [_ST, _G], _TT, vibe="goofy"),
    "Monkeys Spinning Monkeys (Kevin MacLeod) - Background Music (HD)":
        _j("comedy background (Kevin MacLeod)", "дурашливый/goofy", [_ST], _TT, vibe="goofy"),
    "NBSPLV - The lost soul down X Lost soul  [ Chainsaw Man Girls ]  ART꞉ Inoitoh":
        _j("phonk", "грустный", [_F, _S, _G, _ST], _BOTH, vibe="sad_chill"),
    "Nightcrawler (Instrumental)": _j("instrumental hip-hop", "эпичный", _PH_CATS, _BOTH),
    "PASSO BEM SOLTO (Slowed)": _j("brazilian phonk / funk", "агрессивный", _PH_CATS, _BOTH),
    "Ravens Rock - Sweet Dreams [Official Audio 2022 - 2025]": _j("rock", "эпичный", _PH_CATS, _BOTH),
    "Sneaky Adventure - Background Music (HD)":
        _j("comedy/game background", "дурашливый/goofy", [_ST], _TT, vibe="goofy"),
    "Sneaky Snitch (Kevin MacLeod) - Background Music (HD)":
        _j("comedy background (Kevin MacLeod)", "дурашливый/goofy", [_ST], _TT, vibe="goofy"),
    "TIKI TIKI (Slowed)": _j("brazilian phonk / funk", "агрессивный", _PH_CATS, _BOTH),
    "The Perfect Girl (Instrumental)": _j("darkwave / synth", "спокойный", _SAD_CATS, _BOTH, True, "sad_chill"),
    "Wii Music - Gaming Background Music (HD)":
        _j("comedy/game background", "дурашливый/goofy", [_ST, _G], _TT, vibe="goofy"),
    "[FREE] OLD SCHOOL KANYE WEST TYPE BEAT - HAPPINESS":
        _j("instrumental hip-hop", "бодрый", [_ST], _BOTH, True, "sad_chill"),
    "i was only temporary (Slowed + Reverb)": _j("slowed + reverb", "грустный", _SAD_CATS, _TT, vibe="sad_chill"),
    "mrs magic - strawberry guy (instrumental slowed)":
        _j("slowed + reverb", "спокойный", _SAD_CATS, _TT, vibe="sad_chill"),
    "tyler see you again slowed": _j("slowed + reverb", "спокойный", _SAD_CATS, _TT, vibe="sad_chill"),
    "you lost - Scheming (Instrumental Slowed) (song for sad edit)":
        _j("slowed + reverb", "грустный", _SAD_CATS, _BOTH, vibe="sad_chill"),
    "☆ like him- tyler,the creator,lola young [tiktok version]":
        _j("hip-hop / soul", "грустный", _SAD_CATS, _TT, vibe="sad_chill"),
    # «alvedon - retire (final)» и «ødyzon - sleepless» — суждения нет, классификация автоматическая.
}
JUDGEMENT: dict[str, dict] = {_norm_name(k): v for k, v in _JUDGEMENT_BY_STEM.items()}


def _judgement_for(filename: str) -> dict:
    key = _norm_name(Path(filename).stem)
    return dict(JUDGEMENT.get(key, {}))


def _apply_class(t: dict) -> None:
    """Пересчитать авто-классификацию и применить её к полям, которые не правил человек/суждение."""
    auto = classify_auto(t)
    t["auto_class"] = auto
    src = t.setdefault("field_src", {})
    judg = t.get("judgement") or {}
    for f in CLASS_FIELDS:
        s = src.get(f, "auto")
        if s == "user" and f in t:
            continue
        if f in judg:
            t[f] = judg[f]
            src[f] = "judgement"
        else:
            t[f] = auto[f]
            src[f] = "auto"
    if t.get("universal") and "universal" not in t.get("categories", []):
        t["categories"] = [c for c in CATEGORIES if c in set(t["categories"]) | {"universal"}]
    t["auto"] = all(src.get(f) == "auto" for f in CLASS_FIELDS)


def _renormalize(tracks: list[dict]) -> None:
    """Энергия и яркость 0..1 — перцентиль внутри библиотеки (честно «относительно ваших треков»)."""
    def rank(key, out):
        vals = [t.get(key) for t in tracks if isinstance(t.get(key), (int, float))]
        if not vals:
            return
        arr = np.array(sorted(vals), dtype=float)
        for t in tracks:
            v = t.get(key)
            if not isinstance(v, (int, float)):
                continue
            if len(arr) == 1:
                t[out] = 0.5
            else:
                lo = np.searchsorted(arr, v, "left")
                hi = np.searchsorted(arr, v, "right")
                t[out] = round(float((lo + hi - 1) / 2 / (len(arr) - 1)), 3)
    rank("energy_raw", "energy")
    rank("brightness", "brightness_n")
    for t in tracks:
        _apply_class(t)


# --------------------------------------------------------------------------------------------
# импорт
# --------------------------------------------------------------------------------------------
def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _title_from_name(stem: str) -> tuple[str, str]:
    s = re.sub(r"\s+", " ", stem).strip()
    if " - " in s:
        a, b = s.split(" - ", 1)
        return b.strip(), a.strip()
    return s, ""


def _analyze_file(src: Path, dst: Path, h: str) -> dict:
    y, loud = _decode(dst)
    feat = analyze_signal(y, loud)
    tags = _probe_tags(src)
    title_fn, artist_fn = _title_from_name(src.stem)
    t = {
        "id": h[:12], "hash": h, "filename": src.name, "path": str(dst), "ext": dst.suffix.lower(),
        "size": dst.stat().st_size, "added": time.time(), "source_dir": str(src.parent),
        "title": tags.get("title") or title_fn, "artist": tags.get("artist") or artist_fn,
        "album": tags.get("album", ""), "tag_genre": tags.get("genre", ""),
        "keywords": sorted(set(re.findall(r"[a-zа-яё]{3,}", _words(src.stem, tags.get("genre", ""))))),
        "analysis_version": ANALYSIS_VERSION, **feat,
    }
    judg = _judgement_for(src.name)
    if judg:
        t["judgement"] = judg
    wd = _waves_dir()
    wd.mkdir(parents=True, exist_ok=True)
    (wd / f"{t['id']}.json").write_text(json.dumps(_peaks(y)), encoding="utf-8")
    return t


@_safe("error")
def import_folder(path: str) -> dict:
    """Скопировать аудио из папки в библиотеку (дубликаты по содержимому пропускаются) и проанализировать."""
    folder = Path(str(path)).expanduser()
    if not folder.exists():
        return {"error": f"Папка не найдена: {folder}"}
    files = [folder] if folder.is_file() else sorted(
        p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXT and not p.name.startswith("."))
    files = [p for p in files if p.suffix.lower() in AUDIO_EXT]
    if not files:
        return {"error": "В папке нет аудиофайлов (mp3, m4a, wav, ogg, flac)"}
    with _import_lock:
        fd = _files_dir()
        fd.mkdir(parents=True, exist_ok=True)
        with _lock:
            known = {t.get("hash") for t in _load()}
        added, skipped, errors = [], 0, []
        for i, src in enumerate(files):
            _emit(f"Музыка: {src.name}", i / len(files))
            try:
                h = _sha1(src)
                if h in known:
                    skipped += 1
                    continue
                dst = fd / f"{h[:12]}{src.suffix.lower()}"
                if not dst.exists():
                    tmp = dst.with_name(dst.name + ".part")
                    shutil.copyfile(src, tmp)          # копия, не ссылка: библиотека живёт без исходной папки
                    os.replace(tmp, dst)
                t = _analyze_file(src, dst, h)
                known.add(h)
                added.append(t)
            except Exception as e:  # noqa: BLE001
                log.exception("music import %s", src)
                errors.append({"file": src.name, "error": str(e)[:200]})
        with _lock:
            tracks = _load()
            have = {t.get("hash") for t in tracks}
            tracks += [t for t in added if t["hash"] not in have]
            _renormalize(tracks)
            _save(tracks)
            by_id = {t["id"]: t for t in tracks}
        _emit(f"Музыка: добавлено {len(added)}, пропущено {skipped}", 1.0)
        out = {"added": len(added), "skipped": skipped,
               "tracks": [_public(by_id[t["id"]], light=True) for t in added if t["id"] in by_id]}
        if errors:
            out["errors"] = errors
        return out


_default_tried = False


@_safe("error")
def ensure_default_library() -> dict:
    """Если библиотека пуста и на этой машине есть папка «FOR SHORTS» — импортировать её. Иначе ничего."""
    global _default_tried
    with _lock:
        empty = not _load()
    if not empty or _default_tried or not DEFAULT_FOLDER.is_dir():
        return {"added": 0, "skipped": 0, "tracks": []}
    _default_tried = True
    return import_folder(str(DEFAULT_FOLDER))


@_safe("error")
def reanalyze(track_id: str | None = None) -> dict:
    """Пересчитать звуковые признаки (после обновления анализатора). Правки пользователя сохраняются."""
    with _lock:
        tracks = _load()
    n = 0
    for t in tracks:
        if track_id and t.get("id") != track_id:
            continue
        p = Path(t.get("path", ""))
        if not p.exists():
            continue
        y, loud = _decode(p)
        t.update(analyze_signal(y, loud))
        t["analysis_version"] = ANALYSIS_VERSION
        jd = _judgement_for(t.get("filename", ""))
        if jd:
            t["judgement"] = jd
        else:
            t.pop("judgement", None)
        _waves_dir().mkdir(parents=True, exist_ok=True)
        (_waves_dir() / f"{t['id']}.json").write_text(json.dumps(_peaks(y)), encoding="utf-8")
        n += 1
    with _lock:
        cur = {t["id"]: t for t in _load()}
        for t in tracks:
            if t["id"] in cur:
                # пользовательские правки, сделанные за время анализа, не теряем
                for f in CLASS_FIELDS:
                    if cur[t["id"]].get("field_src", {}).get(f) == "user":
                        t[f] = cur[t["id"]][f]
                        t.setdefault("field_src", {})[f] = "user"
        tracks = [t for t in tracks if t["id"] in cur]
        _renormalize(tracks)
        _save(tracks)
    return {"reanalyzed": n}


# --------------------------------------------------------------------------------------------
# чтение / поиск / правки
# --------------------------------------------------------------------------------------------
HEAVY = ("beats", "strong_beats", "energy_curve")


def _public(t: dict, light: bool = False) -> dict:
    d = {k: v for k, v in t.items() if not (light and k in HEAVY)}
    if light:
        d["beats_count"] = len(t.get("beats") or [])
        d["strong_beats_count"] = len(t.get("strong_beats") or [])
    try:
        from . import server
        d["url"] = server.media_url(t.get("path"))
    except Exception:  # noqa: BLE001
        d["url"] = ""
    return d


def _search_text(t: dict) -> str:
    return _words(t.get("title", ""), t.get("artist", ""), t.get("genre", ""), t.get("mood", ""),
                  t.get("filename", ""), t.get("tag_genre", ""), " ".join(t.get("categories") or []))


def _truthy(v) -> bool:
    return v in (True, 1, "1", "true", "True", "yes", "да")


@_safe("error")
def catalog(f: dict | None = None) -> dict:
    """Список треков с фильтрами: q, category, platform, genre, mood, universal, stream_vibe.
    В списке нет тяжёлых массивов битов (их отдаёт get/beats) — только количество."""
    f = f or {}
    with _lock:
        tracks = _load()
    q = str(f.get("q") or "").strip().lower()
    cat = f.get("category")
    plat = f.get("platform")
    genre = f.get("genre")
    mood = f.get("mood")
    vibe = f.get("stream_vibe")
    out = []
    for t in tracks:
        if q and not all(w in _search_text(t) for w in q.split()):
            continue
        if cat and not (cat in (t.get("categories") or []) or (cat != "universal" and t.get("universal")
                                                               and f.get("strict") is not True)):
            continue
        if plat and plat not in (t.get("platforms") or []):
            continue
        if genre and t.get("genre") != genre:
            continue
        if mood and t.get("mood") != mood:
            continue
        if vibe and t.get("stream_vibe") != vibe:
            continue
        if "universal" in f and f.get("universal") not in (None, "") and bool(t.get("universal")) != _truthy(f["universal"]):
            continue
        out.append(_public(t, light=True))
    sort = f.get("sort") or "title"
    if sort == "bpm":
        out.sort(key=lambda t: t.get("bpm") or 0)
    elif sort == "energy":
        out.sort(key=lambda t: -(t.get("energy") or 0))
    elif sort == "added":
        out.sort(key=lambda t: -(t.get("added") or 0))
    else:
        out.sort(key=lambda t: (t.get("title") or "").lower())
    return {"items": out, "total": len(out)}


@_safe(None)
def get(track_id: str) -> dict | None:
    with _lock:
        for t in _load():
            if t.get("id") == track_id:
                return _public(t)
    return None


@_safe("error")
def update(track_id: str, patch: dict) -> dict:
    """Правка классификации пользователем; поля помечаются как ручные ("user")."""
    patch = patch or {}
    with _lock:
        tracks = _load()
        t = next((x for x in tracks if x.get("id") == track_id), None)
        if t is None:
            return {"error": "Трек не найден"}
        src = t.setdefault("field_src", {})
        for k, v in patch.items():
            if k == "genre" and isinstance(v, str) and v.strip():
                t["genre"] = v.strip()
            elif k == "mood" and isinstance(v, str) and v.strip():
                t["mood"] = v.strip()
            elif k == "categories" and isinstance(v, (list, tuple)):
                t["categories"] = [c for c in CATEGORIES if c in set(v)]
            elif k == "platforms" and isinstance(v, (list, tuple)):
                t["platforms"] = [p for p in PLATFORMS if p in set(v)]
            elif k == "universal":
                t["universal"] = _truthy(v)
                cats = set(t.get("categories") or [])
                cats = cats | {"universal"} if t["universal"] else cats - {"universal"}
                t["categories"] = [c for c in CATEGORIES if c in cats]
                src["categories"] = "user"
            elif k == "stream_vibe":
                t["stream_vibe"] = v if v in VIBES else None
            elif k in ("title", "artist"):
                t[k] = str(v)[:200]
                continue
            elif k == "reset":
                for fld in (v if isinstance(v, (list, tuple)) else CLASS_FIELDS):
                    src.pop(fld, None)
                _apply_class(t)
                continue
            else:
                continue
            src[k] = "user"
        t["auto"] = all(src.get(f) == "auto" for f in CLASS_FIELDS)
        _save(tracks)
        return _public(t)


@_safe("error")
def remove(track_id: str) -> dict:
    with _lock:
        tracks = _load()
        t = next((x for x in tracks if x.get("id") == track_id), None)
        if t is None:
            return {"error": "Трек не найден"}
        tracks = [x for x in tracks if x.get("id") != track_id]
        _renormalize(tracks)
        _save(tracks)
    for p in (Path(t.get("path", "")), _waves_dir() / f"{track_id}.json"):
        try:
            if p.is_file() and _root() in p.resolve().parents:
                p.unlink()
        except OSError:
            pass
    return {"ok": True, "id": track_id}


def _rel(times: list[float], start: float, length: float) -> list[float]:
    start = float(start or 0)
    end = start + float(length) if length and length > 0 else float("inf")
    return [round(b - start, 3) for b in times if start <= b < end]


@_safe(list)
def beats(track_id: str, start: float = 0.0, length: float = 0.0) -> list[float]:
    """Биты внутри [start, start+length), время относительно start (length<=0 — до конца)."""
    t = get(track_id)
    return _rel(t.get("beats") or [], start, length) if t else []


@_safe(list)
def strong_beats(track_id: str, start: float = 0.0, length: float = 0.0) -> list[float]:
    t = get(track_id)
    return _rel(t.get("strong_beats") or [], start, length) if t else []


@_safe(list)
def waveform(track_id: str, n: int = 400) -> list[float]:
    """Пики волны 0..1 (n точек). Кэш в music/waves/<id>.json, при отсутствии — пересчёт из файла."""
    n = int(max(10, min(int(n or 400), WAVE_POINTS)))
    wf = _waves_dir() / f"{track_id}.json"
    peaks = None
    try:
        peaks = json.loads(wf.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        t = get(track_id)
        if not t or not Path(t.get("path", "")).exists():
            return []
        y, _ = _decode(Path(t["path"]))
        peaks = _peaks(y)
        wf.parent.mkdir(parents=True, exist_ok=True)
        wf.write_text(json.dumps(peaks), encoding="utf-8")
    a = np.asarray(peaks, dtype=float)
    if len(a) == 0:
        return []
    edges = np.linspace(0, len(a), n + 1).astype(int)
    out = [float(a[edges[i]:max(edges[i + 1], edges[i] + 1)].max()) for i in range(n)]
    top = max(out) or 1.0
    return [round(v / top, 3) for v in out]


# --------------------------------------------------------------------------------------------
# предпочтения и автоподбор
# --------------------------------------------------------------------------------------------
def _prefs() -> dict:
    try:
        from .store import get as store
        p = store().get("music_prefs", {})
        return p if isinstance(p, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


@_safe(dict)
def preference_weights() -> dict:
    """Множители выбора по истории: трек оставили (kept) или заменили (replaced).
    Сглаженная по Лапласу доля «оставили» (k+1)/(k+r+2), умноженная на 2: без истории = 1.0,
    всегда оставляют -> до 2.0, всегда меняют -> к 0. Ограничено 0.2..2.0. Просто статистика."""
    out = {}
    for tid, c in _prefs().items():
        try:
            k = max(0, int(c.get("kept", 0)))
            r = max(0, int(c.get("replaced", 0)))
        except (AttributeError, TypeError, ValueError):
            continue
        out[tid] = round(float(np.clip(2.0 * (k + 1) / (k + r + 2), 0.2, 2.0)), 3)
    return out


@_safe("error")
def record_choice(track_id: str, kept: bool) -> dict:
    from .store import get as store
    with _lock:
        p = _prefs()
        c = p.get(track_id) if isinstance(p.get(track_id), dict) else {"kept": 0, "replaced": 0}
        c["kept" if kept else "replaced"] = int(c.get("kept" if kept else "replaced", 0)) + 1
        p[track_id] = c
        store().put("music_prefs", p)
    return {"ok": True, "id": track_id, **c}


PHONKISH = ("phonk", "brazilian phonk / funk")


def _score(t: dict, category: str, platform: str | None, preset: str | None) -> float:
    cats = set(t.get("categories") or [])
    e = float(t.get("energy", 0.5) or 0)
    reg = float(t.get("regularity", 0.5) or 0)
    genre = t.get("genre", "")
    if category in cats:
        s = 1.0
    elif t.get("universal") or "universal" in cats:
        s = 0.6
    else:
        s = 0.05
    if category == "stream":
        vibe = t.get("stream_vibe")
        s *= 1.0 if vibe in VIBES else 0.4
    elif category in ("film", "series", "game") and genre in PHONKISH:
        s *= 1.6                                  # фильмы/сериалы/игры — в первую очередь фонк
    if platform:
        s *= 1.0 if platform in (t.get("platforms") or []) else 0.3
    if preset == "epic":
        s *= (0.5 + e) * (0.6 + reg) * (1.5 if genre in PHONKISH or t.get("mood") in ("эпичный", "агрессивный") else 1.0)
    elif preset == "music_cut":
        s *= (0.4 + reg * 1.2) * (1.0 - abs(e - 0.7))
    elif preset == "static":
        s *= (1.4 - e) * (1.3 if t.get("universal") else 1.0) * (1.2 if t.get("mood") in ("спокойный", "грустный") else 1.0)
    return max(s, 0.0)


@_safe(None)
def pick(category: str, platform: str | None = None, preset: str | None = None, exclude=(),
         seed: int | None = None) -> dict | None:
    """Автовыбор трека: взвешенный случайный по оценке соответствия (категория, площадка, пресет,
    вайб стрима) и по истории предпочтений. С seed — детерминированно."""
    with _lock:
        tracks = _load()
    ex = set(exclude or ())
    pool = [t for t in tracks if t.get("id") not in ex and Path(t.get("path", "")).exists()]
    if not pool:
        return None
    pw = preference_weights() or {}
    scored = [(t, _score(t, category or "universal", platform, preset) * pw.get(t["id"], 1.0)) for t in pool]
    scored.sort(key=lambda x: x[0]["id"])                    # стабильный порядок для seed
    good = [(t, s) for t, s in scored if s >= 0.2]
    if platform:
        # площадка — жёсткий фильтр, если есть подходящие; иначе мягкий (лучше трек, чем ничего)
        on_plat = [(t, s) for t, s in good if platform in (t.get("platforms") or [])]
        good = on_plat or good
    if good:
        scored = good
    total = sum(s for _, s in scored)
    rng = random.Random(seed)
    if total <= 0:
        t = rng.choice([t for t, _ in scored])
        s = 0.0
    else:
        t, s = rng.choices(scored, weights=[s for _, s in scored], k=1)[0]
    d = _public(t)
    d["pick_score"] = round(s, 3)
    return d
