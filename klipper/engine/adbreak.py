"""Рекламная пауза в середине ролика (спонсорский баннер).

Требования рекламодателя: баннер непрозрачный (без затухания и полупрозрачности), ускорение не больше ×1.1,
обязательно со своим звуком, а ролик на это время ставится на паузу — ничего не перебивает.
Как сделано: в точке ближе к середине (в паузе речи или на стыке вопросов квиза) кадр замирает, затемняется и
размывается, поверх идёт баннер со звуком на 100%, звук ролика выключен; потом ролик продолжается с того же места.

Не ставится в фильмы, сериалы и реакции на фильмы («Зубарев смотрит …») и в клипы с оценкой нейросети ниже
ad_min_score (75) — так решил пользователь."""
from __future__ import annotations

import logging
import re
import subprocess
import time
from pathlib import Path

from .. import paths

log = logging.getLogger("klipper.adbreak")
MAX_SPEED = 1.1
SKIP_MODES = {"film"}
SKIP_CATEGORIES = {"film", "react", "series"}
SKIP_PRESETS = {"react", "react_insert", "epic", "film_edit"}


def config(mode: str | None = None) -> dict:
    from .. import settings as st
    from ..store import get as store
    s = store().settings()
    if mode:
        s = st.tab_view(s, mode)      # у вкладки «Видео» свои ad_* (v_ad_*)
    return {"on": bool(s.get("ad_on")), "file": s.get("ad_file") or "",
            "speed": max(1.0, min(MAX_SPEED, float(s.get("ad_speed") or 1.0))),
            "size": max(10, min(100, int(s.get("ad_size") or 94))), "y": float(s.get("ad_y") or 46),
            "x": float(s.get("ad_x") if s.get("ad_x") is not None else 50),
            "back": s.get("ad_back") or "blur", "sound": s.get("ad_sound", True) is not False,
            "when": s.get("ad_when") or "middle", "after": float(s.get("ad_after") or 10),
            "volume": max(5, min(100, int(s.get("ad_volume") or 100))), "seconds": float(s.get("ad_seconds") or 4)}


def active(mode: str | None = None) -> dict | None:
    c = config(mode)
    return c if c["on"] and c["file"] and Path(c["file"]).exists() else None


def min_score() -> int:
    from ..store import get as store
    try:
        return int(store().settings().get("ad_min_score", 75) or 0)
    except Exception:  # noqa: BLE001
        return 75


def eligible(clip: dict, threshold: int | None = None) -> bool:
    """Подходит ли клип для рекламы: не фильм/сериал/реакция и оценка нейросети не ниже порога (по умолчанию 75)."""
    score = (clip.get("viral") or {}).get("score")
    lim = min_score() if threshold is None else threshold
    if score is not None and lim and float(score) < lim:
        return False
    if (clip.get("mode") or "") in SKIP_MODES or (clip.get("category") or "") in SKIP_CATEGORIES:
        return False
    pre = {(clip.get("montage") or {}).get("preset"), (clip.get("edit") or {}).get("preset")}
    return not (pre & SKIP_PRESETS)


def _dur(p: Path) -> float:
    from . import media
    return float(media.duration(str(p)) or 0)


def pause_point(file: Path, dur: float, target: float | None = None) -> float:
    """Пауза в речи ближе к цели (по умолчанию — середина, окно ±15% ролика); нет пауз — сама цель."""
    mid = dur / 2 if target is None or not (6 <= target <= dur - 6) else target
    lo, hi = max(0.0, mid - dur * 0.15), min(dur, mid + dur * 0.15)
    r = subprocess.run([paths.FFMPEG, "-hide_banner", "-nostdin", "-ss", f"{lo:.2f}", "-t", f"{hi - lo:.2f}", "-i", str(file),
                        "-af", "silencedetect=n=-32dB:d=0.22", "-f", "null", "-"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    cands = []
    for i, s0 in enumerate(starts):
        e0 = ends[i] if i < len(ends) else hi - lo
        cands.append(lo + (s0 + min(e0, s0 + 0.5)) / 2)
    if not cands:
        return round(mid, 2)
    return round(min(cands, key=lambda t: abs(t - mid)), 2)


def insert(out: Path, cfg: dict, at: float) -> float:
    """Вставляет паузу с баннером в out (на месте). Возвращает длину вставки, 0 — не получилось (файл не тронут)."""
    from . import media
    ad = Path(cfg["file"])
    kind = media.media_kind(str(ad))
    speed = cfg["speed"]
    if kind == "still":
        d_ad = max(1.0, min(10.0, cfg["seconds"]))
        ad_in = ["-loop", "1", "-framerate", "30", "-t", f"{d_ad:.2f}", "-i", str(ad)]
        has_aud = False
    else:
        d_ad = min(15.0, _dur(ad) / speed)
        ad_in = ["-i", str(ad)]
        has_aud = kind == "video" and media.has_audio(str(ad)) and cfg.get("sound", True)
    w, h = media.media_size(str(out))
    if not w:
        w, h = 1080, 1920
    bw = int(w * cfg["size"] / 100) // 2 * 2
    y = max(0.0, min(100.0, cfg["y"])) / 100
    x = max(0.0, min(100.0, cfg.get("x", 50))) / 100
    back = {"none": "", "dim": "drawbox=x=0:y=0:w=iw:h=ih:c=black@0.55:t=fill,",
            "blur": "boxblur=10,drawbox=x=0:y=0:w=iw:h=ih:c=black@0.55:t=fill,"}.get(cfg.get("back"), "boxblur=10,drawbox=x=0:y=0:w=iw:h=ih:c=black@0.55:t=fill,")
    src = out.with_name(out.stem + ".noad.mp4")
    out.replace(src)
    sp = f"setpts=(PTS-STARTPTS)/{speed:.3f}," if speed > 1.001 else "setpts=PTS-STARTPTS,"
    fc = (f"[0:v]split=3[v0][v1][v2];[v0]trim=0:{at:.3f},setpts=PTS-STARTPTS,setsar=1[a];"
          f"[v1]trim={at:.3f}:{at + 0.05:.3f},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={d_ad + 0.1:.2f},"
          f"trim=0:{d_ad:.3f},{back}setsar=1[fz];"
          # баннер: альфа только по краям (скруглённые углы), сам он непрозрачный и без затухания
          f"[1:v]{sp}fps=30,scale={bw}:-2:flags=lanczos,format=rgba,trim=0:{d_ad:.3f}[ad];"
          f"[fz][ad]overlay=x=max(0\\,min(W-w\\,W*{x:.3f}-w/2)):y=(H-h)*{y:.3f}:eof_action=repeat,setsar=1[fb];"
          f"[v2]trim={at:.3f},setpts=PTS-STARTPTS,setsar=1[b];[a][fb][b]concat=n=3:v=1:a=0,format=yuv420p[v];"
          f"[0:a]aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[x0][x1];"
          f"[x0]atrim=0:{at:.3f},asetpts=PTS-STARTPTS,afade=t=out:st={max(0, at - 0.12):.2f}:d=0.12[aa];"
          f"[x1]atrim={at:.3f},asetpts=PTS-STARTPTS,afade=t=in:d=0.15[ab];")
    if has_aud:
        tempo = f"atempo={speed:.3f}," if speed > 1.001 else ""
        fc += (f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo,{tempo}loudnorm=I=-15:TP=-1.5,volume={cfg['volume'] / 100:.2f},"
               f"apad,atrim=0:{d_ad:.3f}[am];")
    else:
        fc += f"anullsrc=r=48000:cl=stereo,atrim=0:{d_ad:.3f}[am];"
    fc += "[aa][am][ab]concat=n=3:v=0:a=1[aout]"
    cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(src), *ad_in,
           "-filter_complex", fc, "-map", "[v]", "-map", "[aout]", "-r", "30", "-c:v", "libx264", "-preset", "medium",
           "-crf", "19", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or not out.exists():
        log.warning("adbreak: %s", r.stderr.decode("utf-8", "replace")[-500:])
        src.replace(out)
        return 0.0
    src.unlink(missing_ok=True)
    return round(d_ad, 2)


def apply_file(file: str | Path, at: float | None = None, cfg: dict | None = None) -> dict | None:
    """Вставить рекламу в готовый файл. Возвращает {"at", "dur", "file"} или None."""
    cfg = cfg or active()
    p = Path(file)
    if not cfg or not p.exists():
        return None
    total = _dur(p)
    if total < 12:
        return None
    if at is None:
        at = pause_point(p, total, cfg["after"] if cfg.get("when") == "after" else None)
    d = insert(p, cfg, at)
    if not d:
        return None
    return {"at": at, "dur": d, "file": Path(cfg["file"]).name, "added": time.time()}


def apply_clip(c: dict, save: bool = True) -> dict:
    """Клип из библиотеки: если подходит и рекламы в нём ещё нет — вставить и записать в карточку."""
    if c.get("ad") or not eligible(c) or c.get("mode") == "quiz":
        return c
    info = apply_file(c["file"], cfg=active(c.get("mode")))
    if not info:
        return c
    c["ad"] = info
    c["length"] = int(round((c.get("length") or 0) + info["dur"]))
    if save:
        from ..store import get as store
        store().update_clip(c["file"], ad=info, length=c["length"])
    return c


def apply_all(progress=None) -> dict:
    """Во все уже готовые клипы (кроме фильмов, сериалов, реакций и уже с рекламой)."""
    from .. import library
    if not (active() or active("video")):
        return {"error": "Реклама выключена или файл не найден"}
    todo = [c for _, c in library.all_clips() if not c.get("ad") and eligible(c) and c.get("mode") != "quiz"]
    done = 0
    for i, c in enumerate(todo):
        if progress:
            progress(i / max(1, len(todo)), f"Реклама в клип {i + 1} из {len(todo)}")
        try:
            if apply_clip(c).get("ad"):
                done += 1
        except Exception:  # noqa: BLE001
            log.exception("adbreak %s", c.get("file"))
    if progress:
        progress(1.0, "Готово")
    return {"done": done, "total": len(todo)}
