"""Общее для публикации: таблицы accounts/posts, константы платформ, события, «не падать наружу»."""
from __future__ import annotations

import functools
import json
import logging
import threading
import time
import uuid
from pathlib import Path

from .. import paths
from ..store import get as store

log = logging.getLogger("klipper.publish")

PLATFORMS = ("tiktok", "youtube", "instagram", "vk")
PLATFORM_NAMES = {"tiktok": "TikTok", "youtube": "YouTube Shorts", "instagram": "Instagram Reels", "vk": "VK Клипы"}
BETA = {"instagram", "vk"}          # работают «как получится»: сайты часто меняют вёрстку
NO_UPLOAD = {"vk"}                  # пока только вход; загрузка — вручную

ACTIVE = ("planned", "rendering", "uploading")          # ещё в работе
TAKEN = ACTIVE + ("done",)                               # занимают слот / уже опубликованы
POST_STATUSES = ("planned", "rendering", "uploading", "done", "error", "cancelled")
ACCOUNT_STATUSES = ("new", "ok", "login", "error")

DEFAULTS = {"per_day": 3, "windows": ["11:00-14:00", "18:00-23:30"], "min_gap_min": 90, "auto": False,
            "source_ids": [], "uniq": "medium", "caption_tpl": "{title}\n\n{hashtags}", "extra_tags": "",
            "headless": True, "skip_mat": False, "min_score": 0}

MAX_TRIES = 3
RETRY_DELAY = 600

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (id TEXT PRIMARY KEY, platform TEXT, name TEXT, handle TEXT, created REAL,
  status TEXT, last_error TEXT, settings TEXT);
CREATE TABLE IF NOT EXISTS posts (id TEXT PRIMARY KEY, clip_file TEXT, account_id TEXT, status TEXT, due REAL,
  caption TEXT, file TEXT, url TEXT, error TEXT, tries INTEGER DEFAULT 0, created REAL, updated REAL);
CREATE INDEX IF NOT EXISTS posts_status_due ON posts (status, due);
CREATE INDEX IF NOT EXISTS posts_account ON posts (account_id);
CREATE INDEX IF NOT EXISTS posts_clip ON posts (clip_file);
"""

_schema_lock = threading.Lock()


def db():
    """store() с гарантированно созданными таблицами публикации (создаются при первом обращении)."""
    st = store()
    if not getattr(st, "_publish_ready", False):
        with _schema_lock:
            if not getattr(st, "_publish_ready", False):
                from ..store import _lock
                with _lock:
                    st.db.executescript(SCHEMA)
                st._publish_ready = True
    return st


def q(sql: str, *args):
    return db().q(sql, *args)


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def profiles_root() -> Path:
    return Path(paths.DATA) / "profiles"


def profile_dir(account_id: str) -> Path:
    return profiles_root() / account_id


def errors_dir() -> Path:
    d = Path(paths.DATA) / "publish_errors"
    d.mkdir(parents=True, exist_ok=True)
    return d


def emit(kind: str, **data) -> None:
    try:
        from .. import events
        events.emit(kind, **data)
    except Exception:  # noqa: BLE001
        log.debug("emit %s failed", kind, exc_info=True)


def notify(text: str, title: str = "Клиппер") -> None:
    try:
        from .. import osutil
        osutil.notify(title, text)
    except Exception:  # noqa: BLE001
        log.debug("notify failed", exc_info=True)


def safe(default=None):
    """Публичные функции не бросают исключений: ошибка → {"error": "..."} (или default для списков)."""
    def deco(fn):
        @functools.wraps(fn)
        def wrap(*a, **kw):
            try:
                return fn(*a, **kw)
            except Exception as e:  # noqa: BLE001
                log.exception("publish.%s", fn.__name__)
                if default is not None:
                    return default() if callable(default) else default
                return {"error": f"Ошибка: {e}"}
        return wrap
    return deco


# --- строки таблиц → dict --------------------------------------------------------------------------
def merged_settings(raw) -> dict:
    s = dict(DEFAULTS)
    try:
        s.update(json.loads(raw) if isinstance(raw, str) else (raw or {}))
    except ValueError:
        pass
    s["windows"] = list(s.get("windows") or [])
    s["source_ids"] = list(s.get("source_ids") or [])
    return s


def profile_url(platform: str, handle: str) -> str:
    h = (handle or "").lstrip("@").strip()
    if not h:
        return ""
    if platform == "tiktok":
        return f"https://www.tiktok.com/@{h}"
    if platform == "youtube":
        return f"https://www.youtube.com/channel/{h}" if h.startswith("UC") and len(h) == 24 \
            else f"https://www.youtube.com/@{h}/shorts"
    if platform == "instagram":
        return f"https://www.instagram.com/{h}/"
    if platform == "vk":
        return f"https://vk.com/{h}"
    return ""


def account_row(r) -> dict:
    d = dict(r)
    d["settings"] = merged_settings(d.get("settings"))
    p = d.get("platform", "")
    d["platform_name"] = PLATFORM_NAMES.get(p, p)
    d["beta"] = p in BETA
    d["can_upload"] = p not in NO_UPLOAD
    d["profile_url"] = profile_url(p, d.get("handle") or "")
    return d


def get_account(account_id: str) -> dict | None:
    r = q("SELECT * FROM accounts WHERE id=?", account_id)
    return account_row(r[0]) if r else None


def all_accounts() -> list[dict]:
    return [account_row(r) for r in q("SELECT * FROM accounts ORDER BY created")]


def set_account(account_id: str, **fields) -> None:
    if "settings" in fields and not isinstance(fields["settings"], str):
        fields["settings"] = json.dumps(fields["settings"], ensure_ascii=False)
    cols = ", ".join(f"{k}=?" for k in fields)
    q(f"UPDATE accounts SET {cols} WHERE id=?", *fields.values(), account_id)


def get_post(post_id: str) -> dict | None:
    r = q("SELECT * FROM posts WHERE id=?", post_id)
    return dict(r[0]) if r else None


def set_post(post_id: str, **fields) -> None:
    fields["updated"] = time.time()
    cols = ", ".join(f"{k}=?" for k in fields)
    q(f"UPDATE posts SET {cols} WHERE id=?", *fields.values(), post_id)


def clip_index() -> dict[str, dict]:
    """file → clip по всей истории нарезок (один проход вместо find_clip на каждый пост)."""
    out: dict[str, dict] = {}
    try:
        for cut in store().cuts(limit=500):
            for c in cut.get("clips") or []:
                if c.get("file"):
                    out.setdefault(c["file"], c)
    except Exception:  # noqa: BLE001
        log.debug("clip_index failed", exc_info=True)
    return out


def find_clip(file: str) -> dict | None:
    try:
        hit = store().find_clip(file)
    except Exception:  # noqa: BLE001
        hit = None
    return hit[1] if hit else None


def clip_title(clip: dict | None) -> str:
    if not clip:
        return ""
    m = clip.get("meta") or {}
    return m.get("title") or clip.get("title") or clip.get("src_title") or Path(clip.get("file", "")).stem


def sync_clip(clip_file: str) -> None:
    """Сводка на клипе для библиотеки: «опубликовано в 2 из 3»."""
    try:
        rows = q("SELECT p.*, a.platform AS platform, a.name AS account_name FROM posts p "
                 "LEFT JOIN accounts a ON a.id=p.account_id WHERE p.clip_file=? AND p.status!='cancelled' "
                 "ORDER BY p.due", clip_file)
        summary = [{"post_id": r["id"], "account_id": r["account_id"], "account": r["account_name"] or "",
                    "platform": r["platform"] or "", "status": r["status"], "url": r["url"] or "",
                    "when": r["due"]} for r in rows]
        store().update_clip(clip_file, posts=summary)
    except Exception:  # noqa: BLE001
        log.debug("sync_clip failed", exc_info=True)


def post_changed(post_id: str, clip_file: str | None = None) -> None:
    if clip_file is None:
        p = get_post(post_id)
        clip_file = p["clip_file"] if p else None
    if clip_file:
        sync_clip(clip_file)
    emit("posts", changed=post_id)
