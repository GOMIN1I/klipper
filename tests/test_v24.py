"""2.4: реклама, мем-звуки, названия, цензура в субтитрах."""
from klipper import sfxlib
from klipper.engine import ads, meta, subrender, titles


def W(text, t=1.0, step=0.5, gap_at=None):
    out = []
    for w in text.split():
        out.append([t, t + 0.35, w])
        t += step if w != gap_at else step + 0.8
    return out


def test_transcript_ads_detected():
    tr = {"segments": [{"s": 0, "e": 5, "text": "ну короче играем дальше"},
                       {"s": 100, "e": 110, "text": "кстати спонсор этого видео впн, переходи по ссылке в описании"},
                       {"s": 110, "e": 120, "text": "по промокоду скидка на первый месяц, бонус при регистрации"},
                       {"s": 200, "e": 210, "text": "так вернёмся к игре"}]}
    b = ads.blocked(tr, None)
    assert b and b[0][0] <= 100 and b[0][1] >= 120
    assert not ads.overlaps(0, 40, b) and ads.overlaps(90, 130, b)


def test_no_false_ads_in_normal_speech():
    tr = {"segments": [{"s": 0, "e": 10, "text": "бесплатно ничего не бывает, скачал игру и всё"}]}
    assert ads.from_transcript(tr) == []


def test_censor_keeps_word_readable():
    assert subrender.censor("пиздец") == "пи#%ец"
    assert subrender.censor("нихуя") == "ни#%я"


def test_sfx_only_with_reason():
    words = W("ну давай играем дальше спокойно тут ничего особенного не происходит совсем вообще ну")
    assert sfxlib.plan(words, 30, {"max": 4}) == []


def test_sfx_money_and_limits():
    words = W("смотри сколько денег он задонатил вообще а потом я проиграл опять и денег нет", step=1.2, gap_at="проиграл")
    fx = sfxlib.plan(words, 40, {"max": 4, "min_gap": 7})
    assert fx and all(f["type"] == "sfx" and f["sound"] for f in fx)
    ts = [f["t0"] for f in fx]
    assert all(b - a >= 7 for a, b in zip(ts, ts[1:]))
    assert len({sfxlib.get(f["sound"])["group"] for f in fx}) == len(fx)


def test_sfx_negation_skipped():
    words = W("я не проиграл просто так вышло вот и всё ребята давайте дальше", step=1.0, gap_at="проиграл")
    assert not any(sfxlib.get(f["sound"])["group"] == "fail" for f in sfxlib.plan(words, 30, {"max": 4}))


def test_titles_stream_context():
    m = meta.local_meta({"start": 0, "end": 40, "peak": 1}, W("Проверил графику, это нереально!"), "ПРОВЕРИЛ ГРАФИКУ ГТА 6",
                        "twitch", "", category="stream", uploader="t2x2")
    assert "#gta6" in m["hashtags"] and "#t2x2" in m["hashtags"] and "#twitch" in m["hashtags"]
    assert "T2x2" in m["title"]


def test_titles_react_and_edit():
    r = titles.build(phrase="", words=[], source_title="Зубарев смотрит «Брюс всемогущий»", site="youtube", category="react")
    assert r["title"].startswith("Зубарев смотрит «Брюс всемогущий»") and "#зубарев" in r["hashtags"]
    e = titles.build(phrase="Это был единственный вариант", words=[], source_title="Avengers.Infinity.War.2018.1080p.mkv",
                     site="", category="film", preset="epic")
    assert e["title"].endswith("(2018) - 4k edit") and "#marvel" in e["hashtags"]


def test_clean_title():
    assert titles.clean_title("Aida.S01E03.1080p.WEB-DL.mkv") == "Aida"
