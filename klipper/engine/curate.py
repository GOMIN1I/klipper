"""Умный отбор моментов: много кандидатов → подбор границ окна → оценка той же нейронкой (virality.rate) → в нарезку
попадают только клипы не ниже порога (по умолчанию 75).

Раньше момент брался по пику громкости/«стрельбы», окно ставилось с фиксированным отступом, а оценка считалась уже
после рендера, поэтому унылые, но громкие куски проходили. Теперь оценка участвует в выборе: для каждого пика
перебираются начала (с реплики/паузы, чтобы был хук) и концы (на законченной фразе), берётся лучшее окно."""
from __future__ import annotations

import bisect
import logging
import re

import numpy as np

from . import ads as adsmod, scoring, virality

log = logging.getLogger("klipper.curate")

DEFAULT_MIN_VIRAL = 75
CHAPTER_BONUS = 5.0        # автор видео сам отметил таймкодом: небольшая надбавка к рангу
INTEREST_WEIGHT = 18.0     # вклад «яркости» пика в ранг (оценка клипа остаётся главной)


class _Words:
    """Все слова транскрипта одним отсортированным списком: быстрый срез окна без прохода по сегментам."""

    def __init__(self, tr: dict | None):
        self.w: list[list] = []
        for sg in (tr or {}).get("segments", []):
            self.w.extend(sg.get("words") or [])
        self.w.sort(key=lambda x: x[0])
        self.starts = [x[0] for x in self.w]
        self._sent: list[float] | None = None

    def sentence_starts(self, tr: dict | None) -> list[float]:
        """Начала реплик и предложений («…патч. Осталось…»): отсюда можно начать клип."""
        if self._sent is None:
            st = {sg["s"] for sg in (tr or {}).get("segments", [])}
            for i in range(1, len(self.w)):
                if str(self.w[i - 1][2]).rstrip().endswith((".", "!", "?", "…")):
                    st.add(self.w[i][0])
            self._sent = sorted(st)
        return self._sent

    def sentence_ends(self, a: float, b: float) -> list[float]:
        """Концы предложений в [a, b] (слово с точкой/!/? и пауза после): здесь клип может красиво закончиться."""
        out = []
        i = bisect.bisect_left(self.starts, a - 4.0)
        while i < len(self.w) and self.starts[i] < b:
            w = self.w[i]
            if a <= w[1] <= b and str(w[2]).rstrip().endswith((".", "!", "?", "…")):
                nx = self.w[i + 1][0] if i + 1 < len(self.w) else w[1] + 9
                if nx - w[1] >= 0.3:
                    out.append(w[1] + 0.3)
            i += 1
        return out

    def between(self, a: float, b: float) -> list[list]:
        i = bisect.bisect_left(self.starts, a - 4.0)
        out = []
        while i < len(self.w) and self.starts[i] < b:
            if self.w[i][1] > a:
                out.append(self.w[i])
            i += 1
        return out


# реакция сразу после конца фразы: клип нельзя обрывать перед ней
REACT = re.compile(r"^(еба|ёба|бля|пизд|нихуя|нихера|нифига|охуе|ахуе|охре|ахре|офиге|ахах|хаха|хах|аха|ого|ооо|вау|воу|"
                   r"чё|че|чо|жесть|капец|кошмар|серьезн|серьёзн|ладно|стоп|подожд|смотри|какого|красав|изи|ура|да+а|не+т|"
                   r"нормальн|охуенн|ахуенн|пиздат|кайф|имба|топ|лол|ебан|ёбан|сука|блин|фу+|ну нахер|нахер|нахуй)")
TAIL_GAP = 0.6         # пауза, после которой следующая фраза считается новой мыслью
REACT_LOOK = 2.2       # насколько вперёд ищем реакцию после конца фразы
TAIL_MAX = 4.5         # реакция — короткая фраза; длинная следующая мысль в клип не тянется
DANGLING = {"и", "а", "но", "что", "чтобы", "потому", "типа", "короче", "в", "на", "с", "к", "по", "у", "о", "за", "из",
            "это", "как", "если", "когда", "или", "ну", "вот", "the", "and"}   # фраза на них не кончается
CUT_PENALTY = 8.0      # штраф окну, которое всё-таки обрывается перед реакцией


def _emo(sig: dict, a: float, b: float) -> float:
    return max((float(virality._win(sig, k, a, b).max(initial=0)) for k in ("loud", "shout", "scream", "laugh")),
               default=0.0)


def _tail(b: float, words: "_Words", sig: dict) -> tuple[float, float]:
    """Что звучит сразу после конца b. -> (новый конец, штраф).
    Стример обычно реагирует после паузы 0.5–2 с («…в телефоне. — Ебать, так это неплохой патч»), поэтому
    короткая следующая фраза-реакция (мат, «ого», «чё», восклицание, всплеск голоса) или короткая развязка
    («Взрываем тачку») забирается в клип. Длинная следующая мысль не тянется; если она начинается вплотную,
    окно получает небольшой штраф (слово на стыке)."""
    nxt = [w for w in words.between(b, b + REACT_LOOK + TAIL_MAX) if w[1] > b + 0.08]   # и слово, разрезанное концом
    if not nxt or nxt[0][0] > b + REACT_LOOK:
        return b, 0.0                       # долгая пауза — чистая концовка
    gap = max(0.0, nxt[0][0] - b)
    prev = [w for w in words.between(b - 3, b) if w[1] <= b + 0.08]
    asked = bool(prev) and str(prev[-1][2]).rstrip().endswith("?")      # клип кончается вопросом — нужен ответ
    last = str(prev[-1][2]).strip().lower() if prev else ""
    dangling = last.endswith(",") or re.sub(r"[^\wё]+", "", last) in DANGLING       # «…а в него сесть можно а»
    grp = [nxt[0]]
    for w in nxt[1:]:
        if w[0] - grp[-1][1] >= TAIL_GAP or str(grp[-1][2]).rstrip().endswith((".", "!", "?", "…")):
            break                           # фраза кончилась: пауза или точка
        grp.append(w)
    end = grp[-1][1]
    text = [re.sub(r"[^\wё!?]+", "", str(w[2]).lower()) for w in grp]
    react = any(REACT.match(t) for t in text) or any(("!" in str(w[2]) or "?" in str(w[2])) for w in grp[-2:])
    rise = _emo(sig, nxt[0][0], end + 0.5) > _emo(sig, b - 3, b) + 0.4
    if end - grp[0][0] > TAIL_MAX:          # дальше длинная мысль: тянуть нельзя
        k = 0
        while k < min(2, len(grp)) and REACT.match(text[k]):
            k += 1
        if k:                               # но короткое «блядь» / «ого» в её начале — это реакция, его берём
            return grp[k - 1][1] + 0.3, 0.0
        mid = 0.0
        if gap < 0.3:                       # речь идёт без паузы — клип рвёт фразу
            mid = 6.0
        if dangling:
            mid = max(mid, 6.0) + 4.0
        return b, mid + (CUT_PENALTY if rise else 0.0)
    if react or rise or asked or dangling:
        return end + 0.35, 0.0
    if gap < 0.3 or (len(grp) <= 3 and gap <= 1.8):     # рвём речь / короткая развязка
        return end + 0.35, 0.0
    return b, 0.0


def _bounds(duration: float, s: dict, span, mode: str) -> tuple[float, float]:
    lo, hi = 0.0, duration
    if mode == "twitch":
        lo = min(float(s.get("skip_start_seconds", 180)), duration * 0.1)
        hi = duration - min(float(s.get("skip_end_seconds", 120)), duration * 0.1)
    if span:
        lo, hi = max(lo, span[0] or 0), min(hi, span[1] or duration)
    min_len = float(min(s.get("min_length", 20), s.get("length", 45)))
    if hi - lo < min_len:
        lo, hi = (span or (0, duration))[0] or 0.0, min(duration, (span or (0, duration))[1] or duration)
    return lo, hi


def _peaks(total: np.ndarray, t: np.ndarray, lo: float, hi: float, k: int, radius: float,
           used: list[tuple[float, float]]) -> list[int]:
    """k самых ярких пиков кривой интереса, не ближе radius секунд друг к другу."""
    score = total.copy()
    score[(t < lo) | (t > hi)] = -1
    for a, b in used:
        score[(t >= a - 2) & (t <= b + 2)] = -1
    floor = max(0.2, float(np.percentile(total, 60)) if len(total) else 0.0)
    out = []
    for _ in range(k):
        if not len(score):
            break
        i = int(np.argmax(score))
        if score[i] <= floor:
            break
        out.append(i)
        score[(t >= t[i] - radius) & (t <= t[i] + radius)] = -1
    return out


def _starts(peak: float, lo: float, pre_max: float, tr: dict | None, quiet) -> list[float]:
    raw = [peak - d for d in (3, 5, 7, 10, 13, 16, 20, 25) if d <= pre_max]
    if tr:      # начала реплик перед пиком: клип открывается словом, а не серединой фразы
        raw += [sg["s"] for sg in tr.get("segments", []) if peak - pre_max <= sg["s"] <= peak - 2]
    raw += [b - 0.15 for a, b in quiet if peak - pre_max <= b <= peak - 2]
    out, seen = [], set()
    for r in raw:
        c = max(lo, scoring._snap_start(max(lo, r), tr, quiet, limit=2.5))
        key = round(c, 1)
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out[:18]


def _lengths(min_len: float, max_len: float) -> list[float]:
    """Длины окна для перебора. Начинаем с min_len + 0.7: конец подтягивается к паузе (до 2.5 с назад/вперёд),
    и клип не должен оказаться короче нижней границы."""
    ls = {max_len, min_len + 0.7}
    x = min_len + 0.7
    while x < max_len:
        ls.add(round(x, 1))
        x += 4.0
    return sorted(ls)


def _best_window(peak: float, lo: float, hi: float, s: dict, tr: dict | None, quiet, words: _Words, sig: dict,
                 chat: list[float] | None, heat: virality.Heat | None, mode: str,
                 blocked: list[list[float]] | None = None, hard_hi: float | None = None) -> tuple[float, float, dict] | None:
    """hard_hi — граница видео: глава (hi) может кончиться посреди фразы, реакцию за ней всё равно берём."""
    min_len = float(min(s.get("min_length", 20), s.get("length", 45)))
    max_len = float(s.get("length", 45))
    hard_hi = max(hi, hard_hi if hard_hi is not None else hi)
    pre_max = min(25.0, max_len * 0.6)
    seg_starts = words.sentence_starts(tr)
    best = None
    seen = set()
    for a0 in _starts(peak, lo, pre_max, tr, quiet):
        ends = [min(scoring._snap_end(a0 + L, tr, quiet, limit=2.5), hi) for L in _lengths(min_len, max_len)]
        ends += words.sentence_ends(max(a0 + min_len, peak + 2.5), min(a0 + max_len, hi))[-8:]
        for b in ends:
            a = a0
            if b > a + max_len:         # потолок строгий: не длиннее заданного
                b = a + max_len
            pen = 0.0
            for _ in range(4):          # не обрываем перед реакцией: конец уезжает за неё (до 4 коротких фраз)
                b2, p2 = _tail(b, words, sig)
                if b2 <= b + 0.05:
                    pen = p2
                    break
                b2 = min(b2, hard_hi, hi + REACT_LOOK + TAIL_MAX)
                if b2 <= b + 0.05:
                    pen = CUT_PENALTY
                    break
                if b2 - a <= max_len:
                    b = b2
                    continue
                # не влезает — сдвигаем начало на начало реплики, пик должен остаться в клипе
                a2 = next((x for x in seg_starts if b2 - max_len <= x <= peak - 1.0), None)
                if a2 is not None and b2 - a2 >= min_len and a2 >= lo:
                    a, b = a2, b2
                    continue
                pen = CUT_PENALTY
                break
            else:                       # речь всё не кончается — чистого конца рядом нет
                b2, p2 = _tail(b, words, sig)
                pen = CUT_PENALTY if b2 > b + 0.05 else p2
            if b - a < min_len or b < peak + 2.5 or a > peak:     # пол строгий: не короче заданного
                continue
            key0 = (round(a, 1), round(b, 1))
            if key0 in seen:
                continue
            seen.add(key0)
            if blocked and adsmod.overlaps(a, b, blocked):         # чужая реклама в кадр не попадает
                continue
            ws = words.between(a, b)
            v = virality.rate(sig, ws, chat, a, b, mode=mode, audience=heat.level(a, b) if heat else None)
            if pen:                     # оборванная концовка честно снижает оценку (и может не пройти порог)
                v = {**v, "score": int(round(v["score"] - pen)), "cut_end": True}
            key = (v["score"], -(b - a))        # при равной оценке — короче
            if best is None or key > best[0]:
                best = (key, a, b, v)
    return None if best is None else (best[1], best[2], best[3])


def _chapter_of(chapters: list[dict], t: float, duration: float, min_len: float) -> tuple[float, float, str] | None:
    """Глава, в которую попадает момент t: клип не должен перескакивать в другую тему."""
    for k, ch in enumerate(chapters):
        cs = float(ch["s"])
        ce = float(chapters[k + 1]["s"]) if k + 1 < len(chapters) else duration
        if cs <= t < ce:
            return (cs, ce, str(ch.get("title") or "")) if ce - cs >= min_len else None
    return None


def pick(total: np.ndarray, parts: dict, duration: float, s: dict, an: dict, hints: dict | None = None,
         used: list[tuple[float, float]] | None = None, span: tuple[float, float] | None = None,
         mode: str = "twitch") -> tuple[list[dict], bool, dict]:
    """-> (моменты, всё_уже_нарезано, инфо). Каждый момент: start, end, peak, score, viral, why, text.
    инфо: {"target", "asked", "found", "passed", "best", "note"}."""
    hints = hints or {}
    blocked = adsmod.blocked(an.get("tr"), hints.get("ads")) if s.get("skip_ads", True) else []
    if blocked:
        log.info("реклама в видео, пропускаю: %s", [(round(a), round(b)) for a, b in blocked])
    if not s.get("smart_pick", True):
        ms, all_used = scoring.pick_moments(total, parts, duration, s, an["tr"], an["quiet"],
                                            list(used or []) + [tuple(x) for x in blocked], span, mode)
        return ms, all_used, {}
    sig, tr, quiet = an["sig"], an["tr"], an["quiet"]
    chat = an.get("chat") or []
    n_clips = int(s.get("clips", 8))
    min_len = float(min(s.get("min_length", 20), s.get("length", 45)))
    target = int(s.get("min_viral", DEFAULT_MIN_VIRAL) or 0)
    gap = float(s.get("min_gap_seconds", 90)) if mode == "twitch" else max(15.0, min_len)
    lo, hi = _bounds(duration, s, span, mode)
    user_used = list(used or [])
    used = user_used + [tuple(x) for x in blocked]
    t = (np.arange(len(total)) + 0.5) * scoring.BIN
    heat = virality.Heat(hints.get("heat"))
    words = _Words(tr)
    ref = float(np.percentile(total, 97)) if len(total) else 1.0
    ref = ref if ref > 1e-6 else 1.0
    from .transcribe import text_in

    # --- кандидаты: пики интереса + лучший момент каждой главы (таймкоды автора)
    chapters = hints.get("chapters") or []
    cands: list[dict] = []
    for i in _peaks(total, t, lo, hi, max(30, n_clips * 8), min(12.0, gap / 2), used):
        cands.append({"peak": float(t[i]), "i": i, "bonus": 0.0, "chapter": "", "lo": lo, "hi": hi})
    for k, ch in enumerate(chapters):
        cs = float(ch["s"])
        ce = float(chapters[k + 1]["s"]) if k + 1 < len(chapters) else duration
        cs, ce = max(cs, lo), min(ce, hi)
        if ce - cs < min_len:
            continue
        seg = (t >= cs) & (t < ce)
        if seg.any():
            j = int(np.flatnonzero(seg)[int(np.argmax(total[seg]))])
            cands.append({"peak": float(t[j]), "i": j, "bonus": CHAPTER_BONUS, "chapter": str(ch.get("title") or ""),
                          "lo": cs, "hi": ce})
    for c in cands:         # окно целиком внутри одной главы
        if not c["chapter"] and chapters:
            ch = _chapter_of(chapters, c["peak"], duration, min_len)
            if ch:
                c.update(lo=max(c["lo"], ch[0]), hi=min(c["hi"], ch[1]), chapter=ch[2])
    for a0, b0 in used:
        cands = [c for c in cands if not (a0 - 2 <= c["peak"] <= b0 + 2)]

    # --- лучшее окно для каждого кандидата
    scored = []
    for c in cands:
        w = _best_window(c["peak"], c["lo"], c["hi"], s, tr, quiet, words, sig, chat, heat if heat.ok else None, mode,
                         blocked, hard_hi=hi)
        if not w:
            continue
        a, b, v = w
        if mode != "twitch" and tr:     # видео/подкаст: с начала мысли и до точки, не с обрывка и не на полуслове
            a2, b2 = scoring.snap_sentences(a, b, tr, min_len, float(s.get("length", 45)), c["lo"],
                                            max(c["hi"], hi), c["peak"], slack=0.0)
            if (a2, b2) != (round(a, 2), round(b, 2)) and not (blocked and adsmod.overlaps(a2, b2, blocked)):
                v2 = virality.rate(sig, words.between(a2, b2), chat, a2, b2, mode=mode,
                                   audience=heat.level(a2, b2) if heat.ok else None)
                if v2["score"] >= v["score"] - 5:       # законченная мысль стоит пары баллов
                    a, b, v = a2, b2, v2
        strength = min(1.0, float(total[c["i"]]) / ref)
        scored.append({**c, "start": a, "end": b, "viral": v, "rank": v["score"] + INTEREST_WEIGHT * strength + c["bonus"]})
    scored.sort(key=lambda x: -x["rank"])

    # --- выбор: без наложений, не ближе gap/2 по пику, без казино
    casino = s.get("skip_casino", True)
    taken: list[dict] = []
    for c in scored:
        a, b = c["start"], c["end"]
        if any(not (b <= x["start"] or a >= x["end"]) or abs(c["peak"] - x["peak"]) < gap / 2 for x in taken):
            continue
        txt = text_in(tr, a, b) if tr else ""
        if tr and casino and scoring.has_any(txt, scoring.CASINO):
            continue
        c["text"] = txt
        taken.append(c)
    # глава автора («ГОЛАЯ ЖЕНЩИНА ВЫЛЕТЕЛА С МАШИНЫ») — сам автор отметил событие: небольшая фора к порогу
    passed = [c for c in taken if c["viral"]["score"] + c["bonus"] >= target and not c["viral"].get("cut_end")]
    log.info("curate: оценки окон %s", sorted((c["viral"]["score"] for c in taken), reverse=True)[:40])
    chosen = passed[:n_clips]
    note = ""
    if target and len(passed) < n_clips:
        if not passed and taken:
            chosen = sorted(taken, key=lambda x: -x["viral"]["score"])[:min(3, n_clips)]
            top = chosen[0]["viral"]["score"]
            note = (f"Моментов с оценкой {target}+ не нашлось: лучший набрал {top}. Взял самые сильные. "
                    f"Попробуй другое видео или сними порог в настройках")
        elif taken:
            note = (f"Нашлось {len(passed)} из {n_clips} запрошенных клипов с оценкой {target}+. "
                    f"Остальные слабее порога, их не брал")
    out = []
    for c in chosen:
        contrib = {k: float(v[max(0, c["i"] - 10): c["i"] + 10].max()) for k, v in parts.items()}
        why = [scoring.TAG_OF[k] for k, v in sorted(contrib.items(), key=lambda kv: -kv[1]) if v > 0.3][:3]
        if c["chapter"] and c["bonus"]:
            why = [("глава: " + c["chapter"])[:40]] + why[:2]
        out.append({"start": round(c["start"], 2), "end": round(c["end"], 2), "peak": round(c["peak"], 2),
                    "score": round(float(total[c["i"]]), 2), "why": ", ".join(why) or "момент",
                    "text": c.get("text", ""), "viral_pre": c["viral"]["score"],
                    "chapter": c.get("chapter", ""), "chapter_len": round(c["hi"] - c["lo"], 1) if c.get("chapter") else 0})
    all_used = not out and bool(user_used)
    info = {"target": target, "asked": n_clips, "found": len(out), "passed": len(passed),
            "best": max((c["viral"]["score"] for c in taken), default=0), "note": note,
            "ads": [[round(a, 1), round(b, 1)] for a, b in blocked]}
    log.info("curate: кандидатов %d, окон %d, выбрано %d (порог %s, прошли %d)", len(cands), len(scored), len(out),
             target, len(passed))
    return out, all_used, info
