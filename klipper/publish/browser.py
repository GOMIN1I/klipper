"""Браузер для публикации: Playwright управляет уже установленным Chrome/Edge пользователя.

Профиль (куки, вход) у каждого аккаунта свой: DATA/profiles/<id>. Если ни Chrome, ни Edge нет —
один раз скачиваем Chromium от Playwright (~150 МБ) с понятным сообщением."""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from .. import IS_WIN
from .common import emit, notify

log = logging.getLogger("klipper.publish.browser")

ARGS = ["--disable-blink-features=AutomationControlled", "--no-first-run", "--no-default-browser-check",
        "--disable-features=Translate"]
_install_lock = threading.Lock()

# Признак входа: (имя куки, домен) — хватает любой из пар.
LOGIN = {
    "tiktok": {"url": "https://www.tiktok.com/login",
               "cookies": [("sessionid", "tiktok.com"), ("sessionid_ss", "tiktok.com")]},
    "youtube": {"url": "https://accounts.google.com/ServiceLogin?service=youtube&passive=true"
                       "&continue=https%3A%2F%2Fstudio.youtube.com%2F",
                "cookies": [("SAPISID", "youtube.com"), ("__Secure-3PSID", "youtube.com")]},
    "instagram": {"url": "https://www.instagram.com/accounts/login/",
                  "cookies": [("sessionid", "instagram.com")]},
    "vk": {"url": "https://vk.com/",
           "cookies": [("remixsid", "vk.com"), ("remixsid", "vkvideo.ru"), ("remixnsid", "vk.com")]},
}
LOGIN_URL_MARKERS = {"tiktok": ("/login",), "youtube": ("accounts.google.com", "ServiceLogin"),
                     "instagram": ("/accounts/login",), "vk": ("/login", "id.vk.com")}


def channels() -> list[str]:
    return ["msedge", "chrome"] if IS_WIN else ["chrome", "msedge"]


def _install_chromium() -> None:
    """Запасной путь: скачать Chromium Playwright, если системного Chrome/Edge нет."""
    with _install_lock:
        text = "Скачиваю браузер для публикации (~150 МБ), это один раз…"
        emit("publish_progress", text=text)
        notify(text)
        cmd = None
        env = dict(os.environ)
        try:
            from playwright._impl._driver import compute_driver_executable, get_driver_env
            drv = compute_driver_executable()
            cmd = [*drv] if isinstance(drv, (tuple, list)) else [str(drv)]
            env.update(get_driver_env())
        except Exception:  # noqa: BLE001
            cmd = [sys.executable, "-m", "playwright"]
        r = subprocess.run([*map(str, cmd), "install", "chromium"], env=env, capture_output=True, text=True,
                           timeout=1800, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise RuntimeError("Не удалось скачать браузер: " + (r.stderr or r.stdout or "")[-300:])
        emit("publish_progress", text="Браузер для публикации готов")


def launch(pw, profile: Path, headless: bool = True):
    """Постоянный контекст с профилем аккаунта. Сначала канал, которым профиль уже открывали."""
    profile = Path(profile)
    profile.mkdir(parents=True, exist_ok=True)
    mark = profile / ".klipper_channel"
    order = channels()
    try:
        prev = mark.read_text(encoding="utf-8").strip()
        if prev in order:
            order = [prev] + [c for c in order if c != prev]
    except OSError:
        pass
    kw = dict(headless=headless, args=ARGS, ignore_default_args=["--enable-automation"], locale="ru-RU",
              viewport={"width": 1366, "height": 860}, accept_downloads=False)
    errors = []
    for ch in order:
        try:
            ctx = pw.chromium.launch_persistent_context(str(profile), channel=ch, **kw)
            try:
                mark.write_text(ch, encoding="utf-8")
            except OSError:
                pass
            return ctx
        except Exception as e:  # noqa: BLE001
            errors.append(f"{ch}: {str(e).splitlines()[0] if str(e) else type(e).__name__}")
    log.info("system browsers unavailable: %s", "; ".join(errors))
    try:
        return pw.chromium.launch_persistent_context(str(profile), **kw)
    except Exception as e:  # noqa: BLE001
        if "Executable doesn't exist" not in str(e) and "playwright install" not in str(e):
            raise
    _install_chromium()
    ctx = pw.chromium.launch_persistent_context(str(profile), **kw)
    try:
        mark.write_text("chromium", encoding="utf-8")
    except OSError:
        pass
    return ctx


def has_login_cookie(cookies: list[dict], platform: str, now: float | None = None) -> bool:
    now = now or time.time()
    want = LOGIN.get(platform, {}).get("cookies", [])
    for c in cookies:
        exp = c.get("expires", -1)
        if not c.get("value") or (exp not in (-1, None) and 0 < exp < now):
            continue
        dom = (c.get("domain") or "").lstrip(".")
        for name, host in want:
            if c.get("name") == name and (dom == host or dom.endswith("." + host)):
                return True
    return False


def logged_in(ctx, platform: str) -> bool:
    return has_login_cookie(ctx.cookies(), platform)


def is_login_url(url: str, platform: str) -> bool:
    return any(m in (url or "") for m in LOGIN_URL_MARKERS.get(platform, ()))


def page_of(ctx):
    return ctx.pages[0] if ctx.pages else ctx.new_page()


# --- имя аккаунта после входа ---------------------------------------------------------------------------
def read_handle(ctx, platform: str) -> str:
    try:
        page = page_of(ctx)
        fn = {"tiktok": _handle_tiktok, "youtube": _handle_youtube, "instagram": _handle_instagram,
              "vk": _handle_vk}.get(platform)
        return (fn(page) or "").lstrip("@").strip() if fn else ""
    except Exception:  # noqa: BLE001
        log.info("read_handle %s failed", platform, exc_info=True)
        return ""


def _fetch_json(page, url: str, headers: dict | None = None):
    return page.evaluate("""async ([u, h]) => { try { const r = await fetch(u, {credentials: 'include', headers: h});
        return await r.json(); } catch (e) { return null; } }""", [url, headers or {}])


def _handle_tiktok(page) -> str:
    if "tiktok.com" not in page.url:
        page.goto("https://www.tiktok.com/", wait_until="domcontentloaded", timeout=60000)
    j = _fetch_json(page, "https://www.tiktok.com/passport/web/account/info/?aid=1459") or {}
    name = ((j.get("data") or {}).get("username") or "") if isinstance(j, dict) else ""
    if name:
        return name
    page.goto("https://www.tiktok.com/profile", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(3000)
    m = re.search(r"tiktok\.com/@([^/?#]+)", page.url)
    return m.group(1) if m else ""


def _handle_youtube(page) -> str:
    page.goto("https://studio.youtube.com/", wait_until="domcontentloaded", timeout=90000)
    for _ in range(20):
        m = re.search(r"/channel/(UC[\w-]{22})", page.url)
        if m:
            break
        page.wait_for_timeout(1000)
    else:
        return ""
    cid = m.group(1)
    try:
        page.goto(f"https://www.youtube.com/channel/{cid}", wait_until="domcontentloaded", timeout=60000)
        v = page.evaluate("() => (window.ytInitialData && ytInitialData.metadata && "
                          "ytInitialData.metadata.channelMetadataRenderer || {}).vanityChannelUrl || ''")
        h = re.search(r"/@([^/?#]+)", v or "")
        if h:
            return h.group(1)
    except Exception:  # noqa: BLE001
        pass
    return cid


def _handle_instagram(page) -> str:
    if "instagram.com" not in page.url:
        page.goto("https://www.instagram.com/", wait_until="domcontentloaded", timeout=60000)
    j = _fetch_json(page, "https://www.instagram.com/api/v1/accounts/current_user/?edit=true",
                    {"X-IG-App-ID": "936619743392459"}) or {}
    return ((j.get("user") or {}).get("username") or "") if isinstance(j, dict) else ""


def _handle_vk(page) -> str:
    if "vk.com" not in page.url:
        page.goto("https://vk.com/feed", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(2000)
    uid = page.evaluate("() => (window.vk && (window.vk.id || window.vk.uid)) || 0")
    return f"id{uid}" if uid else ""
