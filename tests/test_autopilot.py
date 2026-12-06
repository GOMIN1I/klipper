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


def test_stream_source_drops_global_footage_so_webcam_stays():
    o = library.autopilot_overrides({"category": "stream", "clips_per_run": 0})
    assert o["v_split"] is False and o["v_clips"] == 15 and o["min_viral"] == 75
    assert "v_split" not in library.autopilot_overrides({"category": "podcast"})


def test_cam_on_left_middle_accepted_only_for_streams():
    from klipper.engine import montage
    cam = {"x": 0.0, "y": 0.42, "w": 0.21, "h": 0.21}      # вебка слева поверх чата, на середине высоты
    assert not montage._cam_in_corner(cam)                  # подкаст/фильм: лицо сбоку — не вебка
    assert montage._cam_in_corner(cam, stream=True)
    assert not montage._cam_in_corner({"x": 0.4, "y": 0.4, "w": 0.2, "h": 0.2}, stream=True)


def test_llm_picks_light_model_and_skips_heavy_one(monkeypatch):
    from klipper.engine import llmtitle
    sizes = {"gemma4:12b-mlx": 7_700_000_000, "gemma3:4b": 3_300_000_000, "nomic-embed-text:latest": 274_000_000}
    assert llmtitle.pick_model(list(sizes), "", sizes) == "gemma3:4b"
    monkeypatch.setattr(llmtitle, "_get", lambda p, timeout=1.5: {"models": [{"name": "gemma4:12b-mlx", "size": 7_700_000_000}]})
    monkeypatch.setitem(llmtitle._state, "checked", 0.0)
    assert llmtitle.model({}) == ""                         # 12b тяжелее лимита 5 ГБ — не используем
    assert llmtitle.model({"llm_titles": False}) == ""


def test_llm_screen_validation():
    from klipper.engine import llmtitle
    assert llmtitle.valid_screen("Братишкин про Яндекс Лавку")
    assert not llmtitle.valid_screen("Смотрит: главное из разговора")
    assert not llmtitle.valid_screen("Привет, пока Яндекс")
    assert not llmtitle.valid_screen("Братишкин про Яндекс Лавку", avoid={"Братишкин про Яндекс Лавку"})


def test_llm_repairs_banned_verbs(monkeypatch):
    import json as _j
    from klipper.engine import llmtitle

    class R:
        def __init__(self, s): self.s = s
        def read(self): return self.s
        def __enter__(self): return self
        def __exit__(self, *a): return False

    out = _j.dumps({"message": {"content": _j.dumps({"screen": "Братишкин обсуждает Яндекс Лавку", "title": "Братишкин разбирает Лавку"})}})
    monkeypatch.setattr(llmtitle, "model", lambda s=None: "gemma3:4b")
    monkeypatch.setattr(llmtitle.urllib.request, "urlopen", lambda *a, **k: R(out.encode()))
    words = [[i, i + 1, w, 0.9] for i, w in enumerate("вот это лавка и там всё очень дорого ну такое".split())]
    r = llmtitle.suggest(words=words, source_title="Братишкин смотрит презентацию Яндекса", who="Братишкин")
    assert r["screen"] == "Братишкин про Яндекс Лавку"
    assert "разбирает" not in r["title"]


def test_hashtags_for_streamer_watching_presentation():
    from klipper.engine import titles
    st = titles.streamer("BRATISHKIN WATCHES: YANDEX PRESENTATION (YaC Live 2026)")
    tags = titles.stream_hashtags(streamer=st, topics=["яндекс", "презентация", "алиса"], site="twitch",
                                  source_title="BRATISHKIN WATCHES: YANDEX PRESENTATION")
    assert tags == ["братишкин", "bratishkinoff", "twitch", "твич", "яндекс", "презентация", "алиса", "нарезки"]


def test_hashtags_without_llm_use_source_title_topics():
    from klipper.engine import titles
    st = titles.streamer("Братишкин смотрит презентацию от Яндекса")
    tags = titles.stream_hashtags(streamer=st, source_title="БРАТИШКИН СМОТРИТ: ПРЕЗЕНТАЦИЯ ОТ ЯНДЕКСА (YaC Live 2026)")
    assert tags[:4] == ["братишкин", "bratishkinoff", "twitch", "твич"] and tags[-1] == "нарезки"
    assert "яндекс" in tags and "презентация" in tags


def test_game_stream_hashtags_keep_game_tags():
    from klipper.engine import titles
    st = titles.streamer("Братишкин")
    g = titles.game("GTA 6 прохождение")
    tags = titles.stream_hashtags(streamer=st, game_row=g, source_title="Братишкин в GTA 6")
    assert "gta6" in tags and "гта6" in tags and tags[-1] == "нарезки"


def test_llm_title_rejects_invented_names():
    from klipper.engine import llmtitle
    speech = [[0, 0, "ну я в вайс сити застрелил фури"]]
    assert llmtitle.invented_names("Братишкин штурмует Вайслоу", "Братишкин", speech, "БРАТИШКИН в GTA 6") == ["Вайслоу"]
    assert llmtitle.invented_names("Братишкин убивает фури в GTA 6", "Братишкин", speech, "БРАТИШКИН в GTA 6") == []
    assert llmtitle.invented_names("Братишкин про Яндекс Лавку", "Братишкин", [[0, 0, "яндекс лавке доставка"]], "") == []


def test_llm_generic_tags_are_filtered():
    from klipper.engine import llmtitle
    assert {"игра", "видео", "стрим", "нарезки"} <= llmtitle.BAD_TAGS


def test_llm_tags_must_appear_in_clip_or_source(monkeypatch):
    import json as _j
    from klipper.engine import llmtitle

    class R:
        def __init__(self, s): self.s = s
        def read(self): return self.s
        def __enter__(self): return self
        def __exit__(self, *a): return False

    out = _j.dumps({"message": {"content": _j.dumps({"screen": "Братишкин убивает фурри в GTA 6", "title": "Братишкин убивает фурри",
                                                     "tags": ["яндекс", "фурри", "игра"]})}})
    monkeypatch.setattr(llmtitle, "model", lambda s=None: "gemma3:4b")
    monkeypatch.setattr(llmtitle.urllib.request, "urlopen", lambda *a, **k: R(out.encode()))
    words = [[i, i + 1, w, 0.9] for i, w in enumerate("вы только что в фурри застрелили я хотел его напугать".split())]
    r = llmtitle.suggest(words=words, source_title="БРАТИШКИН УБИЛ ФУРРИ в GTA 6", who="Братишкин")
    assert r["tags"] == ["фурри"]
