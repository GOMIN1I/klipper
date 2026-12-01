"""Музыкальная библиотека: темп/биты на синтетике, каталог, фильтры, pick(), импорт с дедупликацией.
Без сети; данные во временной папке (как в test_publish: подменяем paths.DATA и store)."""
import shutil
import wave

import numpy as np
import pytest

from klipper import music, paths
from klipper import store as kstore

SR = music.SR


def clicks(bpm, dur=30.0, off=0.3, accent=True, noise=0.01, sr=SR):
    rng = np.random.default_rng(0)
    y = rng.normal(0, noise, int(dur * sr)).astype(np.float32)
    p, t, i, L = 60.0 / bpm, off, 0, 400
    env = np.exp(-np.arange(L) / 80.0)
    while t < dur - 0.1:
        n = int(t * sr)
        a = 1.0 if (not accent or i % 4 == 0) else 0.5
        y[n:n + L] += (a * np.sin(2 * np.pi * 1000 * np.arange(L) / sr) * env).astype(np.float32)
        t += p
        i += 1
    return y


def write_wav(path, y, sr=SR):
    pcm = (np.clip(y, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


@pytest.fixture
def lib(tmp_path, monkeypatch):
    s = kstore.Store(tmp_path / "t.db")
    monkeypatch.setattr(kstore, "_store", s)
    monkeypatch.setattr(paths, "DATA", tmp_path)
    monkeypatch.setattr(music, "_emit", lambda *a, **k: None)
    return tmp_path


# --- темп и биты ---------------------------------------------------------------------------
@pytest.mark.parametrize("bpm", [90, 120, 150])
def test_tempo_clicks(bpm):
    f = music.features(clicks(bpm))
    r = music.tempo(f["oe"])
    # допускаем октаву у «сырого», но показываемый темп (80–160) должен совпасть
    assert abs(r["bpm"] - bpm) <= 2, r
    assert any(abs(r["bpm_raw"] * k - bpm) <= 2 for k in (0.5, 1, 2)), r
    assert 80 <= r["bpm"] <= 160


def test_tempo_octave_fold():
    r = music.tempo(music.features(clicks(70))["oe"])
    assert abs(r["bpm_raw"] - 70) <= 2 or abs(r["bpm_raw"] - 140) <= 2
    assert abs(r["bpm"] - 140) <= 3            # 70 показываем как 140 (диапазон показа 80–160)


@pytest.mark.parametrize("bpm", [90, 128])
def test_beats_aligned(bpm):
    off = 0.3
    y = clicks(bpm, off=off)
    a = music.analyze_signal(y, {})
    bt = np.array(a["beats"])
    grid = off + np.arange(int(30 * bpm / 60) + 2) * 60.0 / bpm
    err = np.abs(bt[:, None] - grid[None]).min(axis=1)
    assert len(bt) >= 0.9 * 30 * bpm / 60
    assert err.max() < 0.025                    # < 25 мс от настоящего щелчка
    ibi = np.diff(bt)
    assert abs(np.median(ibi) - 60.0 / bpm) < 0.01
    # сильные доли — каждый 4-й бит, на акцентированных щелчках (i % 4 == 0)
    sb = np.array(a["strong_beats"])
    k = np.rint((sb - off) / (60.0 / bpm)).astype(int)
    assert len(sb) >= 5 and np.all(k % 4 == 0)


def test_silence_does_not_crash():
    a = music.analyze_signal(np.zeros(SR * 5, dtype=np.float32), {})
    assert a["bpm"] == 0 and a["beats"] == []


# --- каталог, фильтры, pick ----------------------------------------------------------------
def fake(i, **kw):
    t = {"id": f"t{i}", "hash": f"h{i}", "title": f"Track {i}", "artist": "A", "filename": f"track{i}.mp3",
         "path": "", "energy": 0.5, "regularity": 0.6, "bpm": 120, "beats": [0.5, 1.0, 1.5, 2.0, 2.5],
         "strong_beats": [0.5, 2.5], "genre": "pop instrumental", "mood": "спокойный",
         "categories": ["universal"], "platforms": ["shorts", "tiktok"], "universal": True, "stream_vibe": None}
    t.update(kw)
    return t


@pytest.fixture
def cat(lib):
    fd = lib / "music" / "files"
    fd.mkdir(parents=True)
    tracks = [
        fake(1, genre="phonk", mood="агрессивный", energy=0.95, categories=["film", "series", "game"],
             universal=False),
        fake(2, genre="comedy background (Kevin MacLeod)", mood="дурашливый/goofy", categories=["stream"],
             platforms=["tiktok"], universal=False, stream_vibe="goofy", energy=0.3),
        fake(3, genre="slowed + reverb", mood="грустный", categories=["film", "series", "stream"],
             platforms=["tiktok"], universal=False, stream_vibe="sad_chill", energy=0.2),
        fake(4),
        fake(5, genre="brazilian phonk / funk", mood="агрессивный", energy=0.9,
             categories=["film", "series", "game"], universal=False),
    ]
    for t in tracks:
        p = fd / f"{t['id']}.mp3"
        p.write_bytes(b"x")
        t["path"] = str(p)
        t["field_src"] = {f: "auto" for f in music.CLASS_FIELDS}
    music._save(tracks)
    return tracks


def ids(r):
    return {t["id"] for t in r["items"]}


def test_catalog_filters(cat):
    assert music.catalog(None)["total"] == 5
    assert ids(music.catalog({"genre": "phonk"})) == {"t1"}
    assert ids(music.catalog({"category": "stream"})) == {"t2", "t3", "t4"}     # t4 — универсальный
    assert ids(music.catalog({"category": "stream", "strict": True})) == {"t2", "t3"}
    assert ids(music.catalog({"platform": "shorts"})) == {"t1", "t4", "t5"}
    assert ids(music.catalog({"mood": "грустный"})) == {"t3"}
    assert ids(music.catalog({"universal": True})) == {"t4"}
    assert ids(music.catalog({"q": "macleod"})) == {"t2"}
    item = music.catalog({"genre": "phonk"})["items"][0]
    assert "beats" not in item and item["beats_count"] == 5 and item["url"].startswith("http://127.0.0.1")


def test_pick_deterministic_and_filtered(cat):
    a = [music.pick("film", seed=s)["id"] for s in range(20)]
    b = [music.pick("film", seed=s)["id"] for s in range(20)]
    assert a == b
    assert set(a) <= {"t1", "t3", "t4", "t5"}               # фильмы: фонк, грустный эдит, универсальный
    assert "t2" not in a                                    # дурашливый стримовый — не для фильмов
    assert a.count("t1") + a.count("t5") > a.count("t3") + a.count("t4")    # фонк в приоритете
    s = [music.pick("stream", seed=i)["id"] for i in range(30)]
    assert set(s) <= {"t2", "t3", "t4"}
    assert music.pick("film", exclude=["t1", "t4", "t5"], seed=1)["id"] in {"t2", "t3"}   # запасной вариант
    assert music.pick("film", exclude=[t["id"] for t in cat]) is None
    tt = [music.pick("stream", platform="shorts", seed=i)["id"] for i in range(20)]
    assert set(tt) == {"t4"}
    epic = [music.pick("film", preset="epic", seed=i)["id"] for i in range(40)]
    static = [music.pick("film", preset="static", seed=i)["id"] for i in range(40)]
    assert epic.count("t4") < static.count("t4")


def test_preferences(cat):
    assert music.preference_weights() == {}
    for _ in range(6):
        music.record_choice("t1", kept=False)
    music.record_choice("t5", kept=True)
    w = music.preference_weights()
    assert w["t1"] < 0.5 and w["t5"] > 1.0
    a = [music.pick("film", seed=s)["id"] for s in range(40)]
    assert a.count("t5") > a.count("t1")


def test_update_get_beats_remove(cat):
    r = music.update("t4", {"genre": "rock", "categories": ["game"], "universal": False})
    assert r["genre"] == "rock" and r["categories"] == ["game"] and r["field_src"]["genre"] == "user"
    assert r["auto"] is False
    assert music.update("nope", {"genre": "x"})["error"]
    assert music.beats("t4", 1.0, 1.0) == [0.0, 0.5]
    assert music.strong_beats("t4", 2.0, 5.0) == [0.5]
    assert music.beats("missing", 0, 10) == []
    assert music.get("t4")["genre"] == "rock"
    assert music.remove("t4")["ok"]
    assert music.get("t4") is None and music.catalog()["total"] == 4


# --- импорт --------------------------------------------------------------------------------
def test_import_dedupe_and_copy(lib, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    write_wav(src / "phonk beat 120.wav", clicks(120, dur=12))
    write_wav(src / "sad slowed 90.wav", clicks(90, dur=12, off=0.5))
    shutil.copy(src / "phonk beat 120.wav", src / "zz copy of the same.wav")   # тот же контент
    (src / "notes.txt").write_text("не аудио")
    r = music.import_folder(str(src))
    assert r["added"] == 2 and r["skipped"] == 1, r
    t = music.catalog()["items"]
    assert len(t) == 2
    for x in t:
        assert str(lib / "music" / "files") in x["path"]
        assert x["filename"].endswith(".wav") and 0 <= x["energy"] <= 1
        assert x["field_src"]["genre"] == "auto" and x["auto"] is True
    by = {x["filename"]: x for x in t}
    assert abs(by["phonk beat 120.wav"]["bpm"] - 120) <= 2
    assert abs(by["sad slowed 90.wav"]["bpm"] - 90) <= 2
    # повторный импорт: всё пропущено; оригиналы на месте
    r2 = music.import_folder(str(src))
    assert r2["added"] == 0 and r2["skipped"] == 3
    assert (src / "phonk beat 120.wav").exists()
    # библиотека живёт без исходной папки
    shutil.rmtree(src)
    tid = t[0]["id"]
    assert len(music.waveform(tid, 100)) == 100
    assert max(music.waveform(tid, 50)) == 1.0
    assert music.get(tid)["beats"]


def test_import_errors_are_dicts(lib, tmp_path):
    assert "error" in music.import_folder(str(tmp_path / "nope"))
    (tmp_path / "empty").mkdir()
    assert "error" in music.import_folder(str(tmp_path / "empty"))


def test_judgement_marks_fields(lib, tmp_path):
    src = tmp_path / "s2"
    src.mkdir()
    write_wav(src / "Sneaky Snitch (Kevin MacLeod) - Background Music (HD).wav", clicks(87, dur=12))
    music.import_folder(str(src))
    t = music.catalog()["items"][0]
    assert t["genre"] == "comedy background (Kevin MacLeod)" and t["stream_vibe"] == "goofy"
    assert t["field_src"]["genre"] == "judgement" and t["auto"] is False
    assert t["auto_class"]["genre"] == "comedy background (Kevin MacLeod)"     # авто сохранено рядом
    r = music.update(t["id"], {"reset": True})
    assert r["field_src"]["genre"] == "judgement"           # сброс правок возвращает к суждению/авто
