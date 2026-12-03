"""Epic edit по золотому стандарту (docs/EPIC_EDIT_STANDARD.md)."""
import numpy as np

from klipper.engine import film, montage


def _tr(lines):
    segs = []
    for a, text in lines:
        ws, t = [], a
        for w in text.split():
            ws.append([t, t + 0.3, w, 1.0])
            t += 0.35
        segs.append({"s": a, "e": t, "text": text, "words": ws})
    return {"segments": segs}


def _vis(dur, action=()):
    t = np.arange(0, dur, 0.25)
    m = np.full(len(t), 0.02)
    for a, b in action:
        m[(t >= a) & (t <= b)] = 0.2
    return {"cuts": [float(x) for x in range(3, int(dur), 3)], "t": t, "motion": m, "bright": np.full(len(t), 0.3)}


def test_dialog_scene_hook_payoff_and_drop():
    lines = [(100, "Как нам это сделать?"), (103, "Отключаем купол по моему сигналу."), (107, "Открыть западный сектор."),
             (111, "Мой король, снять барьер?"), (114, "По моему сигналу."), (118, "Так пусть её конец будет славной."),
             (300, "и ещё что-то потом")]
    ms = film.dialog_moments(_tr(lines), None, _vis(400, [(121, 150)]), 400.0, 3)
    assert ms
    m = ms[0]
    assert abs(m["start"] - 100) < 0.01                       # начало — с хука-вопроса
    assert m["payoff_end"] < m["end"]                          # после развязки — кульминация
    assert m["why"].startswith("хук «Как нам это сделать?")


def test_no_hook_from_mid_thought():
    assert film._hook_score("и потом мы пошли") < 0.5
    assert film._hook_score("Простите, ваш друг часто он вот так?") >= 2


def test_dialog_segments_trim_pauses_and_quiet_drop():
    words = [[0.0, 0.4, "Как"], [0.5, 0.9, "нам?"], [3.5, 3.9, "Отключаем"], [4.0, 4.4, "купол."]]
    segs, drop = montage._dialog_segments(words, -0.5, 12.0, 4.4, None, 0.0)
    total_talk = sum(b - a for a, b, v in segs if v == 1.0)
    assert total_talk < 3.5                                     # тихая пауза 2,6 с ужата
    assert drop is not None and segs[-1][2] < 1.0               # кульминация — звук фильма тише, играет трек


def test_epic_build_edit_drop_effects(monkeypatch):
    monkeypatch.setattr(montage, "_music_for", lambda *a, **k: None)
    words = [[10 + i * 0.4, 10.3 + i * 0.4, f"слово{i}"] for i in range(20)] + [[18.0, 18.4, "Конец."]]
    e = montage.build_edit(base="/x.mp4", offset=6.0, clip_start=10, clip_end=30, words=words, category="film",
                           preset_id="epic", seed=3, payoff_end=18.4)
    types = [f["type"] for f in e["fx"]]
    assert "flash" in types and "zoom" not in types and "shake" not in types
    assert e["dialog"]["drop_t"] > 0
    assert e["segments"][-1].get("vol", 1) < 1


def test_forced_epic_does_not_apply_to_streams(monkeypatch):
    class S:
        def settings(self):
            return {"montage_force": "epic"}

        def get(self, *a, **k):
            return {}
    monkeypatch.setattr(montage, "store", lambda: S())
    assert montage.preset_for("film") == "epic"
    assert montage.preset_for("stream") != "epic"


def test_music_drop_lands_on_payoff_with_speedup(monkeypatch):
    """Видео ускорено ×1.03: дроп трека всё равно ровно на конце развязки (на экране)."""
    track = {"id": "t", "title": "x", "drop": 30.0}
    monkeypatch.setattr(montage, "_music_for", lambda *a, **k: track)
    monkeypatch.setattr(montage, "_music_beats", lambda tr, start, length: ([], []))
    words = [[10 + i * 0.4, 10.3 + i * 0.4, f"слово{i}"] for i in range(20)] + [[18.0, 18.4, "Конец."]]
    e = montage.build_edit(base="/x.mp4", offset=6.0, clip_start=10, clip_end=30, words=words, category="film",
                           preset_id="epic", seed=3, payoff_end=18.4)
    sp = e["speed"]
    assert sp > 1.0 and e["mirror"]
    on_screen = e["dialog"]["drop_t"] / sp
    assert abs((30.0 - e["music"]["start"]) - on_screen) < 0.01
