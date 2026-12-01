#!/bin/bash
# Клиппер для Mac: двойной клик — первый раз ставит всё нужное (несколько минут), потом сразу открывает окно.
cd "$(dirname "$0")" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

say_err() { osascript -e "display alert \"Клиппер\" message \"$1\"" >/dev/null 2>&1; echo "$1"; }

if ! command -v ffmpeg >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    echo "Ставлю ffmpeg через Homebrew (один раз)…"
    brew install ffmpeg || { say_err "Не получилось поставить ffmpeg. Открой Терминал и выполни: brew install ffmpeg"; exit 1; }
  else
    say_err "Нужен ffmpeg. Поставь Homebrew (brew.sh), затем в Терминале: brew install ffmpeg"
    exit 1
  fi
fi

PY=""
for c in python3.13 python3.12 /opt/homebrew/bin/python3 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  say_err "Нужен Python 3.11 или новее. В Терминале: brew install python@3.13"
  exit 1
fi

if [ ! -x .venv/bin/python ] || [ ! -f .venv/.ready ] || [ requirements.txt -nt .venv/.ready ]; then
  echo "Первый запуск: готовлю программу (это один раз, 2–5 минут)…"
  [ -x .venv/bin/python ] || "$PY" -m venv .venv || { say_err "Не получилось создать окружение Python"; exit 1; }
  .venv/bin/python -m pip install -q --upgrade pip
  .venv/bin/python -m pip install -q -r requirements.txt || { say_err "Не получилось скачать библиотеки. Проверь интернет и запусти ещё раз."; exit 1; }
  .venv/bin/python -m pip install -q -e . --no-deps >/dev/null 2>&1
  touch .venv/.ready
fi

if [ "$1" = "--hidden" ]; then
  exec .venv/bin/python -m klipper.app --hidden
fi
exec .venv/bin/python -m klipper.app "$@"
