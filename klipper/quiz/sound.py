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


def _lp(x: np.ndarray, k: int = 6) -> np.ndarray:
    """Мягкий фильтр верхов: убирает «звон» и щелчки, которые режут ухо."""
    return np.convolve(x, np.ones(k) / k, mode="same")


def tick(high: bool = True) -> np.ndarray:
    """Тихий мягкий «тук» часов (дерево, без шума и писка)."""
    t = _t(0.12)
    f = 820 if high else 660
    tone = np.sin(2 * np.pi * f * t) + 0.25 * np.sin(2 * np.pi * f * 1.5 * t)
    return (_lp(tone * _env(len(t), 0.004, 0.03)) * 0.16).astype(np.float32)


def _bell(f: float, dur: float, decay: float, bright: float = 0.25) -> np.ndarray:
    t = _t(dur)
    s = np.sin(2 * np.pi * f * t) + bright * np.sin(2 * np.pi * f * 2.0 * t) + bright * 0.3 * np.sin(2 * np.pi * f * 3.0 * t)
    return s * _env(len(t), 0.012, decay)


def ding() -> np.ndarray:
    """Верный ответ: мягкий «маримба»-аккорд вверх (до — ми), тёплый, без резкой атаки."""
    out = np.zeros(int(SR * 1.2))
    for i, f in enumerate((523.25, 659.25, 783.99)):
        b = _bell(f, 1.0, 0.32, 0.18)
        off = int(SR * 0.07 * i)
        out[off:off + len(b)] += b
    out = _lp(out, 8)
    return (out / np.abs(out).max() * 0.34).astype(np.float32)


def pop() -> np.ndarray:
    t = _t(0.1)
    f = 420 + 260 * np.exp(-t / 0.03)
    ph = 2 * np.pi * np.cumsum(f) / SR
    return (_lp(np.sin(ph) * _env(len(t), 0.006, 0.035)) * 0.12).astype(np.float32)


def whoosh(dur: float = 0.42) -> np.ndarray:
    n = int(SR * dur)
    noise = np.random.default_rng(7).standard_normal(n)
    out = np.convolve(noise, np.ones(120) / 120, mode="same")       # только низы-середина, без шипения
    env = np.sin(np.pi * np.linspace(0, 1, n)) ** 2
    out = out * env
    return (out / (np.abs(out).max() + 1e-9) * 0.1).astype(np.float32)


def finale() -> np.ndarray:
    out = np.zeros(int(SR * 1.6))
    for i, f in enumerate((523.25, 659.25, 783.99, 1046.5)):
        b = _bell(f, 1.2, 0.38, 0.15)
        off = int(SR * 0.1 * i)
        out[off:off + len(b)] += b
    out = _lp(out, 8)
    return (out / np.abs(out).max() * 0.3).astype(np.float32)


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

    def ticks(self, start: float, dur: float, step: float = 1.0, gain: float = 1.0) -> None:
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
