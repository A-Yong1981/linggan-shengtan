@echo off
chcp 65001 >nul
REM Windows 单文件打包：先安装依赖，再构建 dist\灵感圣坛.exe
pip install -r requirements.txt
pip install pyinstaller
pyinstaller --clean pyinstaller.spec
echo.
echo 打包完成：dist\灵感圣坛.exe
echo 注意：
echo   1. ffmpeg.exe / ffprobe.exe 需在 PATH 中或放到 dist\ 同目录（视频抽帧用）
echo   2. yt-dlp.exe 建议放到 dist\ 同目录（或加入 PATH），已从 exe 排除以大幅减小体积并方便随时升级
echo 运行：dist\灵感圣坛.exe --host 0.0.0.0 --port 8080 --data-dir D:\灵感圣坛\data
pause
