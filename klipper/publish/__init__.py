"""Аккаунты соцсетей и публикация по расписанию — бесплатно, без официальных API и ключей.

Публикует Playwright через установленный у пользователя Chrome/Edge с отдельным профилем на каждый аккаунт.
Все публичные функции возвращают dict/list и не бросают исключений: ошибка → {"error": "текст по-русски"}
(функции-списки при сбое возвращают []).

События: events.emit("accounts", accounts=[...]) и events.emit("posts", changed=post_id),
плюс events.emit("publish_progress", text=...) при первой загрузке браузера.
"""
from __future__ import annotations

from .account_ops import account_add, account_check, account_login, account_remove, account_update, accounts
from .common import BETA, PLATFORM_NAMES, PLATFORMS
from .planner import build_caption, plan_slots
from .post_ops import auto_plan_new_clip, cancel, post_now, posts, remove_post, retry, schedule
from .scheduler import start_scheduler

__all__ = ["accounts", "account_add", "account_update", "account_remove", "account_login", "account_check",
           "posts", "schedule", "cancel", "retry", "post_now", "remove_post", "auto_plan_new_clip",
           "start_scheduler", "build_caption", "plan_slots", "BETA", "PLATFORMS", "PLATFORM_NAMES"]
