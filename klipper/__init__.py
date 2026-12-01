import os
import subprocess
import sys

os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
PLATFORM = "win" if IS_WIN else "mac" if IS_MAC else "linux"

if IS_WIN:
    # Без чёрных окон консоли у каждого ffmpeg/yt-dlp, когда программа запущена через pythonw.
    _Popen_init = subprocess.Popen.__init__

    def _quiet_init(self, *a, **kw):
        if "creationflags" not in kw:
            kw["creationflags"] = 0x08000000      # CREATE_NO_WINDOW
        _Popen_init(self, *a, **kw)

    subprocess.Popen.__init__ = _quiet_init
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
