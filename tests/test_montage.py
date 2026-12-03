from klipper.engine import montage, subrender


def test_presets_are_data():
    ps = montage.presets()
    assert {"epic", "music_cut", "static"} <= set(ps)
    for p in ps.values():
        for look, style in p["pairs"]:
            assert look in montage.looks()
            assert style in subrender.styles()


def test_segments_cut_long_pauses():
    words = [[0.0, 0.4, "a"], [0.5, 0.9, "b"], [3.0, 3.4, "c"], [3.5, 3.9, "d"]]
    segs = montage._segments_from_words(words, 0.0, 4.5, 0.6)
    assert len(segs) == 2 and segs[0][1] < 3.0 and segs[1][0] > 0.9


def test_tl_mapping():
    e = {"segments": [{"in": 0, "out": 2}, {"in": 5, "out": 7}]}
    assert montage.tl_duration(e) == 4
    assert montage.src_to_tl(e, 1) == 1
    assert montage.src_to_tl(e, 6) == 3
    assert montage.src_to_tl(e, 3) == 2      # в вырезанной паузе — начало следующего куска


def test_snap_to_beats():
    segs = montage._snap_segments([[0, 1.9], [3, 5]], [0, 0.5, 1.0, 1.5, 2.0, 2.5], 0.2)
    assert abs((segs[0][1] - segs[0][0]) - 2.0) < 1e-6


def test_build_edit_static_and_epic(monkeypatch):
    monkeypatch.setattr(montage, "_music_for", lambda *a, **k: None)
    words = [[10 + i * 0.4, 10.3 + i * 0.4, f"слово{i}"] for i in range(30)]
    ep = montage.build_edit(base="/x.mp4", offset=6.0, clip_start=10, clip_end=22, words=words, category="film",
                            preset_id="epic", seed=3, audio_beats=[1, 2, 3, 4, 5, 6, 7, 8])
    st = montage.build_edit(base="/x.mp4", offset=6.0, clip_start=10, clip_end=22, words=words, category="stream",
                            preset_id="static", seed=3, audio_beats=[1, 2, 3])
    assert not st["fx"]
    assert not any(f["type"] in ("zoom", "shake") for f in ep["fx"])     # эталон: без зума-пульса и тряски
    assert ep["subs"] and all(s["t1"] > s["t0"] for s in ep["subs"])
    assert st["subs"][0]["style"] == "pop_yellow"       # стрим в статичном — слово за словом


def test_keep_manual_on_preset_switch(monkeypatch):
    monkeypatch.setattr(montage, "_music_for", lambda *a, **k: None)
    words = [[10 + i * 0.4, 10.3 + i * 0.4, f"w{i}"] for i in range(20)]
    a = montage.build_edit(base="/x.mp4", offset=6.0, clip_start=10, clip_end=18, words=words, category="film",
                           preset_id="epic", seed=1)
    a["subs"][0].update(text="МОЙ ТЕКСТ", manual=True)
    b = montage.build_edit(base="/x.mp4", offset=6.0, clip_start=10, clip_end=18, words=words, category="film",
                           preset_id="static", seed=1, keep=a)
    assert any(s["text"] == "МОЙ ТЕКСТ" for s in b["subs"])
    assert "субтитры" in montage.manual_parts(a)


def test_sanitize():
    e = montage.sanitize({"segments": [{"in": -1, "out": 3}], "subs": [{"t0": 0, "t1": 9, "text": "x"}, {"t0": 1, "t1": 1, "text": "y"}],
                          "fx": [{"type": "zoom", "t0": 0, "t1": 1}, {"type": "bad", "t0": 0, "t1": 1}], "speed": 3}, 2.5)
    assert e["segments"][0]["in"] == 0 and e["segments"][0]["out"] == 2.5
    assert len(e["subs"]) == 1 and e["subs"][0]["t1"] == 2.5
    assert len(e["fx"]) == 1 and e["speed"] == 1.2


def test_subtitle_render_two_lines():
    img = subrender.render("so this all seems horrible".split(), "tech_two", accent=[1])
    assert img.getbbox() is not None


# --- 2.2: пресет «Стример», раскладка «вебка сверху + игра» ----------------------------------------------
def test_streamer_and_film_presets_exist():
    from klipper.engine import montage
    ps = montage.presets()
    assert {"streamer", "epic"} <= set(ps) and "film_edit" not in ps
    assert montage._resolved("film_edit", "film")["id"] == "epic"      # старые клипы с «Кино-эдитом»
    assert montage.DEFAULT_FOR["stream"] == "streamer" and montage.DEFAULT_FOR["video"] == "streamer"
    assert ps["streamer"]["cuts"]["mode"] == "none" and ps["streamer"]["music"]["auto"] is False
    assert not ps["streamer"]["motion"]["shake_every"] and not ps["streamer"]["motion"]["glow_every"]


def test_stack_frame_only_for_stream_and_video():
    from klipper.engine import montage
    for pid in ("epic", "music_cut", "static", "streamer"):
        assert montage._resolved(pid, "stream")["frame"] == "stack"
        assert montage._resolved(pid, "video")["frame"] == "stack"
    assert montage._resolved("epic", "film")["frame"] == "cinema"


def test_stack_geometry_cam_on_top_game_below_without_duplicate_cam():
    from klipper.engine import layout
    s = {"frame": "stack", "facecam": {"x": 0.0, "y": 0.42, "w": 0.2, "h": 0.2}}
    g = layout.stream_geo(s, 16 / 9)
    cam, game = g["pieces"]
    assert cam[4:8] == [0, 0, layout.W, layout.STACK_CAM_H]                 # вебка: сверху на всю ширину
    assert game[5] == layout.STACK_CAM_H and game[6] == layout.W            # игра сразу под ней
    assert game[0] >= 0.2 * layout.SRC_W - 1                                # кроп игры не захватывает вебку второй раз
    assert g["bg"] and g["cam"]["bottom"] is False


def test_find_cam_static_edges_on_synthetic_frames():
    import numpy as np
    from klipper.engine import facecam
    rng = np.random.default_rng(1)
    frames = []
    for _ in range(4):
        f = rng.integers(60, 200, (360, 640, 3), dtype=np.uint8)      # «игра» каждый кадр другая
        f[150:226, 0:130] = 15                                            # неподвижный тёмный блок вебки
        f[170:210, 50:90] = 200                                           # «лицо»
        frames.append(f)
    box = facecam._static_box(frames, 70, 190, 40, 40)
    assert box and abs(box["w"] - 130 / 640) < 0.03 and abs(box["y"] - 150 / 360) < 0.03


def test_react_layout_half_half_with_word_at_seam():
    """Реакция как в эталоне: вебка сверху, фильм снизу, слово на стыке, без хука и точек в конце слова."""
    from klipper.engine import montage
    from klipper.engine.subrender import clean_word
    p = montage.presets()["react"]
    assert p["frame"] == "react" and p.get("hook") is False
    y = montage.sub_y_for(p, {"path": "x"}, {"start": 0, "end": 1}, {}, "video")
    assert abs(y - montage.H // 2) < 40
    assert clean_word("останавливайся.", "lower", False, single=True) == "останавливайся"
    assert clean_word("что?!", "lower", False, single=True) == "что?!"
