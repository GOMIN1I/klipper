"""Библиотека футажей для «дофаминовой» половины кадра (подкасты, интервью, шоу) и вставок-реакций.

Разделы (папки в DATA/footage):
  gameplay — залипательное видео под основным: шарики, плинко, неоновая трасса, свои (Subway Surfers, паркур,
             GTA-карты — добавляются по ссылке или из файла);
  react    — вебка стримера, который «смотрит вместе с тобой» (для вставки над фильмом).

Встроенные футажи не скачиваются, а рисуются программой при первом запуске (свои, без авторских прав),
поэтому у всех, кто поставил Клиппер, они есть сразу. Свои футажи — копируются в папку раздела, звук убирается."""
from __future__ import annotations

import colorsys
import hashlib
import json
import logging
import math
import random
import re
import shutil
import subprocess
import threading
from pathlib import Path

import numpy as np

from . import paths

log = logging.getLogger("klipper.footage")

ROOT = paths.DATA / "footage"
KINDS = {"gameplay": "Футаж под видео", "react": "Реакция (вебка)", "quiz_bg": "Фон для квизов"}
W, H, FPS = 1080, 960, 30
DUR = 45.0
_lock = threading.Lock()
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm", ".mkv")


def folder(kind: str) -> Path:
    p = ROOT / (kind if kind in KINDS else "gameplay")
    p.mkdir(parents=True, exist_ok=True)
    return p


def _meta_file(kind: str) -> Path:
    return folder(kind) / "_meta.json"


def _meta(kind: str) -> dict:
    try:
        return json.loads(_meta_file(kind).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _save_meta(kind: str, m: dict) -> None:
    _meta_file(kind).write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")


def items(kind: str = "gameplay") -> list[dict]:
    m = _meta(kind)
    out = []
    for p in sorted(folder(kind).iterdir()):
        if p.suffix.lower() in VIDEO_EXT and not p.name.endswith(".part.mp4"):
            info = m.get(p.name, {})
            out.append({"id": p.name, "file": str(p), "name": info.get("name") or p.stem, "builtin": bool(info.get("builtin")),
                        "on": info.get("on", True), "kind": kind, "group": info.get("group", "")})
    return out


def pick(kind: str, seed: int) -> Path | None:
    """Случайный включённый футаж раздела. Пусто в «gameplay» — сначала рисуем встроенные."""
    its = [i for i in items(kind) if i["on"]]
    own = [i for i in its if not i["builtin"]]
    if own:             # свои футажи (Subway, Doodle Jump…) главные; нарисованные программой — только если своих нет
        rnd = random.Random(seed)
        by: dict[str, list[dict]] = {}
        for i in own:
            by.setdefault(group_of(i), []).append(i)
        g = rnd.choice(sorted(by))       # сначала игра, потом часть: Subway не забивает Doodle Jump числом частей
        return Path(rnd.choice(by[g])["file"])
    if not its and kind == "gameplay":
        ensure_builtin()
        its = [i for i in items(kind) if i["on"]]
    if not its:
        return None
    return Path(random.Random(seed).choice(its)["file"])


def group_of(it: dict) -> str:
    """Название группы футажа: части одной игры (Subway Surfers 01…37) — одна карточка в выборе."""
    if it.get("builtin"):
        return "Встроенные"
    return it.get("group") or re.sub(r"\s+\d+$", "", it["name"]).strip() or it["name"]


def group_id(name: str) -> str:
    return "fg:" + re.sub(r"[^\w]+", "-", name.lower()).strip("-")


def groups(kind: str = "gameplay") -> list[dict]:
    """Группы включённых футажей для выбора в «Видео + анимация»: свои (по играм), потом встроенные."""
    out: dict[str, dict] = {}
    for it in items(kind):
        if not it["on"]:
            continue
        g = group_of(it)
        d = out.setdefault(g, {"id": group_id(g), "name": g, "count": 0, "builtin": bool(it["builtin"]), "first": it["id"]})
        d["count"] += 1
    return sorted(out.values(), key=lambda d: (d["builtin"], d["name"]))


def pick_group(gid: str, seed: int, kind: str = "gameplay") -> Path | None:
    its = [i for i in items(kind) if i["on"] and group_id(group_of(i)) == gid]
    if not its:
        return None
    return Path(random.Random(seed).choice(its)["file"])


def set_on(kind: str, fid: str, on: bool) -> None:
    m = _meta(kind)
    m.setdefault(fid, {})["on"] = bool(on)
    _save_meta(kind, m)


def remove(kind: str, fid: str) -> None:
    p = folder(kind) / Path(fid).name
    if p.exists():
        from .osutil import trash
        trash(str(p))
    m = _meta(kind)
    m.pop(Path(fid).name, None)
    _save_meta(kind, m)


def _clean_copy(src: Path, dst: Path, start: float = 0.0, dur: float | None = None) -> None:
    """Без звука, H.264, ширина 1080 (для вертикальной половины кадра хватает), с начала start."""
    cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if start:
        cmd += ["-ss", f"{start:.2f}"]
    cmd += ["-i", str(src)]
    if dur:
        cmd += ["-t", f"{dur:.2f}"]
    cmd += ["-an", "-vf", "scale='min(1080,iw)':-2:flags=lanczos,fps=30,format=yuv420p", "-c:v", "libx264",
            "-preset", "medium", "-crf", "19", "-movflags", "+faststart", str(dst)]
    subprocess.run(cmd, check=True, capture_output=True)


def add_file(kind: str, path: str, name: str = "") -> dict:
    src = Path(path).expanduser()
    if not src.exists():
        raise FileNotFoundError(path)
    dst = folder(kind) / (hashlib.md5(str(src).encode()).hexdigest()[:8] + "_" + src.stem[:40] + ".mp4")
    tmp = dst.with_name(dst.stem + ".part.mp4")
    _clean_copy(src, tmp, dur=600)
    tmp.replace(dst)
    m = _meta(kind)
    m[dst.name] = {"name": name or src.stem, "on": True}
    _save_meta(kind, m)
    return {"id": dst.name, "file": str(dst), "name": name or src.stem}


def add_url(kind: str, url: str, name: str = "", start: float = 0.0, length: float = 180.0) -> dict:
    """Футаж по ссылке (YouTube и т.п.): берём кусок до 3 минут, без звука. Права на ролик — на пользователе."""
    from .engine import sources
    from .store import get as store
    meta = sources.download(url, store().settings(), None, section=(start, start + length), max_height=1080)
    return add_file(kind, meta["path"], name or meta.get("title", "")[:60])


# --- встроенные (рисуются программой) --------------------------------------------------------------
def _writer(path: Path, w: int, h: int):
    cmd = [paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)


def _hsv(h: float, s: float = 0.85, v: float = 1.0) -> tuple[int, int, int]:
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return int(r * 255), int(g * 255), int(b * 255)


def _disc(img: np.ndarray, x: float, y: float, r: float, col) -> None:
    """Сглаженный круг прямо в numpy (без Pillow): быстро и без «лесенки»."""
    h, w = img.shape[:2]
    x0, x1 = max(0, int(x - r - 2)), min(w, int(x + r + 3))
    y0, y1 = max(0, int(y - r - 2)), min(h, int(y + r + 3))
    if x0 >= x1 or y0 >= y1:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1]
    d = np.sqrt((xx - x) ** 2 + (yy - y) ** 2)
    a = np.clip(r + 0.5 - d, 0, 1)[..., None]
    img[y0:y1, x0:x1] = img[y0:y1, x0:x1] * (1 - a) + np.array(col, dtype=np.float32) * a


def _ring(img: np.ndarray, cx: float, cy: float, R: float, width: float, gap_a: float, gap_w: float, col) -> None:
    h, w = img.shape[:2]
    y0, y1 = max(0, int(cy - R - width)), min(h, int(cy + R + width))
    x0, x1 = max(0, int(cx - R - width)), min(w, int(cx + R + width))
    yy, xx = np.mgrid[y0:y1, x0:x1]
    d = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
    ang = np.arctan2(yy - cy, xx - cx)
    da = np.abs((ang - gap_a + np.pi) % (2 * np.pi) - np.pi)
    a = np.clip(width / 2 + 0.5 - np.abs(d - R), 0, 1) * (da > gap_w / 2)
    a = a[..., None]
    img[y0:y1, x0:x1] = img[y0:y1, x0:x1] * (1 - a) + np.array(col, dtype=np.float32) * a


def gen_ring_balls(n: int, rnd: random.Random):
    """Шарики в вращающемся кольце с прорезью: вылетел один — появляются два. Классика залипательных шортсов."""
    img = np.zeros((H, W, 3), np.float32)
    cx, cy, R = W / 2, H / 2, H * 0.4
    balls = [[cx + rnd.uniform(-40, 40), cy - 60, rnd.uniform(-4, 4), rnd.uniform(-2, 2), rnd.random()]]
    gap_w, rot = 0.55, 0.0
    hue = rnd.random()
    for f in range(n):
        img *= 0.82                         # шлейф
        rot += 0.022
        hue += 0.0012
        _ring(img, cx, cy, R, 9, rot, gap_w, _hsv(hue, 0.6, 1.0))
        new = []
        for b in balls:
            b[3] += 0.38                    # гравитация
            b[0] += b[2]
            b[1] += b[3]
            dx, dy = b[0] - cx, b[1] - cy
            d = math.hypot(dx, dy)
            r = 13
            if d > R - r - 5 and d < R + 30:
                ang = math.atan2(dy, dx)
                da = abs((ang - rot + math.pi) % (2 * math.pi) - math.pi)
                if da > gap_w / 2:          # отскок от кольца
                    nx, ny = dx / d, dy / d
                    vn = b[2] * nx + b[3] * ny
                    if vn > 0:
                        b[2] -= 2 * vn * nx * 1.0
                        b[3] -= 2 * vn * ny * 1.0
                        b[2] += rnd.uniform(-0.6, 0.6)
                    b[0], b[1] = cx + nx * (R - r - 6), cy + ny * (R - r - 6)
            if d > R + 60 or b[1] > H + 30:
                if len(balls) + len(new) < 70:
                    for _ in range(2):
                        new.append([cx + rnd.uniform(-30, 30), cy - 40, rnd.uniform(-5, 5), rnd.uniform(-3, 1), rnd.random()])
                b[4] = -1
            else:
                _disc(img, b[0], b[1], r, _hsv(b[4] + hue))
        balls = [b for b in balls if b[4] >= 0] + new
        if not balls:
            balls = [[cx, cy - 60, rnd.uniform(-4, 4), 0, rnd.random()]]
        yield np.clip(img, 0, 255).astype(np.uint8)


def gen_plinko(n: int, rnd: random.Random):
    """Плинко: шарики сыплются через сетку штырьков и раскладываются по лункам."""
    img = np.zeros((H, W, 3), np.float32)
    pegs = []
    rows, sp = 10, 84
    for r_ in range(rows):
        cnt = 6 + r_
        x0 = W / 2 - (cnt - 1) * sp / 2
        for c in range(cnt):
            pegs.append((x0 + c * sp, 120 + r_ * 70))
    balls: list[list[float]] = []
    hue = rnd.random()
    for f in range(n):
        img *= 0.7
        hue += 0.001
        if f % 9 == 0 and len(balls) < 40:
            balls.append([W / 2 + rnd.uniform(-6, 6), 40, rnd.uniform(-0.5, 0.5), 0, rnd.random()])
        for px, py in pegs:
            _disc(img, px, py, 7, (235, 235, 245))
        for b in balls:
            b[3] += 0.42
            b[0] += b[2]
            b[1] += b[3]
            for px, py in pegs:
                dx, dy = b[0] - px, b[1] - py
                d = math.hypot(dx, dy)
                if d < 19:
                    nx, ny = dx / max(d, 0.01), dy / max(d, 0.01)
                    vn = b[2] * nx + b[3] * ny
                    if vn < 0:
                        b[2] -= 1.55 * vn * nx
                        b[3] -= 1.55 * vn * ny
                    b[0], b[1] = px + nx * 19, py + ny * 19
                    b[2] += rnd.uniform(-0.4, 0.4)
            if b[0] < 12 or b[0] > W - 12:
                b[2] *= -0.8
                b[0] = min(W - 12, max(12, b[0]))
            _disc(img, b[0], b[1], 11, _hsv(b[4] + hue))
        balls = [b for b in balls if b[1] < H + 20]
        # лунки внизу
        for k in range(12):
            x = W / 2 - 5.5 * sp + k * sp
            img[H - 70:H, int(x - 3):int(x + 3)] = (120, 120, 140)
        yield np.clip(img, 0, 255).astype(np.uint8)


def gen_neon_road(n: int, rnd: random.Random):
    """Неоновая трасса в стиле synthwave: бесконечная дорога, сетка, закатное солнце, горы."""
    hor = int(H * 0.42)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    sky = np.zeros((H, W, 3), np.float32)
    t = yy / max(1, hor)
    sky[..., 0] = 40 + 160 * t
    sky[..., 1] = 10 + 30 * t
    sky[..., 2] = 80 + 60 * (1 - t)
    sun_r = 190
    sun = ((xx - W / 2) ** 2 + (yy - (hor - 40)) ** 2) < sun_r ** 2
    stripes = ((yy - (hor - 40 - sun_r)) % 34 < 30 - np.clip((yy - (hor - 150)) / 8, 0, 22)) | (yy < hor - 150)
    sun_mask = sun & stripes & (yy < hor)
    mount = np.zeros(W, np.float32)
    for k in range(5):
        mount += np.sin(np.arange(W) / (60 + k * 37) + k * 2.1) * (22 - k * 3)
    mount = hor - 40 - np.abs(mount)
    mount_mask = (yy < hor) & (yy > mount[None, :].repeat(H, 0))
    ground = yy >= hor
    z = 1.0 / np.maximum(0.001, (yy - hor) / (H - hor))
    xw = (xx - W / 2) / np.maximum(1.0, yy - hor)
    vl = ground & (np.abs((xw * 6) - np.round(xw * 6)) < 0.03 * (1 + (yy - hor) / H))
    road = ground & (np.abs(xw) < 0.55)
    base = sky.copy()
    base[sun_mask] = (np.array([255, 120, 60]) * 0.6 + np.array([255, 220, 80]) * 0.4)
    base[mount_mask] = (30, 8, 50)
    base[ground] = (12, 2, 28)
    base[road] *= 0.6
    for f in range(n):
        img = base.copy()
        phase = (z * 0.9 + f * 0.09) % 1.0
        hl = ground & (phase < 0.06 * np.clip(1.4 - z * 0.08, 0.2, 1.4))
        img[hl | vl] = (255, 40, 220)
        dash = road & (np.abs(xw) < 0.03) & ((z * 0.6 + f * 0.18) % 1.0 < 0.5)
        img[dash] = (255, 230, 120)
        yield np.clip(img, 0, 255).astype(np.uint8)


def gen_spiral(n: int, rnd: random.Random):
    """Гипнотическая спираль точек, меняющая цвет."""
    img = np.zeros((H, W, 3), np.float32)
    cx, cy = W / 2, H / 2
    hue = rnd.random()
    for f in range(n):
        img *= 0.75
        t = f / FPS
        for k in range(90):
            a = k * 0.35 + t * 1.6
            r = 8 + k * 4.6 + 18 * math.sin(t * 2 + k * 0.1)
            _disc(img, cx + r * math.cos(a), cy + r * math.sin(a), 6 + k * 0.06, _hsv(hue + k / 90 + t * 0.05))
        yield np.clip(img, 0, 255).astype(np.uint8)


BUILTIN = {"ring_balls": ("Шарики в кольце", gen_ring_balls), "plinko": ("Плинко", gen_plinko),
           "neon_road": ("Неоновая трасса", gen_neon_road), "spiral": ("Цветная спираль", gen_spiral)}


def make_builtin(bid: str, dur: float = DUR, seed: int = 7) -> Path | None:
    name, gen = BUILTIN[bid]
    out = folder("gameplay") / f"builtin_{bid}.mp4"
    if out.exists():
        return out
    tmp = out.with_name(out.stem + ".part.mp4")
    p = _writer(tmp, W, H)
    try:
        for fr in gen(int(dur * FPS), random.Random(seed)):
            p.stdin.write(np.ascontiguousarray(fr).tobytes())
        p.stdin.close()
        p.wait()
    finally:
        if p.poll() is None:
            p.kill()
    if p.returncode != 0 or not tmp.exists():
        return None
    tmp.replace(out)
    m = _meta("gameplay")
    m[out.name] = {"name": name, "builtin": True, "on": m.get(out.name, {}).get("on", True)}
    _save_meta("gameplay", m)
    return out


def ensure_builtin() -> list[Path]:
    with _lock:
        out = []
        for bid in BUILTIN:
            try:
                p = make_builtin(bid)
                if p:
                    out.append(p)
            except Exception:  # noqa: BLE001
                log.exception("footage %s", bid)
        return out


def ensure_builtin_async() -> None:
    if all((folder("gameplay") / f"builtin_{b}.mp4").exists() for b in BUILTIN):
        return
    threading.Thread(target=ensure_builtin, daemon=True, name="footage").start()


def thumb(fid: str, kind: str = "gameplay") -> Path | None:
    p = folder(kind) / Path(fid).name
    if not p.exists():
        return None
    out = paths.CACHE / "thumbs" / ("ft_" + hashlib.md5(str(p).encode()).hexdigest()[:12] + ".jpg")
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-ss", "3", "-i", str(p), "-frames:v", "1",
                        "-vf", "scale=320:-2", "-q:v", "4", str(out)], capture_output=True)
    return out if out.exists() else None


def copy_tree_to(dst: Path) -> None:
    """Для упаковки: свои футажи в папку (экспорт набора)."""
    for kind in KINDS:
        for it in items(kind):
            if not it["builtin"]:
                (dst / kind).mkdir(parents=True, exist_ok=True)
                shutil.copy2(it["file"], dst / kind / Path(it["file"]).name)
