"""Русские имена: пол, начальная форма и винительный падеж («про Моргенштерна», «про Дерипаску», «про Полину»).

Без внешних библиотек (морфологические анализаторы ошибаются на фамилиях и ником). Правила рассчитаны на то, что
Whisper пишет имя в том падеже, в каком его сказали: Моргенштерн / Моргенштерна / Моргенштерном / Моргенштерне —
на выходе всегда «Моргенштерна». Известных людей и места берём готовыми из entities.json.
"""
from __future__ import annotations

import re

MALE = set("""александр алексей алёша андрей антон артём артем артур борис вадим валентин валерий василий виктор виталий
владимир владислав вячеслав геннадий георгий глеб григорий гриша данил даниил даня денис дима дмитрий евгений егор
иван игорь илья кирилл константин костя лев лёва леонид максим матвей михаил миша никита николай олег павел пётр
петр рома роман ростислав руслан сергей серёжа сережа семён семен станислав степан тимофей тимур фёдор федор юрий
юра ян яна_ отар нурлан хабиб магомед рамзан аслан арсен арман давид гия гоги заур зураб эльдар рустам рашид самвел
тигран эдуард эльмар арсений богдан влад вова вася коля ваня саша женя паша гена жора слава тёма тема стас лёша
марк мирон мансур мурад ильяс ильдар айрат азат тагир шамиль махач джейсон майкл дэвид джон том джо илон марк
канье""".split()) - {"яна_"}
FEMALE = set("""александра алёна алена алина алиса алла анастасия настя анна аня валентина валерия вера вероника виктория
галина дарья даша диана евгения екатерина катя елена ева елизавета лиза зоя инна ирина ира карина кира клавдия ксения
ксюша лариса лидия лилия любовь люба людмила люда маргарита рита марина мария маша милана надежда надя наталья наташа
нина оксана олеся ольга оля полина раиса светлана света софия софья соня тамара татьяна таня ульяна юлия юля яна
эльвира элина жанна злата аделина амина амира мадина зарина лейла самира тина тайлор билли ариана бейонсе рианна
ольга_""".split()) - {"ольга_"}
# мужские имена на -а/-я: склоняются как женские, но род мужской
MALE_A = {"никита", "илья", "данила", "лёва", "жора", "гия", "миша", "саша", "женя", "паша", "гена", "слава", "вова",
          "вася", "коля", "ваня", "дима", "юра", "лёша", "алёша", "серёжа", "сережа", "гриша", "костя", "рома", "тёма", "тема",
          "гоги", "аня_"} - {"аня_"}

SURNAME_M = re.compile(r"(ов|ев|ёв|ин|ын|ский|цкий|ской|ой|ий|ых|их|ич|ук|юк|чук|енко|ко|ян|швили|дзе|ани|ава|берг|"
                       r"штейн|штерн|ман|ер|сон|ский)$", re.I)


_MALE_E = {x.replace("ё", "е") for x in MALE}
_FEM_E = {x.replace("ё", "е") for x in FEMALE}
_MALE_A_E = {x.replace("ё", "е") for x in MALE_A}


def first_name(token: str) -> tuple[str, str]:
    """Слово — имя? -> (именительный, пол) или ("", ""). Понимает падежи: Полину/Полины/Отара/Олегу/Ксении."""
    low = (token or "").lower().replace("ё", "е")
    if len(low) < 3:
        return "", ""
    cands = [low]
    for end, reps in (("у", ("а",)), ("ы", ("а",)), ("е", ("а", "")), ("ой", ("а",)), ("ою", ("а",)), ("ю", ("я",)),
                      ("и", ("я", "а", "ий", "ия")), ("ей", ("я", "ь")), ("ем", ("", "ь", "й")), ("ом", ("",)),
                      ("а", ("",)), ("я", ("й", "ь", "")), ("ию", ("ия",)), ("ии", ("ия", "ий"))):
        if low.endswith(end):
            for r in reps:
                cands.append(low[: len(low) - len(end)] + r)
    for c in cands:
        if c in _MALE_A_E or c in _MALE_E:
            return c, "m"
        if c in _FEM_E:
            return c, "f"
    return "", ""


def gender_of(first: str, surname: str = "", observed: list[str] | None = None) -> str:
    """'m' | 'f' | '' (не знаем)."""
    g = first_name(first)[1]
    if g:
        return g
    f = (first or "").lower().replace("ё", "е")
    fl = (first or "").lower()
    if fl in MALE_A or f in {x.replace("ё", "е") for x in MALE_A}:
        return "m"
    if fl in FEMALE or f in {x.replace("ё", "е") for x in FEMALE}:
        return "f"
    if fl in MALE or f in {x.replace("ё", "е") for x in MALE}:
        return "m"
    s = (surname or "").lower()
    if re.search(r"(ова|ева|ёва|ина|ына|ская|цкая|ая)$", s):
        return "f"
    if re.search(r"(ов|ев|ёв|ин|ын|ский|цкий)$", s):
        return "m"
    for o in observed or []:
        if re.search(r"(ой|ою|ую|ы|у)$", o.lower()) and re.search(r"(ов|ев|ин|ын)", o.lower()):
            return "f" if re.search(r"(ой|ою|ую)$", o.lower()) else ""
    return ""


VOWELS = "аеёиоуыэюя"
ADJ_M = re.compile(r"(ск|цк|ков|н|в)(ий|ой|ого|ому|им|ым|ом)$", re.I)
INDECLINABLE = re.compile(r"(ье|ие|ии|ию|ио|ау|ею|ли|ви|ни|дзе|ко|ло|ро|то|ча|ше)$", re.I)


def _cap(src: str, new: str) -> str:
    return new[:1].upper() + new[1:] if src[:1].isupper() else new


def acc_token(token: str, gender: str = "m", animate: bool = True) -> str:
    """Одно слово имени в винительный падеж, в каком бы падеже оно ни было сказано.
    gender: 'm' | 'f'; animate: человек/животное (у мужского рода винительный = родительному)."""
    t = token
    low = t.lower()
    if len(low) < 3 or not re.search(r"[а-яё]", low):
        return t
    if gender == "f":
        # Полина/Полины/Полине/Полиной/Полину → Полину; Собчак/Поберет — женские фамилии на согласную не склоняются
        for end, rep in (("ией", "ию"), ("ии", "ию"), ("ией", "ию"), ("ей", "ю"), ("ою", "у"), ("ой", "у"), ("ую", "ую"),
                         ("ая", "ую"), ("ы", "у"), ("и", "у"), ("е", "у"), ("а", "у"), ("я", "ю"), ("у", "у"), ("ю", "ю")):
            if low.endswith(end):
                if end in ("е", "и", "ы") and not re.search(r"[бвгджзклмнпрстфхцчшщ" + "ь" + "]" + end + "$", low) \
                        and not low.endswith(("ии", "ие")):
                    continue
                return _cap(t, low[:-len(end)] + rep)
        return t
    if not animate:
        return t
    # прилагательные фамилии: Вишневский/Вишневского/Вишневскому/Вишневским/Вишневском → Вишневского
    if re.search(r"(ск|цк)(ий|ой|ого|ому|им|ым|ом)$", low) or (re.search(r"(ной|вой|ный|вый|ной)$", low) and len(low) > 6):
        for end in ("ого", "ому", "ий", "ой", "ый", "им", "ым", "ом"):
            if low.endswith(end):
                return _cap(t, low[: -len(end)] + "ого")
    if re.search(r"(ие|ье|ии|ио|ию)$", low) or INDECLINABLE.search(low) and low[-1] in "иоеу" and not low.endswith("е"):
        return t                                   # Канье, Кушанашвили, Тимати — не склоняются
    # творительный: Моргенштерном/Дмитрием/Игорем/Путиным → именительный → винительный
    if low.endswith("ом") and len(low) > 5:
        return _cap(t, low[:-2] + "а")
    if low.endswith("ем") and len(low) > 5:
        stem = low[:-2]
        return _cap(t, (stem[:-1] + "ия") if stem.endswith("и") else (stem + "я"))
    if re.search(r"(ов|ев|ёв|ин|ын)(ым|им)$", low):
        return _cap(t, low[:-2] + "а")
    if low.endswith("а") or low.endswith("я"):
        return t                                   # родительный = винительный (Моргенштерна, Игоря)
    if low.endswith("у"):
        return _cap(t, low[:-1] + "а")             # дательный Моргенштерну → Моргенштерна
    if low.endswith("ю"):
        return _cap(t, low[:-1] + "я")
    if low.endswith("е") and len(low) > 3 and low[-2] in "бвгджзклмнпрстфхцчшщ":
        return _cap(t, low[:-1] + "а")             # предложный Уэсте → Уэста
    if low.endswith("й") or low.endswith("ь"):
        return _cap(t, low[:-1] + "я")
    if low[-1] in "бвгджзклмнпрстфхцчшщ":
        return _cap(t, low + "а")                  # именительный Моргенштерн → Моргенштерна
    return t


def accusative(tokens: list[str], gender: str = "", animate: bool = True) -> str:
    """Имя целиком («Канье Уэст», «Олег Дерипаска») в винительном падеже. Для людей: род — по имени, по фамилии,
    иначе мужской. Фамилия женщины на согласную не склоняется."""
    if not tokens:
        return ""
    g = gender
    if not g and animate:
        first = tokens[0] if len(tokens) > 1 else ""
        g = gender_of(first, tokens[-1], tokens) or "m"
    out = []
    for i, tok in enumerate(tokens):
        gg = g
        if i == 0 and len(tokens) > 1:
            nom, fg = first_name(tok)
            gg = fg or g                      # «Никита Михалков»: имя на -а, но мужское
            if nom and gg == "m" and nom in _MALE_A_E:
                out.append(_cap(tok, _male_a_acc(nom)))
                continue
        out.append(acc_token(tok, gg or "m", animate))
    return " ".join(out)


def _male_a_acc(low: str) -> str:
    """Мужские имена на -а/-я в разных падежах → винительный: Никита/Никиты/Никите/Никитой → Никиту."""
    low = low.replace("ё", "е") if low.replace("ё", "е") in _MALE_A_E else low
    for end, rep in (("ой", "у"), ("ою", "у"), ("ей", "ю"), ("ы", "у"), ("и", "у"), ("е", "у"), ("а", "у"), ("я", "ю")):
        if low.endswith(end) and not (end in ("и", "ы", "е") and len(low) < 4):
            return low[:-len(end)] + rep
    return low


def looks_like_person(tokens: list[str]) -> bool:
    if len(tokens) >= 2 and (gender_of(tokens[0]) or SURNAME_M.search(tokens[-1])):
        return True
    return len(tokens) == 1 and bool(SURNAME_M.search(tokens[0])) and len(tokens[0]) > 5
