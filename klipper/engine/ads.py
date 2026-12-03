"""Чужие рекламные интеграции внутри видео: их нельзя брать в нарезку.

Два источника, оба бесплатные и без ключей:
1. SponsorBlock (sponsor.ajay.app) — зрители сами размечают рекламу в YouTube-роликах; точные границы.
2. Транскрипт: плотность «рекламных» слов (промокод, по ссылке в описании, спонсор, регистрируйся, бонус…)
   в окне 25 секунд. Срабатывает и там, где SponsorBlock молчит (Twitch, VK, свежие видео)."""
from __future__ import annotations

import json
import logging
import re
import urllib.parse
import urllib.request

log = logging.getLogger("klipper.ads")

SB_URL = "https://sponsor.ajay.app/api/skipSegments"
SB_CATEGORIES = ["sponsor", "selfpromo", "exclusive_access"]

# (регулярка по нормализованному тексту, вес). Сильные маркеры почти не встречаются вне рекламы.
STRONG = [r"промо ?код", r"\bпромик", r"спонсор", r"реклам", r"интеграц", r"(ссылк\w*|линк\w*) (в|во|под) (описани|закреп|видео)",
          r"по (моей )?ссылке", r"фрибет", r"депозит", r"букмекер", r"\bбк\b", r"казино", r"\bслот", r"\b1 ?win\b",
          r"\bпин ?ап\b", r"вавад", r"кэшбэк", r"кешбек", r"партн[её]р\w* (этого )?(видео|ролика|выпуска)",
          r"use (my )?code", r"promo ?code", r"sponsor", r"link in (the )?description"]
WEAK = [r"скидк", r"бонус", r"регистр", r"приложени", r"скача", r"бесплатн", r"переход\w*", r"подписк", r"тариф",
        r"\bвпн\b", r"\bvpn\b", r"первы\w* (заказ|месяц|депозит)", r"акци[яи]", r"предложени", r"установи", r"ставк"]
_STRONG = [re.compile(x) for x in STRONG]
_WEAK = [re.compile(x) for x in WEAK]


def _norm(t: str) -> str:
    return re.sub(r"[^\w ]+", " ", t.lower().replace("ё", "е")).strip()


def video_id(url: str) -> str | None:
    m = re.search(r"(?:v=|youtu\.be/|shorts/|live/)([\w-]{11})", url or "")
    return m.group(1) if m else None


def sponsorblock(url: str, timeout: float = 6.0) -> list[list[float]]:
    """Размеченные зрителями рекламные куски YouTube-видео. Нет данных или нет связи — пустой список."""
    vid = video_id(url)
    if not vid:
        return []
    q = urllib.parse.urlencode({"videoID": vid, "categories": json.dumps(SB_CATEGORIES)})
    try:
        req = urllib.request.Request(f"{SB_URL}?{q}", headers={"User-Agent": "Klipper"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
    except Exception as e:  # noqa: BLE001  (404 = разметки нет, это нормально)
        log.info("sponsorblock: %s", getattr(e, "code", type(e).__name__))
        return []
    out = []
    for it in data or []:
        seg = it.get("segment") or []
        if len(seg) == 2 and seg[1] > seg[0]:
            out.append([float(seg[0]), float(seg[1])])
    return merge(out)


def from_transcript(tr: dict | None, window: float = 25.0, step: float = 5.0) -> list[list[float]]:
    """Куски, где реклама звучит словами. Окно засчитывается, если в нём ≥1 сильный маркер и сумма весов ≥ 5."""
    segs = (tr or {}).get("segments") or []
    if not segs:
        return []
    items = [(float(sg["s"]), float(sg["e"]), _norm(sg.get("text", ""))) for sg in segs]
    end = items[-1][1]
    hits = []
    t = 0.0
    while t < end:
        txt = " ".join(x[2] for x in items if x[1] > t and x[0] < t + window)
        strong = sum(len(r.findall(txt)) for r in _STRONG)
        weak = sum(1 for r in _WEAK if r.search(txt))
        if strong >= 1 and strong * 3 + weak >= 5:
            # точнее: от первой до последней реплики окна с маркером
            marked = [x for x in items if x[1] > t and x[0] < t + window
                      and (any(r.search(x[2]) for r in _STRONG) or any(r.search(x[2]) for r in _WEAK))]
            if marked:
                hits.append([marked[0][0], marked[-1][1]])
        t += step
    return merge(hits, gap=8.0)


def merge(segs: list[list[float]], gap: float = 1.0) -> list[list[float]]:
    out: list[list[float]] = []
    for a, b in sorted(segs):
        if out and a <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def blocked(tr: dict | None, sb: list[list[float]] | None, pad_before: float = 4.0, pad_after: float = 6.0) -> list[list[float]]:
    """Итоговые запретные интервалы (время файла) с запасом: перед рекламой обычно «подводка», после — возврат."""
    segs = list(sb or []) + from_transcript(tr)
    return merge([[max(0.0, a - pad_before), b + pad_after] for a, b in segs])


def overlaps(a: float, b: float, segs: list[list[float]]) -> bool:
    return any(a < y and x < b for x, y in segs)
