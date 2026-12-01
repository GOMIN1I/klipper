"""GORI Studio (http://127.0.0.1:4545): клип → строка базы «Контент» с файлом, превью и описанием.
Формат подсмотрен у веб-клиента GORI: POST /api/pages {db_id, title, icon, cover, props, content},
content — блоки BlockNote, свойство «Файлы» — список {url, name}, загрузка — POST /api/upload (сырое тело + x-filename).
Id свойств ищем по названию в живой схеме (GET /api/db/content), а не зашиваем."""
from __future__ import annotations

import json
import logging
import random
import string
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .. import events
from ..store import get as store

log = logging.getLogger("klipper.gori")
TIMEOUT = 8
_schema_cache: dict = {}


def base() -> str:
    return (store().settings().get("gori_url") or "http://127.0.0.1:4545").rstrip("/")


def _req(method: str, path: str, body=None, raw: bytes | None = None, headers=None, timeout=TIMEOUT):
    h = {"x-client": "klipper"}
    data = None
    if raw is not None:
        data = raw
        h["content-type"] = "application/octet-stream"
    elif body is not None:
        data = json.dumps(body, ensure_ascii=False).encode()
        h["content-type"] = "application/json"
    h.update(headers or {})
    req = urllib.request.Request(base() + path, data=data, method=method, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        txt = r.read()
    return json.loads(txt) if txt else {}


def online() -> bool:
    try:
        d = _req("GET", "/api/health", timeout=2)
        return bool(d.get("ok"))
    except Exception:  # noqa: BLE001
        return False


def schema(db: str = "content") -> dict:
    c = _schema_cache.get(db)
    if c and time.time() - c[0] < 300:
        return c[1]
    d = _req("GET", f"/api/db/{db}")
    _schema_cache[db] = (time.time(), d)
    return d


def prop_ids(db: str = "content") -> dict[str, dict]:
    """название (в нижнем регистре) → свойство схемы"""
    return {p["name"].strip().lower(): p for p in schema(db).get("schema", [])}


def _pick(props: dict, *names: str) -> dict | None:
    for n in names:
        if n.lower() in props:
            return props[n.lower()]
    return None


def _option(prop: dict | None, want: str) -> str | None:
    if not prop:
        return None
    opts = [o["name"] for o in prop.get("options", [])]
    if want in opts:
        return want
    w = want.lower()
    for o in opts:
        if o.lower().startswith(w[:12]) or w.startswith(o.lower()[:12]):
            return o
    return want if prop["type"] in ("select", "multi_select") else None   # GORI создаст вариант сам


def channels() -> dict:
    try:
        d = schema("channels")
    except Exception:  # noqa: BLE001
        return {"brands": [], "channels": []}
    rows = [{"id": r["id"], "title": r.get("title") or "", "brand": (r.get("props") or {}).get("brand") or "",
             "platform": (r.get("props") or {}).get("platform") or ""}
            for r in d.get("rows", []) if not r.get("trashed_at")]
    try:
        brand = _pick(prop_ids(), "Бренд")
        brands = [o["name"] for o in (brand or {}).get("options", [])]
    except Exception:  # noqa: BLE001
        brands = sorted({r["brand"] for r in rows if r["brand"]})
    return {"brands": brands, "channels": rows}


def status() -> dict:
    return {"online": online(), "queued": len(store().gori_pending()), "url": base()}


def upload(path: Path) -> dict:
    name = urllib.parse.quote(path.name)
    return _req("POST", "/api/upload", raw=path.read_bytes(), headers={"x-filename": name}, timeout=120)


def _rid() -> str:
    return "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(15))


def _txt(t: str, bold=False):
    return {"type": "text", "text": t, "styles": {"bold": True} if bold else {}}


def _block(kind: str, text: str = "", props=None, bold=False):
    return {"id": _rid(), "type": kind, "props": props or {}, "content": [_txt(text, bold)] if text else [],
            "children": []}


def _hms(s: float) -> str:
    s = int(s)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def page_content(c: dict, video_url: str | None) -> list[dict]:
    m = c.get("meta") or {}
    b = []
    if video_url:
        b.append(_block("video", props={"url": video_url, "name": Path(c["file"]).name, "caption": "",
                                        "showPreview": True}))
    b.append(_block("heading", "Для публикации", {"level": 2}))
    if m.get("title"):
        b.append(_block("paragraph", "Заголовок: " + m["title"]))
    if m.get("description"):
        b.append(_block("paragraph", m["description"]))
    if m.get("hashtags"):
        b.append(_block("paragraph", " ".join(m["hashtags"])))
    b.append(_block("heading", "Момент", {"level": 2}))
    src = c.get("src_title") or ""
    b.append(_block("bulletListItem", f"Источник: {src}"))
    b.append(_block("bulletListItem", f"Таймкод в исходнике: {_hms(c['start'])}–{_hms(c['end'])}"))
    if c.get("link"):
        b.append(_block("bulletListItem", f"Ссылка на момент: {c['link']}"))
    b.append(_block("bulletListItem", f"Скор: {c.get('score', 0)} · причины: {c.get('why', '')}"))
    if c.get("rating"):
        b.append(_block("bulletListItem", f"Оценка части: {c['rating']}/10 ({c.get('verdict', '')})"))
    if c.get("text"):
        b.append(_block("heading", "Транскрипт", {"level": 2}))
        b.append(_block("paragraph", c["text"]))
    return b


def build_row(c: dict, uploaded: dict | None, thumb: dict | None) -> dict:
    s = store().settings()
    P = prop_ids()
    m = c.get("meta") or {}
    props: dict = {}

    def put(names, value):
        p = _pick(P, *names) if isinstance(names, tuple) else _pick(P, names)
        if p is not None and value not in (None, "", []):
            props[p["id"]] = value

    put("Стадия", _option(_pick(P, "Стадия"), "Готово к публикации"))
    put("Бренд", _option(_pick(P, "Бренд"), s.get("gori_brand") or "GORI"))
    put("Платформы", [x for x in (_option(_pick(P, "Платформы"), p) for p in s.get("gori_platforms") or []) if x])
    put("Формат", _option(_pick(P, "Формат"), "Short"))
    if s.get("gori_channels"):
        put(("Каналы", "Канал"), list(s["gori_channels"]))
    put(("Хук",), m.get("hook"))
    put(("CTA",), m.get("cta"))
    lang = (m.get("lang") or s.get("language") or "ru").upper()
    put(("Язык",), _option(_pick(P, "Язык"), "RU" if lang.startswith("RU") else "EN" if lang.startswith("EN") else lang))
    put(("Файл",), c["file"])
    put(("Права",), _option(_pick(P, "Права"), c.get("rights_gori") or _rights(c)))
    put(("Рубрика / серия", "Рубрика", "Серия"), c.get("series"))
    if c.get("link") or c.get("src_url"):
        put(("Ссылка",), c.get("link") or c.get("src_url"))
    files = []
    if uploaded:
        files.append({"url": uploaded.get("url"), "name": uploaded.get("name") or Path(c["file"]).name,
                      **{k: v for k, v in uploaded.items() if k not in ("url", "name")}})
    put(("Файлы",), files)
    title = (m.get("title") or c.get("top_text") or Path(c["file"]).stem)[:120]
    row = {"db_id": "content", "title": title, "icon": "🎬", "props": props,
           "content": page_content(c, uploaded.get("url") if uploaded else None)}
    if thumb and thumb.get("url"):
        row["cover"] = thumb["url"]
    return row


def _rights(c: dict) -> str:
    if c.get("mode") == "film":
        return "Не проверено — не публиковать"
    if c.get("mode") == "twitch":
        return "Свой геймплей"
    return "Оригинал (своё)" if c.get("own_source") else "Не проверено — не публиковать"


def send(c: dict) -> dict:
    """Синхронно отправляет один клип. -> {"id", "url"}"""
    f = Path(c["file"])
    if not f.exists():
        raise FileNotFoundError(str(f))
    up = upload(f)
    th = None
    if c.get("thumb") and Path(c["thumb"]).exists():
        try:
            th = upload(Path(c["thumb"]))
        except Exception:  # noqa: BLE001
            th = None
    row = build_row(c, up, th)
    res = _req("POST", "/api/pages", row, timeout=30)
    pid = res.get("id")
    if not pid:
        raise RuntimeError("GORI не вернул id строки")
    return {"id": pid, "url": f"{base()}/#/p/{pid}", "state": "sent"}


def _set_state(c: dict, st: dict):
    store().update_clip(c["file"], gori=st)
    events.emit("gori", file=c["file"], gori=st)


def enqueue(c: dict):
    """Клип готов: сразу пробуем отправить, иначе — в очередь (уйдёт, когда GORI откроется)."""
    store().gori_push({"file": c["file"]})
    _set_state(c, {"state": "queued"})
    from ..jobs import gori_flush_soon
    gori_flush_soon()


def send_clip_file(file: str) -> dict:
    hit = store().find_clip(file)
    if not hit:
        return {"error": "Клип не найден в истории"}
    _, c = hit
    if not online():
        enqueue(c)
        return {"gori": {"state": "queued"}}
    try:
        st = send(c)
    except Exception as e:  # noqa: BLE001
        log.exception("gori send")
        st = {"state": "error", "error": str(e)[:200]}
    _set_state(c, st)
    return {"gori": st}


def flush() -> int:
    pend = store().gori_pending()
    if not pend or not online():
        return 0
    sent = 0
    for q in pend:
        hit = store().find_clip(q["clip"]["file"])
        if not hit:
            store().gori_done(q["id"])
            continue
        _, c = hit
        if (c.get("gori") or {}).get("id"):
            store().gori_done(q["id"])
            continue
        try:
            st = send(c)
            store().gori_done(q["id"])
            sent += 1
        except Exception as e:  # noqa: BLE001
            log.warning("gori send failed: %s", e)
            store().gori_fail(q["id"], str(e)[:300])
            st = {"state": "error" if q["tries"] >= 4 else "queued", "error": str(e)[:200]}
            if q["tries"] >= 4:
                store().gori_done(q["id"])
        _set_state(c, st)
    return sent
