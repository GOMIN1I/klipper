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


def _static_box(frames: list[np.ndarray], cx: float, cy: float, fw: float, fh: float) -> dict | None:
    """Точная рамка вебки: граница оверлея неподвижна на всех кадрах, а картинка игры вокруг — нет.
    Край = линия, где на всех кадрах есть перепад яркости почти по всей длине рамки вокруг лица.
    -> доли кадра или None (тогда рамка прикидывается по размеру лица)."""
    if len(frames) < 3:
        return None
    try:
        import cv2
        H, W = frames[0].shape[:2]
        gray = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32) for f in frames]
        kx, ky = np.ones((1, 3), np.uint8), np.ones((3, 1), np.uint8)
        keep = 0.999 if len(frames) <= 6 else 0.6        # на многих кадрах допускаем, что на части край едва виден
        gx = np.mean([cv2.dilate(np.abs(np.diff(g, axis=1)), kx) > 5 for g in gray], axis=0) >= keep   # H × W-1
        gy = np.mean([cv2.dilate(np.abs(np.diff(g, axis=0)), ky) > 5 for g in gray], axis=0) >= keep   # H-1 × W
        need = 0.88
        r0, r1 = max(0, int(cy - fh)), min(H, int(cy + fh))
        c0, c1 = max(0, int(cx - fw)), min(W, int(cx + fw))
        vert = gx[r0:r1].mean(axis=0)          # доля строк рядом с лицом, где в этом столбце есть край
        horiz = gy[:, c0:c1].mean(axis=1)

        def after(prof, lo, hi):               # ближайший к лицу край за его границей
            lo, hi = max(0, int(lo)), min(len(prof), int(hi))
            idx = np.where(prof[lo:hi] >= need)[0]
            return int(lo + idx[0]) if len(idx) else None

        def before(prof, lo, hi):
            lo, hi = max(0, int(lo)), min(len(prof), int(hi))
            idx = np.where(prof[lo:hi] >= need)[0]
            return int(lo + idx[-1]) if len(idx) else None

        right = after(vert, cx + fw * 0.7, W * 0.5)
        if right is None:       # рядом тёмная сцена фильма — край виден не на всех строках; берём край послабее
            need = 0.7
            right = after(vert, cx + fw * 0.7, W * 0.5)
            need = 0.88
        left = before(vert, 0, cx - fw * 0.7)
        top = before(horiz, 0, cy - fh * 0.7)
        if right is None and top is None:
            return None
        x0 = left if left is not None else 0
        y0 = top if top is not None else 0
        x1 = right if right is not None else min(W, cx + fw * 1.6)
        bw0 = x1 - x0
        # нижний край: из всех кандидатов берём тот, что даёт 16:9 или 4:3 (край внутри кадра вебки — не он)
        lo = int(cy + fh * 0.7)
        cand = [lo + int(i) for i in np.where(horiz[lo:int(H * 0.6)] >= need)[0]] if lo < H * 0.6 else []
        want = [bw0 * 9 / 16, bw0 * 3 / 4]
        best_b = min(cand, key=lambda yy: min(abs(yy - y0 - w) for w in want), default=None)
        if best_b is not None and min(abs(best_b - y0 - w) for w in want) <= 0.05 * bw0:
            bottom = best_b
        else:
            bottom = None
        if bottom is None and right is not None and cand:
            # вебка не 16:9 и не 4:3 (у Зубарева 6:5): низ рамки — там, где кончается её правый край.
            # Выше низа вертикальный край оверлея есть почти на всех строках, ниже (уже фильм/игра) — нет.
            col = gx[:, max(0, right - 1):right + 2].max(axis=1)
            span = int(H * 0.08)

            def score(yy):
                above = col[y0:yy].mean() if yy > y0 else 0
                below = col[yy + 2:min(H, yy + 2 + span)].mean() if yy + 2 < H else 1
                return above - below
            sb = max(cand, key=score)
            if score(sb) >= 0.45 and 0.9 <= bw0 / max(1, sb - y0) <= 2.0:
                bottom = sb
        if bottom is not None:
            y1 = bottom
        elif right is not None:
            y1 = min(H, y0 + bw0 * 9 / 16)                 # нижний край не виден: вебки почти всегда 16:9
        else:
            y1 = min(H, cy + fh * 1.6)
        bw, bh = x1 - x0, y1 - y0
        if not (W * 0.08 <= bw <= W * 0.45 and H * 0.08 <= bh <= H * 0.5):
            return None
        return {"x": round(x0 / W, 4), "y": round(y0 / H, 4), "w": round(bw / W, 4), "h": round(bh / H, 4)}
    except Exception:  # noqa: BLE001
        log.debug("static box failed", exc_info=True)
        return None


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
    exact = _static_box(frames, cx, cy, fw, fh)
    if exact:
        return exact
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
