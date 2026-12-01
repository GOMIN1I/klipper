"""Звуковые сигналы по времени: громкость, крик, визг, смех, удары, выстрелы, паузы речи.
Считаем потоково по WAV 16 кГц (3-часовой стрим не грузится в память целиком). Шаг сетки — 0,5 с."""
from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np

from .. import paths
from . import media

HOP = 160          # 10 мс при 16 кГц
NFFT = 512
BIN = 0.5          # секунд в ячейке сетки сигналов
SIGNALS = ("loud", "shout", "scream", "laugh", "impact", "gun")


def _robust_z(x: np.ndarray) -> np.ndarray:
    if not len(x):
        return x
    med = np.median(x)
    mad = np.median(np.abs(x - med)) * 1.4826 + 1e-6
    return (x - med) / mad


def _frames(path: Path, chunk_sec: float = 60.0):
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        n = int(chunk_sec * sr)
        tail = np.zeros(0, np.float32)
        while True:
            raw = w.readframes(n)
            if not raw:
                break
            x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
            x = np.concatenate([tail, x])
            k = (len(x) - NFFT) // HOP + 1
            if k <= 0:
                tail = x
                continue
            yield x[: (k - 1) * HOP + NFFT], k, sr
            tail = x[k * HOP:]


def analyze(wav: Path, ctx=None, frac=(0.0, 1.0)) -> dict:
    """-> {"t": сетка секунд, "<сигнал>": 0..∞ (z-оценка, 0 = обычный фон), "env": огибающая 10 мс}"""
    key = media.file_hash(wav, "audio-v2")
    cache = paths.CACHE / f"sig_{key}.npz"
    if cache.exists():
        d = np.load(cache)
        return {k: d[k] for k in d.files}
    total = media.duration(wav) or 1.0
    win = np.hanning(NFFT).astype(np.float32)
    freqs = np.fft.rfftfreq(NFFT, 1 / 16000)
    low = freqs < 300
    mid = (freqs >= 300) & (freqs < 3000)
    high = freqs >= 3000
    rms_l, low_l, mid_l, high_l, flux_l = [], [], [], [], []
    prev = None
    done = 0.0
    for x, k, sr in _frames(wav):
        idx = np.arange(NFFT)[None, :] + HOP * np.arange(k)[:, None]
        fr = x[idx] * win
        mag = np.abs(np.fft.rfft(fr, axis=1)).astype(np.float32)
        pw = mag ** 2
        rms_l.append(np.sqrt((x[idx] ** 2).mean(axis=1)))
        tot = pw.sum(axis=1) + 1e-9
        low_l.append(pw[:, low].sum(axis=1) / tot)
        mid_l.append(pw[:, mid].sum(axis=1) / tot)
        high_l.append(pw[:, high].sum(axis=1) / tot)
        lm = np.log1p(mag * 10)
        if prev is None:
            prev = lm[:1]
        d = np.diff(np.vstack([prev, lm]), axis=0)
        flux_l.append(np.maximum(d, 0).sum(axis=1))
        prev = lm[-1:]
        done += k * HOP / 16000
        if ctx:
            ctx.progress("Слушаю звук", frac[0] + (frac[1] - frac[0]) * min(1.0, done / total))
    if not rms_l:
        return {"t": np.zeros(0), **{s: np.zeros(0) for s in SIGNALS}, "env": np.zeros(0), "speech": np.zeros(0)}
    rms = np.concatenate(rms_l)
    lowr, midr, highr, flux = (np.concatenate(a) for a in (low_l, mid_l, high_l, flux_l))
    db = 20 * np.log10(rms + 1e-5)

    per = int(BIN / (HOP / 16000))      # кадров в ячейке
    nb = len(rms) // per
    if nb == 0:
        nb, per = 1, len(rms)

    def agg(a, fn):
        return fn(a[: nb * per].reshape(nb, per), axis=1)

    b_db = agg(db, np.mean)
    b_dbmax = agg(db, np.max)
    b_flux = agg(flux, np.max)
    b_low = agg(lowr, np.mean)
    b_mid = agg(midr, np.mean)
    b_high = agg(highr, np.mean)

    z_db = _robust_z(b_db)
    z_dbmax = _robust_z(b_dbmax)
    z_flux = _robust_z(b_flux)
    z_high = _robust_z(b_high)
    z_low = _robust_z(b_low)
    z_mid = _robust_z(b_mid)

    loud = np.clip(z_db, 0, None)
    shout = np.clip(np.minimum(z_dbmax, 6) - 1.0, 0, None) * (z_mid > -0.5)
    scream = np.clip(z_dbmax - 1.5, 0, None) * np.clip(z_high, 0, None) ** 0.5
    impact = np.clip(z_flux - 2.0, 0, None) * (1 + np.clip(z_low, 0, 2) / 2)

    # выстрелы: несколько резких всплесков за ~1,5 с с упором в высокие
    fz = _robust_z(flux)
    onset = (fz > 4).astype(np.float32)
    onset[1:] *= (onset[:-1] == 0)                       # только фронты
    per_bin = agg(onset, np.sum)
    gun = np.convolve(per_bin, np.ones(3), "same")
    gun = np.clip(gun - 2, 0, None) * (1 + np.clip(z_high, 0, 2) / 2)

    # смех: огибающая пульсирует 3–7 раз в секунду при голосе громче фона
    env = rms.astype(np.float32)
    w = 150                                             # 1,5 с
    laugh = np.zeros(nb, np.float32)
    if len(env) > w:
        e = env - np.convolve(env, np.ones(25) / 25, "same")
        f = np.fft.rfftfreq(w, HOP / 16000)
        band = (f >= 3) & (f <= 7)
        allb = (f >= 0.7) & (f <= 15)
        han = np.hanning(w)
        for i in range(nb):
            c = i * per + per // 2
            a = max(0, c - w // 2)
            seg = e[a:a + w]
            if len(seg) < w:
                continue
            sp = np.abs(np.fft.rfft(seg * han)) ** 2
            ratio = sp[band].sum() / (sp[allb].sum() + 1e-9)
            laugh[i] = ratio
        laugh = np.clip(_robust_z(laugh) - 1.0, 0, None) * (z_db > 0) * (z_mid > -1)

    speech = (z_db > -0.8).astype(np.float32)           # грубо: есть звук/речь
    t = (np.arange(nb) + 0.5) * BIN
    out = {"t": t, "loud": loud, "shout": shout, "scream": scream, "laugh": laugh, "impact": impact, "gun": gun,
           "speech": speech, "db": b_db, "env": env[::5]}   # env с шагом 50 мс (для волны в редакторе)
    np.savez_compressed(cache, **out)
    return out


def silences(sig: dict, min_len: float = 0.35) -> list[tuple[float, float]]:
    """Паузы (тихие места) — сюда удобно ставить границы клипа."""
    if not len(sig.get("db", [])):
        return []
    db = sig["db"]
    thr = np.percentile(db, 25)
    quiet = db <= thr
    out = []
    i = 0
    n = len(quiet)
    while i < n:
        if quiet[i]:
            j = i
            while j < n and quiet[j]:
                j += 1
            if (j - i) * BIN >= min_len:
                out.append((i * BIN, j * BIN))
            i = j
        else:
            i += 1
    return out


def waveform(env: np.ndarray, a: float, b: float, n: int = 400) -> list[float]:
    """Огибающая куска [a, b] для волны в редакторе (0..1)."""
    step = 0.05
    i0, i1 = int(a / step), int(b / step)
    seg = env[i0:i1]
    if not len(seg):
        return []
    idx = np.linspace(0, len(seg) - 1, n).astype(int)
    v = seg[idx]
    return (v / (v.max() + 1e-9)).round(3).tolist()


def dump(sig: dict) -> str:
    return json.dumps({k: (v.tolist() if hasattr(v, "tolist") else v) for k, v in sig.items() if k != "env"})
