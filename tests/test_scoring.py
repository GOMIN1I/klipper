import numpy as np
import pytest

from klipper.engine import scoring
from klipper import settings as st


def fake_sig(n=1200, peaks=None):
    t = (np.arange(n) + 0.5) * scoring.BIN
    z = np.zeros(n)
    sig = {"t": t, "loud": z.copy(), "shout": z.copy(), "scream": z.copy(), "laugh": z.copy(), "impact": z.copy(),
           "gun": z.copy(), "speech": np.ones(n), "db": np.full(n, -30.0)}
    for name, at, v in peaks or []:
        i = int(at / scoring.BIN)
        sig[name][i - 2:i + 3] = v
    return sig


def S(**kw):
    s = st.merged({})
    s.update({"clips": 3, "length": 30, "min_length": 15, "skip_start_seconds": 0, "skip_end_seconds": 0,
              "min_gap_seconds": 40, "skip_casino": True})
    s.update(kw)
    return s


def test_stem_and_keywords():
    assert scoring.stem("Офигенно!") == scoring.stem("офигенно")
    assert scoring.stem("ставками").startswith("ставк")
    assert scoring.stem("жести") == scoring.stem("жесть") == "жест"
    assert scoring.keyword_stems("жесть, ну ты даёшь") == [["жест"], ["ну", "ты", scoring.stem("даешь")]]


def test_mat_and_casino():
    assert scoring.is_mat("Блять!")
    assert scoring.has_any("ставлю на рулетку всё", scoring.CASINO)
    assert not scoring.has_any("пошли гулять", scoring.CASINO)


def test_peaks_are_found_in_order_and_spaced():
    sig = fake_sig(peaks=[("laugh", 100, 6), ("gun", 300, 8), ("scream", 450, 5)])
    total, parts = scoring.interest(sig, [], None, S(), "video")
    ms, all_used = scoring.pick_moments(total, parts, 600, S(), None, [], mode="video")
    assert len(ms) == 3 and not all_used
    peaks = sorted(m["peak"] for m in ms)
    assert abs(peaks[0] - 100) < 3 and abs(peaks[1] - 300) < 3 and abs(peaks[2] - 450) < 3
    for m in ms:
        assert 15 <= m["end"] - m["start"] <= 33
        assert m["start"] <= m["peak"] <= m["end"]
    assert "стрельба" in next(m for m in ms if abs(m["peak"] - 300) < 3)["why"]


def test_slider_zero_disables_signal():
    sig = fake_sig(peaks=[("gun", 300, 8)])
    s = S(sliders={**st.SLIDERS, "gun": 0})
    total, parts = scoring.interest(sig, [], None, s, "video")
    assert "gun" not in parts
    assert total.max() == 0


def test_chat_curve_peaks_with_delay():
    times = list(np.random.default_rng(1).uniform(0, 600, 200)) + [205 + i * 0.05 for i in range(150)]
    c = scoring.chat_curve(times, 1200, delay=5)
    assert abs(np.argmax(c) * scoring.BIN - 200) < 6


def test_used_intervals_and_all_used():
    sig = fake_sig(peaks=[("laugh", 100, 6)])
    s = S(clips=1)
    total, parts = scoring.interest(sig, [], None, s, "video")
    ms, all_used = scoring.pick_moments(total, parts, 600, s, None, [], used=[(60, 140)], mode="video")
    assert all(not (60 <= m["peak"] <= 140) for m in ms)


def test_casino_filter_drops_moment():
    sig = fake_sig(peaks=[("laugh", 100, 6), ("laugh", 400, 5)])
    tr = {"segments": [{"s": 95, "e": 105, "text": "ставлю всё в казино",
                        "words": [[95, 96, "ставлю", 1], [96, 97, "всё", 1], [97, 98, "в", 1], [98, 99, "казино", 1]]}]}
    s = S(clips=2)
    total, parts = scoring.interest(sig, [], tr, s, "video")
    ms, _ = scoring.pick_moments(total, parts, 600, s, tr, [], mode="video")
    assert all(abs(m["peak"] - 100) > 10 for m in ms)


def test_boundaries_snap_to_sentences():
    sig = fake_sig(peaks=[("laugh", 100, 6)])
    tr = {"segments": [{"s": 81.0, "e": 90.0, "text": "а", "words": [[81, 82, "а", 1]]},
                       {"s": 90.5, "e": 111.4, "text": "б", "words": [[90.5, 91, "б", 1]]}]}
    s = S(clips=1, length=30, pre_seconds=20)
    total, parts = scoring.interest(sig, [], tr, s, "video")
    (m,), _ = scoring.pick_moments(total, parts, 600, s, tr, [], mode="video")
    assert m["start"] == pytest.approx(81.0, abs=0.2)
    assert m["end"] == pytest.approx(111.65, abs=0.3)


def _w(t, text):
    out, x = [], t
    for w in text.split():
        out.append([x, x + 0.3, w, 1])
        x += 0.35
    return {"s": t, "e": x, "text": text, "words": out}


def test_clip_starts_with_whole_thought_and_ends_on_full_stop():
    """Подкаст: не с обрывка «работоспособного потенциала…», а с вопроса; конец — на точке, не «со вспыльчивым чел…»."""
    tr = {"segments": [
        _w(95.0, "Но мы слишком много потратим своего потенциала,"),
        _w(98.0, "работоспособного потенциала на то, чтобы потом жалеть."),
        _w(101.0, "Зачем я тратил на это время?"),
        _w(104.0, "Я с тобой когда общаюсь не слышал критики."),
        _w(140.0, "Лучше мне поговорить с человеком, который скажет в лицо."),
        _w(144.0, "Я хоть понимаю что он говорит."),
        _w(147.5, "А потом"),
    ]}
    a, b = scoring.snap_sentences(98.5, 146.0, tr, 30, 50, peak=115)
    assert a == pytest.approx(101.0, abs=0.2)
    assert 144.0 + 0.35 * 5 < b < 147.5


def test_keywords_with_endings():
    sig = fake_sig()
    tr = {"segments": [{"s": 300, "e": 302, "text": "вот это жестяк",
                        "words": [[300, 300.5, "вот", 1], [300.5, 301, "это", 1], [301, 302, "жести", 1]]}]}
    s = S(keywords="жесть", clips=1)
    total, parts = scoring.interest(sig, [], tr, s, "video")
    assert "words" in parts
    ms, _ = scoring.pick_moments(total, parts, 600, s, tr, [], mode="video")
    assert ms and abs(ms[0]["peak"] - 301) < 4


@pytest.mark.parametrize("by,val,expect", [("length", 60, 10), ("count", 4, 4)])
def test_split_parts(by, val, expect):
    s = S(v_part_by=by, v_part_length=val, v_parts=val)
    parts = scoring.split_parts(0, 600, s)
    assert len(parts) == expect
    assert parts[0][0] == 0 and parts[-1][1] == 600
    assert all(b > a for a, b in parts)


def test_split_parts_snaps_to_pauses():
    s = S(v_part_by="count", v_parts=2)
    parts = scoring.split_parts(0, 100, s, quiet=[(52.0, 54.0)])
    assert parts[0][1] == pytest.approx(53.0)


def test_rate_part_range():
    sig = fake_sig(peaks=[("laugh", 31, 6)])
    total, _ = scoring.interest(sig, [], None, S(), "video")
    r = scoring.rate_part(30, 60, sig, total, None)
    assert 1 <= r["rating"] <= 10 and r["grade"] in ("top", "ok", "skip")
    flat = scoring.rate_part(300, 330, sig, total, None)
    assert flat["rating"] <= r["rating"]
