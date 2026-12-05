"""Автообновление: новая версия кода приходит с GitHub без переустановки.

Как работает:
  1. Раз в 3 часа (и при старте) читаем файл VERSION в репозитории (raw.githubusercontent.com — без API и ключей).
  2. Если версия новее — скачиваем архив ветки, распаковываем в DATA/update/<версия>/ и пишем ready.json.
     В интерфейсе: «Новая версия готова — Перезапустить».
  3. При следующем запуске (или по кнопке) apply_staged() кладёт новые файлы поверх папки программы,
     при смене библиотек доставляет их через pip и перезапускает программу.
Настройки и клипы не трогаются: они лежат отдельно, в DATA и папке «Клиппер» в Видео/Movies."""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import re
import urllib.request
import time
import zipfile
from pathlib import Path

log = logging.getLogger("klipper.updater")

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "VERSION"
REPO_FILE = ROOT / "UPDATE_REPO"          # «владелец/репозиторий» на GitHub
UPDATE_ITEMS = ("klipper", "ui", "models", "VERSION", "UPDATE_REPO", "requirements.txt", "pyproject.toml",
                "requirements-windows.txt", "packaging")
CHECK_EVERY = 3 * 3600

_state: dict = {"state": "idle"}
_kick = threading.Event()
_busy = threading.Lock()          # одна проверка за раз: кнопка и фоновая проверка не качают архив дважды


def _data() -> Path:
    from . import IS_WIN
    if os.environ.get("KLIPPER_DATA"):
        return Path(os.environ["KLIPPER_DATA"])
    if IS_WIN:
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Klipper"
    return Path.home() / "Library" / "Application Support" / "Klipper"


UPD_DIR = _data() / "update"


def version() -> str:
    try:
        return VERSION_FILE.read_text(encoding="utf-8").strip() or "0"
    except OSError:
        return "0"


def repo() -> str:
    try:
        return REPO_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _vt(v: str) -> tuple:
    out = []
    for p in v.strip().lstrip("v").split("."):
        try:
            out.append(int("".join(ch for ch in p if ch.isdigit()) or 0))
        except ValueError:
            out.append(0)
    return tuple(out)


def newer(a: str, b: str) -> bool:
    return _vt(a) > _vt(b)


def state() -> dict:
    return dict(_state)


def _set(**kw):
    global _state
    _state = kw
    try:
        from . import events
        events.emit("update", **kw)
    except Exception:  # noqa: BLE001
        pass


def _get(url: str, timeout=30) -> bytes:
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Klipper-updater", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _remote_version(rp: str) -> tuple[str, str]:
    raw = f"https://raw.githubusercontent.com/{rp}/main"
    try:   # по точному коммиту: raw-кэш GitHub по ветке main держит старый VERSION до 5 минут
        req = urllib.request.Request(f"https://api.github.com/repos/{rp}/commits/main",
                                     headers={"User-Agent": "Klipper-updater", "Accept": "application/vnd.github.sha"})
        with urllib.request.urlopen(req, timeout=10) as r:
            sha = r.read().decode().strip()
        if re.fullmatch(r"[0-9a-f]{40}", sha):
            raw = f"https://raw.githubusercontent.com/{rp}/{sha}"
    except Exception:  # noqa: BLE001
        pass
    v = _get(f"{raw}/VERSION?t={int(time.time())}").decode().strip()
    notes = ""
    try:
        notes = _get(f"{raw}/CHANGELOG.md?t={int(time.time())}").decode()[:3000]
    except Exception:  # noqa: BLE001
        pass
    return v, notes


def check(force: bool = False) -> dict:
    """Проверить и, если есть, скачать новую версию. force=True — нажатие кнопки «Проверить обновления»:
    ждать фоновую проверку (раз в 3 часа) не нужно, результат виден сразу."""
    if not _busy.acquire(blocking=False):
        return state()
    try:
        return _check(force)
    finally:
        _busy.release()


def _check(force: bool) -> dict:
    rp = repo()
    if not rp:
        _set(state="error", error="Не задан адрес обновлений")
        return state()
    ready = _ready()
    if ready and newer(ready["version"], version()):
        _set(state="ready", version=ready["version"], notes=ready.get("notes", ""), checked=time.time())
        return state()
    _set(state="checking")
    try:
        rv, notes = _remote_version(rp)
    except Exception as e:  # noqa: BLE001
        log.info("update check failed: %s", e)
        _set(state="none" if not force else "error", error="Нет связи с сервером обновлений. Проверь интернет")
        return state()
    if not newer(rv, version()):
        _set(state="none", version=rv, checked=time.time())
        return state()
    try:
        _download(rp, rv, notes)
    except Exception as e:  # noqa: BLE001
        log.exception("update download")
        _set(state="error", version=rv, error=f"Не получилось скачать: {e}")
    return state()


def _download(rp: str, rv: str, notes: str):
    import urllib.request
    url = f"https://codeload.github.com/{rp}/zip/refs/heads/main"
    _set(state="downloading", version=rv, frac=0, done=0, size=0, notes=notes)
    req = urllib.request.Request(url, headers={"User-Agent": "Klipper-updater"})
    buf = io.BytesIO()
    with urllib.request.urlopen(req, timeout=60) as r:
        size = int(r.headers.get("Content-Length") or 0)
        done = 0
        last = 0.0
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            buf.write(chunk)
            done += len(chunk)
            if time.time() - last > 0.5:
                last = time.time()
                _set(state="downloading", version=rv, frac=(done / size) if size else 0.5, done=done, size=size, notes=notes)
    stage = UPD_DIR / rv
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(buf) as z:
        names = z.namelist()
        top = names[0].split("/")[0] + "/" if names else ""
        for n in names:
            rel = n[len(top):] if n.startswith(top) else n
            if not rel or rel.endswith("/"):
                continue
            first = rel.split("/")[0]
            if first not in UPDATE_ITEMS or "__pycache__" in rel:
                continue
            dst = stage / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            with z.open(n) as src, open(dst, "wb") as out:
                shutil.copyfileobj(src, out)
    if not (stage / "klipper" / "__init__.py").exists():
        raise RuntimeError("архив обновления неполный")
    (UPD_DIR / "ready.json").write_text(json.dumps({"version": rv, "notes": notes, "path": str(stage)}, ensure_ascii=False),
                                        encoding="utf-8")
    _set(state="ready", version=rv, notes=notes)


def _ready() -> dict | None:
    try:
        d = json.loads((UPD_DIR / "ready.json").read_text(encoding="utf-8"))
        return d if Path(d["path"]).exists() else None
    except Exception:  # noqa: BLE001
        return None


def _req_file() -> Path:
    from . import IS_WIN
    return ROOT / ("requirements-windows.txt" if IS_WIN else "requirements.txt")


def _hash(p: Path) -> str:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return ""


def apply_staged() -> bool:
    """Вызывается в самом начале запуска. True — файлы обновлены, процесс нужно перезапустить."""
    d = _ready()
    if not d or not newer(d["version"], version()):
        if (UPD_DIR / "ready.json").exists():
            (UPD_DIR / "ready.json").unlink(missing_ok=True)
        return False
    stage = Path(d["path"])
    req_before = _hash(_req_file())
    try:
        for item in stage.iterdir():
            dst = ROOT / item.name
            if item.is_dir():
                if item.name == "klipper" and dst.exists():
                    # старые .py, которых нет в новой версии, убираем — чтобы не мешали импорту
                    new = {p.relative_to(item) for p in item.rglob("*.py")}
                    for old in dst.rglob("*.py"):
                        if old.relative_to(dst) not in new:
                            old.unlink(missing_ok=True)
                shutil.copytree(item, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(item, dst)
    except Exception:  # noqa: BLE001
        log.exception("apply update failed")
        return False
    (UPD_DIR / "ready.json").unlink(missing_ok=True)
    shutil.rmtree(stage, ignore_errors=True)
    from . import IS_WIN
    win_req = ROOT / "packaging" / "windows" / "requirements-windows.txt"
    if IS_WIN and win_req.exists():
        shutil.copy2(win_req, ROOT / "requirements-windows.txt")
    if _hash(_req_file()) != req_before:
        try:
            subprocess.run([sys.executable.replace("pythonw.exe", "python.exe"), "-m", "pip", "install", "-q", "-r",
                            str(_req_file())], timeout=1800, check=False)
        except Exception:  # noqa: BLE001
            log.exception("pip after update")
    log.info("updated to %s", d["version"])
    return True


def restart() -> None:
    """Перезапустить программу с теми же аргументами (после установки обновления)."""
    args = [sys.executable, "-m", "klipper.app", *sys.argv[1:]]
    from . import IS_WIN
    if IS_WIN:
        subprocess.Popen(args, cwd=str(ROOT), creationflags=0x00000008 | 0x00000200)  # DETACHED | NEW_GROUP
        os._exit(0)
    os.chdir(ROOT)
    os.execv(sys.executable, args)


def restart_now() -> dict:
    if not _ready():
        return {"error": "Новая версия ещё не скачана"}
    if apply_staged():
        threading.Timer(0.5, restart).start()
        return {"ok": True}
    return {"error": "Не получилось установить обновление"}


def _loop():
    time.sleep(20)
    while True:
        try:
            from .store import get as store
            if not store().get("upd_v2"):        # в 1.x обновления были выключены по умолчанию
                store().put("upd_v2", True)
                store().save_settings({"update_check": True})
            if store().settings().get("update_check", True):
                check()
        except Exception:  # noqa: BLE001
            log.exception("update loop")
        _kick.wait(CHECK_EVERY)
        _kick.clear()


def start_background():
    threading.Thread(target=_loop, daemon=True, name="updater").start()
