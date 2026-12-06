"""Загрузчики по платформам: Playwright (sync) в обычном браузере пользователя, без официальных API.

BETA = {"instagram", "vk"} — Instagram работает «как получится» (вёрстка часто меняется),
VK Клипы — пока только вход в аккаунт, загрузка вручную.

Каждая платформа — одна функция upload_<platform>(page, file, caption, title) -> url ("" если
точная ссылка неизвестна) и словарь SELECTORS[<platform>]: если сайт поменял вёрстку, правьте селекторы.
После нажатия финальной кнопки «Опубликовать» вызывается mark_published_clicked(): с этого момента
любая ошибка считается «неизвестно, опубликовано или нет» — такой пост не повторяется автоматически,
чтобы не выложить ролик дважды.
"""
from __future__ import annotations

import logging
import random
import re
import threading
import time

from .common import BETA, NO_UPLOAD  # noqa: F401  (BETA реэкспортируется отсюда по договорённости)

log = logging.getLogger("klipper.publish.upload")


class UploadError(Exception):
    """Ошибка до публикации — можно повторить позже."""


class NotLoggedIn(UploadError):
    """Сессия слетела — нужно войти заново."""


class Unsupported(UploadError):
    """Платформа пока не умеет загрузку — не повторять."""


class Uncertain(UploadError):
    """Ошибка после нажатия «Опубликовать» — не повторять автоматически."""


_state = threading.local()


def mark_published_clicked() -> None:
    _state.clicked = True


def reset_clicked() -> None:
    _state.clicked = False


def published_clicked() -> bool:
    return bool(getattr(_state, "clicked", False))


SELECTORS: dict[str, dict] = {
    "tiktok": {
        "url": "https://www.tiktok.com/tiktokstudio/upload?lang=ru",
        "file_input": ["input[type=file][accept*='video']", "input[type=file]"],
        "caption": ["div.public-DraftEditor-content[contenteditable=true]",
                    "div[contenteditable=true][role=combobox]", ".caption-editor [contenteditable=true]",
                    "div[contenteditable=true]"],
        "uploaded": ["text=/Загружено|Uploaded/", "[data-e2e='upload_status_container'] :text-matches('Загружено|Uploaded')"],
        "uploading": ["text=/Загрузка\\s*\\d+%|Uploading\\s*\\d+%/", "[role=progressbar]"],
        "dismiss": [# окно «Включить автоматическую проверку контента?» перекрывает кнопку публикации. «Отмена» только
                    # внутри него: на странице есть и кнопка отмены самой загрузки (она открывает «Отменить загрузку?»)
                    "div[role=dialog]:has-text('проверку контента') button:has-text('Отмена')",
                    "div[role=dialog]:has-text('content check') button:has-text('Not now')",
                    # если окно «Отменить загрузку?» всё же открылось — отвечаем «Нет», загрузка продолжается
                    "div[role=dialog]:has-text('Отменить загрузку') button:has-text('Нет')",
                    "div[role=dialog]:has-text('Cancel upload') button:has-text('No')",
                    "button:has-text('Понятно')", "button:has-text('Got it')", "button:has-text('ОК')",
                    "div[role=dialog] button:has-text('OK')"],
        "post": ["button[data-e2e='post_video_button']", "button:has-text('Опубликовать')", "button:has-text('Post')"],
        "post_now": ["button:has-text('Опубликовать сейчас')", "button:has-text('Post now')",
                     "div[role=dialog] button:has-text('Опубликовать')"],
        "success": ["text=/Ваше видео опубликовано|Видео опубликовано|Ваше видео загружено|Your video has been uploaded|"
                    "Video published|Your video is being uploaded|Видео публикуется/i"],
        "success_url": ["tiktokstudio/content", "/manage"],
        "error": ["text=/Не удалось загрузить|Upload failed|Couldn't upload|слишком много публикаций|too many/i"],
    },
    "youtube": {
        "url": "https://www.youtube.com/upload",
        "studio": "https://studio.youtube.com/",
        "create": ["#create-icon", "ytcp-button#create-icon", "button[aria-label='Создать']",
                   "button[aria-label='Create']"],
        "upload_item": ["#text-item-0", "tp-yt-paper-item:has-text('Добавить видео')",
                        "tp-yt-paper-item:has-text('Upload videos')"],
        "file_input": ["ytcp-uploads-dialog input[type=file]", "input[type=file][name=Filedata]", "input[type=file]"],
        "title": ["#title-textarea #textbox", "ytcp-social-suggestions-textbox#title-textarea #textbox"],
        "description": ["#description-textarea #textbox",
                        "ytcp-social-suggestions-textbox#description-textarea #textbox"],
        "not_for_kids": ["tp-yt-paper-radio-button[name='VIDEO_MADE_FOR_KIDS_NOT_MFK']",
                         "tp-yt-paper-radio-button:has-text('Нет, это видео не для детей')",
                         "tp-yt-paper-radio-button:has-text(\"No, it's not made for kids\")"],
        "next": ["#next-button:not([disabled])", "ytcp-button#next-button"],
        "public": ["tp-yt-paper-radio-button[name='PUBLIC']"],
        "done": ["#done-button"],
        "link": ["a.style-scope.ytcp-video-info", "ytcp-video-info a[href*='youtu']"],
        "publish_anyway": ["ytcp-prechecks-warning-dialog #primary-action-button",
                           "ytcp-button:has-text('Всё равно опубликовать')", "ytcp-button:has-text('Publish anyway')"],
        "published_dialog": ["ytcp-video-share-dialog", "ytcp-uploads-still-processing-dialog",
                             "text=/Видео опубликовано|Video published/"],
        "close": ["ytcp-video-share-dialog #close-button", "ytcp-uploads-still-processing-dialog #close-button",
                  "#close-button"],
        "error": ["text=/Превышен дневной лимит|Daily upload limit reached|Не удалось обработать|Processing abandoned/"],
        # полоса прогресса внизу окна загрузки: «Загрузка… 70 %», «Uploading 70% … left»
        "progress": ["ytcp-video-upload-progress", "ytcp-uploads-dialog .progress-label"],
    },
    "instagram": {
        "url": "https://www.instagram.com/",
        "create": ["svg[aria-label='Новая публикация']", "svg[aria-label='New post']",
                   "a:has(svg[aria-label='Новая публикация'])", "a:has(svg[aria-label='New post'])",
                   "[aria-label='Создать']", "[aria-label='Create']", "span:text-is('Создать')", "span:text-is('Create')"],
        "post_item": ["a:has-text('Публикация')", "a:has-text('Post')", "span:text-is('Публикация')",
                      "span:text-is('Post')"],
        "file_input": ["form[enctype='multipart/form-data'] input[type=file]", "input[type=file][accept*='video']",
                       "input[type=file]"],
        "ok": ["button:text-is('OK')", "button:text-is('ОК')"],
        "crop": ["svg[aria-label='Выбрать размер и обрезать']", "svg[aria-label='Select crop']",
                 "button:has(svg[aria-label='Выбрать размер и обрезать'])", "button:has(svg[aria-label='Select crop'])"],
        "crop_original": ["div[role=button]:has-text('Оригинал')", "div[role=button]:has-text('Original')",
                          "span:text-is('Оригинал')", "span:text-is('Original')"],
        "next": ["div[role=dialog] div[role=button]:text-is('Далее')", "div[role=dialog] div[role=button]:text-is('Next')",
                 "div[role=button]:text-is('Далее')", "div[role=button]:text-is('Next')",
                 "button:text-is('Далее')", "button:text-is('Next')"],
        "caption": ["div[role=textbox][aria-label*='подпись' i]", "div[role=textbox][aria-label*='caption' i]",
                    "div[role=dialog] div[contenteditable=true]"],
        "share": ["div[role=dialog] div[role=button]:text-is('Поделиться')",
                  "div[role=dialog] div[role=button]:text-is('Share')",
                  "div[role=button]:text-is('Поделиться')", "div[role=button]:text-is('Share')"],
        "success": ["text=/Видео Reels опубликовано|Ваше видео Reels опубликовано|Публикация опубликована|"
                    "Ваша публикация опубликована|Your reel has been shared|Your post has been shared|Reel shared/i",
                    "img[alt*='галочка' i]", "img[alt*='checkmark' i]"],
        "error": ["text=/Не удалось опубликовать|couldn't be shared|Something went wrong|Что-то пошло не так/i"],
    },
    "vk": {
        "url": "https://vk.com/clips",
    },
}


# --- мелкие помощники ---------------------------------------------------------------------------------
def pause(a: float = 0.4, b: float = 1.3) -> None:
    time.sleep(random.uniform(a, b))


def find(page, sels: list[str], timeout: float = 15000, visible: bool = True):
    """Первый подходящий элемент по списку селекторов (ждём до timeout мс) или None."""
    deadline = time.time() + timeout / 1000
    while True:
        for s in sels:
            try:
                loc = page.locator(s).first
                if (loc.is_visible() if visible else loc.count() > 0):
                    return loc
            except Exception:  # noqa: BLE001
                pass
        if time.time() >= deadline:
            return None
        page.wait_for_timeout(400)


def need(page, sels: list[str], what: str, timeout: float = 30000, visible: bool = True):
    loc = find(page, sels, timeout, visible)
    if loc is None:
        raise UploadError(f"Не нашёл на странице: {what}. Возможно, сайт поменял вёрстку")
    return loc


def click_any(page, sels: list[str], timeout: float = 2500) -> bool:
    loc = find(page, sels, timeout)
    if loc is None:
        return False
    try:
        loc.scroll_into_view_if_needed(timeout=5000)
        pause(0.2, 0.6)
        loc.click(timeout=10000)
        return True
    except Exception:  # noqa: BLE001
        return False


def dismiss_all(page, sels: list[str]) -> bool:
    """Пробует каждую кнопку закрытия по очереди (первая видимая может быть закрыта модальным окном)."""
    hit = False
    for s in sels:
        try:
            loc = page.locator(s).first
            if loc.is_visible():
                loc.click(timeout=2500)
                hit = True
                pause(0.3, 0.7)
        except Exception:  # noqa: BLE001
            continue
    return hit


def tiktok_uncheck_quick_check(page) -> None:
    """В окне «Включить автоматическую проверку контента?» снимаем галочку «Быстрая проверка контента»."""
    try:
        lab = page.get_by_text("Быстрая проверка контента", exact=False).first
        if not lab.is_visible():
            return
        box = lab.locator("xpath=ancestor-or-self::*[.//input[@type='checkbox']][1]//input[@type='checkbox']").first
        try:
            if box.count() and not box.is_checked():
                return
        except Exception:  # noqa: BLE001
            pass
        lab.click(timeout=2500)
        pause(0.3, 0.6)
    except Exception:  # noqa: BLE001
        pass


def enabled(loc) -> bool:
    try:
        if not loc.is_enabled():
            return False
        for attr in ("aria-disabled", "data-disabled", "disabled"):
            v = loc.get_attribute(attr)
            if v is not None and v != "false":
                return False
        return True
    except Exception:  # noqa: BLE001
        return False


def check_error(page, sels: list[str]) -> None:
    loc = find(page, sels, timeout=0)
    if loc is not None:
        try:
            txt = loc.inner_text(timeout=2000).strip()
        except Exception:  # noqa: BLE001
            txt = ""
        raise UploadError(f"Сайт сообщил об ошибке: {txt[:200] or 'без текста'}")


def type_text(page, text: str, hashtag_escape: bool = True) -> None:
    """Печатаем по-человечески. После хэштега — Escape, чтобы закрыть всплывающие подсказки."""
    lines = text.split("\n")
    for li, line in enumerate(lines):
        if li:
            page.keyboard.press("Enter")
        for ti, tok in enumerate(re.split(r"(\s+)", line)):
            if not tok:
                continue
            page.keyboard.type(tok, delay=random.randint(15, 45))
            if hashtag_escape and tok.startswith(("#", "@")):
                page.wait_for_timeout(random.randint(500, 900))
                page.keyboard.press("Escape")


def clear_editable(page, loc) -> None:
    loc.click()
    pause(0.2, 0.5)
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.press("Backspace")
    pause(0.2, 0.5)


def login_guard(page, platform: str) -> None:
    from .browser import is_login_url
    if is_login_url(page.url, platform):
        raise NotLoggedIn("Войди в аккаунт заново")


# --- TikTok --------------------------------------------------------------------------------------------
def upload_tiktok(page, file: str, caption: str, title: str) -> str:
    S = SELECTORS["tiktok"]
    page.goto(S["url"], wait_until="domcontentloaded", timeout=90000)
    pause(2, 4)
    login_guard(page, "tiktok")
    inp = need(page, S["file_input"], "поле выбора файла", timeout=60000, visible=False)
    inp.set_input_files(file)
    pause(2, 3)
    # Ждём окончания загрузки: кнопка «Опубликовать» активна и нет процентов загрузки.
    deadline = time.time() + 15 * 60
    stable = 0
    while True:
        check_error(page, S["error"])
        tiktok_uncheck_quick_check(page)
        dismiss_all(page, S["dismiss"])
        btn = find(page, S["post"], timeout=0)
        busy = find(page, S["uploading"], timeout=0) is not None
        done = find(page, S["uploaded"], timeout=0) is not None
        if btn is not None and enabled(btn) and (done or not busy):
            stable += 1
            if stable >= 3:
                break
        else:
            stable = 0
        if time.time() > deadline:
            raise UploadError("TikTok слишком долго обрабатывает видео (15 мин)")
        page.wait_for_timeout(2000)
    ed = need(page, S["caption"], "поле описания")
    clear_editable(page, ed)
    type_text(page, caption)
    pause(0.8, 1.6)
    page.keyboard.press("Escape")
    tiktok_uncheck_quick_check(page)
    dismiss_all(page, S["dismiss"])
    btn = need(page, S["post"], "кнопку «Опубликовать»")
    btn.scroll_into_view_if_needed(timeout=10000)
    pause(1, 2)
    # Любое неожиданное окно сверху мешает клику: закрываем всё известное и Escape, пробуем снова,
    # в последний раз кликаем принудительно.
    for attempt in range(3):
        try:
            btn.click(timeout=8000, force=(attempt == 2))
            break
        except Exception:  # noqa: BLE001
            if attempt == 2:
                raise
            tiktok_uncheck_quick_check(page)
            dismiss_all(page, S["dismiss"])
            page.keyboard.press("Escape")
            pause(0.5, 1)
            btn = need(page, S["post"], "кнопку «Опубликовать»")
    mark_published_clicked()
    deadline = time.time() + 180
    while time.time() < deadline:
        tiktok_uncheck_quick_check(page)
        dismiss_all(page, S["dismiss"])
        if click_any(page, S["post_now"], timeout=0):
            pause(1, 2)
        if any(m in page.url for m in S["success_url"]) or find(page, S["success"], timeout=0) is not None:
            return ""
        check_error(page, S["error"])
        page.wait_for_timeout(1500)
    raise Uncertain("TikTok не подтвердил публикацию — проверь профиль, прежде чем повторять")


# --- YouTube Shorts ------------------------------------------------------------------------------------
def skip_yt_gate(page) -> None:
    """YouTube иногда показывает заглушку «неподдерживаемый браузер» — жмём «Skip to YouTube Studio»."""
    click_any(page, ["text=/SKIP TO YOUTUBE STUDIO|Перейти в YouTube Studio|ПРОПУСТИТЬ/i"], timeout=4000)
    pause(1, 2)


_YT_UPLOADING = re.compile(r"(Загрузка|Uploading)[^\n]*?\d+\s*%|осталось|left", re.I)


def yt_still_uploading(page) -> bool:
    """True, пока файл ещё передаётся на YouTube. Кнопка «Опубликовать» активна уже на 70%, но если закрыть
    браузер до конца загрузки, в Studio останется «призрак» «Uploading 70%» и видео не выйдет."""
    el = find(page, SELECTORS["youtube"]["progress"], timeout=0)
    if el is None:
        return False
    try:
        return bool(_YT_UPLOADING.search(el.inner_text() or ""))
    except Exception:  # noqa: BLE001
        return False


def upload_youtube(page, file: str, caption: str, title: str) -> str:
    S = SELECTORS["youtube"]
    from .planner import split_title
    title, description = split_title(caption, "youtube", title)
    page.goto(S["url"], wait_until="domcontentloaded", timeout=90000)
    pause(2, 4)
    skip_yt_gate(page)
    login_guard(page, "youtube")
    inp = find(page, S["file_input"], timeout=20000, visible=False)
    if inp is None:
        page.goto(S["studio"], wait_until="domcontentloaded", timeout=90000)
        skip_yt_gate(page)
        login_guard(page, "youtube")
        need(page, S["create"], "кнопку «Создать»").click()
        pause()
        need(page, S["upload_item"], "пункт «Добавить видео»").click()
        inp = need(page, S["file_input"], "поле выбора файла", visible=False)
    inp.set_input_files(file)
    tb = need(page, S["title"], "поле названия", timeout=180000)
    pause(2, 3)
    check_error(page, S["error"])
    clear_editable(page, tb)
    type_text(page, title, hashtag_escape=False)
    pause()
    if description:
        db = need(page, S["description"], "поле описания")
        clear_editable(page, db)
        # Escape после хэштега здесь нельзя: в YouTube Studio он закрывает всё окно загрузки (остаётся черновик)
        type_text(page, description, hashtag_escape=False)
        pause()
    kids = need(page, S["not_for_kids"], "выбор «Не для детей»")
    kids.scroll_into_view_if_needed(timeout=10000)
    kids.click()
    pause()
    for i in range(3):
        nb = need(page, S["next"], "кнопку «Далее»")
        for _ in range(60):
            if enabled(nb):
                break
            page.wait_for_timeout(1000)
        nb.click()
        pause(1.2, 2.2)
    need(page, S["public"], "выбор «Открытый доступ»").click()
    pause()
    url = ""
    link = find(page, S["link"], timeout=30000)
    if link is not None:
        url = (link.get_attribute("href") or link.inner_text() or "").strip()
    deadline = time.time() + 20 * 60
    done = need(page, S["done"], "кнопку «Опубликовать»")
    while not enabled(done):
        check_error(page, S["error"])
        if time.time() > deadline:
            raise UploadError("YouTube слишком долго загружает видео (20 мин)")
        page.wait_for_timeout(3000)
    # Дождаться конца передачи файла: стабильно 3 проверки подряд без полосы загрузки
    calm = 0
    while calm < 3:
        check_error(page, S["error"])
        calm = 0 if yt_still_uploading(page) else calm + 1
        if time.time() > deadline:
            raise UploadError("YouTube слишком долго загружает видео (20 мин)")
        page.wait_for_timeout(2000)
    pause(1, 2)
    done.click()
    mark_published_clicked()
    deadline = time.time() + 120
    while time.time() < deadline:
        click_any(page, S["publish_anyway"], timeout=0)
        if find(page, S["published_dialog"], timeout=0) is not None:
            if not url:
                link = find(page, ["ytcp-video-share-dialog a[href*='youtu']", "a[href*='youtu.be']"], timeout=2000)
                if link is not None:
                    url = (link.get_attribute("href") or "").strip()
            click_any(page, S["close"], timeout=2000)
            return url
        if find(page, ["ytcp-uploads-dialog"], timeout=0) is None:
            return url
        page.wait_for_timeout(1500)
    if url:
        return url
    raise Uncertain("YouTube не подтвердил публикацию — проверь канал, прежде чем повторять")


# --- Instagram Reels (бета) ----------------------------------------------------------------------------
def upload_instagram(page, file: str, caption: str, title: str) -> str:
    S = SELECTORS["instagram"]
    page.goto(S["url"], wait_until="domcontentloaded", timeout=90000)
    pause(2, 4)
    login_guard(page, "instagram")
    for txt in ("Не сейчас", "Not now"):          # «включить уведомления?» и т.п.
        click_any(page, [f"button:text-is('{txt}')", f"div[role=button]:text-is('{txt}')"], timeout=1500)
    need(page, S["create"], "кнопку «Создать»").click()
    pause()
    click_any(page, S["post_item"], timeout=3000)
    inp = need(page, S["file_input"], "поле выбора файла", visible=False)
    inp.set_input_files(file)
    pause(3, 5)
    click_any(page, S["ok"], timeout=5000)        # «Видео теперь публикуются как Reels»
    if click_any(page, S["crop"], timeout=10000):
        pause()
        click_any(page, S["crop_original"], timeout=5000)
        pause()
    for step in ("обрезка", "редактирование"):
        if not click_any(page, S["next"], timeout=30000):
            raise UploadError(f"Не нашёл кнопку «Далее» (шаг: {step})")
        pause(2, 3)
    ed = need(page, S["caption"], "поле подписи")
    clear_editable(page, ed)
    type_text(page, caption)
    pause(1, 2)
    sh = need(page, S["share"], "кнопку «Поделиться»")
    sh.click()
    mark_published_clicked()
    deadline = time.time() + 6 * 60
    while time.time() < deadline:
        if find(page, S["success"], timeout=0) is not None:
            return ""
        check_error(page, S["error"])
        page.wait_for_timeout(2000)
    raise Uncertain("Instagram не подтвердил публикацию — проверь профиль, прежде чем повторять")


# --- VK Клипы (бета: только вход) -------------------------------------------------------------------------
def upload_vk(page, file: str, caption: str, title: str) -> str:
    raise Unsupported("VK Клипы: автопубликация пока не поддерживается — загрузи вручную")


UPLOADERS = {"tiktok": upload_tiktok, "youtube": upload_youtube, "instagram": upload_instagram, "vk": upload_vk}
