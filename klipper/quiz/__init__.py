"""Квизы: короткие видео-тесты, которые Клиппер собирает сам — без исходного видео.

Три раздела (у каждого свой канал для публикации):
  english — «Английский»: «Как переводится …?», уровень A1–C1, 3 варианта, таймер, верный загорается зелёным;
  check   — «Проверка»: лестница из 5–12 вопросов по теме (география, история, языки, наука, кино, эрудиция);
  test    — «Тест на …»: «кто ты / тест на человечность» — варианты без правильного ответа и расшифровка в конце.

Вопросы пишет пользователь (форма «1 вопрос и варианты, 2 вопрос…»), вставляет списком или берёт из встроенных банков
(«Заполнить автоматически» — без повторов). Готовое видео попадает в «Клипы» как обычный клип с источником раздела,
а если к разделу привязаны аккаунты — в план публикации."""
from __future__ import annotations

import datetime as dt
import json
import logging
import random
import re
import threading
import time
import uuid
from pathlib import Path

from .. import events, paths

log = logging.getLogger("klipper.quiz")
BANKS = Path(__file__).resolve().parent / "banks"

SECTIONS = {
    "english": {"name": "Английский", "format": "english", "icon": "ti-language",
                "desc": "«Переведёшь эти слова, если твой уровень B1?» — слово, 3 варианта, таймер, верный ответ загорается."},
    "check": {"name": "Проверка", "format": "ladder", "icon": "ti-stairs",
              "desc": "Лестница из 10 вопросов от лёгких к сложным: география, история, языки, наука, кино, эрудиция."},
    "test": {"name": "Тест на …", "format": "persona", "icon": "ti-user-question",
             "desc": "«Кто ты в компании», «тест на человечность»: варианты без правильного ответа и расшифровка в конце."},
}
LEVELS = ["A1", "A2", "B1", "B2", "C1"]
DEFAULTS = {
    "english": {"level": "A2", "direction": "ru_en", "timer": 4.0, "count": 5, "bg": "auto", "music": True},
    "check": {"topic": "География", "timer": 3.0, "count": 8, "brand": "Проверь себя", "music": True, "with_options": False},
    "test": {"timer": 4.0, "brand": "Тесты", "music": True},
}
# Реклама в середине квиза: файл (картинка, гифка, видео), сколько секунд, подпись. Своя для каждого раздела.
AD_DEFAULTS = {"ad_on": False, "ad_file": "", "ad_seconds": 4.0, "ad_size": 86, "ad_y": 46, "ad_label": "", "ad_volume": 60}
TARGET = (30.0, 45.0)        # длина ролика: реклама в середине не наступает слишком рано
_EMOJI = re.compile("[\U00010000-\U0010FFFF☀-➿️‍]")


def _clean(s) -> str:
    return re.sub(r"\s+", " ", _EMOJI.sub("", str(s or ""))).strip()


# --- настройки разделов (в общих настройках Клиппера, ключ quiz) --------------------------------------------
def settings() -> dict:
    from ..store import get as store
    raw = store().settings().get("quiz") or {}
    out = {}
    for sec, d in DEFAULTS.items():
        cur = dict(raw.get(sec) or {})
        out[sec] = {**d, **AD_DEFAULTS, "accounts": [], "autopost": False, **cur}
    return out


def save_settings(section: str, patch: dict) -> dict:
    from ..store import get as store
    if section not in SECTIONS:
        return {"error": "Нет такого раздела"}
    raw = dict(store().settings().get("quiz") or {})
    cur = dict(raw.get(section) or {})
    allowed = set(DEFAULTS[section]) | set(AD_DEFAULTS) | {"accounts", "autopost", "music_id"}
    cur.update({k: v for k, v in (patch or {}).items() if k in allowed})
    raw[section] = cur
    store().save_settings({"quiz": raw})
    return {"settings": settings()}


# --- банки -----------------------------------------------------------------------------------------------
def _bank(name: str) -> dict:
    return json.loads((BANKS / f"{name}.json").read_text(encoding="utf-8"))


def _used_file() -> Path:
    p = paths.DATA / "quiz"
    p.mkdir(parents=True, exist_ok=True)
    return p / "used.json"


def _used() -> dict:
    try:
        return json.loads(_used_file().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _mark_used(key: str, items: list[str]) -> None:
    u = _used()
    lst = u.get(key) or []
    lst = (lst + [i for i in items if i not in lst])[-2000:]
    u[key] = lst
    _used_file().write_text(json.dumps(u, ensure_ascii=False), encoding="utf-8")


def topics() -> dict:
    ch = _bank("check")
    pe = _bank("persona")
    en = _bank("english")
    return {"check": [{"name": k, "count": len(v)} for k, v in ch.items() if not k.startswith("_")],
            "test": [{"name": t["name"], "count": len(t["questions"])} for t in pe["tests"]],
            "english": [{"name": k, "count": len(v)} for k, v in en.items() if not k.startswith("_")]}


def _pick_fresh(pool: list, key: str, ident, n: int, rnd: random.Random) -> list:
    used = set(_used().get(key) or [])
    fresh = [x for x in pool if ident(x) not in used]
    if len(fresh) < n:                    # банк кончился — начинаем круг заново
        _mark_reset(key)
        fresh = list(pool)
    return rnd.sample(fresh, min(n, len(fresh)))


def _mark_check(key: str, ids: list) -> None:
    for lvl in (1, 2, 3):
        _mark_used(f"{key}:{lvl}", [q for l, q in ids if l == lvl])


def _mark_reset(key: str) -> None:
    u = _used()
    u[key] = []
    _used_file().write_text(json.dumps(u, ensure_ascii=False), encoding="utf-8")


def autofill(section: str, opts: dict | None = None, mark: bool = False) -> dict:
    """Заполняет вопросы из встроенного банка без повторов. Возвращает spec-дополнение: questions (+results/test_name)."""
    opts = dict(opts or {})
    rnd = random.Random(opts.get("seed") or time.time_ns())
    if section == "english":
        en = _bank("english")
        level = str(opts.get("level") or "A2").upper()
        words = en.get(level) or en["A2"]
        n = max(1, min(7, int(opts.get("count") or 5)))
        key = f"en:{level}"
        chosen = _pick_fresh(words, key, lambda w: w[1], n, rnd)
        direction = opts.get("direction") or "ru_en"
        qs = []
        for ru, eng, pos in chosen:
            same = [w for w in words if w[2] == pos and w[1] != eng] or [w for w in words if w[1] != eng]
            wrong = rnd.sample(same, 2)
            if direction == "ru_en":
                opts3 = [eng] + [w[1] for w in wrong]
                word = ru
            else:
                opts3 = [ru] + [w[0] for w in wrong]
                word = eng
            rnd.shuffle(opts3)
            right = eng if direction == "ru_en" else ru
            qs.append({"word": word, "options": opts3, "answer": opts3.index(right)})
        if mark:
            _mark_used(key, [w[1] for w in chosen])
        return {"questions": qs, "level": level, "direction": direction, "_ids": [w[1] for w in chosen], "_key": key}
    if section == "check":
        ch = _bank("check")
        topic = opts.get("topic") or "География"
        if topic == "Микс":
            pool = [(*q, t) for t, qs in ch.items() if not t.startswith("_") for q in qs]
        else:
            pool = [(*q, topic) for q in ch.get(topic) or []]
        if not pool:
            return {"error": "Нет вопросов по этой теме"}
        n = max(3, min(12, int(opts.get("count") or 8)))
        key = f"check:{topic}"
        # по сложности: ~30% лёгких, ~40% средних, остальное сложные — лестница идёт вверх
        want = {1: round(n * 0.3), 2: round(n * 0.4)}
        want[3] = n - want[1] - want[2]
        chosen = []
        for lvl in (1, 2, 3):
            sub = [q for q in pool if q[4] == lvl]
            chosen += _pick_fresh(sub, f"{key}:{lvl}", lambda q: q[0], want[lvl], rnd)
        if len(chosen) < n:
            rest = [q for q in pool if q not in chosen]
            chosen += rnd.sample(rest, min(n - len(chosen), len(rest)))
        chosen.sort(key=lambda q: q[4])
        qs = []
        for q in chosen:
            item = {"q": q[0], "a": q[1]}
            if opts.get("with_options"):
                o = [q[1], q[2], q[3]]
                rnd.shuffle(o)
                item.update(options=o, answer=o.index(q[1]))
            qs.append(item)
        ids = [[q[4], q[0]] for q in chosen]
        if mark:
            _mark_check(key, ids)
        return {"questions": qs, "topic": topic, "_ids": ids, "_key": key}
    if section == "test":
        tests = _bank("persona")["tests"]
        name = opts.get("test_name")
        t = next((x for x in tests if x["name"] == name), None) or rnd.choice(tests)
        return {"test_name": t["name"], "questions": [{"q": q[0], "options": list(q[1:])} for q in t["questions"]],
                "results": list(t["results"])}
    return {"error": "Нет такого раздела"}


# --- быстрый ввод списком --------------------------------------------------------------------------------
def parse_text(section: str, text: str) -> dict:
    """Строки → вопросы. Верный вариант — со звёздочкой (*travel) или первый, если звёздочек нет.
    english: «путешествовать | stay, sleep, *travel»  или просто «путешествовать — travel» (неверные подберутся сами);
    check:   «Столица Австралии? | *Канберра | Сидней | Мельбурн»  или  «Столица Австралии? — Канберра»;
    test:    «Вопрос | вариант | вариант | вариант», а строки «А: …», «Б: …» — расшифровка."""
    qs, results = [], []
    for raw in (text or "").splitlines():
        line = raw.strip().lstrip("-•0123456789.) ").strip()
        if not line:
            continue
        if section == "test" and re.match(r"^[АБВГABCD]\s*[:—-]\s*", line):
            results.append(_clean(re.sub(r"^[АБВГABCD]\s*[:—-]\s*", "", line)))
            continue
        if "|" in line:
            head, *rest = [x.strip() for x in line.split("|")]
            parts = []
            for r in rest:
                parts += [x.strip() for x in (r.split(",") if section == "english" and len(rest) == 1 else [r]) if x.strip()]
        elif re.search(r"\s[—–-]\s", line):
            head, ans = re.split(r"\s[—–-]\s", line, maxsplit=1)
            parts = ["*" + ans.strip()]
        else:
            continue
        ans_i = next((i for i, p in enumerate(parts) if p.startswith("*")), 0)
        parts = [_clean(p.lstrip("*")) for p in parts]
        head = _clean(head)
        if section == "english":
            qs.append({"word": head, "options": parts, "answer": ans_i})
        elif section == "check":
            qs.append({"q": head, "a": parts[ans_i], **({"options": parts, "answer": ans_i} if len(parts) > 1 else {})})
        else:
            qs.append({"q": head, "options": parts})
    if section == "english":   # «слово — перевод» без вариантов: добираем неверные из банка
        en = _bank("english")
        allw = [(*w, k) for k, v in en.items() if not k.startswith("_") for w in v]
        rnd = random.Random(len(qs))
        for q in qs:
            if len(q["options"]) == 1:
                right = q["options"][0]
                is_en = bool(re.search(r"[A-Za-z]", right))
                col = 1 if is_en else 0
                me = next((w for w in allw if w[col].lower() == right.lower() or w[1 - col].lower() == q["word"].lower()), None)
                same = [w for w in allw if me and w[2] == me[2] and w[3] == me[3] and w[col] != right]
                if len(same) < 2 and me:
                    same = [w for w in allw if w[2] == me[2] and w[col] != right]
                pool = [w[col] for w in (same if len(same) >= 2 else allw) if w[col] != right]
                o = [right] + rnd.sample(pool, 2)
                rnd.shuffle(o)
                q["options"], q["answer"] = o, o.index(right)
    return {"questions": qs, "results": results}


# --- названия и хэштеги ---------------------------------------------------------------------------------
def _plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(n) % 100
    if 11 <= n <= 19:
        return many
    return one if n % 10 == 1 else few if 2 <= n % 10 <= 4 else many


def make_meta(section: str, spec: dict) -> dict:
    n = len(spec.get("questions") or [])
    title = _clean(spec.get("title"))
    if section == "english":
        lvl = spec.get("level") or "A2"
        title = title or f"Переведёшь {n} {_plural(n, 'слово', 'слова', 'слов')}, если твой уровень {lvl}?"
        tags = ["#английский", "#english", "#английскийязык", "#учиманглийский", f"#уровень{lvl}", "#тест", "#shorts"]
        desc = "Пиши в комментарии, сколько угадал. Подпишись — каждый день новые слова."
    elif section == "check":
        topic = spec.get("topic") or ""
        title = title or (f"Тест по теме «{topic}»: дойдёшь до {n} вопроса?" if topic and topic != "Микс"
                          else f"Дойдёшь до {n} вопроса? Проверка на эрудицию")
        tag = "#" + re.sub(r"[^\wа-яё]", "", (topic or "эрудиция").lower())
        tags = ["#тест", "#викторина", "#квиз", tag, "#проверьсебя", "#эрудиция", "#shorts"]
        desc = f"Сколько у тебя из {n}? Пиши в комменты."
    else:
        name = _clean(spec.get("test_name")) or "Кто ты?"
        title = title or (name if name.lower().startswith("тест") else f"Тест: {name}")
        tags = ["#тест", "#ктоты", "#тестналичность", "#психология", "#интересно", "#shorts"]
        desc = "Какой результат у тебя? Пиши в комментарии."
    return {"title": title[:95], "hashtags": tags, "description": desc}


# --- источник («канал») раздела в библиотеке -------------------------------------------------------------
def source_id(section: str) -> str:
    from .. import library
    library._init()
    s = library._create("quiz", SECTIONS[section]["name"], "quiz", "", f"quiz:{section}")
    return s["id"]


# --- очередь рендера -------------------------------------------------------------------------------------
_jobs: dict[str, dict] = {}
_q: list[str] = []
_cv = threading.Condition()
_worker: threading.Thread | None = None


def _pub(job: dict) -> dict:
    out = {k: v for k, v in job.items() if k != "spec"}
    if job.get("thumb"):
        from .. import server
        out["thumb_url"] = server.media_url(job["thumb"])
    return out


def _emit(job: dict) -> None:
    events.emit("quiz", job=_pub(job))


def jobs() -> list[dict]:
    return [_pub(j) for j in sorted(_jobs.values(), key=lambda j: -j["created"])][:30]


def start(section: str, spec: dict, sync: bool = False) -> dict:
    """Ставит видео в очередь. spec — поля раздела + questions. Пустые questions — заполнить из банка."""
    global _worker
    if section not in SECTIONS:
        return {"error": "Нет такого раздела"}
    base = settings()[section]
    spec = {**base, **(spec or {}), "format": SECTIONS[section]["format"]}
    if not spec.get("questions"):
        fill = autofill(section, spec, mark=True)    # сразу помечаем: следующее видео в пачке возьмёт другие вопросы
        if fill.get("error"):
            return fill
        spec.update({k: v for k, v in fill.items() if k not in ("_ids", "_key")})
    spec["questions"] = _norm_questions(section, spec.get("questions") or [])
    if section == "test":
        spec["results"] = [_clean(r) for r in spec.get("results") or [] if _clean(r)]
    from .render import build
    try:
        tpl = build(spec)
    except ValueError as e:
        return {"error": str(e)}
    jid = uuid.uuid4().hex[:8]
    meta = make_meta(section, spec)
    job = {"id": jid, "section": section, "title": meta["title"], "state": "queued", "progress": 0.0, "text": "В очереди",
           "created": time.time(), "duration": round(tpl.duration, 1), "spec": spec, "file": "", "thumb": "", "error": ""}
    _jobs[jid] = job
    if sync:                       # MCP и тесты: собрать прямо сейчас, без очереди окна
        try:
            _run(job)
        except Exception as e:  # noqa: BLE001
            log.exception("quiz render")
            job.update(state="error", error=str(e)[:300])
        return {"job": _pub(job)}
    with _cv:
        _q.append(jid)
        _cv.notify()
    if not _worker or not _worker.is_alive():
        _worker = threading.Thread(target=_loop, daemon=True, name="quiz-render")
        _worker.start()
    _emit(job)
    return {"job": _pub(job)}


def _norm_questions(section: str, qs: list) -> list:
    out = []
    for q in qs:
        q = dict(q or {})
        opts = [_clean(o) for o in q.get("options") or []]
        try:
            ans = int(q.get("answer") or 0)
        except (TypeError, ValueError):
            ans = 0
        if section == "english":
            # пустые варианты в конце формы — убираем, но индекс верного сохраняем
            keep = [(i, o) for i, o in enumerate(opts) if o]
            if not _clean(q.get("word")) or len(keep) < 2:
                continue
            ans = next((k for k, (i, _) in enumerate(keep) if i == ans), 0)
            out.append({"word": _clean(q.get("word")), "q": _clean(q.get("q")), "options": [o for _, o in keep], "answer": ans})
        elif section == "check":
            keep = [(i, o) for i, o in enumerate(opts) if o]
            item = {"q": _clean(q.get("q")), "a": _clean(q.get("a"))}
            if len(keep) >= 2:
                ans = next((k for k, (i, _) in enumerate(keep) if i == ans), 0)
                item.update(options=[o for _, o in keep], answer=ans, a=keep[ans][1])
            if item["q"] and item["a"]:
                out.append(item)
        else:
            o = [x for x in opts if x]
            if _clean(q.get("q")) and len(o) >= 2:
                out.append({"q": _clean(q.get("q")), "options": o[:4]})
    return out


def _loop() -> None:
    while True:
        with _cv:
            while not _q:
                _cv.wait(timeout=300)
                if not _q:
                    return
            jid = _q.pop(0)
        job = _jobs.get(jid)
        if not job:
            continue
        try:
            _run(job)
        except Exception as e:  # noqa: BLE001
            log.exception("quiz render")
            job.update(state="error", error=str(e)[:300], text="Не получилось собрать видео")
            _emit(job)


def _run(job: dict) -> None:
    from ..store import get as store
    from .render import render
    sec, spec = job["section"], job["spec"]
    job.update(state="rendering", text="Рисую кадры")
    _emit(job)
    last = [0.0]

    def prog(f, text):
        job.update(progress=round(f, 3), text=text)
        if time.time() - last[0] > 0.5 or f >= 1:
            last[0] = time.time()
            _emit(job)

    day = dt.datetime.now().strftime("%Y-%m-%d")
    folder = paths.MOVIES / "Квизы" / f"{SECTIONS[sec]['name'].replace('…', '').strip()} {day}"
    safe = re.sub(r"[^\w\s-]", "", job["title"])[:50].strip() or "quiz"
    out = folder / f"{dt.datetime.now().strftime('%H%M%S')} {safe}.mp4"
    res = render(spec, out, prog)
    meta = make_meta(sec, spec)
    sid = source_id(sec)
    thumb_dir = paths.CACHE / "thumbs"
    thumb_dir.mkdir(exist_ok=True)
    th = Path(res["thumb"])
    if th.exists():
        dst = thumb_dir / (uuid.uuid4().hex[:16] + ".jpg")
        th.replace(dst)
        th = dst
    qtext = " · ".join((q.get("word") or q.get("q") or "") for q in spec["questions"])
    clip = {"file": res["file"], "thumb": str(th), "title": meta["title"], "meta": meta, "length": int(round(res["duration"])),
            "start": 0, "end": res["duration"], "t": 0, "score": 80, "why": "квиз", "text": qtext[:600], "mode": "quiz",
            "category": sec, "source_id": sid, "src": "", "src_title": SECTIONS[sec]["name"], "src_url": "", "site": "quiz",
            "editable": False, "created": time.time(), "viral": {"score": 80}, "mat": False, "posts": [], "tags": [],
            "words": [], "look": {}, "quiz": {k: v for k, v in spec.items() if not k.startswith("_")}}
    st = store()
    if not st.cut(str(folder)):
        st.add_cut("quiz", str(folder), f"Квизы · {SECTIONS[sec]['name']} · {day}", f"quiz:{sec}", f"quiz:{sec}")
    cut = st.cut(str(folder))
    st.set_clips(str(folder), (cut or {}).get("clips", []) + [clip])
    if spec.get("_key") and spec.get("_ids"):       # вопросы из банка больше не повторятся, пока банк не кончится
        if sec == "check":
            _mark_check(spec["_key"], spec["_ids"])
        else:
            _mark_used(spec["_key"], spec["_ids"])
    planned = 0
    accs = [a for a in spec.get("accounts") or [] if a]
    if accs and spec.get("autopost"):
        try:
            from .. import publish
            r = publish.schedule_clips([clip], accs, "auto", None)
            planned = int((r or {}).get("planned") or 0)
        except Exception:  # noqa: BLE001
            log.exception("quiz autopost")
    job.update(state="done", progress=1.0, file=res["file"], thumb=str(th), planned=planned,
               text="Готово" + (f", в плане публикации: {planned}" if planned else ""))
    _emit(job)


def batch(section: str, spec: dict, count: int) -> dict:
    """Пачка видео из банка: каждое со своими вопросами (без повторов) и своим фоном."""
    count = max(1, min(30, int(count or 1)))
    out, errs = [], []
    for _ in range(count):
        r = start(section, {k: v for k, v in (spec or {}).items() if k not in ("questions", "results", "test_name", "title")}
                  if section != "test" else {k: v for k, v in (spec or {}).items() if k in ("timer", "brand", "music", "accounts", "autopost")})
        (errs if r.get("error") else out).append(r.get("error") or r["job"])
    return {"jobs": out, "errors": errs}
