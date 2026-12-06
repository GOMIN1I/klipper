"""Автопилот канала: какие видео берём в нарезку, ссылка на канал по ссылке на видео. Без сети."""
from klipper import library
from klipper.engine import sources


def V(i, dur=3000, live=False):
    return {"url": f"https://www.youtube.com/watch?v={i}", "title": i, "duration": dur, "live": live}


def test_first_run_marks_archive_seen_and_cuts_nothing():
    todo, seen = library.autopilot_pick([V("c"), V("b"), V("a")], [], True)
    assert todo == [] and len(seen) == 3


def test_new_videos_go_oldest_first():
    items = [V("d"), V("c"), V("b")]                       # канал отдаёт новые сверху
    todo, seen = library.autopilot_pick(items, [V("b")["url"]], False)
    assert [t["title"] for t in todo] == ["c", "d"]
    assert V("d")["url"] in seen


def test_shorts_and_live_are_not_cut():
    items = [V("live1", live=True), V("short", dur=45), V("long")]
    todo, seen = library.autopilot_pick(items, ["x"], False)
    assert [t["title"] for t in todo] == ["long"]
    assert V("live1")["url"] not in seen                    # эфир вернётся, когда закончится


def test_already_cut_video_is_skipped():
    todo, _ = library.autopilot_pick([V("a")], ["x"], False, already_cut=lambda u: True)
    assert todo == []


def test_rules_are_40_55_and_75():
    r = library.AUTOPILOT_RULES
    assert (r["v_min_length"], r["v_length"], r["min_viral"]) == (40, 55, 75)
    assert library.AUTOPILOT_CLIPS == 15


def test_feed_url_from_channel_links():
    assert sources.feed_url("https://www.youtube.com/@BratishkinRofls") == "https://www.youtube.com/@BratishkinRofls/videos"
    assert sources.feed_url("https://www.youtube.com/channel/UC2NwDwW5hn73l0S2k1dy-ww/videos") == \
        "https://www.youtube.com/channel/UC2NwDwW5hn73l0S2k1dy-ww/videos"


def test_feed_url_from_video_link(monkeypatch):
    monkeypatch.setattr(sources, "info", lambda u, s=None, **o: {"channel_url": "https://www.youtube.com/channel/UC123"})
    assert sources.feed_url("https://www.youtube.com/watch?v=abc") == "https://www.youtube.com/channel/UC123/videos"


def test_tiktok_dismiss_never_clicks_bare_cancel():
    """Голая «Отмена» на странице загрузки TikTok отменяет саму загрузку — только внутри окна проверки контента."""
    from klipper.publish import uploaders
    for s in uploaders.SELECTORS["tiktok"]["dismiss"]:
        if "Отмена" in s or "Not now" in s:
            assert s.startswith("div[role=dialog]"), s
