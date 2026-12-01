"""Стилизованные субтитры для монтажа (стили — klipper/montage/styles.json): свечение, разрядка,
две строки разными шрифтами, акцентное слово, «караоке» по словам. Pillow → PNG-состояния → ffconcat."""
from __future__ import annotations

import functools
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .. import paths

W, H = 1080, 1920
DATA_DIR = Path(__file__).resolve().parent.parent / "montage"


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


@functools.lru_cache(maxsize=64)
def _font(file: str, weight: str | None, size: int) -> ImageFont.FreeTypeFont:
    p = paths.FONTS_DIR / file
    f = ImageFont.truetype(str(p), size)
    if weight:
        try:
            f.set_variation_by_name(weight)
        except Exception:  # noqa: BLE001  (не вариативный шрифт)
            pass
    return f


def _rgb(h: str | None, a: int = 255):
    h = (h or "#FFFFFF").lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a


def _case(t: str, case: str) -> str:
    return t.upper() if case == "upper" else t.lower() if case == "lower" else t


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
    cut = (len(words) + 1) // 2
    return [list(range(cut)), list(range(cut, len(words)))]


def render(words: list[str], style_id: str, accent: list[int] | None = None, current: int | None = None,
           cy: int = int(H * 0.48), scale: float = 1.0, size=(W, H)) -> Image.Image:
    """Одна фраза → прозрачный кадр. current — индекс подсвеченного слова для караоке."""
    st = styles().get(style_id) or styles()["clean_caps"]
    lines_cfg = st["lines"]
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    if not words:
        return img
    groups = split_lines(words, len(lines_cfg))
    accent = set(accent or [])
    rows = []
    max_w = size[0] * 0.9
    for gi, idx in enumerate(groups):
        cfg = lines_cfg[min(gi, len(lines_cfg) - 1)]
        px = int(cfg["size"] * scale * size[0] / W)
        f = _font(cfg["font"], cfg.get("weight"), px)
        track = cfg.get("tracking", 0) * px
        texts = [_case(words[i], cfg.get("case", "upper")) for i in idx]
        space = f.getlength(" ") + track * 1.5
        total = sum(_word_w(f, t, track) for t in texts) + space * (len(texts) - 1)
        while total > max_w and px > 24:          # не помещается — уменьшаем
            px = int(px * 0.92)
            f = _font(cfg["font"], cfg.get("weight"), px)
            track = cfg.get("tracking", 0) * px
            space = f.getlength(" ") + track * 1.5
            total = sum(_word_w(f, t, track) for t in texts) + space * (len(texts) - 1)
        rows.append((cfg, f, px, track, texts, idx, space, total))
    lh = [int(r[2] * 1.18) for r in rows]
    y = cy - sum(lh) // 2
    glow_layer = Image.new("RGBA", size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)
    text_layer = Image.new("RGBA", size, (0, 0, 0, 0))
    td = ImageDraw.Draw(text_layer)
    glow_r = 0
    for (cfg, f, px, track, texts, idx, space, total), h in zip(rows, lh):
        base = y + int(h * 0.82)
        x = (size[0] - total) / 2
        for t, wi in zip(texts, idx):
            is_acc = wi in accent or (st.get("karaoke") and wi == current)
            col = _rgb(cfg.get("accent")) if is_acc and cfg.get("accent") else _rgb(cfg.get("fill"))
            if cfg.get("glow"):
                gcol = _rgb(cfg["accent"] if is_acc and cfg.get("accent") else cfg["glow"], 255)
                _draw_word(gd, x, base, t, f, track, gcol)
                glow_r = max(glow_r, int(cfg.get("glow_r", 12) * px / cfg["size"]))
            sw = max(2, int(px * 0.1)) if cfg.get("stroke") else 0
            if sw:   # тень под обводку, как у классических субтитров
                _draw_word(td, x + 2, base + 5, t, f, track, (0, 0, 0, 120), (0, 0, 0, 120), sw)
            _draw_word(td, x, base, t, f, track, col, _rgb(cfg.get("stroke")) if sw else None, sw)
            x += _word_w(f, t, track) + space
        y += h
    if glow_r:
        wide = glow_layer.filter(ImageFilter.GaussianBlur(glow_r))
        near = glow_layer.filter(ImageFilter.GaussianBlur(max(2, glow_r // 3)))
        for _ in range(3):
            img.alpha_composite(wide)
        img.alpha_composite(near)
        img.alpha_composite(near)
    img.alpha_composite(text_layer)
    return img


def build_track(folder: Path, dur: float, subs: list[dict], speed: float = 1.0, scale: float = 1.0,
                size=(W, H), cy: int | None = None) -> Path | None:
    """subs (время таймлайна) → ffconcat-дорожка PNG на длительность dur (в выходных секундах)."""
    folder.mkdir(parents=True, exist_ok=True)
    cy = cy if cy is not None else int(size[1] * 0.48)
    blank = folder / "blank.png"
    Image.new("RGBA", size, (0, 0, 0, 0)).save(blank, compress_level=1)
    states: list[tuple[float, float, Path]] = []
    n = 0
    for sb in sorted(subs, key=lambda x: x["t0"]):
        words = (sb.get("text") or "").split()
        if not words:
            continue
        t0, t1 = sb["t0"] / speed, sb["t1"] / speed
        st = styles().get(sb.get("style")) or {}
        if st.get("karaoke") and len(words) > 1:
            step = (t1 - t0) / len(words)
            for i in range(len(words)):
                p = folder / f"s{n:04d}.png"
                n += 1
                render(words, sb.get("style"), sb.get("accent"), i, cy, scale, size).save(p, compress_level=1)
                states.append((t0 + i * step, t0 + (i + 1) * step, p))
        else:
            p = folder / f"s{n:04d}.png"
            n += 1
            render(words, sb.get("style"), sb.get("accent"), None, cy, scale, size).save(p, compress_level=1)
            states.append((t0, t1, p))
    if not states:
        return None
    entries: list[tuple[Path, float]] = []
    t = 0.0
    for a, b, p in states:
        a, b = max(a, t), min(b, dur)
        if b <= a + 0.02:
            continue
        if a > t + 0.01:
            entries.append((blank, a - t))
        entries.append((p, b - a))
        t = b
    if dur > t:
        entries.append((blank, dur - t))
    lst = folder / "track.ffconcat"
    lines = ["ffconcat version 1.0"]
    for p, d in entries:
        lines += [f"file '{p.as_posix()}'", f"duration {max(0.04, d):.3f}"]
    lines.append(f"file '{entries[-1][0].as_posix()}'")
    lst.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return lst
