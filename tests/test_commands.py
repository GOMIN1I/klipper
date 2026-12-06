"""Команды (фразы с выпадающими списками): предпросмотр = итог, откат, пересборка, конвейер. Без сети и браузера."""
from datetime import datetime

import pytest

from klipper import commands, library, paths
from klipper import store as kstore
from klipper.publish import common
import klipper.publish as pub


@pytest.fixture
def st(tmp_path, monkeypatch):
    s = kstore.Store(tmp_path / "t.db")
    monkeypatch.setattr(kstore, "_store", s)
    monkeypatch.setattr(paths, "DATA", tmp_path)
    monkeypatch.setattr(library, "_ready", False)
    monkeypatch.setattr(common, "emit", lambda *a, **k: None)
    monkeypatch.setattr(common, "notify", lambda *a, **k: None)
    from klipper.publish import scheduler
    monkeypatch.setattr(scheduler, "wake", lambda: None)
    return s


def add_clips(s, tmp_path, n, source_id="src1", score=80, folder="f1", prefix="c"):
    clips = []
    for i in range(n):
        f = tmp_path / f"{prefix}{i}.mp4"
        f.write_bytes(b"x")
        clips.append({"file": str(f), "score": score - i, "viral": {"score": score - i}, "source_id": source_id,
                      "mat": False, "created": 1000 + i, "meta": {"title": f"Клип {i}", "hashtags": ["#нарезки"]}})
    cdir = str(tmp_path / folder)
    s.add_cut("video", cdir, "cut", "src", "key-" + folder)
    s.set_clips(cdir, clips)
    return clips


def two_accounts():
    a = pub.account_add("tiktok", "A")
    b = pub.account_add("youtube", "B")
    return a, b


def test_clean_params_replaces_unknown_values(st):
    p = commands._clean("queue", {"per_day": "999", "account": "a:gone", "min_score": "75", "order": "mix"})
    assert p["per_day"] == "7" and p["min_score"] == "75" and p["order"] == "mix"
    assert p["account"] == "a:gone"                       # удалённый аккаунт не превращается в «все»: команда ничего не найдёт
    assert commands._clean("queue", {})["account"] == "all"


def test_catalog_has_dynamic_lists(st, tmp_path):
    add_clips(st, tmp_path, 3)
    a, b = two_accounts()
    library.add_source("https://www.youtube.com/@SomeChannel") if False else None
    cat = commands.catalog()
    q = {s["id"]: s for s in cat["specs"]}["queue"]
    acc = {f["key"]: f for f in q["fields"]}["account"]["options"]
    assert [o["v"] for o in acc][:1] == ["all"] and {"a:" + a["id"], "a:" + b["id"]} <= {o["v"] for o in acc}
    assert cat["history"] == []


def test_preview_equals_result_and_skips_published(st, tmp_path):
    clips = add_clips(st, tmp_path, 10, score=90)
    a, b = two_accounts()
    p = {"min_score": "70", "per_day": "4", "window": "09:00-23:00", "start": "tomorrow", "account": "all"}
    pv = commands.preview("queue", p)
    assert pv["ok"] and pv["total"] == 20 and len(pv["rows"]) == 2
    assert all(max(d["n"] for d in row["days"]) <= 4 for row in pv["rows"])
    shown = {row["name"]: [(d["d"], d["n"]) for d in row["days"]] for row in pv["rows"]}
    r = commands.run("queue", p)
    assert r["ok"] and len(commands.history()) == 1
    posts = pub.posts()
    assert len(posts) == 20 and all(x["status"] == "planned" for x in posts)
    got = {}
    for x in posts:
        got.setdefault(x["account_name"], []).append(x["due"])
    for name, dues in got.items():
        assert sum(n for _, n in shown[next(k for k in shown if k.endswith(name) or name in k)]) == len(dues)
    first_day = datetime.fromtimestamp(min(x["due"] for x in posts)).date()
    assert first_day > datetime.now().date()                       # «завтра»
    again = commands.preview("queue", p)                           # всё уже в очереди
    assert again["ok"] is False and "уже" in again["empty"]


def test_queue_filters_score_source_limit_and_order(st, tmp_path):
    add_clips(st, tmp_path, 8, source_id="s1", score=95, folder="f1", prefix="a")
    add_clips(st, tmp_path, 5, source_id="s2", score=70, folder="f2", prefix="b")
    pub.account_add("tiktok", "A")
    pv = commands.preview("queue", {"min_score": "80", "source": "s1", "limit": "6", "account": "all"})
    assert pv["total"] == 6
    pv = commands.preview("queue", {"min_score": "0", "source": "s2", "limit": "0"})
    assert pv["total"] == 5
    items = commands._order(commands._candidates({"min_score": 0, "source": "", "mat": ""}), "mix")
    assert [c["folder"] for c in items[:4]] == [items[0]["folder"], items[1]["folder"]] * 2 and \
        items[0]["folder"] != items[1]["folder"]


def test_undo_queue_cancels_created_posts(st, tmp_path):
    add_clips(st, tmp_path, 4)
    pub.account_add("tiktok", "A")
    rid = commands.run("queue", {"min_score": "0", "per_day": "4"})["run_id"]
    assert len(pub.posts("planned")) == 4
    r = commands.undo(rid)
    assert r["ok"] and not pub.posts("planned") and len(pub.posts("cancelled")) == 4
    assert commands.history()[0]["undone"] and "error" in commands.undo(rid)


def test_unqueue_and_undo_restores(st, tmp_path):
    add_clips(st, tmp_path, 3)
    a = pub.account_add("tiktok", "A")
    commands.run("queue", {"min_score": "0", "per_day": "3"})
    pv = commands.preview("unqueue", {})
    assert pv["ok"] and "3" in pv["headline"]
    rid = commands.run("unqueue", {})["run_id"]
    assert not pub.posts("planned")
    commands.undo(rid)
    restored = pub.posts("planned")
    assert len(restored) == 3 and all(p["due"] > datetime.now().timestamp() for p in restored)
    assert commands.preview("unqueue", {"account": "a:" + a["id"], "source": "nope"})["ok"] is False


def test_unqueue_leaves_published_alone(st, tmp_path):
    add_clips(st, tmp_path, 2)
    pub.account_add("tiktok", "A")
    commands.run("queue", {"min_score": "0", "per_day": "3"})
    done = pub.posts("planned")[0]
    common.set_post(done["id"], status="done")
    commands.run("unqueue", {})
    assert {p["status"] for p in pub.posts()} == {"done", "cancelled"}


def test_replan_changes_rhythm_and_keeps_order(st, tmp_path):
    add_clips(st, tmp_path, 6, score=95)
    pub.account_add("tiktok", "A")
    commands.run("queue", {"min_score": "0", "per_day": "6", "window": "09:00-23:00"})
    before = [p["clip_file"] for p in sorted(pub.posts("planned"), key=lambda p: p["due"])]
    pv = commands.preview("replan", {"per_day": "2", "window": "09:00-23:00", "start": "tomorrow"})
    assert pv["ok"] and len(pv["rows"][0]["days"]) == 3
    rid = commands.run("replan", {"per_day": "2", "window": "09:00-23:00", "start": "tomorrow"})["run_id"]
    planned = sorted(pub.posts("planned"), key=lambda p: p["due"])
    assert [p["clip_file"] for p in planned] == before and len(planned) == 6
    assert len({datetime.fromtimestamp(p["due"]).date() for p in planned}) == 3
    commands.undo(rid)                                                       # старое расписание вернулось
    assert len(pub.posts("planned")) == 6


def test_conveyor_on_and_off_keeps_other_sources(st, tmp_path):
    a = pub.account_add("tiktok", "A")
    pub.account_update(a["id"], {"settings": {"auto": True, "source_ids": ["other"]}})
    src = library._create("channel", "Chan", "youtube", "https://www.youtube.com/@Chan", "youtube:chan")
    p = {"action": "on", "channel": src["id"], "count": "12", "min_score": "80", "per_day": "5", "window": "11:00-20:00"}
    pv = commands.preview("conveyor", p)
    assert pv["ok"] and "заработает" in pv["headline"]
    assert commands.run("conveyor", p)["ok"]
    s = library._get(src["id"])["settings"]
    assert s["autopilot"] is True and s["clips_per_run"] == 12 and s["min_viral"] == 80
    assert library.autopilot_overrides(s)["min_viral"] == 80
    acc = pub.accounts()[0]["settings"]
    assert acc["auto"] and set(acc["source_ids"]) == {"other", src["id"]} and acc["per_day"] == 5 and acc["min_score"] == 80
    commands.run("conveyor", {**p, "action": "off"})
    assert library._get(src["id"])["settings"]["autopilot"] is False
    acc = pub.accounts()[0]["settings"]
    assert acc["source_ids"] == ["other"] and acc["auto"] is True


def test_conveyor_off_does_not_publish_everything(st, tmp_path):
    """Пустой список источников у аккаунта значит «публиковать все»: при выключении единственного — выключаем «Авто»."""
    a = pub.account_add("tiktok", "A")
    src = library._create("channel", "Chan", "youtube", "https://www.youtube.com/@Chan", "youtube:chan")
    p = {"action": "on", "channel": src["id"], "per_day": "5"}
    commands.run("conveyor", p)
    commands.run("conveyor", {**p, "action": "off"})
    acc = pub.accounts()[0]["settings"]
    assert acc["source_ids"] == [] and acc["auto"] is False


def test_cut_validates_link_and_builds_overrides(st):
    assert commands.preview("cut", {"link": ""})["ok"] is False
    assert "канал" in commands.preview("cut", {"link": "https://www.youtube.com/@Chan"})["empty"]
    ok, mode, o = commands._cut_job(commands._clean("cut", {"link": "https://www.youtube.com/watch?v=abcdefghijk",
                                                            "count": "20", "length": "30-45", "min_score": "80",
                                                            "kind": "stream"}))
    assert mode == "video" and o == {"v_clips": 20, "v_min_length": 30, "v_length": 45, "min_viral": 80, "v_split": False}
    _, mode, o = commands._cut_job(commands._clean("cut", {"link": "https://www.twitch.tv/videos/123456",
                                                           "count": "10", "length": "40-55", "min_score": "75"}))
    assert mode == "twitch" and o["clips"] == 10 and "v_split" not in o


def test_no_accounts_message(st):
    assert "аккаунтов" in commands.preview("queue", {})["empty"]
    assert commands.preview("nope", {})["error"]


def test_plural_words():
    assert commands._clips_word(1) == "1 клип" and commands._clips_word(22) == "22 клипа" and \
        commands._clips_word(11) == "11 клипов" and commands._clips_word(25) == "25 клипов"
