"""Отчёт об ошибке: один zip, по которому причина видна без переписки «а что ты нажал».

В архиве: последняя ошибка с полным стеком и исходным текстом (не только «понятным»), самопроверка,
версии (Клиппер, Python, ffmpeg, yt-dlp, faster-whisper), кодировщик, прокси, пути, настройки без секретов
и хвост лога. Паролей, ключей и cookies в отчёте нет.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import sys
import traceback
import urllib.request
import zipfile
from pathlib import Path

from . import IS_WIN, paths

log = logging.getLogger("klipper.report")
LAST_ERROR = paths.DATA / "last_error.json"
LOG_TAIL = 3 * 1024 * 1024
SECRET = re.compile(r"key|token|secret|pass|cookie|auth|session", re.I)


def remember_error(job: dict | None, message: str, exc: BaseException | None = None) -> None:
    """Последняя ошибка нарезки: что запускали, что увидел человек и полный стек с причиной."""
    tb = "".join(traceback.format_exception(exc)) if exc else ""
    job = job or {}
    rec = {"time": dt.datetime.now().isoformat(timespec="seconds"), "version": paths.VERSION,
           "message": message, "traceback": tb[-20000:], "source": job.get("source"), "mode": job.get("mode"),
           "span": job.get("span"), "kind": job.get("kind")}
    try:
        LAST_ERROR.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def last_error() -> dict | None:
    try:
        return json.loads(LAST_ERROR.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _versions() -> dict:
    v = {"klipper": paths.VERSION, "python": sys.version, "utf8_mode": bool(sys.flags.utf8_mode),
         "executable": sys.executable}
    for mod in ("yt_dlp", "faster_whisper", "numpy", "cv2", "PIL", "webview", "requests"):
        try:
            m = __import__(mod)
            v[mod] = getattr(m, "__version__", None) or getattr(getattr(m, "version", None), "__version__", "?")
        except Exception as e:  # noqa: BLE001
            v[mod] = f"нет: {type(e).__name__}"
    try:
        from .engine import render
        v["encoder"] = render.encoder()
    except Exception as e:  # noqa: BLE001
        v["encoder"] = f"ошибка: {e}"
    return v


def _clean_settings(s: dict) -> dict:
    return {k: ("***" if SECRET.search(k) and v else v) for k, v in s.items()}


def desktop() -> Path:
    home = Path.home()
    cands = [home / "Desktop", home / "Рабочий стол"]
    if IS_WIN:
        cands = [Path(os.environ.get("OneDrive", home / "OneDrive")) / "Desktop",
                 Path(os.environ.get("OneDrive", home / "OneDrive")) / "Рабочий стол", *cands]
    for c in cands:
        if c.is_dir():
            return c
    paths.MOVIES.mkdir(parents=True, exist_ok=True)
    return paths.MOVIES


def summary_text(check: dict | None = None) -> str:
    """Короткий текст, который можно просто вставить в сообщение (если файл отправить неудобно)."""
    from . import selfcheck
    check = check or selfcheck.last()
    err = last_error()
    parts = [f"Клиппер {paths.VERSION}"]
    if err:
        parts.append(f"Последняя ошибка ({err['time']}): {err['message']}")
        if err.get("source"):
            parts.append(f"Что нарезал: {err['source']} · {err.get('mode')} · отрезок {err.get('span')}")
        tb = [x for x in (err.get("traceback") or "").splitlines() if x.strip()]
        if tb:
            parts.append("Где: " + " | ".join(x.strip() for x in tb[-4:]))
    if check:
        parts.append(selfcheck.as_text(check))
    return "\n".join(parts)


def make(note: str = "", run_check: bool = True, out_dir: Path | None = None) -> Path:
    from . import osutil, selfcheck
    from .store import get as store
    check = selfcheck.run(net=True) if run_check else selfcheck.last()
    name = f"Клиппер-отчёт-{dt.datetime.now():%Y%m%d-%H%M}.zip"
    out = (out_dir or desktop()) / name
    info = {"version": paths.VERSION, "note": note, "system": osutil.system_info(), "versions": _versions(),
            "paths": {"root": str(paths.ROOT), "data": str(paths.DATA), "movies": str(paths.MOVIES),
                      "ffmpeg": paths.FFMPEG, "ffprobe": paths.FFPROBE, "log": str(paths.LOG_FILE)},
            "proxies": urllib.request.getproxies(), "settings": _clean_settings(store().settings())}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", summary_text(check) + (f"\n\nКомментарий: {note}" if note else ""))
        z.writestr("info.json", json.dumps(info, ensure_ascii=False, indent=2, default=str))
        if check:
            z.writestr("selfcheck.json", json.dumps(check, ensure_ascii=False, indent=1))
        err = last_error()
        if err:
            z.writestr("last_error.json", json.dumps(err, ensure_ascii=False, indent=1))
        if paths.LOG_FILE.exists():
            with open(paths.LOG_FILE, "rb") as f:
                f.seek(max(0, paths.LOG_FILE.stat().st_size - LOG_TAIL))
                z.writestr("log.txt", f.read())
    log.info("отчёт: %s", out)
    return out
