"""Текст в кадре через Pillow (в brew-ffmpeg нет libass/drawtext): субтитры слово-за-словом, надписи.
Результат — дорожка прозрачных PNG-состояний для ffmpeg concat + overlay."""
from __future__ import annotations

import functools
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .. import assets
from .scoring import is_mat

W, H = 1080, 1920
MAX_W = 960


@functools.lru_cache(maxsize=64)
def font(fid: str, size: int) -> ImageFont.FreeTypeFont:
    path = assets.font_path(fid)
    em = 0.82
    for f in assets.fonts():
        if f["id"] == fid:
            em = f["em"]
    return ImageFont.truetype(path, max(8, int(size * em)))


def hex_rgb(h: str, a: int = 255) -> tuple[int, int, int, int]:
    h = (h or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a
    except ValueError:
        return 255, 255, 255, a


def wrap(text: str, f: ImageFont.FreeTypeFont, max_w: int = MAX_W, max_lines: int = 3) -> list[str]:
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        t = (cur + " " + w).strip()
        if f.getlength(t) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(".,") + "…"
    return lines


def measure_caption(text: str, fid: str, size: int) -> int:
    f = font(fid, size)
    n = len(wrap(text.upper(), f))
    return int(size * 1.12 * n)


def draw_block(img: Image.Image, text: str, fid: str, size: int, cy: int, fill="#FFFFFF", stroke="#000000",
               stroke_k: float = 0.11, upper: bool = True, max_w: int | None = None, shadow: bool = True) -> tuple[int, int]:
    """Текст по центру по x, центр блока — cy. -> (верх, низ)."""
    if not text.strip():
        return cy, cy
    max_w = max_w or int(img.width * 0.89)
    f = font(fid, size)
    lines = wrap(text.upper() if upper else text, f, max_w)
    lh = int(size * 1.12)
    top = int(cy - lh * len(lines) / 2)
    d = ImageDraw.Draw(img)
    sw = max(2, int(size * stroke_k))
    for i, ln in enumerate(lines):
        y = top + i * lh + lh // 2
        x = img.width // 2
        if shadow:
            d.text((x + 3, y + 5), ln, font=f, fill=(0, 0, 0, 110), anchor="mm", stroke_width=sw,
                   stroke_fill=(0, 0, 0, 110))
        d.text((x, y), ln, font=f, fill=hex_rgb(fill), anchor="mm", stroke_width=sw, stroke_fill=hex_rgb(stroke))
    return top, top + lh * len(lines)


def censor(word: str) -> str:
    if is_mat(word):
        core = re.sub(r"[^\w]", "", word)
        return word.replace(core, core[0] + "*" * (len(core) - 1)) if core else word
    return word


def phrases(words: list[list], max_chars: int = 16, max_words: int = 3, gap: float = 0.7) -> list[list[list]]:
    """Слова → короткие фразы для показа (по 1–3 слова, рвём на паузах и знаках препинания)."""
    out: list[list[list]] = []
    cur: list[list] = []
    for w in words:
        if cur:
            text = " ".join(x[2] for x in cur + [w])
            if (len(cur) >= max_words or len(text) > max_chars or w[0] - cur[-1][1] > gap
                    or re.search(r"[.!?…]$", cur[-1][2])):
                out.append(cur)
                cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    return out


def subtitle_states(words: list[list], dur: float) -> list[tuple[float, float, list[list], int]]:
    """-> [(t0, t1, фраза, индекс_текущего_слова)] на всю длину клипа (пустые места — без фразы)."""
    st: list[tuple[float, float, list[list], int]] = []
    ph = phrases(words)
    for k, p in enumerate(ph):
        nxt = ph[k + 1][0][0] if k + 1 < len(ph) else dur
        end = min(nxt, p[-1][1] + 0.6)
        for i, w in enumerate(p):
            t0 = max(0.0, w[0] if i else p[0][0])
            t1 = p[i + 1][0] if i + 1 < len(p) else end
            if t1 > t0 + 0.02:
                st.append((t0, min(t1, dur), p, i))
    return st


def draw_phrase(img: Image.Image, phrase: list[list], cur: int, s: dict, cy: int, scale: float = 1.0) -> None:
    fid, size = s.get("sub_font", "montserrat"), int(s.get("sub_size", 78) * scale)
    max_w = int(img.width * 0.89)
    f = font(fid, size)
    words = [censor(w[2]) if s.get("censor") else w[2] for w in phrase]
    words = [w.upper() for w in words]
    sw = max(3, int(size * 0.12))
    space = f.getlength(" ")
    widths = [f.getlength(w) for w in words]
    lines: list[list[int]] = [[]]
    lw = 0.0
    for i, wd in enumerate(widths):
        if lines[-1] and lw + space + wd > max_w:
            lines.append([])
            lw = 0
        lw += (space if lines[-1] else 0) + wd
        lines[-1].append(i)
    lh = int(size * 1.1)
    top = cy - lh * len(lines) // 2
    d = ImageDraw.Draw(img)
    hi = hex_rgb(s.get("sub_color", "#FFE000"))
    for li, idx in enumerate(lines):
        total = sum(widths[i] for i in idx) + space * (len(idx) - 1)
        x = (img.width - total) / 2
        y = top + li * lh + lh // 2
        for i in idx:
            col = hi if i == cur else (255, 255, 255, 255)
            d.text((x + 2, y + 5), words[i], font=f, fill=(0, 0, 0, 120), anchor="lm", stroke_width=sw,
                   stroke_fill=(0, 0, 0, 120))
            d.text((x, y), words[i], font=f, fill=col, anchor="lm", stroke_width=sw, stroke_fill=(0, 0, 0, 255))
            x += widths[i] + space


def build_track(folder: Path, dur: float, base: Image.Image | None, words: list[list] | None, s: dict,
                sub_y: int | None, size: tuple[int, int] = (W, H), scale: float = 1.0) -> Path | None:
    """PNG-состояния + ffconcat-список. base — статичный слой (надписи), words — тайминги относительно клипа."""
    folder.mkdir(parents=True, exist_ok=True)
    empty = base if base is not None else Image.new("RGBA", size, (0, 0, 0, 0))
    states = subtitle_states(words, dur) if (words and sub_y is not None) else []
    if not states and base is None:
        return None
    entries: list[tuple[str, float]] = []
    blank = folder / "blank.png"
    empty.save(blank, compress_level=1)
    t = 0.0
    cache: dict[tuple, str] = {}
    for n, (t0, t1, ph, i) in enumerate(states):
        if t0 > t + 0.01:
            entries.append((blank.name, t0 - t))
            t = t0
        key = (tuple(w[2] for w in ph), i)
        name = cache.get(key)
        if not name:
            img = empty.copy()
            draw_phrase(img, ph, i, s, sub_y, scale)
            name = f"s{n:04d}.png"
            img.save(folder / name, compress_level=1)
            cache[key] = name
        d = t1 - t
        if d > 0.005:
            entries.append((name, d))
            t = t1
    if t < dur:
        entries.append((blank.name, dur - t + 0.5))
    lst = folder / "track.ffconcat"
    with open(lst, "w", encoding="utf-8") as fh:
        fh.write("ffconcat version 1.0\n")
        for name, d in entries:
            fh.write(f"file '{name}'\nduration {d:.3f}\n")
        fh.write(f"file '{entries[-1][0]}'\n")
    return lst
