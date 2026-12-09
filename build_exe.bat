@echo off
chcp 65001 >nul
REM Windows 打包：优先使用本地 .venv，若无则使用系统 python
if exist ".venv\Scripts\python.exe" (
    set "PY_EXE=.venv\Scripts\python.exe"
) else (
    set "PY_EXE=python"
)
"%PY_EXE%" -m pip install -r requirements.txt
"%PY_EXE%" -m pip install pyinstaller
"%PY_EXE%" -m PyInstaller --noconfirm --clean pyinstaller.spec
echo 打包完成：dist\灵感圣坛.exe
echo 注意：ffmpeg 需另装并放 PATH，或把 ffmpeg.exe 放到 exe 同目录
echo 运行：dist\灵感圣坛.exe --host 127.0.0.1 --port 8080 --data-dir D:\AiData\linggan-shengtan\data
pause
