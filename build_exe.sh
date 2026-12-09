#!/bin/bash
# Linux / macOS 打包：先 pip install -r requirements.txt，再跑本脚本
set -e
pip install -r requirements.txt
pip install pyinstaller
pyinstaller pyinstaller.spec
echo "打包完成：dist/灵感圣坛"
echo "注意：ffmpeg 需另装并放 PATH，或放 exe 同目录"
echo "运行：./dist/灵感圣坛 --host 127.0.0.1 --port 8080 --data-dir ./data"
