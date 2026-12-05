"""Квизы: разбор списка, банки без повторов, шаблоны и настоящий рендер короткого видео."""
import json
import subprocess

import pytest

import klipper.quiz as Q
from klipper import paths
from klipper.quiz import render as R
from klipper.quiz.templates import TEMPLATES


@pytest.fixture(autouse=True)
def _used(tmp_path, monkeypatch):
    f = tmp_path / "used.json"
    monkeypatch.setattr(Q, "_used_file", lambda: f)
    from klipper.engine import adbreak
    monkeypatch.setattr(adbreak, "active", lambda mode=None: None)   # настоящие настройки рекламы не трогаем


def test_parse_english_star_and_pairs():
    r = Q.parse_text("english", "путешествовать | stay, sleep, *travel\nздание — building")
    a, b = r["questions"]
    assert a["options"][a["answer"]] == "travel" and len(a["options"]) == 3
    assert b["options"][b["answer"]] == "building" and len(set(b["options"])) == 3


def test_parse_check_and_test():
    r = Q.parse_text("check", "Столица Австралии? | *Канберра | Сидней | Мельбурн\nСколько граней у куба? — 6")
    assert r["questions"][0]["a"] == "Канберра" and r["questions"][1] == {"q": "Сколько граней у куба?", "a": "6"}
    t = Q.parse_text("test", "Ты: | Сова | Жаворонок\nА: ночной\nБ: утренний")
    assert t["questions"][0]["options"] == ["Сова", "Жаворонок"] and t["results"] == ["ночной", "утренний"]


def test_english_autofill_no_repeats_until_bank_ends():
    seen = set()
    for _ in range(6):
        f = Q.autofill("english", {"level": "B1", "count": 3}, mark=True)
        words = {q["options"][q["answer"]] for q in f["questions"]}
        assert not (words & seen)
        seen |= words
        for q in f["questions"]:
            assert len(set(q["options"])) == 3


def test_check_autofill_goes_easy_to_hard():
    f = Q.autofill("check", {"topic": "История", "count": 10}, mark=True)
    lv = [l for l, _ in f["_ids"]]
    assert len(f["questions"]) == 10 and lv == sorted(lv)


def test_banks_are_well_formed():
    ch = json.loads((Q.BANKS / "check.json").read_text(encoding="utf-8"))
    for topic, qs in ch.items():
        if topic.startswith("_"):
            continue
        assert len(qs) >= 20, topic
        for q in qs:
            assert len(q) == 5 and q[4] in (1, 2, 3) and len({q[1], q[2], q[3]}) == 3, q
    for t in json.loads((Q.BANKS / "persona.json").read_text(encoding="utf-8"))["tests"]:
        assert len(t["results"]) >= 2 and all(2 <= len(q) - 1 <= 4 for q in t["questions"])


def test_norm_keeps_right_answer_when_blank_option_removed():
    qs = Q._norm_questions("english", [{"word": "кошка", "options": ["", "dog", "cat"], "answer": 2}])
    assert qs[0]["options"][qs[0]["answer"]] == "cat"


@pytest.mark.parametrize("sec", ["english", "check", "test"])
def test_default_length_is_30_to_45(sec):
    f = Q.autofill(sec, Q.DEFAULTS[sec])
    fmt = Q.SECTIONS[sec]["format"]
    tpl = TEMPLATES[fmt]({**Q.DEFAULTS[sec], **f, "format": fmt})
    assert 30 <= tpl.duration <= 45, tpl.duration
    from klipper.quiz.render import ad_point
    at = ad_point(tpl)
    assert at is not None and at >= 12 and abs(at - tpl.duration / 2) < 6


def test_ad_inserted_mid_video(tmp_path, monkeypatch):
    from PIL import Image
    from klipper.engine import adbreak
    ad = tmp_path / "ad.png"
    Image.new("RGB", (600, 300), (255, 0, 80)).save(ad)
    cfg = {"on": True, "file": str(ad), "speed": 1.0, "size": 90, "y": 46, "volume": 100, "seconds": 3}
    monkeypatch.setattr(adbreak, "active", lambda mode=None: cfg)
    f = Q.autofill("english", Q.DEFAULTS["english"])
    spec = {**Q.DEFAULTS["english"], **f, "format": "english", "bg": "city", "music": False, "ad_on": True}
    r = R.render(spec, tmp_path / "a.mp4")
    assert r["ad_at"] and r["duration"] > 33


@pytest.mark.parametrize("fmt", ["english", "ladder", "persona"])
def test_frames_render_without_errors(fmt):
    sec = {"english": "english", "ladder": "check", "persona": "test"}[fmt]
    spec = {**Q.DEFAULTS[sec], **Q.autofill(sec, Q.DEFAULTS[sec]), "format": fmt}
    tpl = TEMPLATES[fmt](spec)
    for k in range(0, int(tpl.duration * 30), 37):
        fr = tpl.frame(k / 30)
        assert fr.size == (1080, 1920) and fr.mode == "RGBA"


def test_real_render_has_video_and_audio(tmp_path):
    spec = {"format": "english", "level": "A1", "timer": 2, "bg": "city", "music": False,
            "questions": [{"word": "кошка", "options": ["dog", "cat", "fish"], "answer": 1}]}
    r = R.render(spec, tmp_path / "q.mp4")
    out = subprocess.run([paths.FFPROBE, "-v", "error", "-show_entries", "stream=codec_type,width,height", "-of", "json",
                          r["file"]], capture_output=True, text=True).stdout
    st = json.loads(out)["streams"]
    assert {"video", "audio"} <= {s["codec_type"] for s in st}
    assert any(s.get("width") == 1080 and s.get("height") == 1920 for s in st)
    assert (tmp_path / "q.jpg").exists()
