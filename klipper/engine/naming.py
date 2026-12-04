"""Названия для подкастов и интервью: «Отар про Канье Уэста и Моргенштерна».

Зритель ищет и нажимает на ЛЮДЕЙ и ТЕМЫ, а не на кусок фразы. Поэтому для разговорных видео название строится так:

    {кто говорит} про {про кого / про что говорит в этом клипе}

1. КТО говорит — из названия видео («ОТАР КУШАНАШВИЛИ» → «Отар»), описания («Гость: …») или поля «Кто говорит»
   в настройках. Ведущего и название канала исключаем. На экране — имя, в названии для публикации — полное.
2. ПРО КОГО — сущности из речи клипа: имена и фамилии (с большой буквы или из словаря известных людей/брендов/мест
   entities.json), считаем упоминания, «про/о/об» усиливают, имена из одного слова (ведущий: «Даня») ослабляем,
   самого спикера и ведущего не берём. Две самые заметные.
3. ПРО ЧТО — если имён нет: тема из таблицы (суд, деньги, измена, армия…), уже в нужной форме.
4. Падеж: «про» требует винительного, а Whisper пишет имя как его сказали — ru_names приводит к винительному
   (Моргенштерн/Моргенштерна/Моргенштерном → «про Моргенштерна»).
Не вышло ничего достойного — возвращаем None, дальше работает прежняя цепочка (headline.make).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import ru_names

ENTITIES_FILE = Path(__file__).resolve().parent.parent / "entities.json"
LIMIT = 48
_ENT: list[dict] | None = None

STOP_CAPS = set("""я мы ты вы он она они это этот эта эти тот те да нет ну вот так как что кто где когда почему зачем
бог боже господи слушай смотри знаешь понимаешь привет здравствуйте спасибо пожалуйста ладно хорошо конечно
понедельник вторник среда четверг пятница суббота воскресенье январь февраль март апрель май июнь июль август
сентябрь октябрь ноябрь декабрь мама папа дядя тётя бабушка дедушка""".split())
PERSON_VERBS_CONTEXT = re.compile(r"\b(он|она|его|её|ему|ей|им|ею|сказал|сказала|говорит|говорил|зовут|человек|мужик|парень)\b", re.I)
ABOUT = {"про", "о", "об", "обо", "насчет", "насчёт", "между"}

# (регулярка по речи, форма после «про», вес). Уже в винительном падеже: готовые фразы, без склонения.
TOPICS: list[tuple[str, str, float]] = [
    (r"\bсуд(а|у|ы|ов|ам|ах|е|ом)?\b|судил|судимост", "суды", 1.2), (r"деньг|миллион|миллиард|зарплат|заработ", "деньги", 1.0),
    (r"измен(а|у|ы|ил|ять|яет)\b|изменя", "измену", 1.3), (r"любов|влюб|любит\b", "любовь", 1.0),
    (r"смерт|умер\b|умерла|покойн|похорон", "смерть", 1.2), (r"войн[аыуе]\b|воевал|мобилиз", "войну", 1.2),
    (r"арми[яюи]\b|служил в армии|призыв", "армию", 1.0), (r"школ[аыуе]\b|учител|одноклассн", "школу", 0.8),
    (r"\bмам[аыуе]\b|\bмать\b|матер[ьи]\b", "маму", 1.0), (r"\bпап[аыуе]\b|\bотец\b|отц[аеу]\b", "папу", 1.0),
    (r"\bжен[аыуе]\b|жены|жену", "жену", 1.0), (r"\bмуж[аеуа]?\b|мужа\b", "мужа", 0.9),
    (r"дочь|дочер|дочк", "дочь", 1.0), (r"\bсын[аеуом]?\b|сынок", "сына", 0.9), (r"развод|развелись", "развод", 1.3),
    (r"свадьб|женил|замуж", "свадьбу", 1.0), (r"квартир[аыуе]\b|ипотек", "квартиру", 0.9),
    (r"тюрьм|зон[аеуы]\b|сидел|посадил|арест", "тюрьму", 1.2), (r"полиц|милици|\bмент", "полицию", 0.9),
    (r"власт[ьи]\b|политик|президент|депутат", "власть", 0.9), (r"блогер|ютубер|инфлюенс", "блогеров", 1.0),
    (r"телевиден|телевизор|телеканал|эфир[аеу]?\b", "телевидение", 0.9), (r"слав[аыуе]\b|популярн|знаменит", "славу", 0.9),
    (r"депресси|тревог|стресс", "депрессию", 1.2), (r"болезн|болел|диагноз|рак\b|онколог", "болезнь", 1.2),
    (r"алкогол|пьян|запой|водк|пил\b", "алкоголь", 1.1), (r"наркот|нарик|кокаин", "наркотики", 1.3),
    (r"секс\b|интим|эротик", "секс", 1.2), (r"одиночеств|один дома|одинок", "одиночество", 1.0),
    (r"дружб|друзей|друзья|подруг", "дружбу", 0.8), (r"предател|предал|предательств", "предательство", 1.3),
    (r"ревност|ревнов", "ревность", 1.0), (r"успех|успешн|карьер", "успех", 0.9), (r"рэп\b|рэпер|хип-хоп|хип хоп", "рэп", 1.0),
    (r"музык[аиуе]\b|песн[яиюе]\b|альбом", "музыку", 0.8), (r"кино\b|фильм|сериал|актёр|актер|актрис", "кино", 0.8),
    (r"футбол|\bматч|гол\b|чемпионат", "футбол", 1.0), (r"бизнес|стартап|компани", "бизнес", 0.9),
    (r"воспитан|дети\b|детей|ребён|ребен", "детей", 0.9), (r"возраст|старост|стареть|молодост", "возраст", 0.9),
    (r"сатир|комик|юмор|шутк|смешно", "юмор", 0.7), (r"религи|церков|вера\b|веру\b|бога\b", "веру", 0.9),
    (r"америк|сша\b|штатах", "Америку", 0.9), (r"эмигра|уехал из|релокац|за границ", "эмиграцию", 1.1),
]


def _entities() -> list[dict]:
    global _ENT
    if _ENT is None:
        try:
            _ENT = json.loads(ENTITIES_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _ENT = []
        try:                                   # свои имена пользователя: папка данных/entities.json (то же формат)
            from .. import paths
            extra = Path(paths.DATA) / "entities.json"
            if extra.exists():
                _ENT = _ENT + json.loads(extra.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
        for e in _ENT:
            e["s"] = [x.lower().replace("ё", "е") for x in e.get("s", [])]
    return _ENT


def _norm(w: str) -> str:
    return re.sub(r"[^\wё-]", "", w.lower()).replace("ё", "е")


def _title_case(w: str) -> str:
    return w[:1].upper() + w[1:].lower()


@dataclass
class Person:
    first: str = ""            # «Отар»
    last: str = ""             # «Кушанашвили»
    gender: str = "m"
    stems: set[str] = field(default_factory=set)

    @property
    def short(self) -> str:
        return self.first or self.last

    @property
    def full(self) -> str:
        return " ".join(x for x in (self.first, self.last) if x)


def _person_from_tokens(tokens: list[str]) -> Person | None:
    toks = [t for t in tokens if t]
    if not toks:
        return None
    if len(toks) == 1:
        t = toks[0]
        nom, g = ru_names.first_name(t)
        if nom:
            p = Person(first=_title_case(nom), gender=g)
        else:
            p = Person(last=_title_case(t), gender=ru_names.gender_of("", t) or "m")
    else:
        nom, g = ru_names.first_name(toks[0])
        first = _title_case(nom) if nom else _title_case(toks[0])
        p = Person(first=first, last=_title_case(toks[-1]), gender=g or ru_names.gender_of(toks[0], toks[-1]) or "m")
    p.stems = {_norm(x)[:5] for x in (p.first, p.last) if len(x) >= 3}
    return p


def speaker_of(meta: dict | None, settings: dict | None = None) -> Person | None:
    """Кто говорит в видео: настройка → «Гость: …» в описании → имя в названии видео. Канал/ведущего не берём."""
    meta = meta or {}
    own = (settings or {}).get("speaker_name", "").strip()
    if own:
        return _person_from_tokens(own.split())
    host = {_norm(x)[:5] for x in re.split(r"\W+", f"{meta.get('uploader', '')}") if len(x) >= 3}
    desc = (meta.get("description") or "")[:800]
    m = re.search(r"(?:гост[ья]|герой выпуска|в гостях|спикер)\s*[:\-—]\s*([А-ЯЁ][А-ЯЁа-яё]+(?:\s+[А-ЯЁ][А-ЯЁа-яё]+)?)", desc, re.I)
    cands: list[list[str]] = []
    if m:
        cands.append(m.group(1).split())
    title = meta.get("title") or ""
    for mm in re.finditer(r"\b[А-ЯЁ]{3,}(?:\s+[А-ЯЁ]{3,})+\b", title):          # ОТАР КУШАНАШВИЛИ
        cands.append(mm.group(0).split())
    for mm in re.finditer(r"\b([А-ЯЁ][а-яё]+)\s+([А-ЯЁ][а-яё]+)\b", title):       # Отар Кушанашвили
        a, b = mm.group(1), mm.group(2)
        if ru_names.first_name(a)[1] or ru_names.SURNAME_M.search(b):
            cands.append([a, b])
    for e in _entities():                                                       # ник из названия: «Моргенштерн …»
        if e.get("k") == "p" and any(s in _norm(title) for s in e["s"] if len(s) >= 6):
            cands.append(e["n"].split())
            break
    for toks in cands:
        p = _person_from_tokens([t for t in toks])
        if p and not (p.stems & host) and len(p.short) >= 3:
            return p
    return None


# --- сущности ------------------------------------------------------------------------------------------
@dataclass
class Ent:
    key: str
    tokens: list[str]
    person: bool
    acc: str
    score: float = 0.0
    first: int = 0
    n: int = 0
    famous: bool = False
    kind: str = "p"
    display: str = ""


def _match_dict(norm: str, raw: str) -> dict | None:
    for e in _entities():
        for st in e["s"]:
            if norm == st or (norm.startswith(st) and len(norm) <= len(st) + 4 and (len(st) >= 5 or raw[:1].isupper())):
                return e
    return None


def entities_in(words: list[list], skip_stems: set[str] | None = None) -> list[Ent]:
    skip = skip_stems or set()
    toks = []
    start = True
    for w in words:
        raw = re.sub(r"^[^\wЁё]+|[^\wЁё-]+$", "", str(w[2]))
        end = bool(re.search(r"[.?!…]$", str(w[2])))
        if raw:
            toks.append({"raw": raw, "end": str(w[2]).strip(), "norm": _norm(raw), "start": start, "brk": bool(re.search(r"[,;:.?!…—–]$", str(w[2])))})
            start = end
        elif end:
            start = True
    found: dict[str, Ent] = {}
    i = 0
    n = len(toks)
    begin = 0
    for k, tk in enumerate(toks):                 # вопросительные предложения: про кого спрашивают — то и интересно
        tk["q"] = False
        if k + 1 == n or toks[k + 1]["start"]:
            q = bool(re.search(r"\?$", tk.get("end", "")))
            for m_ in range(begin, k + 1):
                toks[m_]["q"] = q
            begin = k + 1
    used_idx: set[int] = set()
    while i < n:
        t = toks[i]
        if t["norm"][:5] in skip and len(t["norm"]) >= 4:
            i += 1
            continue
        d = _match_dict(t["norm"], t["raw"])
        if d:
            j = i
            while j + 1 < n and _match_dict(toks[j + 1]["norm"], toks[j + 1]["raw"]) is d:
                j += 1
            key = d["n"].lower()
            e = found.setdefault(key, Ent(key, d["n"].split(), d.get("k") == "p", d.get("acc") or d["n"], famous=True,
                                          kind=d.get("k", "p"), display=d["n"]))
            e.n += 1
            ctx = {toks[k]["norm"] for k in range(max(0, i - 3), i)}
            bonus = {"p": 0.7, "b": 0.4, "g": 0.0}.get(d.get("k", "p"), 0.4)
            e.score += 1.0 + bonus + (0.6 if ctx & ABOUT else 0.0) + (0.8 if toks[i]["q"] else 0.0)
            e.first = e.first or (i + 1)
            used_idx.update(range(i, j + 1))
            i = j + 1
            continue
        i += 1
    i = 0
    while i < n:                                  # неизвестные имена с большой буквы
        t = toks[i]
        raw = t["raw"]
        is_cap = raw[:1].isupper() and not raw.isupper() and len(raw) >= 3 and t["norm"] not in STOP_CAPS
        if i in used_idx or not is_cap or t["norm"][:5] in skip:
            i += 1
            continue
        j = i
        if t["start"] and not ru_names.first_name(raw)[1] and not ru_names.SURNAME_M.search(raw):
            i += 1                                 # «Значит», «Сейчас»: слово с большой буквы только из-за начала фразы
            continue
        while j + 1 < n and j - i < 2 and not toks[j]["brk"] and (j + 1) not in used_idx and toks[j + 1]["raw"][:1].isupper() \
                and not toks[j + 1]["raw"].isupper() and toks[j + 1]["norm"] not in STOP_CAPS and not toks[j + 1]["start"]:
            j += 1
        seq = [toks[k]["raw"] for k in range(i, j + 1)]
        multi = len(seq) > 1
        if t["start"] and not multi and not ru_names.SURNAME_M.search(raw):
            i = j + 1                              # одно слово в начале фразы: «Кто», «Сейчас» — не имя
            continue
        first_nom, _ = ru_names.first_name(seq[0])
        person = multi and (bool(first_nom) or bool(ru_names.SURNAME_M.search(seq[-1]))) or \
            (not multi and bool(ru_names.SURNAME_M.search(raw)) and len(raw) > 5)
        if not person:
            ctx = " ".join(toks[k]["norm"] for k in range(max(0, i - 3), min(n, j + 4)))
            person = bool(PERSON_VERBS_CONTEXT.search(ctx)) and bool(first_nom)
        only_first = (not multi) and bool(first_nom) and not ru_names.SURNAME_M.search(raw)
        key = _norm(seq[-1])[:6]
        acc = ru_names.accusative(seq, animate=True) if person else None
        if acc is None:
            i = j + 1
            continue                               # неживое неизвестное (место/вещь) не склоняем наугад — пропуск
        e = found.setdefault(key, Ent(key, seq, True, acc, display=" ".join(seq)))
        if len(seq) > len(e.tokens):
            e.tokens, e.acc, e.display = seq, acc, " ".join(seq)
        e.n += 1
        ctx = {toks[k]["norm"] for k in range(max(0, i - 3), i)}
        e.score += (0.3 if only_first else 1.0) + (0.6 if multi else 0.0) + (0.6 if ctx & ABOUT else 0.0) \
            + (0.8 if t["q"] else 0.0)
        e.first = e.first or (i + 1)
        i = j + 1
    return sorted(found.values(), key=lambda e: (-round(e.score, 1), {"p": 0, "b": 1, "g": 2}.get(e.kind, 1), e.first))


def topics_in(words: list[list]) -> list[tuple[str, float]]:
    low = " ".join(str(w[2]) for w in words).lower().replace("ё", "е")
    out = []
    for rx, acc, wt in TOPICS:
        k = len(re.findall(rx.replace("ё", "е"), low))
        if k:
            out.append((acc, k * wt))
    out.sort(key=lambda x: -x[1])
    return out


def _question_ratio(words: list[list]) -> float:
    s = " ".join(str(w[2]) for w in words)
    sents = [x for x in re.split(r"(?<=[.?!…])\s+", s) if x.strip()]
    return (sum(1 for x in sents if x.rstrip().endswith("?")) / len(sents)) if sents else 0.0


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " и " + parts[-1] if len(parts) > 2 else " и ".join(parts)


def talk_title(*, words: list[list], meta: dict | None = None, settings: dict | None = None, avoid: set[str] | None = None,
               limit: int = LIMIT) -> dict | None:
    """-> {"text", "accent_words", "post_title", "tags", "speaker", "about"} или None."""
    avoid = avoid or set()
    meta = meta or {}
    if len(words) < 6:
        return None
    sp = speaker_of(meta, settings)
    host = {_norm(x)[:5] for x in re.split(r"\W+", str(meta.get("uploader") or "")) if len(x) >= 3}
    skip = (sp.stems if sp else set()) | host
    ents = [e for e in entities_in(words, skip) if e.score >= 1.5]
    topics = topics_in(words)
    second = sum(1 for w in words if _norm(str(w[2])) in {"ты", "тебе", "тебя", "тобой", "вы", "вам", "вас", "вами", "скажи", "скажите"})
    host_asks = _question_ratio(words) >= 0.6 and second >= 2 and len(words) < 60     # в клипе в основном спрашивает ведущий
    who = sp.short if sp and not host_asks else ""
    cands: list[tuple[list[str], str]] = []                              # (про что, тег-источник)
    if ents:
        top = ents[0]
        sec = ents[1] if len(ents) > 1 else None
        ok2 = bool(sec) and sec.score >= 1.5 and sec.score >= 0.2 * min(top.score, 4.0) \
            and (sec.kind == top.kind or sec.score >= 0.8 * min(top.score, 4.0))      # человек + человек, бренд + бренд
        pair = [top] + ([sec] if ok2 else [])
        cands.append(([e.acc for e in pair], "ent"))
        cands.append(([top.acc], "ent"))
        if len(ents) > 1:
            cands.append(([ents[1].acc], "ent"))
        if topics and topics[0][1] >= 1.2:
            cands.append(([top.acc, topics[0][0]], "ent+topic"))
    if topics and topics[0][1] >= (1.0 if not ents else 1.8):
        cands.append(([topics[0][0]], "topic"))
        if len(topics) > 1 and topics[1][1] >= 1.8:
            cands.append(([topics[0][0], topics[1][0]], "topic"))
    seen = set()
    for parts, why in cands:
        about = _join(parts)
        t = f"{who} про {about}" if who else f"Про {about}"
        t = t[:1].upper() + t[1:]
        if len(t) > limit or t in seen:
            continue
        seen.add(t)
        if t in avoid:
            continue
        post = f"{sp.full} про {about}" if sp and not host_asks else t
        tags = ["".join(e.tokens).lower() for e in ents[:2] if e.n >= 1]
        return {"text": t, "accent_words": len(who.split()) if who else 0, "post_title": post[:100], "tags": tags,
                "speaker": sp.full if sp else "", "about": about, "why": why}
    return None
