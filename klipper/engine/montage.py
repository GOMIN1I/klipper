"""Монтаж шортса по пресету (klipper/montage/*.json): Epic edit, Склейка с музыкой, Статичный.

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
DEFAULT_FOR = {"film": "epic", "series": "epic", "game": "epic", "stream": "streamer", "video": "streamer"}
CATEGORY_NAMES = {"film": "Фильм", "series": "Сериал", "game": "Игра", "stream": "Стрим", "video": "Видео"}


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


def _resolved(preset_id: str, category: str) -> dict:
    p = presets().get(preset_id) or presets()["music_cut"]
    over = (p.get("by_category") or {}).get(category) or {}
    out = json.loads(json.dumps(p))
    for k, v in over.items():
        out[k] = {**out.get(k, {}), **v} if isinstance(v, dict) and isinstance(out.get(k), dict) else v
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


def preset_for(category: str) -> str:
    forced = store().settings().get("montage_force") or ""
    if forced and forced in presets():
        return forced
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
def category_of(mode: str, job: dict | None = None, extra_meta: dict | None = None) -> str:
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
    return "stream" if mode == "twitch" else "video"


# --- база ---------------------------------------------------------------------------------------------
BASE_OFF = {"subtitles": False, "v_subtitles": False, "top_mode": "off", "v_top_mode": "off", "uq_profile": "off",
            "dp_punch": False, "dp_shake": False, "dp_flash": False, "dp_emoji": False, "dp_sfx": False, "dp_hook": False,
            "fx_hue": False, "fx_zoom": False, "fx_tilt": False, "fx_grain": False, "fx_vignette": False,
            "fx_sharpen": False, "fx_border": False, "fx_progress": False, "fx_particles": "off",
            "v_fx_hue": False, "v_fx_zoom": False, "v_fx_tilt": False, "v_fx_grain": False, "v_fx_vignette": False,
            "v_fx_sharpen": False, "v_fx_border": False, "v_fx_progress": False, "v_fx_particles": "off"}


def make_base(meta: dict, m: dict, s: dict, mode: str, seed: int, ctx=None, frac=(0.0, 1.0),
              frame: str = "fit") -> tuple[Path, float]:
    """-> (путь базы, время источника, с которого она начинается).
    frame="fill" — кадр заполняется целиком (фильмы, игры, интервью), иначе раскладка из настроек (вебка, фон)."""
    from . import pipeline
    dur = meta.get("duration") or media.duration(meta["path"]) or (m["end"] + PAD)
    a0 = max(0.0, m["start"] - PAD)
    b0 = min(dur, m["end"] + PAD)
    fill = frame in ("fill", "stack") and mode != "twitch"        # нет вебки → кроп 9:16 вокруг героя
    stack = frame == "stack" and s.get("stack_cam", True)         # стример: вебка сверху, игра под ней
    key = hashlib.md5(f"{meta['path']}|{a0:.2f}|{b0:.2f}|{mode}|{seed}|{s.get('frame')}|{s.get('v_split')}|{fill}|{int(bool(stack))}".encode()).hexdigest()[:16]
    BASE_DIR.mkdir(parents=True, exist_ok=True)
    out = BASE_DIR / f"base_{key}.mp4"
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
        tmp = out.with_name(out.stem + ".part.mp4")
        cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", f"{a0:.3f}", "-t",
               f"{b0 - a0:.3f}", "-i", meta["path"], "-vf", f"{crop},scale={W}:{H}:flags=lanczos,fps={FPS},format=yuv420p",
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


_CAM_CACHE: dict[str, dict | None] = {}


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
               keep: dict | None = None) -> dict:
    """Монтаж по пресету. words — абсолютное время источника. keep — прежний EDIT: ручные блоки сохраняются."""
    p = _resolved(preset_id, category)
    r = random.Random(seed)
    look_id, style_id = r.choice(p.get("pairs") or [["natural", "clean_caps"]])
    if keep and keep.get("look", {}).get("manual"):
        look_id = keep["look"]["id"]
    alt_styles = [pair[1] for pair in p.get("pairs", []) if pair[1] != style_id]
    a, b = clip_start - offset, clip_end - offset            # время базы
    bw = [[w[0] - offset, w[1] - offset, w[2]] for w in words]
    cuts = p.get("cuts") or {}
    segs = _segments_from_words(bw, a, b, cuts.get("max_gap", 0.6)) if cuts.get("mode") == "beat" else [[a, b]]
    if keep and any(sg.get("manual") for sg in keep.get("segments", [])):
        segs = [[sg["in"], sg["out"]] for sg in keep["segments"]]
    mus_cfg = p.get("music") or {}
    track = _music_for(category, preset_id, seed, (keep or {}).get("music", {}).get("track") if keep and keep.get("music", {}).get("manual") else track_id) \
        if mus_cfg.get("auto", True) else None
    est_len = sum(sg[1] - sg[0] for sg in segs)
    m_start = float((track or {}).get("drop") or 0.0)
    beats, strong = _music_beats(track, m_start, est_len + 2)
    if beats:       # музыка начинается ровно на долю
        first = beats[0]
        m_start += first
        beats = [x - first for x in beats if x - first >= 0]
        strong = [x - first for x in strong if x - first >= 0]
    # музыка играет с обычной скоростью, а видео ускорено: доля музыки в момент t звучит на таймлайне в t·speed
    sp = float((p.get("uniq") or {}).get("speed", 1.0) or 1.0)
    beats = [x * sp for x in beats]
    strong = [x * sp for x in strong]
    if cuts.get("mode") == "beat" and not (keep and any(sg.get("manual") for sg in keep.get("segments", []))):
        segs = _snap_segments(segs, beats, cuts.get("snap", 0.2))
    edit: dict = {"version": 1, "preset": preset_id, "category": category, "src": str(base), "offset": offset,
                  "segments": [{"id": f"v{i}", "in": round(sg[0], 3), "out": round(sg[1], 3), "manual": False}
                               for i, sg in enumerate(segs)]}
    dur = tl_duration(edit)
    # субтитры
    subs = []
    ph = textmod.phrases([w for w in bw if a - 0.1 <= w[0] <= b], max_chars=18, max_words=3)
    for k, pw in enumerate(ph):
        t0 = src_to_tl(edit, pw[0][0])
        t1 = src_to_tl(edit, pw[-1][1])
        if t0 is None or t1 is None:
            continue
        txt = [str(w[2]).strip() for w in pw]
        sty = style_id if not alt_styles or k % 3 != 2 or preset_id == "static" else alt_styles[k % len(alt_styles)]
        subs.append({"id": f"s{k}", "t0": round(t0, 3), "t1": round(max(t1 + 0.25, t0 + 0.5), 3), "text": " ".join(txt),
                     "style": sty, "accent": _accent(txt), "manual": False})
    for i in range(len(subs) - 1):
        subs[i]["t1"] = round(min(subs[i]["t1"], subs[i + 1]["t0"]), 3)
    # эффекты в ритм (без музыки — по пикам звука)
    mo = p.get("motion") or {}
    pts = strong or [t for t in (audio_beats or []) if 0 <= t <= dur]
    fx = []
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
    fx = [{"id": f"f{i}", **{k: (round(v, 3) if isinstance(v, float) else v) for k, v in f.items()}, "manual": False}
          for i, f in enumerate(sorted(fx, key=lambda x: x["t0"]))]
    uq = p.get("uniq") or {}
    lk = {"id": look_id, **{k: v for k, v in looks().get(look_id, {}).items() if k != "name"}, "manual": False}
    edit.update({
        "subs": subs, "fx": fx,
        "music": {"track": (track or {}).get("id"), "title": (track or {}).get("title", ""), "start": round(m_start, 3),
                  "volume": mus_cfg.get("volume", 0.45), "duck": mus_cfg.get("duck", 0.55),
                  "fade_in": mus_cfg.get("fade_in", 0.3), "fade_out": mus_cfg.get("fade_out", 0.8), "manual": False},
        "orig_volume": p.get("orig_volume", 1.0), "look": lk, "mirror": bool(uq.get("mirror")),
        "sub_cy": 1290 if p.get("frame") == "stack" else int(H * 0.48),     # со стримером: субтитры в нижней трети игры
        "zoom_base": mo.get("zoom_base", 1.0), "push_in": mo.get("push_in", 0.0), "speed": uq.get("speed", 1.0),
        "beats": [round(x, 3) for x in beats if x <= dur + 0.5],
    })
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


# --- рендер ----------------------------------------------------------------------------------------
def _expr_windows(items: list[dict], speed: float) -> str:
    return "+".join(f"between(t,{i['t0'] / speed:.3f},{i['t1'] / speed:.3f})" for i in items) or "0"


def _look_filters(lk: dict) -> list[str]:
    f = []
    f.append(f"eq=saturation={lk.get('saturation', 1):.3f}:contrast={lk.get('contrast', 1):.3f}:"
             f"brightness={lk.get('brightness', 0):.3f}:gamma={lk.get('gamma', 1):.3f}")
    bal = {k: v for k, v in (lk.get("balance") or {}).items() if v}
    if bal:
        f.append("colorbalance=" + ":".join(f"{k}={v:.3f}" for k, v in bal.items()))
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
                ch.append(f"[as{i}]atrim=start={sg['in']:.3f}:end={sg['out']:.3f},asetpts=PTS-STARTPTS[a{i}]")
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
    track = subrender.build_track(work, dur, edit.get("subs", []), speed, cy=edit.get("sub_cy"))
    if track:
        idx = len(inputs)
        inputs.append(["-f", "concat", "-safe", "0", "-i", str(track)])
        ch.append(f"[{idx}:v]format=rgba,fps={FPS},setpts=PTS-STARTPTS[txt]")
        ch.append(f"[{cur}][txt]overlay=0:0:eof_action=repeat[vt]")
        cur = "vt"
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
            parts.append(f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={dur + 0.1:.3f},"
                         f"volume={float(mus.get('volume', 0.45)):.3f},afade=t=in:d={float(mus.get('fade_in', 0.3)):.2f},"
                         f"afade=t=out:st={fo:.2f}:d={float(mus.get('fade_out', 0.8)):.2f}[mu]")
            if has_a and float(mus.get("duck", 0)) > 0.01:
                ratio = 1 + 14 * float(mus["duck"])
                parts.append("[ao]asplit=2[ao1][ao2]")
                parts.append(f"[mu][ao2]sidechaincompress=threshold=0.025:ratio={ratio:.1f}:attack=15:release=380[md]")
                parts.append("[ao1][md]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]")
            elif has_a:
                parts.append("[ao][mu]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]")
            else:
                parts.append("[mu]anull[aout]")
        else:
            parts.append("[ao]anull[aout]")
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
         preset_id: str | None = None, sig=None, words=None) -> dict:
    """Клип через монтаж. -> info для produce(): edit, montage-метаданные, words."""
    from . import dopamine, transcribe, uniq as uqm
    preset_id = preset_id or preset_for(category)
    f0, f1 = frac
    mid = f0 + (f1 - f0) * 0.55
    base, offset = make_base(meta, m, s, mode, seed, ctx, (f0, mid), _resolved(preset_id, category).get("frame", "fit"))
    words = words if words is not None else (transcribe.words_in(tr, m["start"] - PAD, m["end"] + PAD) if tr else [])
    ab = []
    if sig is not None:
        ab = [bt["t"] for bt in dopamine.beats(sig, None, None, m["start"], m["end"], max_n=6)]
    edit = build_edit(base=str(base), offset=offset, clip_start=m["start"], clip_end=m["end"], words=words,
                      category=category, preset_id=preset_id, seed=seed, audio_beats=ab)
    up = uqm.params(uqm.levels_of(s), seed)
    render_edit(edit, out, s, ctx, (mid, f1), "Монтирую клип", up)
    record(category, "auto", preset_id)
    return {"edit": edit, "uniq": up, "montage": {"preset": preset_id, "category": category,
                                                  "preset_name": presets().get(preset_id, {}).get("name", preset_id)}}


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
        return json.loads(cache.read_text())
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
    cache.write_text(json.dumps(out))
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
            segs.append({**sg, "id": sg.get("id") or f"v{i}", "in": round(a, 3), "out": round(b, 3)})
    if not segs:
        raise ValueError("В монтаже не осталось видео")
    e["segments"] = segs
    tl = tl_duration(e)
    e["subs"] = sorted([{**x, "t0": max(0.0, float(x["t0"])), "t1": min(tl, float(x["t1"]))} for x in e.get("subs") or []
                        if float(x["t1"]) > float(x["t0"]) + 0.05 and (x.get("text") or "").strip()], key=lambda x: x["t0"])
    e["fx"] = [{**x, "t0": max(0.0, float(x["t0"])), "t1": min(tl, float(x["t1"]))} for x in e.get("fx") or []
               if x.get("type") in ("zoom", "shake", "flash", "glow") and float(x["t1"]) > float(x["t0"])]
    e["speed"] = max(0.8, min(1.2, float(e.get("speed") or 1.0)))
    e["zoom_base"] = max(1.0, min(1.2, float(e.get("zoom_base") or 1.0)))
    e["orig_volume"] = max(0.0, min(2.0, float(e.get("orig_volume", 1.0))))
    return e
