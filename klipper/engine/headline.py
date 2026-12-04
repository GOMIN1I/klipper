"""Название на экране клипа: цепляющая законченная мысль ПО СМЫСЛУ клипа, а не первые слова речи.

Как выбирается (локально, без интернета):
  1. речь режется на законченные мысли (по знакам и паузам), длинные — на самостоятельные части;
  2. каждая мысль получает оценку «хочется нажать»: вопрос, цифра, имя, сильные слова (деньги, суд, измена…),
     удобная длина 4–8 слов; штраф за обрыв, «ну/типа/я не знаю», мат, начало с «потому что/а/и»;
  3. берётся лучшая; если в видео назван гость/герой — он ставится впереди («Кушанашвили: …») для контекста.
Проверка готового названия — title_ok(): её же вызывает самопроверка клипов (engine/qa.py).
"""
from __future__ import annotations

import re
from collections import Counter

EMOJI_RE = re.compile("[\U0001F000-\U0001FFFF☀-➿️‍]+")
LIMIT = 48                      # символов: влезает в две строки плашки

LEAD_FILLERS = {"ну", "вот", "да", "нет", "короче", "значит", "слушай", "слушайте", "блин", "э", "эм", "а", "и", "но",
                "типа", "ладно", "так", "ведь", "смотри", "знаешь", "понимаешь", "кстати", "вообще", "просто",
                "конечно", "ой", "ах", "слышь", "ага", "угу", "эй", "же", "тоже", "ещё", "еще"}
DEPENDENT_START = {"потому", "поэтому", "тогда", "который", "которая", "которые", "которого", "чтобы", "если", "когда",
                   "хотя", "пока", "либо", "или", "зато", "однако", "причём", "притом", "чем", "тем"}
DANGLING_END = {"и", "а", "но", "что", "как", "в", "во", "на", "с", "со", "к", "ко", "у", "о", "об", "от", "по", "за", "из",
                "для", "не", "ни", "же", "бы", "ли", "то", "это", "этот", "эта", "эти", "который", "которого", "которые",
                "когда", "если", "чтобы", "или", "там", "тут", "вот", "ну", "типа", "бы,", "я", "ты", "он", "она", "мы",
                "вы", "они", "мне", "тебе", "ему", "ей", "нам", "вам", "им", "мой", "моя", "твой", "наш", "ваш", "весь",
                "при", "про", "над", "под", "без", "до", "между", "через", "перед", "очень", "самый", "такой", "себя",
                "себе", "так", "уже", "тоже", "почему", "зачем", "куда", "откуда", "тогда", "потом", "сейчас"}
START_BAD = {"значит", "короче", "ну", "вот", "слушай", "слушайте", "блин", "э", "эм", "типа", "ладно", "смотри", "знаешь",
             "понимаешь", "кстати", "просто", "итак"}
WEAK = re.compile(r"\b(я не знаю|не знаю|как бы|типа|в общем|в принципе|на самом деле|слушай|короче|прям|"
                  r"вообще-то|то есть|это самое)\b", re.I)
STOP = set("и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по только её мне было вот от "
           "меня ещё нет о из ему теперь когда даже ну вдруг ли если уже или ни быть был него до вас нибудь опять "
           "уж вам ведь там потом себя ничего ей может они тут где есть надо ней для мы тебя их чем была сам чтоб "
           "без будто чего раз тоже себе под будет ж тогда кто этот того потому этого какой совсем ним здесь этом "
           "один почти мой тем чтобы нее сейчас были куда зачем всех никогда можно при наконец два об другой хоть "
           "после над больше тот через эти нас про всего них какая много разве три эту моя впрочем хорошо свою этой "
           "перед иногда лучше чуть том нельзя такой им более всегда конечно всю между это тоже просто типа короче "
           "значит блядь блин нахуй сука".split())
HOT = set("никогда всегда впервые секрет правда ложь обман деньги миллион миллиард миллионов тысяч смерть умер умерла "
          "убил убили любовь измена предал предали суд тюрьма скандал жена муж дочь сын бог война власть шок страшно "
          "невероятно самое самый самая лучший худший главный никто почему зачем сколько тайна признался признание "
          "уволили развод свадьба беременна квартира зарплата бизнес успех провал ошибка опасно запретили скрывал "
          "скрывают предупредил пожалел отказался выгнали".split())
CLAUSE_BAD_START = {"не", "ни", "с", "со", "для", "из", "от", "по", "при", "про", "без", "над", "под", "между", "через",
                    "в", "во", "на", "к", "ко", "у", "о", "об", "за", "до", "как", "что", "кто", "чей", "ли"}
SECOND = {"ты", "тебе", "тебя", "тобой", "вы", "вам", "вас", "вами", "твой", "твоя", "ваш", "ваша"}
NAME_RE = re.compile(r"\b[А-ЯЁ]{3,}(?:\s+[А-ЯЁ]{3,})+\b")


def _words_of(words: list[list]) -> list[str]:
    return [str(w[2]).strip() for w in words if str(w[2]).strip()]


def tidy(t: str) -> str:
    t = EMOJI_RE.sub("", t or "")
    t = re.sub(r"#\S+|https?://\S+", " ", t)
    t = re.sub(r"\s+-\s*(то|либо|нибудь|таки)\b", r"-\1", t)            # «Кто -то» → «Кто-то»
    t = re.sub(r"\s+([,.!?…:;])", r"\1", t)
    t = re.sub(r"\s+", " ", t).strip(" ,;:-–—|")
    return t


def _norm(w: str) -> str:
    return re.sub(r"[^\wё-]", "", w.lower().replace("ё", "е"))


def _is_mat(w: str) -> bool:
    from .scoring import is_mat
    return is_mat(re.sub(r"[^\wё]", "", w.lower()))


def censor(t: str) -> str:
    return " ".join((w[0] + "#%" if len(w) > 2 and _is_mat(w) else w) for w in t.split())


def _sentences(words: list[list], gap: float = 0.9) -> list[str]:
    out, cur = [], []
    for i, w in enumerate(words):
        txt = str(w[2]).strip()
        if not txt:
            continue
        cur.append(txt)
        nxt = words[i + 1] if i + 1 < len(words) else None
        end = bool(re.search(r"[.?!…]$", txt)) or (nxt is not None and float(nxt[0]) - float(w[1]) > gap) or nxt is None
        if end:
            out.append(" ".join(cur))
            cur = []
    return out


def _clauses(sentence: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"[,;:—–]\s+", sentence) if p.strip()]
    return parts if len(parts) > 1 else []


def _strip_lead(t: str) -> str:
    ws = t.split()
    while len(ws) > 3 and _norm(ws[0]) in LEAD_FILLERS:
        ws = ws[1:]
    return " ".join(ws)


def title_ok(t: str, speech: str = "") -> tuple[bool, str]:
    """(годится, почему нет). Правила — те же, что в чек-листе самопроверки."""
    t0 = t or ""
    if not t0.strip():
        return False, "названия нет"
    if EMOJI_RE.search(t0) or "|" in t0 or "#" in t0.replace("#%", "") or "http" in t0:
        return False, "в названии эмодзи, «|», хэштег или ссылка"
    ws = t0.split()
    if len(ws) < 2:
        return False, "одно слово — не название"
    if len(ws) > 10 or len(t0) > 56:
        return False, "слишком длинное (больше двух строк на плашке)"
    if any(_norm(w) in {"ну", "типа", "короче", "блин", "эм", "эээ", "ээ", "блять", "блядь"} for w in ws):
        return False, "слова-паразиты в названии"
    last = _norm(ws[-1].rstrip("?!.…"))
    if last in DANGLING_END and not t0.rstrip().endswith(("?", "!")):
        return False, f"обрыв на слове «{ws[-1]}»"
    first = _norm(ws[0])
    if first in START_BAD:
        return False, f"начинается со слова-паразита «{ws[0]}»"
    if first in DEPENDENT_START or first in ("и", "а", "но"):
        return False, f"начинается с «{ws[0]}» — мысль не самостоятельная"
    if re.search(r"\s-\S|\S-\s", t0):
        return False, "кривой дефис («Кто -то»)"
    if t0.rstrip().endswith((",", "-", "—", ":", ";")):
        return False, "обрыв на знаке"
    if speech:
        sp = " ".join(_norm(w) for w in speech.split()[:14])
        tt = " ".join(_norm(w) for w in ws)
        if tt and sp.startswith(tt) and not t0.rstrip().endswith(("?", "!")) and len(ws) < 8:
            return False, "это просто первые слова речи"
    return True, ""


def _interesting(c: str) -> bool:
    """Есть чем зацепить: вопрос, цифра, имя собственное или сильное слово."""
    ws = c.split()
    low = {_norm(w) for w in ws}
    return (c.endswith("?") or bool(re.search(r"\d", c)) or bool(low & HOT)
            or any(len(w) > 2 and w[0].isupper() and w[1:].islower() for w in ws[1:]))


def _score(c: str, topic: set[str]) -> float:
    ws = c.split()
    n = len(ws)
    low = [_norm(w) for w in ws]
    sc = 0.0
    if 4 <= n <= 8:
        sc += 2.0
    elif n in (3, 9, 10):
        sc += 0.8
    else:
        sc -= 3.0
    if re.search(r"\d", c):
        sc += 2.0
    sc += 1.6 * min(2, sum(1 for w in ws[1:] if len(w) > 2 and w[0].isupper() and w[1:].islower()))
    if c.endswith("?"):
        sc += 2.0
    elif c.endswith("!"):
        sc += 0.8
    sc += 1.2 * min(2, sum(1 for w in low if w in HOT))
    if WEAK.search(c):
        sc -= 2.0
    if sum(1 for w in low if w in STOP) / max(1, n) > 0.6:
        sc -= 2.0
    mats = sum(1 for w in ws if _is_mat(w))
    if mats:
        sc -= 1.5 * mats
    sc += 0.3 * sum(1 for w in low if w in topic)
    return sc


def _is_name_word(w: str) -> bool:
    """Слово — имя собственное, если оно не в начале обычного предложения не бывает строчным: ориентир — словарь
    частых местоимений/вопросительных слов, которые строчными станут."""
    return _norm(w) not in STOP and _norm(w) not in {"кто", "что", "как", "почему", "зачем", "где", "когда", "сколько",
                                                    "какой", "какая", "откуда", "куда", "чей", "неужели", "разве"}


def guest_name(source_title: str, uploader: str = "") -> str:
    """Гость/герой из названия видео: «ОТАР КУШАНАШВИЛИ» → «Кушанашвили»."""
    m = NAME_RE.search(source_title or "")
    if m:
        last = m.group(0).split()[-1]
        return last[:1] + last[1:].lower()
    return ""


def make(*, words: list[list], source_title: str = "", uploader: str = "", avoid: set[str] | None = None,
         limit: int = LIMIT, speaker: str = "") -> str:
    """Лучшее название по смыслу клипа. Пусто — не нашлось ничего достойного (тогда вызывающий берёт запасное)."""
    avoid = avoid or set()
    ws = _words_of(words)
    if len(ws) < 4:
        return ""
    speech = " ".join(ws)
    cnt = Counter(_norm(w) for w in ws if len(w) > 4 and _norm(w) not in STOP)
    topic = {w for w, k in cnt.most_common(8) if k >= 2}
    cands: list[str] = []
    for s in _sentences(words):
        s = tidy(_strip_lead(tidy(s)))
        if not s:
            continue
        cands.append(s)
        cands.extend(c for c in (_strip_lead(c) for c in _clauses(s))
                     if len(c.split()) >= 4 and _norm(c.split()[0]) not in CLAUSE_BAD_START)
    scored = []
    for c in cands:
        c = tidy(c).rstrip(" .…,")
        if c.endswith("?") is False and re.search(r"\?", c):
            c = c.split("?")[0] + "?"
        ok, _why = title_ok(c, speech)
        if not ok or len(c) > limit:
            continue
        if any(_is_mat(w) for w in c.split()):          # название чистое: с матом фразу не берём
            continue
        scored.append((_score(c, topic) + (0.0 if _interesting(c) else -2.5), c))
    scored.sort(key=lambda x: -x[0])
    name = speaker or guest_name(source_title, uploader)
    for sc, c in scored:
        if sc < -3.0:           # ниже — это уже не название, а обрывок: пусть работает запасной вариант
            break
        t = censor(c[:1].upper() + c[1:])
        low = {_norm(w) for w in t.split()}
        if name and name.lower() not in t.lower() and len(name) + 2 + len(t) <= limit \
                and not t.endswith("?") and not (low & SECOND):         # вопрос ведущего/«ты» — не слова гостя
            first = t.split()[0]
            keep = first[:1].isdigit() or (len(first) > 1 and first[1:].islower() is False) or _is_name_word(first)
            t = f"{name}: {t if keep else t[:1].lower() + t[1:]}"
        if t not in avoid:
            return t
    return ""
