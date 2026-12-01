"""Собирает Клиппер для Windows: папка dist/Клиппер-Windows и архив dist/Клиппер-Windows.zip.
Код тот же, что у Mac-версии, но без GORI Studio и Mac-only частей.
Запуск: python packaging/windows/build_windows.py"""
from __future__ import annotations

import shutil
import sys
import zipfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
DIST = SRC / "dist"
OUT = DIST / "Клиппер-Windows"

SKIP_DIRS = {".venv", "__pycache__", "tests", "packaging", "dist", ".pytest_cache", "dev", "docs", ".claude"}
SKIP_FILES = {"run.command", "requirements.txt", "pyproject.toml", "README.md",
              "klipper/integrations/gori.py", "klipper/engine/ocr.py", ".DS_Store"}


def copy_tree():
    if OUT.exists():
        shutil.rmtree(OUT)
    for p in SRC.rglob("*"):
        rel = p.relative_to(SRC)
        if any(part in SKIP_DIRS or part.endswith(".egg-info") for part in rel.parts):
            continue
        if rel.as_posix() in SKIP_FILES or p.name == ".DS_Store":
            continue
        dst = OUT / rel
        if p.is_dir():
            dst.mkdir(parents=True, exist_ok=True)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst)


def add_windows_files():
    shutil.copy2(HERE / "requirements-windows.txt", OUT / "requirements-windows.txt")
    # .bat — UTF-8 без BOM (в начале chcp 65001), .ps1 — UTF-8 с BOM (иначе PowerShell 5 ломает кириллицу)
    bat = (HERE / "Klipper.bat").read_text(encoding="utf-8").replace("\n", "\r\n")
    (OUT / "Клиппер.bat").write_bytes(bat.encode("utf-8"))
    ps = (HERE / "setup.ps1").read_text(encoding="utf-8").replace("\n", "\r\n")
    (OUT / "setup.ps1").write_bytes(ps.encode("utf-8-sig"))
    mcp = (HERE / "Klipper-MCP.bat").read_text(encoding="utf-8").replace("\n", "\r\n")
    (OUT / "Клиппер-MCP.bat").write_bytes(mcp.encode("utf-8"))
    readme = (HERE / "README-Windows.txt").read_text(encoding="utf-8").replace("\n", "\r\n")
    (OUT / "Прочитай меня.txt").write_bytes(readme.encode("utf-8-sig"))
    # иконка .ico для ярлыков
    from PIL import Image
    img = Image.open(SRC / "ui" / "icon.png").convert("RGBA")
    img.save(OUT / "ui" / "icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    # версия
    paths = OUT / "klipper" / "paths.py"
    paths.write_text(paths.read_text(encoding="utf-8"), encoding="utf-8")


def make_zip() -> Path:
    z = DIST / "Клиппер-Windows.zip"
    if z.exists():
        z.unlink()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in sorted(OUT.rglob("*")):
            if p.is_file():
                zf.write(p, Path("Клиппер") / p.relative_to(OUT))
    return z


def main():
    copy_tree()
    add_windows_files()
    z = make_zip()
    n = sum(1 for p in OUT.rglob("*") if p.is_file())
    print(f"Готово: {OUT} ({n} файлов)\nАрхив: {z} ({z.stat().st_size / 1e6:.1f} МБ)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
