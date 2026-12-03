"""Стилизованные субтитры для монтажа (стили — klipper/montage/styles.json).

Режимы стиля (поле "mode"):
  word    — одно слово за раз (нарезки стримов): слово появляется ровно когда сказано, «выпрыгивает» (pop);
  build   — фраза собирается слово за словом (эдиты): новое слово проявляется (fade/blur/rise/track/type),
            одно акцентное слово — своим цветом и сильным свечением, цвет акцента меняется от фразы к фразе;
  karaoke — фраза целиком, текущее слово подсвечено (по реальному времени слова, а не поровну);
  phrase  — фраза целиком без анимации.

Время слов берётся из распознавания речи (sb["words"]); если его нет (субтитр добавлен руками) — слова
делят время фразы поровну. Рисуется только полоса высотой BAND_H (а не весь кадр 1080×1920) — это в разы быстрее.
Pillow → PNG-состояния → ffconcat."""
from __future__ import annotations

import functools
import json
import math
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .. import paths

W, H = 1080, 1920
FPS = 30
BAND_H = 440
DATA_DIR = Path(__file__).resolve().parent.parent / "montage"
ANIMS = ("pop", "fade", "blur", "rise", "track", "type", "flicker")


@functools.lru_cache(maxsize=1)
def styles() -> dict:
    d = json.loads((DATA_DIR / "styles.json").read_text(encoding="utf-8"))
    user = paths.DATA / "montage" / "styles.json"
    if user.exists():
        try:
            d.update(json.loads(user.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            pass
    d.pop("_doc", None)
    return d


def style(style_id: str | None) -> dict:
    return styles().get(style_id or "") or styles()["clean_caps"]


def mode_of(st: dict) -> str:
    return st.get("mode") or ("karaoke" if st.get("karaoke") else "phrase")


@functools.lru_cache(maxsize=128)
def _font(file: str, weight: str | None, size: int) -> ImageFont.FreeTypeFont:
    p = paths.FONTS_DIR / file
    f = ImageFont.truetype(str(p), max(8, size))
    if weight:
        try:
            f.set_variation_by_name(weight)
        except Exception:  # noqa: BLE001  (не вариативный шрифт)
            pass
    return f


def _rgb(h: str | None, a: int = 255):
    h = (h or "#FFFFFF").lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), max(0, min(255, int(a)))


def _case(t: str, case: str) -> str:
    return t.upper() if case == "upper" else t.lower() if case == "lower" else t


def censor(word: str) -> str:
    """Мат прячем как в популярных нарезках: «нихуя» → «ни#%я». Слово читается, площадки не режут охват."""
    from .scoring import MAT
    low = word.lower().replace("ё", "е")
    for m in sorted(MAT, key=len, reverse=True):
        i = low.find(m)
        if i < 0:
            continue
        if i > 0:                      # ни|ху|я → ни#%я
            return word[:i] + "#%" + word[i + 2:]
        if len(m) >= 4:                # пи|зд|ец → пи#%ец
            return word[:2] + "#%" + word[4:]
        return word[:1] + "#%" + word[3:]      # б|ля|ть → б#%ть
    return word


def clean_word(word: str, cfg_case: str, do_censor: bool, single: bool = False) -> str:
    from .scoring import is_mat
    w = word.strip()
    w = re.sub(r"^[«\"'(\[]+|[»\"')\]]+$", "", w)
    if cfg_case == "upper" or single:    # капсом и по одному слову знаки в конце лишние, кроме ?!
        w = re.sub(r"[.,;:…]+$", "", w)
    if do_censor and is_mat(re.sub(r"[^\w]", "", w)):
        w = censor(w)
    return _case(w, cfg_case)


def _word_w(f, word: str, track_px: float) -> float:
    return sum(f.getlength(ch) for ch in word) + track_px * max(0, len(word) - 1)


def _draw_word(d: ImageDraw.ImageDraw, x: float, y: float, word: str, f, track_px: float, fill, stroke=None, sw=0):
    for ch in word:
        d.text((x, y), ch, font=f, fill=fill, anchor="ls", stroke_width=sw, stroke_fill=stroke)
        x += f.getlength(ch) + track_px
    return x


def split_lines(words: list[str], n_lines: int) -> list[list[int]]:
    if n_lines <= 1 or len(words) < 2:
        return [list(range(len(words)))]
    if len(words) <= 3:                       # короткую фразу не рвём
        return [list(range(len(words)))]
    total = sum(len(w) for w in words)
    acc, cut = 0, 1
    for i, w in enumerate(words):
        acc += len(w) + 1
        if acc >= total / 2:
            cut = max(1, min(len(words) - 1, i + 1))
            break
    return [list(range(cut)), list(range(cut, len(words)))]


def _ease(p: float) -> float:
    p = max(0.0, min(1.0, p))
    return 1 - (1 - p) ** 3


def _pop(p: float) -> float:
    """Масштаб «выпрыгивания»: 0.78 → 1.08 → 1.0."""
    p = max(0.0, min(1.0, p))
    if p < 0.6:
        return 0.78 + (1.08 - 0.78) * _ease(p / 0.6)
    return 1.08 - 0.08 * _ease((p - 0.6) / 0.4)


# --- рисование одной полосы -----------------------------------------------------------------------
def render_band(words: list[str], style_id: str, *, accent: list[int] | None = None, current: int | None = None,
                shown: list[float] | None = None, anim: str = "", color: str | None = None, scale: float = 1.0,
                do_censor: bool = False, width: int = W, band_h: int = BAND_H, flick: float = 1.0) -> Image.Image:
    """Полоса width×band_h с фразой по центру. shown[i] — прогресс появления слова 0..1 (None — всё видно)."""
    st = style(style_id)
    lines_cfg = st["lines"]
    k = width / W
    img = Image.new("RGBA", (width, band_h), (0, 0, 0, 0))
    if not words:
        return img
    shown = shown if shown is not None else [1.0] * len(words)
    accent = set(accent or [])
    groups = split_lines(words, len(lines_cfg) if mode_of(st) != "word" else 1)
    max_w = width * float(st.get("max_width", 0.86))
    rows = []
    for gi, idx in enumerate(groups):
        cfg = lines_cfg[min(gi, len(lines_cfg) - 1)]
        px = int(cfg["size"] * scale * k)
        f = _font(cfg["font"], cfg.get("weight"), px)
        track = cfg.get("tracking", 0) * px
        texts = [clean_word(words[i], cfg.get("case", "upper"), do_censor, mode_of(st) == "word") for i in idx]
        space = f.getlength(" ") + track * 1.2
        total = sum(_word_w(f, t, track) for t in texts) + space * (len(texts) - 1)
        while total > max_w and px > 16:          # не помещается — уменьшаем
            px = int(px * 0.93)
            f = _font(cfg["font"], cfg.get("weight"), px)
            track = cfg.get("tracking", 0) * px
            space = f.getlength(" ") + track * 1.2
            total = sum(_word_w(f, t, track) for t in texts) + space * (len(texts) - 1)
        rows.append((cfg, f, px, track, texts, idx, space, total))
    lh = [int(r[2] * float(st.get("line_gap", 1.22))) for r in rows]
    y = band_h // 2 - sum(lh) // 2
    glow_l = Image.new("RGBA", img.size, (0, 0, 0, 0))
    glow_acc = Image.new("RGBA", img.size, (0, 0, 0, 0))
    shadow_l = Image.new("RGBA", img.size, (0, 0, 0, 0))
    text_l = Image.new("RGBA", img.size, (0, 0, 0, 0))
    gd, ga, sd, td = ImageDraw.Draw(glow_l), ImageDraw.Draw(glow_acc), ImageDraw.Draw(shadow_l), ImageDraw.Draw(text_l)
    blur_words: list[tuple[Image.Image, float]] = []
    glow_r = 0
    acc_col = color or st.get("accent") or lines_cfg[0].get("accent") or "#FFFFFF"
    for (cfg, f, px, track, texts, idx, space, total), h in zip(rows, lh):
        base = y + int(h * 0.8)
        x = (width - total) / 2
        for t, wi in zip(texts, idx):
            p = shown[wi]
            ww = _word_w(f, t, track)
            if p <= 0:
                x += ww + space
                continue
            is_acc = wi in accent or (mode_of(st) == "karaoke" and wi == current)
            a = 255
            dy = 0.0
            tr = track
            txt = t
            f_use = f
            xx = x
            if p < 1:
                e = _ease(p)
                if anim in ("fade", "blur", "track", "flicker"):
                    a = int(255 * e)
                if anim == "rise":
                    a, dy = int(255 * e), (1 - e) * px * 0.45
                if anim == "track":
                    tr = track + (1 - e) * px * 0.35
                    xx = x - (_word_w(f, t, tr) - ww) / 2
                if anim == "type":
                    txt = t[:max(1, int(math.ceil(len(t) * e)))]
                if anim == "pop":
                    sc = _pop(p)
                    f_use = _font(cfg["font"], cfg.get("weight"), max(8, int(px * sc)))
                    tr = track * sc
                    nw = _word_w(f_use, t, tr)
                    xx = x - (nw - ww) / 2
                    dy = -(px * sc - px) * 0.35
                    a = int(255 * min(1.0, p * 3))
            if is_acc and anim == "flicker":
                a = int(a * flick)
            fill_hex = acc_col if is_acc else (color if (mode_of(st) == "word" and color) else cfg.get("fill"))
            col = _rgb(fill_hex, a)
            bx, by = xx, base + dy
            if cfg.get("shadow", True) and not cfg.get("stroke"):
                _draw_word(sd, bx + 2 * k, by + 4 * k, txt, f_use, tr, (0, 0, 0, int(a * 0.75)))
            if cfg.get("glow"):
                g_hex = acc_col if is_acc else (fill_hex if cfg.get("glow") == "fill" else cfg["glow"])
                g_alpha = a if is_acc else int(a * float(cfg.get("glow_alpha", 1.0)))
                _draw_word(ga if is_acc else gd, bx, by, txt, f_use, tr, _rgb(g_hex, g_alpha))
                glow_r = max(glow_r, int(cfg.get("glow_r", 12) * px / cfg["size"]))
            sw = max(2, int(px * 0.09)) if cfg.get("stroke") else 0
            if anim == "blur" and p < 1:
                lay = Image.new("RGBA", img.size, (0, 0, 0, 0))
                _draw_word(ImageDraw.Draw(lay), bx, by, txt, f_use, tr, col, _rgb(cfg.get("stroke")) if sw else None, sw)
                blur_words.append((lay, (1 - _ease(p)) * px * 0.35))
            else:
                if sw:   # тень под обводку, как у классических субтитров
                    _draw_word(td, bx + 2, by + 5, txt, f_use, tr, (0, 0, 0, int(a * 0.47)), (0, 0, 0, int(a * 0.47)), sw)
                _draw_word(td, bx, by, txt, f_use, tr, col, _rgb(cfg.get("stroke"), a) if sw else None, sw)
            x += ww + space
        y += h
    if shadow_l.getbbox():
        img.alpha_composite(shadow_l.filter(ImageFilter.GaussianBlur(max(3, int(6 * k)))))
        img.alpha_composite(shadow_l.filter(ImageFilter.GaussianBlur(max(1, int(2 * k)))))
    if glow_r:
        for layer, strength, rk in ((glow_l, 2, 1.0), (glow_acc, 4, 1.45)):
            if not layer.getbbox():
                continue
            wide = layer.filter(ImageFilter.GaussianBlur(int(glow_r * rk)))
            near = layer.filter(ImageFilter.GaussianBlur(max(2, glow_r // 3)))
            for _ in range(strength):
                img.alpha_composite(wide)
            img.alpha_composite(near)
    for lay, r in blur_words:
        img.alpha_composite(lay.filter(ImageFilter.GaussianBlur(max(0.1, r))) if r > 0.3 else lay)
    img.alpha_composite(text_l)
    return img


def render(words: list[str], style_id: str, accent: list[int] | None = None, current: int | None = None,
           cy: int = int(H * 0.48), scale: float = 1.0, size=(W, H)) -> Image.Image:
    """Совместимость: фраза → полный прозрачный кадр (превью в редакторе, экспорт картинок)."""
    band = render_band(words, style_id, accent=accent, current=current, scale=scale, width=size[0],
                       band_h=int(BAND_H * size[0] / W))
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    img.alpha_composite(band, (0, max(0, cy - band.height // 2)))
    return img


# --- дорожка на весь клип ---------------------------------------------------------------------------
def _word_times(sb: dict, speed: float) -> list[list]:
    """[[t0, t1, текст]] в выходных секундах. Нет времени слов — делим фразу поровну."""
    words = (sb.get("text") or "").split()
    ws = sb.get("words")
    t0, t1 = sb["t0"] / speed, sb["t1"] / speed
    if ws and len(ws) == len(words):
        out = [[max(t0, w[0] / speed), max(t0, w[1] / speed), words[i]] for i, w in enumerate(ws)]
    else:
        step = (t1 - t0) / max(1, len(words))
        out = [[t0 + i * step, t0 + (i + 1) * step, w] for i, w in enumerate(words)]
    for i in range(len(out) - 1):           # монотонно: распознавание иногда даёт одинаковое время двум словам
        out[i + 1][0] = max(out[i + 1][0], out[i][0] + 0.04)
    return out


def _states(sb: dict, speed: float, dur: float) -> list[tuple[float, float, dict]]:
    """Субтитр → [(t0, t1, описание кадра)]. Описание — что рисовать; одинаковые рисуются один раз."""
    st = style(sb.get("style"))
    mode = mode_of(st)
    anim = sb.get("anim") or (st.get("anim") or [""])[0]
    adur = float(st.get("anim_dur", 0.16))
    nf = max(1, int(round(adur * FPS))) if anim else 1
    wt = _word_times(sb, speed)
    if not wt:
        return []
    words = [w[2] for w in wt]
    p0, p1 = sb["t0"] / speed, min(dur, sb["t1"] / speed)
    acc = list(sb.get("accent") or [])
    base = {"words": tuple(words), "style": sb.get("style"), "accent": tuple(acc), "color": sb.get("color"),
            "anim": anim}
    out: list[tuple[float, float, dict]] = []
    if mode == "word":
        for i, (a, b, w) in enumerate(wt):
            nxt = wt[i + 1][0] if i + 1 < len(wt) else p1
            end = min(nxt, max(b + 0.6, a + 0.3), max(p1, b))     # в долгой паузе слово не висит
            if end <= a + 0.02:
                continue
            one = {**base, "words": (w,), "accent": (0,) if i in acc else ()}
            for fi in range(nf):
                ta, tb = a + fi / FPS, min(end, a + (fi + 1) / FPS)
                if tb > ta:
                    out.append((ta, tb, {**one, "shown": ((fi + 1) / nf,)}))
            if a + nf / FPS < end:
                out.append((a + nf / FPS, end, {**one, "shown": (1.0,)}))
        return out
    if mode in ("karaoke", "phrase"):
        if mode == "phrase":
            return [(p0, p1, {**base, "shown": tuple([1.0] * len(words)), "anim": ""})]
        for i, (a, b, w) in enumerate(wt):
            a = p0 if i == 0 else a
            end = wt[i + 1][0] if i + 1 < len(wt) else p1
            if end > a + 0.02:
                out.append((a, end, {**base, "current": i, "shown": tuple([1.0] * len(words)), "anim": ""}))
        return out
    # build: слова проявляются по одному, уже сказанные остаются
    pts = {p0, p1}
    for a, _, _ in wt:
        for fi in range(nf + 1):
            t = a + fi / FPS
            if p0 <= t < p1:
                pts.add(t)
    if anim == "flicker" and acc:          # неоновое мерцание акцента после появления
        a = wt[acc[0]][0] + adur
        for fi in range(6):
            t = a + fi * 0.05
            if p0 <= t < p1:
                pts.add(t)
    pts = sorted(pts)
    for ta, tb in zip(pts, pts[1:]):
        shown = tuple(0.0 if ta < a - 1e-6 else min(1.0, (ta - a) * FPS / nf + 1.0 / nf) if anim else 1.0
                      for a, _, _ in wt)
        flick = 1.0
        if anim == "flicker" and acc:
            k = int((ta - wt[acc[0]][0] - adur) / 0.05)
            flick = (0.35, 1.0, 0.5, 1.0, 0.7, 1.0)[k] if 0 <= k < 6 else 1.0
        if any(shown):
            out.append((ta, tb, {**base, "shown": tuple(round(x, 3) for x in shown), "flick": flick}))
    return out


def build_track(folder: Path, dur: float, subs: list[dict], speed: float = 1.0, scale: float = 1.0,
                size=(W, H), cy: int | None = None, do_censor: bool = False) -> tuple[Path, int] | None:
    """subs (время таймлайна) → (ffconcat-дорожка PNG-полос на dur секунд, y верхнего края полосы)."""
    folder.mkdir(parents=True, exist_ok=True)
    k = size[0] / W
    band_h = int(BAND_H * k)
    cy = cy if cy is not None else int(size[1] * 0.48)
    y_top = max(0, min(size[1] - band_h, int(cy - band_h / 2)))
    blank = folder / "blank.png"
    Image.new("RGBA", (size[0], band_h), (0, 0, 0, 0)).save(blank, compress_level=1)
    states: list[tuple[float, float, dict]] = []
    for sb in sorted(subs, key=lambda x: x["t0"]):
        if (sb.get("text") or "").split():
            states += _states(sb, speed, dur)
    if not states:
        return None
    cache: dict[str, Path] = {}
    entries: list[tuple[Path, float]] = []
    t = 0.0
    for a, b, d in sorted(states, key=lambda x: x[0]):
        a, b = max(a, t), min(b, dur)
        if b <= a + 0.005:
            continue
        key = json.dumps(d, sort_keys=True, ensure_ascii=False)
        p = cache.get(key)
        if p is None:
            p = folder / f"s{len(cache):05d}.png"
            render_band(list(d["words"]), d["style"], accent=list(d.get("accent") or []), current=d.get("current"),
                        shown=list(d["shown"]), anim=d.get("anim") or "", color=d.get("color"), scale=scale,
                        do_censor=do_censor, width=size[0], band_h=band_h, flick=d.get("flick", 1.0)
                        ).save(p, compress_level=1)
            cache[key] = p
        if a > t + 0.005:
            entries.append((blank, a - t))
        entries.append((p, b - a))
        t = b
    if dur > t:
        entries.append((blank, dur - t))
    lst = folder / "track.ffconcat"
    lines = ["ffconcat version 1.0"]
    for p, d in entries:
        lines += [f"file '{p.as_posix()}'", f"duration {max(0.001, d):.4f}"]
    lines.append(f"file '{entries[-1][0].as_posix()}'")
    lst.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return lst, y_top
