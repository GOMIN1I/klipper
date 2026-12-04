"""Система названий «Кто про что»: склонение, спикер, сущности, темы (v2.8)."""
import pytest

from klipper.engine import naming, ru_names


def W(text):
    t, out = 0.0, []
    for w in text.split():
        out.append([t, t + 0.3, w, 0.99])
        t += 0.35
    return out


@pytest.mark.parametrize("tokens,want", [
    (["Моргенштерн"], "Моргенштерна"), (["Моргенштерна"], "Моргенштерна"), (["Моргенштерном"], "Моргенштерна"),
    (["Моргенштерне"], "Моргенштерна"), (["Моргенштерну"], "Моргенштерна"),
    (["Канье", "Уэст"], "Канье Уэста"), (["Канье", "Уэсте"], "Канье Уэста"), (["Канье", "Уэста"], "Канье Уэста"),
    (["Полина", "Поберет"], "Полину Поберет"), (["Полины", "Поберет"], "Полину Поберет"), (["Полине", "Поберет"], "Полину Поберет"),
    (["Ксении", "Собчак"], "Ксению Собчак"), (["Путиным"], "Путина"), (["Дмитрием"], "Дмитрия"),
    (["Игорем", "Иванов"], "Игоря Иванова"), (["Никита", "Михалков"], "Никиту Михалкова"),
    (["Илья", "Варламов"], "Илью Варламова"), (["Марина", "Иванова"], "Марину Иванову"), (["Навальный"], "Навального"),
    (["Кушанашвили"], "Кушанашвили"), (["Тимати"], "Тимати"), (["Юрий", "Дудь"], "Юрия Дудя"),
])
def test_accusative(tokens, want):
    assert ru_names.accusative(tokens) == want


def test_first_name_and_gender():
    assert ru_names.first_name("Отара") == ("отар", "m")
    assert ru_names.first_name("Полине") == ("полина", "f")
    assert ru_names.first_name("Моргенштерн") == ("", "")


META = {"title": "сэйфспэйс: ОТАР КУШАНАШВИЛИ / Самый пошлый выпуск", "uploader": "Поперечный"}


def test_speaker_from_caps_title_and_host_excluded():
    sp = naming.speaker_of(META)
    assert sp.short == "Отар" and sp.full == "Отар Кушанашвили"
    assert naming.speaker_of({"title": "Интервью", "uploader": "Поперечный"}) is None


def test_speaker_from_description_and_setting():
    assert naming.speaker_of({"title": "Выпуск 5", "description": "Гость: Иван Ургант\nО чём..."}).short == "Иван"
    assert naming.speaker_of(META, {"speaker_name": "Моргенштерн"}).short == "Моргенштерн"


def test_title_kanye_and_morgenshtern():
    """Пример пользователя: Отар говорил про Канье Уэста и Моргенштерна → так и пишем."""
    speech = ("С чего вы вдруг решили, что я ругаю Канье Уэста, не слушав Канье Уэста? Я готовился к интервью. "
              "И Канье Уэста я изучил. А потом я изучил Моргенштерна, потому что мне хотелось понять, почему песня "
              "«Кадиллак» свела с ума всех. Даже с сатиром, которого знаешь, как облупленного.")
    r = naming.talk_title(words=W(speech), meta=META)
    assert r["text"] == "Отар про Канье Уэста и Моргенштерна"
    assert r["post_title"] == "Отар Кушанашвили про Канье Уэста и Моргенштерна"
    assert r["accent_words"] == 1


def test_title_person_in_question():
    speech = "Кто такая Полина Поберет? Ну так-то, понятно. И пока они говорят, про что он говорит вообще? Это факт, да."
    r = naming.talk_title(words=W(speech), meta=META)
    assert r["text"].startswith("Отар про Полину Поберет")


def test_title_topic_when_no_names():
    speech = "Я двадцать три раза был в суде. Суд решил так, суд решил иначе, и я снова пошёл в суд. Деньги тут ни при чём."
    r = naming.talk_title(words=W(speech), meta=META)
    assert r and r["text"] == "Отар про суды"


def test_speaker_and_host_never_become_the_topic():
    speech = "Отар Кушанашвили мне говорил, что Поперечный всё знает. Отар, ну расскажи. Отар сказал своё."
    r = naming.talk_title(words=W(speech), meta=META)
    assert r is None or ("Кушанашвили" not in r["about"] and "Поперечн" not in r["about"])


def test_host_question_has_no_speaker_name():
    speech = "Скажи, а как ты относишься к Моргенштерну? Ты слушал Моргенштерна? А что скажешь про Моргенштерна?"
    r = naming.talk_title(words=W(speech), meta=META)
    assert r and r["text"].startswith("Про Моргенштерна")


def test_no_title_without_substance():
    assert naming.talk_title(words=W("да ну вот так вот ладно хорошо давай"), meta=META) is None


def test_length_limit():
    speech = "Александр Невзоров и Константин Хабенский и Владимир Мединский обсуждали это. " * 3
    r = naming.talk_title(words=W(speech), meta=META)
    assert r is None or len(r["text"]) <= 48


def test_talk_vs_streamer_routing():
    from klipper.engine import pipeline
    talk = {"title": "ОТАР КУШАНАШВИЛИ / выпуск", "uploader": "Поперечный"}
    assert pipeline._is_talk(talk, W("Он говорил про суды и деньги"), "video", {"mode": "video"})
    assert pipeline._is_talk(talk, W("Он говорил про суды"), "podcast", {"mode": "video"})
    assert not pipeline._is_talk(talk, W("Он говорил про суды"), "stream", {"mode": "twitch"})
    assert not pipeline._is_talk({"title": "Братишкин проходит GTA 6", "uploader": ""}, W("баги в гта 6 исправили"), "video", {"mode": "video"})
    assert not pipeline._is_talk(talk, W("Зубарев смотрит"), "react", {"mode": "video"})
