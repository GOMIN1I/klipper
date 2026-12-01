#!/bin/bash
# Запуск Клиппера из Клиппер.app. Код лежит в Contents/Resources/app,
# окружение Python — в ~/Library/Application Support/Klipper/venv (создаётся при первом запуске).
HERE="$(cd "$(dirname "$0")/.." && pwd)"
APP="$HERE/Resources/app"
DATA="$HOME/Library/Application Support/Klipper"
VENV="$DATA/venv"
LOG="$HOME/Library/Logs/Klipper/launcher.log"
mkdir -p "$DATA" "$(dirname "$LOG")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

alert() { osascript -e "display alert \"Клиппер\" message \"$1\" as critical" >/dev/null 2>&1; }
note()  { osascript -e "display notification \"$1\" with title \"Клиппер\"" >/dev/null 2>&1; }

if ! command -v ffmpeg >/dev/null 2>&1; then
  alert "Нужен ffmpeg. Открой Терминал и выполни: brew install ffmpeg (Homebrew: brew.sh). Потом запусти Клиппер снова."
  exit 1
fi

STAMP="$VENV/.ready-$(shasum "$APP/requirements.txt" | cut -c1-10)"
if [ ! -x "$VENV/bin/python" ] || [ ! -f "$STAMP" ]; then
  PY=""
  for c in python3.13 python3.12 /opt/homebrew/bin/python3 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      PY="$c"; break
    fi
  done
  if [ -z "$PY" ] && [ ! -x "$VENV/bin/python" ]; then
    alert "Нужен Python 3.11 или новее. В Терминале: brew install python@3.13"
    exit 1
  fi
  note "Первый запуск: готовлю программу, это 2–5 минут. Окно откроется само."
  {
    [ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
    "$VENV/bin/python" -m pip install -q --upgrade pip
    "$VENV/bin/python" -m pip install -q -r "$APP/requirements.txt"
  } >>"$LOG" 2>&1 || { alert "Не получилось скачать библиотеки. Проверь интернет и запусти Клиппер ещё раз."; exit 1; }
  rm -f "$VENV"/.ready-*
  touch "$STAMP"
fi

cd "$APP" || exit 1
exec "$VENV/bin/python" -m klipper.app "$@" >>"$LOG" 2>&1
