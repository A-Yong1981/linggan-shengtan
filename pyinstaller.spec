# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 打包：pyinstaller pyinstaller.spec
# 打出来是 dist/灵感圣坛.exe（Windows）或 dist/灵感圣坛（Linux），单个文件。
# 注意：ffmpeg 与 yt-dlp 不打进 exe，需另装并放 PATH，或把 ffmpeg.exe / yt-dlp.exe 放到 exe 同目录（减小体积且方便随时更新）。

block_cipher = None

a = Analysis(
    ['app/main.py'],
    pathex=['.'],
    binaries=[],
    datas=[
        ('app/taxonomy.json', 'app'),
        ('app/prompt_library', 'app/prompt_library'),
        ('app/edit_tool_library', 'app/edit_tool_library'),
        ('web', 'web'),
    ],
    hiddenimports=[
        'uvicorn',
        'uvicorn.logging',
        'uvicorn.loops',
        'uvicorn.loops.auto',
        'uvicorn.protocols',
        'uvicorn.protocols.http',
        'uvicorn.protocols.http.auto',
        'uvicorn.protocols.http.h11_impl',
        'uvicorn.protocols.websockets',
        'uvicorn.protocols.websockets.auto',
        'uvicorn.lifespan',
        'uvicorn.lifespan.on',
        'fastapi',
        'multipart',
        'socks',
        'qrcode',
        'app.clients',
        'app.motion_export',
        'app.routers',
        'app.routers.admin',
        'app.routers.auth_api',
        'app.routers.files_api',
        'app.routers.items',
        'app.routers.mcp',
        'app.routers.relay_api',
        'app.routers.settings_api',
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=['yt_dlp', 'faster_whisper', 'torch', 'numpy', 'scipy', 'matplotlib', 'tkinter'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    name='灵感圣坛',
    debug=False,
    strip=False,
    upx=True,
    console=True,
)
