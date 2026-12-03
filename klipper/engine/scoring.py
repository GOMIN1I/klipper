"""Скоринг моментов: сигналы (чат, звук, слова) → кривая интереса → лучшие моменты → границы клипов.
Плюс режим «По частям» и оценка частей 1–10."""
from __future__ import annotations

import re

import numpy as np

BIN = 0.5

EXCLAIM = ["ого", "вау", "жесть", "офигеть", "охренеть", "обалдеть", "капец", "блин", "ничего себе", "да ладно",
           "не может быть", "ахах", "хаха", "аха", "ура", "есть", "давай", "погнали", "красава", "имба", "кринж",
           "мама", "боже", "господи", "стоп", "что", "как", "бля", "блять", "пиздец", "нихуя", "ахуеть", "хуя",
           "ебать", "сука", "wow", "omg", "what", "no way", "lol"]
MAT = ["бля", "блять", "блядь", "пизд", "хуй", "хуе", "хуя", "ебат", "ебан", "еба", "сука", "нахуй", "похуй", "мудак",
       "пидор", "залуп", "ебл", "заеб", "уеб", "выеб", "проеб", "наеб", "съеб", "отъеб", "доеб", "поеб", "ебу", "ебё",
       "ебн", "нихуя", "нихуе", "охуе", "ахуе", "охуи", "ахуи", "нахер", "fuck", "shit"]
CASINO = ["казино", "казик", "слот", "рулетк", "ставк", "ставлю", "бонуск", "бонус бай", "депозит", "промокод", "занос",
          "заносы", "фриспин", "букмекер", "1xbet", "мелбет", "пинап", "pin up", "stake", "лудик", "лудомани", "скаттер"]

ENDINGS = sorted(["иями", "ями", "ами", "ией", "иям", "ием", "иях", "ого", "его", "ому", "ему", "ыми", "ими", "ешь", "ишь",
                  "ете", "ите", "ала", "ила", "ыла", "ела", "али", "или", "ыли", "ели", "ать", "ять", "еть", "ить",
                  "уть", "ться", "тся", "ой", "ей", "ий", "ый", "ая", "яя", "ое", "ее", "ые", "ие", "ую", "юю",
                  "ов", "ев", "ам", "ям", "ах", "ях", "ом", "ем", "ую", "ют", "ут", "ат", "ят", "ал", "ил", "ыл",
                  "ел", "ло", "ла", "ли", "а", "я", "о", "е", "ы", "и", "у", "ю", "ь", "й"], key=len, reverse=True)

TAG_OF = {"gun": "стрельба", "laugh": "смех", "chat": "чат", "scream": "крик", "impact": "удары", "shout": "громкость",
          "react": "восклицания", "words": "слова", "replay": "пересматривают"}
BASE_W = {"chat": 0.7 * 3, "gun": 2.0, "laugh": 1.5, "scream": 1.2, "impact": 0.8, "shout": 0.6, "react": 1.0,
          "words": 2.5, "replay": 2.0}


def norm(w: str) -> str:
    return w.lower().replace("ё", "е").strip(".,!?…:;\"'«»()-—")


def stem(w: str) -> str:
    w = norm(w)
    if len(w) <= 4:
        return w
    for e in ENDINGS:
        if w.endswith(e) and len(w) - len(e) >= 3:
            return w[: -len(e)]
    return w


def keyword_stems(text: str) -> list[list[str]]:
    """«жесть, ну ты даёшь» → [["жест"], ["ну","ты","дает"]] (фразы — последовательности основ)."""
    out = []
    for part in re.split(r"[,;\n]+", text or ""):
        ws = [stem(w) for w in part.split() if norm(w)]
        if ws:
            out.append(ws)
    return out


def has_any(text: str, roots: list[str]) -> bool:
    t = " " + norm(text).replace(",", " ") + " "
    return any(r in t for r in roots)


def is_mat(word: str) -> bool:
    w = norm(word)
    return any(w.startswith(m) or (len(m) > 3 and m in w) for m in MAT)


def _smooth(x: np.ndarray, sec: float) -> np.ndarray:
    k = max(1, int(sec / BIN))
    if k <= 1 or len(x) < k:
        return x
    win = np.hanning(k + 2)[1:-1]
    return np.convolve(x, win / win.sum(), "same")


def _z(x: np.ndarray) -> np.ndarray:
    med = np.median(x)
    mad = np.median(np.abs(x - med)) * 1.4826
    if mad < 1e-6:
        mad = x.std() + 1e-6
    return (x - med) / mad


def chat_curve(times: list[float], n: int, delay: float) -> np.ndarray:
    if not times:
        return np.zeros(n)
    idx = ((np.asarray(times) - delay) / BIN).astype(int)
    idx = idx[(idx >= 0) & (idx < n)]
    h = np.bincount(idx, minlength=n).astype(float)
    h = _smooth(h, 8)
    return np.clip(_z(h) - 0.5, 0, None)


def word_curves(tr: dict | None, n: int, keywords: str) -> tuple[np.ndarray, np.ndarray]:
    react = np.zeros(n)
    words = np.zeros(n)
    if not tr:
        return react, words
    kws = keyword_stems(keywords)
    allw = [w for s in tr.get("segments", []) for w in s["words"]]
    stems = [stem(w[2]) for w in allw]
    ex_roots = [stem(e) for e in EXCLAIM if " " not in e]
    for i, w in enumerate(allw):
        k = int(w[0] / BIN)
        if not 0 <= k < n:
            continue
        nw = norm(w[2])
        if stems[i] in ex_roots or is_mat(nw) or w[2].endswith("!"):
            react[k] += 1.0 + (0.5 if w[2].endswith("!") else 0)
        for ph in kws:
            if stems[i:i + len(ph)] == ph or (len(ph) == 1 and stems[i].startswith(ph[0])):
                words[k] += 2.0
    for e in EXCLAIM:
        if " " in e:
            for s in tr.get("segments", []):
                if e in norm(s["text"]):
                    k = int(s["s"] / BIN)
                    if 0 <= k < n:
                        react[k] += 1.5
    return _smooth(react, 3), _smooth(words, 3)


def heat_curve(heat: list | None, n: int) -> np.ndarray:
    """«Самые пересматриваемые места» YouTube → кривая интереса: только то, что заметно выше среднего."""
    out = np.zeros(n)
    if not heat or len(heat) < 8:
        return out
    vals = np.array([x[2] for x in heat], dtype=float)
    base = float(np.median(vals))
    top = float(vals.max())
    if top - base < 0.05:
        return out
    for a, b, v in heat:
        i, j = max(0, int(a / BIN)), min(n, int(b / BIN) + 1)
        if j > i:
            out[i:j] = np.maximum(out[i:j], max(0.0, (v - base) / (top - base)) * 4.0)
    return out


def interest(sig: dict, chat: list[float], tr: dict | None, s: dict, mode: str = "twitch",
             hints: dict | None = None) -> tuple[np.ndarray, dict]:
    n = len(sig["t"])
    curves = {
        "gun": sig["gun"], "laugh": sig["laugh"], "scream": sig["scream"], "impact": sig["impact"],
        "shout": np.maximum(sig["shout"], sig["loud"] * 0.5),
        "chat": chat_curve(chat, n, float(s.get("chat_delay_seconds", 5))) if mode == "twitch" else np.zeros(n),
    }
    curves["react"], curves["words"] = word_curves(tr, n, s.get("keywords", ""))
    if (hints or {}).get("heat"):
        curves["replay"] = heat_curve(hints["heat"], n)
    sliders = s.get("sliders") or {}
    total = np.zeros(n)
    parts = {}
    for name, c in curves.items():
        sl = sliders.get(name if name != "words" else "react", 5)
        if name == "words":
            sl = 10 if (s.get("keywords") or "").strip() else 0
        if not sl or not len(c):
            continue
        w = BASE_W[name] * sl / 5
        part = _smooth(np.clip(c, 0, 8), 4) * w
        parts[name] = part
        total += part
    return total, parts


def _snap_start(t: float, tr: dict | None, quiet: list[tuple[float, float]], limit: float = 4.0) -> float:
    best = t
    cands = []
    if tr:
        cands += [sg["s"] for sg in tr.get("segments", []) if t - limit <= sg["s"] <= t + 1.0]
    cands += [b - 0.15 for a, b in quiet if t - limit <= b <= t + 1.0]
    if cands:
        best = min(cands, key=lambda c: (abs(c - t) + (0 if c <= t else 1.5)))
    return max(0.0, best)


def _snap_end(t: float, tr: dict | None, quiet: list[tuple[float, float]], limit: float = 4.0) -> float:
    best = t
    cands = []
    if tr:
        cands += [sg["e"] + 0.25 for sg in tr.get("segments", []) if t - 1.5 <= sg["e"] <= t + limit]
    cands += [a + 0.2 for a, b in quiet if t - 1.5 <= a <= t + limit]
    if cands:
        best = min(cands, key=lambda c: (abs(c - t) + (0 if c >= t else 1.0)))
    return best


WEAK_HEAD = re.compile(r"^(и|а|но|потому|поэтому|так что|то есть|ну|да|ага|угу|это|потом|тоже|ещё|еще)\b", re.I)


def sentences(tr: dict | None) -> list[dict]:
    """Слова транскрипта → предложения: рвём на . ! ? … или паузе > 0,8 с.
    {a, b, head, tail, n, full}: full — перед фразой закончилось предложение (а не просто пауза)."""
    words = []
    for seg in (tr or {}).get("segments", []):
        words += [(float(w[0]), float(w[1]), str(w[2]).strip()) for w in seg.get("words") or [] if str(w[2]).strip()]
    words.sort()
    out, cur = [], []
    for w in words:
        gap = w[0] - cur[-1][1] if cur else 0.0
        # пауза > 0,8 с — граница; в длинном куске без знаков (распознавание не расставило точки) хватает 0,35 с
        if cur and (gap > 0.8 or (gap > 0.35 and cur[-1][1] - cur[0][0] > 8)):
            out.append(cur)
            cur = []
        cur.append(w)
        if re.search(r"[.!?…]$", w[2]):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    res = []
    for i, c in enumerate(out):
        full = i == 0 or bool(re.search(r"[.!?…]$", out[i - 1][-1][2]))
        res.append({"a": c[0][0], "b": c[-1][1], "head": c[0][2], "tail": c[-1][2], "n": len(c), "full": full,
                    "prev": out[i - 1][-1][1] if i else 0.0, "next": out[i + 1][0][0] if i + 1 < len(out) else 1e9})
    return res


def snap_sentences(start: float, end: float, tr: dict | None, min_len: float, max_len: float,
                   lo: float = 0.0, hi: float = 1e9, peak: float | None = None, slack: float = 6.0) -> tuple[float, float]:
    """Клип начинается с начала законченной мысли (лучше с вопроса, не с «и/а/потом…», не с обрывка «…»)
    и кончается на конце фразы — без обрыва на полуслове."""
    sn = sentences(tr)
    if not sn:
        return start, end
    cands = [x for x in sn if start - 10 <= x["a"] <= start + 4 and x["a"] >= lo]
    if peak is not None:            # пик (то, ради чего клип) всегда внутри
        cands = [x for x in cands if x["a"] <= peak - 2]
    if cands:
        def cost(x):
            c = abs(x["a"] - start) + (0.5 * (x["a"] - start) if x["a"] > start else 0)
            if WEAK_HEAD.match(x["head"]):
                c += 3.0
            if not x["full"]:
                c += 2.5            # фразу разорвала пауза — это середина мысли
            if x["tail"].endswith(("...", "…")) or x["n"] < 2:
                c += 2.0            # обрывок
            if x["tail"].endswith("?"):
                c -= 1.5            # вопрос — готовый хук
            return c
        x = min(cands, key=cost)
        start = max(lo, x["prev"] + 0.03, x["a"] - 0.15)
    ends = [x for x in sn if (peak is None or x["b"] >= peak + 2) and min_len <= x["b"] - start <= max_len + slack and x["b"] <= hi
            and not x["tail"].endswith(("...", "…", ","))]
    if ends:
        x = min(ends, key=lambda e: abs(e["b"] - end) + (0 if e["b"] >= end else 1.0)
                + (0 if re.search(r"[.!?…]$", e["tail"]) else 3.0))      # лучше на точке
        end = min(hi, x["next"] - 0.03, x["b"] + 0.3)
    return round(start, 2), round(end, 2)


def pick_moments(total: np.ndarray, parts: dict, duration: float, s: dict, tr: dict | None,
                 quiet: list[tuple[float, float]], used: list[tuple[float, float]] | None = None,
                 span: tuple[float, float] | None = None, mode: str = "twitch") -> tuple[list[dict], bool]:
    """-> (моменты, всё_уже_нарезано)"""
    n_clips = int(s.get("clips", 8))
    max_len = float(s.get("length", 45))
    min_len = float(min(s.get("min_length", 20), max_len))
    gap = float(s.get("min_gap_seconds", 90)) if mode == "twitch" else max(15.0, min_len)
    lo, hi = 0.0, duration
    if mode == "twitch":
        lo = min(float(s.get("skip_start_seconds", 180)), duration * 0.1)
        hi = duration - min(float(s.get("skip_end_seconds", 120)), duration * 0.1)
    if span:
        lo, hi = max(lo, span[0] or 0), min(hi, span[1] or duration)
    if hi - lo < min_len:
        lo, hi = (span or (0, duration))[0] or 0.0, min(duration, (span or (0, duration))[1] or duration)
    t = (np.arange(len(total)) + 0.5) * BIN
    score = total.copy()
    score[(t < lo) | (t > hi)] = -1
    used = used or []
    all_used = False
    for a, b in used:
        score[(t >= a - 2) & (t <= b + 2)] = -1
    floor = max(0.35, float(np.percentile(total, 70)) if len(total) else 0)
    out = []
    taken: list[tuple[float, float]] = []
    casino = s.get("skip_casino", True)
    tries = 0
    while len(out) < n_clips and tries < n_clips * 6:
        tries += 1
        i = int(np.argmax(score)) if len(score) else 0
        if not len(score) or score[i] <= 0 or score[i] < floor * 0.5 and out:
            break
        peak = t[i]
        L = max_len
        pre = min(float(s.get("pre_seconds", 20)), L * 0.6)
        start = max(lo, peak - pre)
        end = min(hi, start + L)
        start = _snap_start(start, tr, quiet)
        end = _snap_end(end, tr, quiet)
        if end - start > max_len + 3:
            end = start + max_len
        if end - start < min_len:
            end = min(duration, start + min_len)
        start, end = snap_sentences(start, end, tr, min_len, max_len, lo, hi, peak)
        score[(t >= peak - gap / 2) & (t <= peak + gap / 2)] = -1
        for a, b in taken:                     # соседний клип: подрезаем, а не выбрасываем
            if a <= start < b:
                start = b + 0.2
            if a < end <= b:
                end = a - 0.2
        if end - start < min_len or any(not (end <= a or start >= b) for a, b in taken):
            continue
        txt = ""
        if tr:
            from .transcribe import text_in
            txt = text_in(tr, start, end)
            if casino and has_any(txt, CASINO):
                continue
        contrib = {k: float(v[max(0, i - 10): i + 10].max()) for k, v in parts.items()}
        why = [TAG_OF[k] for k, v in sorted(contrib.items(), key=lambda kv: -kv[1]) if v > 0.3][:3] or ["момент"]
        out.append({"start": round(start, 2), "end": round(end, 2), "peak": round(peak, 2),
                    "score": round(float(total[i]), 2), "why": ", ".join(why), "text": txt})
        taken.append((start, end))
    if not out and used:
        all_used = True
    return out, all_used


# --- «По частям» -----------------------------------------------------------------------------------
def split_parts(a: float, b: float, s: dict, quiet: list[tuple[float, float]] | None = None,
                tr: dict | None = None) -> list[tuple[float, float]]:
    dur = max(0.0, b - a)
    if dur <= 0:
        return []
    if s.get("v_part_by", "length") == "count":
        n = max(1, int(s.get("v_parts", 5)))
        L = dur / n
    else:
        L = max(10.0, float(s.get("v_part_length", 60)))
        n = max(1, int(round(dur / L)))
        L = dur / n
    cuts = [a]
    for k in range(1, n):
        target = a + k * L
        c = target
        cands = []
        if tr:
            cands += [sg["e"] + 0.15 for sg in tr.get("segments", []) if abs(sg["e"] - target) < min(6, L / 4)]
        if quiet:
            cands += [(x + y) / 2 for x, y in quiet if abs((x + y) / 2 - target) < min(6, L / 4)]
        if cands:
            c = min(cands, key=lambda v: abs(v - target))
        cuts.append(max(cuts[-1] + 3, c))
    cuts.append(b)
    return [(round(cuts[i], 2), round(cuts[i + 1], 2)) for i in range(len(cuts) - 1) if cuts[i + 1] - cuts[i] > 1]


def rate_part(a: float, b: float, sig: dict, total: np.ndarray, tr: dict | None) -> dict:
    """Оценка 1–10: хук в начале, самодостаточность, яркие моменты внутри."""
    t = sig["t"]
    m = (t >= a) & (t <= b)
    head = (t >= a) & (t <= a + 3)
    body = float(np.percentile(total[m], 90)) if m.any() else 0.0
    hook = float(total[head].mean()) if head.any() else 0.0
    laugh = float(sig["laugh"][m].max()) if m.any() else 0.0
    shout = float(sig["shout"][m].max()) if m.any() else 0.0
    whole = 0.5
    reasons = []
    if tr:
        segs = tr.get("segments", [])
        starts_clean = any(abs(sg["s"] - a) < 1.2 for sg in segs) or not any(sg["s"] < a < sg["e"] for sg in segs)
        ends_clean = not any(sg["s"] < b - 0.3 < sg["e"] - 0.3 for sg in segs)
        whole = (0.5 if starts_clean else 0) + (0.5 if ends_clean else 0)
        first = " ".join(w[2] for sg in segs for w in sg["words"] if a <= w[0] <= a + 2.5)
        if first.strip().endswith("?") or has_any(first, ["смотри", "представь", "знаешь", "внимание", "секрет",
                                                          "никто", "самый", "почему", "как "]):
            hook += 1.0
    pts = 1.0 + min(3.0, hook * 1.2) + min(3.0, body * 0.6) + whole * 2.0 + min(1.0, (laugh + shout) * 0.25)
    rating = int(max(1, min(10, round(pts))))
    if hook > 0.8:
        reasons.append("цепляет с начала")
    if whole >= 1:
        reasons.append("законченная мысль")
    if laugh > 0.5:
        reasons.append("смех")
    if shout > 1:
        reasons.append("эмоции")
    if body < 0.4:
        reasons.append("ровно, без пиков")
    grade = "top" if rating >= 7 else "ok" if rating >= 4 else "skip"
    verdict = {"top": "В Shorts", "ok": "Можно", "skip": "Проходная"}[grade]
    return {"rating": rating, "grade": grade, "verdict": verdict, "why": ", ".join(reasons) or "обычная часть"}
