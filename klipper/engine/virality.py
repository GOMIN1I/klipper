"""AI-оценка клипа 0..100: насколько ролик «залетит». Считается на компьютере, без интернета и ключей,
из того же, что слышит и видит программа: речь (Whisper), смех/крик/громкость (анализ звука),
чат стрима, длина, темп речи, первые секунды (хук), концовка, мат.

Возвращает итог, оценку по частям, буквенный грейд и подсказки, что улучшить."""
from __future__ import annotations

import numpy as np

PARTS = {
    "hook": "Хук (первые 3 с)",
    "emotion": "Эмоции",
    "pace": "Темп",
    "chat": "Реакция аудитории",
    "length": "Длина",
    "ending": "Концовка",
    "speech": "Смысл / речь",
}
WEIGHTS = {"hook": 0.24, "emotion": 0.22, "pace": 0.12, "chat": 0.12, "length": 0.1, "ending": 0.1, "speech": 0.1}
HOOK_WORDS = ("смотри", "смотрите", "что", "как", "почему", "зачем", "кто", "ого", "блин", "капец", "жесть",
              "вау", "стоп", "подожди", "серьёзно", "серьезно", "нет", "да ладно", "реально", "?")


def _win(sig: dict, key: str, a: float, b: float) -> np.ndarray:
    t = np.asarray(sig.get("t", []), dtype=float)
    v = np.asarray(sig.get(key, []), dtype=float)
    if not len(t) or len(v) != len(t):
        return np.zeros(0)
    return v[(t >= a) & (t < b)]


def _action(sig: dict, a: float, b: float) -> float:
    """0..1: доля времени, где в игре что-то происходит (выстрелы, удары, громкие всплески)."""
    g, im, ld = _win(sig, "gun", a, b), _win(sig, "impact", a, b), _win(sig, "loud", a, b)
    n = max(len(g), len(im), len(ld))
    if not n:
        return 0.0
    act = np.zeros(n, bool)
    for v, th in ((g, 0.5), (im, 0.5), (ld, 0.8)):
        if len(v) == n:
            act |= v > th
    return float(act.mean())


def _clamp(x: float) -> float:
    return float(max(0.0, min(100.0, x)))


class Heat:
    """«Самые пересматриваемые места» YouTube: [[начало, конец, 0..1], ...]. level(a, b) — насколько окно популярнее
    остального видео: 0 = как самое скучное, 1 = как самое пересматриваемое (доля участков, которые слабее)."""

    def __init__(self, heat: list | None):
        self.h = [(float(x[0]), float(x[1]), float(x[2])) for x in (heat or []) if len(x) >= 3 and x[1] > x[0]]
        self.vals = np.sort(np.array([x[2] for x in self.h])) if self.h else np.zeros(0)
        self.ok = len(self.h) >= 8 and float(self.vals[-1] - self.vals[0]) > 0.05

    def level(self, a: float, b: float) -> float | None:
        if not self.ok:
            return None
        num = den = 0.0
        for s0, e0, v in self.h:
            ov = min(b, e0) - max(a, s0)
            if ov > 0:
                num += v * ov
                den += ov
        if den <= 0:
            return None
        return float(np.searchsorted(self.vals, num / den, side="right")) / len(self.vals)


def rate(sig: dict | None, words: list[list] | None, chat: list[float] | None, a: float, b: float,
         stream_chat_rate: float | None = None, mode: str = "twitch", audience: float | None = None) -> dict:
    """audience — 0..1 из Heat.level: реакция зрителей, когда чата нет (YouTube)."""
    sig = sig or {}
    words = words or []
    dur = max(1.0, b - a)
    parts: dict[str, float] = {}
    tips: list[str] = []

    # --- хук: энергия и речь в первые 3 с относительно всего клипа
    loud_all = _win(sig, "loud", a, b)
    loud_h = _win(sig, "loud", a, a + 3)
    w_h = [w for w in words if w[0] < a + 3]
    hook = 40.0
    if len(loud_all) and len(loud_h):
        hook += 18 * float(np.clip(loud_h.mean() - loud_all.mean() + 0.5, -1, 2))
    hook += min(20, len(w_h) * 3)
    first = " ".join(str(w[2]).lower() for w in w_h)
    if any(h in first for h in HOOK_WORDS):
        hook += 15
    if not w_h:
        hook -= 15
        tips.append("В первые 3 секунды тишина — начни клип с фразы или действия")
    parts["hook"] = _clamp(hook)

    # --- эмоции: смех, крик, удары, громкие всплески
    emo = 0.0
    for key, k in (("laugh", 1.0), ("scream", 0.9), ("shout", 0.7), ("impact", 0.5), ("gun", 0.3)):
        v = _win(sig, key, a, b)
        if len(v):
            emo = max(emo, float(np.percentile(v, 95)) * 22 * k)
    parts["emotion"] = _clamp(25 + emo)
    if parts["emotion"] < 45:
        tips.append("Мало эмоций — включи дофаминовые вставки (зум, звук, эмодзи) или выбери момент с реакцией")

    # --- темп речи: идеал 2–3.6 слова в секунду, минимум пауз
    wps = len(words) / dur
    if wps <= 0.3:
        pace = 30.0 if mode == "film" else 25.0
    elif wps < 2.0:
        pace = 40 + (wps - 0.3) / 1.7 * 45
    elif wps <= 3.6:
        pace = 90.0
    else:
        pace = max(55.0, 90 - (wps - 3.6) * 20)
    # паузы в речи, где в игре идёт экшен (выстрелы, удары, громкий звук), — не провисание, а геймплей
    act = _action(sig, a, b)
    if wps < 2.0 and mode != "film":
        pace += 25 * act
    long_gaps = 0.0
    for i in range(len(words) - 1):
        g0, g1 = words[i][1], words[i + 1][0]
        if g1 - g0 > 1.5:
            long_gaps += (g1 - g0) * (1.0 - (_action(sig, g0, g1) if mode != "film" else 0.0))
    pace -= min(30, long_gaps / dur * 120)
    parts["pace"] = _clamp(pace)
    if long_gaps > dur * 0.2:
        tips.append("Много пауз — сократи клип или ускорь")

    # --- чат: плотность сообщений в окне против среднего по стриму
    if chat:
        n = sum(1 for x in chat if a <= x <= b)
        rate_c = n / dur * 60
        base = stream_chat_rate or max(1.0, len(chat) / max(1.0, (max(chat) - min(chat)) / 60))
        parts["chat"] = _clamp(35 + 25 * np.log2(max(0.25, rate_c / max(0.1, base))) + min(20, n / 4))
    elif audience is not None:   # чата нет, но известно, какие места зрители пересматривают
        parts["chat"] = _clamp(30 + 65 * audience)
    else:
        parts["chat"] = 55.0     # нет данных — нейтрально

    # --- длина: до 55 с штрафа нет (клип с рекламной вставкой должен уложиться в минуту), дальше оценка падает
    if 15 <= dur <= 55:
        ln = 100.0
    elif dur < 15:
        ln = 60 + (dur - 7) * 5
    elif dur <= 60:
        ln = 100 - (dur - 55) * 4.0
    else:
        ln = max(35.0, 80.0 - (dur - 60) * 0.6)
    parts["length"] = _clamp(ln)
    if dur > 58:
        tips.append("Клип длиннее минуты: с рекламой в нём будет две вставки")

    # --- концовка: пик эмоции ближе к концу и слова не обрываются
    ending = 55.0
    if len(loud_all) >= 4:
        q = len(loud_all) // 4
        if loud_all[-q:].mean() >= loud_all.mean():
            ending += 20
    if words and b - words[-1][1] < 1.2:
        ending += 10
    if words and b - words[-1][1] < 0.15:
        ending -= 15
        tips.append("Фраза в конце обрывается — сдвинь конец клипа на секунду")
    parts["ending"] = _clamp(ending)

    # --- речь: есть ли что-то цепляющее для подписи
    txt = " ".join(str(w[2]) for w in words)
    speech = 40 + min(35, len(set(txt.lower().split())) * 1.2)
    if "?" in txt or "!" in txt:
        speech += 10
    parts["speech"] = _clamp(speech)

    total = sum(parts[k] * WEIGHTS[k] for k in WEIGHTS)
    from .scoring import is_mat
    mat_n = sum(1 for w in words if is_mat(str(w[2])))
    if mat_n >= 3:
        tips.append("Много мата — TikTok может урезать охват. Включи цензуру или пометь клип «мат»")
    total = _clamp(total)
    grade = "S" if total >= 85 else "A" if total >= 72 else "B" if total >= 58 else "C" if total >= 45 else "D"
    verdict = {"S": "Залетит с высокой вероятностью", "A": "Сильный клип", "B": "Нормально, можно лучше",
               "C": "Слабовато", "D": "Скорее не зайдёт"}[grade]
    return {"score": int(round(total)), "grade": grade, "verdict": verdict,
            "parts": {k: int(round(v)) for k, v in parts.items()}, "tips": tips[:3], "mat": mat_n}
