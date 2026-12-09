# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 打包：pyinstaller pyinstaller.spec
# 打出来是 dist/灵感圣坛.exe（Windows）或 dist/灵感圣坛（Linux），单个文件。
# 注意：ffmpeg 不打进 exe，需另装并放 PATH，或放 exe 同目录。
block_cipher = None
a = Analysis(
    ['app/main.py'],
    pathex=[],
    binaries=[],
    datas=[('app/taxonomy.json', 'app'), ('app/prompt_library', 'app/prompt_library'),
           ('app/edit_tool_library', 'app/edit_tool_library'), ('web', 'web')],
    hiddenimports=[
        'uvicorn', 'uvicorn.logging', 'uvicorn.loops', 'uvicorn.loops.auto',
        'uvicorn.protocols', 'uvicorn.protocols.http', 'uvicorn.protocols.http.auto',
        'uvicorn.lifespan', 'uvicorn.lifespan.on',
        'fastapi', 'multipart', 'qrcode',
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz, a.scripts, a.binaries, a.zipfiles, a.datas,
    name='灵感圣坛',
    debug=False,
    strip=False,
    upx=True,
    console=True,
)
