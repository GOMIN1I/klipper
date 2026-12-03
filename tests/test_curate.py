import numpy as np

from klipper import settings as st
from klipper.engine import audio, curate, scoring, sources, virality

BIN = scoring.BIN


def make_stream(n_sec=1800, funny=(), boring=(), seed=3):
    """Синтетическая запись: «смешные» места — речь 3 сл/с, смех и крик; «унылые» — только громкая стрельба без речи."""
    rng = np.random.default_rng(seed)
    n = int(n_sec / BIN)
    t = (np.arange(n) + 0.5) * BIN
    z = lambda: np.zeros(n)  # noqa: E731
    sig = {"t": t, "loud": np.abs(rng.normal(0, 0.3, n)), "shout": z(), "scream": z(), "laugh": z(), "impact": z(),
           "gun": z(), "speech": np.ones(n), "db": rng.normal(-30, 2, n)}
    words = []

    def put(name, at, width, v):
        i, k = int(at / BIN), int(width / BIN)
        sig[name][max(0, i - k): i + k] = v

    for at in funny:
        for w in range(int(at - 22), int(at + 8)):         # речь с поднимающейся громкостью к концу
            for j in range(3):
                words.append([w + j / 3, w + j / 3 + 0.28, "слово!" if w == int(at) else "слово"])
        put("laugh", at, 2, 4.0)
        put("scream", at, 1, 3.0)
        put("shout", at, 2, 4.0)
        i0 = int((at - 22) / BIN)
        sig["loud"][i0: int((at + 8) / BIN)] += np.linspace(0.2, 2.5, int(30 / BIN))
    for at in boring:
        put("gun", at, 3, 8.0)
        put("impact", at, 3, 5.0)
        sig["loud"][int(at / BIN) - 6: int(at / BIN) + 6] += 1.2
    words.sort()
    segs = []
    for k in range(0, len(words), 9):
        chunk = words[k:k + 9]
        segs.append({"s": chunk[0][0], "e": chunk[-1][1], "text": " ".join(w[2] for w in chunk), "words": chunk})
    return sig, {"segments": segs, "lang": "ru"}, n


def settings(**kw):
    s = st.merged({})
    s.update({"clips": 4, "length": 40, "min_length": 18, "skip_start_seconds": 0, "skip_end_seconds": 0,
              "min_gap_seconds": 40, "skip_casino": True})
    s.update(kw)
    return s


def run(sig, tr, n, s, mode="video", hints=None, used=None):
    quiet = audio.silences(sig)
    total, parts = scoring.interest(sig, [], tr, s, mode, hints)
    an = {"sig": sig, "tr": tr, "quiet": quiet, "chat": []}
    return total, parts, an, curate.pick(total, parts, n * BIN, s, an, hints, used, None, mode)


def true_score(sig, tr, m, mode="video", heat=None):
    from klipper.engine.transcribe import words_in
    ws = words_in(tr, m["start"], m["end"])
    aud = heat.level(m["start"], m["end"]) if heat and heat.ok else None
    return virality.rate(sig, ws, [], m["start"], m["end"], mode=mode, audience=aud)["score"]


def test_new_picker_beats_old_on_loud_but_boring_moments():
    funny = (300, 700, 1100, 1500)
    sig, tr, n = make_stream(funny=funny, boring=(500, 900, 1300, 1650))
    s = settings(min_viral=0)
    total, parts, an, (new, _, info) = run(sig, tr, n, s)
    old, _ = scoring.pick_moments(total, parts, n * BIN, s, tr, an["quiet"], mode="video")
    new_avg = np.mean([true_score(sig, tr, m) for m in new])
    old_avg = np.mean([true_score(sig, tr, m) for m in old])
    assert new_avg > old_avg + 5
    for m in new:        # пик внутри клипа, длина в пределах настроек
        assert m["start"] <= m["peak"] <= m["end"]
        assert 17.5 <= m["end"] - m["start"] <= 42.5


def test_predicted_score_matches_final_score_and_threshold_holds():
    sig, tr, n = make_stream(funny=(300, 700, 1100, 1500), boring=(500, 900))
    s = settings(min_viral=70)
    _, _, _, (ms, _, info) = run(sig, tr, n, s)
    assert ms and info["target"] == 70
    for m in ms:
        assert true_score(sig, tr, m) == m["viral_pre"] >= 70


def test_below_threshold_moments_are_dropped_and_user_is_told():
    sig, tr, n = make_stream(funny=(300,), boring=(500, 900, 1300))
    s = settings(min_viral=95, clips=4)
    _, _, _, (ms, _, info) = run(sig, tr, n, s)
    assert len(ms) <= 3 and info["note"]           # нет клипов 95+: взяты лучшие, но пользователь предупреждён
    assert "95" in info["note"]


def test_partial_pass_says_how_many():
    sig, tr, n = make_stream(funny=(300, 700), boring=(500, 900, 1300, 1600))
    s = settings(min_viral=75, clips=6)
    _, _, _, (ms, _, info) = run(sig, tr, n, s)
    assert info["passed"] == len(ms) or not info["passed"]
    if 0 < info["passed"] < 6:
        assert "из 6" in info["note"]
        assert all(m["viral_pre"] >= 75 for m in ms)


def test_no_overlap_and_gap():
    sig, tr, n = make_stream(funny=(300, 330, 360, 700), boring=())
    s = settings(min_viral=0, clips=4, min_gap_seconds=40)
    _, _, _, (ms, _, _) = run(sig, tr, n, s)
    ms = sorted(ms, key=lambda m: m["start"])
    for a, b in zip(ms, ms[1:]):
        assert a["end"] <= b["start"]


def test_smart_pick_off_is_old_behaviour():
    sig, tr, n = make_stream(funny=(300, 700), boring=(500,))
    s = settings(smart_pick=False)
    total, parts, an, (ms, _, info) = run(sig, tr, n, s)
    old, _ = scoring.pick_moments(total, parts, n * BIN, s, tr, an["quiet"], mode="video")
    assert ms == old and info == {}


def test_used_intervals_are_skipped():
    sig, tr, n = make_stream(funny=(300, 700, 1100), boring=())
    s = settings(min_viral=0, clips=3)
    _, _, _, (ms, all_used, _) = run(sig, tr, n, s, used=[(270, 330)])
    assert all(not (270 <= m["peak"] <= 330) for m in ms)


def test_casino_moment_is_skipped():
    sig, tr, n = make_stream(funny=(300, 700), boring=())
    for sg in tr["segments"]:
        if 280 <= sg["s"] <= 320:
            sg["words"][0][2] = "казино"
            sg["text"] = "казино"
    s = settings(min_viral=0, clips=2)
    _, _, _, (ms, _, _) = run(sig, tr, n, s)
    assert all(not (270 <= m["peak"] <= 330) for m in ms)


# --- подсказки сервиса ----------------------------------------------------------------------------
def test_parse_timecodes():
    text = "Мои соцсети\n0:00 Начало\n01:20 - Баг с машиной\n[5:05] Финал\n12 августа вышло\n1:02:03 Конец"
    tc = sources.parse_timecodes(text)
    assert [c["s"] for c in tc] == [0, 80, 305, 3723]
    assert tc[1]["title"] == "Баг с машиной"
    assert sources.parse_timecodes("0:10 раз\n0:20 два") == []        # меньше трёх — не считаем таймкодами


def test_extras_use_description_when_no_chapters():
    d = {"description": "0:00 a\n1:00 b\n2:00 c", "chapters": None,
         "heatmap": [{"start_time": 0, "end_time": 10, "value": 0.4}]}
    ex = sources.extras_of(d)
    assert len(ex["chapters"]) == 3 and ex["heatmap"] == [[0.0, 10.0, 0.4]]


def heat_list(peak_at, n=100, total=1800.0):
    out = []
    for i in range(n):
        a, b = i * total / n, (i + 1) * total / n
        v = 0.25 + 0.15 * np.sin(i) ** 2
        if abs((a + b) / 2 - peak_at) < 30:
            v = 1.0
        out.append([a, b, float(v)])
    return out


def test_heat_level_and_audience_part():
    h = virality.Heat(heat_list(900))
    assert h.ok and h.level(880, 920) > 0.95 and h.level(100, 140) < 0.9
    assert virality.Heat(None).level(0, 10) is None and not virality.Heat([[0, 1, 1]]).ok
    sig, tr, n = make_stream(funny=(300,))
    ws = tr["segments"][0]["words"]
    hi = virality.rate(sig, ws, [], 280, 310, audience=1.0)
    lo = virality.rate(sig, ws, [], 280, 310, audience=0.0)
    none = virality.rate(sig, ws, [], 280, 310)
    assert hi["parts"]["chat"] > none["parts"]["chat"] > lo["parts"]["chat"]


def test_replay_heat_pulls_moment_up():
    sig, tr, n = make_stream(funny=(300, 900), boring=())
    s = settings(min_viral=0, clips=1)
    hints = {"heat": heat_list(900), "chapters": []}
    total0, _ = scoring.interest(sig, [], tr, s, "video", None)
    total1, parts1 = scoring.interest(sig, [], tr, s, "video", hints)
    assert "replay" in parts1
    assert total1[int(900 / BIN)] > total0[int(900 / BIN)] + 1
    _, _, _, (ms, _, _) = run(sig, tr, n, s, hints=hints)
    assert abs(ms[0]["peak"] - 900) < 15


def test_chapters_become_candidates_and_clip_stays_inside_chapter():
    sig, tr, n = make_stream(funny=(300, 700), boring=())
    s = settings(min_viral=0, clips=6)
    chapters = [{"s": 0.0, "title": "Старт"}, {"s": 270.0, "title": "Смешной момент"},
                {"s": 600.0, "title": "Ещё"}, {"s": 1200.0, "title": "Конец"}]
    _, _, _, (ms, _, _) = run(sig, tr, n, s, hints={"heat": [], "chapters": chapters})
    assert any("глава" in m["why"] for m in ms)
    bounds = [c["s"] for c in chapters] + [n * BIN]
    for m in ms:     # клип не перескакивает в другую тему
        k = max(i for i, b in enumerate(bounds[:-1]) if b <= m["peak"])
        assert bounds[k] - 0.5 <= m["start"] and m["end"] <= bounds[k + 1] + 0.5


def test_clip_length_is_always_within_40_55():
    """Под рекламную вставку клип не должен быть короче 40 с и длиннее 55 с, как бы ни легли паузы."""
    sig, tr, n = make_stream(funny=(300, 700, 1100, 1500), boring=(500, 900))
    s = settings(min_viral=0, clips=6, min_length=40, length=55)
    _, _, _, (ms, _, _) = run(sig, tr, n, s)
    assert len(ms) >= 4
    for m in ms:
        assert 40.0 <= m["end"] - m["start"] <= 55.0, m
