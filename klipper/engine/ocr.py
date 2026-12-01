"""Автопоиск рекламы казино/букмекеров в кадре: распознавание текста Apple Vision (встроено в macOS, без моделей)."""
from __future__ import annotations

import logging
from pathlib import Path

from .scoring import CASINO, norm

log = logging.getLogger("klipper.ocr")

BRANDS = ["1xbet", "1хбет", "melbet", "мелбет", "pinup", "pin-up", "пинап", "fonbet", "фонбет", "winline", "винлайн",
          "leon", "леон", "betboom", "бетбум", "pari", "пари", "stake", "vavada", "вавада", "joycasino", "азино", "azino",
          "gg.bet", "ggbet", "parimatch", "париматч", "olimp", "олимп", "liga stavok", "лига ставок", "casino", "bet",
          "промокод", "promo", "бонус", "фриспин", "депозит", "x100", "слоты", "slots"]


def read_text(path: Path) -> list[tuple[str, list[float]]]:
    """-> [(текст, [x, y, w, h] долями, y сверху)]"""
    try:
        import Quartz
        import Vision
        from Foundation import NSURL
    except ImportError:
        return []
    url = NSURL.fileURLWithPath_(str(path))
    src = Quartz.CGImageSourceCreateWithURL(url, None)
    if src is None:
        return []
    img = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    req.setRecognitionLanguages_(["ru-RU", "en-US"])
    req.setUsesLanguageCorrection_(False)
    h = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(img, None)
    ok, err = h.performRequests_error_([req], None)
    if not ok:
        log.info("vision failed: %s", err)
        return []
    out = []
    for r in req.results() or []:
        cand = r.topCandidates_(1)
        if not cand:
            continue
        t = str(cand[0].string())
        bb = r.boundingBox()
        x, y, w, hh = bb.origin.x, bb.origin.y, bb.size.width, bb.size.height
        out.append((t, [x, 1 - y - hh, w, hh]))
    return out


def find_ads(path: Path) -> list[list[float]]:
    hits = []
    for t, box in read_text(path):
        n = norm(t).replace(" ", "")
        low = t.lower()
        if any(b.replace(" ", "") in n for b in BRANDS) or any(c in low for c in CASINO):
            x, y, w, h = box
            pad = 0.012
            hits.append([round(max(0, x - pad), 4), round(max(0, y - pad), 4),
                         round(min(1 - max(0, x - pad), w + 2 * pad), 4), round(min(1 - max(0, y - pad), h + 2 * pad), 4)])
    return hits
