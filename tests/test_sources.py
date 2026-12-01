import pytest

from klipper.engine import sources, transcribe


@pytest.mark.parametrize("url,kind,site", [
    ("https://www.twitch.tv/videos/2345678901", "stream", "twitch"),
    ("twitch.tv/videos/123?t=1h2m3s", "stream", "twitch"),
    ("https://kick.com/xqc/videos/0b1c-22", "stream", "kick"),
    ("https://www.twitch.tv/sauz1we", "channel", "twitch"),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "video", "youtube"),
    ("https://youtu.be/dQw4w9WgXcQ?t=30", "video", "youtube"),
    ("https://www.youtube.com/shorts/abcdefghijk", "video", "youtube"),
    ("https://www.youtube.com/playlist?list=PL123", "playlist", "youtube"),
    ("https://vkvideo.ru/video-22822305_456242144", "video", "vk"),
    ("https://vk.com/video-1_2", "video", "vk"),
    ("https://rutube.ru/video/abc/", "video", "rutube"),
    ("https://www.tiktok.com/@a/video/1", "video", "tiktok"),
    ("https://example.com/some/video", "video", "other"),
    ("просто текст", "unknown", None),
])
def test_classify(url, kind, site):
    c = sources.classify(url)
    assert c["kind"] == kind
    if site:
        assert c["site"] == site


def test_classify_file(tmp_path):
    f = tmp_path / "Серия 1.mkv"
    f.write_bytes(b"x")
    assert sources.classify(str(f)) == {"kind": "file", "exists": True, "site": ""}
    d = sources.classify(str(tmp_path))
    assert d["kind"] == "folder" and d["files"] == [str(f)]


def test_source_key_stable():
    assert sources.source_key("https://youtu.be/dQw4w9WgXcQ?t=30") == sources.source_key(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&si=xx")
    assert sources.source_key("https://www.twitch.tv/videos/77?t=1h") == "twitch:77"


def test_channel_name():
    assert sources.channel_name("https://twitch.tv/sauz1we") == "sauz1we"
    assert sources.channel_name("kick.com/xqc") == "xqc"
    assert sources.channel_name("sauz1we") == "sauz1we"
    assert sources.channel_name("не канал!") == ""


def test_moment_link():
    link, site = sources.moment_link({"webpage_url": "https://www.twitch.tv/videos/77"}, 3725)
    assert link.endswith("?t=1h2m5s") and site == "twitch"


def test_parse_srt_and_ass():
    srt = "1\n00:00:01,000 --> 00:00:02,500\n<i>Привет</i>, мир\n\n2\n00:00:03,000 --> 00:00:04,000\nКак дела?\n"
    cues = transcribe.parse_srt(srt)
    assert cues == [(1.0, 2.5, "Привет, мир"), (3.0, 4.0, "Как дела?")]
    ass = ("[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
           "Dialogue: 0,0:00:05.10,0:00:06.00,Default,,0,0,0,,{\\b1}Стоп\\Nстоп\n")
    assert transcribe.parse_ass(ass) == [(5.1, 6.0, "Стоп стоп")]
    tr = transcribe.cues_to_transcript(cues)
    w = tr["segments"][0]["words"]
    assert w[0][0] == 1.0 and abs(w[-1][1] - 2.5) < 1e-6 and [x[2] for x in w] == ["Привет,", "мир"]
