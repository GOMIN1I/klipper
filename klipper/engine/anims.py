"""Залипательные анимации и частицы: рисуем numpy/OpenCV → ffmpeg (h264), кэш по параметрам.
Кульминация (попадание в угол, побег из кольца) подстраивается под длину клипа (≈85 % длины)."""
from __future__ import annotations

import base64
import hashlib
import math
import random
import subprocess
from pathlib import Path

import cv2
import numpy as np

from .. import assets, paths

FPS = 30


def _pal(s: dict) -> list[tuple[int, int, int]]:
    cols = assets.PALETTES.get(s.get("anim_palette") or "rainbow", assets.PALETTES["rainbow"])
    out = []
    for h in cols:
        h = h.lstrip("#")
        out.append((int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16)))   # BGR
    return out


def _writer(path: Path, w: int, h: int):
    return subprocess.Popen([paths.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo",
                             "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-",
                             *_enc_args(), "-pix_fmt", "yuv420p", str(path)], stdin=subprocess.PIPE)


def _enc_args() -> list[str]:
    from .render import encoder_args
    return encoder_args("4M")


def _text_layer(text: str, w: int, h: int) -> tuple[np.ndarray, np.ndarray] | None:
    if not text:
        return None
    from PIL import Image
    from .text import draw_block
    img = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw_block(img, text, "montserrat", 70, 150, stroke_k=0.12)
    img = img.crop((0, 0, 1080, 300)).resize((w, int(300 * w / 1080)))
    a = np.asarray(img).astype(np.float32)
    bgr = a[..., [2, 1, 0]]
    alpha = a[..., 3:4] / 255
    return bgr, alpha


def _logo(path: str, size: int) -> tuple[np.ndarray, np.ndarray] | None:
    if not path or not Path(path).exists():
        return None
    from PIL import Image
    try:
        with Image.open(path) as im:
            im = im.convert("RGBA")
            im.thumbnail((size, size))
            a = np.asarray(im).astype(np.float32)
        return a[..., [2, 1, 0]], a[..., 3:4] / 255
    except Exception:  # noqa: BLE001
        return None


def _blit(frame: np.ndarray, layer, x: int, y: int) -> None:
    if layer is None:
        return
    bgr, al = layer
    h, w = bgr.shape[:2]
    H, W = frame.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(W, x + w), min(H, y + h)
    if x1 <= x0 or y1 <= y0:
        return
    sb = bgr[y0 - y:y1 - y, x0 - x:x1 - x]
    sa = al[y0 - y:y1 - y, x0 - x:x1 - x]
    roi = frame[y0:y1, x0:x1].astype(np.float32)
    frame[y0:y1, x0:x1] = (roi * (1 - sa) + sb * sa).astype(np.uint8)


def _tri(v: float, L: float) -> float:
    m = v % (2 * L)
    return m if m <= L else 2 * L - m


# --- симуляции ---------------------------------------------------------------------------------------
def gen_corner(w, h, n, s, rnd):
    pal = _pal(s)
    size = int(min(w, h) * 0.22)
    logo = _logo(s.get("anim_logo", ""), size)
    bw, bh = (logo[0].shape[1], logo[0].shape[0]) if logo else (size, int(size * 0.6))
    Lx, Ly = w - bw, h - bh
    tc = n / FPS * 0.85
    x0, y0 = rnd.uniform(0.2, 0.8) * Lx, rnd.uniform(0.2, 0.8) * Ly
    speed = min(w, h) * 0.45
    mx = max(1, round((x0 + speed * tc) / (2 * Lx)))
    my = max(1, round((y0 + speed * 0.8 * tc) / (2 * Ly)))
    vx, vy = (2 * mx * Lx - x0) / tc, (2 * my * Ly - y0) / tc
    text = _text_layer(s.get("anim_text") or "", w, h)
    col_i = 0
    prev_bounce = (0, 0)
    for i in range(n):
        t = i / FPS
        x, y = _tri(x0 + vx * t, Lx), _tri(y0 + vy * t, Ly)
        bx, by = int((x0 + vx * t) // Lx), int((y0 + vy * t) // Ly)
        if (bx, by) != prev_bounce:
            col_i += 1
            prev_bounce = (bx, by)
        f = np.full((h, w, 3), 18, np.uint8)
        f[:] = (30, 16, 20)
        flash = max(0.0, 1 - abs(t - tc) * 2) if t >= tc - 0.05 else 0
        if flash:
            f[:] = np.clip(f.astype(int) + int(200 * flash), 0, 255)
        if logo:
            _blit(f, logo, int(x), int(y))
        else:
            c = pal[col_i % len(pal)]
            cv2.rectangle(f, (int(x), int(y)), (int(x + bw), int(y + bh)), c, -1, cv2.LINE_AA)
            cv2.putText(f, "DVD", (int(x + bw * 0.14), int(y + bh * 0.68)), cv2.FONT_HERSHEY_DUPLEX, bw / 110,
                        (20, 20, 20), max(2, bw // 45), cv2.LINE_AA)
        _blit(f, text, 0, 0)
        yield f


def gen_balls(w, h, n, s, rnd):
    pal = _pal(s)
    r0 = min(w, h) * 0.035
    cx, cy, R = w / 2, h * 0.55, min(w, h) * 0.42
    balls = [{"p": np.array([cx + rnd.uniform(-R / 3, R / 3), cy - R / 2]), "v": np.array([rnd.uniform(-200, 200), 0.0]),
              "c": pal[0], "r": r0}]
    text = _text_layer(s.get("anim_text") or "", w, h)
    g = np.array([0, 900.0]) * (h / 960)
    trail = np.zeros((h, w, 3), np.float32)
    for i in range(n):
        dt = 1 / FPS
        new = []
        for b in balls:
            b["v"] = b["v"] + g * dt
            b["p"] = b["p"] + b["v"] * dt
            d = b["p"] - np.array([cx, cy])
            dist = np.linalg.norm(d)
            if dist + b["r"] > R:
                nrm = d / (dist + 1e-6)
                b["p"] = np.array([cx, cy]) + nrm * (R - b["r"])
                b["v"] = (b["v"] - 2 * np.dot(b["v"], nrm) * nrm) * 1.01
                if len(balls) + len(new) < 60:
                    new.append({"p": b["p"].copy(), "v": b["v"] * np.array([-0.9, 1.0]) + rnd.uniform(-60, 60),
                                "c": pal[(len(balls) + len(new)) % len(pal)], "r": r0})
        balls += new
        trail *= 0.86
        for b in balls:
            cv2.circle(trail, (int(b["p"][0]), int(b["p"][1])), int(b["r"]), b["c"], -1, cv2.LINE_AA)
        f = np.full((h, w, 3), (24, 14, 16), np.uint8)
        cv2.circle(f, (int(cx), int(cy)), int(R), (230, 230, 230), max(2, w // 160), cv2.LINE_AA)
        f = np.maximum(f, trail.clip(0, 255).astype(np.uint8))
        cv2.putText(f, str(len(balls)), (int(cx - w * 0.06), int(cy + h * 0.02)), cv2.FONT_HERSHEY_DUPLEX, w / 300,
                    (255, 255, 255), max(2, w // 120), cv2.LINE_AA)
        _blit(f, text, 0, 0)
        yield f


def gen_escape(w, h, n, s, rnd):
    pal = _pal(s)
    cx, cy, R = w / 2, h * 0.55, min(w, h) * 0.4
    r = min(w, h) * 0.04
    p = np.array([cx, cy - R * 0.3])
    v = np.array([rnd.uniform(-300, 300), rnd.uniform(-100, 100)]) * (w / 540)
    g = np.array([0, 700.0]) * (h / 960)
    tc = n / FPS * 0.85
    spin = 1.3
    gap = 0.5
    text = _text_layer(s.get("anim_text") or "", w, h)
    escaped = False
    hits = 0
    for i in range(n):
        t = i / FPS
        dt = 1 / FPS
        v = v + g * dt
        p = p + v * dt
        d = p - np.array([cx, cy])
        dist = np.linalg.norm(d)
        if not escaped and dist + r > R:
            if t >= tc:
                escaped = True
            else:
                nrm = d / (dist + 1e-6)
                p = np.array([cx, cy]) + nrm * (R - r)
                v = (v - 2 * np.dot(v, nrm) * nrm) * 1.02
                hits += 1
        f = np.full((h, w, 3), (26, 12, 20), np.uint8)
        ang = (spin * t) % (2 * math.pi)
        if escaped:
            ga = math.atan2(d[1], d[0])
        else:
            ga = ang
        if not escaped or t < tc + 1.5:
            a0 = math.degrees(ga + gap / 2)
            cv2.ellipse(f, (int(cx), int(cy)), (int(R), int(R)), 0, a0, a0 + 360 - math.degrees(gap),
                        pal[hits % len(pal)], max(3, w // 90), cv2.LINE_AA)
        cv2.circle(f, (int(p[0]), int(p[1])), int(r), (255, 255, 255), -1, cv2.LINE_AA)
        if escaped:
            k = min(1.0, (t - tc) * 2)
            cv2.putText(f, "ESCAPE!", (int(w * 0.18), int(h * 0.2)), cv2.FONT_HERSHEY_DUPLEX,
                        w / 300 * k + 0.01, pal[0], max(2, w // 100), cv2.LINE_AA)
        _blit(f, text, 0, 0)
        yield f


# --- спокойные ---------------------------------------------------------------------------------------
def gen_waves(w, h, n, s, rnd):
    pal = _pal(s)
    yy = np.linspace(0, 1, h)[:, None]
    xx = np.linspace(0, 1, w)[None, :]
    for i in range(n):
        t = i / FPS
        f = np.zeros((h, w, 3), np.float32)
        for k, c in enumerate(pal[:4]):
            wave = 0.5 + 0.08 * np.sin(xx * 6 + t * (0.6 + k * 0.2) + k) + k * 0.1 - 0.15
            mask = (yy > wave).astype(np.float32)
            f = f * (1 - mask[..., None] * 0.6) + mask[..., None] * np.array(c) * 0.6
        yield f.clip(0, 255).astype(np.uint8)


def gen_gradient(w, h, n, s, rnd):
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    for i in range(n):
        t = i / FPS
        hue = ((xx / w * 40 + yy / h * 60 + t * 25) % 180).astype(np.uint8)
        hsv = np.dstack([hue, np.full_like(hue, 150), np.full_like(hue, 200)])
        yield cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)


def gen_stars(w, h, n, s, rnd):
    pal = _pal(s)
    k = 160
    pts = np.column_stack([rnd_arr(rnd, k) * w - w / 2, rnd_arr(rnd, k) * h - h / 2, rnd_arr(rnd, k) * 0.9 + 0.1])
    for i in range(n):
        f = np.full((h, w, 3), (30, 10, 12), np.uint8)
        pts[:, 2] -= 0.006
        pts[pts[:, 2] <= 0.02, 2] = 1.0
        for j, (x, y, z) in enumerate(pts):
            sx, sy = int(w / 2 + x / z * 0.3), int(h / 2 + y / z * 0.3)
            if 0 <= sx < w and 0 <= sy < h:
                cv2.circle(f, (sx, sy), max(1, int(3 / z)), pal[j % len(pal)], -1, cv2.LINE_AA)
        yield f


def rnd_arr(rnd: random.Random, k: int) -> np.ndarray:
    return np.array([rnd.random() for _ in range(k)])


GENS = {"corner": gen_corner, "balls": gen_balls, "escape": gen_escape, "waves": gen_waves, "gradient": gen_gradient,
        "stars": gen_stars}


def resolve(anim: str, seed: int = 0) -> str:
    if anim == "random":
        return random.Random(seed).choice([a["id"] for a in assets.SIMS])
    return anim if anim in GENS or anim == "own" or anim.startswith("fg:") else "corner"


def make(anim: str, s: dict, w: int, h: int, dur: float, seed: int = 0) -> Path | None:
    anim = resolve(anim, seed)
    if anim.startswith("fg:"):
        from .. import footage
        return footage.pick_group(anim, seed)
    if anim == "own":
        f = s.get("anim_file")
        return Path(f) if f and Path(f).exists() else None
    w, h = max(2, w // 4 * 2), max(2, h // 4 * 2)        # полразмера: потом масштабируется
    key = hashlib.md5(f"{anim}|{w}|{h}|{dur:.1f}|{seed}|{s.get('anim_palette')}|{s.get('anim_text')}|"
                      f"{s.get('anim_logo')}".encode()).hexdigest()[:14]
    out = paths.ANIMS / f"{anim}_{key}.mp4"
    if out.exists():
        return out
    n = int(dur * FPS) + 2
    tmp = out.with_suffix(".part.mp4")
    p = _writer(tmp, w, h)
    try:
        for f in GENS[anim](w, h, n, s, random.Random(seed)):
            p.stdin.write(np.ascontiguousarray(f).tobytes())
        p.stdin.close()
        p.wait()
    finally:
        if p.poll() is None:
            p.kill()
    if p.returncode != 0:
        return None
    tmp.rename(out)
    return out


def sample(anim: str, s: dict, small: bool = False) -> Path | None:
    if small:
        return make(anim, s, 360, 360, 6.0)
    if s.get("mode") == "video" or s.get("v_split") is not None and anim and s.get("v_split"):
        h = int(1920 * (1 - min(50, max(30, s.get("v_split_h", 40))) / 100))
        return make(anim, s, 1080, h, 10.0)
    from .layout import cam_box
    cam = cam_box(s, 16 / 9)
    return make(anim, s, 1080, cam["game_h"], 10.0)


def thumbs() -> dict:
    out = {}
    for a in assets.SIMS + assets.ANIMS:
        p = paths.ANIMS / f"thumb_{a['id']}.jpg"
        if not p.exists():
            g = GENS[a["id"]](160, 160, 40, {"anim_palette": "rainbow"}, random.Random(1))
            f = None
            for f in g:
                pass
            if f is not None:
                cv2.imwrite(str(p), f)
        if p.exists():
            out[a["id"]] = "data:image/jpeg;base64," + base64.b64encode(p.read_bytes()).decode()
    from .. import footage
    for g in footage.groups():
        th = footage.thumb(g["first"])
        if th:
            out[g["id"]] = "data:image/jpeg;base64," + base64.b64encode(th.read_bytes()).decode()
    return out


# --- частицы (поверх клипа, чёрный фон вырезается colorkey) ----------------------------------------------
def particles(pid: str, w: int = 540, h: int = 960, dur: float = 6.0) -> Path | None:
    out = paths.ANIMS / f"particles_{pid}_{w}x{h}.mp4"
    if out.exists():
        return out
    rnd = random.Random(3)
    k = 70
    pts = [[rnd.random() * w, rnd.random() * h, rnd.uniform(0.5, 1.5), rnd.random() * 6.28] for _ in range(k)]
    n = int(dur * FPS)
    tmp = out.with_suffix(".part.mp4")
    p = _writer(tmp, w, h)
    for i in range(n):
        f = np.zeros((h, w, 3), np.uint8)
        for q in pts:
            if pid == "snow":
                q[1] = (q[1] + q[2] * 2) % h
                q[0] += math.sin(i / 20 + q[3]) * 0.6
                cv2.circle(f, (int(q[0]) % w, int(q[1])), int(1 + q[2] * 2), (255, 255, 255), -1, cv2.LINE_AA)
            elif pid == "sparks":
                q[1] = (q[1] - q[2] * 3) % h
                a = 0.5 + 0.5 * math.sin(i / 4 + q[3])
                cv2.circle(f, (int(q[0]), int(q[1])), int(1 + q[2] * 1.5), (60, int(180 * a) + 60, 255), -1, cv2.LINE_AA)
            else:
                q[1] = (q[1] - q[2] * 1.5) % h
                c = (int(q[0]), int(q[1]))
                rr = int(4 + q[2] * 4)
                cv2.circle(f, (c[0] - rr // 2, c[1]), rr // 2 + 1, (110, 60, 255), -1, cv2.LINE_AA)
                cv2.circle(f, (c[0] + rr // 2, c[1]), rr // 2 + 1, (110, 60, 255), -1, cv2.LINE_AA)
                pts_h = np.array([[c[0] - rr, c[1] + 1], [c[0] + rr, c[1] + 1], [c[0], c[1] + rr + 2]], np.int32)
                cv2.fillConvexPoly(f, pts_h, (110, 60, 255), cv2.LINE_AA)
        p.stdin.write(f.tobytes())
    p.stdin.close()
    p.wait()
    if p.returncode != 0:
        return None
    tmp.rename(out)
    return out


def particles_sample(pid: str) -> Path | None:
    if not pid or pid == "off":
        return None
    return particles(pid)
