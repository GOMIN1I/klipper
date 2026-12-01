"""Поиск вебки стримера по лицу (OpenCV FaceDetectorYN + YuNet) — в каждом клипе и для рамки в настройках."""
from __future__ import annotations

import logging

import numpy as np

from .. import paths

log = logging.getLogger("klipper.facecam")
_det = None


def _detector(w: int, h: int):
    global _det
    import cv2
    if _det is None:
        _det = cv2.FaceDetectorYN.create(str(paths.YUNET), "", (w, h), 0.6, 0.3, 50)
    _det.setInputSize((w, h))
    return _det


def faces(img: np.ndarray) -> list[tuple[float, float, float, float, float]]:
    """-> [(x, y, w, h, уверенность)] в пикселях img."""
    h, w = img.shape[:2]
    try:
        _, f = _detector(w, h).detect(img)
    except Exception:  # noqa: BLE001
        log.debug("yunet failed", exc_info=True)
        return []
    if f is None:
        return []
    return [(float(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[14])) for r in f]


def find_cam(frames: list[np.ndarray]) -> dict | None:
    """Вебка = небольшое лицо, стабильно сидящее в одном месте кадра на нескольких кадрах.
    -> {x,y,w,h} долями кадра (рамка вебки вокруг лица) или None."""
    if not frames:
        return None
    H, W = frames[0].shape[:2]
    hits = []
    for fr in frames:
        for x, y, w, h, sc in faces(fr):
            if w < W * 0.025 or w > W * 0.35:      # крупное лицо на весь кадр — это не вебка, а сам ролик
                continue
            hits.append((x + w / 2, y + h / 2, w, h, sc))
    if not hits:
        return None
    pts = np.array(hits)
    # самая плотная группа центров
    best, best_n = None, 0
    for c in pts:
        d = np.hypot(pts[:, 0] - c[0], pts[:, 1] - c[1])
        grp = pts[d < W * 0.05]
        if len(grp) > best_n:
            best, best_n = grp, len(grp)
    if best_n < max(2, len(frames) // 3):
        return None
    cx, cy = np.median(best[:, 0]), np.median(best[:, 1])
    fw, fh = np.median(best[:, 2]), np.median(best[:, 3])
    # типичная вебка: лицо ~ 1/3 ширины рамки, рамка 4:3 или 16:9
    bw = min(W * 0.4, fw * 3.2)
    bh = min(H * 0.45, bw * 3 / 4)
    x0 = max(0, min(W - bw, cx - bw / 2))
    y0 = max(0, min(H - bh, cy - bh * 0.45))
    # прижать к ближайшему краю, если вебка рядом с ним (так обычно и стоит)
    if x0 < W * 0.06:
        x0 = 0
    if x0 + bw > W * 0.94:
        x0 = W - bw
    if y0 < H * 0.06:
        y0 = 0
    if y0 + bh > H * 0.94:
        y0 = H - bh
    return {"x": round(x0 / W, 4), "y": round(y0 / H, 4), "w": round(bw / W, 4), "h": round(bh / H, 4)}
