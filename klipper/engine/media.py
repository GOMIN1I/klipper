"""ffprobe/ffmpeg-утилиты: длительность, размер, кадры, превью, аудио."""
from __future__ import annotations

import hashlib
import json
import logging
import subprocess
from pathlib import Path

import numpy as np

from .. import paths

log = logging.getLogger("klipper.media")

STILL_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def ffmpeg(*args: str, timeout: float | None = None, check: bool = True) -> subprocess.CompletedProcess:
    cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *map(str, args)]
    r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError("ffmpeg: " + r.stderr.decode("utf-8", "replace")[-600:])
    return r


def probe(path) -> dict:
    r = subprocess.run([paths.FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                        str(path)], capture_output=True, timeout=60)
    if r.returncode != 0:
        return {}
    return json.loads(r.stdout or b"{}")


def duration(path) -> float:
    d = probe(path)
    try:
        return float(d.get("format", {}).get("duration") or 0)
    except (TypeError, ValueError):
        return 0.0


def probe_video(path) -> tuple[int, int, float]:
    d = probe(path)
    for s in d.get("streams", []):
        if s.get("codec_type") == "video":
            w, h = int(s.get("width") or 0), int(s.get("height") or 0)
            rot = int((s.get("tags") or {}).get("rotate") or 0)
            for sd in s.get("side_data_list") or []:
                if "rotation" in sd:
                    rot = int(sd["rotation"])
            if abs(rot) in (90, 270):
                w, h = h, w
            return w, h, float(d.get("format", {}).get("duration") or 0)
    return 0, 0, float(d.get("format", {}).get("duration") or 0)


def fps(path) -> float:
    for s in probe(path).get("streams", []):
        if s.get("codec_type") == "video":
            a, _, b = (s.get("avg_frame_rate") or "30/1").partition("/")
            try:
                v = float(a) / float(b or 1)
                return v if 5 < v < 121 else 30.0
            except (ValueError, ZeroDivisionError):
                return 30.0
    return 30.0


def has_audio(path) -> bool:
    return any(s.get("codec_type") == "audio" for s in probe(path).get("streams", []))


def audio_tracks(path) -> list[dict]:
    out = []
    for s in probe(path).get("streams", []):
        if s.get("codec_type") == "audio":
            t = s.get("tags") or {}
            out.append({"index": s.get("index"), "lang": t.get("language", ""), "title": t.get("title", "")})
    return out


def subtitle_tracks(path) -> list[dict]:
    out = []
    for s in probe(path).get("streams", []):
        if s.get("codec_type") == "subtitle" and s.get("codec_name") in ("subrip", "ass", "ssa", "mov_text", "webvtt"):
            t = s.get("tags") or {}
            out.append({"index": s.get("index"), "lang": t.get("language", ""), "codec": s.get("codec_name")})
    return out


def media_kind(path) -> str:
    p = Path(path)
    if p.suffix.lower() in STILL_EXT:
        return "still"
    if p.suffix.lower() == ".gif":
        return "gif"
    return "video"


def media_size(path) -> tuple[int, int]:
    p = Path(path or "")
    if not p.exists():
        return 0, 0
    if p.suffix.lower() in STILL_EXT | {".gif"}:
        from PIL import Image
        with Image.open(p) as im:
            return im.size
    w, h, _ = probe_video(p)
    return w, h


def file_hash(path, extra: str = "") -> str:
    p = Path(path)
    st = p.stat()
    h = hashlib.md5(f"{p.resolve()}|{st.st_size}|{int(st.st_mtime)}|{extra}".encode())
    with open(p, "rb") as f:
        h.update(f.read(1 << 20))
    return h.hexdigest()[:16]


def extract_audio(src, dst: Path, start: float | None = None, dur: float | None = None, track: int | None = None,
                  rate: int = 16000) -> Path:
    """Моно WAV 16 кГц для анализа и Whisper (кэш по пути назначения)."""
    if dst.exists() and dst.stat().st_size > 1000:
        return dst
    args = []
    if start:
        args += ["-ss", f"{start:.3f}"]
    args += ["-i", str(src)]
    if dur:
        args += ["-t", f"{dur:.3f}"]
    if track is not None:
        args += ["-map", f"0:{track}"]
    else:
        args += ["-map", "0:a:0?"]
    tmp = dst.with_suffix(".part.wav")
    ffmpeg(*args, "-vn", "-ac", "1", "-ar", str(rate), "-c:a", "pcm_s16le", str(tmp))
    tmp.rename(dst)
    return dst


def load_wav(path) -> tuple[np.ndarray, int]:
    import wave
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return data.astype(np.float32) / 32768.0, sr


def frame_at(src, t: float, width: int | None = 960) -> np.ndarray | None:
    """Один кадр (BGR) в момент t."""
    vf = f"scale={width}:-2" if width else "null"
    r = subprocess.run([paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-ss", f"{max(0, t):.3f}", "-i", str(src),
                        "-frames:v", "1", "-vf", vf, "-f", "image2pipe", "-vcodec", "png", "-"],
                       capture_output=True, timeout=60)
    if r.returncode != 0 or not r.stdout:
        return None
    import cv2
    return cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)


def frames_sampled(src, step: float, width: int = 160, start: float = 0, dur: float | None = None):
    """Генератор (t, кадр gray) с шагом step секунд — для сцен/дедупа/вебки."""
    h_guess = None
    args = [paths.FFMPEG, "-hide_banner", "-loglevel", "error"]
    if start:
        args += ["-ss", f"{start:.3f}"]
    args += ["-i", str(src)]
    if dur:
        args += ["-t", f"{dur:.3f}"]
    w0, h0, _ = probe_video(src)
    if not w0:
        return
    h_guess = int(round(h0 * width / w0 / 2) * 2)
    args += ["-vf", f"fps={1 / step:.5f},scale={width}:{h_guess},format=gray", "-f", "rawvideo", "-"]
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size = width * h_guess
    i = 0
    try:
        while True:
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            yield start + i * step, np.frombuffer(buf, np.uint8).reshape(h_guess, width)
            i += 1
    finally:
        p.kill()


def thumb_of(path: str, size: int = 320) -> str | None:
    p = Path(path or "")
    if not p.exists():
        return None
    out = paths.TEMP / f"thumb_{hashlib.md5(str(p).encode()).hexdigest()[:12]}.jpg"
    if out.exists() and out.stat().st_mtime >= p.stat().st_mtime:
        return str(out)
    try:
        if p.suffix.lower() in STILL_EXT | {".gif"}:
            from PIL import Image
            with Image.open(p) as im:
                im = im.convert("RGBA")
                bg = Image.new("RGBA", im.size, (40, 40, 46, 255))
                bg.alpha_composite(im)
                bg.thumbnail((size, size))
                bg.convert("RGB").save(out, quality=85)
        else:
            d = duration(p)
            ffmpeg("-ss", f"{min(1.0, d / 3):.2f}", "-i", str(p), "-frames:v", "1",
                   "-vf", f"scale={size}:{size}:force_original_aspect_ratio=decrease", str(out))
        return str(out)
    except Exception:  # noqa: BLE001
        log.debug("thumb failed", exc_info=True)
        return None


_ACTIVE_CACHE: dict[str, tuple[int, int, int, int]] = {}


def active_area(src) -> tuple[int, int, int, int]:
    """Кадр без чёрных полос (фильм 2.39:1 внутри 16:9): (w, h, x, y) в пикселях исходника.
    Берём 9 кадров из разных мест: полоса считается полосой, только если она тёмная во всех."""
    w0, h0, _ = probe_video(src)
    if not w0 or not h0:
        return (w0 or 0, h0 or 0, 0, 0)
    key = f"{src}|{w0}x{h0}"
    if key in _ACTIVE_CACHE:
        return _ACTIVE_CACHE[key]
    top = bot = h0
    left = right = w0
    seen = 0
    d = duration(src) or 60
    for k in range(9):
        f = frame_at(src, d * (0.1 + 0.8 * k / 8), 480)
        if f is None:
            continue
        g = f.mean(axis=2)
        rows = g.max(axis=1) > 28          # строка не чёрная, если в ней есть хоть что-то светлее
        cols = g.max(axis=0) > 28
        if not rows.any() or not cols.any() or g.mean() < 12:
            continue                        # затемнение — ничего не говорит о полосах
        seen += 1
        sc = h0 / g.shape[0]
        ri = np.where(rows)[0]
        ci = np.where(cols)[0]
        top = min(top, int(ri[0] * sc))
        bot = min(bot, int((g.shape[0] - 1 - ri[-1]) * sc))
        left = min(left, int(ci[0] * w0 / g.shape[1]))
        right = min(right, int((g.shape[1] - 1 - ci[-1]) * w0 / g.shape[1]))
    if not seen:
        res = (w0, h0, 0, 0)
    else:
        top = top + 2 if top > h0 * 0.03 else 0       # мелочь не режем; у полос — с запасом 2 px
        bot = bot + 2 if bot > h0 * 0.03 else 0
        left = left + 2 if left > w0 * 0.03 else 0
        right = right + 2 if right > w0 * 0.03 else 0
        w, h = w0 - left - right, h0 - top - bot
        w, h = w - w % 2, h - h % 2
        res = (w, h, left, top) if w > w0 * 0.5 and h > h0 * 0.4 else (w0, h0, 0, 0)
    _ACTIVE_CACHE[key] = res
    return res
