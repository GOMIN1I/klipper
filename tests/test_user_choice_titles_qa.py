"""Выбор пользователя сильнее пресета, умные названия, чек-лист самопроверки (v2.7)."""
from klipper.engine import headline, montage, qa, titles


# --- выбор пользователя ------------------------------------------------------------------------------
def test_footage_choice_overrides_plain_preset():
    p = montage._resolved("streamer", "video")
    assert p["frame"] == "stack"
    ch = montage.user_choice({"v_split": True}, "video", p)
    assert ch["frame"] == "footage" and ch["user_footage"]
    assert montage._resolved("streamer", "video", ch)["frame"] == "footage"


def test_footage_choice_off_or_special_frames_untouched():
    p = montage._resolved("streamer", "video")
    assert montage.user_choice({"v_split": False}, "video", p) == {}
    cinema = {"frame": "cinema"}
    assert montage.user_choice({"v_split": True}, "video", cinema) == {}
    assert montage.user_choice({"v_split": True}, "twitch", p) == {}


def test_forced_preset_wins_in_any_category(monkeypatch):
    class S:
        def settings(self):
            return {"montage_force": "podcast"}
    monkeypatch.setattr(montage, "store", lambda: S())
    monkeypatch.setattr(montage, "_prefs", lambda: {})
    assert montage.preset_for("video") == "podcast"          # раньше игнорировался: «подкаст» только для категории podcast
    assert montage.preset_for("film") == "podcast"


def test_epic_never_forced_on_streams(monkeypatch):
    class S:
        def settings(self):
            return {"montage_force": "epic"}
    monkeypatch.setattr(montage, "store", lambda: S())
    monkeypatch.setattr(montage, "_prefs", lambda: {})
    assert montage.preset_for("stream") != "epic"


# --- названия -----------------------------------------------------------------------------------------
def W(text, gap=0.1):
    t, out = 0.0, []
    for w in text.split():
        out.append([t, t + 0.3, w, 0.99])
        t += 0.3 + (0.9 if w[-1] in ".?!" else gap)
    return out


def test_title_ok_rejects_bad_titles():
    for bad in ["Кто -то подавал несколько раз из них? |", "За кого я выдам дочь? | Поперечный",
                "Даже с сатиром, которого знаешь, как", "Потому что так было", "Привет", "Смешно 😂 очень", ""]:
        assert not headline.title_ok(bad)[0], bad


def test_title_ok_accepts_good_titles():
    for good in ["Почему он ушёл из «Спартака»?", "23 суда и ни одного проигрыша", "Кто такая Полина Поберет?"]:
        assert headline.title_ok(good)[0], good


def test_headline_is_a_complete_thought_not_first_words():
    speech = ("Ну, значит, так. Я не знаю, что такое скучно, потому что у меня целый день. "
              "Олег Дерипаска подает на всех в суд. А кто подавал несколько раз из них? "
              "Двадцать три раза я был в суде, проиграл только один.")
    t = headline.make(words=W(speech), source_title="сэйфспэйс: ОТАР КУШАНАШВИЛИ / Самый пошлый выпуск")
    assert t and headline.title_ok(t)[0]
    assert len(t) <= 48
    assert not t.lower().startswith("ну")


def test_headline_never_has_mat_or_pipe():
    speech = "Блядь, он просто нахуй ушёл. Это было очень странно, правда? Сука, я не знаю."
    t = headline.make(words=W(speech))
    assert "|" not in t and "блядь" not in t.lower() and "нахуй" not in t.lower()


def test_guest_name_from_caps_title():
    assert headline.guest_name("сэйфспэйс: ОТАР КУШАНАШВИЛИ / выпуск") == "Кушанашвили"
    assert headline.guest_name("обычное название без имён") == ""


def test_fallback_strips_channel_tail_and_never_speech_noise():
    t = titles.fallback_hook(title="Сейчас, как и, ну, старик | Поперечный", source_title="ОТАР КУШАНАШВИЛИ / Выпуск")
    assert "|" not in t and "ну," not in t and t


# --- чек-лист --------------------------------------------------------------------------------------------
def test_playbook_has_checklist_examples_and_commands():
    pb = qa.playbook()
    ids = {c["id"] for c in pb["checklist"]}
    assert {"title", "layout", "footage", "subs", "settings", "file", "audio"} <= ids
    assert pb["title_examples"]["good"] and pb["title_examples"]["bad"] and pb["commands"]["check_last"]
    for b in pb["title_examples"]["bad"]:
        assert not headline.title_ok(b["text"])[0], b["text"]      # плохие примеры из памятки реально отвергаются
    for g in pb["title_examples"]["good"]:
        assert headline.title_ok(g)[0], g


def test_qa_footage_requested_but_missing_is_flagged(tmp_path):
    f = tmp_path / "x.mp4"
    f.write_bytes(b"0" * 10)                                 # пустой файл → сразу «файл целый: нет»
    r = qa.check_clip({"file": str(f), "edit": {}}, {"v_split": True})
    assert not r["ok"] and "file" in r["failed"]


def test_wants_footage_from_plan_or_settings():
    assert qa.wants_footage({"mode": "video", "edit": {"plan": {"footage": True}}}, {})
    assert qa.wants_footage({"mode": "video", "edit": {}}, {"v_split": True})
    assert not qa.wants_footage({"mode": "video", "edit": {"plan": {"footage": False}}}, {"v_split": False})


def test_job_settings_beat_global_for_forced_preset(monkeypatch):
    class S:
        def settings(self):
            return {"montage_force": ""}
    monkeypatch.setattr(montage, "store", lambda: S())
    monkeypatch.setattr(montage, "_prefs", lambda: {})
    assert montage.preset_for("video", {"montage_force": "podcast"}) == "podcast"     # переопределение задания
    assert montage.preset_for("video") != "podcast"
