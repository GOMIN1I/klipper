"""Рисование кадров квизов (Pillow): шрифты, перенос строк, плашки, тени, галочки, кольцо таймера."""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .. import IS_WIN, paths

W, H, FPS = 1080, 1920, 30

_SERIF = ([Path("C:/Windows/Fonts/georgiab.ttf")] if IS_WIN else
          [Path("/System/Library/Fonts/Supplemental/Georgia Bold.ttf"), Path("/Library/Fonts/Georgia Bold.ttf")])
_SANS_SYS = ([Path("C:/Windows/Fonts/segoeuib.ttf")] if IS_WIN else [Path("/System/Library/Fonts/HelveticaNeue.ttc")])
WEIGHTS = {"regular": 400, "medium": 500, "semibold": 600, "bold": 700, "extrabold": 800, "black": 900}


@lru_cache(maxsize=256)
def font(name: str, size: int, weight: str = "bold") -> ImageFont.FreeTypeFont:
    """name: wide (Unbounded) | sans (Manrope) | serif (Georgia Bold) | black (Rubik Black)."""
    size = max(8, int(size))
    if name == "serif":
        for p in _SERIF:
            if p.exists():
                return ImageFont.truetype(str(p), size)
        name = "black"
    if name == "sys":
        for p in _SANS_SYS:
            if p.exists():
                try:
                    return ImageFont.truetype(str(p), size, index=0)
                except OSError:
                    pass
        name = "sans"
    file = {"wide": "Unbounded.ttf", "sans": "Manrope.ttf", "black": "RubikBlack.ttf", "mont": "MontserratBlack.ttf"}.get(name,
                                                                                                                  "Unbounded.ttf")
    f = ImageFont.truetype(str(paths.FONTS_DIR / file), size)
    try:
        axes = f.get_variation_axes()
        if axes:
            lo, hi = axes[0]["minimum"], axes[0]["maximum"]
            f.set_variation_by_axes([max(lo, min(hi, WEIGHTS.get(weight, 700)))])
    except (OSError, AttributeError):
        pass
    return f


def text_w(t: str, f) -> int:
    if not t:
        return 0
    b = f.getbbox(t)
    return b[2] - b[0]


def wrap(text: str, f, max_w: int, max_lines: int = 3) -> list[str]:
    words = str(text or "").split()
    lines: list[str] = []
    cur = ""
    for w in words:
        nxt = (cur + " " + w).strip()
        if text_w(nxt, f) <= max_w or not cur:
            cur = nxt
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and text_w(last + "…", f) > max_w:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"
    return lines


def fit(text: str, name: str, weight: str, start: int, max_w: int, max_lines: int, min_size: int = 18):
    """Самый крупный кегль, при котором текст влезает в max_lines строк без обрезки."""
    size = start
    while size > min_size:
        f = font(name, size, weight)
        ls = wrap(text, f, max_w, 99)
        if len(ls) <= max_lines and all(text_w(x, f) <= max_w for x in ls):
            return f, ls
        size -= 2
    f = font(name, min_size, weight)
    return f, wrap(text, f, max_w, max_lines)


def line_h(f) -> int:
    a, d = f.getmetrics()
    return a + d


def text_block(d: ImageDraw.ImageDraw, lines: list[str], f, x: float, y: float, fill, align: str = "left",
               spacing: float = 1.12) -> float:
    """Рисует строки; x — левый край (left) или центр (center). Возвращает y после блока."""
    lh = line_h(f) * spacing
    for ln in lines:
        xx = x - text_w(ln, f) / 2 if align == "center" else x
        d.text((xx, y), ln, font=f, fill=fill)
        y += lh
    return y


def block_h(lines: list[str], f, spacing: float = 1.12) -> float:
    return line_h(f) * spacing * len(lines)


def rrect(img: Image.Image, box, r: int, fill=None, outline=None, width: int = 0) -> None:
    """Скруглённая плашка, наложенная поверх (а не вместо) того, что уже нарисовано: полупрозрачные цвета не «пробивают» фон."""
    x0, y0, x1, y1 = [int(v) for v in box]
    lay = Image.new("RGBA", (x1 - x0 + 1, y1 - y0 + 1), (0, 0, 0, 0))
    ImageDraw.Draw(lay).rounded_rectangle([0, 0, x1 - x0, y1 - y0], radius=r, fill=fill, outline=outline, width=width)
    if x0 < 0 or y0 < 0:
        lay = lay.crop((max(0, -x0), max(0, -y0), lay.width, lay.height))
        x0, y0 = max(0, x0), max(0, y0)
    img.alpha_composite(lay, (x0, y0))


def shadow_text(img: Image.Image, xy, text: str, f, fill=(255, 255, 255, 255), blur: int = 10, shadow=(0, 0, 0, 200),
                offset=(0, 5)) -> None:
    """Текст с мягкой тенью (как в английских квизах: белые варианты поверх города)."""
    x, y = xy
    b = f.getbbox(text)
    pad = blur * 3
    w, h = b[2] + pad * 2, b[3] + pad * 2
    lay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(lay).text((pad, pad), text, font=f, fill=shadow)
    lay = lay.filter(ImageFilter.GaussianBlur(blur))
    img.alpha_composite(lay, (int(x - pad + offset[0]), int(y - pad + offset[1])))
    ImageDraw.Draw(img).text((x, y), text, font=f, fill=fill)


def check(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, bg=(76, 214, 113, 255), fg=(255, 255, 255, 255)) -> None:
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=bg)
    w = max(3, int(r * 0.28))
    pts = [(cx - r * 0.45, cy + r * 0.02), (cx - r * 0.12, cy + r * 0.36), (cx + r * 0.5, cy - r * 0.34)]
    d.line(pts, fill=fg, width=w, joint="curve")


def cross(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, bg=(235, 77, 92, 255)) -> None:
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=bg)
    w = max(3, int(r * 0.26))
    k = r * 0.38
    d.line([(cx - k, cy - k), (cx + k, cy + k)], fill=(255, 255, 255, 255), width=w)
    d.line([(cx - k, cy + k), (cx + k, cy - k)], fill=(255, 255, 255, 255), width=w)


def ring(img: Image.Image, cx: float, cy: float, R: float, width: int, frac: float, col, track) -> None:
    """Кольцо таймера: track — полный круг, col — оставшаяся доля frac (по часовой от 12 часов). Сглажено ×3."""
    k = 3
    size = int((R + width) * 2 * k + 8)
    lay = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    c = size / 2
    box = [c - R * k, c - R * k, c + R * k, c + R * k]
    d.ellipse(box, outline=track, width=int(width * k))
    if frac > 0.001:
        d.arc(box, start=-90, end=-90 + 360 * min(1.0, frac), fill=col, width=int(width * k))
        # скруглённые концы
        for ang in (-90, -90 + 360 * min(1.0, frac)):
            a = math.radians(ang)
            ex, ey = c + R * k * math.cos(a), c + R * k * math.sin(a)
            rr = width * k / 2
            d.ellipse([ex - rr, ey - rr, ex + rr, ey + rr], fill=col)
    lay = lay.resize((size // k, size // k), Image.LANCZOS)
    img.alpha_composite(lay, (int(cx - lay.width / 2), int(cy - lay.height / 2)))


def fade(layer: Image.Image, a: float) -> Image.Image:
    if a >= 0.999:
        return layer
    if a <= 0.001:
        return Image.new("RGBA", layer.size, (0, 0, 0, 0))
    al = layer.getchannel("A").point(lambda v: int(v * a))
    out = layer.copy()
    out.putalpha(al)
    return out


def scaled(layer: Image.Image, s: float) -> Image.Image:
    """Масштаб вокруг центра холста того же размера (для «поп»-появления)."""
    if abs(s - 1) < 0.003:
        return layer
    bb = layer.getbbox()
    if not bb:
        return layer
    crop = layer.crop(bb)
    nw, nh = max(1, int(crop.width * s)), max(1, int(crop.height * s))
    crop = crop.resize((nw, nh), Image.BICUBIC)
    out = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
    out.paste(crop, (int(cx - nw / 2), int(cy - nh / 2)), crop)
    return out


def ease_out(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def ease_back(x: float, k: float = 1.7) -> float:
    x = max(0.0, min(1.0, x))
    return 1 + (k + 1) * (x - 1) ** 3 + k * (x - 1) ** 2


def gradient(w: int, h: int, stops: list[tuple[float, tuple]]) -> Image.Image:
    """Вертикальный градиент по опорным точкам [(0..1, (r,g,b)), ...]."""
    import numpy as np
    ys = np.linspace(0, 1, h)
    pos = [s[0] for s in stops]
    cols = np.array([s[1] for s in stops], dtype=float)
    out = np.stack([np.interp(ys, pos, cols[:, i]) for i in range(3)], axis=1)
    arr = np.repeat(out[:, None, :], w, axis=1).astype("uint8")
    return Image.fromarray(arr, "RGB").convert("RGBA")


def glow(img: Image.Image, cx: float, cy: float, r: float, col, alpha: int) -> None:
    lay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(lay).ellipse([cx - r, cy - r, cx + r, cy + r], fill=(*col[:3], alpha))
    img.alpha_composite(lay.filter(ImageFilter.GaussianBlur(r * 0.45)))
