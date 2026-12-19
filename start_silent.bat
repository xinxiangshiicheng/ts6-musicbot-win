@echo off
set "PYTHONUTF8=1"
if exist "%~dp0.venv\Scripts\python.exe" set "PATH=%~dp0.venv\Scripts;%PATH%"
cd /d "%~dp0bot"
python main.py > runtime.log 2>&1
