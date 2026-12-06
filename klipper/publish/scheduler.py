"""Фоновый планировщик: раз в 30 с берёт наступившие посты (по одному на всю программу),
делает уникальную копию под аккаунт и публикует через браузер."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import browser, uploaders
from .account_ops import lock_for
from . import common
from .common import (MAX_TRIES, RETRY_DELAY, errors_dir, find_clip, get_account, get_post, post_changed, profile_dir, profile_url, q, safe, set_account, set_post)
from .planner import split_title

log = logging.getLogger("klipper.publish.scheduler")

TICK = 30
_thread: threading.Thread | None = None
_wake = threading.Event()
_busy = threading.Lock()


def wake() -> None:
    _wake.set()


@safe()
def start_scheduler() -> dict:
    global _thread
    if _thread is not None and _thread.is_alive():
        return {"ok": True, "running": True}
    _recover()
    _thread = threading.Thread(target=_loop, name="publish-scheduler", daemon=True)
    _thread.start()
    return {"ok": True, "running": True}


def _recover() -> None:
    """После падения/закрытия программы: «рендер» можно начать заново, а «загрузку» — нет (вдруг уже вышло)."""
    for r in q("SELECT id, clip_file, status FROM posts WHERE status IN ('rendering','uploading')"):
        if r["status"] == "rendering":
            set_post(r["id"], status="planned")
        else:
            set_post(r["id"], status="error", error="Программа закрылась во время публикации — проверь аккаунт, "
                                                     "прежде чем повторять")
        post_changed(r["id"], r["clip_file"])


_awake_proc: subprocess.Popen | None = None


def _keep_awake() -> None:
    """Пока есть запланированные посты или идёт нарезка, Mac не должен засыпать: публикует сама программа
    в назначенное время, а спящий компьютер пропустит слоты. caffeinate -i держит систему бодрой без экрана."""
    global _awake_proc
    if sys.platform != "darwin":
        return
    try:
        need = bool(q("SELECT 1 FROM posts WHERE status IN ('planned','rendering','uploading') LIMIT 1"))
        if not need:
            from .. import jobs
            r = jobs.runner()
            need = bool(r.current or r.items)
        alive = _awake_proc is not None and _awake_proc.poll() is None
        if need and not alive:
            _awake_proc = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif not need and alive:
            _awake_proc.terminate()
            _awake_proc = None
    except Exception:  # noqa: BLE001
        log.debug("keep awake", exc_info=True)


def _loop() -> None:
    while True:
        try:
            _keep_awake()
            while run_due_once():
                pass
        except Exception:  # noqa: BLE001
            log.exception("scheduler tick")
        _wake.wait(TICK)
        _wake.clear()


def run_due_once(now: float | None = None) -> bool:
    """Обработать один наступивший пост. True, если что-то было сделано."""
    if not _busy.acquire(blocking=False):
        return False
    try:
        now = now or time.time()
        rows = q("SELECT * FROM posts WHERE status='planned' AND due<=? ORDER BY due LIMIT 20", now)
        for r in rows:
            p = dict(r)
            acc = get_account(p["account_id"])
            if not acc:
                _set(p, status="cancelled", error="Аккаунт удалён")
                return True
            lk = lock_for(acc["id"])
            if not lk.acquire(blocking=False):            # идёт вход в этот аккаунт — подождём
                set_post(p["id"], due=now + 120)
                continue
            try:
                _process(p, acc)
            finally:
                lk.release()
            return True
        return False
    finally:
        _busy.release()


def _set(p: dict, **fields) -> None:
    set_post(p["id"], **fields)
    post_changed(p["id"], p["clip_file"])


def _make_copy(clip: dict, acc: dict) -> Path:
    try:
        from ..engine import uniq
    except ImportError:
        return Path(clip["file"])
    return Path(uniq.account_copy(clip, acc))


def _process(p: dict, acc: dict) -> None:
    clip = find_clip(p["clip_file"]) or {"file": p["clip_file"]}
    if not Path(p["clip_file"]).exists():
        _fail(p, acc, "Файл клипа не найден на диске", retry=False)
        return
    _set(p, status="rendering", error="")
    try:
        file = _make_copy(clip, acc)
        if not file.exists():
            raise FileNotFoundError(str(file))
    except Exception as e:  # noqa: BLE001
        log.exception("account_copy")
        _fail(p, acc, f"Не удалось подготовить копию для аккаунта: {e}", retry=True)
        return
    _set(p, status="uploading", file=str(file))
    try:
        url = publish_file(acc, str(file), p["caption"] or "", clip, p["id"])
    except uploaders.NotLoggedIn:
        set_account(acc["id"], status="login", last_error="Войди в аккаунт заново")
        common.emit("accounts", accounts=_accounts())
        _fail(p, acc, "Войди в аккаунт заново", retry=False)
        return
    except (uploaders.Unsupported, uploaders.Uncertain) as e:
        _fail(p, acc, str(e), retry=False)
        return
    except Exception as e:  # noqa: BLE001
        log.exception("upload %s", p["id"])
        _fail(p, acc, str(e) or type(e).__name__, retry=True)
        return
    url = url or profile_url(acc["platform"], acc.get("handle") or "")
    _set(p, status="done", url=url, error="")
    if acc["status"] != "ok":
        set_account(acc["id"], status="ok", last_error="")
        common.emit("accounts", accounts=_accounts())
    title = split_title(p["caption"] or "", acc["platform"], Path(p["clip_file"]).stem)[0]
    common.notify(f"Опубликовано в {acc['platform_name']} ({acc['name']}): {title[:60]}")


def _accounts():
    from .account_ops import accounts
    return accounts()


def _fail(p: dict, acc: dict, err: str, retry: bool) -> None:
    tries = int(get_post(p["id"])["tries"] or 0) + 1
    if retry and tries < MAX_TRIES:
        _set(p, status="planned", tries=tries, due=time.time() + RETRY_DELAY,
             error=f"{err} — повторю через 10 минут (попытка {tries} из {MAX_TRIES})")
        return
    _set(p, status="error", tries=tries, error=err)
    common.notify(f"Не удалось опубликовать в {acc['platform_name']} ({acc['name']}): {err[:120]}")


def publish_file(acc: dict, file: str, caption: str, clip: dict | None = None, post_id: str = "") -> str:
    """Открыть браузер с профилем аккаунта и загрузить файл. Исключения — из uploaders."""
    from playwright.sync_api import sync_playwright
    platform = acc["platform"]
    fn = uploaders.UPLOADERS.get(platform)
    if fn is None or platform in uploaders.NO_UPLOAD:
        raise uploaders.Unsupported("Пока не поддерживается — загрузи вручную")
    if not profile_dir(acc["id"]).exists():
        raise uploaders.NotLoggedIn("Войди в аккаунт заново")
    title = split_title(caption, platform, Path(file).stem if not clip else
                        ((clip.get("meta") or {}).get("title") or Path(file).stem))[0]
    headless = bool(acc["settings"].get("headless", True))
    uploaders.reset_clicked()
    with sync_playwright() as pw:
        ctx = browser.launch(pw, profile_dir(acc["id"]), headless=headless)
        try:
            if not browser.logged_in(ctx, platform):
                raise uploaders.NotLoggedIn("Войди в аккаунт заново")
            page = browser.page_of(ctx)
            page.set_default_timeout(60000)
            try:
                return fn(page, file, caption, title)
            except uploaders.NotLoggedIn:
                raise
            except Exception as e:  # noqa: BLE001
                shot = _screenshot(page, post_id or acc["id"])
                msg = str(e).splitlines()[0] if str(e) else type(e).__name__
                if shot:
                    msg += f" (скриншот: {shot})"
                if isinstance(e, uploaders.Unsupported):
                    raise uploaders.Unsupported(msg) from e
                if isinstance(e, uploaders.Uncertain) or uploaders.published_clicked():
                    raise uploaders.Uncertain(msg if isinstance(e, uploaders.Uncertain) else
                                              "Ошибка после нажатия «Опубликовать» — проверь профиль, прежде "
                                              f"чем повторять: {msg}") from e
                raise uploaders.UploadError(msg) from e
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass


def _screenshot(page, name: str) -> str:
    try:
        path = errors_dir() / f"{time.strftime('%Y%m%d-%H%M%S')}_{name}.png"
        page.screenshot(path=str(path), full_page=True, timeout=15000)
        return str(path)
    except Exception:  # noqa: BLE001
        return ""
