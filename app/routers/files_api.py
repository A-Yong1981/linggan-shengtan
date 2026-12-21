"""原 app/main.py 里的 /files/{path} 静态素材文件服务，原样搬运，逻辑不变
（路径穿越防护 + 只放行图片扩展名 + 原图仅创作者可见）。

本文件开始使用 ERROR_CODES.md 里约定的 error_code 字段（在原有 {"ok": False, "error": "..."}
基础上加一个稳定的英文错误码，方便调用方按码分支处理，不用解析中文文案）。
"""
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

from ..config import get_library_dir
from ..deps import creator_authed

router = APIRouter()

_SERVABLE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}


@router.get(
    "/files/{file_path:path}",
    summary="读取素材库里的图片文件",
    description=(
        "按相对路径返回素材库目录下的图片文件。做了路径穿越防护（解析后必须仍在素材库目录内），"
        "只放行常见图片扩展名；文件名以 original 开头的原图只有创作者（已鉴权）能看。"
    ),
)
def serve_library_file(file_path: str, request: Request):
    lib_root = get_library_dir().resolve()
    target = (lib_root / file_path).resolve()
    try:
        target.relative_to(lib_root)
    except ValueError:
        return JSONResponse({"ok": False, "error": "非法路径", "error_code": "INVALID_PATH"}, status_code=403)
    if target.suffix.lower() not in _SERVABLE_EXTS:
        return JSONResponse({"ok": False, "error": "不允许访问该类型文件", "error_code": "FORBIDDEN_FILE_TYPE"}, status_code=403)
    if target.name.lower().startswith("original") and not creator_authed(request):
        return JSONResponse({"ok": False, "error": "原图仅创作者可查看", "error_code": "FORBIDDEN_ORIGINAL"}, status_code=403)
    if not target.is_file():
        return JSONResponse({"ok": False, "error": "文件不存在", "error_code": "FILE_NOT_FOUND"}, status_code=404)
    return FileResponse(str(target))
