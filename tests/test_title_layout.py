from pathlib import Path

from klipper.engine import montage, titles, text


def test_cam_must_be_in_corner():
    assert montage._cam_in_corner({"x": 0.0, "y": 0.0, "w": 0.26, "h": 0.26})
    assert montage._cam_in_corner({"x": 0.74, "y": 0.74, "w": 0.26, "h": 0.26})
    assert not montage._cam_in_corner({"x": 0.4, "y": 0.3, "w": 0.2, "h": 0.3})     # человек на общем плане подкаста


def test_title_never_empty():
    t = titles.fallback_hook(title="Тебе известно состояние отчаяния? 💀", words=[], source_title="Большое интервью")
    assert t and "💀" not in t                                  # запасное название строится по источнику, не по обрывку речи
    assert titles.fallback_hook(title="", phrase="", words=[[0, 1, "привет"], [1, 2, "как"], [2, 3, "дела"]])
    assert titles.fallback_hook(source_title="ОТАР КУШАНАШВИЛИ / Самый пошлый выпуск")


def test_hook_png_fits_band(tmp_path: Path):
    png, y = text.hook_png("Евроспорт, нормальная ситуация, Манчестер Юнайтед", tmp_path / "h.png", accent_words=1)
    from PIL import Image
    h = Image.open(png).size[1]
    assert y + 40 >= 140 and y + h - 40 <= montage.HOOK_SHIFT      # сама плашка (без поля тени) внутри полосы, под шапкой
