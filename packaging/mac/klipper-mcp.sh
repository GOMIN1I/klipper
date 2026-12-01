#!/bin/bash
# MCP-сервер Клиппера для Claude Code (stdio). Регистрация:
#   claude mcp add klipper --scope user -- "/Applications/Клиппер.app/Contents/MacOS/klipper-mcp"
# stdout занят протоколом MCP — сообщения только в stderr.
HERE="$(cd "$(dirname "$0")/.." && pwd)"
APP="$HERE/Resources/app"
VENV="$HOME/Library/Application Support/Klipper/venv"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
if [ ! -x "$VENV/bin/python" ]; then
  echo "Клиппер ещё не настроен: открой Клиппер.app один раз, он поставит всё нужное." >&2
  exit 1
fi
if ! "$VENV/bin/python" -c "import mcp" 2>/dev/null; then
  "$VENV/bin/python" -m pip install -q "mcp>=2.3" >&2 || { echo "Не получилось поставить пакет mcp" >&2; exit 1; }
fi
cd "$APP" || exit 1
exec "$VENV/bin/python" -m klipper.mcp_server
