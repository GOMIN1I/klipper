"""Посты: план публикаций, отмена/повтор, автоплан новых клипов."""
from __future__ import annotations

import logging
import random
import time
import zlib
from datetime import datetime

from .common import (ACTIVE, POST_STATUSES, TAKEN, account_row, clip_index, clip_title, find_clip, get_account, get_post, new_id, post_changed, q, safe, set_post)
from .planner import build_caption, limit_caption, plan_slots

log = logging.getLogger("klipper.publish.posts")


def _out(r, clips: dict | None = None, accs: dict | None = None) -> dict:
    d = dict(r)
    clip = (clips or {}).get(d["clip_file"]) if clips is not None else find_clip(d["clip_file"])
    d["title"] = clip_title(clip) if clip else ""
    d["thumb"] = (clip or {}).get("thumb", "")
    acc = (accs or {}).get(d["account_id"]) if accs is not None else get_account(d["account_id"])
    d["account_name"] = acc["name"] if acc else ""
    d["platform"] = acc["platform"] if acc else ""
    return d


@safe(default=list)
def posts(status=None, account_id: str | None = None, limit: int = 300) -> list[dict]:
    where, args = [], []
    if status:
        sts = [s.strip() for s in status.split(",")] if isinstance(status, str) else list(status)
        sts = [s for s in sts if s in POST_STATUSES]
        if sts:
            where.append(f"status IN ({','.join('?' * len(sts))})")
            args += sts
    if account_id:
        where.append("account_id=?")
        args.append(account_id)
    sql = "SELECT * FROM posts" + (" WHERE " + " AND ".join(where) if where else "") + \
          " ORDER BY created DESC, due DESC LIMIT ?"
    rows = q(sql, *args, int(limit or 300))
    clips = clip_index()
    accs = {r["id"]: account_row(r) for r in q("SELECT * FROM accounts")}
    return [_out(r, clips, accs) for r in rows]


def _taken_times(account_id: str) -> list[float]:
    since = time.time() - 2 * 86400
    return [r["due"] for r in q(f"SELECT due FROM posts WHERE account_id=? AND status IN ({','.join('?' * len(TAKEN))}) "
                                "AND due>=?", account_id, *TAKEN, since) if r["due"]]


def _exists(clip_file: str, account_id: str) -> bool:
    return bool(q(f"SELECT 1 FROM posts WHERE clip_file=? AND account_id=? AND status IN ({','.join('?' * len(TAKEN))})",
                  clip_file, account_id, *TAKEN))


def _rnd(account_id: str, now: float) -> random.Random:
    """Детерминированный «шум» на аккаунт и день: одинаковые расписания не совпадают до минуты."""
    day = datetime.fromtimestamp(now).strftime("%Y%m%d")
    return random.Random(zlib.crc32(f"{account_id}:{day}".encode()))


def schedule_clips(clips: list[dict], account_ids: list[str], when="auto", caption: str | None = None,
                   now: float | None = None, cfg_over: dict | None = None) -> dict:
    """То же, что schedule(), но с готовыми dict клипов (клип может ещё не лежать в истории).
    cfg_over — ритм на эту постановку поверх настроек аккаунта (per_day, windows, min_gap_min): так работают «Команды»."""
    now = now or time.time()
    planned, skipped = [], []
    for aid in account_ids:
        acc = get_account(aid)
        if not acc:
            skipped.append({"account_id": aid, "reason": "Аккаунт не найден"})
            continue
        if not acc["can_upload"]:
            skipped.append({"account_id": aid, "reason": f"{acc['platform_name']}: автопубликация пока не "
                                                         "поддерживается — загрузи вручную"})
            continue
        cfg = {**acc["settings"], **(cfg_over or {})}
        todo = []
        for c in clips:
            if not c.get("file"):
                continue
            if _exists(c["file"], aid):
                skipped.append({"account_id": aid, "clip_file": c["file"], "reason": "Уже запланирован или опубликован"})
            elif c["file"] not in [t["file"] for t in todo]:
                todo.append(c)
        if not todo:
            continue
        gap = max(60.0, float(cfg.get("min_gap_min") or 0) * 60)
        if when == "now":
            dues = [now] * len(todo)
        elif when == "auto" or when is None:
            dues = plan_slots(cfg, _taken_times(aid), len(todo), now, _rnd(aid, now))
        else:
            t0 = max(float(when), now)
            dues = [t0 + i * gap for i in range(len(todo))]
        for c, due in zip(todo, dues):
            cap = limit_caption(caption, acc["platform"]) if caption is not None else \
                build_caption(c, cfg.get("caption_tpl"), cfg.get("extra_tags") or "", acc["platform"])
            pid = new_id()
            t = time.time()
            q("INSERT INTO posts (id, clip_file, account_id, status, due, caption, file, url, error, tries, created, "
              "updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", pid, c["file"], aid, "planned", due, cap, "", "", "", 0, t, t)
            planned.append(pid)
            post_changed(pid, c["file"])
        for c in todo[len(dues):]:
            skipped.append({"account_id": aid, "clip_file": c["file"], "reason": "Нет свободных слотов в расписании"})
    if planned and when == "now":
        from .scheduler import wake
        wake()
    clips_map = {c["file"]: c for c in clips if c.get("file")}
    out = []
    for pid in planned:
        p = get_post(pid)
        out.append(_out(p, clips_map, None))
    return {"planned": len(planned), "posts": out, "skipped": skipped}


def _when(when):
    if when in (None, "auto", "now"):
        return when or "auto"
    if isinstance(when, str):
        try:
            return float(when)
        except ValueError:
            return None
    if isinstance(when, (int, float)):
        return float(when)
    return None


@safe()
def schedule(clip_files, account_ids, when="auto", caption: str | None = None) -> dict:
    if isinstance(clip_files, str):
        clip_files = [clip_files]
    if isinstance(account_ids, str):
        account_ids = [account_ids]
    w = _when(when)
    if w is None:
        return {"error": "Неверное время публикации"}
    if not clip_files or not account_ids:
        return {"error": "Выбери клипы и аккаунты"}
    clips = []
    for f in clip_files:
        c = find_clip(f)
        clips.append(c if c else {"file": f})
    return schedule_clips(clips, list(account_ids), w, caption)


@safe()
def auto_plan_new_clip(clip: dict) -> dict:
    if not clip or not clip.get("file"):
        return {"planned": 0, "posts": []}
    ids = []
    for r in q("SELECT * FROM accounts"):
        acc = account_row(r)
        s = acc["settings"]
        if not s.get("auto") or not acc["can_upload"] or acc["status"] == "error":
            continue
        src = s.get("source_ids") or []
        if src and clip.get("source_id") not in src:
            continue
        if float(clip.get("score") or 0) < float(s.get("min_score") or 0):
            continue
        if s.get("skip_mat") and clip.get("mat"):
            continue
        ids.append(acc["id"])
    if not ids:
        return {"planned": 0, "posts": []}
    return schedule_clips([clip], ids, "auto", None)


def _status_change(post_id: str, allowed: tuple, **fields) -> dict:
    p = get_post(post_id)
    if not p:
        return {"error": "Публикация не найдена"}
    if p["status"] not in allowed:
        return {"error": "Сейчас это сделать нельзя: публикация уже идёт или завершена"}
    set_post(post_id, **fields)
    post_changed(post_id, p["clip_file"])
    return _out(get_post(post_id))


@safe()
def cancel(post_id: str) -> dict:
    return _status_change(post_id, ("planned", "error"), status="cancelled")


@safe()
def retry(post_id: str) -> dict:
    p = get_post(post_id)
    if p and p["status"] in ("error", "cancelled") and _exists(p["clip_file"], p["account_id"]):
        return {"error": "Этот клип уже запланирован или опубликован в этом аккаунте"}
    out = _status_change(post_id, ("error", "cancelled"), status="planned", due=time.time(), tries=0, error="")
    if "error" not in out:
        from .scheduler import wake
        wake()
    return out


@safe()
def post_now(post_id: str) -> dict:
    p = get_post(post_id)
    if p and p["status"] in ("error", "cancelled") and _exists(p["clip_file"], p["account_id"]):
        return {"error": "Этот клип уже запланирован или опубликован в этом аккаунте"}
    out = _status_change(post_id, ("planned", "error", "cancelled"), status="planned", due=time.time(), error="")
    if "error" not in out:
        from .scheduler import wake, start_scheduler
        start_scheduler()
        wake()
    return out


@safe()
def remove_post(post_id: str) -> dict:
    p = get_post(post_id)
    if not p:
        return {"error": "Публикация не найдена"}
    if p["status"] in ("rendering", "uploading"):
        return {"error": "Публикация идёт прямо сейчас — дождись окончания"}
    q("DELETE FROM posts WHERE id=?", post_id)
    post_changed(post_id, p["clip_file"])
    return {"ok": True}


def cancel_account_posts(account_id: str) -> int:
    rows = q("SELECT id, clip_file FROM posts WHERE account_id=? AND status='planned'", account_id)
    for r in rows:
        set_post(r["id"], status="cancelled", error="Аккаунт удалён")
        post_changed(r["id"], r["clip_file"])
    return len(rows)


__all__ = ["posts", "schedule", "schedule_clips", "auto_plan_new_clip", "cancel", "retry", "post_now",
           "remove_post", "cancel_account_posts", "ACTIVE"]
