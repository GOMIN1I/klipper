"""Чистая логика без БД и браузера: слоты расписания и подписи к постам."""
from __future__ import annotations

import random
import re
from datetime import date, datetime, timedelta

CAPTION_LIMITS = {"tiktok": 2200, "instagram": 2200, "youtube": 5000, "vk": 2000}
TITLE_LIMIT = {"youtube": 100}
HASHTAG_LIMITS = {"instagram": 30, "youtube": 15}      # больше 15 — YouTube игнорирует все теги

_WIN_RE = re.compile(r"^\s*(\d{1,2})[:.](\d{2})\s*[-–—]\s*(\d{1,2})[:.](\d{2})\s*$")


# --- окна публикации --------------------------------------------------------------------------------
def parse_window(w: str) -> tuple[int, int] | None:
    """'18:00-23:30' → (1080, 1410) минут от полуночи; '22:00-02:00' → (1320, 1560) — через полночь."""
    m = _WIN_RE.match(str(w or ""))
    if not m:
        return None
    h1, m1, h2, m2 = map(int, m.groups())
    if h1 > 24 or h2 > 24 or m1 > 59 or m2 > 59:
        return None
    a, b = h1 * 60 + m1, h2 * 60 + m2
    if a >= 1440:
        return None
    if b <= a:
        b += 1440
    return a, b


def parse_windows(ws) -> list[tuple[int, int]]:
    out = sorted(p for p in (parse_window(w) for w in (ws or [])) if p)
    return out or [(0, 1440)]


def _day_spans(day: date, wins: list[tuple[int, int]]) -> list[tuple[float, float]]:
    base = datetime(day.year, day.month, day.day)
    return [((base + timedelta(minutes=a)).timestamp(), (base + timedelta(minutes=b)).timestamp()) for a, b in wins]


def _at(spans: list[tuple[float, float]], offset: float) -> float:
    """Точка на «склеенных» окнах дня: offset секунд от начала первого окна."""
    for a, b in spans:
        if offset <= b - a:
            return a + offset
        offset -= b - a
    return spans[-1][1]


def _day_of(t: float) -> date:
    return datetime.fromtimestamp(t).date()


def plan_slots(cfg: dict, taken: list[float], n: int, now: float, rnd: random.Random | None = None,
               lead_sec: float = 120, horizon_days: int = 120) -> list[float]:
    """n ближайших свободных моментов для одного аккаунта.

    cfg: windows, per_day, min_gap_min. taken — уже занятые моменты этого аккаунта (запланированные и
    опубликованные): они учитываются и в лимите на день, и в минимальном интервале. Внутри дня посты
    раскладываются равномерно по окнам, с небольшим случайным сдвигом (rnd), чтобы не выглядеть роботом.
    """
    if n <= 0:
        return []
    wins = parse_windows(cfg.get("windows"))
    per_day = max(1, int(cfg.get("per_day") or 1))
    gap = max(0.0, float(cfg.get("min_gap_min") or 0)) * 60
    taken_all = list(taken)
    per: dict[date, int] = {}
    for t in taken_all:
        per[_day_of(t)] = per.get(_day_of(t), 0) + 1
    earliest = now + lead_sec
    out: list[float] = []

    def ok(t: float) -> bool:
        return t >= earliest and per.get(_day_of(t), 0) < per_day and all(abs(t - x) >= gap for x in taken_all) \
            and t not in taken_all

    start = _day_of(now) - timedelta(days=1)          # окно «вчера 22:00–02:00» может задеть сегодня
    for d in range(horizon_days + 1):
        day = start + timedelta(days=d)
        spans = _day_spans(day, wins)
        total = sum(b - a for a, b in spans)
        if total <= 0 or spans[-1][1] < earliest:
            continue
        step = total / per_day
        ideals = []
        for i in range(per_day):
            off = (i + 0.5) * step
            if rnd is not None:
                off += rnd.uniform(-1, 1) * min(600.0, step / 4)
            ideals.append(_at(spans, min(max(off, 0.0), total)))
        grid = []
        off = 0.0
        while off <= total:
            grid.append(_at(spans, off))
            off += 300
        for cand in ideals + grid:
            if len(out) >= n:
                break
            if ok(cand):
                out.append(cand)
                taken_all.append(cand)
                per[_day_of(cand)] = per.get(_day_of(cand), 0) + 1
        if len(out) >= n:
            break
    return sorted(out)


# --- подписи -------------------------------------------------------------------------------------------
def _tags_list(v) -> list[str]:
    if not v:
        return []
    if isinstance(v, str):
        v = re.split(r"[\s,;]+", v)
    out = []
    for t in v:
        t = str(t).strip().lstrip("#").strip()
        if t:
            out.append("#" + t)
    return out


def _dedupe(tags: list[str]) -> list[str]:
    seen, out = set(), []
    for t in tags:
        k = t.lower()
        if k not in seen:
            seen.add(k)
            out.append(t)
    return out


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    sp = max(cut.rfind(" "), cut.rfind("\n"))
    if sp > limit - 40:
        cut = cut[:sp]
    return cut.rstrip(" ,.-—\n")


def _limit_hashtags(text: str, n: int) -> str:
    count = 0

    def repl(m):
        nonlocal count
        count += 1
        return m.group(0) if count <= n else ""
    text = re.sub(r"(?<![\w#])#[\w\d_]+", repl, text)
    return re.sub(r"[ \t]{2,}", " ", text)


def clip_fields(clip: dict) -> dict:
    m = clip.get("meta") or {}
    tags = m.get("hashtags") or []
    return {"title": (m.get("title") or clip.get("title") or clip.get("src_title") or "").strip(),
            "description": (m.get("description") or "").strip(),
            "hashtags": " ".join(_tags_list(tags)),
            "hook": (m.get("hook") or "").strip()}


def build_caption(clip: dict, tpl: str | None, extra_tags: str = "", platform: str = "tiktok") -> str:
    f = clip_fields(clip)
    tags = _dedupe(_tags_list(f["hashtags"]) + _tags_list(extra_tags))
    f["hashtags"] = " ".join(tags)
    tpl = tpl if tpl and tpl.strip() else "{title}\n\n{hashtags}"
    text = tpl
    for k, v in f.items():
        text = text.replace("{" + k + "}", v)
    if "{hashtags}" not in tpl and extra_tags.strip():
        text += "\n\n" + " ".join(_tags_list(extra_tags))
    return limit_caption(text, platform)


def limit_caption(text: str, platform: str) -> str:
    text = re.sub(r"[ \t]+\n", "\n", text or "")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if platform in HASHTAG_LIMITS:
        text = _limit_hashtags(text, HASHTAG_LIMITS[platform]).strip()
    if platform in TITLE_LIMIT:
        first, _, rest = text.partition("\n")
        first = _truncate(first.replace("<", "").replace(">", "").strip(), TITLE_LIMIT[platform])
        text = first + ("\n" + rest if rest else "")
    return _truncate(text, CAPTION_LIMITS.get(platform, 2200))


def split_title(caption: str, platform: str, fallback: str = "") -> tuple[str, str]:
    """(заголовок, описание). Для YouTube заголовок — первая строка (до 100 символов)."""
    caption = (caption or "").strip()
    first, _, rest = caption.partition("\n")
    title = first.strip() or fallback
    if platform == "youtube":
        title = _truncate(title.replace("<", "").replace(">", ""), 100) or (fallback or "Shorts")[:100]
        return title, rest.strip()
    return title, caption
