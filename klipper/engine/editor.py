"""Редактор клипа: кусок исходника вокруг клипа, стоп-кадр с правками, слова субтитров, перерендер."""
from __future__ import annotations

import base64
import hashlib
import random
from pathlib import Path

from .. import paths, server, settings as st
from ..store import get as store
from . import media, render

EDIT_MIN, EDIT_MAX, EDIT_PAD = 3, 180, 60


def _clip(file: str):
    hit = store().find_clip(file)
    if not hit:
        raise _err("Этот клип не найден в истории")
    return hit


def _err(msg):
    from ..jobs import UserError
    return UserError(msg)


def _data(p: Path) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(p.read_bytes()).decode()


def open_clip(file: str) -> dict:
    cut, c = _clip(file)
    src = Path(c.get("src", ""))
    if not src.exists():
        return {"error": "Исходное видео больше не лежит в кэше: нарежь его заново, чтобы править"}
    d = media.duration(src)
    a, b = max(0.0, c["start"] - EDIT_PAD), min(d, c["end"] + EDIT_PAD)
    key = hashlib.md5(f"{src}|{a}|{b}".encode()).hexdigest()[:12]
    proxy = paths.TEMP / f"edit_{key}.mp4"
    if not proxy.exists():
        media.ffmpeg("-ss", f"{a:.2f}", "-t", f"{b - a:.2f}", "-i", str(src), "-vf", "scale=-2:540",
                     *render.encoder_args("2500k"),
                     "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(proxy))
    strip = paths.TEMP / f"strip_{key}.jpg"
    if not strip.exists():
        n = 12
        media.ffmpeg("-i", str(proxy), "-vf", f"fps={n / max(1, b - a):.4f},scale=120:-2,tile={n}x1", "-frames:v", "1",
                     str(strip))
    return {"a": a, "b": b, "video": server.media_url(proxy), "strip": _data(strip)}


def frame(file: str, t: float) -> dict:
    _, c = _clip(file)
    f = media.frame_at(Path(c["src"]), t, 1280)
    if f is None:
        return {"error": "Не получилось достать кадр"}
    import cv2
    p = paths.TEMP / "edit_frame.jpg"
    cv2.imwrite(str(p), f)
    return {"img": _data(p)}


def words(file: str) -> dict:
    """Слова вокруг клипа (с запасом для растягивания): из транскрипта, поверх — правки пользователя."""
    from . import transcribe
    _, c = _clip(file)
    w = list(c.get("words") or [])
    wav = paths.CACHE / f"audio_{media.file_hash(Path(c['src']), 'None')}.wav"
    if wav.exists():
        s = store().settings()
        try:
            tr = transcribe.transcribe(wav, s.get("whisper_model", "small"), s.get("language", "ru"))
            own = {round(x[0], 2): x[2] for x in w}
            w = [[x[0], x[1], own.get(round(x[0], 2), x[2])]
                 for x in transcribe.words_in(tr, c["start"] - EDIT_PAD, c["end"] + EDIT_PAD)]
        except Exception:  # noqa: BLE001
            pass
    return {"words": [[round(x[0], 3), round(x[1], 3), x[2]] for x in w]}


def _words_from_ui(ws) -> list[list] | None:
    if not ws:
        return None
    out = []
    for x in ws:
        if isinstance(x, dict):
            out.append([float(x.get("s")), float(x.get("e")), str(x.get("w", ""))])
        else:
            out.append([float(x[0]), float(x[1]), str(x[2])])
    return [w for w in out if w[2].strip()]


def _settings_for(c: dict, mode: str) -> dict:
    return st.tab_view(store().settings(), "twitch" if mode == "twitch" else "video")


def still(file: str, mode: str, look: dict, t: float, top: str, bottom: str, ws, cam) -> dict:
    from . import pipeline
    _, c = _clip(file)
    s = _settings_for(c, mode)
    meta = {"path": c["src"], "title": c.get("src_title", ""), "duration": media.duration(c["src"])}
    w = _words_from_ui(ws) or c.get("words") or []
    out = paths.TEMP / "still.mp4"
    m = {"start": t, "end": t + 0.4, "peak": t}
    pipeline.render_clip(meta, None, m, s, "twitch" if mode == "twitch" else "video", out, c.get("seed", 1),
                         top_text=top, bottom_text=bottom, look=look, cam_override=cam, words_override=w)
    jpg = paths.TEMP / "still.jpg"
    media.ffmpeg("-i", str(out), "-frames:v", "1", "-vf", "scale=540:-2", "-q:v", "3", str(jpg))
    return {"img": _data(jpg)}


def rerender(file: str, top: str, bottom: str, mode: str, s0, e0, look, ws, cam) -> dict:
    from . import pipeline
    from ..api import clip_for_ui
    cut, c = _clip(file)
    s = _settings_for(c, mode)
    start = float(s0) if s0 is not None else c["start"]
    end = float(e0) if e0 is not None else c["end"]
    if not EDIT_MIN <= end - start <= EDIT_MAX:
        return {"error": f"Клип должен быть от {EDIT_MIN} до {EDIT_MAX} секунд"}
    meta = {"path": c["src"], "title": c.get("src_title", ""), "duration": media.duration(c["src"])}
    w = _words_from_ui(ws)
    if w is None:
        w = c.get("words") or []
    look = look if look is not None else c.get("look") or {}
    out = Path(file)
    tmp = out.with_name(out.stem + ".new.mp4")
    if c.get("edit"):        # клип смонтирован пресетом — пересобираем монтаж с новыми границами и словами
        from . import montage
        info = montage.make(meta, None, {"start": start, "end": end, "peak": c.get("peak", start)}, s,
                            "twitch" if mode == "twitch" else "video", tmp, c.get("seed", 1), None, (0.0, 1.0),
                            c.get("category") or "video", (c.get("montage") or {}).get("preset"),
                            words=[x for x in w if start - 5 <= x[0] <= end + 5])
        tmp.replace(out)
        render.thumb(out, 1.0, Path(c["thumb"]))
        c = store().update_clip(file, start=start, end=end, t=start, words=w, edit=info["edit"],
                                length=int(round(montage.tl_duration(info["edit"]) / info["edit"].get("speed", 1))))
        return {"clip": clip_for_ui(c)}
    info = pipeline.render_clip(meta, None, {"start": start, "end": end, "peak": c.get("peak", start)}, s,
                                "twitch" if mode == "twitch" else "video", tmp, c.get("seed", random.randrange(1 << 30)),
                                top_text=top, bottom_text=bottom, look=look,
                                cam_override=cam or None, words_override=[x for x in w if start - 1 <= x[0] <= end + 1],
                                beats=c.get("beats"), uniq_p=c.get("uniq"))
    tmp.replace(out)
    render.thumb(out, min(end - start - 0.2, 1.0), Path(c["thumb"]))
    upd = {"start": start, "end": end, "t": start, "length": int(round(end - start)), "top_text": top,
           "bottom_text": bottom, "look": look, "words": w}
    if cam:
        upd["facecam"] = cam.get("box", c.get("facecam"))
        upd["style"] = {"cam": {k: v for k, v in cam.items() if k != "box"}}
    elif info.get("facecam"):
        upd["facecam"] = info["facecam"]
    c = store().update_clip(file, **upd)
    return {"clip": clip_for_ui(c)}
