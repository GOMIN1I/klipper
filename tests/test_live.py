import json
import random

import pytest

from klipper import live


# --- ссылки ------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("xqc", (None, "xqc")),
    ("@Buster", (None, "buster")),
    ("twitch.tv/Evelone2004", ("twitch", "evelone2004")),
    ("https://www.twitch.tv/zubarefff/", ("twitch", "zubarefff")),
    ("https://m.twitch.tv/nick?ref=x", ("twitch", "nick")),
    ("https://kick.com/some-streamer", ("kick", "some-streamer")),
    ("kick.com/xqc", ("kick", "xqc")),
    ("kick:trainwreckstv", ("kick", "trainwreckstv")),
    ("https://www.twitch.tv/videos/2345678901", None),
    ("https://kick.com/xqc/videos/abc-123", None),
    ("https://www.twitch.tv/nick/clip/FunnyClip-abc", None),
    ("https://youtube.com/watch?v=dQw4w9WgXcQ", None),
    ("просто текст", None),
    ("", None),
    ("a", None),
])
def test_parse_channel(text, expected):
    assert live.parse_channel(text) == expected


def test_channel_url():
    assert live.channel_url("kick", "abc") == "https://kick.com/abc"
    assert live.channel_url("twitch", "abc") == "https://www.twitch.tv/abc"


# --- сообщения чата ----------------------------------------------------------------------------
@pytest.mark.parametrize("text,kind", [
    ("KEKW KEKW", "laugh"), ("ахахахах", "laugh"), ("ХАХАХА", "laugh"), ("ору", "laugh"), ("LUL", "laugh"),
    ("xDDD", "laugh"), ("OMEGALUL", "laugh"), ("lmaooo", "laugh"),
    ("+", "plus"), ("+++", "plus"), ("+ + +", "plus"),
    ("???", "what"), ("?", "what"), ("что???", "what"),
    ("PogChamp", "hype"), ("жесть", "hype"), ("клип", "hype"), ("CLIP IT", "hype"), ("WTF", "hype"),
    ("привет всем", ""), ("как дела", ""), ("", ""),
])
def test_classify_message(text, kind):
    assert live.classify_message(text) == kind


def test_irc_privmsg_plain_and_tags():
    line = ":vasya!vasya@vasya.tmi.twitch.tv PRIVMSG #xqc :KEKW это жесть"
    assert live.irc_privmsg(line) == ("vasya", "KEKW это жесть")
    tagged = ("@badge-info=;color=#FF0000;display-name=Vasya;emotes= :vasya!vasya@vasya.tmi.twitch.tv "
              "PRIVMSG #xqc :hello : with colon\r\n")
    assert live.irc_privmsg(tagged) == ("Vasya", "hello : with colon")
    action = ":bob!bob@bob.tmi.twitch.tv PRIVMSG #xqc :\x01ACTION dances\x01"
    assert live.irc_privmsg(action) == ("bob", "dances")
    assert live.irc_privmsg("PING :tmi.twitch.tv") is None
    assert live.irc_privmsg(":tmi.twitch.tv 001 justinfan123 :Welcome, GLHF!") is None


def test_parse_irc_ping_and_numeric():
    m = live.parse_irc("PING :tmi.twitch.tv")
    assert m["command"] == "PING" and m["params"] == ["tmi.twitch.tv"]
    m = live.parse_irc(":justinfan1.tmi.twitch.tv 366 justinfan1 #xqc :End of /NAMES list")
    assert m["command"] == "366" and m["params"][1] == "#xqc"


def test_kick_message():
    raw = json.dumps({"event": "App\\Events\\ChatMessageEvent", "channel": "chatrooms.1.v2",
                      "data": json.dumps({"content": "lol [emote:37226:KEKW]", "sender": {"username": "kickfan"}})})
    assert live.kick_message(raw) == ("kickfan", "lol  KEKW")
    assert live.kick_message(json.dumps({"event": "pusher:pong", "data": {}})) is None
    assert live.kick_message("not json") is None


# --- websocket ---------------------------------------------------------------------------------
@pytest.mark.parametrize("size", [0, 5, 125, 126, 1000, 65535, 65536, 70000])
@pytest.mark.parametrize("mask", [True, False])
def test_ws_roundtrip(size, mask):
    payload = bytes(random.Random(size).randrange(256) for _ in range(size))
    frame = live.ws_encode(payload, 0x2, mask=mask)
    got, used = live.ws_decode(frame + b"extra")
    assert used == len(frame)
    assert got == (True, 0x2, payload)


def test_ws_partial_and_text():
    frame = live.ws_encode("привет", 0x1, mask_key=b"\x01\x02\x03\x04")
    assert live.ws_decode(frame[:3]) == (None, 0)
    (fin, op, data), used = live.ws_decode(frame)
    assert fin and op == 1 and data.decode() == "привет" and used == len(frame)
    # сервер присылает немаскированные кадры подряд
    two = live.ws_encode("a", mask=False) + live.ws_encode(b"", 0x9, mask=False)
    f1, u1 = live.ws_decode(two)
    f2, u2 = live.ws_decode(two[u1:])
    assert f1 == (True, 1, b"a") and f2 == (True, 9, b"") and u1 + u2 == len(two)


# --- куски записи ------------------------------------------------------------------------------
def test_parse_segment_csv():
    rows = live.parse_segment_csv("r001_00000.ts,0.000000,30.033333\nr001_00001.ts,30.033333,60.0\nbroken\n")
    assert rows == [("r001_00000.ts", 0.0, 30.033333), ("r001_00001.ts", 30.033333, 60.0)]


def test_run_anchor_skips_backlog_segment():
    # настоящий якорь 1000; первый кусок пришёл с «запасом» на 6 с раньше
    done = [{"start": 0, "end": 30, "mtime": 1024.0},
            {"start": 30, "end": 60, "mtime": 1060.2},
            {"start": 60, "end": 90, "mtime": 1089.9}]
    assert live.run_anchor(done, 999) == pytest.approx(1000.05)
    assert live.run_anchor([], 999) == 999


def _segs(run, anchor, n, start_idx=0):
    return [{"path": f"r{run}_{i}.ts", "run": run, "wall_start": anchor + i * 30, "wall_end": anchor + (i + 1) * 30}
            for i in range(start_idx, start_idx + n)]


def test_plan_snippet_spans_segments():
    segs = _segs(1, 1000.0, 5)          # 1000..1150
    plan = live.plan_snippet(segs, 1040.0, 1100.0)
    assert plan["files"] == ["r1_1.ts", "r1_2.ts", "r1_3.ts"]
    assert plan["offset"] == pytest.approx(10.0)
    assert plan["duration"] == pytest.approx(60.0)
    assert plan["wall_start"] == pytest.approx(1040.0)


def test_plan_snippet_clamps_to_available():
    segs = _segs(1, 1000.0, 2)          # 1000..1060
    plan = live.plan_snippet(segs, 980.0, 1100.0)
    assert plan["files"] == ["r1_0.ts", "r1_1.ts"]
    assert plan["offset"] == 0 and plan["duration"] == pytest.approx(60.0)
    assert live.plan_snippet(segs, 2000.0, 2060.0) is None


def test_plan_snippet_picks_one_run():
    # дыра между запусками: run 1 до 1060, run 2 с 1075
    segs = _segs(1, 1000.0, 2) + _segs(2, 1075.0, 3)
    plan = live.plan_snippet(segs, 1050.0, 1130.0)       # с run 2 перекрытие 55 с, с run 1 — 10 с
    assert plan["files"] == ["r2_0.ts", "r2_1.ts"]
    assert plan["offset"] == 0 and plan["wall_start"] == pytest.approx(1075.0)
    assert plan["duration"] == pytest.approx(55.0)


def test_chat_times_for_and_bins():
    times = [10.0, 15.0, 20.5, 31.0, 70.0]
    assert live.chat_times_for(times, 15.0, 10.0) == [0.0, 5.5]
    b = live.bins(times, now=70.0, n=3, step=10.0)
    assert b == [0.0, 0.0, 6.0]          # окна (40,50], (50,60], (60,70]; 1 сообщение за 10 с = 6/мин


# --- детектор ----------------------------------------------------------------------------------
def _flat_chat(t0, t1, rate, seed=1, kind=""):
    rnd = random.Random(seed)
    out, t = [], t0
    while True:
        t += rnd.expovariate(rate)
        if t >= t1:
            return out
        out.append((t, kind))


def _spike(t0, dur, rate, kind="laugh", seed=2):
    return _flat_chat(t0, t0 + dur, rate, seed, kind)


def _run(detector, chat, t_from, t_to, audio=(), chat_ok=True, **kw):
    chat = sorted(chat)
    fired = []
    t = t_from
    while t <= t_to:
        visible = [c for c in chat if c[0] <= t]
        m = detector.tick(t, visible, [a for a in audio if a[0] <= t], chat_ok, since=0.0, **kw)
        if m:
            fired.append(m)
        t += 5
    return fired


def test_threshold_mapping():
    assert live.threshold(6) == 5.5
    assert live.threshold(10) < live.threshold(6) < live.threshold(1)
    assert live.threshold(99) == live.threshold(10)


def test_flat_chat_does_not_fire():
    chat = _flat_chat(0, 900, 2.0)
    assert _run(live.Detector(), chat, 600, 900) == []


def test_spike_fires_with_reason():
    chat = _flat_chat(0, 900, 2.0) + _spike(700, 10, 12.0, "laugh")
    fired = _run(live.Detector(), chat, 600, 900)
    assert len(fired) == 1
    m = fired[0]
    assert 690 <= m["t_wall"] <= 715
    assert m["score"] >= live.threshold(6)
    assert "чат" in m["reason"] and "смех" in m["reason"]


def test_low_sensitivity_ignores_small_spike():
    chat = _flat_chat(0, 900, 2.0) + _spike(700, 10, 4.0, "")
    assert _run(live.Detector(), chat, 600, 900, sensitivity=1) == []


def test_min_gap_respected():
    chat = _flat_chat(0, 1200, 2.0) + _spike(700, 10, 12.0) + _spike(735, 10, 12.0, seed=3)
    fired = _run(live.Detector(), chat, 600, 900, min_gap=75)
    assert len(fired) == 1
    chat = _flat_chat(0, 1200, 2.0) + _spike(700, 10, 12.0) + _spike(850, 10, 12.0, seed=3)
    fired = _run(live.Detector(), chat, 600, 1000, min_gap=75)
    assert len(fired) == 2
    assert fired[1]["t_wall"] - fired[0]["t_wall"] >= 75


def test_max_per_hour():
    chat = _flat_chat(0, 2000, 2.0)
    for i, t in enumerate(range(700, 1900, 100)):
        chat += _spike(t, 10, 12.0, seed=10 + i)
    fired = _run(live.Detector(), chat, 600, 2000, min_gap=30, max_per_hour=3)
    assert len(fired) == 3


def test_audio_only_when_no_chat():
    audio = [(t + 0.5, -30.0 + (t % 3) * 0.3) for t in range(0, 900)]
    audio = [(t, -14.0) if 700 <= t <= 712 else (t, db) for t, db in audio]
    fired = _run(live.Detector(), [], 600, 900, audio=audio, chat_ok=False)
    assert len(fired) == 1
    assert "громк" in fired[0]["reason"]
    quiet = [(t + 0.5, -30.0) for t in range(0, 900)]
    assert _run(live.Detector(), [], 600, 900, audio=quiet, chat_ok=False) == []


def test_score_moment_needs_history():
    chat = _spike(0, 20, 12.0)
    score, reason, info = live.score_moment(20.0, chat, [], True, since=0.0)
    assert score == 0 and info["chat"] == 0
