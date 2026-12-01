"""Шрифты, анимации, частицы, палитры — то, что UI получает в init()."""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from . import paths, server

BUILTIN_FONTS = [
    ("montserrat", "Montserrat Black", "Montserrat", "MontserratBlack.ttf"),
    ("rubik", "Rubik Black", "Rubik", "RubikBlack.ttf"),
    ("russo", "Russo One", "Russo One", "RussoOne-Regular.ttf"),
    ("raydis", "RAYDIS", "Raydis", "RAYDIS.ttf"),
    ("lobster", "Lobster", "Lobster", "Lobster-Regular.ttf"),
    ("pressstart", "Press Start 2P", "Press Start", "PressStart2P-Regular.ttf"),
]
SIZE_RANGE = [40, 140]

SIMS = [
    {"id": "balls", "name": "Шарики", "hook": "Сколько шариков останется?"},
    {"id": "corner", "name": "Попади в угол", "hook": "Попадёт ли в угол?"},
    {"id": "escape", "name": "Выберется?", "hook": "Сможет выбраться?"},
]
ANIMS = [
    {"id": "waves", "name": "Волны"},
    {"id": "gradient", "name": "Перелив"},
    {"id": "stars", "name": "Звёзды"},
]
PARTICLES = [
    {"id": "snow", "name": "Снег"},
    {"id": "sparks", "name": "Искры"},
    {"id": "hearts", "name": "Сердечки"},
]
PALETTES = {
    "rainbow": ["#FF3B30", "#FF9500", "#FFCC00", "#34C759", "#00C7BE", "#007AFF", "#AF52DE"],
    "neon": ["#39FF14", "#FF00E6", "#00F0FF", "#FFF200"],
    "brand": ["#FFE000", "#FFFFFF", "#111111"],
}


def _em(path: Path) -> float:
    try:
        from PIL import ImageFont
        f = ImageFont.truetype(str(path), 100)
        a, d = f.getmetrics()
        return round(100 / (a + d), 3)
    except Exception:  # noqa: BLE001
        return 0.82


_cache: dict[str, float] = {}


def fonts() -> list[dict]:
    out = []
    for fid, family, name, file in BUILTIN_FONTS:
        p = paths.FONTS_DIR / file
        em = _cache.setdefault(str(p), _em(p))
        out.append({"id": fid, "family": family, "name": name, "em": em, "user": False, "path": str(p)})
    for p in sorted(paths.USER_FONTS.glob("*.[ot]tf")):
        fid = "user_" + hashlib.md5(p.name.encode()).hexdigest()[:8]
        em = _cache.setdefault(str(p), _em(p))
        out.append({"id": fid, "family": "U" + fid, "name": p.stem, "em": em, "user": True, "path": str(p),
                    "url": server.media_url(p)})
    return out


def font_path(fid: str) -> str:
    for f in fonts():
        if f["id"] == fid:
            return f["path"]
    return str(paths.FONTS_DIR / BUILTIN_FONTS[0][3])


def add_font(src: str) -> dict:
    p = Path(src)
    if p.suffix.lower() not in (".ttf", ".otf"):
        return {"error": "Нужен файл шрифта .ttf или .otf"}
    try:
        from PIL import ImageFont
        f = ImageFont.truetype(str(p), 60)
        w = f.getbbox("Привет")[2]
        if w <= 0:
            raise ValueError
    except Exception:  # noqa: BLE001
        return {"error": "Этот файл не читается как шрифт или в нём нет русских букв"}
    shutil.copy2(p, paths.USER_FONTS / p.name)
    return {"fonts": fonts()}
