@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set "PY_EXE="
if exist ".venv\Scripts\python.exe" set "PY_EXE=.venv\Scripts\python.exe"
if not defined PY_EXE where python >nul 2>nul && set "PY_EXE=python"
if not defined PY_EXE where py >nul 2>nul && set "PY_EXE=py -3"
if not defined PY_EXE (
  echo [X] Python not found. Install Python 3.10+ and tick "Add to PATH".
  pause
  exit /b 1
)
%PY_EXE% "scripts\local_launcher.py"
