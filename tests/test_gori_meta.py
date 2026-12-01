import json
from pathlib import Path

from klipper.engine import meta, film
from klipper.integrations import gori

REF = Path(__file__).resolve().parent.parent.parent / "reference" / "gori_content_db.json"


def test_best_phrase_prefers_exclamation_near_peak():
    words = [[0, 1, "Ну"], [1, 2, "в"], [2, 3, "общем"], [3, 4, "так."], [10, 11, "Ого,"], [11, 12, "вот"],
             [12, 13, "это"], [13, 14, "поворот!"]]
    assert meta.best_phrase(words, peak_rel=12).startswith("Ого")


def test_local_meta_fields():
    m = meta.local_meta({"start": 0, "end": 30, "peak": 5}, [[0, 1, "Смотри,"], [1, 2, "какой"], [2, 3, "закат!"]],
                        "Влог из Сочи", "youtube", "https://youtu.be/x")
    assert m["top_text"] and m["hashtags"][0].startswith("#") and "https://youtu.be/x" in m["description"]


def test_episode_tag():
    assert film.episode_tag("Show.S01E03.1080p.mkv") == "S01E03"
    assert film.episode_tag("Сериал 2x05.mkv") == "S02E05"
    assert film.episode_tag("Сезон 1 Серия 7.mp4") == "S01E07"
    assert film.episode_tag("random.mkv", 4) == "S01E04"


def test_build_row_uses_live_schema_names(monkeypatch, tmp_path):
    db = json.loads(REF.read_text(encoding="utf-8"))
    gori._schema_cache.clear()
    monkeypatch.setattr(gori, "schema", lambda name="content": db)
    clip = {"file": str(tmp_path / "a.mp4"), "start": 61, "end": 95, "score": 7.5, "why": "смех", "text": "тест",
            "mode": "film", "series": "Сериал · S01E03", "src_title": "Show",
            "meta": {"title": "Заголовок", "hook": "Хук", "cta": "CTA", "hashtags": ["#a"], "description": "d", "lang": "ru"}}
    row = gori.build_row(clip, {"url": "/media/x.mp4", "name": "x.mp4"}, {"url": "/media/x.jpg"})
    ids = {p["name"]: p["id"] for p in db["schema"]}
    p = row["props"]
    assert row["db_id"] == "content" and row["title"] == "Заголовок" and row["cover"] == "/media/x.jpg"
    assert p[ids["Стадия"]] == "Готово к публикации"
    assert p[ids["Права"]] == "Не проверено — не публиковать"
    assert p[ids["Рубрика / серия"]] == "Сериал · S01E03"
    assert p[ids["Файлы"]][0]["url"] == "/media/x.mp4"
    assert p[ids["Формат"]] == "Short" and "TikTok" in p[ids["Платформы"]]
    assert row["content"][0]["type"] == "video"
