import os
import subprocess
import sys

os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
PLATFORM = "win" if IS_WIN else "mac" if IS_MAC else "linux"

if IS_WIN:
    # Windows пишет текст в кодировке системы (cp1251), и любой эмодзи в названии видео («🚨») ронял нарезку
    # ('charmap' codec can't encode…). Свой код пишет UTF-8 явно (это проверяет тест), а дочерние процессы
    # (распознавание речи, yt-dlp) запускаем в режиме UTF-8.
    os.environ["PYTHONUTF8"] = "1"
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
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
