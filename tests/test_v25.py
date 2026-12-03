"""2.5: концовки клипов не обрываются перед реакцией; мем-звуки по событиям в звуке игры."""
import numpy as np

from klipper import sfxlib
from klipper.engine import curate


def _words(items):
    return {"segments": [{"s": items[0][0], "e": items[-1][1], "words": [list(x) for x in items]}]}


def _sig(n=200, **over):
    t = (np.arange(n) + 0.5) * 0.5
    d = {"t": t, **{k: np.zeros(n) for k in ("loud", "shout", "scream", "laugh", "impact", "gun")}, "env": np.zeros(n * 10)}
    for k, pts in over.items():
        for i, v in pts:
            d[k][i] = v
    return d


def test_reaction_after_pause_is_kept():
    # «…в телефоне.» — пауза 1 с — «Ебать, так это неплохой патч.»
    tr = _words([(10.0, 10.5, "в"), (10.5, 11.0, "телефоне."), (12.0, 12.4, "Ебать,"), (12.5, 12.7, "так"),
                 (12.7, 12.9, "это"), (12.9, 13.4, "неплохой"), (13.4, 13.9, "патч."), (17.0, 17.5, "Дальше")])
    b, pen = curate._tail(11.3, curate._Words(tr), _sig())
    assert b > 13.9 and pen == 0


def test_long_next_thought_not_pulled_in():
    tr = _words([(10.0, 11.0, "закончили."), *[(12.0 + i * 0.4, 12.3 + i * 0.4, "слово") for i in range(20)]])
    b, pen = curate._tail(11.3, curate._Words(tr), _sig())
    assert b == 11.3


def test_question_gets_answer():
    tr = _words([(10.0, 11.0, "надюпал?"), (12.0, 12.3, "Их"), (12.3, 12.5, "будут"), (12.5, 12.8, "правы,"),
                 (12.8, 13.0, "я"), (13.0, 13.6, "надюпал.")])
    b, _ = curate._tail(11.3, curate._Words(tr), _sig())
    assert b > 13.6


def test_dangling_conjunction_extends_or_penalized():
    tr = _words([(10.0, 10.5, "можно"), (10.6, 10.8, "а"), (11.6, 11.9, "кто"), (11.9, 12.3, "владелец"),
                 (12.3, 12.5, "ее"), (12.5, 12.7, "он"), (12.7, 13.0, "здесь")])
    b, _ = curate._tail(11.0, curate._Words(tr), _sig())
    assert b > 13.0


def test_hit_event_in_game_without_speech():
    sig = _sig(impact=[(40, 9.0)])                 # t = 20.25 с
    ev = sfxlib.events(sig, 5.0, 45.0, [[6.0, 6.4, "го"], [30.0, 30.4, "ну"]])
    assert [e["kind"] for e in ev] == ["hit"]


def test_no_events_while_reading():
    sig = _sig(impact=[(40, 9.0)], loud=[(60, 3.0)], shout=[(60, 2.0)])
    words = [[5.0 + i * 0.35, 5.3 + i * 0.35, "текст"] for i in range(110)]      # сплошная речь ~3 слова/с
    assert sfxlib.events(sig, 5.0, 45.0, words) == []


def test_event_sounds_capped():
    evs = [{"t": float(t), "kind": k} for t, k in ((5, "hit"), (15, "burst"), (25, "boom"), (35, "awkward"))]
    fx = sfxlib.plan([], 45.0, {"max": 4, "min_gap": 7}, 1, [], evs)
    assert len(fx) <= 2


def test_granata_and_bumazhek_do_not_boom():
    ws = [[2.0, 2.5, "Берём"], [2.5, 3.0, "гранату"], [6.0, 6.5, "бумажек"], [6.5, 7.0, "много"]]
    assert not [c for c in sfxlib.candidates(ws, 20.0) if c["group"] == "boom"]


# --- надпись-хук сверху
from klipper.engine import titles, text as textmod  # noqa: E402


def _ws(t):
    return [[i * 0.4, i * 0.4 + 0.3, w] for i, w in enumerate(t.split())]


def test_hook_short_chapter_wins():
    h = titles.hook(words=_ws("ну давай смотреть"), chapter="ПРОВЕРКА ДЮПА ДЕНЕГ", chapter_len=43,
                    source_title="БРАТИШКИН в GTA 6", category="stream")
    assert h == "Проверка дюпа денег"


def test_hook_topic_from_speech_with_streamer_and_game():
    sp = "исправлена ошибка баг с машинами исправлено проваливание баг в воде исправлен"
    h = titles.hook(words=_ws(sp), chapter="ВЫШЕЛ ПАТЧ", chapter_len=360, source_title="БРАТИШКИН в GTA 6",
                    category="stream")
    assert h.startswith("Братишкин") and "ГТА 6" in h


def test_hook_no_garbage_fallback():
    h = titles.hook(words=_ws("ну вот так и сидим короче"), source_title="Стрим", category="stream",
                    phrase="ну вот так и сидим")
    assert h == ""


def test_hook_png(tmp_path):
    r = textmod.hook_png("Братишкин проверяет баги ГТА 6", tmp_path / "h.png", accent_words=1)
    assert r and r[0].exists() and 120 <= r[1] + 80 <= 330


def test_sanitize_keeps_hook():
    from klipper.engine import montage
    e = {"segments": [{"in": 0, "out": 5}], "hook": {"text": "  Дюп   денег ", "shift": 320, "manual": True}}
    out = montage.sanitize(e)
    assert out["hook"]["text"] == "Дюп денег" and out["hook"]["shift"] == montage.HOOK_SHIFT


def test_hooks_do_not_repeat_in_series():
    sp = "баг исправлена ошибка баг исправлено баг исправлен"
    used = set()
    a = titles.hook(words=_ws(sp), source_title="БРАТИШКИН в GTA 6", category="stream", avoid=used)
    used.add(a)
    b = titles.hook(words=_ws(sp), source_title="БРАТИШКИН в GTA 6", category="stream", avoid=used)
    assert a and b and a != b
