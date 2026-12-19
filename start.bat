@echo off
chcp 65001 >nul
set "PYTHONUTF8=1"
if exist "%~dp0.venv\Scripts\python.exe" set "PATH=%~dp0.venv\Scripts;%PATH%"
title TS6 Music Bot
cd /d "%~dp0"

echo ========================================
echo   TS6 Music Bot
echo ========================================
echo.

if not exist ".env" (
    echo [ERROR] .env not found!
    pause
    exit /b 1
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo [ERROR] FFmpeg not found in PATH!
    pause
    exit /b 1
)
echo [OK] FFmpeg

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found!
    pause
    exit /b 1
)

python -c "import aiohttp, asyncssh, yt_dlp, sounddevice" >nul 2>&1
if errorlevel 1 (
    echo [INFO] Installing dependencies...
    python -m pip install -r requirements.txt
)
echo [OK] Python deps

echo.
echo Starting bot... Press Ctrl+C to stop.
echo ========================================
echo.

cd /d "%~dp0bot"
python main.py

if errorlevel 1 (
    echo.
    echo [ERROR] Bot exited with error.
    pause
)
