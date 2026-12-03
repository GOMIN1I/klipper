"""Где что лежит: код, данные программы, логи, клипы."""
from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

from . import PLATFORM

try:
    VERSION = (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip()
except OSError:
    VERSION = "1.0.0"

ROOT = Path(__file__).resolve().parent.parent          # klipper-mac/
UI_DIR = ROOT / "ui"
FONTS_DIR = UI_DIR / "fonts"
MODELS_DIR = ROOT / "models"
YUNET = MODELS_DIR / "face_detection_yunet_2023mar.onnx"

from . import IS_WIN

HOME = Path.home()
if IS_WIN:
    _base = Path(os.environ.get("APPDATA") or HOME / "AppData" / "Roaming") / "Klipper"
else:
    _base = HOME / "Library" / "Application Support" / "Klipper"
DATA = Path(os.environ.get("KLIPPER_DATA", _base))
CACHE = DATA / "cache"            # аудио, транскрипты, скачанные видео
DOWNLOADS = CACHE / "downloads"
TRANSCRIPTS = CACHE / "transcripts"
ANIMS = CACHE / "anims"
TEMP = CACHE / "tmp"
USER_FONTS = DATA / "fonts"
WHISPER_MODELS = DATA / "whisper"
DB_PATH = DATA / "klipper.db"
LOG_DIR = (DATA if IS_WIN else HOME / "Library" / "Logs" / "Klipper")
LOG_FILE = LOG_DIR / "log.txt"
MOVIES = (HOME / "Videos" if IS_WIN else HOME / "Movies") / "Клиппер"

for _d in (DATA, CACHE, DOWNLOADS, TRANSCRIPTS, ANIMS, TEMP, USER_FONTS, WHISPER_MODELS, LOG_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def setup_logging() -> logging.Logger:
    log = logging.getLogger("klipper")
    if not log.handlers:
        log.setLevel(logging.INFO)
        h = logging.FileHandler(LOG_FILE, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        log.addHandler(h)
        if os.environ.get("KLIPPER_DEBUG"):
            log.addHandler(logging.StreamHandler())
    return log


def tool(name: str) -> str | None:
    """ffmpeg/ffprobe/yt-dlp: из папки программы (Windows), PATH, Homebrew или venv."""
    exe = name + (".exe" if IS_WIN else "")
    cands = [ROOT / "tools" / "ffmpeg" / "bin" / exe, DATA / "tools" / "ffmpeg" / "bin" / exe,
             shutil.which(name), f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}",
             Path(os.sys.executable).parent / exe]
    for cand in cands:
        if cand and Path(cand).exists():
            return str(cand)
    return None


FFMPEG = tool("ffmpeg") or "ffmpeg"
FFPROBE = tool("ffprobe") or "ffprobe"
# папку ffmpeg — в PATH процесса: yt-dlp, streamlink и прочие ищут ffmpeg только там
if Path(FFMPEG).is_file() and str(Path(FFMPEG).parent) not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = str(Path(FFMPEG).parent) + os.pathsep + os.environ.get("PATH", "")
