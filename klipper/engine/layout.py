"""Геометрия кадра 1080×1920. Одна и та же для рендера (render.py) и превью в UI (drawClip в app.js).

Координаты источника — в «единицах ширины 1920»: кадр источника = 1920 × (1920·h/w)."""
from __future__ import annotations

import math
import random

W, H = 1080, 1920
SAFE_TOP, SAFE_BOTTOM = 150, 1440
SRC_W = 1920


def even(v: float) -> int:
    return max(2, int(v) // 2 * 2)


def src_h(aspect: float) -> float:
    return SRC_W / aspect


def game_crop(s: dict, aspect: float, out_w: float, out_h: float) -> list[float]:
    """-> [x, y, w, h] в единицах источника (как gameCrop в app.js, только в пикселях)."""
    sw, sh = SRC_W, src_h(aspect)
    zoom = min(50, max(0, s.get("crop_zoom", 0))) / 100
    h = sh * (1 - zoom)
    w = h * out_w / out_h
    if w > sw:
        w = sw
        h = sw * out_h / out_w
    fx, fy = s.get("crop_x", 50) / 100, s.get("crop_y", 50) / 100
    return [(sw - w) * fx, (sh - h) * fy, w, h]


def cover(sw: float, sh: float, dw: float, dh: float) -> list[float]:
    """Средняя часть картинки sw×sh, заполняющая dw×dh: [x, y, w, h]."""
    if sw / sh > dw / dh:
        w = sh * dw / dh
        return [(sw - w) / 2, 0, w, sh]
    h = sw * dh / dw
    return [0, (sh - h) / 2, sw, h]


def fill_band(s: dict) -> int:
    if s.get("frame") != "fill" or not s.get("fill_blur"):
        return 0
    return int(H * min(25, max(5, s.get("fill_band") or 12)) / 100 / 2) * 2


def cam_box(s: dict, aspect: float) -> dict:
    """Вебка в кадре клипа: {x,y,w,h,bottom,game_y,game_h,border}."""
    fc = s.get("facecam") or {"x": 0, "y": 0, "w": 0.262, "h": 0.262}
    cw_share = max(0.5, min(1.0, (s.get("cam_width") or 100) / 100))
    w = even(W * cw_share)
    ch = s.get("cam_height") or 0
    if ch >= 20:
        h = even(H * ch / 100)
    else:
        src_ratio = (fc["h"] * src_h(aspect)) / max(1e-6, fc["w"] * SRC_W)   # h/w вебки в источнике
        h = min(800, max(400, even(w * src_ratio)))
    bottom = s.get("cam_pos") == "bottom"
    x = (W - w) // 2
    if bottom:
        return {"x": x, "y": H - h, "w": w, "h": h, "bottom": True, "game_y": 0, "game_h": H - h, "border": H - h}
    return {"x": x, "y": 0, "w": w, "h": h, "bottom": False, "game_y": h, "game_h": H - h, "border": h}


STACK_CAM_H, STACK_GAME_H = 640, 880


def stack_boxes(s: dict, aspect: float) -> dict:
    """Раскладка «вебка сверху, игра под ней»: вебка на всю ширину, игра — почти весь кадр источника,
    остальное снизу — размытое продолжение игры. Формат как у cam_box (для субтитров и надписи)."""
    ch = s.get("cam_height") or 0
    h = even(H * ch / 100) if ch >= 20 else STACK_CAM_H
    gh = min(H - h, STACK_GAME_H)
    return {"x": 0, "y": 0, "w": W, "h": h, "bottom": False, "game_y": h, "game_h": gh, "border": h}


def _game_crop_x(s: dict, fbox: list[float], aspect: float, game_h: float) -> float:
    """Сдвиг кропа игры (0..100) так, чтобы вебка, стоящая у края источника, не попала в игру второй раз."""
    sw, sh = SRC_W, src_h(aspect)
    w = min(sw, sh * W / game_h)
    free = sw - w
    if free <= 1:
        return s.get("crop_x", 50)
    left, right = fbox[0], fbox[0] + fbox[2]
    if right <= sw * 0.5:
        return min(100.0, right / free * 100)
    if left >= sw * 0.5:
        return max(0.0, (left - w) / free * 100)
    return s.get("crop_x", 50)


def subtitle_base(s: dict, cam: dict | None, cap: tuple[int, int] | None = None, video_box=None) -> int:
    pos = s.get("sub_position", "center")
    size = s.get("sub_size", 78)
    if video_box is not None:      # вкладка «Видео»: внутри видео
        top, height = video_box
        return top + int(height * (0.2 if pos == "top" else 0.5 if pos == "center" else 0.8))
    if cam and cam["bottom"]:
        base = (min(SAFE_BOTTOM - 60, cam["border"] - 90) if pos == "bottom"
                else (150 + min(cam["border"], SAFE_BOTTOM)) // 2 if pos == "center" else 150 + 180)
    else:
        free_top = cam["h"] if cam else 0
        base = (SAFE_BOTTOM - 60 if pos == "bottom"
                else ((free_top + SAFE_BOTTOM) // 2 if free_top else 960) if pos == "center"
                else (free_top + 110 if free_top else 330))
    if cap:
        cy, chh = cap
        if cy - chh / 2 < base + size * 0.6 and cy + chh / 2 > base - size * 0.6:
            base = (int(cy - chh / 2 - size * 0.6 - 12) if cam and cam["bottom"]
                    else int(cy + chh / 2 + size * 0.6 + 12))
    return base


def clamp_y(base: float, shift: float, size: float) -> int:
    half = size / 2 + 8
    return int(max(half, min(H - half, base + (shift or 0))))


def caption_base(s: dict, cam: dict | None, ch: float) -> int:
    if cam:
        return cam["border"]
    if s.get("frame") == "fill":
        return int(150 + 24 + ch / 2)
    return int(656 - 24 - ch / 2)


def stream_geo(s: dict, aspect: float = 16 / 9, fx: dict | None = None) -> dict:
    """Кадр вкладки «Стрим»: куски источника → места в клипе."""
    sh = src_h(aspect)
    frame = s.get("frame", "cam")
    g: dict = {"w": SRC_W, "h": sh, "pieces": [], "under": [], "hide": [], "fx": fx or {}, "frame": frame}
    cam = None
    if frame == "cam":
        cam = cam_box(s, aspect)
        fc = s.get("facecam") or {"x": 0, "y": 0, "w": 0.262, "h": 0.262}
        fbox = [fc["x"] * SRC_W, fc["y"] * sh, fc["w"] * SRC_W, fc["h"] * sh]
        # вебка заполняет свой блок без растяжения: берём середину рамки под форму блока
        cx, cy, cw, chh = cover(fbox[2], fbox[3], cam["w"], cam["h"])
        g["pieces"].append([fbox[0] + cx, fbox[1] + cy, cw, chh, cam["x"], cam["y"], cam["w"], cam["h"]])
        if cam["w"] < W:
            if s.get("cam_bands") == "black":
                pass
            else:
                g["under"].append([fbox[0], fbox[1], fbox[2], fbox[3], 0, cam["y"], W, cam["h"], 24, 0.6])
        if s.get("game_fill") == "anim":
            g["filler"] = [0, cam["game_y"], W, cam["game_h"]]
        else:
            gx, gy, gw, gh = game_crop(s, aspect, W, cam["game_h"])
            g["pieces"].append([gx, gy, gw, gh, 0, cam["game_y"], W, cam["game_h"]])
        g["cam"] = cam
    elif frame == "stack":
        cam = stack_boxes(s, aspect)
        fc = s.get("facecam") or {"x": 0, "y": 0, "w": 0.262, "h": 0.262}
        fbox = [fc["x"] * SRC_W, fc["y"] * sh, fc["w"] * SRC_W, fc["h"] * sh]
        cx, cy, cw, chh = cover(fbox[2], fbox[3], cam["w"], cam["h"])
        g["bg"] = cover(SRC_W, sh, W, H)
        g["blur"], g["dim"] = 28, 0.55
        g["pieces"].append([fbox[0] + cx, fbox[1] + cy, cw, chh, cam["x"], cam["y"], cam["w"], cam["h"]])
        gx, gy, gw, gh = game_crop({**s, "crop_x": _game_crop_x(s, fbox, aspect, cam["game_h"])}, aspect, W, cam["game_h"])
        g["pieces"].append([gx, gy, gw, gh, 0, cam["game_y"], W, cam["game_h"]])
        g["cam"] = cam
    elif frame == "fill":
        band = fill_band(s)
        gx, gy, gw, gh = game_crop(s, aspect, W, H - 2 * band)
        if band:
            g["bg"] = cover(SRC_W, sh, W, H)
            g["blur"], g["dim"] = 28, 0.55
        g["pieces"].append([gx, gy, gw, gh, 0, band, W, H - 2 * band])
    else:  # blur — весь кадр по центру
        vh = int(round(W / aspect / 2)) * 2       # 16:9 → 608, как в превью UI
        y = (H - vh) // 2
        g["bg"] = cover(SRC_W, sh, W, H)
        g["blur"], g["dim"] = 28, 0.55
        g["pieces"].append([0, 0, SRC_W, sh, 0, y, W, vh])
    return g


def picture_box(s: dict, img_w: int, img_h: int) -> list[int] | None:
    """Картинка/гифка поверх кадра стрима: размер — % ширины, x/y — % положения центра."""
    if not img_w or not img_h:
        return None
    w = even(W * s.get("image_size", 40) / 100)
    h = even(w * img_h / img_w)
    cx = W * s.get("image_x", 50) / 100
    cy = H * s.get("image_y", 62) / 100
    return [int(cx - w / 2), int(cy - h / 2), w, h]


def video_layout(s: dict, aspect: float = 16 / 9, img_size=(0, 0)) -> dict:
    """Вкладка «Видео»: видео по центру между надписями, или «Видео + анимация»."""
    title_size = s.get("v_top_size", 84)
    top_on = s.get("v_top_mode", "auto") != "off"
    warn: list[str] = []
    if s.get("v_split"):
        vh = even(H * min(50, max(30, s.get("v_split_h", 40))) / 100)
        if s.get("v_split_pos", "top") == "top":
            video, area = (0, vh), (vh, H - vh)
            seam = vh
        else:
            video, area = (H - vh, vh), (0, H - vh)
            seam = H - vh
        top_y = clamp_y(seam, s.get("v_top_shift", 0), title_size) if top_on else None
        sub_base = subtitle_base({**s, "sub_position": s.get("v_sub_position", "bottom"),
                                  "sub_size": s.get("v_sub_size", 78)}, None, video_box=video)
        return {"split": True, "video": list(video), "area": list(area), "top_y": top_y, "sub_base": sub_base,
                "warn": warn, "top": video[0], "height": video[1]}
    zoom = 1 + min(40, max(0, s.get("v_zoom", 0))) / 100
    vh = min(even(W / aspect * zoom), 1400)
    blocks = []
    lines_top = 2
    top_h = int(title_size * 1.18 * lines_top) if top_on else 0
    bottom_text = (s.get("v_bottom_text") or "").strip()
    bot_h = int(s.get("v_bottom_size", 64) * 1.18 * 2) if bottom_text else 0
    pic = None
    if s.get("v_bottom_image") and img_size[0]:
        pw = even(W * s.get("v_media_size", 60) / 100)
        ph = even(pw * img_size[1] / img_size[0])
        pic = [pw, min(ph, 600)]
    gap = 36
    total = vh + (top_h + gap if top_h else 0) + (pic[1] + gap if pic else 0) + (bot_h + gap if bot_h else 0)
    y = max(SAFE_TOP, (SAFE_TOP + SAFE_BOTTOM - total) // 2)
    top_y = None
    if top_h:
        top_y = clamp_y(y + top_h // 2, s.get("v_top_shift", 0), title_size)
        y += top_h + gap
    vtop = int(max(0, min(H - vh, y + s.get("v_video_shift", 0))))
    y += vh + gap
    picture = None
    if pic:
        py = int(y + s.get("v_media_shift", 0))
        picture = [(W - pic[0]) // 2, py, pic[0], pic[1]]
        y += pic[1] + gap
    bottom_y = None
    if bot_h:
        bottom_y = clamp_y(y + bot_h // 2, s.get("v_bottom_shift", 0), s.get("v_bottom_size", 64))
    if y > SAFE_BOTTOM:
        warn.append("Нижние элементы заходят в зону, где TikTok пишет ник и описание.")
    sub_base = subtitle_base({**s, "sub_position": s.get("v_sub_position", "bottom")}, None, video_box=(vtop, vh))
    return {"split": False, "top": vtop, "height": vh, "top_y": top_y, "bottom_y": bottom_y, "picture": picture,
            "sub_base": sub_base, "warn": warn, "zoom": zoom}


def video_geo(s: dict, aspect: float, lay: dict, fx: dict | None = None) -> dict:
    sh = src_h(aspect)
    g: dict = {"w": SRC_W, "h": sh, "pieces": [], "under": [], "hide": [], "fx": fx or {}, "frame": "video"}
    g["bg"] = cover(SRC_W, sh, W, H)
    g["blur"], g["dim"] = 30, 0.45
    if lay.get("split"):
        vy, vh = lay["video"]
        x, y, w, h = cover(SRC_W, sh, W, vh)
        g["pieces"].append([x, y, w, h, 0, vy, W, vh])
        g["filler"] = [0, lay["area"][0], W, lay["area"][1]]
        g.pop("bg")
    else:
        vh = lay["height"]
        x, y, w, h = cover(SRC_W, sh, W, vh)
        g["pieces"].append([x, y, w, h, 0, lay["top"], W, vh])
    return g


def plain_geo(aspect: float, out_w: int, out_h: int) -> dict:
    """Для мульти-экспорта 1:1 и 16:9: кадр с размытыми полями."""
    sh = src_h(aspect)
    g = {"w": SRC_W, "h": sh, "pieces": [], "under": [], "hide": [], "fx": {}, "frame": "plain", "out": [out_w, out_h]}
    g["bg"] = cover(SRC_W, sh, out_w, out_h)
    g["blur"], g["dim"] = 30, 0.5
    if out_w / out_h > aspect:
        dh = out_h
        dw = even(dh * aspect)
    else:
        dw = out_w
        dh = even(dw / aspect)
    g["pieces"].append([0, 0, SRC_W, sh, (out_w - dw) // 2, (out_h - dh) // 2, dw, dh])
    return g


def add_hide(g: dict, areas: list[list[float]]) -> dict:
    """Области размытия (доли кадра источника) → в единицы источника."""
    g["hide"] = [[a[0] * SRC_W, a[1] * g["h"], a[2] * SRC_W, a[3] * g["h"]] for a in areas or []]
    return g


def random_fx(s: dict, rnd: random.Random | None = None) -> dict:
    r = rnd or random.Random()
    fx: dict = {}
    if s.get("fx_hue"):
        fx["hue"] = round(r.uniform(3, max(3, s.get("fx_hue_max", 12))) * r.choice([-1, 1]), 1)
    if s.get("fx_zoom"):
        fx["zoom"] = round(r.uniform(0.01, max(1, s.get("fx_zoom_max", 6)) / 100), 3)
    if s.get("fx_tilt"):
        fx["tilt"] = round(r.uniform(0.3, max(0.3, s.get("fx_tilt_max", 1.0))) * r.choice([-1, 1]), 2)
    if s.get("fx_grain"):
        fx["grain"] = int(s.get("fx_grain_amount", 8))
    if s.get("fx_vignette"):
        fx["vignette"] = True
    if s.get("fx_sharpen"):
        fx["sharpen"] = True
    if s.get("fx_border"):
        fx["border"] = {"color": s.get("fx_border_color", "#FFFFFF"), "width": int(s.get("fx_border_width", 12))}
    if s.get("fx_progress"):
        fx["progress"] = {"color": s.get("fx_progress_color", "#FFD000"), "pos": s.get("fx_progress_pos", "bottom")}
    if s.get("fx_particles") and s.get("fx_particles") != "off":
        fx["particles"] = s["fx_particles"]
    return fx


def preview_fx(s: dict) -> dict:
    """Для превью — середина диапазонов, без случайности."""
    fx = random_fx(s, random.Random(7))
    if "hue" in fx:
        fx["hue"] = abs(fx["hue"])
    return fx


def zoom_factor(fx: dict) -> float:
    a = abs(fx.get("tilt", 0)) * math.pi / 180
    return max(1 + fx.get("zoom", 0), math.cos(a) + H / W * math.sin(a) + 0.004) if (fx.get("zoom") or fx.get("tilt")) else 1.0


# --- ответы для UI -----------------------------------------------------------------------------------
def _aspect_from_cache() -> float:
    from .. import paths
    p = paths.CACHE / "stream_frame.jpg"
    if p.exists():
        try:
            from PIL import Image
            with Image.open(p) as im:
                return im.size[0] / im.size[1]
        except Exception:  # noqa: BLE001
            pass
    return 16 / 9


def preview_geo(s: dict) -> dict:
    aspect = _aspect_from_cache()
    g = stream_geo(s, aspect, preview_fx(s))
    key = "*"
    areas = (s.get("blur_areas") or {}).get(key) or []
    add_hide(g, areas)
    cam = g.get("cam")
    from .text import measure_caption
    ch = measure_caption(s.get("top_text") or "надпись из клипа", s.get("title_font", "montserrat"), s.get("top_size", 84))
    cap_base = caption_base(s, cam, ch)
    cap = (clamp_y(cap_base, s.get("top_shift", 0), s.get("top_size", 84)), ch) if s.get("top_mode") != "off" else None
    filler = None
    if s.get("frame") == "cam" and s.get("game_fill") == "anim":
        filler = {"anim": s.get("anim", "random"), "opts": {"palette": s.get("anim_palette"), "text": s.get("anim_text")}}
    return {"geo": g, "sub_base": subtitle_base(s, cam, cap), "cap_base": cap_base, "filler": filler}


def frame_layout(s: dict, source: str = "") -> dict:
    from .media import media_size
    aspect = 16 / 9
    if source:
        try:
            from pathlib import Path
            from .media import probe_video
            p = Path(source).expanduser()
            if p.exists():
                w, h, _ = probe_video(p)
                if w and h:
                    aspect = w / h
        except Exception:  # noqa: BLE001
            pass
    img = media_size(s.get("v_bottom_image", "")) if s.get("v_bottom_image") else (0, 0)
    return video_layout(s, aspect, img)
