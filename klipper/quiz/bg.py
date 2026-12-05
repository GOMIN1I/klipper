"""Фон для английских квизов: свой (раздел «Фон для квизов» в Футажах) или нарисованный ночной город.

Нарисованный город — картинка 1320×2340 (здания с тёплыми окнами, огни улицы, мокрый асфальт с отражениями);
в видео она медленно плывёт (лёгкий «кен бёрнс»), поэтому кадр живой. Рисуется один раз на вариант и кэшируется."""
from __future__ import annotations

import json
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .. import paths
from . import draw as D

CW, CH = 1320, 2340
VARIANTS = 4


def _dir() -> Path:
    p = paths.CACHE / "quiz_bg"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _windows(d: ImageDraw.ImageDraw, rnd: random.Random, x0, y0, x1, y1, cw, ch, gx, gy, lit, warm=True, dim=1.0):
    y = y0 + gy
    while y + ch < y1:
        x = x0 + gx
        while x + cw < x1:
            if rnd.random() < lit:
                if warm:
                    c = rnd.choice([(255, 196, 120), (255, 176, 92), (255, 214, 150), (250, 160, 80)])
                else:
                    c = rnd.choice([(190, 210, 255), (255, 230, 190), (160, 190, 240)])
                c = tuple(int(v * dim * rnd.uniform(0.75, 1.0)) for v in c)
            else:
                c = (int(26 * dim), int(26 * dim), int(36 * dim))
            d.rectangle([x, y, x + cw, y + ch], fill=c)
            x += cw + gx
        y += ch + gy


def city(seed: int) -> Path:
    out = _dir() / f"city_{seed % VARIANTS}.png"
    if out.exists():
        return out
    rnd = random.Random(seed % VARIANTS * 97 + 11)
    hor = 1500
    img = D.gradient(CW, CH, [(0, (8, 11, 26)), (0.45, (22, 24, 48)), (0.62, (58, 44, 60)), (0.7, (30, 26, 36)),
                              (1, (10, 10, 14))]).convert("RGB")
    # дальний план — небоскрёбы
    far = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    d = ImageDraw.Draw(far)
    x = -40
    while x < CW:
        w = rnd.randint(120, 260)
        top = rnd.randint(200, 900)
        d.rectangle([x, top, x + w, hor], fill=(20, 24, 40, 255))
        _windows(d, rnd, x, top, x + w, hor, 10, 16, 9, 12, 0.22, warm=False, dim=0.55)
        x += w + rnd.randint(-30, 20)
    img.paste(far.filter(ImageFilter.GaussianBlur(2.2)), (0, 0), far.filter(ImageFilter.GaussianBlur(2.2)))
    # средний план
    mid = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    d = ImageDraw.Draw(mid)
    x = -60
    while x < CW:
        w = rnd.randint(220, 380)
        top = rnd.randint(700, 1150)
        d.rectangle([x, top, x + w, hor + 80], fill=(30, 30, 40, 255))
        _windows(d, rnd, x, top, x + w, hor + 60, 22, 34, 18, 20, 0.4, dim=0.85)
        x += w + rnd.randint(10, 60)
    img.paste(mid.filter(ImageFilter.GaussianBlur(1.2)), (0, 0), mid.filter(ImageFilter.GaussianBlur(1.2)))
    # передний план — классическое здание с тёплыми окнами и карнизами
    fr = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    d = ImageDraw.Draw(fr)
    bx0, bx1, btop = 120, 1200, 560
    d.rectangle([bx0, btop, bx1, hor + 260], fill=(62, 54, 50, 255))
    d.rectangle([bx0 - 20, btop - 30, bx1 + 20, btop + 10], fill=(80, 70, 64, 255))
    for fl in range(7):
        yy = btop + 60 + fl * 150
        d.rectangle([bx0, yy + 118, bx1, yy + 128], fill=(76, 67, 60, 255))
        xx = bx0 + 50
        while xx + 70 < bx1:
            lit = rnd.random() < 0.72
            c = rnd.choice([(255, 186, 96), (255, 200, 120), (250, 170, 80)]) if lit else (34, 30, 30)
            d.rectangle([xx - 6, yy - 6, xx + 76, yy + 104], fill=(84, 74, 66, 255))
            d.rectangle([xx, yy, xx + 70, yy + 98], fill=(*c, 255))
            d.line([xx + 35, yy, xx + 35, yy + 98], fill=(60, 44, 36, 255), width=4)
            d.line([xx, yy + 40, xx + 70, yy + 40], fill=(60, 44, 36, 255), width=4)
            if lit and rnd.random() < 0.35:   # красные маркизы
                d.polygon([(xx - 10, yy - 4), (xx + 80, yy - 4), (xx + 70, yy + 22), (xx, yy + 22)], fill=(150, 34, 30, 255))
            xx += 140
    img.paste(fr, (0, 0), fr)
    # свечение окон
    glow_src = np.asarray(img).astype(np.float32)
    bright = np.clip(glow_src - 150, 0, 255).astype("uint8")
    gl = Image.fromarray(bright).filter(ImageFilter.GaussianBlur(22))
    img = Image.fromarray(np.clip(np.asarray(img).astype(np.int32) + np.asarray(gl).astype(np.int32) * 0.9, 0, 255).astype("uint8"))
    # улица: мокрый асфальт с отражением
    street_y = hor + 260
    refl = img.crop((0, street_y - 700, CW, street_y)).transpose(Image.FLIP_TOP_BOTTOM).filter(ImageFilter.GaussianBlur(14))
    base = Image.new("RGB", (CW, CH - street_y), (12, 12, 16))
    base.paste(Image.blend(base.crop((0, 0, CW, min(700, CH - street_y))), refl.crop((0, 0, CW, min(700, CH - street_y))), 0.38), (0, 0))
    img.paste(base, (0, street_y))
    # огни: фонари, светофор, фары — боке
    bok = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    d = ImageDraw.Draw(bok)
    for _ in range(26):
        cx, cy = rnd.randint(0, CW), rnd.randint(street_y - 120, street_y + 380)
        r = rnd.randint(10, 34)
        col = rnd.choice([(255, 210, 140), (255, 80, 60), (255, 240, 220), (255, 170, 60)])
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(*col, rnd.randint(90, 190)))
    tlx, tly = 1080, 900
    d.rectangle([tlx, tly, tlx + 70, tly + 200], fill=(18, 18, 20, 255))
    d.ellipse([tlx + 12, tly + 14, tlx + 58, tly + 60], fill=(255, 50, 40, 255))
    d.ellipse([tlx + 12, tly + 136, tlx + 58, tly + 182], fill=(40, 70, 50, 255))
    img = img.convert("RGBA")
    img.alpha_composite(bok.filter(ImageFilter.GaussianBlur(6)))
    # виньетка
    yy, xx = np.mgrid[0:CH, 0:CW]
    v = 1 - 0.55 * (((xx - CW / 2) / (CW / 1.3)) ** 2 + ((yy - CH * 0.45) / (CH / 1.2)) ** 2)
    arr = np.asarray(img.convert("RGB")).astype(np.float32) * np.clip(v, 0.35, 1)[..., None]
    Image.fromarray(arr.astype("uint8")).filter(ImageFilter.GaussianBlur(1.1)).save(out)
    return out


PHOTO_EXT = (".jpg", ".jpeg", ".png", ".webp", ".heic")


def photos_dir() -> Path:
    p = paths.DATA / "quiz" / "backgrounds"
    p.mkdir(parents=True, exist_ok=True)
    return p


def photos() -> list[Path]:
    return sorted(p for p in photos_dir().iterdir() if p.suffix.lower() == ".jpg" and not p.name.startswith("."))


def add_photo(path: str, crop_bottom: float = 0.0) -> Path:
    """Фото города → вертикальный кадр 1188×2112 (с запасом под медленный проезд камеры). crop_bottom — срезать
    низ (доля), например чтобы убрать водяной знак."""
    import hashlib
    src = Path(path).expanduser()
    im = Image.open(src).convert("RGB")
    if crop_bottom > 0:
        im = im.crop((0, 0, im.width, int(im.height * (1 - crop_bottom))))
    tw, th = 1188, 2112
    k = max(tw / im.width, th / im.height)
    im = im.resize((max(tw, round(im.width * k)), max(th, round(im.height * k))), Image.LANCZOS)
    x0, y0 = (im.width - tw) // 2, (im.height - th) // 2
    im = im.crop((x0, y0, x0 + tw, y0 + th))
    if k > 1.4:                                  # маленькие фото после увеличения — чуть резкости
        im = im.filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=2))
    out = photos_dir() / (hashlib.md5(str(src).encode() + str(src.stat().st_size).encode()).hexdigest()[:10] + ".jpg")
    im.save(out, quality=92)
    return out


def remove_photo(name: str) -> None:
    p = photos_dir() / Path(name).name
    if p.exists():
        p.unlink()


def _next_photo(ph: list[Path], seed: int) -> Path:
    """Колода без повторов: каждое следующее видео — другое фото, пока не пройдут все; потом новая перетасовка."""
    st_file = photos_dir() / ".deck.json"
    try:
        deck = [n for n in json.loads(st_file.read_text(encoding="utf-8")) if (photos_dir() / n).exists()]
    except Exception:  # noqa: BLE001
        deck = []
    if not deck:
        deck = [p.name for p in ph]
        random.Random(seed).shuffle(deck)
    name = deck.pop(0)
    st_file.write_text(json.dumps(deck), encoding="utf-8")
    return photos_dir() / name


def own_backgrounds() -> list[Path]:
    from .. import footage
    return [Path(i["file"]) for i in footage.items("quiz_bg") if i["on"]]


def pick(spec: dict, seed: int) -> tuple[str, Path]:
    """('video', путь) — свой видеофон; ('image', путь) — фото города или нарисованный город.
    spec['bg']: auto (фото по кругу, потом видео, потом рисованный) | photos | video | city | имя файла."""
    want = str(spec.get("bg") or "auto")
    ph, own = photos(), own_backgrounds()
    for p in ph:
        if p.name == want:
            return "image", p
    for p in own:
        if p.name == want:
            return "video", p
    if want in ("auto", "photos") and ph:
        return "image", _next_photo(ph, seed)
    if want in ("auto", "video") and own:
        return "video", random.Random(seed).choice(own)
    return "image", city(seed)
