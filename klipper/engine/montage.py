"""Монтаж шортса по пресету (klipper/montage/*.json): Фильмы и сериалы (эдит), Стример, Реакция, Подкаст, Склейка с музыкой, Статичный.

Как устроено:
  1. «База» — клип 9:16 из исходника с раскладкой кадра (вебка, размытый фон и т.п.), без надписей и эффектов,
     с запасом ±4 с по краям. Кэшируется: смена пресета и правки на таймлайне её не пересобирают.
  2. EDIT — описание монтажа (как проект в монтажке): куски базы (склейки), субтитры со стилями, эффекты
     (зум, тряска, вспышка, свечение), музыка (трек, начало, громкость, приглушение), лук, зеркало, скорость.
     Его строит build_edit() по пресету и ритму музыки, его же правит таймлайн-редактор.
  3. render_edit() собирает итоговый ролик одним проходом ffmpeg.
Предпочтения пользователя — честная статистика: какой пресет для какой категории он оставляет или меняет,
какие эффекты чаще удаляет. По ней выбирается пресет по умолчанию и плотность эффектов."""
from __future__ import annotations

import functools
import hashlib
import json
import logging
import random
import re
import shutil
import uuid
from pathlib import Path

from .. import paths
from ..store import get as store
from . import media, render, subrender, text as textmod

log = logging.getLogger("klipper.montage")

DATA_DIR = Path(__file__).resolve().parent.parent / "montage"
USER_DIR = paths.DATA / "montage"
BASE_DIR = paths.CACHE / "montage_base"
PAD = 4.0
W, H, FPS = 1080, 1920, 30
DEFAULT_FOR = {"film": "epic", "series": "epic", "game": "epic", "stream": "streamer", "video": "streamer",
               "react": "react", "podcast": "podcast"}
CATEGORY_NAMES = {"film": "Фильм", "series": "Сериал", "game": "Игра", "stream": "Стрим", "video": "Видео",
                  "react": "Реакция стримера", "podcast": "Подкаст / интервью"}
REACT_RE = re.compile(r"смотрит|реакци|реагирует|react|watching|зубарев", re.I)
PODCAST_RE = re.compile(r"подкаст|интервью|podcast|interview|ток-шоу|в гостях", re.I)


# --- данные: пресеты, луки ------------------------------------------------------------------------
def _load_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        log.warning("bad json %s", p)
        return {}


def presets() -> dict[str, dict]:
    """Встроенные пресеты + свои из DATA/montage/presets/*.json (там же можно переопределить встроенный)."""
    out = {}
    for p in sorted(DATA_DIR.glob("*.json")):
        if p.stem in ("looks", "styles"):
            continue
        d = _load_json(p)
        if d.get("id"):
            out[d["id"]] = {**d, "builtin": True}
    ud = USER_DIR / "presets"
    if ud.is_dir():
        for p in sorted(ud.glob("*.json")):
            d = _load_json(p)
            if d.get("id"):
                out[d["id"]] = {**out.get(d["id"], {}), **d, "builtin": d["id"] in out and out[d["id"]].get("builtin", False)}
    return dict(sorted(out.items(), key=lambda kv: kv[1].get("order", 99)))


@functools.lru_cache(maxsize=1)
def _looks_cached() -> dict:
    d = _load_json(DATA_DIR / "looks.json")
    d.update(_load_json(USER_DIR / "looks.json") if (USER_DIR / "looks.json").exists() else {})
    d.pop("_doc", None)
    return d


def looks() -> dict:
    return _looks_cached()


def save_user_preset(preset: dict) -> dict:
    """Свой пресет (копия встроенного с правками) → DATA/montage/presets/<id>.json."""
    pid = re.sub(r"[^\w-]", "", preset.get("id") or "") or "u_" + uuid.uuid4().hex[:6]
    (USER_DIR / "presets").mkdir(parents=True, exist_ok=True)
    data = {k: v for k, v in preset.items() if k != "builtin"}
    data["id"] = pid
    (USER_DIR / "presets" / f"{pid}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return presets()[pid]


LEGACY = {"film_edit": "epic"}       # «Кино-эдит» слит с «Фильмы и сериалы» (2.6)


def _resolved(preset_id: str, category: str, choice: dict | None = None) -> dict:
    """Пресет с учётом категории и ЯВНОГО выбора пользователя (choice — см. user_choice): выбор сильнее пресета."""
    preset_id = LEGACY.get(preset_id, preset_id)
    p = presets().get(preset_id) or presets()["music_cut"]
    over = (p.get("by_category") or {}).get(category) or {}
    out = json.loads(json.dumps(p))
    for k, v in over.items():
        out[k] = {**out.get(k, {}), **v} if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    for k, v in (choice or {}).items():
        out[k] = v
    return out


PLAIN_FRAMES = ("stack", "fill", "fit")


def user_choice(s: dict, mode: str, preset: dict) -> dict:
    """Что пользователь выбрал руками в настройках — это закон для монтажа, а не подсказка.
    Видео + футаж внизу (v_split) → кадр «видео сверху, футаж снизу», какой бы пресет ни подобрался сам.
    Пресеты с собственным кадром (кино, реакция, уже «футаж») не трогаем."""
    out: dict = {}
    if mode in ("video", "film") and s.get("v_split") and preset.get("frame", "fit") in PLAIN_FRAMES:
        out["frame"] = "footage"
        out["footage"] = preset.get("footage") or "gameplay"
        out["user_footage"] = True
    return out


# --- предпочтения -----------------------------------------------------------------------------------
def _prefs() -> dict:
    return store().get("montage_prefs", {}) or {}


def _save_prefs(p: dict) -> None:
    store().put("montage_prefs", p)


def record(category: str, event: str, preset_id: str | None = None, fx_type: str | None = None, n: int = 1) -> None:
    """event: kept | switched_to | switched_from | fx_added | fx_deleted."""
    p = _prefs()
    c = p.setdefault(category or "video", {"presets": {}, "fx": {}})
    if preset_id:
        c.setdefault("presets", {}).setdefault(preset_id, {}).setdefault(event, 0)
        c["presets"][preset_id][event] += n
    if fx_type:
        c.setdefault("fx", {}).setdefault(fx_type, {}).setdefault(event, 0)
        c["fx"][fx_type][event] += n
    _save_prefs(p)


def preset_for(category: str, s: dict | None = None) -> str:
    """s — настройки именно этого задания (с учётом переопределений); без них — общие настройки приложения."""
    forced = (s if s is not None else store().settings()).get("montage_force") or ""
    ps = presets()
    if forced and forced in ps and (category != "stream" or category in (ps[forced].get("categories") or [category])):
        return forced           # выбранный пользователем пресет применяется всегда (только Epic не ставим на стримы)
    stats = (_prefs().get(category) or {}).get("presets", {})
    default = DEFAULT_FOR.get(category, "music_cut")
    best, best_sc = default, -1e9
    for pid in presets():
        st = stats.get(pid, {})
        sc = (2.0 if pid == default else 0.0) + 1.0 * st.get("switched_to", 0) + 0.5 * st.get("kept", 0) \
            - 0.7 * st.get("switched_from", 0)
        if sc > best_sc:
            best, best_sc = pid, sc
    return best


def fx_density(category: str, fx_type: str) -> float:
    """Если пользователь чаще удаляет эффект, чем добавляет, ставим его реже (не меньше 30 %)."""
    st = ((_prefs().get(category) or {}).get("fx") or {}).get(fx_type, {})
    d, a = st.get("fx_deleted", 0), st.get("fx_added", 0)
    if d + a < 3:
        return 1.0
    return max(0.3, min(1.3, 1.0 - 0.7 * (d - a) / (d + a + 2)))


def enabled(s: dict) -> bool:
    return s.get("montage_force", "") != "off"


# --- категория клипа ----------------------------------------------------------------------------------
def category_of(mode: str, job: dict | None = None, extra_meta: dict | None = None, title: str = "") -> str:
    if (job or {}).get("category") in CATEGORY_NAMES:
        return job["category"]
    sid = (job or {}).get("source_id")
    if sid:
        try:
            from .. import library
            src = library._get(sid)
            cat = ((src or {}).get("settings") or {}).get("category")
            if cat:
                return cat
            if src and src["kind"] in ("series", "film"):
                return src["kind"]
        except Exception:  # noqa: BLE001
            pass
    ser = (extra_meta or {}).get("series", "")
    if ser.startswith("Сериал"):
        return "series"
    if ser.startswith("Кино"):
        return "film"
    if title and REACT_RE.search(title):        # «Зубарев смотрит …», «реакция на …»
        return "react"
    if title and mode != "twitch" and PODCAST_RE.search(title):
        return "podcast"
    if title and mode != "twitch":
        from . import titles
        if titles.streamer(title) or re.search(r"\bстрим|\bstream|twitch|нарезк|kick", title.lower()):
            return "stream"         # стрим, перезалитый на YouTube/VK («Братишкин … в GTA 6»)
    return "stream" if mode == "twitch" else "video"


# --- база ---------------------------------------------------------------------------------------------
BASE_OFF = {"subtitles": False, "v_subtitles": False, "top_mode": "off", "v_top_mode": "off", "uq_profile": "off",
            "dp_punch": False, "dp_shake": False, "dp_flash": False, "dp_emoji": False, "dp_sfx": False, "dp_hook": False,
            "fx_hue": False, "fx_zoom": False, "fx_tilt": False, "fx_grain": False, "fx_vignette": False,
            "fx_sharpen": False, "fx_border": False, "fx_progress": False, "fx_particles": "off",
            "v_fx_hue": False, "v_fx_zoom": False, "v_fx_tilt": False, "v_fx_grain": False, "v_fx_vignette": False,
            "v_fx_sharpen": False, "v_fx_border": False, "v_fx_progress": False, "v_fx_particles": "off"}


def make_base(meta: dict, m: dict, s: dict, mode: str, seed: int, ctx=None, frac=(0.0, 1.0),
              frame: str = "fit", footage_kind: str = "gameplay") -> tuple[Path, float]:
    """-> (путь базы, время источника, с которого она начинается).
    frame="fill" — кадр заполняется целиком (фильмы, игры, интервью), иначе раскладка из настроек (вебка, фон)."""
    from . import pipeline
    if frame == "footage" and footage_kind == "react":
        from .. import footage
        if not any(i["on"] for i in footage.items("react")):
            frame = "fill"          # вебки «смотрит вместе» ещё нет в футажах — просто фильм на весь кадр
    dur = meta.get("duration") or media.duration(meta["path"]) or (m["end"] + PAD)
    a0 = max(0.0, m["start"] - PAD)
    b0 = min(dur, m["end"] + PAD)
    fill = frame in ("fill", "stack", "react") and mode != "twitch"   # нет вебки → кроп 9:16 вокруг героя
    stack = frame == "stack" and s.get("stack_cam", True)         # стример: вебка сверху, игра под ней
    key = hashlib.md5(f"{meta['path']}|{a0:.2f}|{b0:.2f}|{mode}|{seed}|{s.get('frame')}|{s.get('v_split')}|{fill}|{int(bool(stack))}|{(frame + footage_kind) if frame == 'footage' else ('cinema3' if frame == 'cinema' else ('react2' if frame == 'react' else ''))}|enh{int(bool(s.get('enhance', True)))}|an{s.get('anim') if s.get('v_split') else ''}{s.get('anim_file') if s.get('v_split') else ''}".encode()).hexdigest()[:16]
    BASE_DIR.mkdir(parents=True, exist_ok=True)
    out = BASE_DIR / f"base_{key}.mp4"
    if not out.exists() and frame == "cinema":
        _cinema_base(meta, a0, b0, out, s, ctx, frac)
        return out, a0
    if not out.exists() and frame == "footage":
        _footage_base(meta, a0, b0, out, s, seed, ctx, frac, footage_kind)
        return out, a0
    if not out.exists() and frame == "react":
        cam = find_webcam(Path(meta["path"]), a0, b0)
        if cam:      # реакция: вся вебка сверху, фильм снизу — половина на половину, как у топовых нарезок
            _react_base(meta, a0, b0, out, s, cam, ctx, frac)
            return out, a0
    if not out.exists() and stack:
        cam = find_webcam(Path(meta["path"]), a0, b0)
        if cam:      # стример: вебка отдельно сверху, игра под ней, а не кроп 9:16 вокруг лица
            sb = {**s, **BASE_OFF, "bitrate": "high", "frame": "stack", "facecam": cam, "facecam_auto": False, "image": ""}
            pipeline.render_clip(meta, None, {"start": a0, "end": b0, "peak": m.get("peak", m["start"])}, sb, "twitch", out,
                                 seed, ctx, frac, top_text="", bottom_text="", words_override=[], beats=[], uniq_p={},
                                 label="Готовлю кадр")
            return out, a0
    if not out.exists() and fill:
        cx = _subject_x(Path(meta["path"]), a0, b0)
        crop = f"crop=ih*9/16:ih:max(0\\,min(iw-ih*9/16\\,iw*{cx:.3f}-ih*9/32)):0"
        _, sh0, _ = media.probe_video(Path(meta["path"]))
        ratio = H / max(1, sh0 or H)
        scale = render.upscale_scale(W, H, ratio, bool(s.get("enhance", True)))
        tmp = out.with_name(out.stem + ".part.mp4")
        cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", f"{a0:.3f}", "-t",
               f"{b0 - a0:.3f}", "-i", meta["path"], "-vf", f"{crop},{scale},fps={FPS},format=yuv420p",
               "-c:a", "aac", "-b:a", "192k", "-ar", "48000", *render.encoder_args("14M", "18M"), "-movflags", "+faststart",
               str(tmp)]
        render.run(cmd, ctx, b0 - a0, "Готовлю кадр", (frac[0], frac[1]))
        tmp.replace(out)
    if not out.exists():
        sb = {**s, **BASE_OFF, "bitrate": "high"}
        pipeline.render_clip(meta, None, {"start": a0, "end": b0, "peak": m.get("peak", m["start"])}, sb, mode, out, seed,
                             ctx, frac, top_text="", bottom_text="", words_override=[], beats=[], uniq_p={},
                             label="Готовлю кадр")
    return out, a0


CINEMA_FG = (1080, 1350)      # 4:5 — как у топовых эдитов (там 1:1 и 4:5)


def _shot_bounds(src: Path, a: float, b: float) -> list[float]:
    """Смены кадра внутри [a, b] (время источника)."""
    try:
        from . import film
        return [c for c in film.visual(src)["cuts"] if a + 0.3 < c < b - 0.3]
    except Exception:  # noqa: BLE001
        log.debug("shot bounds", exc_info=True)
        return []


def _face_x(src: Path, t: float) -> float | None:
    try:
        from . import facecam
        f = media.frame_at(src, t, 640)
        if f is None:
            return None
        fs = facecam.faces(f)
        if not fs:
            return None
        tot = sum(w * h for (x, y, w, h, sc) in fs)
        return sum((x + w / 2) / f.shape[1] * w * h for (x, y, w, h, sc) in fs) / tot
    except Exception:  # noqa: BLE001
        return None


def _cinema_base(meta: dict, a0: float, b0: float, out: Path, s: dict, ctx, frac) -> None:
    """Кино-кадр для эдитов: без чёрных полос, в каждом плане центр на лице. Если после кропа полос кадр
    высокий (≥1500 px, 4K без полос) — полный 9:16, иначе 4:5 по центру на размытой притемнённой копии."""
    src = Path(meta["path"])
    aw, ah, ax, ay = media.active_area(src)
    if not aw or not ah:
        raise RuntimeError("не удалось прочитать видео")
    full = ah >= 1500
    fw, fh = (W, H) if full else CINEMA_FG
    cw = min(aw, int(ah * fw / fh)) // 2 * 2
    # точка кадра на каждый план
    bounds = [a0] + _shot_bounds(src, a0, b0) + [b0]
    xs = []
    last = 0.5
    for sa, sb in zip(bounds, bounds[1:]):
        fx = _face_x(src, sa + (sb - sa) * 0.45) if sb - sa > 0.35 and len(bounds) < 60 else None
        if fx is None:
            fx = last if sb - sa < 1.0 else 0.5
        fx = max(0.15, min(0.85, fx))
        xs.append((sa - a0, fx))
        last = fx

    def xpx(fx: float) -> int:
        return int(ax + max(0, min(aw - cw, fx * aw - cw / 2)))
    expr = str(xpx(xs[-1][1]))
    for (t0, fx), (t1, _) in reversed(list(zip(xs, xs[1:]))):
        expr = f"if(lt(t\\,{t1:.3f})\\,{xpx(fx)}\\,{expr})"
    enh = bool(s.get("enhance", True))
    scale = render.upscale_scale(fw, fh, fh / max(1, ah), enh)
    fg = f"[0:v]crop={cw}:{ah}:{expr}:{ay},{scale},setsar=1,fps={FPS}"
    if full:
        fc = f"{fg},format=yuv420p[v]"
    else:
        bh = int(H * 0.25)
        fc = (f"{fg}[fg];[0:v]crop={aw}:{ah}:{ax}:{ay},scale=-2:{bh},crop={bh * 9 // 16 // 2 * 2}:{bh},"
              f"gblur=sigma=10,scale={W}:{H},eq=brightness=-0.1:saturation=0.85,setsar=1,fps={FPS}[bg];"
              f"[bg][fg]overlay=0:{(H - fh) // 2},format=yuv420p[v]")
    tmp = out.with_name(out.stem + ".part.mp4")
    cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", f"{a0:.3f}", "-t",
           f"{b0 - a0:.3f}", "-i", meta["path"], "-filter_complex", fc, "-map", "[v]", "-map", "0:a:0?",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000", *render.encoder_args("16M", "22M"), "-movflags", "+faststart",
           str(tmp)]
    render.run(cmd, ctx, b0 - a0, "Готовлю кадр", (frac[0], frac[1]))
    tmp.replace(out)


def _footage_base(meta: dict, a0: float, b0: float, out: Path, s: dict, seed: int, ctx, frac, kind: str) -> None:
    """Подкаст/интервью: видео сверху (кроп вокруг лиц), снизу залипательный футаж из библиотеки.
    Для вставки-реакции (kind="react") наоборот: вебка стримера сверху, фильм снизу."""
    from .. import footage
    ft = None
    if s.get("v_split") and kind != "react":       # пользователь выбрал футаж/анимацию — берём именно её
        from . import anims, pipeline
        ft = pipeline._satisfying(s, seed) or anims.make(s.get("anim", "random"), s, W, H // 2, b0 - a0, seed)
    ft = ft or footage.pick(kind, seed)
    src = Path(meta["path"])
    half = H // 2
    cx = _subject_x(src, a0, b0)
    _, sh0, _ = media.probe_video(src)
    ratio = half / max(1, (sh0 or half))
    enh = bool(s.get("enhance", True))
    # верх: кадр 1080×960 (9:8) вокруг героя
    top = (f"[0:v]crop='min(iw,ih*9/8)':ih:'max(0,min(iw-min(iw,ih*9/8),iw*{cx:.3f}-min(iw,ih*9/8)/2))':0,"
           f"{render.upscale_scale(W, half, ratio * 1.0, enh)},setsar=1,fps={FPS}[top]")
    tmp = out.with_name(out.stem + ".part.mp4")
    cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", f"{a0:.3f}", "-t",
           f"{b0 - a0:.3f}", "-i", str(src)]
    if ft:
        fd = media.duration(str(ft)) or 0.0       # минутные части: старт так, чтобы клип лёг без шва (иначе — с петлёй)
        start = random.Random(seed).uniform(0, max(0.0, fd - (b0 - a0) - 0.5)) if fd > (b0 - a0) + 1 else random.Random(seed).uniform(0, 20)
        cmd += ["-stream_loop", "-1", "-ss", f"{start:.2f}", "-i", str(ft)]
        bot = (f"[1:v]scale={W}:{half}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{half},setsar=1,"
               f"fps={FPS},setpts=PTS-STARTPTS[bot]")
    else:
        bot = f"[0:v]scale={W}:{half}:force_original_aspect_ratio=increase,crop={W}:{half},gblur=sigma=30,setsar=1,fps={FPS}[bot]"
    first, second = ("bot", "top") if kind == "react" else ("top", "bot")
    fc = f"{top};{bot};[{first}][{second}]vstack=inputs=2,format=yuv420p[v]"
    cmd += ["-filter_complex", fc, "-map", "[v]", "-map", "0:a?", "-t", f"{b0 - a0:.3f}", "-c:a", "aac", "-b:a", "192k",
            "-ar", "48000", *render.encoder_args("14M", "18M"), "-movflags", "+faststart", str(tmp)]
    render.run(cmd, ctx, b0 - a0, "Готовлю кадр", (frac[0], frac[1]))
    tmp.replace(out)


def _film_rect(src: Path, a: float, b: float, cam: dict) -> tuple[int, int, int, int]:
    """Где на экране стрима сам фильм (x, y, w, h в пикселях исходника): без чёрных полос и без вебки.
    Вебку закрашиваем и ищем светлое по кадрам отрезка: полоса — то, что тёмное во всех кадрах."""
    import numpy as np
    w0, h0, _ = media.probe_video(src)
    rows = cols = None
    for k in range(8):
        f = media.frame_at(src, a + (b - a) * (k + 0.5) / 8, 480)
        if f is None:
            continue
        g = f.mean(axis=2)
        fh, fw = g.shape
        g[int(cam["y"] * fh):int((cam["y"] + cam["h"]) * fh) + 2, int(cam["x"] * fw):int((cam["x"] + cam["w"]) * fw) + 2] = 0
        if g.mean() < 10:
            continue
        r, c = g.max(axis=1) > 28, g.max(axis=0) > 28
        rows = r if rows is None else rows | r
        cols = c if cols is None else cols | c
    if rows is None or not rows.any() or not cols.any():
        return (0, 0, w0, h0)
    ri, ci = np.where(rows)[0], np.where(cols)[0]
    sy, sx = h0 / len(rows), w0 / len(cols)
    y = int(ri[0] * sy)
    y1 = int((ri[-1] + 1) * sy)
    x = int(ci[0] * sx)
    x1 = int((ci[-1] + 1) * sx)
    y = y + 2 if y > h0 * 0.03 else 0                 # у полос — с запасом, мелочь не режем
    y1 = y1 - 2 if y1 < h0 * 0.97 else h0
    x = x + 2 if x > w0 * 0.03 else 0
    x1 = x1 - 2 if x1 < w0 * 0.97 else w0
    if x1 - x < w0 * 0.4 or y1 - y < h0 * 0.35:
        return (0, 0, w0, h0)
    return (x, y, (x1 - x) // 2 * 2, (y1 - y) // 2 * 2)


def _react_base(meta: dict, a0: float, b0: float, out: Path, s: dict, cam: dict, ctx, frac) -> None:
    """Стример смотрит фильм: сверху вебка целиком (лицо крупно, но не обрезано), снизу фильм без полос
    и без вебки, кроп вокруг героев. Стык ровно посередине — там же стоят субтитры."""
    from . import facecam
    src = Path(meta["path"])
    w0, h0, _ = media.probe_video(src)
    half = H // 2
    enh = bool(s.get("enhance", True))
    # верх: вебка, кроп под 9:8 по центру (немного по бокам, голова целиком)
    cx, cy = int(cam["x"] * w0), int(cam["y"] * h0)
    cw, ch = int(cam["w"] * w0) // 2 * 2, int(cam["h"] * h0) // 2 * 2
    ins = max(2, int(min(cw, ch) * 0.01))             # рамка оверлея не попадает в кадр
    cx, cy, cw, ch = cx + ins, cy + ins, (cw - 2 * ins) // 2 * 2, (ch - 2 * ins) // 2 * 2
    if cw / ch > W / half:
        nw = int(ch * W / half) // 2 * 2
        cx, cw = cx + (cw - nw) // 2, nw
    else:
        nh = int(cw * half / W) // 2 * 2
        cy, ch = cy + int((ch - nh) * 0.3), nh      # лишнее срезаем больше снизу: над головой места мало
    top = (f"[0:v]crop={cw}:{ch}:{cx}:{cy},{render.upscale_scale(W, half, half / max(1, ch), enh)},"
           f"setsar=1,fps={FPS}[top]")
    # низ: фильм без вебки, кроп 9:8 во всю высоту фильма вокруг лиц
    fx, fy, fw, fh = _film_rect(src, a0, b0, cam)
    camx1, camy1 = int((cam["x"] + cam["w"]) * w0), int((cam["y"] + cam["h"]) * h0)
    bw = min(fw, int(fh * W / half)) // 2 * 2
    lo, hi = fx, fx + fw - bw
    if camy1 > fy + fh * 0.15 and cam["x"] < 0.5 and camx1 <= fx + fw - bw:
        lo = max(lo, camx1)                           # вебка слева сверху — не берём её в кадр фильма
    elif camy1 > fy + fh * 0.15 and cam["x"] >= 0.5 and int(cam["x"] * w0) - bw >= fx:
        hi = min(hi, int(cam["x"] * w0) - bw)
    xs = []
    for k in range(1, 6):
        f = media.frame_at(src, a0 + (b0 - a0) * k / 6, 640)
        if f is None:
            continue
        sc = w0 / f.shape[1]
        for (x, y, w, h, _) in facecam.faces(f):
            px, py = (x + w / 2) * sc, (y + h / 2) * sc
            if fx <= px <= fx + fw and fy <= py <= fy + fh and not (px < camx1 and py < camy1 and cam["x"] < 0.5):
                xs.append((px, w * h))
    want = (sum(x * a for x, a in xs) / sum(a for _, a in xs)) if xs else (lo + hi + bw) / 2
    bx = int(max(lo, min(hi, want - bw / 2))) // 2 * 2
    bot = (f"[0:v]crop={bw}:{fh}:{bx}:{fy},{render.upscale_scale(W, half, half / max(1, fh), enh)},"
           f"setsar=1,fps={FPS}[bot]")
    tmp = out.with_name(out.stem + ".part.mp4")
    cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", f"{a0:.3f}", "-t",
           f"{b0 - a0:.3f}", "-i", str(src), "-filter_complex", f"{top};{bot};[top][bot]vstack=inputs=2,format=yuv420p[v]",
           "-map", "[v]", "-map", "0:a:0?", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
           *render.encoder_args("14M", "18M"), "-movflags", "+faststart", str(tmp)]
    render.run(cmd, ctx, b0 - a0, "Готовлю кадр", (frac[0], frac[1]))
    tmp.replace(out)


_CAM_CACHE: dict[str, dict | None] = {}


_STREAM_SRC: set[str] = set()      # источники с категорией «стрим»: вебка там точно есть


def mark_stream(path) -> None:
    _STREAM_SRC.add(str(path))


def _cam_in_corner(cam: dict, stream: bool = False) -> bool:
    """Настоящая вебка стримера стоит у края кадра. Лицо посередине — это сам ролик (подкаст, интервью, фильм):
    иначе клип дублировал лица — крупный кроп сверху и тот же кадр снизу. В записи стрима вебка бывает и сбоку
    по центру высоты (поверх чата, как у Братишкина): там достаточно держаться левой или правой трети."""
    cx, cy = cam["x"] + cam["w"] / 2, cam["y"] + cam["h"] / 2
    if stream:
        return cx < 0.32 or cx > 0.68 or cy < 0.3 or cy > 0.7
    return (cx < 0.32 or cx > 0.68) and (cy < 0.38 or cy > 0.62)


def find_webcam(src: Path, a: float, b: float) -> dict | None:
    """Рамка вебки стримера {x,y,w,h} (доли кадра) или None, если это не стрим с вебкой.
    Вебка стоит на одном месте весь стрим, поэтому ищем её по кадрам из разных мест видео (граница оверлея
    неподвижна, игра вокруг меняется) и запоминаем на источник."""
    try:
        key = f"{src}|{src.stat().st_mtime_ns}"
        if key in _CAM_CACHE:
            return _CAM_CACHE[key]
        from . import facecam
        dur = media.duration(src) or (b + 60)
        ts = [dur * (0.08 + 0.84 * k / 11) for k in range(12)]
        frames = [f for f in (media.frame_at(src, t, 640) for t in ts) if f is not None]
        cam = facecam.find_cam(frames)
        if cam is None:        # редкий случай: вебка только в этом отрезке
            local = [f for f in (media.frame_at(src, a + (b - a) * k / 6, 640) for k in range(1, 6)) if f is not None]
            cam = facecam.find_cam(local)
        if cam and not _cam_in_corner(cam, str(src) in _STREAM_SRC):
            log.info("webcam rejected (not in corner): %s", cam)   # человек на общем плане подкаста — не вебка
            cam = None
        _CAM_CACHE[key] = cam
        return cam
    except Exception:  # noqa: BLE001
        log.debug("find_webcam", exc_info=True)
        return None


def _subject_x(src: Path, a: float, b: float) -> float:
    """Где по горизонтали главный объект (лица) — чтобы вертикальный кадр не резал героя. 0..1, по умолчанию центр."""
    try:
        from . import facecam
        xs = []
        for k in range(1, 6):
            f = media.frame_at(src, a + (b - a) * k / 6, 640)
            if f is None:
                continue
            for (x, y, w, h, sc) in facecam.faces(f):
                xs.append(((x + w / 2) / f.shape[1], w * h))
        if xs:
            tot = sum(w for _, w in xs)
            return max(0.2, min(0.8, sum(x * w for x, w in xs) / tot))
    except Exception:  # noqa: BLE001
        log.debug("subject_x", exc_info=True)
    return 0.5


# --- построение монтажа ---------------------------------------------------------------------------------
def _segments_from_words(words: list[list], a: float, b: float, max_gap: float) -> list[list[float]]:
    """Кусочки [in, out] (время базы) без длинных пауз между словами."""
    segs: list[list[float]] = []
    cur = [a, b]
    ws = [w for w in words if a - 0.2 <= w[0] <= b]
    for w1, w2 in zip(ws, ws[1:]):
        gap = w2[0] - w1[1]
        if gap > max_gap:
            cut_a, cut_b = w1[1] + 0.12, w2[0] - 0.1
            if cut_b - cut_a > 0.25 and cut_a > cur[0] + 0.4:
                segs.append([cur[0], cut_a])
                cur = [cut_b, b]
    segs.append(cur)
    return [sg for sg in segs if sg[1] - sg[0] > 0.3]


def _motion_at(motion: dict | None, a: float, b: float) -> float:
    """Среднее движение в кадре на [a, b] (время источника), 0..~1.5 относительно типичного для видео."""
    if not motion or not len(motion.get("t", [])):
        return 0.0
    import numpy as np
    t = np.asarray(motion["t"], dtype=float)
    m = np.asarray(motion["motion"], dtype=float)
    ref = float(np.percentile(m[m > 0], 85)) if (m > 0).any() else 1.0
    sel = (t > a) & (t <= b)
    return float(m[sel].mean()) / max(ref, 1e-6) if sel.any() else 0.0


def _dialog_segments(words: list[list], a: float, b: float, payoff: float | None, motion: dict | None,
                     offset: float) -> tuple[list[list[float]], float | None]:
    """Эдит по диалогу: реплики подряд без пустых пауз (тихая пауза ужимается до ~0,4 с, пауза с действием —
    до 1,6 с), после развязки — кульминация целиком, звук фильма в ней тише (играет трек).
    Время — база. -> (куски [in, out, vol], начало кульминации)."""
    ws = [w for w in words if a - 0.3 <= w[0] <= (payoff if payoff is not None else b) + 0.05]
    if not ws:
        return [[a, b, 1.0]], None
    start = max(a, ws[0][0] - 0.3)
    talk_end = (payoff if payoff is not None else ws[-1][1]) + 0.3
    segs: list[list[float]] = []
    cur = start
    for w1, w2 in zip(ws, ws[1:]):
        gap = w2[0] - w1[1]
        if gap <= 0.55:
            continue
        act = _motion_at(motion, w1[1] + offset, w2[0] + offset)
        keep = 1.6 if act > 0.8 else 0.4
        if gap <= keep + 0.15:
            continue
        cut_a = w1[1] + keep * 0.55
        cut_b = w2[0] - keep * 0.45
        if cut_a - cur > 0.3:
            segs.append([cur, cut_a, 1.0])
            cur = cut_b
    segs.append([cur, min(talk_end, b), 1.0])
    drop = None
    if payoff is not None and b - talk_end > 1.5:
        drop = talk_end
        segs.append([talk_end, b, 0.35])
    return [sg for sg in segs if sg[1] - sg[0] > 0.25], drop


def tl_duration(edit: dict) -> float:
    return sum(sg["out"] - sg["in"] for sg in edit["segments"])


def src_to_tl(edit: dict, t: float) -> float | None:
    acc = 0.0
    for sg in edit["segments"]:
        if sg["in"] - 1e-6 <= t <= sg["out"] + 1e-6:
            return acc + (t - sg["in"])
        if t < sg["in"]:
            return acc       # в вырезанной паузе — к началу следующего куска
        acc += sg["out"] - sg["in"]
    return None


def _snap_segments(segs: list[list[float]], beats: list[float], snap: float) -> list[list[float]]:
    """Сдвигаем концы кусков так, чтобы склейки на таймлайне попадали в доли музыки."""
    if not beats or len(segs) < 2:
        return segs
    out = [list(s) for s in segs]
    t = 0.0
    for i in range(len(out) - 1):
        t_end = t + out[i][1] - out[i][0]
        near = min(beats, key=lambda b: abs(b - t_end))
        d = near - t_end
        if abs(d) <= snap and out[i][1] - out[i][0] + d > 0.4:
            out[i][1] += d
        t += out[i][1] - out[i][0]
    return out


def _accent(words: list[str]) -> list[int]:
    from .scoring import is_mat
    if len(words) < 2:
        return []
    best, sc = -1, 0.0
    for i, w in enumerate(words):
        core = re.sub(r"[^\w]", "", w)
        v = len(core) * 0.3 + (3 if re.search(r"[!?]", w) else 0) + (2 if is_mat(core) else 0)
        if v > sc and len(core) >= 4:
            best, sc = i, v
    return [best] if best >= 0 else []


def _music_for(category: str, preset_id: str, seed: int, track_id: str | None = None) -> dict | None:
    try:
        from .. import music
    except Exception:  # noqa: BLE001
        return None
    try:
        if track_id:
            return music.get(track_id)
        platform = store().settings().get("montage_platform") or None
        return music.pick("film" if category == "video" else category, platform, preset_id, seed=seed)
    except Exception:  # noqa: BLE001
        log.exception("music pick")
        return None


def _music_beats(track: dict | None, start: float, length: float) -> tuple[list[float], list[float]]:
    if not track:
        return [], []
    try:
        from .. import music
        return list(music.beats(track["id"], start, length)), list(music.strong_beats(track["id"], start, length))
    except Exception:  # noqa: BLE001
        return [], []


def build_edit(*, base: str, offset: float, clip_start: float, clip_end: float, words: list[list], category: str,
               preset_id: str, seed: int, track_id: str | None = None, audio_beats: list[float] | None = None,
               keep: dict | None = None, sfx_events: list[dict] | None = None, hook: dict | None = None,
               payoff_end: float | None = None, motion: dict | None = None, choice: dict | None = None) -> dict:
    """Монтаж по пресету. words — абсолютное время источника. keep — прежний EDIT: ручные блоки сохраняются.
    payoff_end — (эдит по диалогу) конец последней реплики: дальше кульминация, туда ставится дроп трека."""
    p = _resolved(preset_id, category, choice)
    r = random.Random(seed)
    look_id, style_id = r.choice(p.get("pairs") or [["natural", "clean_caps"]])
    if keep and keep.get("look", {}).get("manual"):
        look_id = keep["look"]["id"]
    alt_styles = [pair[1] for pair in p.get("pairs", []) if pair[1] != style_id]
    a, b = clip_start - offset, clip_end - offset            # время базы
    bw = [[w[0] - offset, w[1] - offset, w[2]] for w in words]
    cuts = p.get("cuts") or {}
    dialog = cuts.get("mode") == "dialog"
    sp = float((p.get("uniq") or {}).get("speed", 1.0) or 1.0)
    if payoff_end is None and keep and (keep.get("dialog") or {}).get("payoff_end") is not None:
        payoff_end = keep["dialog"]["payoff_end"] + offset
    drop_base = None            # время базы, где начинается кульминация
    if dialog:
        pe = (payoff_end - offset) if payoff_end is not None else None
        segs, drop_base = _dialog_segments(bw, a, b, pe, motion, offset)
    elif cuts.get("mode") == "beat":
        segs = _segments_from_words(bw, a, b, cuts.get("max_gap", 0.6))
    else:
        segs = [[a, b]]
    if keep and any(sg.get("manual") for sg in keep.get("segments", [])):
        segs = [[sg["in"], sg["out"]] for sg in keep["segments"]]
    mus_cfg = p.get("music") or {}
    track = _music_for(category, preset_id, seed, (keep or {}).get("music", {}).get("track") if keep and keep.get("music", {}).get("manual") else track_id) \
        if mus_cfg.get("auto", True) else None
    est_len = sum(sg[1] - sg[0] for sg in segs)
    m_start = float((track or {}).get("drop") or 0.0)
    beats, strong = _music_beats(track, m_start, est_len + 2)
    drop_tl = None
    if dialog and drop_base is not None:
        drop_tl = sum(min(sg[1], drop_base) - sg[0] for sg in segs if sg[0] < drop_base)
        if track and track.get("drop") is not None:      # видео ускорено в sp раз: на экране drop_tl/sp
            m_start = max(0.0, float(track["drop"]) - drop_tl / sp)
            beats, strong = _music_beats(track, m_start, est_len + 2)
    elif beats:       # музыка начинается ровно на долю
        first = beats[0]
        m_start += first
        beats = [x - first for x in beats if x - first >= 0]
        strong = [x - first for x in strong if x - first >= 0]
    # музыка играет с обычной скоростью, а видео ускорено: доля музыки в момент t звучит на таймлайне в t·speed
    beats = [x * sp for x in beats]
    strong = [x * sp for x in strong]
    if cuts.get("mode") == "beat" and not (keep and any(sg.get("manual") for sg in keep.get("segments", []))):
        segs = _snap_segments(segs, beats, cuts.get("snap", 0.2))
    edit: dict = {"version": 1, "preset": preset_id, "category": category, "src": str(base), "offset": offset,
                  "segments": [{"id": f"v{i}", "in": round(sg[0], 3), "out": round(sg[1], 3), "manual": False,
                                **({"vol": sg[2]} if len(sg) > 2 else {})}
                               for i, sg in enumerate(segs)]}
    if dialog and drop_base is not None:
        edit["dialog"] = {"payoff_end": round(drop_base, 3), "drop_t": round(drop_tl or 0.0, 3)}
    dur = tl_duration(edit)
    mo = p.get("motion") or {}
    # субтитры: время каждого слова — из распознавания речи (подсветка/появление ровно когда слово сказано)
    subs = []
    st0 = subrender.style(style_id)
    smode = subrender.mode_of(st0)
    palette = st0.get("palette") or [None]
    clip_color = palette[seed % len(palette)]
    if smode == "word":
        ph = textmod.phrases([w for w in bw if a - 0.1 <= w[0] <= b], max_chars=30, max_words=4, gap=0.6)
    elif smode == "build":
        ph = textmod.phrases([w for w in bw if a - 0.1 <= w[0] <= b], max_chars=34, max_words=6, gap=0.6)
    else:
        ph = textmod.phrases([w for w in bw if a - 0.1 <= w[0] <= b], max_chars=18, max_words=3)
    for k, pw in enumerate(ph):
        t0 = src_to_tl(edit, pw[0][0])
        t1 = src_to_tl(edit, pw[-1][1])
        if t0 is None or t1 is None:
            continue
        txt = [str(w[2]).strip() for w in pw]
        if smode in ("word", "build"):
            sty = style_id            # один стиль на весь клип — как у топовых нарезчиков
        else:
            sty = style_id if not alt_styles or k % 3 != 2 or preset_id == "static" else alt_styles[k % len(alt_styles)]
        wts = []
        for w in pw:
            w0, w1 = src_to_tl(edit, w[0]), src_to_tl(edit, w[1])
            wts.append([round(w0 if w0 is not None else t0, 3), round(w1 if w1 is not None else t1, 3)])
        sb = {"id": f"s{k}", "t0": round(t0, 3), "t1": round(max(t1 + 0.25, t0 + 0.5), 3), "text": " ".join(txt),
              "style": sty, "accent": [] if smode == "word" else _accent(txt), "words": wts, "manual": False}
        if smode == "word":
            sb["color"] = clip_color
        elif smode == "build":
            sb["color"] = palette[(seed + k) % len(palette)]
            sb["anim"] = r.choice(st0.get("anim") or ["fade"])
        subs.append(sb)
    for i in range(len(subs) - 1):
        subs[i]["t1"] = round(min(subs[i]["t1"], subs[i + 1]["t0"]), 3)
    # эффекты в ритм (без музыки — по пикам звука)
    pts = strong or [t for t in (audio_beats or []) if 0 <= t <= dur]
    fx = []
    if dialog:
        pts = []
        if drop_tl is not None and 0.3 < drop_tl < dur - 0.5:
            if mo.get("flash_first", True):
                fx.append({"type": "flash", "t0": drop_tl, "t1": drop_tl + 0.12, "amount": 0.7})
            fx.append({"type": "glow", "t0": drop_tl, "t1": drop_tl + 0.9, "amount": 0.7})
            after = [x for x in (strong or beats) if drop_tl + 1.5 < x < dur - 0.6]
            for k, x in enumerate(after):
                if mo.get("glow_every") and k % (2 * int(mo["glow_every"])) == 0:
                    fx.append({"type": "glow", "t0": x, "t1": x + mo.get("glow_len", 0.5), "amount": 0.5})
    if pts:
        dz, ds, dg = fx_density(category, "zoom"), fx_density(category, "shake"), fx_density(category, "glow")
        for i, t in enumerate(pts):
            if t < 0.3 or t > dur - 0.3:
                continue
            if mo.get("zoom_every") and i % mo["zoom_every"] == 0 and r.random() < dz:
                fx.append({"type": "zoom", "t0": t - 0.06, "t1": t + mo.get("zoom_len", 0.5), "amount": mo.get("zoom_amount", 0.5)})
            if mo.get("shake_every") and i % mo["shake_every"] == 1 and r.random() < ds:
                fx.append({"type": "shake", "t0": t, "t1": t + mo.get("shake_len", 0.35), "amount": mo.get("shake_amount", 0.5)})
            if mo.get("glow_every") and i % mo["glow_every"] == 0 and r.random() < dg:
                fx.append({"type": "glow", "t0": t, "t1": t + mo.get("glow_len", 0.6), "amount": 0.6})
        if mo.get("flash_first"):
            first = next((t for t in pts if t > 0.5), None)
            if first is not None:
                fx.append({"type": "flash", "t0": first, "t1": first + 0.1, "amount": 0.7})
    # мем-звуки: по явному поводу в речи или по событию в звуке игры (см. sfxlib)
    sfx_cfg = p.get("sfx") or {}
    if sfx_cfg.get("auto") and _sfx_enabled():
        try:
            from .. import sfxlib
            tlw = []
            for w in bw:
                if a - 0.05 <= w[0] <= b:
                    w0, w1 = src_to_tl(edit, w[0]), src_to_tl(edit, w[1])
                    if w0 is not None and w1 is not None:
                        tlw.append([w0, w1, w[2]])
            tle = []
            for ev in sfx_events or []:          # события звука (удар, выкрик, пауза) — время источника
                x = src_to_tl(edit, float(ev["t"]) - offset)
                if x is not None:
                    tle.append({**ev, "t": x})
            fx += sfxlib.plan(tlw, dur, sfx_cfg, seed, [t for t in (audio_beats or []) if 0 <= t <= dur], tle)
        except Exception:  # noqa: BLE001
            log.exception("sfx plan")
    fx = [{"id": f"f{i}", **{k: (round(v, 3) if isinstance(v, float) else v) for k, v in f.items()}, "manual": False}
          for i, f in enumerate(sorted(fx, key=lambda x: x["t0"]))]
    uq = p.get("uniq") or {}
    lk = {"id": look_id, **{k: v for k, v in looks().get(look_id, {}).items() if k != "name"}, "manual": False}
    edit.update({
        "subs": subs, "fx": fx,
        "music": {"track": (track or {}).get("id"), "title": (track or {}).get("title", ""), "start": round(m_start, 3),
                  "volume": mus_cfg.get("volume", 0.45), "duck": mus_cfg.get("duck", 0.55),
                  "fade_in": mus_cfg.get("fade_in", 0.3), "fade_out": mus_cfg.get("fade_out", 0.8), "manual": False,
                  **({"boost_at": round(drop_tl, 3), "boost": mus_cfg.get("drop_boost", 1.6)} if drop_tl else {})},
        "orig_volume": p.get("orig_volume", 1.0), "look": lk, "mirror": bool(uq.get("mirror")),
        "sub_cy": 1290 if p.get("frame") == "stack" else (H // 2 + 18 if p.get("frame") == "react" else int(H * float(p.get("sub_y", 0.48)))),
        "censor": bool(p.get("censor", False)),
        "zoom_base": mo.get("zoom_base", 1.0), "push_in": mo.get("push_in", 0.0),
        "speed": uq.get("speed", 1.0),
        "beats": [round(x, 3) for x in beats if x <= dur + 0.5],
    })
    # надпись-хук сверху: у стримера (вебка+игра) кадр уезжает вниз на HOOK_SHIFT, надпись стоит в освободившейся
    # полосе под шапкой приложения; внизу уходит размытая полоса, которую всё равно закрывают подпись и кнопки
    if hook is not None and p.get("hook", True):        # даже пустой: надпись можно дописать в монтажке
        edit["hook"] = {"text": hook.get("text", ""), "accent_words": int(hook.get("accent_words", 0)),
                        "shift": HOOK_SHIFT, "manual": False}
    if keep and (keep.get("hook") or {}).get("manual"):
        edit["hook"] = keep["hook"]
    if keep:      # ручные субтитры/эффекты/музыка/настройки остаются
        edit["subs"] = [x for x in edit["subs"] if not any(_overlap(x, k) for k in keep.get("subs", []) if k.get("manual"))] + \
            [k for k in keep.get("subs", []) if k.get("manual")]
        edit["subs"].sort(key=lambda x: x["t0"])
        edit["fx"] = edit["fx"] + [k for k in keep.get("fx", []) if k.get("manual")]
        if keep.get("music", {}).get("manual"):
            edit["music"] = keep["music"]
        for k in ("orig_volume", "mirror", "zoom_base", "speed"):
            if keep.get("manual_" + k):
                edit[k] = keep[k]
                edit["manual_" + k] = True
    return edit


def _sfx_enabled() -> bool:
    try:
        return bool(store().settings().get("sfx_auto", True))
    except Exception:  # noqa: BLE001
        return True


def _overlap(x: dict, y: dict) -> bool:
    return x["t0"] < y["t1"] and y["t0"] < x["t1"]


def manual_parts(edit: dict) -> list[str]:
    out = []
    if any(x.get("manual") for x in edit.get("subs", [])):
        out.append("субтитры")
    if any(x.get("manual") for x in edit.get("fx", [])):
        out.append("эффекты")
    if any(x.get("manual") for x in edit.get("segments", [])):
        out.append("склейки")
    if edit.get("music", {}).get("manual"):
        out.append("музыка")
    return out


def sub_y_for(p: dict, meta: dict, m: dict, s: dict, mode: str) -> int:
    """Где стоят субтитры. Стример (вебка сверху): прямо на стыке вебки и игры — как у топовых нарезок,
    не закрывают ни лицо, ни игру. Футаж снизу: на стыке половин. Иначе — по пресету."""
    frame = p.get("frame", "fit")
    if frame == "stack" and s.get("stack_cam", True):
        try:
            if find_webcam(Path(meta["path"]), max(0.0, m["start"] - PAD), m["end"] + PAD):
                from . import layout
                return int(layout.stack_boxes(s, 16 / 9)["h"]) - 14
        except Exception:  # noqa: BLE001
            log.debug("seam", exc_info=True)
        return int(H * 0.62)
    if frame == "react":
        return H // 2 + 18          # как в эталоне: слово чуть ниже стыка, лицо стримера открыто
    if frame == "footage":
        return H // 2
    return int(H * float(p.get("sub_y", 0.48)))


# --- рендер ----------------------------------------------------------------------------------------
HOOK_SHIFT = 360           # на сколько опускается кадр, чтобы сверху встало название (под шапкой TikTok)
def _expr_windows(items: list[dict], speed: float) -> str:
    return "+".join(f"between(t,{i['t0'] / speed:.3f},{i['t1'] / speed:.3f})" for i in items) or "0"


def _look_filters(lk: dict) -> list[str]:
    f = []
    f.append(f"eq=saturation={lk.get('saturation', 1):.3f}:contrast={lk.get('contrast', 1):.3f}:"
             f"brightness={lk.get('brightness', 0):.3f}:gamma={lk.get('gamma', 1):.3f}")
    if lk.get("curve"):         # кривая: глубокие тени и мягкие света, как у эдитов
        f.append("curves=all='" + " ".join(f"{a:.2f}/{b:.2f}" for a, b in lk["curve"]) + "'")
    bal = {k: v for k, v in (lk.get("balance") or {}).items() if v}
    if bal:
        f.append("colorbalance=" + ":".join(f"{k}={v:.3f}" for k, v in bal.items()))
    if lk.get("smooth"):        # сглаживание: убираем шум до резкости, иначе резкость его усилит
        sm = float(lk["smooth"])
        f.append(f"hqdn3d={1.5 * sm:.2f}:{1.2 * sm:.2f}:{4 * sm:.2f}:{4 * sm:.2f}")
    if lk.get("clarity"):
        f.append(f"unsharp=13:13:{0.9 * lk['clarity']:.2f}:13:13:0")
    if lk.get("sharpen"):
        f.append(f"unsharp=5:5:{min(1.6, lk['sharpen']):.2f}:5:5:0")
    if lk.get("vignette"):
        ang = 0.2 + 0.5 * lk["vignette"]
        f.append(f"vignette=angle={ang:.3f}")
    return f


def render_edit(edit: dict, out: Path, s: dict | None = None, ctx=None, frac=(0.0, 1.0), label="Монтирую",
                uniq_p: dict | None = None) -> Path:
    from . import uniq as uqm
    s = s or store().settings()
    base = Path(edit["src"])
    speed = float(edit.get("speed") or 1.0)
    segs = edit["segments"]
    tl = tl_duration(edit)
    dur = tl / speed
    up = dict(uniq_p or {})
    up.pop("speed", None)
    inputs: list[list[str]] = [["-i", str(base)]]
    ch: list[str] = []
    has_a = media.has_audio(base)
    k = len(segs)
    if k > 1:
        ch.append(f"[0:v]split={k}" + "".join(f"[vs{i}]" for i in range(k)))
        if has_a:
            ch.append(f"[0:a]asplit={k}" + "".join(f"[as{i}]" for i in range(k)))
        cat = ""
        for i, sg in enumerate(segs):
            ch.append(f"[vs{i}]trim=start={sg['in']:.3f}:end={sg['out']:.3f},setpts=PTS-STARTPTS[v{i}]")
            if has_a:
                vol = f",volume={float(sg['vol']):.3f}" if sg.get("vol") is not None and abs(float(sg["vol"]) - 1) > 1e-3 else ""
                ch.append(f"[as{i}]atrim=start={sg['in']:.3f}:end={sg['out']:.3f},asetpts=PTS-STARTPTS{vol}[a{i}]")
            cat += f"[v{i}]" + (f"[a{i}]" if has_a else "")
        ch.append(f"{cat}concat=n={k}:v=1:a={1 if has_a else 0}[vc]" + ("[ac]" if has_a else ""))
    else:
        sg = segs[0]
        ch.append(f"[0:v]trim=start={sg['in']:.3f}:end={sg['out']:.3f},setpts=PTS-STARTPTS[vc]")
        if has_a:
            ch.append(f"[0:a]atrim=start={sg['in']:.3f}:end={sg['out']:.3f},asetpts=PTS-STARTPTS[ac]")
    # картинка
    v = [f"setpts=PTS/{speed:.5f}", f"fps={FPS}", "format=yuv420p"]
    if edit.get("mirror"):
        v.append("hflip")
    zb, push = float(edit.get("zoom_base", 1.0)), float(edit.get("push_in", 0.0))
    zooms = [f for f in edit.get("fx", []) if f["type"] == "zoom"]
    shakes = [f for f in edit.get("fx", []) if f["type"] == "shake"]
    if zb > 1.001 or push or zooms or shakes:
        zt = [f"{zb:.3f}", f"{push:.3f}*it/{max(dur, 0.1):.3f}"]
        for f in zooms:
            a0, a1 = f["t0"] / speed, f["t1"] / speed
            pk = a0 + min(0.14, (a1 - a0) / 3)
            amp = 0.05 + 0.13 * float(f.get("amount", 0.5))
            zt.append(f"{amp:.3f}*(between(it,{a0:.3f},{pk:.3f})*(it-{a0:.3f})/{max(0.01, pk - a0):.3f}"
                      f"+between(it,{pk:.3f},{a1:.3f})*(1-(it-{pk:.3f})/{max(0.01, a1 - pk):.3f}))")
        xs, ys = [], []
        for f in shakes:
            a0, a1 = f["t0"] / speed, f["t1"] / speed
            amp = 8 + 26 * float(f.get("amount", 0.5))
            xs.append(f"{amp:.0f}*sin(it*73)*between(it,{a0:.3f},{a1:.3f})")
            ys.append(f"{amp * 0.7:.0f}*cos(it*57)*between(it,{a0:.3f},{a1:.3f})")
        if shakes:
            zt[0] = f"{max(zb, 1.05):.3f}"
        x = "iw/2-(iw/zoom/2)" + "".join("+" + e for e in xs)
        y = "ih/2-(ih/zoom/2)" + "".join("+" + e for e in ys)
        v.append(f"zoompan=z='{'+'.join(zt)}':x='{x}':y='{y}':d=1:s={W}x{H}:fps={FPS}")
    lk = edit.get("look") or {}
    v += _look_filters(lk)
    ch.append(f"[vc]{','.join(v)}[vl]")
    cur = "vl"
    hk = edit.get("hook") or {}
    shift = int(hk.get("shift") or 0) if hk.get("text") else 0
    if shift:   # кадр вниз; сверху — размытое и притемнённое продолжение нижней полосы
        ch.append(f"[vl]split=2[hm][hb]")
        ch.append(f"[hb]crop={W}:{shift}:0:{H - shift},gblur=sigma=24,eq=brightness=-0.18:saturation=0.8[htop]")
        ch.append(f"[hm]crop={W}:{H - shift}:0:0[hmain]")
        ch.append("[htop][hmain]vstack=inputs=2,format=yuv420p[vsh]")
        cur = "vsh"
    glows = [f for f in edit.get("fx", []) if f["type"] == "glow"]
    bloom = float(lk.get("bloom", 0) or 0)
    if bloom > 0.01 or glows:
        # свечение светлых участков: размытая копия ярких мест, сложенная «экраном»
        ch.append(f"[{cur}]format=gbrp,split=2[bl0][bl1]")
        ch.append("[bl1]scale=270:480,curves=all='0/0 0.7/0.02 0.92/0.55 1/1',gblur=sigma=9,scale=1080:1920,format=gbrp[blm]")
        if glows:
            ch.append("[blm]split=2[blmA][blmB]")
            ch.append(f"[bl0][blmA]blend=all_mode=screen:all_opacity={min(0.45, bloom * 0.5):.3f}[bb]")
            ch.append(f"[bb][blmB]blend=all_mode=screen:all_opacity=0.55:enable='{_expr_windows(glows, speed)}',format=yuv420p[bg]")
            cur = "bg"
        else:
            ch.append(f"[bl0][blm]blend=all_mode=screen:all_opacity={min(0.45, bloom * 0.5):.3f},format=yuv420p[bb]")
            cur = "bb"
    post = []
    if lk.get("grain"):
        post.append(f"noise=alls={int(lk['grain'])}:allf=t")
    flashes = [f for f in edit.get("fx", []) if f["type"] == "flash"]
    if flashes:
        post.append(f"drawbox=x=0:y=0:w=iw:h=ih:color=white@0.6:t=fill:enable='{_expr_windows(flashes, speed)}'")
    if post:
        ch.append(f"[{cur}]{','.join(post)}[vp]")
        cur = "vp"
    work = paths.TEMP / f"m_{out.stem}_{uuid.uuid4().hex[:6]}"
    cy = edit.get("sub_cy")
    if shift and cy is not None:        # субтитры едут вместе с кадром
        cy = int(cy) + shift
    track = subrender.build_track(work, dur, edit.get("subs", []), speed, cy=cy,
                                  do_censor=bool(edit.get("censor") or s.get("censor")))
    if track:
        track, ty = track
        idx = len(inputs)
        inputs.append(["-f", "concat", "-safe", "0", "-i", str(track)])
        ch.append(f"[{idx}:v]format=rgba,fps={FPS},setpts=PTS-STARTPTS[txt]")
        ch.append(f"[{cur}][txt]overlay=0:{ty}:eof_action=repeat[vt]")
        cur = "vt"
    if hk.get("text"):
        hp = textmod.hook_png(hk["text"], work / "hook.png", accent_words=int(hk.get("accent_words", 0)))
        if hp:
            idx = len(inputs)
            inputs.append(["-loop", "1", "-t", f"{dur:.3f}", "-i", str(hp[0])])
            ch.append(f"[{idx}:v]format=rgba,fade=t=in:st=0:d=0.25:alpha=1[hk]")
            ch.append(f"[{cur}][hk]overlay=0:{hp[1]}:shortest=1[vh]")
            cur = "vh"
    ch.append(f"[{cur}]format=yuv420p[vout]")
    # звук
    amap = []
    mus = edit.get("music") or {}
    mfile = None
    if mus.get("track"):
        try:
            from .. import music
            t = music.get(mus["track"])
            mfile = t and t.get("file") and Path(t["file"]) if t else None
            if mfile and not Path(mfile).exists():
                mfile = None
        except Exception:  # noqa: BLE001
            mfile = None
    sfx = []
    for f in edit.get("fx", []):
        if f.get("type") == "sfx":
            try:
                from .. import sfxlib
                au = sfxlib.audio_for(f)
            except Exception:  # noqa: BLE001
                au = None
            if au and f["t0"] / speed < dur - 0.05:
                sfx.append((f, *au))
    if sfx and not has_a and not mfile:      # звуки есть, а дорожки нет — подложим тишину
        idx = len(inputs)
        inputs.append(["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo"])
        ch.append(f"[{idx}:a]anull[ac]")
        has_a = True
    if has_a or mfile:
        parts = []
        if has_a:
            af = ["asetpts=PTS-STARTPTS", "aresample=48000", *uqm.audio_filters({**up, "speed": speed}),
                  f"volume={float(edit.get('orig_volume', 1.0)):.3f}"]
            parts.append(f"[ac]{','.join(af)}[ao]")
        if mfile:
            idx = len(inputs)
            inputs.append(["-ss", f"{float(mus.get('start', 0)):.3f}", "-i", str(mfile)])
            fo = max(0.0, dur - float(mus.get("fade_out", 0.8)))
            boost = ""
            if mus.get("boost_at") and float(mus.get("boost", 1)) > 1.01:     # кульминация: трек раскрывается
                bt = float(mus["boost_at"]) / speed
                boost = f"volume='1+{float(mus['boost']) - 1:.3f}*min(1,max(0,(t-{bt - 0.25:.3f})/0.25))':eval=frame,"
            parts.append(f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={dur + 0.1:.3f},"
                         f"volume={float(mus.get('volume', 0.45)):.3f},{boost}afade=t=in:d={float(mus.get('fade_in', 0.3)):.2f},"
                         f"afade=t=out:st={fo:.2f}:d={float(mus.get('fade_out', 0.8)):.2f}[mu]")
            if has_a and float(mus.get("duck", 0)) > 0.01:
                ratio = 1 + 14 * float(mus["duck"])
                parts.append("[ao]asplit=2[ao1][ao2]")
                parts.append(f"[mu][ao2]sidechaincompress=threshold=0.025:ratio={ratio:.1f}:attack=15:release=380[md]")
                parts.append("[ao1][md]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95,loudnorm=I=-14:TP=-1.2:LRA=11,aresample=48000[aout]")
            elif has_a:
                parts.append("[ao][mu]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95,loudnorm=I=-14:TP=-1.2:LRA=11,aresample=48000[aout]")
            else:
                parts.append("[mu]loudnorm=I=-14:TP=-1.2:LRA=11,aresample=48000[aout]")
        else:
            parts.append("[ao]loudnorm=I=-14:TP=-1.2:LRA=11,aresample=48000[aout]")
        if sfx:
            parts[-1] = parts[-1].rsplit("[aout]", 1)[0] + "[amain]"
            labels = ["[amain]"]
            for j, (f, file, ln, vol) in enumerate(sfx):
                idx = len(inputs)
                inputs.append(["-i", str(file)])
                ms = int(round(f["t0"] / speed * 1000))
                fo = max(0.0, ln - 0.08)
                parts.append(f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={ln:.3f},"
                             f"afade=t=out:st={fo:.3f}:d=0.08,volume={vol:.3f},adelay={ms}|{ms}[sx{j}]")
                labels.append(f"[sx{j}]")
            parts.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:normalize=0,alimiter=limit=0.95,loudnorm=I=-14:TP=-1.2:LRA=11,aresample=48000[aout]")
        ch.append(";".join(parts))
        amap = ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    for i in inputs:
        cmd += i
    vb, vmax = render.BITRATES.get(s.get("bitrate", "high"), render.BITRATES["high"])
    cmd += ["-filter_complex", ";".join(ch), "-map", "[vout]", *amap, "-t", f"{dur:.3f}",
            *render.encoder_args(uqm.scale_bitrate(vb, up), uqm.scale_bitrate(vmax, up)),
            "-pix_fmt", "yuv420p", "-r", str(FPS), "-movflags", "+faststart", "-tag:v", "avc1", *uqm.output_args(up)]
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part.mp4")
    for attempt in range(2):
        try:
            render.run(cmd + [str(tmp)], ctx, dur, label, frac)
            break
        except render.HwEncoderFailed:
            if attempt:
                raise
            ei = cmd.index("-c:v")
            cmd = cmd[:ei] + render.encoder_args(vb) + cmd[cmd.index("-pix_fmt"):]
    tmp.replace(out)
    shutil.rmtree(work, ignore_errors=True)
    return out


# --- из пайплайна ---------------------------------------------------------------------------------
def make(meta: dict, tr, m: dict, s: dict, mode: str, out: Path, seed: int, ctx, frac, category: str,
         preset_id: str | None = None, sig=None, words=None, hook: dict | None = None) -> dict:
    """Клип через монтаж. -> info для produce(): edit, montage-метаданные, words."""
    from . import dopamine, transcribe, uniq as uqm
    if category == "stream":
        mark_stream(meta["path"])
    preset_id = preset_id or preset_for(category, s)
    f0, f1 = frac
    mid = f0 + (f1 - f0) * 0.55
    rp = _resolved(preset_id, category)
    choice = user_choice(s, mode, rp)
    if choice:
        rp = _resolved(preset_id, category, choice)
        log.info("выбор пользователя сильнее пресета %s: %s", preset_id, choice)
    base, offset = make_base(meta, m, s, mode, seed, ctx, (f0, mid), rp.get("frame", "fit"), rp.get("footage", "gameplay"))
    words = words if words is not None else (transcribe.words_in(tr, m["start"] - PAD, m["end"] + PAD) if tr else [])
    ab = []
    if sig is not None:
        ab = [bt["t"] for bt in dopamine.beats(sig, None, None, m["start"], m["end"], max_n=6)]
    evs = []
    if sig is not None and (rp.get("sfx") or {}).get("auto"):
        try:
            from .. import sfxlib
            evs = sfxlib.events(sig, m["start"], m["end"], words)
        except Exception:  # noqa: BLE001
            log.exception("sfx events")
    motion = None
    if (rp.get("cuts") or {}).get("mode") == "dialog":
        try:
            from . import film
            motion = film.visual(Path(meta["path"]))
        except Exception:  # noqa: BLE001
            log.debug("visual", exc_info=True)
    edit = build_edit(base=str(base), offset=offset, clip_start=m["start"], clip_end=m["end"], words=words,
                      category=category, preset_id=preset_id, seed=seed, audio_beats=ab, sfx_events=evs,
                      hook=_hook_ctx(hook, rp, meta, m, s), payoff_end=m.get("payoff_end"), motion=motion, choice=choice)
    edit["sub_cy"] = sub_y_for(rp, meta, m, s, mode)
    edit["plan"] = {"frame": rp.get("frame", "fit"), "footage": bool(rp.get("frame") == "footage"),
                    "user_footage": bool(choice.get("user_footage")), "anim": s.get("anim", ""),
                    "preset": preset_id}
    up = uqm.params(uqm.levels_of(s), seed)
    render_edit(edit, out, s, ctx, (mid, f1), "Монтирую клип", up)
    record(category, "auto", preset_id)
    return {"edit": edit, "uniq": up, "montage": {"preset": preset_id, "category": category,
                                                  "preset_name": presets().get(preset_id, {}).get("name", preset_id)}}


def _hook_ctx(hook: dict | None, p: dict, meta: dict, m: dict, s: dict) -> dict | None:
    """Стоит ли кадр «вебка сверху, игра снизу» (тогда кадр сдвигается под надпись)."""
    if hook is None:
        return None
    stack = False
    if p.get("frame") == "stack" and s.get("stack_cam", True):
        try:
            stack = bool(find_webcam(Path(meta["path"]), max(0.0, m["start"] - PAD), m["end"] + PAD))
        except Exception:  # noqa: BLE001
            stack = False
    return {**hook, "stack": stack}


def rerender(clip: dict, edit: dict) -> dict:
    """Перемонтировать клип по EDIT (сохранить таймлайн / другой пресет)."""
    out = Path(clip["file"])
    tmp = out.with_name(out.stem + ".edit.mp4")
    render_edit(edit, tmp, None, None, (0.0, 1.0), "Монтирую", clip.get("uniq") or {})
    tmp.replace(out)
    if clip.get("thumb"):
        render.thumb(out, min(1.5, max(0.3, tl_duration(edit) / 3)), Path(clip["thumb"]))
    return clip


def ensure_base(clip: dict) -> str | None:
    """База для старых клипов, где монтажа ещё не было: собираем её из исходника."""
    from . import editor
    if clip.get("edit") and Path(clip["edit"]["src"]).exists():
        return clip["edit"]["src"]
    if not Path(clip.get("src") or "").exists():
        return None
    s = editor._settings_for(clip, clip.get("mode") or "twitch")
    meta = {"path": clip["src"], "title": clip.get("src_title", ""), "duration": media.duration(clip["src"])}
    base, _ = make_base(meta, {"start": clip["start"], "end": clip["end"], "peak": clip.get("peak")}, s,
                        "twitch" if clip.get("mode") == "twitch" else "video", clip.get("seed", 1))
    return str(base)


# --- для таймлайн-редактора -------------------------------------------------------------------------
def proxy(base: Path) -> Path:
    """Лёгкая копия базы 540×960 для превью в редакторе."""
    out = paths.CACHE / "montage_proxy" / (hashlib.md5(str(base).encode()).hexdigest()[:16] + ".mp4")
    if out.exists() and out.stat().st_mtime >= base.stat().st_mtime:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    media.ffmpeg("-i", str(base), "-vf", "scale=540:960", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                 "-g", "15", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out))
    return out


def waveform(base: Path, step: float = 0.02) -> list[float]:
    import subprocess

    import numpy as np
    cache = paths.CACHE / "montage_proxy" / (hashlib.md5(str(base).encode()).hexdigest()[:16] + ".wave.json")
    if cache.exists() and cache.stat().st_mtime >= base.stat().st_mtime:
        return json.loads(cache.read_text(encoding="utf-8"))
    if not media.has_audio(base):
        return []
    r = subprocess.run([paths.FFMPEG, "-v", "error", "-i", str(base), "-ac", "1", "-ar", "8000", "-f", "f32le", "-"],
                       capture_output=True, timeout=120)
    x = np.abs(np.frombuffer(r.stdout, dtype=np.float32))
    per = int(8000 * step)
    n = len(x) // per
    if not n:
        return []
    pk = x[: n * per].reshape(n, per).max(axis=1)
    pk = (pk / (np.percentile(pk, 99) + 1e-6)).clip(0, 1)
    out = [round(float(v), 3) for v in pk]
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(out), encoding="utf-8")
    return out


def sanitize(edit: dict, base_len: float | None = None) -> dict:
    """Проверка того, что прислал редактор: порядок, границы, числа."""
    e = json.loads(json.dumps(edit))
    segs = []
    for i, sg in enumerate(e.get("segments") or []):
        a, b = float(sg["in"]), float(sg["out"])
        if base_len:
            a, b = max(0.0, a), min(base_len, b)
        if b - a >= 0.2:
            seg = {**sg, "id": sg.get("id") or f"v{i}", "in": round(a, 3), "out": round(b, 3)}
            if sg.get("vol") is not None:
                seg["vol"] = max(0.0, min(2.0, float(sg["vol"])))
            segs.append(seg)
    if not segs:
        raise ValueError("В монтаже не осталось видео")
    e["segments"] = segs
    tl = tl_duration(e)
    e["subs"] = sorted([{**x, "t0": max(0.0, float(x["t0"])), "t1": min(tl, float(x["t1"]))} for x in e.get("subs") or []
                        if float(x["t1"]) > float(x["t0"]) + 0.05 and (x.get("text") or "").strip()], key=lambda x: x["t0"])
    e["fx"] = [{**x, "t0": max(0.0, float(x["t0"])), "t1": min(tl, float(x["t1"]))} for x in e.get("fx") or []
               if x.get("type") in ("zoom", "shake", "flash", "glow", "sfx") and float(x["t1"]) > float(x["t0"])
               and (x.get("type") != "sfx" or x.get("sound"))]
    e["speed"] = max(0.8, min(1.2, float(e.get("speed") or 1.0)))
    e["zoom_base"] = max(1.0, min(1.2, float(e.get("zoom_base") or 1.0)))
    e["orig_volume"] = max(0.0, min(2.0, float(e.get("orig_volume", 1.0))))
    if isinstance(e.get("hook"), dict):
        h = e["hook"]
        e["hook"] = {"text": re.sub(r"\s+", " ", str(h.get("text") or "")).strip()[:48],
                     "accent_words": max(0, min(4, int(h.get("accent_words") or 0))),
                     "shift": HOOK_SHIFT if int(h.get("shift") or 0) else 0, "manual": bool(h.get("manual"))}
    else:
        e.pop("hook", None)
    return e
