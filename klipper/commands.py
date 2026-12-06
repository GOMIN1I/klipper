"""Команды: готовые «фразы» с выпадающими списками вместо ИИ-агента.

«Поставить в очередь клипы [из Bratishkin Rofls], [оценка от 75], … на [все аккаунты], по [7] в день» — человек выбирает
значения, код делает всё сам, без нейросети и без токенов. У каждой команды два шага:

  preview(cmd, params) — что произойдёт (сколько клипов, на какие дни, что изменится), ничего не трогая;
  run(cmd, params)     — то же самое по-настоящему; запись попадает в историю, откуда её можно отменить (undo).

Предпросмотр и выполнение считают одной и той же функцией (plan_slots с теми же входами), поэтому показанное
расписание совпадает с итоговым. Описание команд (SPECS) — данные: интерфейс рисует из них фразы сам, новая команда
= новая запись + две функции здесь.
"""
from __future__ import annotations

import logging
import re
import time
import uuid
from datetime import datetime, timedelta

from .store import get as store

log = logging.getLogger("klipper.commands")

WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
MONTHS = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]

SCORES = [0, 50, 60, 70, 75, 80, 85, 90]
WINDOWS = [("09:00-23:00", "с 09:00 до 23:00"), ("11:00-20:00", "днём, 11:00–20:00"),
           ("18:00-23:30", "вечером, 18:00–23:30"), ("11:00-14:00,18:00-23:30", "в обед и вечером"),
           ("account", "в окнах из настроек аккаунта")]
STARTS = [("today", "сегодня"), ("tomorrow", "завтра"), ("after2", "послезавтра")]
ORDERS = [("best", "лучшие"), ("new", "новые"), ("mix", "вперемешку по видео")]
LIMITS = [0, 6, 10, 15, 20, 30, 50, 100]
COUNTS = [5, 8, 10, 12, 15, 20, 25, 30]
LENGTHS = [("40-55", "по 40–55 секунд"), ("30-45", "по 30–45 секунд"), ("20-35", "по 20–35 секунд"),
           ("50-65", "по 50–65 секунд")]


def _score_opts(prefix: str = "оценка от ") -> list[dict]:
    return [{"v": str(s), "t": (prefix + str(s)) if s else "любая оценка"} for s in SCORES]


def _per_day_opts() -> list[dict]:
    return [{"v": str(n), "t": f"по {n} в день"} for n in (1, 2, 3, 4, 5, 6, 7, 8, 10, 12)]


def _pairs(rows) -> list[dict]:
    return [{"v": v, "t": t} for v, t in rows]


SPECS = [
    {"id": "queue", "title": "Поставить в очередь", "icon": "ti-calendar-plus",
     "hint": "Разложить готовые клипы по дням на выбранные аккаунты",
     "sentence": "Поставить в очередь клипы {source}, {min_score}, {mat}, {limit} — {account}, {per_day}, {window}. "
                 "Старт — {start}, сначала {order}.",
     "button": "Поставить в очередь",
     "fields": [
         {"key": "source", "dyn": "sources", "default": ""},
         {"key": "min_score", "options": _score_opts(), "default": "75"},
         {"key": "mat", "options": [{"v": "no", "t": "без мата"}, {"v": "", "t": "с матом тоже"}], "default": "no"},
         {"key": "limit", "options": [{"v": str(n), "t": "все найденные" if not n else f"не больше {n}"} for n in LIMITS],
          "default": "0"},
         {"key": "account", "dyn": "accounts", "default": "all"},
         {"key": "per_day", "options": _per_day_opts(), "default": "7"},
         {"key": "window", "options": _pairs(WINDOWS), "default": "09:00-23:00"},
         {"key": "start", "options": _pairs(STARTS), "default": "today"},
         {"key": "order", "options": _pairs(ORDERS), "default": "best"}]},
    {"id": "replan", "title": "Пересобрать очередь", "icon": "ti-arrows-shuffle",
     "hint": "Те же клипы, но с другим ритмом: например, не 8 в день, а 5",
     "sentence": "Пересобрать очередь {account}, {source}: {per_day}, {window}, старт — {start}.",
     "button": "Пересобрать",
     "fields": [
         {"key": "account", "dyn": "accounts", "default": "all"},
         {"key": "source", "dyn": "sources", "default": ""},
         {"key": "per_day", "options": _per_day_opts(), "default": "6"},
         {"key": "window", "options": _pairs(WINDOWS), "default": "09:00-23:00"},
         {"key": "start", "options": _pairs(STARTS), "default": "today"}]},
    {"id": "unqueue", "title": "Снять с очереди", "icon": "ti-calendar-off",
     "hint": "Отменить запланированные публикации (уже вышедшие не трогаем)",
     "sentence": "Снять с очереди все запланированные публикации {account}, {source}.",
     "button": "Снять с очереди",
     "fields": [
         {"key": "account", "dyn": "accounts", "default": "all"},
         {"key": "source", "dyn": "sources", "default": ""}]},
    {"id": "cut", "title": "Нарезать ссылку", "icon": "ti-scissors",
     "hint": "Видео или запись стрима: сколько клипов, какой длины и с какой оценкой",
     "sentence": "Нарезать {link} — {count}, {length}, {min_score}, {kind}.",
     "button": "Нарезать",
     "fields": [
         {"key": "link", "text": True, "placeholder": "вставь ссылку", "default": ""},
         {"key": "count", "options": [{"v": str(n), "t": f"{n} клипов"} for n in COUNTS], "default": "15"},
         {"key": "length", "options": _pairs(LENGTHS), "default": "40-55"},
         {"key": "min_score", "options": _score_opts(), "default": "75"},
         {"key": "kind", "options": [{"v": "stream", "t": "как стрим с вебкой"},
                                      {"v": "talk", "t": "как подкаст или обычное видео"}], "default": "stream"}]},
    {"id": "conveyor", "title": "Конвейер канала", "icon": "ti-building-factory-2",
     "hint": "Новые видео канала сами режутся и встают в очередь на выбранные аккаунты",
     "sentence": "{action} конвейер для {channel}: {count} с каждого видео, {min_score}, публикация {account}, "
                 "{per_day}, {window}.",
     "button": "Применить",
     "fields": [
         {"key": "action", "options": [{"v": "on", "t": "Включить"}, {"v": "off", "t": "Выключить"}], "default": "on"},
         {"key": "channel", "dyn": "channels", "default": ""},
         {"key": "count", "options": [{"v": str(n), "t": f"по {n} клипов"} for n in COUNTS], "default": "15"},
         {"key": "min_score", "options": _score_opts(), "default": "75"},
         {"key": "account", "dyn": "accounts", "default": "all"},
         {"key": "per_day", "options": _per_day_opts(), "default": "7"},
         {"key": "window", "options": _pairs(WINDOWS), "default": "09:00-23:00"}]},
]
SPEC = {s["id"]: s for s in SPECS}


# --- данные для выпадающих списков ---------------------------------------------------------------------------
def _accounts() -> list[dict]:
    from .publish.common import all_accounts
    return [a for a in all_accounts() if a["can_upload"]]


def _short(text: str, n: int = 40) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def _acc_label(a: dict) -> str:
    """«TikTok · @streamers_hunt»: имя аккаунта бывает ссылкой на профиль — берём из неё ник."""
    name = a.get("name") or ""
    if "://" not in name:
        name = a.get("handle") or name
    if "://" in name:
        m = re.search(r"/(@[\w.\-]+)", name) or re.search(r"/([\w.\-]+)/?$", name)
        name = m.group(1) if m else name
    elif a.get("handle") and not name.startswith("@"):
        name = "@" + name
    return f"{a['platform_name']} · {_short(name, 28)}"


def _dyn_options(kind: str, spec_id: str) -> list[dict]:
    from . import library
    if kind == "sources":
        out = [{"v": "", "t": "из всех источников"}]
        for s in library.list_sources():
            if s.get("clips"):
                out.append({"v": s["id"], "t": f"из «{_short(s['name'], 34)}»", "n": s["clips"]})
        return out
    if kind == "channels":
        return [{"v": s["id"], "t": f"«{_short(s['name'], 34)}»"} for s in library.list_sources() if s["kind"] == "channel"]
    if kind == "accounts":
        accs = _accounts()
        out = [{"v": "all", "t": "на все аккаунты"}]
        names = {a["platform"]: a["platform_name"] for a in accs}
        for p, name in names.items():
            if sum(1 for a in accs if a["platform"] == p) > 1:
                out.append({"v": "p:" + p, "t": "на все " + name})
        out += [{"v": "a:" + a["id"], "t": "на " + _acc_label(a)} for a in accs]
        return out
    return []


def catalog() -> dict:
    """Команды с готовыми списками значений + что выбрано в прошлый раз + история."""
    last = store().get("cmd_last", {}) or {}
    specs = []
    for s in SPECS:
        fields = []
        for f in s["fields"]:
            f = dict(f)
            if f.get("dyn"):
                f["options"] = _dyn_options(f["dyn"], s["id"])
                if f["dyn"] == "channels" and f["options"] and not f.get("default"):
                    f["default"] = f["options"][0]["v"]
            fields.append(f)
        specs.append({**s, "fields": fields, "last": last.get(s["id"]) or {}})
    return {"specs": specs, "history": history()}


def _clean(spec_id: str, params: dict) -> dict:
    """Значения только из допустимых: чужое или устаревшее (удалённый аккаунт) заменяем значением по умолчанию."""
    spec = SPEC[spec_id]
    p: dict = {}
    for f in spec["fields"]:
        v = params.get(f["key"], f.get("default", ""))
        v = "" if v is None else str(v)
        if f.get("text"):
            p[f["key"]] = v.strip()
            continue
        opts = f.get("options")
        if opts is None:
            opts = _dyn_options(f["dyn"], spec_id)
        allowed = {o["v"] for o in opts}
        if f.get("dyn") and v:
            p[f["key"]] = v          # удалённый источник/аккаунт не должен молча превращаться в «все»: ничего не найдётся
            continue
        if v not in allowed:
            v = f.get("default", "") if f.get("default", "") in allowed else (opts[0]["v"] if opts else "")
        p[f["key"]] = v
    return p


# --- общие помощники ---------------------------------------------------------------------------------------------
def _day_label(ts: float) -> str:
    d = datetime.fromtimestamp(ts)
    today = datetime.now().date()
    if d.date() == today:
        return "сегодня"
    if d.date() == today + timedelta(days=1):
        return "завтра"
    return f"{WEEKDAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]}"


def _when_label(ts: float) -> str:
    return f"{_day_label(ts)}, {datetime.fromtimestamp(ts).strftime('%H:%M')}"


def _start_ts(start: str) -> float:
    now = time.time()
    n = {"today": 0, "tomorrow": 1, "after2": 2}.get(start, 0)
    if not n:
        return now
    d = datetime.fromtimestamp(now).date() + timedelta(days=n)
    return datetime(d.year, d.month, d.day).timestamp()


def _pick_accounts(sel: str) -> list[dict]:
    accs = _accounts()
    if sel.startswith("a:"):
        return [a for a in accs if a["id"] == sel[2:]]
    if sel.startswith("p:"):
        return [a for a in accs if a["platform"] == sel[2:]]
    return accs


def _rhythm(p: dict, acc: dict) -> dict:
    """Ритм на эту постановку поверх настроек аккаунта: «в день», окна и пауза между постами (из окна и числа в день)."""
    from .publish.planner import parse_windows
    over: dict = {}
    if p.get("per_day"):
        over["per_day"] = int(p["per_day"])
    w = p.get("window") or "account"
    if w != "account":
        over["windows"] = w.split(",")
    if over:
        wins = parse_windows(over.get("windows") or acc["settings"].get("windows"))
        total = sum(b - a for a, b in wins)
        per_day = over.get("per_day") or int(acc["settings"].get("per_day") or 1)
        over["min_gap_min"] = int(min(180, max(20, total / max(1, per_day) * 0.6)))
    return over


def _order(items: list[dict], how: str) -> list[dict]:
    if how == "new":
        return sorted(items, key=lambda x: -(x.get("created") or 0))
    best = sorted(items, key=lambda x: (-(x.get("score100") or 0), -(x.get("created") or 0)))
    if how != "mix":
        return best
    groups: dict[str, list[dict]] = {}
    for c in best:
        groups.setdefault(c.get("folder") or "", []).append(c)
    queues = sorted(groups.values(), key=lambda g: -(g[0].get("score100") or 0))
    out: list[dict] = []
    while any(queues):
        for g in queues:
            if g:
                out.append(g.pop(0))
    return out


def _candidates(p: dict) -> list[dict]:
    from . import library
    f = {"sort": "score", "limit": 5000, "min_score": int(p.get("min_score") or 0)}
    if p.get("source"):
        f["source_id"] = p["source"]
    if p.get("mat") == "no":
        f["mat"] = "no"
    return library.clips(f)["items"]


def _sample(c: dict) -> dict:
    return {"thumb": c.get("thumb", ""), "title": (c.get("title") or (c.get("meta") or {}).get("title") or "")[:60],
            "score": c.get("score100") or 0}


def _day_bars(dues: list[float]) -> list[dict]:
    days: dict[str, list] = {}
    for t in sorted(dues):
        days.setdefault(datetime.fromtimestamp(t).strftime("%Y-%m-%d"), []).append(t)
    return [{"d": _day_label(v[0]), "n": len(v), "from": datetime.fromtimestamp(v[0]).strftime("%H:%M"),
             "to": datetime.fromtimestamp(v[-1]).strftime("%H:%M")} for v in days.values()]


def _account_warnings(accs: list[dict]) -> list[str]:
    out = []
    for a in accs:
        if a["status"] in ("login", "new"):
            out.append(f"{_acc_label(a)}: нужен вход в аккаунт — без него публикация не сработает")
        elif a["status"] == "error":
            out.append(f"{_acc_label(a)}: аккаунт с ошибкой ({(a.get('last_error') or '')[:80]})")
    return out


def _plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def _clips_word(n: int) -> str:
    return f"{n} {_plural(n, 'клип', 'клипа', 'клипов')}"


def _days_word(n: int) -> str:
    return f"{n} {_plural(n, 'день', 'дня', 'дней')}"


def _schedule_summary(per: list[dict]) -> dict:
    """Общая часть предпросмотра для постановки в очередь: цифры, строки по аккаунтам, полоски по дням."""
    total = sum(len(x["dues"]) for x in per)
    all_dues = [t for x in per for t in x["dues"]]
    rows = []
    warns = []
    for x in per:
        a = x["acc"]
        bars = _day_bars(x["dues"])
        rows.append({"name": _acc_label(a), "platform": a["platform"], "n": len(x["dues"]), "days": bars})
        per_day = int(x["over"].get("per_day") or a["settings"].get("per_day") or 1)
        if bars and max(b["n"] for b in bars) < per_day and len(x["dues"]) > per_day:
            warns.append(f"{_acc_label(a)}: в окне помещается до {max(b['n'] for b in bars)} в день — "
                         "увеличь окно или поставь меньше в день")
        if len(x["dues"]) < len(x["todo"]):
            warns.append(f"{_acc_label(a)}: {len(x['todo']) - len(x['dues'])} клипов не нашли свободных слотов")
    stats = []
    if all_dues:
        n_days = len({datetime.fromtimestamp(t).date() for t in all_dues})
        stats = [{"k": "Клипов", "v": str(total)}, {"k": "Дней", "v": str(n_days)},
                 {"k": "Первый", "v": _when_label(min(all_dues))}, {"k": "Последний", "v": _when_label(max(all_dues))}]
    return {"total": total, "rows": rows, "stats": stats, "warnings": warns}


# --- queue ---------------------------------------------------------------------------------------------------------
def _queue_plan(p: dict) -> tuple[list[dict], float]:
    from .publish import post_ops
    from .publish.planner import plan_slots
    accs = _pick_accounts(p["account"])
    items = _order(_candidates(p), p["order"])
    now = _start_ts(p["start"])
    lim = int(p.get("limit") or 0)
    per = []
    for a in accs:
        todo = [c for c in items if not post_ops._exists(c["file"], a["id"])]
        if lim:
            todo = todo[:lim]
        over = _rhythm(p, a)
        cfg = {**a["settings"], **over}
        dues = plan_slots(cfg, post_ops._taken_times(a["id"]), len(todo), now, post_ops._rnd(a["id"], now))
        per.append({"acc": a, "todo": todo, "dues": dues, "over": over})
    return per, now


def _preview_queue(p: dict) -> dict:
    if not _accounts():
        return {"ok": False, "empty": "Нет аккаунтов для публикации. Добавь их в разделе «Публикация»."}
    per, _ = _queue_plan(p)
    s = _schedule_summary(per)
    if not s["total"]:
        found = len(_candidates(p))
        why = ("Подходящих клипов нет: проверь источник и оценку." if not found
               else "Все найденные клипы уже стоят в очереди или опубликованы на этих аккаунтах.")
        return {"ok": False, "empty": why}
    first = per[0]
    return {"ok": True, **s, "headline": f"{_clips_word(s['total'])} в очереди",
            "samples": [_sample(c) for c in first["todo"][:8]],
            "warnings": s["warnings"] + _account_warnings([x["acc"] for x in per]),
            "button": f"Поставить в очередь · {s['total']}"}


def _run_queue(p: dict) -> dict:
    from .publish import post_ops
    from .publish.common import find_clip
    per, now = _queue_plan(p)
    created: list[str] = []
    for x in per:
        todo = x["todo"][:len(x["dues"])]
        if not todo:
            continue
        clips = [find_clip(c["file"]) or {"file": c["file"]} for c in todo]
        res = post_ops.schedule_clips(clips, [x["acc"]["id"]], "auto", None, now=now, cfg_over=x["over"])
        created += [pp["id"] for pp in res.get("posts", [])]
    if not created:
        return {"error": "Нечего ставить: подходящих клипов нет"}
    return {"ok": True, "created": created, "message": f"Поставил {_clips_word(len(created))} в очередь"}


# --- unqueue / replan ----------------------------------------------------------------------------------------------
def _planned_posts(p: dict) -> list[dict]:
    from .publish.common import clip_index, q
    ids = {a["id"] for a in _pick_accounts(p["account"])}
    clips = clip_index() if p.get("source") else {}
    out = []
    for r in q("SELECT * FROM posts WHERE status='planned' ORDER BY due"):
        if r["account_id"] not in ids:
            continue
        if p.get("source") and (clips.get(r["clip_file"]) or {}).get("source_id") != p["source"]:
            continue
        out.append(dict(r))
    return out


def _preview_unqueue(p: dict) -> dict:
    posts = _planned_posts(p)
    if not posts:
        return {"ok": False, "empty": "В очереди нечего снимать."}
    from .publish.common import get_account
    by: dict[str, list[float]] = {}
    for x in posts:
        by.setdefault(x["account_id"], []).append(x["due"])
    rows = []
    for aid, dues in by.items():
        a = get_account(aid)
        rows.append({"name": _acc_label(a) if a else aid, "platform": (a or {}).get("platform", ""),
                     "n": len(dues), "days": _day_bars(dues)})
    dues = [x["due"] for x in posts]
    return {"ok": True, "headline": f"Будет снято {_clips_word(len(posts))}", "rows": rows,
            "stats": [{"k": "Публикаций", "v": str(len(posts))}, {"k": "Ближайшая", "v": _when_label(min(dues))},
                      {"k": "Последняя", "v": _when_label(max(dues))}],
            "warnings": [], "samples": [], "danger": True, "button": f"Снять с очереди · {len(posts)}"}


def _cancel_posts(posts: list[dict], why: str) -> list[dict]:
    from .publish.common import post_changed, set_post
    done = []
    for x in posts:
        set_post(x["id"], status="cancelled", error=why)
        post_changed(x["id"], x["clip_file"])
        done.append({"id": x["id"], "due": x["due"]})
    return done


def _run_unqueue(p: dict) -> dict:
    posts = _planned_posts(p)
    if not posts:
        return {"error": "В очереди нечего снимать"}
    done = _cancel_posts(posts, "Снято командой")
    return {"ok": True, "cancelled": done, "message": f"Снял с очереди {_clips_word(len(done))}"}


def _replan_plan(p: dict) -> tuple[list[dict], list[dict], float]:
    from .publish import post_ops
    from .publish.planner import plan_slots
    posts = _planned_posts(p)
    now = _start_ts(p["start"])
    per = []
    for a in _pick_accounts(p["account"]):
        mine = [x for x in posts if x["account_id"] == a["id"]]
        if not mine:
            continue
        old = {x["due"] for x in mine}
        taken = [t for t in post_ops._taken_times(a["id"]) if t not in old]
        over = _rhythm(p, a)
        dues = plan_slots({**a["settings"], **over}, taken, len(mine), now, post_ops._rnd(a["id"], now))
        per.append({"acc": a, "todo": mine, "dues": dues, "over": over})
    return per, posts, now


def _preview_replan(p: dict) -> dict:
    per, posts, _ = _replan_plan(p)
    if not posts:
        return {"ok": False, "empty": "В очереди нет запланированных публикаций."}
    s = _schedule_summary(per)
    return {"ok": True, **s, "headline": f"Переложу {_clips_word(len(posts))} заново", "samples": [],
            "warnings": s["warnings"], "button": f"Пересобрать · {len(posts)}"}


def _run_replan(p: dict) -> dict:
    from .publish import post_ops
    from .publish.common import find_clip
    per, posts, now = _replan_plan(p)
    if not posts:
        return {"error": "В очереди нет запланированных публикаций"}
    if any(len(x["dues"]) < len(x["todo"]) for x in per):
        return {"error": "Не хватает свободных слотов для всех клипов. Расширь окно или поставь больше в день"}
    cancelled = _cancel_posts(posts, "Пересобрано командой")
    created: list[str] = []
    for x in per:
        clips = [find_clip(c["clip_file"]) or {"file": c["clip_file"]} for c in x["todo"]]
        res = post_ops.schedule_clips(clips, [x["acc"]["id"]], "auto", None, now=now, cfg_over=x["over"])
        created += [pp["id"] for pp in res.get("posts", [])]
    return {"ok": True, "created": created, "cancelled": cancelled,
            "message": f"Пересобрал очередь: {_clips_word(len(created))}"}


# --- cut ---------------------------------------------------------------------------------------------------------
def _cut_job(p: dict) -> tuple[str, str, dict] | str:
    from .engine import sources
    link = p["link"]
    if not link:
        return "Вставь ссылку на видео или запись стрима"
    k = sources.classify(link)
    if k["kind"] == "unknown":
        return "Не понимаю, что это за ссылка"
    if k["kind"] in ("channel", "playlist") or re.search(r"youtube\.com/(?:@[\w.\-]+|channel/[\w\-]+|c/[\w\-]+)/?(?:\?.*)?$", link):
        return "Это ссылка на канал или плейлист. Для канала включи «Конвейер», а здесь нужна ссылка на одно видео"
    if k["kind"] == "file" and not k.get("exists"):
        return "Файл не найден"
    lo, hi = (int(x) for x in p["length"].split("-"))
    n, sc = int(p["count"]), int(p["min_score"])
    if k["kind"] == "stream":
        return link, "twitch", {"clips": n, "min_length": lo, "length": hi, "min_viral": sc}
    o = {"v_clips": n, "v_min_length": lo, "v_length": hi, "min_viral": sc}
    if p["kind"] == "stream":
        o["v_split"] = False                 # вебка сверху, игра снизу — общий футаж закрыл бы вебку
    return link, "video", o


def _preview_cut(p: dict) -> dict:
    job = _cut_job(p)
    if isinstance(job, str):
        return {"ok": False, "empty": job}
    link, mode, o = job
    n = o.get("v_clips") or o.get("clips")
    lo = o.get("v_min_length") or o.get("min_length")
    hi = o.get("v_length") or o.get("length")
    return {"ok": True, "headline": f"До {_clips_word(n)} по {lo}–{hi} с",
            "stats": [{"k": "Режим", "v": "Запись стрима" if mode == "twitch" else "Видео"},
                      {"k": "Клипов", "v": f"до {n}"}, {"k": "Длина", "v": f"{lo}–{hi} с"},
                      {"k": "Оценка", "v": f"от {o['min_viral']}" if o["min_viral"] else "любая"}],
            "rows": [], "samples": [], "warnings": ["Нарезка идёт в общей очереди: прогресс виден на экране «Нарезка». "
                                                    "Клипы сами встанут в очередь на аккаунтах с включённой «Авто»."],
            "button": "Нарезать"}


def _run_cut(p: dict) -> dict:
    from . import jobs
    job = _cut_job(p)
    if isinstance(job, str):
        return {"error": job}
    link, mode, o = job
    r = jobs.runner().start(link, mode, True, None, extra={"overrides": o})
    if r.get("error"):
        return r
    return {"ok": True, "message": "Нарезка поставлена в очередь" if r.get("queued") else "Нарезка началась"}


# --- conveyor ------------------------------------------------------------------------------------------------------
def _conveyor_plan(p: dict) -> dict:
    from . import library
    src = library._get(p["channel"]) if p.get("channel") else None
    return {"src": src, "accs": _pick_accounts(p["account"]), "on": p["action"] == "on"}


def _preview_conveyor(p: dict) -> dict:
    pl = _conveyor_plan(p)
    src, accs = pl["src"], pl["accs"]
    if not src:
        return {"ok": False, "empty": "Нет каналов. Добавь канал в разделе «Источники»."}
    if not accs:
        return {"ok": False, "empty": "Нет аккаунтов для публикации. Добавь их в разделе «Публикация»."}
    st = src["settings"]
    rows = []
    if pl["on"]:
        rows.append({"name": f"Канал «{src['name']}»", "platform": "", "n": 0, "note":
                     f"автопилот {'уже включён' if st.get('autopilot') else 'включится'}: новые видео режутся сразу, "
                     f"до {int(p['count'])} клипов, оценка {'от ' + p['min_score'] if int(p['min_score']) else 'любая'}"})
        for a in accs:
            s = a["settings"]
            rows.append({"name": _acc_label(a), "platform": a["platform"], "n": 0, "note":
                         f"«Авто» {'уже включена' if s.get('auto') else 'включится'}; {p['per_day']} в день; "
                         f"источник «{src['name']}» {'уже в списке' if src['id'] in (s.get('source_ids') or []) else 'добавится'}"})
        title = f"Конвейер для «{src['name']}» заработает"
    else:
        rows.append({"name": f"Канал «{src['name']}»", "platform": "", "n": 0, "note": "автопилот выключится"})
        for a in accs:
            if src["id"] in (a["settings"].get("source_ids") or []):
                rows.append({"name": _acc_label(a), "platform": a["platform"], "n": 0,
                             "note": "источник уберётся из публикации"})
        title = f"Конвейер для «{src['name']}» остановится"
    return {"ok": True, "headline": title, "rows": rows, "stats": [], "samples": [],
            "warnings": _account_warnings(accs) if pl["on"] else [],
            "button": "Включить конвейер" if pl["on"] else "Выключить конвейер"}


def _run_conveyor(p: dict) -> dict:
    from . import library, publish
    pl = _conveyor_plan(p)
    src, accs = pl["src"], pl["accs"]
    if not src:
        return {"error": "Выбери канал"}
    if pl["on"]:
        library.update_source(src["id"], {"settings": {"autopilot": True, "clips_per_run": int(p["count"]),
                                                        "min_viral": int(p["min_score"]), "last_check": 0}})
        for a in accs:
            ids = list(dict.fromkeys([*(a["settings"].get("source_ids") or []), src["id"]]))
            patch = {"auto": True, "source_ids": ids, "min_score": int(p["min_score"])}
            patch.update({k: v for k, v in _rhythm(p, a).items()})
            r = publish.account_update(a["id"], {"settings": patch})
            if r.get("error"):
                return r
        return {"ok": True, "message": f"Конвейер для «{src['name']}» включён"}
    library.update_source(src["id"], {"settings": {"autopilot": False}})
    for a in accs:
        ids = [i for i in (a["settings"].get("source_ids") or []) if i != src["id"]]
        if len(ids) != len(a["settings"].get("source_ids") or []):
            # пустой список источников значит «публиковать всё» — поэтому «Авто» выключаем, а не оставляем пустым
            publish.account_update(a["id"], {"settings": {"source_ids": ids, **({} if ids else {"auto": False})}})
    return {"ok": True, "message": f"Конвейер для «{src['name']}» выключен"}


# --- вход для интерфейса ------------------------------------------------------------------------------------------
_PREVIEW = {"queue": _preview_queue, "replan": _preview_replan, "unqueue": _preview_unqueue, "cut": _preview_cut,
            "conveyor": _preview_conveyor}
_RUN = {"queue": _run_queue, "replan": _run_replan, "unqueue": _run_unqueue, "cut": _run_cut, "conveyor": _run_conveyor}


def preview(cmd: str, params: dict | None = None) -> dict:
    if cmd not in SPEC:
        return {"error": "Неизвестная команда"}
    try:
        return _PREVIEW[cmd](_clean(cmd, params or {}))
    except Exception as e:  # noqa: BLE001
        log.exception("preview %s", cmd)
        return {"ok": False, "empty": f"Не получилось посчитать: {e}"}


def run(cmd: str, params: dict | None = None) -> dict:
    if cmd not in SPEC:
        return {"error": "Неизвестная команда"}
    try:
        p = _clean(cmd, params or {})
        res = _RUN[cmd](p)
    except Exception as e:  # noqa: BLE001
        log.exception("run %s", cmd)
        return {"error": f"Не получилось выполнить: {e}"}
    if res.get("error"):
        return res
    last = store().get("cmd_last", {}) or {}
    last[cmd] = {k: v for k, v in p.items()}
    store().put("cmd_last", last)
    rec = {"id": uuid.uuid4().hex[:10], "ts": time.time(), "cmd": cmd, "title": SPEC[cmd]["title"],
           "text": res.get("message", ""), "created": res.get("created", []), "cancelled": res.get("cancelled", []),
           "undone": False, "params": p}
    hist = [rec, *(store().get("cmd_history", []) or [])][:30]
    store().put("cmd_history", hist)
    return {"ok": True, "message": res.get("message", ""), "run_id": rec["id"], "history": history()}


def history() -> list[dict]:
    out = []
    for r in store().get("cmd_history", []) or []:
        undoable = bool(r.get("created") or r.get("cancelled")) and not r.get("undone")
        out.append({"id": r["id"], "ts": r["ts"], "cmd": r["cmd"], "title": r["title"], "text": r.get("text", ""),
                    "undone": bool(r.get("undone")), "undoable": undoable,
                    "when": f"{_day_label(r['ts'])}, {datetime.fromtimestamp(r['ts']).strftime('%H:%M')}"})
    return out


def undo(run_id: str) -> dict:
    """Откат: отменяем созданные командой публикации, возвращаем снятые (если их слот ещё не прошёл)."""
    from .publish import post_ops
    from .publish.common import get_post, post_changed, set_post
    hist = store().get("cmd_history", []) or []
    rec = next((r for r in hist if r["id"] == run_id), None)
    if not rec:
        return {"error": "Эта запись уже не найдена"}
    if rec.get("undone"):
        return {"error": "Это уже отменено"}
    cancelled_now = restored = 0
    for pid in rec.get("created") or []:
        p = get_post(pid)
        if p and p["status"] == "planned":
            set_post(pid, status="cancelled", error="Отменено откатом команды")
            post_changed(pid, p["clip_file"])
            cancelled_now += 1
    now = time.time()
    for i, old in enumerate(rec.get("cancelled") or []):
        p = get_post(old["id"])
        if not p or p["status"] != "cancelled" or post_ops._exists(p["clip_file"], p["account_id"]):
            continue
        set_post(old["id"], status="planned", error="", tries=0, due=max(float(old["due"]), now + 120 + i))
        post_changed(old["id"], p["clip_file"])
        restored += 1
    rec["undone"] = True
    store().put("cmd_history", hist)
    parts = []
    if cancelled_now:
        parts.append(f"отменил {_clips_word(cancelled_now)}")
    if restored:
        parts.append(f"вернул {_clips_word(restored)} в очередь")
    return {"ok": True, "message": ("Готово: " + ", ".join(parts)) if parts else "Откатывать было нечего",
            "history": history()}
