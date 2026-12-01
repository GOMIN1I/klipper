import numpy as np

from klipper.engine import dopamine, uniq, virality


def test_uniq_params_deterministic_and_scaled():
    lv = uniq.PROFILES["hard"]
    a, b = uniq.params(lv, 5), uniq.params(lv, 5)
    a.pop("created"), b.pop("created")
    assert a == b
    assert uniq.params(uniq.PROFILES["off"], 5) == {"seed": 5}
    light = uniq.strength(uniq.params(uniq.PROFILES["light"], 9))
    hard = uniq.strength(uniq.params(uniq.PROFILES["hard"], 9))
    assert hard > light > 0


def test_uniq_filters_shape():
    p = uniq.params(uniq.PROFILES["hard"], 3)
    vf = uniq.video_filters(p, 1080, 1920)
    assert any(f.startswith("scale=") for f in vf) and any(f.startswith("crop=1080:1920") for f in vf)
    af = uniq.audio_filters(p)
    assert any("atempo" in f for f in af)
    assert "-map_metadata" in uniq.output_args(p)


def test_atempo_chain_limits():
    assert uniq._atempo(1.0) == []
    assert uniq._atempo(3.0)[0] == "atempo=2.0"


def test_levels_custom():
    lv = uniq.levels_of({"uq_profile": "custom", "uq_levels": {"zoom": 10, "mirror": 99}})
    assert lv["zoom"] == 10 and lv["mirror"] == 10


def test_dopamine_beats_and_filters():
    t = np.arange(0, 60, 0.5)
    sig = {"t": t, "laugh": np.where((t > 20) & (t < 21), 3.5, 0.0), "loud": np.where((t > 30) & (t < 31), 3.0, 0.0),
           "scream": np.zeros_like(t), "impact": np.zeros_like(t)}
    b = dopamine.beats(sig, None, None, 10, 40)
    kinds = {x["kind"] for x in b}
    assert {"laugh", "loud"} <= kinds
    assert all(0 <= x["t"] <= 30 for x in b)
    vf = dopamine.video_filters(b, {"dp_punch": True, "dp_flash": True, "dp_intensity": 6}, 1080, 1920)
    assert vf[0].startswith("zoompan=") and "drawbox" in vf[1]
    assert dopamine.video_filters([], {"dp_punch": True}, 1080, 1920) == []


def test_virality_range():
    t = np.arange(0, 60, 0.5)
    sig = {"t": t, "loud": np.sin(t), "laugh": np.where((t > 20) & (t < 22), 3.0, 0.0)}
    words = [[10 + i * 0.4, 10.3 + i * 0.4, "слово"] for i in range(50)]
    r = virality.rate(sig, words, None, 10, 35)
    assert 0 <= r["score"] <= 100 and r["grade"] in "SABCD"
    quiet = virality.rate(sig, [], None, 10, 80)
    assert quiet["score"] < r["score"]
