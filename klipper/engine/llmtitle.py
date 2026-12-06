"""Названия клипов по смыслу через локальную нейросеть (Ollama) — бесплатно, без ключей и интернета.

Правила в titles.py/headline.py умеют только шаблоны и обрывки речи: на разговорных стримах выходило
«Смотрит: главное из разговора» или «про смерть». Здесь модель читает речь клипа и называет, О ЧЁМ он:
«Братишкин про Яндекс Лавку», «Братишкин и Яндекс Еда». Ollama нет, модель не отвечает или ответ не прошёл
проверки — вызывающий код работает по-старому, клип без названия не остаётся.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import urllib.error
import urllib.request

log = logging.getLogger("klipper.llmtitle")

HOST = "http://127.0.0.1:11434"
PREFER = ("gemma", "qwen", "llama", "mistral", "phi")          # что брать первым, если моделей несколько
_lock = threading.Lock()
_state: dict = {"model": None, "checked": 0.0, "fail": 0}


def _get(path: str, timeout: float = 1.5) -> dict | None:
    try:
        with urllib.request.urlopen(HOST + path, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return None


def pick_model(names: list[str], wanted: str = "", sizes: dict[str, int] | None = None) -> str:
    """Чат-модель из установленных: заданная в настройках, иначе самая лёгкая (память ноутбука важнее красоты);
    embed-модели не годятся."""
    chat = [n for n in names if "embed" not in n.lower() and "rerank" not in n.lower()]
    if wanted and wanted in names:
        return wanted
    sizes = sizes or {}
    if sizes and chat:
        return min(chat, key=lambda n: sizes.get(n, 1 << 60))
    for p in PREFER:
        for n in chat:
            if p in n.lower():
                return n
    return chat[0] if chat else ""


def model(settings: dict | None = None) -> str:
    """Имя модели или "" (Ollama не запущена / моделей нет / выключено в настройках). Проверка не чаще раза в минуту."""
    import time
    s = settings or {}
    if s.get("llm_titles") is False:
        return ""
    with _lock:
        if time.time() - _state["checked"] < 60 and _state["model"] is not None:
            return _state["model"]
        d = _get("/api/tags")
        ms = (d or {}).get("models", [])
        names = [m.get("name", "") for m in ms]
        sizes = {m.get("name", ""): int(m.get("size") or 0) for m in ms}
        best = pick_model(names, str(s.get("llm_model") or ""), sizes)
        # тяжёлая модель (больше llm_max_gb) съест память ноутбука: лучше старые правила, чем 8 ГБ ради названия
        if best and not s.get("llm_model") and sizes.get(best, 0) > float(s.get("llm_max_gb", 5)) * 1e9:
            log.info("llm title: модель %s тяжелее %s ГБ, пропускаю", best, s.get("llm_max_gb", 5))
            best = ""
        _state.update(model=best, checked=time.time())
        return _state["model"]


PROMPT = """Ты придумываешь названия для коротких вертикальных клипов из нарезок стримов (TikTok, YouTube Shorts).
Источник: {source}
Герой клипа: {who}
{context}
Текст клипа (распознан на слух, возможны ошибки в словах и названиях): «{speech}»

Придумай два названия по СМЫСЛУ клипа — о чём или о ком говорит герой, что он обсуждает или делает:
1. screen — надпись над видео: 2–6 слов, не длиннее 42 символов. Понятно с первого взгляда, без эмодзи и мата.
   Хорошие примеры: «Братишкин про Яндекс Лавку», «Братишкин и Яндекс Еда», «Братишкин против беспилотных такси»,
   «Братишкин разбирает цены в Яндексе», «Почему Алиса не поняла Братишкина?».
2. title — название для публикации: до 70 символов, живое, по теме клипа, можно с одним эмодзи в конце.
Предпочитай форму «{who} про …», «{who} и …», «{who} против …»; слова «обсуждает» и «разбирает» не используй.
Правила: называй тему своими словами, а не цитируй обрывки речи; продукты и бренды пиши правильно
(Яндекс Лавка, Яндекс Еда, Алиса, GTA 6); не используй слова «смотрит», «привет», «пока», «главное из разговора»,
«момент», «клип»; без «|» и хэштегов. Речь распознана с ошибками: если слово или имя непонятно, не выдумывай его,
назови тему проще (по названию источника, игре, общему смыслу). Имена и названия берёшь только из речи или названия источника. {avoid}
3. tags — 2–3 тематических хэштега БЕЗ #: одно слово, строчными, в начальной форме. Только то, что прямо упомянуто в речи
   клипа или в названии источника. Первым — главная тема всего видео, дальше тема самого клипа. Не пиши имя героя, «стрим», «нарезка».
Ответь только JSON: {{"screen": "...", "title": "...", "tags": ["...", "..."]}}"""


def _speech(words: list[list], limit: int = 1400) -> str:
    return re.sub(r"\s+", " ", " ".join(str(w[2]) for w in words)).strip()[:limit]


BAD_TAGS = {"стрим", "нарезка", "нарезки", "shorts", "twitch", "твич", "игра", "игры", "видео", "клип", "контент", "стример",
            "разговор", "тема", "прохождение", "момент", "реакция", "юмор", "смех"}
BAD_WORDS = re.compile(r"\b(смотрит|привет|пока|главное из|момент|клип|обсуждает|разбирает|обсуждение|разбор)\b", re.I)


def valid_screen(t: str, avoid: set[str] | None = None) -> bool:
    from . import headline
    from .scoring import is_mat
    t = (t or "").strip()
    if not t or t in (avoid or set()):
        return False
    if any(is_mat(re.sub(r"[^\wё]", "", w.lower())) for w in t.split()):
        return False
    if BAD_WORDS.search(t) or "#%" in t:
        return False
    ws = t.split()
    if not 2 <= len(ws) <= 7 or len(t) > 46:
        return False
    if not headline.title_ok(t)[0]:
        return False
    return not re.search(r"[A-Za-z]{3,}", t) or bool(re.search(r"[А-Яа-яЁё]", t))


def invented_names(screen: str, who: str, words: list[list], source_title: str, context: str = "") -> list[str]:
    """Имена с заглавной буквы, которых нет ни в речи, ни в названии источника, ни в подсказке об игре: модель их выдумала
    по плохо распознанному слову («Братишкин штурмует Вайслоу»). Сверяем по началу слова (падежи)."""
    hay = (_speech(words, 6000) + " " + (source_title or "") + " " + (context or "")).lower().replace("ё", "е")
    skip = {w.lower() for w in (who or "").split()}
    out = []
    for i, w in enumerate(screen.split()):
        w2 = re.sub(r"[^\wА-Яа-яЁё]", "", w)
        if i == 0 or len(w2) < 4 or not w2[0].isupper() or w2.lower() in skip:
            continue
        stem = w2.lower().replace("ё", "е")[:max(4, len(w2) - 2)]
        if stem not in hay:
            out.append(w2)
    return out


def suggest(*, words: list[list], source_title: str, who: str, settings: dict | None = None, context: str = "",
            avoid: set[str] | None = None) -> dict | None:
    """-> {"screen", "title"} или None, если модели нет / ответ не годится."""
    name = model(settings)
    if not name or len(words) < 6:
        return None
    avoid_txt = ("Уже занятые названия, не повторяй: " + "; ".join(sorted(avoid)[:12]) + ".") if avoid else ""
    prompt = PROMPT.format(source=re.sub(r"\s+", " ", source_title or "")[:160], who=who or "стример",
                           context=context, speech=_speech(words), avoid=avoid_txt)
    for attempt in range(3):                    # модель иногда нарушает правила: просим ещё раз, температура растёт
        body = {"model": name, "stream": False, "think": False, "keep_alive": 0,
                "options": {"temperature": 0.4 + 0.25 * attempt, "num_predict": 160},
                "messages": [{"role": "user", "content": prompt}]}
        try:
            req = urllib.request.Request(HOST + "/api/chat", data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=240) as r:       # первый вызов грузит модель в память
                out = json.loads(r.read().decode("utf-8"))["message"]["content"]
            j = json.loads(re.search(r"\{.*\}", out, re.S).group(0))
        except Exception as e:  # noqa: BLE001
            log.info("llm title failed: %s", e)
            _state["fail"] += 1
            if _state["fail"] >= 3:             # не отвечает — не тормозим каждый клип, проверим снова через минуту
                _state.update(model="", checked=__import__("time").time(), fail=0)
            return None
        _state["fail"] = 0
        screen = re.sub(r"\s+", " ", str(j.get("screen") or "")).strip(" .,:;-–—«»\"")
        title = re.sub(r"\s+", " ", str(j.get("title") or "")).strip().replace("|", " ")
        screen = re.sub(r"\b(обсуждает|разбирает)\b", "про", screen)       # оба глагола управляют винительным, как «про»
        if BAD_WORDS.search(title):
            title = screen
        if valid_screen(screen, avoid) and not invented_names(screen, who, words, source_title, context):
            break
        log.info("llm title rejected: %r / %r", screen, title)
        screen = ""
    if not screen:
        return None
    screen = screen[:1].upper() + screen[1:]
    tags: list[str] = []
    hay = (_speech(words, 6000) + " " + (source_title or "") + " " + (context or "")).lower().replace("ё", "е")
    from .scoring import is_mat
    for x in j.get("tags") or []:
        x = re.sub(r"[^\wа-яё]+", "", str(x).lower().replace("ё", "е"))
        if 3 <= len(x) <= 24 and not x.isdigit() and x not in tags and not is_mat(x) and x not in BAD_TAGS \
                and x[:max(4, len(x) - 2)] in hay:         # тег выдуман моделью (в клипе про GTA — #яндекс): не берём
            tags.append(x)
    return {"screen": screen, "title": title[:100] if len(title) >= 8 else screen, "tags": tags[:3]}
