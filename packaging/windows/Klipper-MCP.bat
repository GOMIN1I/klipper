@echo off
rem MCP-сервер Клиппера для Claude Code (stdio). Регистрация (один раз, в PowerShell или cmd):
rem   claude mcp add klipper --scope user -- "C:\путь\к\Клиппер\Клиппер-MCP.bat"
cd /d "%~dp0"
set "VENV=%APPDATA%\Klipper\venv"
set "PYTHONUTF8=1"
if not exist "%VENV%\Scripts\python.exe" (
  echo Klipper is not set up yet: run Klipper.bat once. 1>&2
  exit /b 1
)
"%VENV%\Scripts\python.exe" -c "import mcp" 2>nul || "%VENV%\Scripts\python.exe" -m pip install -q "mcp>=2.3" 1>&2
"%VENV%\Scripts\python.exe" -m klipper.mcp_server
