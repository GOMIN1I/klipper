"""Самопроверка: всё, без чего нарезка не пойдёт, проверяется за полминуты, и сломанный шаг видно сразу.

Каждый шаг -> {"id", "name", "status": ok|warn|fail, "detail", "fix"}. Результат пишется в DATA/selfcheck.json
и попадает в отчёт об ошибке. На Mac всё обычно зелёное; смысл в Windows и чужих компьютерах: кодировка,
ffmpeg, кодировщик видеокарты, прокси, блокировки сайтов, место на диске.
    python -m klipper.cli selfcheck [--no-net] [--json]
"""
from __future__ import annotations

import json
import locale
import logging
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Callable

from . import paths

log = logging.getLogger("klipper.selfcheck")
RESULT = paths.DATA / "selfcheck.json"
# 19-секундное «Me at the zoo» — самое стабильное видео YouTube
YT_TEST = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
SITES = {"YouTube": "https://www.youtube.com/", "Twitch": "https://gql.twitch.tv/gql",
         "Модели речи (Hugging Face)": "https://huggingface.co/", "Обновления (GitHub)": "https://raw.githubusercontent.com/"}


def _step(sid: str, name: str, fn: Callable[[], tuple[str, str, str]]) -> dict:
    t0 = time.time()
    try:
        status, detail, fix = fn()
    except Exception as e:  # noqa: BLE001
        log.exception("selfcheck %s", sid)
        user = type(e).__name__ == "UserError"      # уже понятный текст — без имени класса
        status, detail, fix = "fail", (str(e) if user else f"{type(e).__name__}: {e}")[:400], ""
    return {"id": sid, "name": name, "status": status, "detail": detail, "fix": fix,
            "sec": round(time.time() - t0, 1)}


# --- шаги -----------------------------------------------------------------------------------------
def _system():
    enc = locale.getpreferredencoding(False)
    d = (f"Клиппер {paths.VERSION} · {platform.platform()} · Python {sys.version.split()[0]} · "
         f"кодировка {enc}{', UTF-8 mode' if sys.flags.utf8_mode else ''}")
    return "ok", d, ""


def _folders():
    probe = "проверка 🚨 эмодзи"
    for d in (paths.DATA, paths.TEMP, paths.MOVIES):
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"_тест_{os.getpid()}.txt"
        f.write_text(probe, encoding="utf-8")
        ok = f.read_text(encoding="utf-8") == probe
        f.unlink(missing_ok=True)
        if not ok:
            return "fail", f"Папка {d}: записанное не прочиталось", "Проверь права на папку или антивирус"
    return "ok", f"Данные: {paths.DATA} · клипы: {paths.MOVIES}", ""


def _disk():
    worst = None
    for d in (paths.DATA, paths.MOVIES):
        free = shutil.disk_usage(d).free / 2**30
        if worst is None or free < worst[1]:
            worst = (d, free)
    d, free = worst
    if free < 2:
        return "fail", f"Свободно {free:.1f} ГБ на диске с {d}", "Освободи место: нужно хотя бы 5–10 ГБ"
    if free < 10:
        return "warn", f"Свободно {free:.1f} ГБ на диске с {d}", "Длинные стримы могут не влезть, лучше 10+ ГБ"
    return "ok", f"Свободно {free:.0f} ГБ", ""


def _ffmpeg():
    if not Path(paths.FFMPEG).is_file() and not shutil.which(paths.FFMPEG):
        return "fail", "ffmpeg не найден", "Переустанови программу (setup) — ffmpeg ставится вместе с ней"
    r = subprocess.run([paths.FFMPEG, "-hide_banner", "-version"], capture_output=True, timeout=30)
    first = r.stdout.decode("utf-8", "replace").splitlines()[:1]
    if r.returncode != 0:
        return "fail", "ffmpeg не запускается: " + r.stderr.decode("utf-8", "replace")[-300:], \
            "Антивирус мог заблокировать ffmpeg.exe — добавь папку программы в исключения"
    rp = subprocess.run([paths.FFPROBE, "-hide_banner", "-version"], capture_output=True, timeout=30)
    if rp.returncode != 0:
        return "fail", "ffprobe не запускается", "Переустанови программу (setup)"
    return "ok", f"{(first or ['?'])[0][:60]} · {paths.FFMPEG}", ""


def _encode():
    from .engine import media, render
    enc = render.encoder()
    with tempfile.TemporaryDirectory(prefix="клиппер_") as td:
        out = Path(td) / "тест 🚨.mp4"
        media.ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1080x1920:r=30:d=1", "-f", "lavfi", "-i",
                     "sine=f=440:d=1", "-vf", "format=yuv420p", *render.encoder_args("14M", "18M"),
                     "-c:a", "aac", "-shortest", str(out), timeout=120)
        w, h, d = media.probe_video(out)
    if (w, h) != (1080, 1920) or d < 0.5:
        return "fail", f"Пробный ролик вышел {w}×{h}, {d:.1f} с", "Пришли отчёт — разберёмся"
    hw = "видеокарта" if enc != "libx264" else "процессор (libx264)"
    return "ok", f"Кодировщик: {enc} — {hw}", ""


def _fonts():
    from PIL import ImageFont
    fonts = sorted(paths.FONTS_DIR.glob("*.ttf"))
    if not fonts:
        return "fail", f"Нет шрифтов в {paths.FONTS_DIR}", "Переустанови программу"
    ImageFont.truetype(str(fonts[0]), 40).getbbox("Привет 123")
    return "ok", f"Шрифтов: {len(fonts)}", ""


def _speech():
    from .engine import transcribe
    from .store import get as store
    r = subprocess.run([sys.executable, "-c", "import faster_whisper, sys; print(faster_whisper.__version__)"],
                       capture_output=True, timeout=120)
    if r.returncode != 0:
        return "fail", "faster-whisper не загружается: " + r.stderr.decode("utf-8", "replace")[-300:], \
            "Переустанови программу (setup). Если не помогло — пришли отчёт"
    model = store().settings().get("whisper_model", "small")
    have = transcribe.model_present(model)
    ver = r.stdout.decode().strip()
    if not have:
        return "warn", f"faster-whisper {ver}; модель «{model}» ещё не скачана", \
            f"Скачается сама при первой нарезке ({transcribe.MODELS.get(model, '')}), нужен доступ к huggingface.co"
    return "ok", f"faster-whisper {ver}; модель «{model}» на месте", ""


def _network():
    proxies = urllib.request.getproxies()
    bad, good = [], []
    for name, url in SITES.items():
        try:
            req = urllib.request.Request(url, method="GET", headers={"User-Agent": "Mozilla/5.0 Klipper"})
            with urllib.request.urlopen(req, timeout=12) as r:
                r.read(256)
            good.append(name)
        except urllib.error.HTTPError:      # сайт ответил (400/404 на голый адрес) — связь есть
            good.append(name)
        except Exception as e:  # noqa: BLE001
            bad.append(f"{name}: {type(e).__name__}")
    px = f" · прокси: {', '.join(sorted(set(proxies.values())))}" if proxies else ""
    if bad:
        return ("fail" if len(bad) == len(SITES) else "warn"), "Не открываются: " + "; ".join(bad) + px, \
            "Проверь интернет. YouTube у части провайдеров работает только с VPN; если включён прокси — проверь его"
    return "ok", "Открываются: " + ", ".join(good) + px, ""


def _download():
    import yt_dlp
    from .engine import sources
    from .store import get as store
    meta = sources.download(YT_TEST, store().settings(), None, section=(2.0, 7.0), max_height=360)
    p = Path(meta["path"])
    from .engine import media
    d = media.duration(p)
    shutil.rmtree(p.parent, ignore_errors=True)        # проверка не копит мусор в кэше
    if d < 3:
        return "fail", f"Отрезок скачался, но длина {d:.1f} с", "Пришли отчёт"
    return "ok", f"yt-dlp {yt_dlp.version.__version__}: 5 с с YouTube скачались и обрезались", ""


TWITCH_CHANNELS = ("bratishkinoff", "t2x2", "evelone2004", "buster", "kaicenat", "xqc")


def latest_twitch_vod(s: dict | None = None) -> str:
    """Свежая запись крупного канала: записи на Twitch живут недолго, вшить одну навсегда нельзя."""
    from .engine import sources
    for ch in TWITCH_CHANNELS:
        try:
            d = sources.info(f"https://www.twitch.tv/{ch}/videos?filter=archives&sort=time", s)
            for e in d.get("entries") or []:
                url = e.get("url") or ""
                if "/videos/" in url or str(e.get("id", "")).lstrip("v").isdigit():
                    return url if url.startswith("http") else f"https://www.twitch.tv/videos/{str(e['id']).lstrip('v')}"
        except Exception:  # noqa: BLE001
            log.info("selfcheck: нет записей у %s", ch, exc_info=True)
    raise RuntimeError("не нашлось ни одной записи Twitch (сайт не открылся?)")


def _twitch():
    from .engine import media, sources
    from .store import get as store
    s = store().settings()
    url = latest_twitch_vod(s)
    meta = sources.download(url, s, None, section=(120.0, 126.0), max_height=360)
    p = Path(meta["path"])
    d = media.duration(p)
    shutil.rmtree(p.parent, ignore_errors=True)
    if d < 4:
        return "fail", f"Отрезок записи Twitch скачался, но длина {d:.1f} с", "Пришли отчёт"
    return "ok", f"6 с записи {url.rsplit('/', 1)[-1]} скачались и обрезались ({d:.1f} с)", ""


STEPS = [("system", "Система", _system, False), ("folders", "Папки и UTF-8", _folders, False),
         ("disk", "Место на диске", _disk, False), ("ffmpeg", "ffmpeg", _ffmpeg, False),
         ("encode", "Кодирование видео 1080×1920", _encode, False), ("fonts", "Шрифты субтитров", _fonts, False),
         ("speech", "Распознавание речи", _speech, False), ("network", "Интернет и сайты", _network, True),
         ("twitch", "Скачивание отрезка записи Twitch", _twitch, True),
         ("download", "Скачивание отрезка с YouTube", _download, True)]


def run(net: bool = True, progress: Callable[[str, float], None] | None = None) -> dict:
    out = []
    steps = [s for s in STEPS if net or not s[3]]
    for i, (sid, name, fn, _) in enumerate(steps):
        if progress:
            progress(name, i / len(steps))
        st = _step(sid, name, fn)
        if sid == "download" and st["status"] == "fail":
            st["status"] = "warn"               # сеть/YouTube капризны: это не поломка программы
            st["fix"] = st["fix"] or "Если не скачивается вообще ничего — пришли отчёт; YouTube может требовать VPN"
        out.append(st)
        log.info("selfcheck %s: %s %s", sid, st["status"], st["detail"])
    worst = "fail" if any(s["status"] == "fail" for s in out) else "warn" if any(s["status"] == "warn" for s in out) else "ok"
    res = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "version": paths.VERSION, "status": worst, "net": net,
           "steps": out}
    try:
        RESULT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    return res


def last() -> dict | None:
    try:
        return json.loads(RESULT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


ICON = {"ok": "✅", "warn": "⚠️", "fail": "❌"}


def as_text(res: dict) -> str:
    lines = [f"Самопроверка Клиппера {res['version']} · {res['time']}"]
    for s in res["steps"]:
        lines.append(f"{ICON[s['status']]} {s['name']}: {s['detail']}")
        if s["fix"] and s["status"] != "ok":
            lines.append(f"     → {s['fix']}")
    return "\n".join(lines)

