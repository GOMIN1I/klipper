"""Уникализация клипов: у каждого клипа (и у каждой копии под отдельный аккаунт) свой набор мелких отличий
в картинке, звуке и файле, чтобы площадки не считали ролик перезаливом.

Что меняется (всё случайно в пределах уровня, от seed — повторяемо):
  картинка: зум 2–11 % с медленным «дрейфом» кадра, яркость/контраст/насыщенность/гамма, оттенок,
            лёгкое зерно, резкость, виньетка, наклон, зеркало (только «жёстко» или вручную);
  звук:     скорость 1–10 % (видео и звук вместе), высота тона 1–5 %, эквалайзер, срез низа;
  файл:     без метаданных и подписи кодировщика, случайная дата создания, битрейт ±8 %,
            сдвиг начала/конца на доли секунды (у копий под аккаунты).
Субтитры и надписи накладываются ПОСЛЕ уникализации: они всегда ровные и в безопасной зоне.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import random
from pathlib import Path

from .. import paths

log = logging.getLogger("klipper.uniq")

KNOBS = ("zoom", "drift", "color", "hue", "noise", "speed", "pitch", "eq", "mirror", "tilt", "meta")

# уровень каждой «ручки» 0..10
PROFILES: dict[str, dict[str, int]] = {
    "off":    {k: 0 for k in KNOBS},
    "light":  {"zoom": 3, "drift": 2, "color": 3, "hue": 2, "noise": 2, "speed": 2, "pitch": 0, "eq": 2,
               "mirror": 0, "tilt": 0, "meta": 10},
    "medium": {"zoom": 5, "drift": 4, "color": 5, "hue": 4, "noise": 3, "speed": 5, "pitch": 4, "eq": 5,
               "mirror": 0, "tilt": 3, "meta": 10},
    "hard":   {"zoom": 8, "drift": 7, "color": 7, "hue": 6, "noise": 5, "speed": 8, "pitch": 7, "eq": 8,
               "mirror": 5, "tilt": 6, "meta": 10},
}
PROFILE_NAMES = {"off": "Выключена", "light": "Мягкая", "medium": "Средняя", "hard": "Жёсткая", "custom": "Своя"}


def levels_of(s: dict) -> dict[str, int]:
    prof = s.get("uq_profile", "medium")
    if prof == "custom":
        lv = {**PROFILES["medium"], **(s.get("uq_levels") or {})}
    else:
        lv = dict(PROFILES.get(prof, PROFILES["medium"]))
    return {k: max(0, min(10, int(lv.get(k, 0) or 0))) for k in KNOBS}


def params(levels: dict[str, int], seed: int) -> dict:
    """Конкретные значения для одного клипа."""
    r = random.Random(seed * 7919 + 17)
    L = {k: levels.get(k, 0) / 10 for k in KNOBS}
    p: dict = {}
    if L["zoom"]:
        p["zoom"] = round(1 + r.uniform(0.4, 1.0) * 0.11 * L["zoom"], 4)          # до +11 %
    if L["drift"] and p.get("zoom", 1) > 1.01:
        p["drift"] = {"ax": round(r.uniform(0.3, 1) * L["drift"], 3), "ay": round(r.uniform(0.3, 1) * L["drift"], 3),
                      "fx": round(r.uniform(0.05, 0.16), 3), "fy": round(r.uniform(0.04, 0.13), 3),
                      "ph": round(r.uniform(0, 6.28), 3)}
    if L["color"]:
        c = L["color"]
        p["eq"] = {"brightness": round(r.uniform(-0.035, 0.035) * c, 4), "contrast": round(1 + r.uniform(-0.03, 0.08) * c, 4),
                   "saturation": round(1 + r.uniform(-0.06, 0.16) * c, 4), "gamma": round(1 + r.uniform(-0.06, 0.06) * c, 4)}
    if L["hue"]:
        p["hue"] = round(r.uniform(2, 10) * L["hue"] * r.choice([-1, 1]), 2)
    if L["noise"]:
        p["noise"] = max(1, int(round(r.uniform(1.5, 2.5) * L["noise"] * 2.4)))
    if L["speed"]:
        p["speed"] = round(1 + r.uniform(0.35, 1.0) * 0.10 * L["speed"], 4)        # до ×1.10
    if L["pitch"]:
        p["pitch"] = round(1 + r.uniform(0.4, 1.0) * 0.05 * L["pitch"] * r.choice([-1, 1]), 4)
    if L["eq"]:
        e = L["eq"]
        p["aeq"] = {"f1": r.choice([180, 250, 320, 400]), "g1": round(r.uniform(-3, 3) * e, 2),
                    "f2": r.choice([2500, 3200, 4000, 5000]), "g2": round(r.uniform(-2.5, 3) * e, 2),
                    "hp": int(25 + 50 * e * r.random())}
    if L["mirror"] and r.random() < L["mirror"]:
        p["mirror"] = True
    if L["tilt"]:
        p["tilt"] = round(r.uniform(0.2, 0.9) * L["tilt"] * r.choice([-1, 1]), 3)
        p["zoom"] = max(p.get("zoom", 1.0), 1.0 + abs(p["tilt"]) * 0.045 + 0.01)
    if L["meta"]:
        p["meta"] = True
        p["bitrate_k"] = round(r.uniform(0.92, 1.08), 3)
        days = r.uniform(0, 3)
        p["created"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000000Z")
    p["seed"] = seed
    return p


def video_filters(p: dict, W: int, H: int) -> list[str]:
    """Фильтры для уже собранного кадра W×H (до надписей)."""
    f: list[str] = []
    if p.get("mirror"):
        f.append("hflip")
    z = p.get("zoom", 1.0)
    if z > 1.001:
        zw, zh = max(W + 2, int(W * z) // 2 * 2), max(H + 2, int(H * z) // 2 * 2)
        f.append(f"scale={zw}:{zh}:flags=bicubic")
        d = p.get("drift")
        if d:
            mx, my = (zw - W) / 2, (zh - H) / 2
            x = f"{mx:.1f}+{mx * 0.9 * min(1, d['ax'] / 10 + 0.3):.1f}*sin({d['fx']}*t+{d['ph']})"
            y = f"{my:.1f}+{my * 0.9 * min(1, d['ay'] / 10 + 0.3):.1f}*cos({d['fy']}*t+{d['ph']})"
            f.append(f"crop={W}:{H}:'{x}':'{y}'")
        else:
            f.append(f"crop={W}:{H}")
    if p.get("tilt"):
        import math
        f.append(f"rotate={p['tilt'] * math.pi / 180:.5f}:ow={W}:oh={H}:c=black@0")
    if p.get("eq"):
        e = p["eq"]
        f.append(f"eq=brightness={e['brightness']}:contrast={e['contrast']}:saturation={e['saturation']}:gamma={e['gamma']}")
    if p.get("hue"):
        f.append(f"hue=h={p['hue']}")
    if p.get("noise"):
        f.append(f"noise=alls={int(p['noise'])}:allf=t")
    return f


def audio_filters(p: dict, rate: int = 48000) -> list[str]:
    """Звук: скорость (вместе с видео), тон, эквалайзер."""
    f: list[str] = []
    sp = p.get("speed", 1.0)
    pt = p.get("pitch", 1.0)
    if abs(pt - 1) > 1e-4:
        # asetrate меняет и тон, и темп; atempo возвращает темп к нужной скорости
        f.append(f"asetrate={int(rate * pt)},aresample={rate}")
        f.extend(_atempo(sp / pt))
    elif abs(sp - 1) > 1e-4:
        f.extend(_atempo(sp))
    if p.get("aeq"):
        e = p["aeq"]
        f.append(f"highpass=f={e['hp']}")
        f.append(f"equalizer=f={e['f1']}:t=q:w=1.2:g={e['g1']}")
        f.append(f"equalizer=f={e['f2']}:t=q:w=1.4:g={e['g2']}")
    return f


def _atempo(k: float) -> list[str]:
    out = []
    while k > 2.0:
        out.append("atempo=2.0")
        k /= 2.0
    while k < 0.5:
        out.append("atempo=0.5")
        k /= 0.5
    if abs(k - 1) > 1e-4:
        out.append(f"atempo={k:.5f}")
    return out


def output_args(p: dict) -> list[str]:
    """Метаданные файла: без следов исходника и кодировщика."""
    if not p.get("meta"):
        return []
    return ["-map_metadata", "-1", "-map_chapters", "-1", "-fflags", "+bitexact", "-flags:v", "+bitexact",
            "-flags:a", "+bitexact", "-metadata", f"creation_time={p.get('created', '')}",
            "-metadata:s:v", "handler_name=VideoHandler", "-metadata:s:a", "handler_name=SoundHandler"]


def scale_bitrate(rate: str, p: dict) -> str:
    k = p.get("bitrate_k", 1.0)
    if k == 1.0 or not rate.endswith("M"):
        return rate
    return f"{float(rate[:-1]) * k:.2f}M"


def describe(p: dict) -> list[str]:
    """Человеческий список того, что изменено (для карточки клипа)."""
    out = []
    if p.get("zoom", 1) > 1.001:
        out.append(f"зум {int(round((p['zoom'] - 1) * 100))}%" + (" с дрейфом" if p.get("drift") else ""))
    if p.get("mirror"):
        out.append("зеркало")
    if p.get("tilt"):
        out.append(f"наклон {abs(p['tilt']):.1f}°")
    if p.get("eq") or p.get("hue"):
        out.append("цвет")
    if p.get("noise"):
        out.append("зерно")
    if p.get("speed", 1) > 1.001:
        out.append(f"скорость ×{p['speed']:.2f}")
    if p.get("pitch") and abs(p["pitch"] - 1) > 1e-3:
        out.append(f"тон {'+' if p['pitch'] > 1 else '−'}{abs(p['pitch'] - 1) * 100:.0f}%")
    if p.get("aeq"):
        out.append("эквалайзер")
    if p.get("meta"):
        out.append("чистые метаданные")
    return out


def strength(p: dict) -> int:
    """Оценка «насколько клип отличается от исходника», 0..100."""
    sc = 0.0
    sc += min(25, (p.get("zoom", 1) - 1) * 260)
    sc += 8 if p.get("drift") else 0
    sc += 6 if p.get("eq") else 0
    sc += min(6, abs(p.get("hue", 0)) * 0.6)
    sc += min(5, p.get("noise", 0) * 0.5)
    sc += min(18, (p.get("speed", 1) - 1) * 200)
    sc += min(14, abs(p.get("pitch", 1) - 1) * 380)
    sc += 6 if p.get("aeq") else 0
    sc += 10 if p.get("mirror") else 0
    sc += min(5, abs(p.get("tilt", 0)) * 1.2)
    sc += 6 if p.get("meta") else 0
    return int(max(0, min(100, round(sc))))


# --- копия файла под отдельный аккаунт / «переуникализировать» --------------------------------------
def transform_file(src: Path, out: Path, p: dict, trim: tuple[float, float] = (0.0, 0.0), bitrate: str = "10M") -> Path:
    """Вторая ступень: уже готовый клип → новая уникальная копия (надписи остаются, зум небольшой)."""
    from . import media, render
    w, h, _ = media.probe_video(src)
    W, H = (w or 1080) // 2 * 2, (h or 1920) // 2 * 2
    dur = media.duration(src) or 0
    a = max(0.0, trim[0])
    d = max(1.0, dur - a - max(0.0, trim[1]))
    sp = p.get("speed", 1.0)
    # во второй ступени зум не больше 5 %, чтобы субтитры у края не обрезались
    p2 = {**p, "zoom": min(p.get("zoom", 1.0), 1.05)}
    vf = [f"setpts=(PTS-STARTPTS)/{sp:.5f}"] + video_filters(p2, W, H) + ["format=yuv420p"]
    af = ["asetpts=PTS-STARTPTS"] + audio_filters(p) + ["afade=t=in:d=0.08"]
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part.mp4")
    vb = scale_bitrate(bitrate, p)
    cmd = ["-ss", f"{a:.3f}", "-t", f"{d:.3f}", "-i", str(src), "-vf", ",".join(vf)]
    if media.has_audio(src):
        cmd += ["-af", ",".join(af), "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    cmd += [*render.encoder_args(vb, vb), "-pix_fmt", "yuv420p", "-r", "30", "-movflags", "+faststart",
            "-tag:v", "avc1", *output_args(p), str(tmp)]
    try:
        media.ffmpeg(*cmd)
    except Exception:
        if render.encoder() != "libx264":
            render._enc = "libx264"
            media.ffmpeg(*cmd[:cmd.index("-c:v")], *render.encoder_args(vb), *cmd[cmd.index("-pix_fmt"):])
        else:
            raise
    tmp.replace(out)
    return out


def account_copy(clip: dict, account: dict) -> Path:
    """Своя копия клипа для аккаунта: разные аккаунты никогда не получают одинаковый файл.
    Кэшируется: повторный вызов для той же пары отдаёт тот же файл."""
    from ..store import get as store
    src = Path(clip["file"])
    if not src.exists():
        raise FileNotFoundError("Файл клипа удалён: " + src.name)
    prof = (account.get("settings") or {}).get("uniq") or "medium"
    if prof == "off":
        return src
    seed = int(hashlib.md5(f"{src}|{account.get('id')}".encode()).hexdigest()[:8], 16)
    s = {**store().settings(), "uq_profile": prof}
    lv = levels_of(s)
    p = params(lv, seed)
    folder = paths.DATA / "publish_copies" / str(account.get("id", "acc"))
    out = folder / f"{src.stem}_{seed % 100000:05d}.mp4"
    if out.exists() and out.stat().st_mtime >= src.stat().st_mtime:
        return out
    r = random.Random(seed)
    transform_file(src, out, p, trim=(round(r.uniform(0, 0.35), 2), round(r.uniform(0, 0.3), 2)))
    return out


def measure(original: Path, copy: Path) -> int:
    """Насколько копия отличается от исходного клипа по кадрам (0..100)."""
    from . import media
    import cv2
    import numpy as np
    d1, d2 = media.duration(original) or 0, media.duration(copy) or 0
    if not d1 or not d2:
        return 0
    diffs = []
    for k in range(1, 6):
        f1 = media.frame_at(original, d1 * k / 6, 96)
        f2 = media.frame_at(copy, d2 * k / 6, 96)
        if f1 is None or f2 is None:
            continue
        g1 = cv2.resize(cv2.cvtColor(f1, cv2.COLOR_BGR2GRAY), (24, 42)).astype(np.float32)
        g2 = cv2.resize(cv2.cvtColor(f2, cv2.COLOR_BGR2GRAY), (24, 42)).astype(np.float32)
        diffs.append(float(np.abs(g1 - g2).mean()))
    if not diffs:
        return 0
    return int(max(0, min(100, sum(diffs) / len(diffs) * 3.2)))
