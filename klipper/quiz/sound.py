"""Звуки квизов: синтезируются программой (без файлов и авторских прав).

tick  — щелчок таймера (тик-так), ding — верный ответ (двухнотный колокольчик), whoosh — смена вопроса,
pop — появление вариантов, finale — короткая фанфара в конце. Всё моно 44.1 кГц, float32 в [-1, 1]."""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 44100


def _t(dur: float) -> np.ndarray:
    return np.arange(int(SR * dur)) / SR


def _env(n: int, attack: float, decay: float) -> np.ndarray:
    t = np.arange(n) / SR
    a = np.clip(t / max(attack, 1e-4), 0, 1)
    return a * np.exp(-t / max(decay, 1e-4))


def tick(high: bool = True) -> np.ndarray:
    """Деревянный щелчок часов: короткий шум + резонанс."""
    t = _t(0.06)
    f = 2300 if high else 1700
    tone = np.sin(2 * np.pi * f * t) * 0.6 + np.sin(2 * np.pi * f * 2.7 * t) * 0.25
    noise = np.random.default_rng(3 if high else 4).standard_normal(len(t)) * 0.35
    return ((tone + noise) * _env(len(t), 0.0008, 0.012) * 0.55).astype(np.float32)


def _bell(f: float, dur: float, decay: float) -> np.ndarray:
    t = _t(dur)
    s = (np.sin(2 * np.pi * f * t) + 0.45 * np.sin(2 * np.pi * f * 2.01 * t) + 0.18 * np.sin(2 * np.pi * f * 3.02 * t)
         + 0.08 * np.sin(2 * np.pi * f * 4.2 * t))
    return s * _env(len(t), 0.004, decay)


def ding() -> np.ndarray:
    """Верный ответ: ми — си (квинта вверх), яркий колокольчик."""
    a = _bell(1318.5, 0.9, 0.35)
    b = _bell(1975.5, 1.1, 0.45)
    out = np.zeros(int(SR * 1.25))
    out[:len(a)] += a
    off = int(SR * 0.11)
    out[off:off + len(b)] += b
    return (out / np.abs(out).max() * 0.6).astype(np.float32)


def pop() -> np.ndarray:
    t = _t(0.09)
    f = 520 + 900 * np.exp(-t / 0.02)
    ph = 2 * np.pi * np.cumsum(f) / SR
    return (np.sin(ph) * _env(len(t), 0.002, 0.03) * 0.35).astype(np.float32)


def whoosh(dur: float = 0.38) -> np.ndarray:
    n = int(SR * dur)
    noise = np.random.default_rng(7).standard_normal(n)
    # грубый полосовой фильтр с «проездом» частоты: сглаживание скользящим окном переменной длины
    out = np.zeros(n)
    k = np.linspace(40, 6, n).astype(int)
    cs = np.concatenate([[0], np.cumsum(noise)])
    idx = np.arange(n)
    lo = np.maximum(0, idx - k)
    out = (cs[idx + 1] - cs[lo]) / (idx + 1 - lo)
    out = out - np.convolve(out, np.ones(60) / 60, mode="same")
    env = np.sin(np.pi * np.linspace(0, 1, n)) ** 1.6
    out = out * env
    return (out / (np.abs(out).max() + 1e-9) * 0.28).astype(np.float32)


def finale() -> np.ndarray:
    out = np.zeros(int(SR * 1.4))
    for i, f in enumerate((1046.5, 1318.5, 1568.0, 2093.0)):
        b = _bell(f, 1.0, 0.3 + i * 0.08)
        off = int(SR * 0.09 * i)
        out[off:off + len(b)] += b
    return (out / np.abs(out).max() * 0.5).astype(np.float32)


class Mix:
    """Звуковая дорожка квиза: кладём звуки по времени, в конце — нормализация и запись WAV."""

    def __init__(self, dur: float):
        self.buf = np.zeros(int(SR * dur) + SR, dtype=np.float32)
        self.dur = dur

    def add(self, at: float, snd: np.ndarray, gain: float = 1.0) -> None:
        i = int(at * SR)
        if i >= len(self.buf):
            return
        n = min(len(snd), len(self.buf) - i)
        self.buf[i:i + n] += snd[:n] * gain

    def ticks(self, start: float, dur: float, step: float = 0.5, gain: float = 1.0) -> None:
        hi, lo = tick(True), tick(False)
        k = 0
        t = start
        while t < start + dur - 0.05:
            self.add(t, hi if k % 2 == 0 else lo, gain)
            t += step
            k += 1

    def write(self, path: Path) -> Path:
        y = self.buf[:int(SR * self.dur)]
        peak = float(np.abs(y).max() or 1.0)
        if peak > 0.95:
            y = y / peak * 0.95
        pcm = (np.clip(y, -1, 1) * 32767).astype("<i2")
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(pcm.tobytes())
        return path
