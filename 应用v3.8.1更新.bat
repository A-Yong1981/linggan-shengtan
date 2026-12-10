@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在应用灵感圣坛 v3.8.1 全量更新包...
python scripts\apply_v381_all_in_one.py
echo.
pause
