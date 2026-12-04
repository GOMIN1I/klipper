"""Метаданные клипа: надпись сверху, заголовок, описание, хэштеги, хук, CTA.
Локально по транскрипту; по желанию — через Claude API (ключ пользователя в Keychain)."""
from __future__ import annotations

import json
import logging
import re
from collections import Counter

from . import scoring

log = logging.getLogger("klipper.meta")

STOP = set("""а и но да же ли бы то это этот эта эти тот та те так как что чтобы кто где когда там тут здесь вот ну
не ни нет есть был была были было быть будет я ты он она оно мы вы они меня тебя его её ее нас вас их мне тебе ему
ей нам вам им мой твой свой наш ваш в во на с со к ко по о об от до из у за для при про через над под между без
уже ещё еще только очень просто вообще может можно надо нужно тоже типа короче значит вроде всё все весь всего
сейчас потом тогда теперь сам сама само сами такой такая такое такие какой какая какое какие который которая
которые the a an to of and is are was in on it that this you i""".split())


def _sentences(words: list[list]) -> list[tuple[float, float, str]]:
    out, cur = [], []
    for w in words:
        cur.append(w)
        if re.search(r"[.!?…]$", w[2]) or len(cur) >= 14:
            out.append((cur[0][0], cur[-1][1], " ".join(x[2] for x in cur)))
            cur = []
    if cur:
        out.append((cur[0][0], cur[-1][1], " ".join(x[2] for x in cur)))
    return out


def _tidy(text: str, max_words: int = 7) -> str:
    t = re.sub(r"\s+", " ", text).strip(" ,.-—")
    ws = t.split()
    while ws and scoring.norm(ws[0]) in ("ну", "и", "а", "вот", "так", "короче", "это", "типа", "но"):
        ws.pop(0)
    if len(ws) > max_words:
        ws = ws[:max_words]
        while ws and scoring.norm(ws[-1]) in STOP:
            ws.pop()
        t = " ".join(ws).rstrip(",") + "…"
    else:
        t = " ".join(ws)
    return t[:1].upper() + t[1:] if t else t


def best_phrase(words: list[list], peak_rel: float | None = None) -> str:
    """Самая яркая фраза клипа: восклицание/вопрос рядом с пиком, иначе короткая законченная."""
    sents = _sentences(words)
    if not sents:
        return ""

    def rank(s):
        a, b, t = s
        r = 0.0
        if t.endswith("!"):
            r += 2
        if t.endswith("?"):
            r += 1.5
        n = len(t.split())
        r += 1.0 if 3 <= n <= 8 else 0
        if any(scoring.stem(w) in [scoring.stem(e) for e in scoring.EXCLAIM] for w in t.split()):
            r += 1
        if peak_rel is not None:
            r += max(0, 2 - abs((a + b) / 2 - peak_rel) / 4)
        if any(scoring.is_mat(w) for w in t.split()):
            r -= 1.5
        return r

    good = [x for x in sents if 3 <= len(x[2].split()) <= 12] or sents     # «Было?» — не название
    return _tidy(max(good, key=rank)[2])


def hashtags(text: str, site: str = "", extra: list[str] | None = None, n: int = 6) -> list[str]:
    ws = [scoring.norm(w) for w in text.split()]
    ws = [w for w in ws if len(w) > 4 and w not in STOP and w.isalpha() and not scoring.is_mat(w)]
    common = [w for w, _ in Counter(scoring.stem(w) for w in ws).most_common(n)]
    by_stem = {}
    for w in ws:
        by_stem.setdefault(scoring.stem(w), w)
    tags = ["#" + by_stem[c] for c in common][: max(0, n - 3)]
    base = ["#shorts", "#рекомендации", "#tiktok"]
    if site == "twitch":
        base = ["#twitch", "#стрим", "#shorts"]
    return base + tags + ["#" + e for e in (extra or [])]


def _clean_phrase(t: str) -> str:
    """Мат в названии режет охваты: звёздочки как у нарезчиков (пи#%ец)."""
    from . import subrender
    return " ".join(subrender.censor(w) if scoring.is_mat(w) else w for w in (t or "").split())


def local_meta(clip: dict, words: list[list], source_title: str, site: str, link: str, *, category: str = "",
               preset: str = "", uploader: str = "", url: str = "", seed: int = 1) -> dict:
    from . import titles
    text = " ".join(w[2] for w in words)
    peak = clip.get("peak", clip["start"]) - clip["start"]
    phrase = best_phrase(words, peak)
    sents = _sentences(words)
    hook = _tidy(sents[0][2], 10) if sents else (phrase or _tidy(source_title))
    short = _clean_phrase(re.sub(r"\s+-(то|либо|нибудь|таки)\b", r"-\1", _tidy(phrase, 8)).rstrip("…").rstrip(" ,"))
    if len(short.split()) < 3:
        short = ""
    t = titles.build(phrase=short, words=words, source_title=source_title, site=site, category=category or
                     ("stream" if site in ("twitch", "kick") else "video"), preset=preset, uploader=uploader,
                     url=url or link, why=str(clip.get("why", "")), seed=seed)
    tags = t["hashtags"]
    if not tags:
        tags = hashtags(text, site)
    head = re.sub(r"\s#\S+", "", t["title"]).strip()
    lines = [head]
    if t["context"]:
        lines.append(t["context"])
    lines.append("Подпишись, чтобы не пропустить новые моменты")
    desc = "\n\n".join(lines)
    if link:
        desc += f"\n\nПолное видео: {link}"
    desc += "\n\n" + " ".join(tags)
    return {"top_text": phrase, "title": t["title"][:100], "description": desc, "hashtags": tags,
            "hook": hook, "cta": "Подпишись, чтобы не пропустить продолжение", "source": "local",
            "streamer": t.get("streamer", "")}


def claude_meta(clip: dict, words: list[list], source_title: str, api_key: str) -> dict | None:
    """Если пользователь сам дал ключ: короткий запрос к Claude, ответ — JSON. Без ключа не вызывается."""
    try:
        import anthropic
    except ImportError:
        return None
    text = " ".join(w[2] for w in words)[:4000]
    prompt = (
        "Ты помогаешь публиковать вертикальные клипы (TikTok/Shorts/Reels). По транскрипту клипа придумай: "
        "top_text (надпись в кадре, до 6 слов, цепляющая), title (до 80 символов), description (2–3 предложения), "
        "hashtags (5–8 штук с #), hook (фраза для первых 2 секунд), cta (призыв), "
        "screen_title (название над видео: 3–7 слов, законченная интригующая мысль ПО СМЫСЛУ клипа, чтобы захотелось "
        "досмотреть; не начало речи, без эмодзи, мата и «|»; примеры: «Почему он ушёл из «Спартака»?», «23 суда и ни одного проигрыша», "
        "«Что на самом деле стоит за скандалом»). Язык — как у транскрипта. "
        "Ответь только JSON-объектом с этими ключами.\n\n"
        f"Источник: {source_title}\nТранскрипт клипа: {text}")
    try:
        client = anthropic.Anthropic(api_key=api_key, timeout=60, max_retries=2)
        r = client.beta.messages.create(
            model="claude-opus-5-5", max_tokens=2000,
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            messages=[{"role": "user", "content": prompt}],
        )
        if r.stop_reason == "refusal":
            return None
        out = "".join(b.text for b in r.content if b.type == "text")
        m = re.search(r"\{.*\}", out, re.S)
        if not m:
            return None
        j = json.loads(m.group(0))
        if isinstance(j.get("hashtags"), str):
            j["hashtags"] = j["hashtags"].split()
        j["source"] = "claude"
        return j
    except anthropic.APIConnectionError:
        log.info("claude meta: нет связи")
    except anthropic.APIStatusError as e:
        log.info("claude meta failed: HTTP %s", e.status_code)
    except (ValueError, KeyError) as e:
        log.info("claude meta parse failed: %s", type(e).__name__)
    return None


def make(clip: dict, words: list[list], source_title: str, site: str, link: str, s: dict, **ctx) -> dict:
    m = local_meta(clip, words, source_title, site, link, **ctx)
    if s.get("claude_meta"):
        from ..osutil import keychain_get
        key = keychain_get("anthropic")
        if key:
            c = claude_meta(clip, words, source_title, key)
            if c:
                m.update({k: v for k, v in c.items() if v})
    return m
