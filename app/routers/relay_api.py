"""原 app/main.py 里的 /health 与 /api/relay 接口，原样搬运，逻辑不变。"""
from fastapi import APIRouter, Request

from .. import auth, db
from ..config import VERSION, get_data_dir
from ..deps import authed, req_relay
from ..relay import detect_relay, save_relay_settings
from fastapi.responses import JSONResponse

router = APIRouter()


@router.get("/health")
def health(request: Request):
    relay = detect_relay(
        request_headers=dict(request.headers),
        request_scheme=request.url.scheme,
        include_internal_paths=authed(request),
    )
    base = relay["effective_base_url"]
    return {
        "ok": True,
        "service": "linggan-shengtan",
        "version": VERSION,
        "data_dir": str(get_data_dir()) if authed(request) else "",
        "count": db.count_items(),
        "auth_mode": auth.auth_mode(),
        "relay_detected": relay["detected"],
        "public_url": relay["public_url"],
        "mcp_url": f"{base}/mcp" if base else "",
        "api_base_url": f"{base}/api" if base else "",
        "files_base_url": f"{base}/files" if base else "",
        "relay_source": relay["source"],
        "relay_provider": relay["provider"],
    }


@router.get("/api/relay")
def relay_info(request: Request, refresh: bool = False):
    return req_relay(request, refresh=refresh)


@router.post("/api/relay")
async def relay_save(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    res = save_relay_settings(body if isinstance(body, dict) else {})
    if not res.get("ok"):
        return JSONResponse(res, status_code=400)
    return req_relay(request, refresh=True)
