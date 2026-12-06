"""Публикация: расписание, подписи, автоплан, таблицы. Без сети и браузера."""
import random
from datetime import datetime, timedelta

import pytest

from klipper import paths
from klipper import store as kstore
from klipper.publish import common, planner
import klipper.publish as pub


def ts(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi).timestamp()


def hm(t):
    x = datetime.fromtimestamp(t)
    return x.strftime("%m-%d %H:%M")


@pytest.fixture
def st(tmp_path, monkeypatch):
    s = kstore.Store(tmp_path / "t.db")
    monkeypatch.setattr(kstore, "_store", s)
    monkeypatch.setattr(paths, "DATA", tmp_path)
    monkeypatch.setattr(common, "emit", lambda *a, **k: None)
    monkeypatch.setattr(common, "notify", lambda *a, **k: None)
    from klipper.publish import scheduler
    monkeypatch.setattr(scheduler, "wake", lambda: None)
    monkeypatch.setattr(scheduler, "_make_copy", lambda clip, acc: __import__("pathlib").Path(clip["file"]))
    return s


def add_clip(s, file, **kw):
    clip = {"file": file, "score": 50, "thumb": "/t.jpg",
            "meta": {"title": "Ого, вот это поворот", "description": "Описание", "hashtags": ["#shorts", "#стрим"],
                     "hook": "Смотри до конца"}}
    clip.update(kw)
    folder = f"/cuts/{file}"
    s.add_cut("stream", folder, "cut", "src", "key")
    s.set_clips(folder, [clip])
    return clip


# --- окна и слоты ----------------------------------------------------------------------------------------
def test_parse_window():
    assert planner.parse_window("18:00-23:30") == (1080, 1410)
    assert planner.parse_window("22:00-02:00") == (1320, 1560)
    assert planner.parse_window("9.05 – 10.00") == (545, 600)
    assert planner.parse_window("25:00-26:00") is None
    assert planner.parse_window("abc") is None
    assert planner.parse_windows([]) == [(0, 1440)]


CFG = {"windows": ["11:00-14:00", "18:00-23:30"], "per_day": 3, "min_gap_min": 90}


def test_slots_inside_windows_per_day_and_gap():
    now = ts(2026, 12, 1, 8)
    slots = planner.plan_slots(CFG, [], 9, now, random.Random(1))
    assert len(slots) == 9 and slots == sorted(slots)
    days = {}
    for t in slots:
        x = datetime.fromtimestamp(t)
        mins = x.hour * 60 + x.minute
        assert 660 <= mins <= 840 or 1080 <= mins <= 1410, hm(t)
        days[x.date()] = days.get(x.date(), 0) + 1
    assert all(v <= 3 for v in days.values()) and len(days) == 3
    assert all(b - a >= 90 * 60 for a, b in zip(slots, slots[1:]))


def test_slots_spread_over_both_windows():
    now = ts(2026, 12, 1, 8)
    slots = planner.plan_slots(CFG, [], 3, now)
    hours = [datetime.fromtimestamp(t).hour for t in slots]
    assert hours[0] < 14 and hours[-1] >= 18


def test_slots_respect_existing_and_rollover():
    now = ts(2026, 12, 1, 20)                       # вечер: утреннее окно сегодня уже прошло
    taken = [ts(2026, 12, 1, 12), ts(2026, 12, 1, 19)]
    slots = planner.plan_slots(CFG, taken, 3, now)
    first_day = [t for t in slots if datetime.fromtimestamp(t).day == 1]
    assert len(first_day) <= 1                      # 2 уже заняты, лимит 3
    for t in slots:
        assert t >= now + 120
        assert all(abs(t - x) >= 90 * 60 for x in taken)
    assert datetime.fromtimestamp(slots[-1]).day == 2


def test_slots_after_last_window_go_to_tomorrow():
    now = ts(2026, 12, 1, 23, 45)
    slots = planner.plan_slots(CFG, [], 1, now)
    assert datetime.fromtimestamp(slots[0]).date() == (datetime(2026, 12, 1) + timedelta(days=1)).date()


def test_slots_midnight_window():
    cfg = {"windows": ["23:00-01:00"], "per_day": 2, "min_gap_min": 30}
    slots = planner.plan_slots(cfg, [], 2, ts(2026, 12, 1, 23, 30))
    assert len(slots) == 2
    for t in slots:
        x = datetime.fromtimestamp(t)
        assert x.hour in (23, 0) or (x.hour == 1 and x.minute == 0)


# --- подписи ---------------------------------------------------------------------------------------------
def test_caption_template_and_extra_tags():
    clip = {"meta": {"title": "Заголовок", "description": "Текст", "hashtags": ["#shorts", "#игры"], "hook": "Хук"}}
    cap = planner.build_caption(clip, "{hook}\n{title}\n\n{description}\n\n{hashtags}", "игры, #мем", "tiktok")
    assert cap.startswith("Хук\nЗаголовок")
    assert cap.endswith("#shorts #игры #мем")             # без дублей
    assert planner.build_caption(clip, "", "", "tiktok") == "Заголовок\n\n#shorts #игры"


def test_caption_limits():
    long_title = "слово " * 40
    clip = {"meta": {"title": long_title, "description": "x " * 3000, "hashtags": [f"#t{i}" for i in range(40)]}}
    yt = planner.build_caption(clip, "{title}\n{description}\n{hashtags}", "", "youtube")
    title, desc = planner.split_title(yt, "youtube")
    assert len(title) <= 100 and len(yt) <= 5000
    tt = planner.build_caption(clip, "{title}\n{description}\n{hashtags}", "", "tiktok")
    assert len(tt) <= 2200
    ig = planner.build_caption({"meta": {"title": "a", "hashtags": [f"#t{i}" for i in range(40)]}}, None, "",
                               "instagram")
    assert ig.count("#") == 30 and len(ig) <= 2200
    assert planner.split_title("<b>Hi</b>\nrest", "youtube") == ("bHi/b", "rest")


# --- БД и API --------------------------------------------------------------------------------------------
def test_tables_created_lazily(st):
    names = {r["name"] for r in st.q("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "accounts" not in names
    assert pub.accounts() == []
    names = {r["name"] for r in st.q("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"accounts", "posts"} <= names


def test_account_crud(st):
    a = pub.account_add("tiktok", "")
    assert a["name"] == "TikTok 1" and a["status"] == "new" and a["settings"]["per_day"] == 3
    assert "error" in pub.account_add("myspace", "x")
    u = pub.account_update(a["id"], {"name": "Мой", "handle": "@me", "settings": {"per_day": "5", "auto": 1},
                                     "min_gap_min": 30})
    assert u["name"] == "Мой" and u["handle"] == "me" and u["settings"]["per_day"] == 5 and u["settings"]["auto"] is True
    assert u["settings"]["min_gap_min"] == 30 and u["profile_url"] == "https://www.tiktok.com/@me"
    assert "error" in pub.account_update(a["id"], {"settings": {"windows": ["ночь"]}})
    vk = pub.account_add("vk", "")
    assert vk["beta"] and not vk["can_upload"]
    (paths.DATA / "profiles" / a["id"]).mkdir(parents=True)
    pub.schedule([], [a["id"]])
    r = pub.account_remove(a["id"])
    assert r["ok"] and not (paths.DATA / "profiles" / a["id"]).exists()
    assert len(pub.accounts()) == 1


def test_schedule_auto_skips_duplicates_and_spreads(st):
    add_clip(st, "/c/1.mp4")
    add_clip(st, "/c/2.mp4")
    a = pub.account_add("tiktok", "A")
    b = pub.account_add("youtube", "B")
    r = pub.schedule(["/c/1.mp4", "/c/2.mp4"], [a["id"], b["id"]], "auto", None)
    assert r["planned"] == 4
    ps = pub.posts()
    assert len(ps) == 4 and all(p["status"] == "planned" for p in ps)
    assert all(p["title"] == "Ого, вот это поворот" and p["thumb"] == "/t.jpg" for p in ps)
    a_dues = sorted(p["due"] for p in ps if p["account_id"] == a["id"])
    assert a_dues[1] - a_dues[0] >= 90 * 60
    yt = [p for p in ps if p["platform"] == "youtube"][0]
    assert yt["caption"].split("\n")[0] == "Ого, вот это поворот"
    r2 = pub.schedule(["/c/1.mp4"], [a["id"]], "auto", None)
    assert r2["planned"] == 0 and r2["skipped"][0]["reason"].startswith("Уже")
    clip = st.find_clip("/c/1.mp4")[1]
    assert len(clip["posts"]) == 2 and {x["platform"] for x in clip["posts"]} == {"tiktok", "youtube"}


def test_schedule_explicit_time_and_caption(st):
    add_clip(st, "/c/1.mp4")
    add_clip(st, "/c/2.mp4")
    a = pub.account_add("tiktok", "A")
    when = ts(2030, 1, 1, 12)
    r = pub.schedule(["/c/1.mp4", "/c/2.mp4"], [a["id"]], when, "Своя подпись")
    dues = sorted(p["due"] for p in r["posts"])
    assert dues[0] == when and dues[1] == when + 90 * 60
    assert all(p["caption"] == "Своя подпись" for p in r["posts"])
    assert "error" in pub.schedule(["/c/1.mp4"], [a["id"]], "завтра")


def test_cancel_retry_remove(st):
    add_clip(st, "/c/1.mp4")
    a = pub.account_add("tiktok", "A")
    p = pub.schedule(["/c/1.mp4"], [a["id"]], "auto")["posts"][0]
    assert pub.cancel(p["id"])["status"] == "cancelled"
    assert pub.retry(p["id"])["status"] == "planned"
    assert st.find_clip("/c/1.mp4")[1]["posts"][0]["status"] == "planned"
    assert pub.remove_post(p["id"]) == {"ok": True}
    assert pub.posts() == [] and st.find_clip("/c/1.mp4")[1]["posts"] == []
    assert "error" in pub.cancel("nope")


def test_vk_not_scheduled(st):
    add_clip(st, "/c/1.mp4")
    vk = pub.account_add("vk", "")
    r = pub.schedule(["/c/1.mp4"], [vk["id"]], "now")
    assert r["planned"] == 0 and "вручную" in r["skipped"][0]["reason"]


def test_auto_plan_new_clip_filters(st):
    on = pub.account_add("tiktok", "on")
    pub.account_update(on["id"], {"auto": True})
    pub.account_add("tiktok", "off")                                       # auto выключен
    src = pub.account_add("youtube", "src")
    pub.account_update(src["id"], {"auto": True, "source_ids": ["s1"]})
    strict = pub.account_add("instagram", "strict")
    pub.account_update(strict["id"], {"auto": True, "min_score": 80, "skip_mat": True})

    r = pub.auto_plan_new_clip({"file": "/n/1.mp4", "score": 90, "source_id": "s2", "mat": False,
                                "meta": {"title": "T"}})
    assert {p["account_id"] for p in r["posts"]} == {on["id"], strict["id"]}
    r = pub.auto_plan_new_clip({"file": "/n/2.mp4", "score": 90, "source_id": "s1", "mat": True})
    assert {p["account_id"] for p in r["posts"]} == {on["id"], src["id"]}
    r = pub.auto_plan_new_clip({"file": "/n/3.mp4", "score": 10, "source_id": "s1"})
    assert {p["account_id"] for p in r["posts"]} == {on["id"], src["id"]}
    assert pub.auto_plan_new_clip({"file": "/n/1.mp4", "score": 90})["planned"] == 0      # уже в плане


def test_scheduler_login_error_and_done(st, monkeypatch, tmp_path):
    from klipper.publish import scheduler, uploaders
    f = tmp_path / "1.mp4"
    f.write_bytes(b"x")
    add_clip(st, str(f))
    a = pub.account_add("tiktok", "A")
    p = pub.schedule([str(f)], [a["id"]], "now")["posts"][0]

    def not_logged(*a, **k):
        raise uploaders.NotLoggedIn("x")
    monkeypatch.setattr(scheduler, "publish_file", not_logged)
    assert scheduler.run_due_once()
    got = pub.posts()[0]
    assert got["status"] == "error" and got["error"] == "Войди в аккаунт заново"
    assert pub.accounts()[0]["status"] == "login"

    monkeypatch.setattr(scheduler, "publish_file", lambda *a, **k: "https://www.tiktok.com/@me/video/1")
    pub.retry(p["id"])
    assert scheduler.run_due_once()
    got = pub.posts()[0]
    assert got["status"] == "done" and got["url"].endswith("/video/1") and got["file"] == str(f)
    assert pub.accounts()[0]["status"] == "ok"
    assert st.find_clip(str(f))[1]["posts"][0]["status"] == "done"


def test_scheduler_retries_with_backoff(st, monkeypatch, tmp_path):
    from klipper.publish import scheduler
    f = tmp_path / "1.mp4"
    f.write_bytes(b"x")
    a = pub.account_add("youtube", "A")
    pub.schedule([str(f)], [a["id"]], "now")

    def boom(*a, **k):
        raise RuntimeError("сеть")
    monkeypatch.setattr(scheduler, "publish_file", boom)
    assert scheduler.run_due_once()
    p = pub.posts()[0]
    assert p["status"] == "planned" and p["tries"] == 1 and p["due"] > datetime.now().timestamp() + 500
    for _ in range(2):
        st.q("UPDATE posts SET due=0")
        scheduler.run_due_once()
    p = pub.posts()[0]
    assert p["status"] == "error" and p["tries"] == 3


def test_login_cookie_detection():
    from klipper.publish.browser import has_login_cookie, is_login_url
    ck = [{"name": "sessionid", "domain": ".tiktok.com", "value": "abc", "expires": -1}]
    assert has_login_cookie(ck, "tiktok") and not has_login_cookie(ck, "instagram")
    assert not has_login_cookie([{**ck[0], "expires": 1}], "tiktok")
    assert has_login_cookie([{"name": "__Secure-3PSID", "domain": ".youtube.com", "value": "v", "expires": -1}],
                            "youtube")
    assert is_login_url("https://www.tiktok.com/login?redirect_url=x", "tiktok")


def test_youtube_progress_detection():
    from klipper.publish import uploaders as u
    class El:
        def __init__(self, t): self.t = t
        def inner_text(self): return self.t
    def run(text):
        orig = u.find
        u.find = lambda page, sels, timeout=0, visible=True: (El(text) if text is not None else None)
        try:
            return u.yt_still_uploading(object())
        finally:
            u.find = orig
    assert run("Загрузка: 70 %. Осталось 3 мин.")
    assert run("Uploading 72% … 2 minutes left")
    assert not run("Проверка завершена. Нарушений не найдено.")
    assert not run("Upload complete")
    assert not run(None)
