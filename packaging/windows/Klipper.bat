@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "VENV=%APPDATA%\Klipper\venv"
if not exist "%VENV%\Scripts\pythonw.exe" goto setup
if not exist "%VENV%\.ready" goto setup
start "" "%VENV%\Scripts\pythonw.exe" -m klipper.app %*
exit /b 0

:setup
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
if errorlevel 1 (
  echo.
  pause
  exit /b 1
)
start "" "%VENV%\Scripts\pythonw.exe" -m klipper.app %*
exit /b 0
