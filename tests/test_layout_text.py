from klipper import settings as st
from klipper.engine import layout, text


def S(**kw):
    s = st.merged({})
    s.update(kw)
    return s


def test_cam_layout_top_and_bottom():
    g = layout.stream_geo(S(frame="cam", cam_pos="top"), 16 / 9)
    cam = g["cam"]
    assert cam["y"] == 0 and cam["game_y"] == cam["h"] and cam["game_h"] == 1920 - cam["h"]
    assert 400 <= cam["h"] <= 800 and cam["h"] % 2 == 0
    g2 = layout.stream_geo(S(frame="cam", cam_pos="bottom", cam_height=30), 16 / 9)
    c2 = g2["cam"]
    assert c2["bottom"] and c2["h"] == 576 and c2["y"] == 1920 - 576 and c2["game_y"] == 0
    for p in g["pieces"] + g2["pieces"]:
        assert p[2] > 0 and p[3] > 0 and p[6] > 0 and p[7] > 0


def test_game_crop_keeps_aspect_and_inside_frame():
    for zoom in (0, 25, 50):
        x, y, w, h = layout.game_crop(S(crop_zoom=zoom, crop_x=100, crop_y=0), 16 / 9, 1080, 1360)
        assert abs(w / h - 1080 / 1360) < 1e-6
        assert 0 <= x and x + w <= 1920 + 1e-6 and 0 <= y and y + h <= 1080 + 1e-6


def test_fill_and_blur_layouts():
    g = layout.stream_geo(S(frame="fill", fill_blur=True, fill_band=12), 16 / 9)
    band = layout.fill_band(S(frame="fill", fill_blur=True, fill_band=12))
    assert band == 230 and g["pieces"][0][5] == band and g.get("bg")
    b = layout.stream_geo(S(frame="blur"), 16 / 9)
    assert b["pieces"][0][7] == 608 and b["pieces"][0][5] == (1920 - 608) // 2


def test_anim_fill_makes_filler():
    g = layout.stream_geo(S(frame="cam", game_fill="anim"), 16 / 9)
    assert g["filler"][1] == g["cam"]["game_y"] and len(g["pieces"]) == 1


def test_subtitles_avoid_caption_and_stay_on_screen():
    s = S(frame="cam", sub_position="top", sub_size=78)
    cam = layout.cam_box(s, 16 / 9)
    cap = (cam["border"] + 40, 100)
    base = layout.subtitle_base(s, cam, cap)
    assert base - 78 * 0.6 > cap[0] + cap[1] / 2 - 1
    assert layout.clamp_y(base, 99999, 78) <= 1920 - 47


def test_video_layout_stack_and_split():
    lay = layout.video_layout(S(v_top_mode="auto", v_bottom_text="Полное видео на канале", v_zoom=20), 16 / 9)
    assert lay["top_y"] < lay["top"] < lay["bottom_y"]
    assert lay["height"] == layout.even(1080 / (16 / 9) * 1.2)
    sp = layout.video_layout(S(v_split=True, v_split_pos="bottom", v_split_h=40), 16 / 9)
    assert sp["split"] and sp["video"] == [1920 - 768, 768] and sp["area"] == [0, 1920 - 768]


def test_random_fx_respects_flags():
    assert layout.random_fx(S()) == {}
    fx = layout.random_fx(S(fx_hue=True, fx_hue_max=10, fx_tilt=True, fx_tilt_max=1.0, fx_border=True))
    assert 3 <= abs(fx["hue"]) <= 10 and 0.3 <= abs(fx["tilt"]) <= 1.0 and fx["border"]["width"] == 12
    assert layout.zoom_factor(fx) > 1


def test_phrases_and_states():
    words = [[0.0, 0.3, "вот"], [0.3, 0.6, "это"], [0.6, 1.0, "поворот!"], [2.0, 2.4, "дальше"]]
    ph = text.phrases(words)
    assert [len(p) for p in ph] == [3, 1]
    st_ = text.subtitle_states(words, 5.0)
    assert st_[0][:2] == (0.0, 0.3) and st_[2][3] == 2 and st_[-1][2][0][2] == "дальше"
    assert all(b > a for a, b, *_ in st_)


def test_censor():
    assert text.censor("блять!") .startswith("б*")
    assert text.censor("привет") == "привет"


def test_build_track(tmp_path):
    words = [[0.0, 0.5, "раз"], [0.5, 1.0, "два"]]
    lst = text.build_track(tmp_path, 3.0, None, words, S(), 960)
    body = lst.read_text()
    assert body.startswith("ffconcat version 1.0") and "duration" in body
    total = sum(float(x.split()[1]) for x in body.splitlines() if x.startswith("duration"))
    assert abs(total - 3.5) < 0.01
