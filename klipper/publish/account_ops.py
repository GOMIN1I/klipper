"""Аккаунты соцсетей: добавление, настройки, вход через окно браузера, проверка входа."""
from __future__ import annotations

import logging
import re
import shutil
import threading
import time

from . import browser
from . import common
from .common import (DEFAULTS, PLATFORM_NAMES, PLATFORMS, all_accounts, get_account, new_id, profile_dir, q, safe, set_account)
from .planner import parse_window

log = logging.getLogger("klipper.publish.accounts")

LOGIN_TIMEOUT = 600
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_logging_in: set[str] = set()


def lock_for(account_id: str) -> threading.Lock:
    """Один браузер на профиль: вход и публикация одного аккаунта не пересекаются."""
    with _locks_guard:
        return _locks.setdefault(account_id, threading.Lock())


def _out(acc: dict) -> dict:
    acc["logging_in"] = acc["id"] in _logging_in
    return acc


def _changed() -> None:
    common.emit("accounts", accounts=accounts())


@safe(default=list)
def accounts() -> list[dict]:
    return [_out(a) for a in all_accounts()]


@safe()
def account_add(platform: str, name: str = "") -> dict:
    platform = (platform or "").strip().lower()
    if platform not in PLATFORMS:
        return {"error": "Неизвестная платформа. Можно: TikTok, YouTube, Instagram, VK"}
    n = len([a for a in all_accounts() if a["platform"] == platform]) + 1
    name = (name or "").strip() or f"{PLATFORM_NAMES[platform]} {n}"
    aid = new_id()
    q("INSERT INTO accounts (id, platform, name, handle, created, status, last_error, settings) "
      "VALUES (?,?,?,?,?,?,?,?)", aid, platform, name[:80], "", time.time(), "new", "", "{}")
    _changed()
    return _out(get_account(aid))


def clean_settings(patch: dict) -> dict | str:
    """Проверка типов. Возвращает очищенный патч или текст ошибки."""
    out = {}
    for k, v in (patch or {}).items():
        if k not in DEFAULTS:
            continue
        try:
            if k == "per_day":
                out[k] = max(1, min(50, int(v)))
            elif k == "min_gap_min":
                out[k] = max(0, min(1440, int(v)))
            elif k == "min_score":
                out[k] = float(v or 0)
            elif k in ("auto", "headless", "skip_mat"):
                out[k] = bool(v)
            elif k == "windows":
                ws = [v] if isinstance(v, str) else list(v or [])
                ws = [str(w).strip() for w in ws if str(w).strip()]
                bad = [w for w in ws if not parse_window(w)]
                if bad:
                    return f"Неверное окно времени: {bad[0]} (нужно вида 18:00-23:30)"
                out[k] = ws
            elif k == "source_ids":
                vs = [v] if isinstance(v, str) else list(v or [])
                out[k] = [str(x) for x in vs if str(x).strip()]
            else:
                out[k] = str(v if v is not None else "")
        except (TypeError, ValueError):
            return f"Неверное значение для «{k}»"
    return out


@safe()
def account_update(account_id: str, patch: dict) -> dict:
    acc = get_account(account_id)
    if not acc:
        return {"error": "Аккаунт не найден"}
    patch = dict(patch or {})
    fields = {}
    if "name" in patch:
        fields["name"] = (str(patch.pop("name") or "").strip() or acc["name"])[:80]
    if "handle" in patch:
        fields["handle"] = re.sub(r"\s+", "", str(patch.pop("handle") or "")).lstrip("@")[:100]
    sp = dict(patch.pop("settings", None) or {})
    sp.update({k: v for k, v in patch.items() if k in DEFAULTS})
    if sp:
        cleaned = clean_settings(sp)
        if isinstance(cleaned, str):
            return {"error": cleaned}
        s = dict(acc["settings"])
        s.update(cleaned)
        fields["settings"] = s
    if fields:
        set_account(account_id, **fields)
        _changed()
    return _out(get_account(account_id))


@safe()
def account_remove(account_id: str) -> dict:
    acc = get_account(account_id)
    if not acc:
        return {"error": "Аккаунт не найден"}
    from .post_ops import cancel_account_posts
    cancelled = cancel_account_posts(account_id)
    q("DELETE FROM accounts WHERE id=?", account_id)
    d = profile_dir(account_id)
    removed = True
    if d.exists():
        lk = lock_for(account_id)
        got = lk.acquire(timeout=5)
        try:
            shutil.rmtree(d, ignore_errors=True)
            removed = not d.exists()
        finally:
            if got:
                lk.release()
    _changed()
    out = {"ok": True, "cancelled": cancelled}
    if not removed:
        out["warning"] = "Папку профиля браузера не удалось удалить — закрой окно браузера"
    return out


# --- вход ------------------------------------------------------------------------------------------------
@safe()
def account_login(account_id: str) -> dict:
    acc = get_account(account_id)
    if not acc:
        return {"error": "Аккаунт не найден"}
    if account_id in _logging_in:
        return {"ok": True, "opening": True, "already": True}
    _logging_in.add(account_id)
    threading.Thread(target=_login_worker, args=(acc,), name=f"login-{account_id}", daemon=True).start()
    return {"ok": True, "opening": True}


def _login_worker(acc: dict) -> None:
    aid, platform = acc["id"], acc["platform"]
    lk = lock_for(aid)
    if not lk.acquire(timeout=30):
        set_account(aid, last_error="Браузер этого аккаунта занят публикацией — попробуй через минуту")
        _logging_in.discard(aid)
        _changed()
        return
    ok, handle, err = False, "", ""
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            ctx = browser.launch(pw, profile_dir(aid), headless=False)
            closed = threading.Event()
            ctx.on("close", lambda *_: closed.set())
            _changed()
            try:
                page = browser.page_of(ctx)
                try:
                    page.goto(browser.LOGIN[platform]["url"], wait_until="domcontentloaded", timeout=60000)
                except Exception:  # noqa: BLE001
                    log.info("login goto failed", exc_info=True)
                deadline = time.time() + LOGIN_TIMEOUT
                while not closed.is_set() and time.time() < deadline:
                    try:
                        if browser.logged_in(ctx, platform):
                            ok = True
                            break
                    except Exception:  # noqa: BLE001
                        break                                 # окно закрыли
                    time.sleep(2)
                if ok:
                    time.sleep(3)                             # дать сайту закончить редиректы
                    handle = browser.read_handle(ctx, platform)
                elif not closed.is_set():
                    err = "Вход не завершён за 10 минут"
                else:
                    err = "Окно входа закрыто до входа в аккаунт"
            finally:
                try:
                    ctx.close()
                except Exception:  # noqa: BLE001
                    pass
    except Exception as e:  # noqa: BLE001
        log.exception("login %s", aid)
        err = f"Не удалось открыть браузер: {str(e).splitlines()[0] if str(e) else type(e).__name__}"
    finally:
        lk.release()
        _logging_in.discard(aid)
    if not get_account(aid):
        return                                                # аккаунт удалили, пока шёл вход
    if ok:
        fields = {"status": "ok", "last_error": ""}
        if handle:
            fields["handle"] = handle
        set_account(aid, **fields)
    else:
        set_account(aid, status="login" if acc.get("status") in ("ok", "login") else acc.get("status") or "new",
                    last_error=err)
    _changed()


@safe()
def account_check(account_id: str) -> dict:
    """Быстрая проверка входа по кукам профиля (браузер без окна, без перехода на сайт)."""
    acc = get_account(account_id)
    if not acc:
        return {"error": "Аккаунт не найден"}
    if not profile_dir(account_id).exists():
        set_account(account_id, status="new" if acc["status"] == "new" else "login")
        _changed()
        return {"id": account_id, "status": get_account(account_id)["status"]}
    lk = lock_for(account_id)
    if not lk.acquire(blocking=False):
        return {"id": account_id, "status": acc["status"], "busy": True}
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            ctx = browser.launch(pw, profile_dir(account_id), headless=True)
            try:
                good = browser.logged_in(ctx, acc["platform"])
            finally:
                ctx.close()
    finally:
        lk.release()
    status = "ok" if good else "login"
    set_account(account_id, status=status, last_error="" if good else "Войди в аккаунт заново")
    _changed()
    return {"id": account_id, "status": status}
