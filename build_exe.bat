@echo off
chcp 65001 >nul
REM Windows 打包：先 pip install -r requirements.txt，再跑本脚本
pip install -r requirements.txt
pip install pyinstaller
pyinstaller pyinstaller.spec
echo 打包完成：dist\灵感圣坛.exe
echo 注意：ffmpeg 需另装并放 PATH，或把 ffmpeg.exe 放到 exe 同目录
echo 运行：灵感圣坛.exe --host 127.0.0.1 --port 8080 --data-dir D:\灵感圣坛\data
pause
