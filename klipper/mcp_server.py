"""MCP-сервер Клиппера для Claude Code (stdio).

Тот же движок, настройки и история, что у окна программы: клипы, нарезанные через Claude,
видны в «Предыдущих нарезках» приложения, и наоборот.

Запуск: python -m klipper.mcp_server   (в .app: Contents/MacOS/klipper-mcp, в Windows: Клиппер-MCP.bat)
"""
from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path
import json

from mcp.server.mcpserver import Context, Image, MCPServer
from mcp.types import TextContent

from . import PLATFORM, paths, settings as st

log = logging.getLogger("klipper.mcp")

server = MCPServer(
    name="klipper",
    title="Клиппер",
    version=paths.VERSION,
    instructions=(
        "Клиппер нарезает стримы (Twitch/Kick), видео (YouTube, VK, Rutube, TikTok, файлы) и фильмы/сериалы "
        "в вертикальные клипы 9:16 с субтитрами. cut_video делает клипы (это долго: минуты), analyze_video только "
        "находит моменты без рендера. Клипы сохраняются на диск; пути есть в ответах. Пользователь говорит по-русски."),
)

_cut_lock = threading.Lock()
MODES = {"auto", "stream", "video", "film", "parts"}


def _store():
    from .store import get
    return get()


class _McpCtx:
    """Мост: прогресс движка → уведомления MCP (из рабочего потока в цикл asyncio)."""

    def __init__(self, job: dict, loop: asyncio.AbstractEventLoop, ctx: Context | None):
        from .jobs import Ctx
        self.inner = Ctx(job, emit=False, quiet=True)
        self.loop, self.ctx = loop, ctx
        self.last = ""
        inner = self.inner
        outer = self

        def progress(text: str, frac: float | None = None):
            inner.check()
            if outer.ctx is None:
                return
            key = f"{text}|{int((frac or 0) * 100)}"
            if key == outer.last:
                return
            outer.last = key
            pct = round((frac or 0) * 100, 1)
            asyncio.run_coroutine_threadsafe(outer.ctx.report_progress(pct, 100, text), outer.loop)

        inner.progress = progress


def _hms(t: float) -> str:
    t = int(t or 0)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}"


def _clip_brief(c: dict) -> dict:
    m = c.get("meta") or {}
    out = {"file": c.get("file"), "source_time": f"{_hms(c.get('start'))}–{_hms(c.get('end'))}",
           "length_s": c.get("length"), "score": c.get("score"), "why": c.get("why"),
           "top_text": c.get("top_text"), "title": m.get("title"), "hashtags": m.get("hashtags"),
           "exports": c.get("exports") or {}}
    if c.get("rating") is not None:
        out.update(rating=c["rating"], verdict=c.get("verdict"))
    if c.get("gori"):
        out["gori"] = c["gori"]
    if c.get("link"):
        out["link"] = c["link"]
    return out


def _resolve_mode(source: str, mode: str) -> tuple[str, dict]:
    from .engine import sources
    mode = (mode or "auto").lower()
    if mode not in MODES:
        raise ValueError(f"mode должен быть одним из: {', '.join(sorted(MODES))}")
    kind = sources.classify(source)
    if mode == "auto":
        if kind["kind"] == "folder":
            mode = "film"
        elif kind["kind"] == "stream":
            mode = "stream"
        else:
            mode = "video"
    if mode == "stream":
        return "twitch", {}
    if mode == "film":
        return "video", {"film": True}
    if mode == "parts":
        return "video", {"film": False, "v_cut": "parts"}
    return "video", {"film": False, "v_cut": "best"}


# --- нарезка ------------------------------------------------------------------------------------
@server.tool(description=(
    "Нарезать видео в вертикальные клипы 9:16 с субтитрами. source — ссылка (YouTube, VK, Rutube, TikTok, "
    "запись Twitch/Kick) или путь к файлу/папке сериала. mode: auto | stream | video | film | parts "
    "(parts — всё видео по частям с оценкой 1–10). start/end — только отрезок, в секундах. "
    "montage — пресет монтажа: streamer (вебка+игра, минимум эффектов), epic (фильмы и сериалы: эдит с хуком и дропом), react, podcast, music_cut, static, off или auto. "
    "Долгая операция: от минуты до десятков минут. Возвращает список готовых клипов с путями."))
async def cut_video(source: str, ctx: Context, mode: str = "auto", clips: int | None = None,
                    min_seconds: int | None = None, max_seconds: int | None = None,
                    start: float | None = None, end: float | None = None, preset: str | None = None,
                    square: bool = False, wide: bool = False, send_to_gori: bool | None = None,
                    montage: str | None = None) -> dict:
    from .engine import pipeline, sources
    from .jobs import Cancelled, UserError
    tab, over = _resolve_mode(source, mode)
    kind = sources.classify(source)
    if kind["kind"] == "unknown":
        return {"error": "Не понимаю источник: нужна ссылка на видео/запись стрима или путь к файлу"}
    if kind["kind"] in ("file", "folder") and not Path(source).expanduser().exists():
        return {"error": f"Не найдено: {source}"}
    if preset:
        from . import presets
        look = presets.find(preset)
        if look is None:
            names = [p["name"] for p in _store().presets()]
            return {"error": f"Пресет «{preset}» не найден. Есть: {', '.join(names)}"}
        over.update(look)
    pre = "" if tab == "twitch" else "v_"
    if clips:
        over[pre + "clips"] = int(clips)
        if tab == "video":
            over["v_parts"] = int(clips)
    if min_seconds:
        over[pre + "min_length"] = int(min_seconds)
    if max_seconds:
        over[pre + "length"] = int(max_seconds)
        if tab == "video":
            over["v_part_length"] = int(max_seconds)
    if square:
        over["export_square"] = True
    if wide:
        over["export_wide"] = True
    if send_to_gori is not None:
        over["gori_on"] = bool(send_to_gori)
    span = [start, end] if (start is not None or end is not None) else None
    job = {"id": "mcp", "source": source, "mode": tab, "span": span, "replace": False, "label": sources.label(source),
           "key": sources.source_key(source), "kind": kind, "overrides": over, "auto": False}
    if montage and montage != "auto":
        from .engine import montage as mt
        if montage == "off":
            over["montage_force"] = "off"
        else:
            hit = next((p for p in mt.presets().values()
                        if montage in (p["id"], p["name"]) or p["name"].lower() == montage.lower()), None)
            if hit is None:
                return {"error": "Пресет монтажа «%s» не найден. Есть: %s" % (
                    montage, ", ".join(f"{p['id']} ({p['name']})" for p in mt.presets().values()))}
            job["montage_preset"] = hit["id"]
    if not _cut_lock.acquire(blocking=False):
        return {"error": "Уже идёт другая нарезка через Claude. Дождись её окончания."}
    bridge = _McpCtx(job, asyncio.get_running_loop(), ctx)
    try:
        res = await asyncio.to_thread(pipeline.run, job, bridge.inner)
    except UserError as e:
        return {"error": str(e)}
    except Cancelled:
        return {"error": "Остановлено"}
    finally:
        _cut_lock.release()
    clips_out = [_clip_brief(c) for c in bridge.inner.clips]
    msg = (f"Готово: {len(clips_out)} клипов" if clips_out else
           "Новых моментов не нашлось: все уже нарезаны" if res.get("all_used") else "Ярких моментов не нашлось")
    return {"message": msg, "folder": res.get("folder"), "clips": clips_out}


@server.tool(description=(
    "Найти лучшие моменты в видео без рендера: таймкоды, оценка, причины (смех, крик, чат…) и текст. "
    "Быстрее, чем cut_video; повторный анализ того же видео берётся из кэша."))
async def analyze_video(source: str, ctx: Context, clips: int = 8, mode: str = "auto",
                        max_seconds: int | None = None) -> dict:
    from .engine import analysis, curate, scoring, sources
    tab, _ = _resolve_mode(source, mode)
    s = st.tab_view(_store().settings(), "twitch" if tab == "twitch" else "video")
    pre = "" if tab == "twitch" else "v_"
    s.update(clips=clips, length=max_seconds or s.get(pre + "length", 45),
             min_length=min(s.get(pre + "min_length", 20), max_seconds or 999))
    job = {"id": "mcp-an", "mode": tab, "source": source}
    bridge = _McpCtx(job, asyncio.get_running_loop(), ctx)

    def work():
        meta = analysis.resolve(source, s, bridge.inner)
        an = analysis.analyze(meta, s, bridge.inner)
        hints = analysis.hints(meta)
        total, parts = scoring.interest(an["sig"], an["chat"], an["tr"], s, tab, hints)
        ms, _, info = curate.pick(total, parts, meta["duration"], s, an, hints, mode=tab)
        return meta, an, ms, info

    from .jobs import UserError
    try:
        meta, an, ms, info = await asyncio.to_thread(work)
    except UserError as e:
        return {"error": str(e)}
    return {"title": meta["title"], "duration": _hms(meta["duration"]),
            "language": (an["tr"] or {}).get("lang"), "chat_messages": len(an["chat"]),
            "moments": [{"start": _hms(m["start"]), "end": _hms(m["end"]), "start_s": m["start"], "end_s": m["end"],
                         "score": m["score"], "viral": m.get("viral_pre"), "why": m["why"], "text": m["text"][:400]}
                        for m in ms], "note": info.get("note", "")}


@server.tool(description="Расшифровка речи видео (Whisper, с кэшем). start/end — отрезок в секундах.")
async def transcript(source: str, ctx: Context, start: float | None = None, end: float | None = None) -> dict:
    from .engine import analysis
    s = st.tab_view(_store().settings(), "video")
    bridge = _McpCtx({"id": "mcp-tr", "mode": "video", "source": source}, asyncio.get_running_loop(), ctx)

    def work():
        meta = analysis.resolve(source, s, bridge.inner)
        an = analysis.analyze(meta, s, bridge.inner)
        return meta, an["tr"] or {"segments": []}

    from .jobs import UserError
    try:
        meta, tr = await asyncio.to_thread(work)
    except UserError as e:
        return {"error": str(e)}
    a, b = start or 0, end or 10 ** 9
    lines = [f"[{_hms(sg['s'])}] {sg['text']}" for sg in tr["segments"] if sg["e"] >= a and sg["s"] <= b]
    text = "\n".join(lines)
    return {"title": meta["title"], "language": tr.get("lang"), "text": text[:60000],
            "truncated": len(text) > 60000}


# --- история и клипы ----------------------------------------------------------------------------
@server.tool(description="Предыдущие нарезки (новые сверху): папка, название, сколько клипов.")
def list_cuts(limit: int = 10, mode: str | None = None) -> list[dict]:
    m = {"stream": "twitch", "video": "video", "film": "video"}.get(mode or "", None)
    out = []
    for c in _store().cuts(m, limit):
        alive = [x for x in c["clips"] if Path(x.get("file", "")).exists()]
        out.append({"folder": c["folder"], "title": c["title"], "source": c["source"], "clips": len(alive)})
    return out


@server.tool(description=(
    "Сделать видео-квиз 9:16 без исходного видео. section: english (Как переводится слово? 3 варианта, уровень A1–C1), "
    "check (лестница проверки знаний из 5–12 вопросов; topic: География, История, Языки, Наука, Кино и культура, Эрудиция, Микс) "
    "или test (тест на …/кто ты: варианты без верного ответа + results — расшифровка для А, Б, В, Г). "
    "questions — свои вопросы: english [{word, options[3], answer(индекс верного)}], check [{q, a} или {q, options, answer}], "
    "test [{q, options[2-4]}]. Пусто — Клиппер возьмёт вопросы из своего банка без повторов. count — сколько видео сделать "
    "(каждое со своими вопросами). Готовые видео попадают в «Клипы», а если к разделу привязан канал и включено "
    "«сразу в план» — в публикацию. Рендер ~5–15 с на видео."))
def make_quiz(section: str, count: int = 1, questions: list | None = None, results: list | None = None,
              level: str | None = None, direction: str | None = None, topic: str | None = None,
              test_name: str | None = None, title: str | None = None, timer: float | None = None,
              with_options: bool | None = None) -> dict:
    from . import quiz
    if section not in quiz.SECTIONS:
        return {"error": "section: english | check | test"}
    spec = {k: v for k, v in {"level": level, "direction": direction, "topic": topic, "test_name": test_name,
                              "title": title, "timer": timer, "with_options": with_options,
                              "questions": questions, "results": results}.items() if v not in (None, "", [])}
    out = []
    for i in range(max(1, min(20, int(count or 1)))):
        sp = dict(spec) if (questions and i == 0) or not questions else {k: v for k, v in spec.items() if k not in ("questions", "results", "title")}
        r = quiz.start(section, sp, sync=True)
        if r.get("error"):
            return {"error": r["error"], "done": out}
        j = r["job"]
        out.append({"file": j.get("file"), "title": j.get("title"), "duration_s": j.get("duration"), "state": j.get("state"),
                    "error": j.get("error") or None, "planned_posts": j.get("planned", 0)})
        if questions:
            break
    return {"videos": out}


@server.tool(description="Клипы одной нарезки. folder — путь из list_cuts или 'last' для последней.")
def get_clips(folder: str = "last") -> dict:
    cut = _store().cuts(None, 1)[0] if folder == "last" and _store().cuts(None, 1) else _store().cut(folder)
    if not cut:
        return {"error": "Нарезка не найдена"}
    return {"folder": cut["folder"], "title": cut["title"],
            "clips": [_clip_brief(c) for c in cut["clips"] if Path(c.get("file", "")).exists()]}


@server.tool(description=(
    "Всё о клипе: заголовок, описание, хэштеги, хук, CTA, текст субтитров и кадр-превью (картинкой)."))
def clip_details(file: str) -> list[TextContent | Image]:
    hit = _store().find_clip(file)
    if not hit:
        return [TextContent(type="text", text="Клип не найден в истории")]
    _, c = hit
    info = {**_clip_brief(c), "meta": c.get("meta") or {}, "subtitles": " ".join(w[2] for w in c.get("words") or []),
            "source_title": c.get("src_title"), "series": c.get("series")}
    out: list[TextContent | Image] = [TextContent(type="text", text=json.dumps(info, ensure_ascii=False, indent=1))]
    th = c.get("thumb")
    if th and Path(th).exists():
        out.append(Image(path=th))
    return out


@server.tool(description=(
    "Поправить клип и пересобрать его: новые границы (секунды исходника), надпись сверху/снизу."))
async def edit_clip(file: str, start: float | None = None, end: float | None = None,
                    top_text: str | None = None, bottom_text: str | None = None) -> dict:
    hit = _store().find_clip(file)
    if not hit:
        return {"error": "Клип не найден в истории"}
    _, c = hit
    from .engine import editor
    mode = "twitch" if c.get("mode") == "twitch" else "video"
    r = await asyncio.to_thread(editor.rerender, file, c.get("top_text", "") if top_text is None else top_text,
                                c.get("bottom_text", "") if bottom_text is None else bottom_text, mode, start, end,
                                None, None, None)
    if r.get("error"):
        return r
    return {"message": "Пересобрано", "clip": _clip_brief(_store().find_clip(file)[1])}


@server.tool(description="Удалить клип: файл уходит в Корзину, момент больше не нарезается при «Не повторять».")
def delete_clip(file: str) -> dict:
    from .api import Api
    r = Api().delete_clip(file)
    return r or {"message": "Удалён в Корзину"}


# --- настройки и пресеты ------------------------------------------------------------------------
@server.tool(description=(
    "Настройки Клиппера. keys — какие показать (без них — основные). Ключи v_* относятся к вкладке «Видео»."))
def get_settings(keys: list[str] | None = None) -> dict:
    s = _store().settings()
    if keys:
        return {k: s.get(k) for k in keys}
    main = ["clips", "min_length", "length", "v_clips", "v_min_length", "v_length", "v_cut", "subtitles",
            "sub_font", "sub_color", "sub_position", "top_mode", "frame", "output_dir", "v_output_dir",
            "whisper_model", "language", "export_square", "export_wide", "bitrate", "no_repeat", "skip_casino",
            "keywords", "v_keywords", "gori_on", "gori_brand"]
    return {k: s.get(k) for k in main}


@server.tool(description="Изменить настройки: словарь {ключ: значение}. Неизвестные ключи игнорируются.")
def update_settings(changes: dict) -> dict:
    clean = st.clean_patch(changes or {})
    skipped = [k for k in (changes or {}) if k not in clean]
    s = _store().save_settings(clean)
    return {"changed": {k: s[k] for k in clean}, "ignored": skipped}


@server.tool(description="Список пресетов оформления (встроенные и свои).")
def list_presets() -> list[dict]:
    """Пресеты оформления (kind=look) и пресеты монтажа (kind=montage: Фильмы и сериалы, Стример, Склейка с музыкой, Статичный)."""
    from . import presets
    from .engine import montage
    out = [{**p, "kind": "look"} for p in presets.state(_store().settings())["items"]]
    out += [{"id": p["id"], "name": p["name"], "desc": p.get("desc", ""), "kind": "montage",
             "categories": p.get("categories", [])} for p in montage.presets().values()]
    return out


@server.tool(description="Применить пресет оформления по имени или id.")
def apply_preset(name: str, clip_file: str = "") -> dict:
    """Пресет оформления — в настройки. Пресет монтажа — либо перемонтировать клип clip_file,
    либо (без clip_file) монтировать им все новые клипы ("auto" — снова подбирать по категории, "off" — без монтажа)."""
    from . import presets
    from .engine import montage
    mp = {p["id"]: p for p in montage.presets().values()}
    hit = next((p for p in mp.values() if name in (p["id"], p["name"]) or p["name"].lower() == name.lower()), None)
    if hit or name in ("auto", "off"):
        if clip_file:
            from .api import Api
            return Api().montage_apply(clip_file, hit["id"] if hit else "static")
        _store().save_settings({"montage_force": "" if name == "auto" else ("off" if name == "off" else hit["id"])})
        return {"message": f"Монтаж новых клипов: {hit['name'] if hit else name}"}
    for p in _store().presets():
        if name in (p["id"], p["name"]) or p["name"].lower() == name.lower():
            presets.apply(p["id"])
            return {"message": f"Пресет «{p['name']}» применён"}
    return {"error": "Пресет не найден"}


# --- программа ----------------------------------------------------------------------------------
@server.tool(description="Состояние Клиппера: версия, ffmpeg, модель речи, папки клипов, GORI.")
def klipper_info() -> dict:
    from .engine import render, transcribe
    from .engine.pipeline import gori_available
    s = _store().settings()
    info = {"version": paths.VERSION, "platform": PLATFORM, "ffmpeg": paths.FFMPEG,
            "encoder": render.encoder(), "whisper_model": s.get("whisper_model"),
            "whisper_ready": transcribe.model_present(s.get("whisper_model", "small")),
            "clips_dir_streams": s.get("output_dir"), "clips_dir_video": s.get("v_output_dir"),
            "data_dir": str(paths.DATA), "log": str(paths.LOG_FILE)}
    if gori_available():
        from .integrations import gori
        info["gori"] = gori.status()
    return info


@server.tool(description="Открыть папку с клипом в Finder/Проводнике, либо (без file) открыть окно Клиппера.")
def open_in_app(file: str | None = None) -> dict:
    from . import IS_MAC, osutil
    if file:
        osutil.reveal(file)
        return {"message": "Показал файл"}
    if IS_MAC:
        import subprocess
        app = Path("/Applications/Клиппер.app")
        if app.exists():
            subprocess.Popen(["open", "-a", str(app)])
            return {"message": "Открыл Клиппер"}
    return {"message": "Открой Клиппер ярлыком на рабочем столе"}


def _register_gori():
    from .engine.pipeline import gori_available
    if not gori_available():
        return

    @server.tool(description="Отправить клип в GORI Studio (база «Контент»). Если GORI закрыт — встанет в очередь.")
    def send_to_gori(file: str) -> dict:
        from .integrations import gori
        return gori.send_clip_file(file)


def main():
    paths.setup_logging()
    log.info("mcp start %s", paths.VERSION)
    _register_gori()
    server.run("stdio")


if __name__ == "__main__":
    main()
