"""Названия, описания и хэштеги «как у топовых нарезчиков» — по контексту клипа.

Кто на экране (стример), во что играет (игра), что смотрит или откуда кадры (фильм/сериал) — берётся
из названия источника, ника канала, ссылки и речи. Дальше формат под направление:

  стрим / игра:  «Проверил графику ГТА 6 😂 | T2x2»          #gta6 #гта6 #t2x2 #т2х2 #twitch #нарезка
  реакция:       «Зубарев смотрит Брюс всемогущий: … 😂»     #зубарев #zubarefff #реакция #брюсвсемогущий
  сериал/фильм:  «Домой его не потащат 😨 #айда #сериал»      #айда #сериал #кино #shorts
  эдит:          «Это был единственный вариант | Мстители: Война бесконечности (2018) - 4k edit»

Всё локально, без сети и ключей.
"""
from __future__ import annotations

import random
import re

# (как писать в названии, хэштеги, регулярка по названию/нику/ссылке). Ник ищется только в метаданных,
# не в речи: «строго», «кореш» — обычные слова.
STREAMERS: list[tuple[str, list[str], str]] = [
    ("Братишкин", ["братишкин", "bratishkinoff"], r"братишкин|bratishkin"),
    ("Бустер", ["бустер", "buster"], r"бустер|\bbuster"),
    ("Зубарев", ["зубарев", "zubarefff"], r"зубарев|zubarev|zubarefff"),
    ("T2x2", ["t2x2", "т2х2"], r"t2x2|т2х2"),
    ("Эвелон", ["эвелон", "evelone"], r"эвелон|evelone"),
    ("Мелстрой", ["мелстрой", "mellstroy"], r"мелстрой|mellstroy"),
    ("Стинт", ["стинт", "stint"], r"стинт|\bstint"),
    ("Шадоукек", ["шадоукек", "shadowkekw"], r"шадоукек|shadowkek"),
    ("Хесус", ["хесус", "jesusavgn"], r"хесус|jesusavgn|hesus"),
    ("Мокривский", ["мокривский", "mokrivskyi"], r"мокривск|mokrivsk"),
    ("Ликс", ["ликс", "dmitry_lixxx"], r"\bликс|lixxx"),
    ("Кореш", ["кореш", "koreshzy"], r"koreshzy|\bкореш\b"),
    ("Парадеевич", ["парадеевич", "paradeev1ch"], r"парадеевич|paradeev1ch"),
    ("Строго", ["строго", "strogo"], r"\bstrogo\b"),
    ("Генсуха", ["генсуха", "gensyxa"], r"генсух|gensyxa"),
    ("Фрейм Тамер", ["фреймтамер", "frametamer"], r"фрейм ?тамер|frametamer"),
    ("Квикхантик", ["квикхантик", "quickhuntik"], r"квикхантик|quickhuntik"),
    ("Акулич", ["акулич", "akyuliych"], r"акулич|akyuliych"),
    ("Дрейк", ["дрейк", "drake"], r"\bdrake\b|\bдрейк\b"),
    ("Exile", ["exile", "эксайл"], r"\bexile|эксайл"),
    ("Поперечный", ["поперечный"], r"поперечн"),
    ("Пятёрка", ["пятерка", "fivetv"], r"пят[её]рк|fivetv|5opka"),
    ("xQc", ["xqc"], r"\bxqc\b"),
    ("Kai Cenat", ["kaicenat"], r"kai ?cenat"),
]

# (название, хэштеги, регулярка). Речь тоже учитывается, но нужно ≥2 упоминаний.
GAMES: list[tuple[str, list[str], str]] = [
    ("ГТА 6", ["gta6", "гта6"], r"gta ?(6|vi)\b|гта ?6"),
    ("ГТА 5", ["gta5", "гта5"], r"gta ?(5|v)\b|гта ?5|gta ?(online|rp)|гта ?рп"),
    ("CS2", ["cs2", "кс2"], r"\bcs ?2\b|\bкс ?2\b|counter[ -]?strike|\bкс ?го\b|csgo"),
    ("Dota 2", ["dota2", "дота2"], r"\bdota|\bдот[аеуы]\b"),
    ("Minecraft", ["minecraft", "майнкрафт"], r"minecraft|майнкрафт|майн\b"),
    ("Fortnite", ["fortnite", "фортнайт"], r"fortnite|фортнайт"),
    ("Valorant", ["valorant", "валорант"], r"valorant|валорант"),
    ("PUBG", ["pubg", "пабг"], r"\bpubg|\bпабг"),
    ("Rust", ["rust", "раст"], r"\brust\b"),
    ("Warzone", ["warzone"], r"warzone|варзон"),
    ("Apex", ["apex", "апекс"], r"\bapex\b|апекс"),
    ("Elden Ring", ["eldenring", "элденринг"], r"elden ?ring|элден ?ринг"),
    ("Dark Souls", ["darksouls"], r"dark ?souls|дарк ?соулс"),
    ("Cyberpunk 2077", ["cyberpunk2077", "киберпанк"], r"cyberpunk|киберпанк"),
    ("Roblox", ["roblox", "роблокс"], r"roblox|роблокс"),
    ("Brawl Stars", ["brawlstars", "бравлстарс"], r"brawl ?stars|бравл"),
    ("Standoff 2", ["standoff2", "стандофф2"], r"standoff|стандофф|стендофф"),
    ("Among Us", ["amongus", "амонгас"], r"among ?us|амонг ?ас"),
    ("Lethal Company", ["lethalcompany"], r"lethal ?company|летал компани"),
    ("Phasmophobia", ["phasmophobia", "фазмофобия"], r"phasmophobia|фазмофоби"),
    ("R.E.P.O.", ["repo"], r"\br\.?e\.?p\.?o\b"),
    ("Dead by Daylight", ["dbd", "deadbydaylight"], r"dead ?by ?daylight|\bdbd\b"),
    ("Hollow Knight: Silksong", ["silksong", "hollowknight"], r"silksong|hollow ?knight|холлоу ?найт"),
    ("Battlefield 6", ["battlefield6", "батлфилд"], r"battlefield|батлфилд"),
    ("Call of Duty", ["callofduty", "cod"], r"call ?of ?duty|колда"),
    ("Resident Evil", ["residentevil"], r"resident ?evil|резидент ?ивел|резик"),
    ("Ведьмак", ["witcher", "ведьмак"], r"witcher|ведьмак"),
    ("Red Dead Redemption 2", ["rdr2", "рдр2"], r"red ?dead|\brdr ?2|рдр ?2"),
    ("Сталкер 2", ["stalker2", "сталкер2"], r"stalker|сталкер"),
    ("Atomic Heart", ["atomicheart"], r"atomic ?heart|атомик ?харт"),
    ("Deadlock", ["deadlock", "дедлок"], r"deadlock|дедлок"),
    ("Marvel Rivals", ["marvelrivals"], r"marvel ?rivals"),
    ("Schedule I", ["schedule1"], r"schedule ?(1|i)\b"),
    ("Peak", ["peakgame"], r"\bpeak\b(?= .*(игр|game))"),
    ("Mafia", ["mafia", "мафия"], r"\bmafia\b"),
    ("Hogwarts Legacy", ["hogwartslegacy"], r"hogwarts|хогвартс"),
    ("Fallout", ["fallout", "фоллаут"], r"fallout|фоллаут|фолыч"),
]

# известные франшизы: доп. тег, чтобы попадать в поиск по вселенной
FRANCHISE = [
    (r"мстител|avengers|марвел|marvel|железный человек|тор\b|капитан америка", ["marvel", "мстители"]),
    (r"гарри поттер|harry potter", ["гаррипоттер"]),
    (r"бригада", ["бригада"]),
    (r"слово пацана", ["словопацана"]),
    (r"айда\b", ["айда"]),
    (r"мальчишник", ["мальчишниквевегасе"]),
    (r"во все тяжкие|breaking bad", ["вовсетяжкие", "breakingbad"]),
    (r"игра престолов|game of thrones", ["играпрестолов"]),
    (r"пацаны|the boys", ["пацаны", "theboys"]),
    (r"интерны", ["интерны"]),
    (r"универ", ["универ"]),
    (r"кухня", ["кухня"]),
]

REACT_HEAD = re.compile(r"(?:смотрит|реакция(?: \w+)? на|реагирует на|react(?:s|ion)? to|watching)\s*[«\"“]?([^«»\"“”|#\n]{2,60})", re.I)
JUNK = re.compile(r"\b(s\d{1,2}e\d{1,3}|\d{1,2}x\d{1,3}|сезон \d+|серия \d+|\d{3,4}p|web[- ]?dl|webrip|bluray|bdrip|hdrip|"
                  r"x26[45]|hevc|h\.?26[45]|aac|ac3|dub|rus|eng|lostfilm|newstudio|амедиа|kinopoisk|full ?hd|4k|uhd|"
                  r"полный фильм|смотреть онлайн|в хорошем качестве|shorts|get-save\.com|720p|1080p)\b", re.I)

EMOJI = {"laugh": ["😂", "🤣", "💀"], "shock": ["😨", "😱", "🤯"], "epic": ["🔥", "💀🔥", "⚡️"],
         "sad": ["💔", "🥀"], "rage": ["🤬", "💀"], "calm": ["👀", "🔥"]}


def _find(table, text: str):
    t = (text or "").lower()
    for row in table:
        if re.search(row[2], t):
            return row
    return None


def streamer(*parts: str):
    return _find(STREAMERS, " ".join(p or "" for p in parts))


def game(meta_text: str, speech: str = ""):
    g = _find(GAMES, meta_text)
    if g:
        return g
    s = (speech or "").lower()
    best, n = None, 0
    for row in GAMES:
        k = len(re.findall(row[2], s))
        if k > n:
            best, n = row, k
    return best if n >= 2 else None


def year_of(text: str) -> str:
    m = re.search(r"\b(19[5-9]\d|20[0-4]\d)\b", text or "")
    return m.group(1) if m else ""


def clean_title(raw: str) -> str:
    """Название фильма/сериала из имени файла или заголовка видео."""
    t = re.sub(r"\.(mkv|mp4|avi|mov|m4v|webm)$", "", raw or "", flags=re.I)
    t = re.sub(r"[._]+", " ", t)
    t = re.sub(r"\[[^\]]*\]|\([^)]*(rip|dl|p|rus|eng)[^)]*\)", " ", t, flags=re.I)
    t = JUNK.sub(" ", t)
    t = re.sub(r"\(?\b(19[5-9]\d|20[0-4]\d)\b\)?", " ", t)
    t = re.sub(r"#\S+", " ", t)
    t = re.split(r"\s[|•—–-]\s", t)[0]
    t = re.sub(r"\s+", " ", t).strip(" -–—|:,.")
    return nice_case(t)[:60]


def nice_case(t: str) -> str:
    """«БРАТИШКИН НАЧИНАЕТ … в GTA 6» → «Братишкин начинает … в GTA 6»: капс — в обычный регистр, латиница-аббревиатуры остаются."""
    letters = [c for c in t if c.isalpha()]
    if len(letters) < 5 or sum(c.isupper() for c in letters) / len(letters) < 0.7:
        return t
    ws = [w if re.fullmatch(r"[A-Z0-9.:+-]{2,6}", w) else w.lower() for w in t.split()]
    out = " ".join(ws)
    return out[:1].upper() + out[1:]


def watched_title(source_title: str) -> str:
    """«Зубарев смотрит «Брюс всемогущий»» → «Брюс всемогущий»."""
    m = REACT_HEAD.search(source_title or "")
    if not m:
        return ""
    t = re.split(r"\s(?:#|\||ч\.? ?\d|часть|shorts|стрим)", m.group(1), flags=re.I)[0]
    return clean_title(t)


def tagify(name: str) -> str:
    t = re.sub(r"[^\wа-яё]+", "", (name or "").lower().replace("ё", "е"))
    return t if 2 <= len(t) <= 28 else ""


# Слова из заголовка источника → тема-хэштег (начальная форма). Заголовки бывают и на английском (YouTube отдаёт
# название на языке интерфейса), поэтому ключи двуязычные.
TOPIC_MAP = {
    "yandex": "яндекс", "яндекс": "яндекс", "яндекса": "яндекс", "яндексе": "яндекс", "яндексу": "яндекс",
    "presentation": "презентация", "презентация": "презентация", "презентацию": "презентация", "презентации": "презентация",
    "trailer": "трейлер", "трейлер": "трейлер", "teaser": "тизер", "тизер": "тизер", "review": "обзор", "обзор": "обзор",
    "podcast": "подкаст", "подкаст": "подкаст", "interview": "интервью", "интервью": "интервью",
    "drama": "драма", "драма": "драма", "драму": "драма", "drama": "драма", "news": "новости", "новости": "новости",
    "alice": "алиса", "алиса": "алиса", "алису": "алиса", "алисой": "алиса", "iphone": "iphone", "apple": "apple",
    "sber": "сбер", "сбер": "сбер", "сбера": "сбер", "tinkoff": "тинькофф", "тинькофф": "тинькофф",
    "furry": "фурри", "фурри": "фурри", "horror": "хоррор", "хоррор": "хоррор", "хорроры": "хоррор",
    "easter": "пасхалки", "пасхалки": "пасхалки", "пасхалок": "пасхалки", "glitch": "глитч", "bug": "баги", "баги": "баги",
    "багов": "баги", "баг": "баги", "update": "обновление", "патч": "патч", "patch": "патч",
}
_TOPIC_STOP = set("смотрит смотрим смотрю watches watching watch реакция reaction братишкин bratishkin bratishkinoff от про "
                  "на в и с по the of a to for with его ее это все весь live лайв yac stream стрим".split())


def clean_tag(w: str) -> str:
    w = re.sub(r"[^\wа-яё]+", "", (w or "").lower().replace("ё", "е").replace("#", ""))
    return w if 3 <= len(w) <= 24 and not w.isdigit() else ""


def topic_tags(source_title: str, n: int = 3) -> list[str]:
    """Темы видео из его заголовка: «Братишкин смотрит презентацию от Яндекса» → [яндекс, презентация]."""
    out: list[str] = []
    for tok in re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", source_title or ""):
        low = tok.lower().replace("ё", "е")
        tag = TOPIC_MAP.get(low)
        if tag and tag not in out:
            out.append(tag)
    return out[:n]


def stream_hashtags(*, streamer, who: str = "", game_row=None, topics: list[str] | None = None, site: str = "",
                    source_title: str = "") -> list[str]:
    """Набор для стрима: стример (рус + ник), площадка, темы, «нарезки». Пример:
    #братишкин #bratishkinoff #twitch #твич #яндекс #презентация #нарезки"""
    tags: list[str] = list(streamer[1]) if streamer else ([clean_tag(who)] if clean_tag(who) else [])
    tags += ["kick", "кик"] if site == "kick" else ["twitch", "твич"]
    if game_row:
        tags += list(game_row[1])
    for x in list(topics or []) + topic_tags(source_title):
        x = clean_tag(x)
        if x and x not in tags and len(tags) < 8:
            tags.append(x)
    tags = [x for x in tags if x][:7]
    tags.append("нарезки")
    return tags


def mood_of(words: list[list], why: str = "") -> str:
    txt = " ".join(str(w[2]) for w in words).lower() + " " + (why or "").lower()
    if re.search(r"смех|laugh|ха-?ха|ахах|ржу|ору|угар", txt):
        return "laugh"
    if re.search(r"крик|shout|scream|бля|сука|нахуй|пизд", txt):
        return "rage" if "!" in txt else "laugh"
    if re.search(r"что\?|как\?|почему|офиге|охуе|страшн|жесть|выстрел|gun", txt):
        return "shock"
    if re.search(r"прощай|умер|смерт|плач|люблю|прости", txt):
        return "sad"
    return ""


def _dedupe(tags: list[str], n: int = 8) -> list[str]:
    out, seen = [], set()
    for t in tags:
        t = "#" + t.lstrip("#")
        k = t.lower()
        if len(t) > 2 and k not in seen:
            seen.add(k)
            out.append(t)
    return out[:n]


def build(*, phrase: str, words: list[list], source_title: str, site: str, category: str, preset: str = "",
          uploader: str = "", url: str = "", why: str = "", seed: int = 1) -> dict:
    """-> {"title", "hashtags", "context"} — контекст для описания."""
    r = random.Random(seed)
    speech = " ".join(str(w[2]) for w in words)
    meta_text = f"{source_title} {uploader} {url}"
    st = streamer(meta_text)
    mood = mood_of(words, why) or {"series": "shock", "film": "epic", "podcast": "calm"}.get(category, "laugh")
    em = r.choice(EMOJI[mood])
    phrase = (phrase or "").strip()
    platform_tag = {"twitch": "twitch", "kick": "kick", "youtube": "youtube", "vk": "vkvideo"}.get(site, "")
    tags: list[str] = []
    ctx = ""
    if category == "react":
        film = watched_title(source_title) or ""
        who = st[0] if st else "Стример"
        if film:
            title = f"{who} смотрит «{film}»" + (f": {phrase} {em}" if phrase and len(phrase) < 45 else f" {em}")
        else:
            title = f"{phrase} {em} | Реакция {who}" if phrase else f"Реакция {who} {em}"
        tags = (st[1] if st else []) + ["реакция"] + ([tagify(film)] if tagify(film) else []) + \
            [x for rx, ts in FRANCHISE if re.search(rx, film.lower()) for x in ts] + ["стрим", "приколы", "shorts"]
        ctx = f"{who} смотрит «{film}»" if film else f"Реакция {who}"
    elif category in ("series", "film"):
        name = clean_title(source_title)
        kind = "сериал" if category == "series" else "фильм"
        fr = [x for rx, ts in FRANCHISE if re.search(rx, f"{name} {source_title}".lower()) for x in ts]
        main = tagify(name)
        if preset in ("epic", "film_edit"):
            yr = year_of(source_title)
            title = f"{phrase or name} | {name}" + (f" ({yr})" if yr else "") + " - 4k edit"
            tags = ([main] if main else []) + fr + ["edit", "эдит", kind, "shorts"]
        else:
            ht = " ".join("#" + x for x in ([main] if main else fr[:1]) + [kind])
            title = f"{phrase or name} {em} {ht}".strip()
            tags = ([main] if main else []) + fr + [kind, "кино", "моментыизфильмов" if kind == "фильм" else "сериалы", "shorts"]
        ctx = f"{'Сериал' if category == 'series' else 'Фильм'} «{name}»" if name else ""
    elif category in ("stream", "game"):
        g = game(meta_text, speech)
        who = st[0] if st else (uploader.strip() if uploader and len(uploader) < 25 else "")
        base = phrase or nice_case(re.sub(r"[.…!]+$", "", clean_title(source_title)))
        title = f"{base} {em}" + (f" | {who}" if who and who.lower() not in base.lower() else "")
        tags = stream_hashtags(streamer=st, who=who, game_row=g, site=site, source_title=source_title)
        ctx = " · ".join(x for x in [f"Стример: {who}" if who else "", f"Игра: {g[0]}" if g else ""] if x)
    elif category == "podcast":
        who = st[0] if st else (uploader if uploader and len(uploader) < 30 else "")
        title = f"{phrase} {em}" + (f" | {who}" if who else "") if phrase else f"{clean_title(source_title)} {em}"
        tags = ([*st[1]] if st else ([tagify(who)] if tagify(who) else [])) + ["подкаст", "интервью", "мысли", "shorts"]
        ctx = f"Подкаст / интервью: {clean_title(source_title)}"
    else:
        who = st[0] if st else (uploader if uploader and len(uploader) < 30 else "")
        title = f"{phrase} {em}" if phrase else f"{clean_title(source_title)} {em}"
        tags = (st[1] if st else ([tagify(who)] if tagify(who) else [])) + ["рекомендации", "интересное", "shorts"]
        ctx = who
    title = re.sub(r"\s+", " ", title).strip()
    if len(title) > 100:
        title = title[:97].rsplit(" ", 1)[0] + "…"
    return {"title": title, "hashtags": _dedupe([t for t in tags if t]), "context": ctx, "streamer": st[0] if st else "",
            "emoji": em}


# --------------------------------------------------------------------------------------------
# надпись в кадре (хук): 2–6 слов о том, ЧТО происходит, чтобы зритель не листал дальше
# --------------------------------------------------------------------------------------------
# (регулярка по речи клипа, сколько совпадений нужно, шаблон; {who} — стример, {game} — игра)
HOOK_TOPICS: list[tuple[str, int, str]] = [
    (r"\bдюп|надюпал|дюпа", 1, "Дюп денег ещё работает?|{who} проверяет дюп денег"),
    (r"угнал|угоня|угон\b|наугонял", 1, "{who} угоняет тачку|Угнал и не пожалел"),
    (r"взорв|взрыв|гранат", 2, "{who} взрывает всё вокруг|Это было лишним|{who} устроил взрыв"),
    (r"полиц|копы|копов|розыск|мусор[аов]", 2, "{who} уходит от копов|Копы этого не ожидали"),
    (r"\bбаг|глюк|провалива|исправлен|исправил", 3, "{who} проверяет баги {game}|Исправили ли баги в {game}?|{game} всё ещё сломана?|Эти баги правда починили?"),
    (r"патч|обновлени|апдейт", 2, "{who} разбирает новый патч|Что изменил новый патч?"),
    (r"разочаров|не хватает|бесит|хуже|кринж|не нравит", 2, "Что не так с {game}?|{who} разочарован в {game}|Главная проблема {game}"),
    (r"тюнинг|прокач|бампер|покрас", 2, "{who} тюнингует тачку|Тюнинг, который всех бесит"),
    (r"вертол[её]т", 2, "{who} против вертолётов|Вертолёты не отстают"),
    (r"недвижк|квартир|дом купить|бизнес", 2, "Почему в {game} нельзя купить дом?|Этого не хватает в {game}"),
    (r"сюжет|миссия|квест|концовк", 3, "{who} проходит сюжет {game}|Сюжет {game} удивил"),
    (r"донат|задонат", 2, "{who} читает донаты|Донат, который всё изменил"),
    (r"чат\b|чатик|чатер", 3, "{who} спорит с чатом|Чат был против"),
    (r"твист|развязк|поворот сюжета", 1, "Лучший твист в {game}|Этот твист в {game} никто не ждал"),
    (r"трейлер|тизер", 2, "{who} смотрит трейлер {game}|Реакция на трейлер {game}"),
    (r"\bбосс", 2, "{who} против босса в {game}|Этого босса не пройти"),
    (r"пасхалк|секрет|скрыт", 2, "Секрет в {game}, о котором молчат|{who} нашёл пасхалку в {game}"),
]
GENERIC_CHAPTER = re.compile(r"^(начало|конец|вступление|интро|outro|финал|заключение|итоги?|продолжение|часть \d+|\d+)$", re.I)


ABBR = re.compile(r"\b(gta|гта|rdr|рдр|dlc|npc|пк|cs|кс|fps|nba|fifa|ufc|gg)\b", re.I)


def _hook_case(t: str) -> str:
    t = re.sub(r"\s+", " ", t).strip(" .,;:-–—")
    t = ABBR.sub(lambda m: m.group(1).upper(), t)
    return t[:1].upper() + t[1:]


def hook(*, words: list[list], chapter: str = "", source_title: str = "", uploader: str = "", category: str = "",
         phrase: str = "", chapter_len: float = 0.0, avoid: set[str] | None = None) -> str:
    """Короткая надпись над видео. Порядок: глава автора видео (он сам назвал событие) → тема по речи клипа
    («Братишкин проверяет баги ГТА 6») → короткая яркая фраза из клипа. Мат прячется. Пусто — нечего сказать."""
    from .scoring import is_mat
    speech = " ".join(str(w[2]) for w in words)
    st = streamer(source_title, uploader)
    who = st[0] if st else "Стример"
    g = game(source_title, speech)
    gname = g[0] if g else ""

    def censor(t: str) -> str:
        return " ".join((w[0] + "#%" if len(w) > 2 else w) if is_mat(re.sub(r"[^\wё]", "", w.lower())) else w
                        for w in t.split())

    if category == "react":
        film = watched_title(source_title)
        if film:
            return f"{who} смотрит «{film}»"[:48]
    ch = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", chapter or "")
    ch = nice_case(re.sub(r"\s+", " ", ch).strip(" .,:-–—"))
    ch_ok = bool(ch) and 2 <= len(ch.split()) <= 6 and len(ch) <= 38 and not GENERIC_CHAPTER.match(ch)
    # короткая глава (до 4 минут) — это и есть событие клипа: автор сам его назвал
    avoid = avoid or set()
    if ch_ok and 0 < chapter_len <= 240 and _hook_case(ch) not in avoid:
        return censor(_hook_case(ch))[:48]
    low = speech.lower()
    best, score = None, 0.0
    for rx, need, tpls in HOOK_TOPICS:
        n = len(re.findall(rx, low))
        if n < need or n / need <= score:
            continue
        # варианты темы: первый ещё не использованный в этой нарезке (надписи в серии не повторяются)
        opts = [_hook_case(t.format(who=who, game=gname).replace("  ", " "))[:48]
                for t in tpls.split("|") if "{game}" not in t or gname]
        opts = [o for o in opts if o not in avoid]
        if opts:
            best, score = opts[0], n / need
    if best:
        return best
    if ch_ok and _hook_case(ch) not in avoid:
        return censor(_hook_case(ch))[:48]
    return ""        # обрывок речи не название: дальше работает headline.make (законченная мысль по смыслу)


EMOJI_RE = re.compile("[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F\u200d]+")


def fallback_hook(*, title: str = "", phrase: str = "", words: list[list] | None = None, source_title: str = "") -> str:
    """Запасное название (оно должно быть в КАЖДОМ клипе): заголовок клипа без «| канал», эмодзи и хэштегов →
    название источника, обрезанное по слову. Всё проходит те же проверки, что и основное (headline.title_ok)."""
    from . import headline

    def tidy(t: str, limit: int = 48) -> str:
        t = (t or "").split("|")[0]                      # «Вопрос? 🤣 | Канал» → «Вопрос?»
        t = headline.censor(headline.tidy(t))
        if len(t) > limit:
            t = t[:limit].rsplit(" ", 1)[0].rstrip(" .,;:-–—")
        return _hook_case(t) if t else ""

    # обрывки речи (title/phrase) сюда не берём: если headline.make не нашёл законченной мысли, речь в клипе — шум
    src = tidy(clean_title(source_title) if source_title else "", 40)
    name = headline.guest_name(source_title)
    if name and (not src or not headline.title_ok(src)[0]):
        return f"{name}: главное из разговора"[:48]
    return src or "Главное из этого момента"        # название есть всегда
