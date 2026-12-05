"""Спонсорский баннер: куда ставится, куда нет, лимит ускорения, пауза ролика на время рекламы."""
import json
import subprocess

import numpy as np
import pytest

from klipper import paths
from klipper.engine import adbreak


@pytest.mark.parametrize("clip,ok", [
    ({"mode": "twitch", "category": "stream", "montage": {"preset": "streamer"}}, True),
    ({"mode": "video", "category": "podcast"}, True),
    ({"mode": "film", "category": "film"}, False),
    ({"mode": "video", "category": "react", "montage": {"preset": "react"}}, False),
    ({"mode": "video", "category": "video", "edit": {"preset": "epic"}}, False),
    ({"mode": "video", "category": "series"}, False),
])
def test_eligible_skips_films_series_and_reactions(clip, ok):
    assert adbreak.eligible(clip, threshold=0) is ok


@pytest.mark.parametrize("score,ok", [(74, False), (75, True), (83, True), (None, True)])
def test_only_clips_rated_75_and_up(score, ok):
    clip = {"mode": "twitch", "category": "stream", "viral": {"score": score} if score is not None else None}
    assert adbreak.eligible(clip, threshold=75) is ok


def test_speed_capped_at_1_1(monkeypatch):
    class S:
        def settings(self):
            return {"ad_on": True, "ad_file": "x.mov", "ad_speed": 2.0, "ad_volume": 100}
    import klipper.store as store
    monkeypatch.setattr(store, "get", lambda: S())
    assert adbreak.config()["speed"] == pytest.approx(1.1)


def _probe(f):
    out = subprocess.run([paths.FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(f)],
                         capture_output=True, text=True).stdout
    return float(json.loads(out)["format"]["duration"])


def test_insert_pauses_clip_and_plays_ad_sound(tmp_path):
    clip, ad = tmp_path / "c.mp4", tmp_path / "ad.mp4"
    subprocess.run([paths.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=540x960:r=30:d=14",
                    "-f", "lavfi", "-i", "sine=f=300:d=14", "-shortest", "-c:v", "libx264", "-c:a", "aac", str(clip)], check=True)
    subprocess.run([paths.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=400x200:r=30:d=3",
                    "-f", "lavfi", "-i", "sine=f=1000:d=3", "-shortest", "-c:v", "libx264", "-c:a", "aac", str(ad)], check=True)
    cfg = {"on": True, "file": str(ad), "speed": 1.0, "size": 90, "y": 46, "volume": 100, "seconds": 3}
    d = adbreak.insert(clip, cfg, 7.0)
    assert d == pytest.approx(3.0, abs=0.15)
    assert _probe(clip) == pytest.approx(17.0, abs=0.3)
    # во время рекламы слышен звук баннера (1 кГц), а не ролика (300 Гц)
    raw = subprocess.run([paths.FFMPEG, "-v", "error", "-ss", "8", "-t", "1", "-i", str(clip), "-ac", "1", "-ar", "8000",
                          "-f", "s16le", "-"], capture_output=True).stdout
    a = np.frombuffer(raw, np.int16).astype(float)
    spec = np.abs(np.fft.rfft(a))
    freqs = np.fft.rfftfreq(len(a), 1 / 8000)
    assert abs(freqs[spec.argmax()] - 1000) < 30
    # кадр рекламы: в центре непрозрачный красный баннер
    png = tmp_path / "f.png"
    subprocess.run([paths.FFMPEG, "-v", "error", "-y", "-ss", "8.5", "-i", str(clip), "-frames:v", "1", str(png)], check=True)
    from PIL import Image
    px = Image.open(png).convert("RGB").getpixel((270, 440))
    assert px[0] > 200 and px[1] < 60


def test_insert_works_with_non_square_pixels(tmp_path):
    clip, ad = tmp_path / "c.mp4", tmp_path / "ad.png"
    subprocess.run([paths.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=540x960:r=30:d=14,setsar=2961/2960",
                    "-f", "lavfi", "-i", "sine=f=300:d=14", "-shortest", "-c:v", "libx264", "-c:a", "aac", str(clip)], check=True)
    from PIL import Image
    Image.new("RGB", (400, 200), (255, 0, 0)).save(ad)
    cfg = {"on": True, "file": str(ad), "speed": 1.0, "size": 90, "y": 46, "volume": 100, "seconds": 3}
    assert adbreak.insert(clip, cfg, 7.0) == pytest.approx(3.0, abs=0.15)
