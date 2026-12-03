"""Мем-звуки для нарезок со стримерами: библиотека и автоподстановка «к месту».

Встроенный набор лежит в klipper/sfx (едет вместе с приложением), свои звуки пользователя —
в <DATA>/sfx/files. Состояние (что выключено, что ставить автоматически, свои слова-триггеры) —
<DATA>/sfx/state.json.

Автоподстановка консервативная. Два повода:
1) речь — сказали «деньги», «проиграл», «выйди», «зашёл»… (без отрицания перед словом, лучше — на паузе);
2) сам звук игры и реакции (events): резкий удар в игре без речи поверх → бонк/удар; внезапный выкрик
   после спокойного места → акцент; повисшая пауза после вопроса → акцент. Пороги берутся относительно
   всего видео (только самые яркие 0.5 % мест), а когда стример читает или спокойно рассуждает
   (сплошная речь без экшена), звуки по событиям не ставятся вовсе.
Не больше N звуков на клип (из них по событиям — не больше 2), не чаще раза в 7 секунд, без
повторов одной группы, не в первую и последнюю секунду. Смех — только вручную.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import threading
import uuid
from pathlib import Path

from . import paths

log = logging.getLogger("klipper.sfx")

BUILTIN = Path(__file__).resolve().parent / "sfx"
AUDIO_EXT = {".mp3", ".m4a", ".wav", ".ogg", ".flac", ".aac"}
_lock = threading.RLock()

# группа -> (регулярка по слову/паре слов, когда ставить, приоритет)
#   at="after": сразу после слова (реакция), at="on": в момент слова (удар/взрыв)
RULES: list[tuple[str, str, str, int]] = [
    ("money", r"^(деньг|денег|бабк|бабл|бабос|донат|рубл|миллион|лям|тысяч|косар|бакс|доллар|зарпл|заработ|кэш|money|cash)", "after", 2),
    ("fail", r"^(проиграл|проебал|просрал|слил|слился|сливаю|обосрал|облажал|провал|фейл|fail|затупил|лох|нуб|позор|кринж)", "after", 3),
    ("pain", r"^(больно|ауч|сдох|умер|помер|убили|убил меня|капут|мне конец|я труп)$", "after", 3),
    ("hit", r"^(удар|ударил|бьет|бей|врезал|вмазал|въебал|втащил|ебнул|уебал|бонк|bonk|хедшот|ваншот|клешн|кулак)", "on", 2),
    ("slap", r"^(пощечин|леща|ляща|шлеп|шлёп|подзатыльн|влепил)", "on", 3),
    ("shock", r"^(офигеть|охренеть|ахренеть|охуеть|ахуеть|охуе|ахуе|нифига|ничего себе|жесть|шок|wtf|чего+|серьезно)$", "after", 3),
    ("out", r"^(выйди|выйдите|уйди|уходи|вали|свали|выметайся|пошел вон|пошла вон|выход|get out)", "after", 3),
    ("join", r"^(зашел|зашла|зашли|залетел|залетела|подключил|присоединил)$", "after", 2),
    ("leave", r"^(вышел|вышла|ливнул|ливнула|ливаю|ливнуть|отключил|ушел|ушла|лив)$", "after", 2),
    ("flirt", r"^(красотк|красавиц|детка|малышк|сексуальн|горяч|милашк|секси|sexy)", "after", 2),
    ("zombie", r"^(зомби|зомбак|zombie)", "after", 2),
    ("boom", r"^(взрыв|взорв|бомб(а|ы|у|ой|ануло|анул|ит)?$|бабах|ба+х$|бу+м$|ядерк|ракет(а|у|ой|ы)?$|c4$|с4$)", "on", 2),
]
_RULES = [(g, re.compile(rx), at, pr) for g, rx, at, pr in RULES]
NEGATION = {"не", "ни", "нет", "без"}
LATE_GROUPS = {"fail", "pain", "shock", "out", "flirt", "join", "leave"}     # смешно только как реакция в конце фразы


# --------------------------------------------------------------------------------------------
# библиотека
# --------------------------------------------------------------------------------------------
def _root() -> Path:
    return Path(paths.DATA) / "sfx"


def _state_path() -> Path:
    return _root() / "state.json"


def _state() -> dict:
    try:
        return json.loads(_state_path().read_text("utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _save_state(st: dict) -> None:
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(p)


def _builtin() -> list[dict]:
    try:
        data = json.loads((BUILTIN / "sounds.json").read_text("utf-8"))
    except Exception:  # noqa: BLE001
        log.exception("sounds.json")
        return []
    out = []
    for s in data.get("sounds", []):
        f = BUILTIN / s["file"]
        if f.exists():
            out.append({**s, "file": str(f), "builtin": True})
    return out


def items() -> list[dict]:
    """Все звуки: встроенные + свои. on — участвует ли вообще, auto — ставить ли автоматически."""
    with _lock:
        st = _state()
        off = set(st.get("off", []))
        auto = st.get("auto", {})
        out = []
        for s in _builtin() + [dict(u, builtin=False) for u in st.get("user", []) if Path(u.get("file", "")).exists()]:
            s = dict(s)
            s["on"] = s["id"] not in off
            s["auto"] = bool(auto.get(s["id"], s.get("auto", False)))
            s["len"] = round(min(float(s.get("dur", 1.0)), float(s.get("trim") or 99)), 2)
            out.append(s)
        return out


def get(sid: str) -> dict | None:
    return next((s for s in items() if s["id"] == sid), None)


def set_flags(sid: str, on: bool | None = None, auto: bool | None = None, words: str | None = None) -> dict:
    with _lock:
        st = _state()
        if on is not None:
            off = set(st.get("off", []))
            (off.discard if on else off.add)(sid)
            st["off"] = sorted(off)
        if auto is not None:
            st.setdefault("auto", {})[sid] = bool(auto)
        if words is not None:
            for u in st.get("user", []):
                if u["id"] == sid:
                    u["words"] = words.strip()
        _save_state(st)
    return {"ok": True}


def _mean_db(path: Path) -> float | None:
    try:
        r = subprocess.run([paths.FFMPEG, "-hide_banner", "-nostdin", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                           capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
        m = re.search(r"mean_volume: (-?[\d.]+) dB", r.stderr)
        return float(m.group(1)) if m else None
    except Exception:  # noqa: BLE001
        return None


def _duration(path: Path) -> float:
    try:
        r = subprocess.run([paths.FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                           capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
        return float(r.stdout.strip())
    except Exception:  # noqa: BLE001
        return 1.0


def add_file(path: str, name: str | None = None, words: str = "") -> dict:
    """Свой звук: копия в библиотеку, громкость выравнивается автоматически.
    words — свои слова-триггеры через запятую: со словами звук сам ставится в клипы, без слов — только вручную."""
    src = Path(path)
    if not src.exists() or src.suffix.lower() not in AUDIO_EXT:
        return {"error": "Нужен аудиофайл: mp3, m4a, wav, ogg, flac"}
    sid = "u_" + uuid.uuid4().hex[:8]
    dst = _root() / "files" / f"{sid}{src.suffix.lower()}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    mean = _mean_db(dst)
    dur = _duration(dst)
    rec = {"id": sid, "file": str(dst), "name": (name or src.stem)[:60], "group": sid, "dur": round(dur, 2),
           "trim": 4.0 if dur > 4.5 else None, "gain_db": round(max(-10.0, min(12.0, -16.0 - mean)), 1) if mean is not None else 0,
           "auto": bool(words.strip()), "words": words.strip()}
    with _lock:
        st = _state()
        st.setdefault("user", []).append(rec)
        _save_state(st)
    return {"ok": True, "sound": rec}


def add_folder(folder: str) -> dict:
    n = 0
    for f in sorted(Path(folder).iterdir()):
        if f.suffix.lower() in AUDIO_EXT and not f.name.startswith("."):
            if add_file(str(f)).get("ok"):
                n += 1
    return {"ok": True, "added": n}


def remove(sid: str) -> dict:
    """Свой звук удаляется (в корзину не нужно: копия), встроенный — выключается."""
    with _lock:
        st = _state()
        user = st.get("user", [])
        u = next((x for x in user if x["id"] == sid), None)
        if u:
            st["user"] = [x for x in user if x["id"] != sid]
            try:
                Path(u["file"]).unlink(missing_ok=True)
            except OSError:
                pass
        else:
            off = set(st.get("off", []))
            off.add(sid)
            st["off"] = sorted(off)
        _save_state(st)
    return {"ok": True}


# --------------------------------------------------------------------------------------------
# автоподстановка
# --------------------------------------------------------------------------------------------
def _norm(w: str) -> str:
    return re.sub(r"[^\w]+", "", str(w).lower().replace("ё", "е"))


def candidates(words: list[list], dur: float, peaks: list[float] | None = None) -> list[dict]:
    """Поводы для звука. words — [[t0, t1, текст], …] во времени таймлайна."""
    lib = [s for s in items() if s["on"] and s["auto"]]
    by_group: dict[str, list[dict]] = {}
    for s in lib:
        by_group.setdefault(s.get("group", s["id"]), []).append(s)
    user_rules = []
    for s in lib:
        if not s.get("builtin") and s.get("words"):
            ws = [_norm(x) for x in s["words"].split(",") if _norm(x)]
            if ws:
                user_rules.append((s["group"], re.compile("^(" + "|".join(map(re.escape, ws)) + ")"), "after", 3))
    rules = [r for r in _RULES if r[0] in by_group] + user_rules
    peaks = peaks or []
    out = []
    n = len(words)
    for i, w in enumerate(words):
        t0, t1, txt = float(w[0]), float(w[1]), _norm(w[2])
        if not txt:
            continue
        prev = _norm(words[i - 1][2]) if i else ""
        pair = f"{txt} {_norm(words[i + 1][2])}" if i + 1 < n else txt
        gap_after = (float(words[i + 1][0]) - t1) if i + 1 < n else 1.0
        for g, rx, at, pr in rules:
            if not (rx.search(txt) or rx.search(pair)):
                continue
            if prev in NEGATION:
                break
            if g in LATE_GROUPS and gap_after < 0.25:
                continue           # реакция смешная, когда звук не перебивает фразу
            t = t0 if at == "on" else t1 + 0.04
            score = pr + (1.0 if gap_after >= 0.4 else 0.0) + (1.0 if any(abs(p - t) < 0.45 for p in peaks) else 0.0)
            out.append({"t": t, "group": g, "score": score, "word": w[2]})
            break
    return [c for c in out if 0.8 <= c["t"] <= dur - 1.0]


EVENT_GROUP = {"hit": "hit", "boom": "boom", "burst": "accent", "awkward": "accent"}
EVENT_WHY = {"hit": "удар в игре", "boom": "взрыв в игре", "burst": "резкая реакция", "awkward": "повисла пауза"}
EVENT_SCORE = {"hit": 2.6, "boom": 4.5,      # настоящий взрыв в игре точнее слова «взорвали»
               "burst": 2.4, "awkward": 2.2}


def _arr(sig: dict, k: str):
    import numpy as np
    return np.asarray(sig.get(k, []), dtype=float)


def events(sig: dict | None, a: float, b: float, words: list[list] | None) -> list[dict]:
    """Поводы для звука из самого звука (время источника). -> [{"t", "kind"}].
    Без перебора: только самые яркие места всего видео и не во время чтения/спокойного рассказа."""
    import numpy as np
    if not sig or not len(sig.get("t", [])) or b - a < 3:
        return []
    t = _arr(sig, "t")
    sel = (t >= a + 0.8) & (t <= b - 1.0)
    if not sel.any():
        return []
    words = [w for w in (words or []) if a <= float(w[0]) <= b]
    loud, imp, gun, shout = (_arr(sig, k) for k in ("loud", "impact", "gun", "shout"))
    n = len(t)
    if any(len(x) != n for x in (loud, imp, gun, shout)):
        return []
    # --- контекст: стример читает/рассуждает — звуки по событиям не нужны
    talk = sum(max(0.0, min(b, float(w[1])) - max(a, float(w[0]))) for w in words) / max(1.0, b - a)
    wps = len(words) / max(1.0, b - a)
    action = float(((gun[sel] > 0.5) | (imp[sel] > 0.5)).mean())
    if (talk > 0.62 and wps > 2.3 and action < 0.2) or (wps > 3.0 and action < 0.3):
        return []

    def near_word(x: float, pad: float = 0.25) -> bool:
        return any(float(w[0]) - pad <= x <= float(w[1]) + pad for w in words)

    env = _arr(sig, "env")

    def onset(x: float) -> float:
        """Точное время удара по огибающей (шаг 50 мс): максимум роста рядом с ячейкой."""
        if not len(env):
            return x
        i0, i1 = max(1, int((x - 0.35) / 0.05)), min(len(env) - 1, int((x + 0.35) / 0.05))
        if i1 <= i0:
            return x
        d = np.diff(env[i0 - 1:i1 + 1])
        return (i0 + int(np.argmax(d))) * 0.05

    out: list[dict] = []
    # удар в игре: самый резкий всплеск по всему видео, без речи поверх
    th = max(4.0, float(np.percentile(imp, 99.5)))
    for i in np.flatnonzero(sel & (imp >= th)):
        x = onset(float(t[i]))
        if not near_word(x):
            tail = loud[i + 1:i + 4]          # громко и дальше ~1.5 с — взрыв, коротко — удар
            kind = "boom" if len(tail) and float(tail.mean()) >= 1.0 else "hit"
            out.append({"t": x, "kind": kind, "power": float(imp[i])})
    # внезапный выкрик: громкость и крик выше 99.5 % видео и резкий рост после спокойных 2 секунд
    thl = max(1.4, float(np.percentile(loud, 99.5)))
    for i in np.flatnonzero(sel & (loud >= thl) & (shout > 0.2)):
        before = loud[max(0, i - 5):max(0, i - 1)]
        if len(before) and loud[i] - float(before.mean()) >= 1.0:
            out.append({"t": onset(float(t[i])) - 0.05, "kind": "burst", "power": float(loud[i])})
    # повисшая пауза: вопрос/«…», потом ≥1.6 с тишины без экшена
    for k, w in enumerate(words):
        txt = str(w[2]).rstrip()
        if not txt.endswith(("?", "…", "...")):
            continue
        e = float(w[1])
        nxt = float(words[k + 1][0]) if k + 1 < len(words) else b
        if nxt - e >= 1.6 and e + 1.0 <= b - 1.0:
            m = (t >= e) & (t <= nxt)
            if m.any() and float(loud[m].mean()) < 0.4 and not ((gun[m] > 0.5) | (imp[m] > 0.5)).any():
                out.append({"t": e + 0.35, "kind": "awkward", "power": 1.0})
    # по одному на ~3 с, самые сильные
    out.sort(key=lambda ev: -ev["power"])
    keep: list[dict] = []
    for ev in out:
        if all(abs(ev["t"] - x["t"]) > 3.0 for x in keep):
            keep.append(ev)
    return sorted(keep, key=lambda ev: ev["t"])


def plan(words: list[list], dur: float, cfg: dict | None = None, seed: int = 1, peaks: list[float] | None = None,
         evs: list[dict] | None = None) -> list[dict]:
    """Готовые fx-блоки типа «sfx» для EDIT. evs — события из events() во времени таймлайна."""
    cfg = cfg or {}
    mx = int(cfg.get("max", 4))
    gap = float(cfg.get("min_gap", 7.0))
    vol = float(cfg.get("volume", 0.7))
    if mx <= 0:
        return []
    lib = [s for s in items() if s["on"] and s["auto"]]
    by_group: dict[str, list[dict]] = {}
    for s in lib:
        by_group.setdefault(s.get("group", s["id"]), []).append(s)
    cands = candidates(words, dur, peaks)
    max_ev = int(cfg.get("max_events", 2))
    for ev in (evs or []) if cfg.get("events", True) else []:
        g = EVENT_GROUP.get(ev.get("kind", ""))
        if g and 0.8 <= ev["t"] <= dur - 1.0:
            cands.append({"t": float(ev["t"]), "group": g, "score": EVENT_SCORE[ev["kind"]],
                          "word": EVENT_WHY[ev["kind"]], "event": True})
    cands.sort(key=lambda c: (-c["score"], c["t"]))
    chosen: list[dict] = []
    n_ev = 0
    used_groups: set[str] = set()
    for c in cands:
        if len(chosen) >= mx:
            break
        if c["group"] in used_groups or any(abs(c["t"] - x["t"]) < gap for x in chosen):
            continue
        if c.get("event") and n_ev >= max_ev:
            continue
        pool = by_group.get(c["group"]) or []
        if not pool:
            continue
        snd = pool[(seed + int(c["t"] * 10)) % len(pool)]
        if c["t"] + min(snd["len"], 1.0) > dur:
            continue
        chosen.append({**c, "sound": snd})
        used_groups.add(c["group"])
        n_ev += 1 if c.get("event") else 0
    fx = []
    for c in sorted(chosen, key=lambda x: x["t"]):
        s = c["sound"]
        fx.append({"type": "sfx", "t0": round(c["t"], 3), "t1": round(min(dur, c["t"] + s["len"]), 3),
                   "amount": round(vol, 2), "sound": s["id"], "name": s["name"], "why": str(c["word"])[:30]})
    return fx


def audio_for(fx: dict) -> tuple[str, float, float] | None:
    """(файл, длительность, линейная громкость) для рендера."""
    s = get(fx.get("sound", ""))
    if not s:
        return None
    ln = max(0.1, float(fx["t1"]) - float(fx["t0"]))
    ln = min(ln, s["len"])
    gain = 10 ** (float(s.get("gain_db", 0)) / 20)
    return s["file"], ln, max(0.0, min(2.0, float(fx.get("amount", 0.7)))) * gain
