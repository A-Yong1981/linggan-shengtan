import os as _tz_os, time as _tz_time
_tz_os.environ["TZ"] = "Asia/Shanghai"
if hasattr(_tz_time, "tzset"):
    _tz_time.tzset()
"""FastAPI 入口。启动：uvicorn app.main:app --host 127.0.0.1 --port 8080"""
if __package__ in (None, ""):
    import sys as _sys
    from pathlib import Path as _Path
    _sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))
    __package__ = "app"

import hmac
import json
import os
import tempfile
import time
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import auth, backup, db, mcp_audit, proposals, storage
from .ai import (
    fetch_ai_models,
    get_ai_status,
    test_ai_connection,
    update_ai_settings,
)
from .library import build_pack, catalog
from .config import BUNDLE_DIR, ensure_dirs, get_data_dir, get_library_dir, load_taxonomy
from .desktop import get_autostart_status, minimize_console_to_taskbar, set_autostart
from .ingest import (cleanup_temp_video, create_drop_task, delete_item, get_temp_video, list_pending,
                     rate_prompt, reset_task, start_background_purger, update_item_fields)
from .mcp_tools import TOOLS, call_tool
from .relay import build_integration_payload, detect_relay, enrich_item_urls, save_relay_settings
from .resolver import get_resolver_status, test_resolver_connection, update_resolver_settings

app = FastAPI(title="灵感圣坛", version="3.4.0")

# 微信客户审核与分级权限路由（必须在 app.mount("/") 静态网页之前注册，否则会被静态挂载截走）
from .clients import client_view as _client_view, perms_for_request as _client_perms_of, router as _clients_router  # noqa: E402
app.include_router(_clients_router)


@app.middleware("http")
async def _no_cache_web(request, call_next):
    """网页本身（html / js / css）每次都向服务器确认版本，改了界面刷新即生效（浏览器、Cloudflare 不再用旧缓存）。"""
    resp = await call_next(request)
    p = request.url.path
    if p == "/" or p.endswith((".html", ".js", ".css")):
        resp.headers["Cache-Control"] = "no-cache, must-revalidate"
    return resp


# 安全加固：收窄 CORS。默认仅放行本机与局域网私网段（同源访问无需 CORS）；
# 如需允许特定外网跨域调用，可通过环境变量 LINGGAN_CORS_ORIGINS="https://a.com,https://b.com" 指定。
_cors_raw = os.environ.get("LINGGAN_CORS_ORIGINS", "").strip()
_cors_origins = [x.strip().rstrip("/") for x in _cors_raw.split(",") if x.strip()] if _cors_raw else []
_cors_regex = None if "*" in _cors_origins else (
    r"^https?://(localhost|127\.0\.0\.1|\[::1\]|10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(:\d+)?$"
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_origin_regex=_cors_regex,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Api-Key", "X-Creator-Token", "X-View-Mode", "X-Agent-Name"],
)

WEB_DIR = BUNDLE_DIR / "web"


@app.on_event("startup")
def _startup():
    ensure_dirs()
    db.init_db()
    start_background_purger()
    from .trends import start_daily_trends_scheduler
    start_daily_trends_scheduler()
    from .monitor import start_background_monitor
    start_background_monitor()
    import threading as _th
    from .vector_memory import ensure_backend_consistency
    _th.Thread(target=ensure_backend_consistency, daemon=True, name="linggan-vec-check").start()


_RATE: dict[str, list[float]] = {}
_RATE_LAST_PRUNE: float = 0.0
_RATE_MAX_KEYS = 2000


def _rate_ok(bucket: str, ip: str, limit: int, window: int = 3600) -> bool:
    """带自动过期清理的内存限流：防止公网长期运行时 _RATE 字典无限增长。"""
    global _RATE_LAST_PRUNE
    now = time.time()
    # 定期或超过键数上限时清理过期桶
    if len(_RATE) > _RATE_MAX_KEYS or (now - _RATE_LAST_PRUNE > 600 and len(_RATE) > 100):
        _RATE_LAST_PRUNE = now
        stale = [k for k, v in list(_RATE.items()) if not v or (now - v[-1]) >= window]
        for k in stale:
            _RATE.pop(k, None)
    key = f"{bucket}|{ip}"
    hits = [x for x in _RATE.get(key, []) if now - x < window]
    if len(hits) >= limit:
        _RATE[key] = hits
        return False
    hits.append(now)
    _RATE[key] = hits
    return True


def _token_of(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    if h.lower().startswith("bearer "):
        return h[7:].strip()
    x_key = request.headers.get("x-api-key", "").strip()
    if x_key:
        return x_key
    q_tok = (request.query_params.get("token") or "").strip()
    if q_tok:
        return q_tok
    return request.cookies.get("linggan_session")


def _client_ip(request: Request) -> str:
    return (
        request.headers.get("cf-connecting-ip")
        or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        or (request.client.host if request.client else "")
    )


def _agent_token_valid(request: Request) -> bool:
    tok = _token_of(request)
    if not tok:
        return False
    for cand in (auth.agent_token(), auth.mcp_token()):
        if cand and hmac.compare_digest(tok, cand):
            return True
    return False


def _creator_token_of(request: Request) -> str | None:
    h = request.headers.get("x-creator-token", "").strip()
    if h:
        return h
    return request.cookies.get("linggan_creator")


def _is_local_request(request: Request) -> bool:
    """本机直连（无反代/隧道转发头）的请求。"""
    if request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip"):
        return False
    host = (request.client.host if request.client else "") or ""
    return host in ("127.0.0.1", "::1", "localhost", "testclient") or host.startswith("127.")


def _otp_active() -> bool:
    """Docker OTP 模式且已绑定：OTP 就是进入创作者工作台的唯一验证（客户展厅不需要）。"""
    return auth.auth_mode() == "otp" and auth.is_bound()


def _otp_ok(request: Request) -> bool:
    return (not _otp_active()) or auth.check_token(_token_of(request))


def _creator_authed(request: Request) -> bool:
    if _agent_token_valid(request):
        return True
    if _otp_active():
        return auth.check_token(_token_of(request))
    if not auth.is_creator_password_set():
        return _is_local_request(request)
    return auth.check_creator_token(_creator_token_of(request))


def _can_first_bind_otp(request: Request) -> bool:
    return _is_local_request(request) or _agent_token_valid(request) or _creator_authed(request)


def _is_creator_view(request: Request) -> bool:
    if (request.headers.get("x-view-mode") or "").lower() == "client":
        return False
    return _creator_authed(request)


def _is_creator_only_request(request: Request) -> bool:
    p = request.url.path
    m = request.method.upper()
    if p.startswith(("/api/relay", "/api/storage", "/api/ai-config", "/api/resolver-config",
                     "/api/autostart", "/api/admin/", "/api/temp-video", "/api/tasks", "/api/library",
                     "/api/memory", "/api/mcp-status", "/api/mcp-auth", "/api/mcp-clients", "/api/vector-config",
                     "/api/asr-config", "/api/clients", "/api/trends/refresh", "/api/trends/search", "/api/trends/config", "/api/monitor", "/api/config/")):
        return True
    if p.startswith("/api/proposals") and (m != "POST" or p != "/api/proposals"):
        return True
    if p.startswith("/api/items") and m in ("POST", "PUT", "PATCH", "DELETE"):
        return True
    return False


_SEARCH_PERM_MSG = {
    "allow_ai_search": "✨ AI 搜索需要开通权限：请点页面顶部「微信认证」提交微信号，创作者审核并开通后即可使用（可先用上方关键词搜索）。",
    "allow_image_search": "📷 以图搜图需要开通权限：请点页面顶部「微信认证」提交微信号，创作者审核并开通后即可使用。",
}


def _client_search_denied(request: Request, perm: str):
    """客户（非创作者）使用 AI 搜索 / 以图搜图前检查权限；没开通返回 403，不调用大模型和向量服务。"""
    if _is_creator_view(request):
        return None
    perms = _client_perms_of(request)
    if perms.get(perm):
        return None
    return JSONResponse({"ok": False, "perm_required": perm, "error": _SEARCH_PERM_MSG[perm], "_client_perms": perms},
                        status_code=403)


def _sanitize_for_client(item: dict, perms: dict | None = None) -> dict:
    """客户视图裁切：统一交给 clients.client_view（访客最小权限；已审核客户按 perms 保留实拍方案 / AI 提示词；
    剪辑工作流与内部路径一律删除）。perms 不传按访客处理。"""
    return _client_view(item, perms)


def _authed(request: Request) -> bool:
    if auth.auth_mode() != "otp":
        return True
    if not auth.is_bound():
        return True
    return auth.check_token(_token_of(request))


def _req_relay(request: Request, refresh: bool = False) -> dict:
    is_creator_or_authed = _authed(request) and _creator_authed(request)
    return build_integration_payload(
        request_headers=dict(request.headers),
        request_scheme=request.url.scheme,
        refresh=refresh,
        auth_mode=auth.auth_mode(),
        auth_bound=auth.is_bound(),
        agent_token_enabled=bool(auth.agent_token()),
        mcp_require_auth=auth.mcp_require_auth(),
        mcp_token=auth.mcp_token(),
        include_internal_paths=is_creator_or_authed,
    )


def _with_urls(item: dict, relay: dict) -> dict:
    return enrich_item_urls(item, base_url=relay["effective_base_url"], public_url=relay["public_url"])


@app.middleware("http")
async def _otp_guard(request: Request, call_next):
    p = request.url.path
    if p == "/mcp" and (auth.mcp_require_auth() or _otp_active()):
        tok = _token_of(request)
        if not auth.check_token(tok):
            ip = _client_ip(request)
            mcp_audit.record_mcp_event(
                agent=mcp_audit.resolve_agent_label(ip, request.headers.get("x-agent-name", ""), request.headers.get("user-agent", "")),
                ip=ip,
                transport="streamable-http",
                method=f"HTTP {request.method}",
                status="unauthorized",
                detail="缺少或无效的 MCP 访问令牌 / OTP 会话",
            )
            return JSONResponse(
                {"ok": False, "error": "MCP 需要认证：请在请求头携带 Authorization: Bearer <MCP_TOKEN>"},
                status_code=401,
            )
    if _is_creator_only_request(request) and not _is_creator_view(request):
        need_otp = _otp_active()
        return JSONResponse({"ok": False, "creator_locked": True, "otp_required": need_otp,
                             "error": "请先完成 OTP 验证" if need_otp else "请先验证创作者工作台密码"}, status_code=401)
    return await call_next(request)


@app.get("/api/creator/status")
def creator_status(request: Request):
    pset = auth.is_creator_password_set()
    otp_mode = auth.auth_mode() == "otp"
    otp_on = _otp_active()
    unlocked = _creator_authed(request) if (pset or otp_on) else False
    return {"ok": True, "password_set": pset, "unlocked": unlocked,
            "require_setup": (not pset) and not otp_on,
            "otp_mode": otp_mode, "otp_bound": otp_on,
            "otp_authed": (auth.check_token(_token_of(request)) if otp_on else (not otp_mode)),
            "otp_replaces_password": otp_on,
            "can_bind_otp": otp_mode and not otp_on and _can_first_bind_otp(request),
            "can_setup": (not pset) and (_is_local_request(request) or _agent_token_valid(request)
                                         or (otp_on and auth.check_token(_token_of(request))))}


@app.post("/api/creator/setup")
async def creator_setup(request: Request):
    if _otp_active():
        return JSONResponse({"ok": False, "otp_required": True, "error": "已开启 OTP，用 OTP 验证即可，不需要创作者密码"}, status_code=400)
    if auth.is_creator_password_set():
        return JSONResponse({"ok": False, "error": "已设置过密码，请先解锁后再在设置中修改"}, status_code=401)
    otp_ok = auth.auth_mode() == "otp" and auth.check_token(_token_of(request))
    if not (_is_local_request(request) or _agent_token_valid(request) or otp_ok):
        return JSONResponse({"ok": False, "error": "首次设置创作者密码只能在本机（127.0.0.1）完成，或在 Docker OTP 登录后设置"}, status_code=403)
    body = await request.json() or {}
    res = auth.set_creator_password(str(body.get("password") or ""))
    if not res.get("ok"):
        return JSONResponse(res, status_code=400)
    tok = auth.create_creator_token()
    resp = JSONResponse({"ok": True, "token": tok, "unlocked": True, "password_set": True})
    resp.set_cookie("linggan_creator", tok, httponly=True, samesite="lax", max_age=auth.SESSION_DAYS * 86400)
    return resp


@app.post("/api/creator/unlock")
async def creator_unlock(request: Request):
    if _otp_active():
        if auth.check_token(_token_of(request)):
            return {"ok": True, "unlocked": True}
        return JSONResponse({"ok": False, "otp_required": True, "error": "已开启 OTP，请输入 OTP 验证码"}, status_code=401)
    if not auth.is_creator_password_set():
        return JSONResponse({"ok": False, "require_setup": True, "error": "尚未设置创作者密码，请先设置"}, status_code=400)
    body = await request.json() or {}
    if not auth.verify_creator_password(str(body.get("password") or "")):
        return JSONResponse({"ok": False, "error": "创作者密码不正确"}, status_code=401)
    tok = auth.create_creator_token()
    resp = JSONResponse({"ok": True, "token": tok, "unlocked": True})
    resp.set_cookie("linggan_creator", tok, httponly=True, samesite="lax", max_age=auth.SESSION_DAYS * 86400)
    return resp


@app.post("/api/creator/change-password")
async def creator_change_password(request: Request):
    if auth.is_creator_password_set() and not _creator_authed(request):
        return JSONResponse({"ok": False, "error": "请先解锁创作者工作台"}, status_code=401)
    body = await request.json() or {}
    if auth.is_creator_password_set():
        if not auth.verify_creator_password(str(body.get("old_password") or "")):
            return JSONResponse({"ok": False, "error": "原密码不正确"}, status_code=400)
    res = auth.set_creator_password(str(body.get("new_password") or ""))
    if not res.get("ok"):
        return JSONResponse(res, status_code=400)
    tok = auth.create_creator_token()
    resp = JSONResponse({"ok": True, "token": tok, "message": "创作者密码已更新"})
    resp.set_cookie("linggan_creator", tok, httponly=True, samesite="lax", max_age=auth.SESSION_DAYS * 86400)
    return resp


@app.post("/api/creator/lock")
def creator_lock(request: Request):
    auth.logout(request.cookies.get("linggan_session"))
    resp = JSONResponse({"ok": True, "unlocked": False})
    resp.delete_cookie("linggan_creator")
    resp.delete_cookie("linggan_session")
    return resp


@app.get("/api/auth/status")
def auth_status(request: Request):
    return {"auth_mode": auth.auth_mode(), "bound": auth.is_bound(),
            "authed": _authed(request) if auth.auth_mode() == "otp" else True}


@app.post("/api/auth/setup")
async def auth_setup(request: Request):
    if auth.auth_mode() != "otp":
        return {"ok": False, "error": "当前是免 OTP 模式（本地 EXE / 本地运行），不用绑定"}
    if auth.is_bound() and not auth.check_token(_token_of(request)):
        return JSONResponse({"ok": False, "error": "换绑请先用旧 OTP 登录"}, status_code=401)
    if not auth.is_bound() and not _can_first_bind_otp(request):
        return JSONResponse({"ok": False, "error": "首次绑定 OTP 请在 NAS 部署脚本里完成（NAS一键更新.bat），或先用创作者密码解锁"}, status_code=403)
    return {"ok": True, **auth.start_setup()}


@app.post("/api/auth/bind")
async def auth_bind(request: Request):
    if auth.auth_mode() != "otp":
        return JSONResponse({"ok": False, "error": "当前是免 OTP 模式"}, status_code=400)
    body = await request.json()
    if auth.confirm_setup((body or {}).get("code", "")):
        return {"ok": True, "message": "绑定成功，以后登录都要输 OTP"}
    return JSONResponse({"ok": False, "error": "验证码不对，请看好手机上的 6 位数再输"}, status_code=400)


@app.post("/api/auth/login")
async def auth_login(request: Request):
    if auth.auth_mode() != "otp":
        return {"ok": True, "auth_mode": "none", "message": "当前是免 OTP 模式，不用登录"}
    body = await request.json()
    token = auth.login((body or {}).get("code", ""))
    if not token:
        return JSONResponse({"ok": False, "error": "验证码不对或未绑定，请先扫码绑定"}, status_code=401)
    resp = JSONResponse({"ok": True, "token": token})
    resp.set_cookie("linggan_session", token, httponly=True, samesite="lax", max_age=auth.SESSION_DAYS * 86400)
    return resp


@app.post("/api/auth/logout")
async def auth_logout(request: Request):
    auth.logout(_token_of(request))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("linggan_session")
    return resp


@app.get("/health")
def health(request: Request):
    relay = detect_relay(
        request_headers=dict(request.headers),
        request_scheme=request.url.scheme,
        include_internal_paths=_authed(request),
    )
    base = relay["effective_base_url"]
    return {
        "ok": True,
        "service": "linggan-shengtan",
        "version": "3.4.0",
        "data_dir": str(get_data_dir()) if _authed(request) else "",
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


@app.get("/api/relay")
def relay_info(request: Request, refresh: bool = False):
    return _req_relay(request, refresh=refresh)


@app.post("/api/relay")
async def relay_save(request: Request):
    body = await request.json()
    res = save_relay_settings(body or {})
    if not res.get("ok"):
        return JSONResponse(res, status_code=400)
    return _req_relay(request, refresh=True)


@app.get("/api/storage")
def storage_status():
    return storage.get_storage_status()


@app.post("/api/storage")
async def storage_save(request: Request):
    body = await request.json()
    res = storage.update_storage_settings(body or {})
    if not res.get("ok"):
        return JSONResponse(res, status_code=400)
    return res


@app.post("/api/storage/test")
async def storage_test(request: Request):
    body = await request.json() or {}
    mode = str(body.get("mode") or "local").strip().lower()
    if mode == "smb":
        return storage.test_smb_connection(
            str(body.get("data_dir") or body.get("smb_share") or ""),
            str(body.get("smb_username") or ""),
            str(body.get("smb_password") or ""),
        )
    if mode == "nfs":
        return storage.test_nfs_or_local(str(body.get("nfs_mount_path") or body.get("data_dir") or ""), "NFS 挂载目录")
    if mode == "webdav":
        from .settings import load_settings
        pwd = str(body.get("webdav_password") or "")
        if pwd == "******":
            pwd = str((load_settings().get("storage") or {}).get("webdav_password") or "")
        return storage.test_webdav_connection(
            str(body.get("webdav_url") or ""),
            str(body.get("webdav_username") or ""),
            pwd,
        )
    return storage.test_nfs_or_local(str(body.get("data_dir") or str(get_data_dir())), "本地数据目录")


@app.post("/api/storage/sync")
def storage_sync():
    return storage.push_dir_to_webdav()


@app.post("/api/storage/pull")
def storage_pull():
    return storage.pull_from_webdav()


@app.get("/api/ai-config")
def ai_config_get():
    return get_ai_status()


@app.post("/api/ai-config")
async def ai_config_save(request: Request):
    body = await request.json()
    return update_ai_settings(body or {})


@app.post("/api/ai-config/test")
async def ai_config_test(request: Request):
    body = await request.json()
    return test_ai_connection(body or {})


@app.post("/api/ai-config/models")
async def ai_config_models(request: Request):
    body = await request.json()
    return fetch_ai_models(body or {})


@app.get("/api/resolver-config")
def resolver_config_get():
    return get_resolver_status()


@app.post("/api/resolver-config")
async def resolver_config_save(request: Request):
    body = await request.json()
    return update_resolver_settings(body or {})


@app.post("/api/resolver-config/test")
async def resolver_config_test(request: Request):
    body = await request.json()
    return test_resolver_connection(body or {})


@app.get("/api/temp-video/{token}")
def serve_temp_video(token: str):
    path = get_temp_video(token)
    if not path:
        return JSONResponse({"ok": False, "error": "临时视频不存在或已过期清理"}, status_code=404)
    return FileResponse(str(path), media_type="video/mp4", filename=path.name)


@app.delete("/api/temp-video/{token}")
def delete_temp_video(token: str):
    return {"ok": True, "deleted": cleanup_temp_video(token)}


@app.get("/api/mcp-status")
def mcp_status_get(limit: int = 50, offset: int = 0, status: str = "", q: str = "", agent: str = ""):
    st = mcp_audit.get_mcp_status(limit=limit, offset=offset, status=status, q=q, agent=agent)
    st["require_auth"] = auth.mcp_require_auth()
    return st


def _mcp_client_ctx(request: Request) -> dict:
    from .mcp_clients import addresses, platforms
    from .relay import get_local_port
    relay = _req_relay(request)
    return {"relay": relay, "addresses": addresses(relay, get_local_port()), "platforms": platforms()}


@app.get("/api/mcp-clients")
def mcp_clients_list(request: Request):
    ctx = _mcp_client_ctx(request)
    return {"ok": True, "platforms": ctx["platforms"], "addresses": ctx["addresses"],
            "require_auth": auth.mcp_require_auth(),
            "tokens": [{"name": c["name"], "created_at": c.get("created_at", ""), "token": c["token"]} for c in auth.mcp_clients()]}


@app.post("/api/mcp-clients/config")
async def mcp_clients_config(request: Request):
    from .mcp_clients import build_config, project_root
    body = await request.json() or {}
    ctx = _mcp_client_ctx(request)
    addr = next((a for a in ctx["addresses"] if a["id"] == body.get("address")), None) or         (next((a for a in ctx["addresses"] if a["id"] == "public"), None) or ctx["addresses"][0])
    token = auth.mcp_token()
    tname = str(body.get("token_name") or "").strip()
    if tname:
        hit = next((c for c in auth.mcp_clients() if c["name"] == tname), None)
        if hit:
            token = hit["token"]
    cfg = build_config(str(body.get("platform") or "generic"), f"{addr['base']}/mcp", token=token,
                       require_auth=auth.mcp_require_auth(), project_root=project_root())
    return {"ok": True, **cfg, "address": addr, "token_name": tname or "主密钥"}


@app.post("/api/mcp-clients/universal")
async def mcp_clients_universal(request: Request):
    """设置页 MCP JSON 配置框：标准 mcpServers JSON + 给智能体看的自助配置 JSON（含各客户端格式）。"""
    from .mcp_clients import build_universal
    body = await request.json() or {}
    ctx = _mcp_client_ctx(request)
    addr = next((a for a in ctx["addresses"] if a["id"] == body.get("address")), None) or \
        (next((a for a in ctx["addresses"] if a["id"] == "public"), None) or ctx["addresses"][0])
    token = auth.mcp_token()
    tname = str(body.get("token_name") or "").strip()
    if tname:
        hit = next((c for c in auth.mcp_clients() if c["name"] == tname), None)
        if hit:
            token = hit["token"]
    u = build_universal(f"{addr['base']}/mcp", token=token, require_auth=auth.mcp_require_auth())
    return {"ok": True, **u, "address": addr, "token_name": tname or "主密钥", "mcp_url": f"{addr['base']}/mcp"}


@app.post("/api/mcp-clients/token")
async def mcp_clients_token(request: Request):
    body = await request.json() or {}
    res = auth.add_mcp_client(str(body.get("name") or ""))
    return res if res.get("ok") else JSONResponse(res, status_code=400)


@app.delete("/api/mcp-clients/token/{name}")
def mcp_clients_token_delete(name: str):
    return auth.remove_mcp_client(name)


@app.get("/api/vector-config")
def vector_config_get():
    from .vector_memory import status
    return {"ok": True, **status()}


@app.post("/api/vector-config")
async def vector_config_save(request: Request):
    from .settings import save_settings
    from .vector_memory import reindex_in_background, status
    body = await request.json() or {}
    patch = {}
    for k in ("text_url", "text_model", "clip_url"):
        if k in body:
            patch[k] = str(body.get(k) or "").strip()
    if "timeout" in body:
        try:
            patch["timeout"] = max(2.0, min(float(body["timeout"]), 120.0))
        except Exception:
            pass
    if "image_enabled" in body:
        patch["image_enabled"] = bool(body["image_enabled"])
    save_settings({"vector": patch})
    job = reindex_in_background(images=True) if body.get("reindex", True) else {}
    return {"ok": True, "reindex": job, **(await run_in_threadpool(status))}


@app.post("/api/vector-config/test")
async def vector_config_test(request: Request):
    from .vector_memory import test_services
    body = await request.json() or {}
    return await run_in_threadpool(test_services, body)



# ---------- 全自动链路监控（v3.6） ----------

@app.get("/api/monitor/status")
async def monitor_status():
    from .monitor import get_status
    return await run_in_threadpool(get_status)


@app.post("/api/monitor/run")
async def monitor_run(request: Request):
    from .monitor import run_check
    try:
        body = await request.json()
    except Exception:
        body = {}
    deep = bool((body or {}).get("deep", False))
    return await run_in_threadpool(run_check, deep)


@app.post("/api/monitor/events/clear")
async def monitor_events_clear():
    from .monitor import clear_events
    return await run_in_threadpool(clear_events)


@app.post("/api/monitor/config")
async def monitor_config_save(request: Request):
    from .monitor import update_monitor_cfg
    body = await request.json() or {}
    return {"ok": True, "config": update_monitor_cfg(body)}

@app.get("/api/asr-config")
def asr_config_get():
    from .transcribe import ASR_PLATFORMS, asr_cfg, engine, _has_faster_whisper
    c = asr_cfg()
    return {
        "ok": True,
        "platforms": ASR_PLATFORMS,
        "config": {**{k: v for k, v in c.items() if k != "api_key"}, "has_api_key": bool(c["api_key"])},
        "engine": engine() or "",
        "faster_whisper_installed": _has_faster_whisper(),
    }


@app.post("/api/asr-config")
async def asr_config_save(request: Request):
    from .settings import save_settings
    body = await request.json() or {}
    patch = {}
    if str(body.get("provider") or "") in ("auto", "openai_compat", "faster_whisper", "none"):
        patch["provider"] = body["provider"]
    for k in ("platform", "url", "model", "language", "proxy_mode", "proxy_url"):
        if k in body:
            patch[k] = str(body.get(k) or "").strip()
    if str(body.get("api_key") or "").strip() and str(body.get("api_key")).strip() != "******":
        patch["api_key"] = str(body["api_key"]).strip()
    if body.get("clear_api_key"):
        patch["api_key"] = ""
    if patch:
        save_settings({"asr": patch})
    return asr_config_get()


@app.post("/api/asr-config/models")
async def asr_config_models(request: Request):
    from .transcribe import fetch_asr_models
    body = await request.json() or {}
    return await run_in_threadpool(fetch_asr_models, body)


@app.post("/api/asr-config/test")
async def asr_config_test(request: Request):
    from .transcribe import test_asr
    try:
        body = await request.json()
    except Exception:
        body = {}
    return await run_in_threadpool(test_asr, body or {})


def _image_hits_payload(request: Request, hits: list[dict]) -> list[dict]:
    relay = _req_relay(request)
    is_creator = _is_creator_view(request)
    perms = None if is_creator else _client_perms_of(request)
    by_id = {it["id"]: it for it in db.get_items([h["item_id"] for h in hits])}
    out = []
    for h in hits:
        it = by_id.get(h["item_id"])
        if not it or (it.get("analysis_status") or "") in db.PENDING_STATUSES:
            continue
        row = _with_urls(it, relay)
        row = row if is_creator else _sanitize_for_client(row, perms)
        row["similarity"] = h["similarity"]
        row["match_frame"] = h.get("frame", "")
        row["reason"] = f"画面相似度 {h['similarity']:.2f}" + ({"start": "（开头帧）", "middle": "（中间帧）", "end": "（结尾帧）"}.get(h.get("frame"), ""))
        out.append(row)
    return out


@app.post("/api/image-search")
async def image_search(request: Request, file: UploadFile | None = File(default=None)):
    from .vector_memory import clip_available, image_index_count, search_images_by_image, search_images_by_text
    denied = _client_search_denied(request, "allow_image_search")
    if denied:
        return denied
    if not _is_creator_view(request) and not _rate_ok("image-search", _client_ip(request), 60):
        return JSONResponse({"ok": False, "error": "搜索太频繁了，请稍后再试"}, status_code=429)
    if not clip_available():
        return JSONResponse({"ok": False, "error": "图文向量服务未配置或暂时不可用（创作者可在设置 → 向量模型里配置并点“测试连接”）"}, status_code=503)
    text = ""
    data = b""
    if file is not None:
        data = await file.read()
    elif "application/json" in request.headers.get("content-type", ""):
        import base64
        body = await request.json() or {}
        text = str(body.get("text") or "").strip()[:200]
        if body.get("image_base64"):
            raw = str(body["image_base64"])
            try:
                data = base64.b64decode(raw.split(",", 1)[1] if raw.startswith("data:") else raw)
            except Exception:
                return JSONResponse({"ok": False, "error": "图片数据不是有效的 base64"}, status_code=400)
    if len(data) > 15 * 1024 * 1024:
        return JSONResponse({"ok": False, "error": "图片太大（上限 15MB）"}, status_code=400)
    if not data and not text:
        return JSONResponse({"ok": False, "error": "请上传图片或输入文字"}, status_code=400)
    if data:
        try:
            import io as _io
            from PIL import Image as _Image
            with _Image.open(_io.BytesIO(data)) as _im:
                _im.verify()
        except Exception:
            return JSONResponse({"ok": False, "error": "无法识别这张图片（支持 JPG / PNG / WebP / GIF / BMP；苹果 HEIC 请先截图或转成 JPG）"}, status_code=400)
    indexed = await run_in_threadpool(image_index_count)
    perms = None if _is_creator_view(request) else _client_perms_of(request)
    base = {"mode": "以图搜图" if data else "以文搜图", "indexed_items": indexed}
    if perms is not None:
        base["_client_perms"] = perms
    if indexed == 0:
        hint = ("素材库还没有建好画面向量：请在 设置 → 🧠 向量模型 点“仅重建索引”，等图片向量数量增长后再搜" if perms is None
                else "案例库的画面索引还在准备中，请稍后再试")
        return {"ok": True, **base, "recommendations": [], "hint": hint}
    if data:
        hits = await run_in_threadpool(search_images_by_image, data, 12)
    else:
        hits = await run_in_threadpool(search_images_by_text, text, 12)
    if not hits and not clip_available():
        return JSONResponse({"ok": False, "error": "图文向量服务刚才没有响应（可能正忙或重启中），请稍后再试"}, status_code=503)
    return {"ok": True, **base, "recommendations": _image_hits_payload(request, hits)}


@app.get("/api/items/{item_id}/similar")
async def item_similar(item_id: str, request: Request, limit: int = 8):
    from .vector_memory import clip_available, similar_items
    if not clip_available():
        return {"ok": True, "available": False, "items": []}
    hits = await run_in_threadpool(similar_items, item_id, max(1, min(int(limit or 8), 24)))
    out = {"ok": True, "available": True, "items": _image_hits_payload(request, hits)}
    if not _is_creator_view(request):
        out["_client_perms"] = _client_perms_of(request)
    return out


@app.delete("/api/mcp-status")
def mcp_status_clear():
    return mcp_audit.clear_mcp_logs()


@app.post("/api/mcp-auth")
async def mcp_auth_update(request: Request):
    body = await request.json() or {}
    req_auth = body.get("require_auth") if "require_auth" in body else None
    regen = bool(body.get("regenerate"))
    res = auth.set_mcp_auth(require_auth=req_auth, regenerate=regen)
    return {"ok": True, **res}


@app.get("/api/config/backup")
def config_backup_export():
    from fastapi.responses import Response
    payload = backup.export_config_backup()
    fname = f"linggan-config-backup-{time.strftime('%Y%m%d-%H%M%S')}.json"
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.post("/api/config/restore")
async def config_backup_restore(request: Request, file: UploadFile | None = File(default=None)):
    try:
        if file is not None:
            raw = await file.read()
            payload = json.loads(raw.decode("utf-8"))
        else:
            payload = await request.json()
    except Exception as e:
        return JSONResponse({"ok": False, "error": f"备份文件解析失败：{e}"}, status_code=400)
    res = backup.restore_config_backup(payload)
    if not res.get("ok"):
        return JSONResponse(res, status_code=400)
    return res


@app.get("/api/autostart")
def autostart_status():
    from .relay import get_local_port
    return get_autostart_status(port=get_local_port())


@app.post("/api/autostart")
async def autostart_toggle(request: Request):
    from .relay import get_local_port
    body = await request.json()
    enabled = bool((body or {}).get("enabled"))
    return set_autostart(enabled, port=get_local_port())


@app.get("/api/taxonomy")
def taxonomy():
    return load_taxonomy()


@app.get("/api/items")
def list_items(request: Request, q: str = "", media_type: str = "", l1: str = "", l2: str = "", l3: str = "",
               keywords: str = "", creation_mode: str = "", source_kind: str = "", status: str = "done",
               limit: int = 100):
    qq = " ".join(x for x in [q, keywords] if x)
    relay = _req_relay(request)
    is_creator = _is_creator_view(request)
    st = (status or "done").lower() if is_creator else "done"
    rows = db.list_items({"q": qq, "media_type": media_type, "l1": l1, "l2": l2, "l3": l3,
                          "creation_mode": creation_mode, "source_kind": source_kind, "status": st},
                         limit=max(1, min(int(limit or 100), 500)))
    if is_creator:
        return {"items": [_with_urls(it, relay) for it in rows], "public_url": relay["public_url"],
                "pending_count": len(list_pending(500))}
    from .ingest import has_visual as _has_visual
    perms = _client_perms_of(request)
    rows = [it for it in rows if _has_visual(it)]   # 没有画面的素材不进客户展厅
    return {"items": [_sanitize_for_client(_with_urls(it, relay), perms) for it in rows], "public_url": "",
            "pending_count": 0, "_client_perms": perms}


@app.get("/api/items/{item_id}")
def get_one(item_id: str, request: Request):
    item = db.get_item(item_id)
    is_creator = _is_creator_view(request)
    if not item or (not is_creator and (item.get("analysis_status") or "") in db.PENDING_STATUSES):
        return JSONResponse({"ok": False, "error": "没找到这个编号"}, status_code=404)
    out = _with_urls(item, _req_relay(request))
    if is_creator:
        return out
    perms = _client_perms_of(request)
    return {**_sanitize_for_client(out, perms), "_client_perms": perms}


@app.post("/api/items/{item_id}/plan")
async def set_plan(item_id: str, request: Request):
    body = await request.json() or {}
    data = {k: str(body[k] or "").strip() for k in ("creation_mode", "ai_model", "edit_tool", "edit_workflow") if k in body}
    if data.get("creation_mode") not in (None, "ai_recreate", "video_edit", ""):
        return JSONResponse({"ok": False, "error": "creation_mode 只能是 ai_recreate（AI复刻）或 video_edit（视频剪辑创作）"}, status_code=400)
    res = update_item_fields(item_id, data)
    if not res.get("ok"):
        return JSONResponse(res, status_code=404)
    return {"ok": True, **_with_urls(res["item"], _req_relay(request))}


@app.post("/api/items/{item_id}/meta")
async def update_item_meta(item_id: str, request: Request):
    body = await request.json() or {}
    res = update_item_fields(item_id, body)
    if not res.get("ok"):
        return JSONResponse(res, status_code=404)
    return {"ok": True, **_with_urls(res["item"], _req_relay(request))}


@app.post("/api/items/{item_id}/pack")
async def item_pack(item_id: str, request: Request):
    body = await request.json() or {}
    item = db.get_item(item_id)
    if not item:
        return JSONResponse({"ok": False, "error": "没找到这个编号"}, status_code=404)
    files = body.get("files") or []
    if isinstance(files, str):
        files = [x.strip() for x in files.replace("，", ",").split(",") if x.strip()]
    pack = build_pack(item, requirement=str(body.get("requirement") or ""), files=files,
                      model=str(body.get("model") or ""), tool=str(body.get("tool") or ""),
                      platform=str(body.get("platform") or ""))
    return {"ok": True, "pack": pack}


@app.post("/api/items/{item_id}/rate")
async def item_rate(item_id: str, request: Request):
    body = await request.json() or {}
    res = await run_in_threadpool(rate_prompt, item_id, str(body.get("key") or "base"), int(body.get("rating") or 0))
    if not res.get("ok"):
        return JSONResponse(res, status_code=404)
    return {"ok": True, "prompt_ratings": res["item"].get("prompt_ratings")}


@app.delete("/api/items/{item_id}")
def item_delete(item_id: str):
    res = delete_item(item_id)
    return res if res.get("ok") else JSONResponse(res, status_code=404)


@app.get("/api/tasks")
def tasks_list(request: Request):
    relay = _req_relay(request)
    rows = [_with_urls(it, relay) for it in list_pending(200)]
    counts: dict = {}
    for it in rows:
        counts[it.get("analysis_status") or ""] = counts.get(it.get("analysis_status") or "", 0) + 1
    from .mcp_tools import DROP_TASK_TRIGGER, TRIGGER_PHRASES, WORKFLOW_TEXT
    return {"ok": True, "items": rows, "counts": counts, "trigger": DROP_TASK_TRIGGER, "triggers": TRIGGER_PHRASES,
            "workflow": WORKFLOW_TEXT}


@app.post("/api/tasks/{item_id}/reset")
def tasks_reset(item_id: str):
    res = reset_task(item_id)
    return res if res.get("ok") else JSONResponse(res, status_code=404)


@app.get("/api/library")
def library_catalog():
    return {"ok": True, **catalog()}


@app.get("/api/memory/status")
def memory_status():
    from .vector_memory import status
    return {"ok": True, **status()}


@app.post("/api/memory/reindex")
async def memory_reindex():
    from .vector_memory import reindex_in_background
    return {"ok": True, "reindex": reindex_in_background(images=True)}


def _drop_from_payload(url: str, meta: dict, tmp_path: Path | None = None, filename: str = "") -> dict:
    if url:
        return create_drop_task(url=url, meta=meta)
    return create_drop_task(src_path=tmp_path, filename=filename, meta=meta, is_temp=True)


@app.post("/api/items")
async def create_item(request: Request, file: UploadFile | None = File(default=None),
                      url: str = Form(default=""), note: str = Form(default=""), title: str = Form(default=""),
                      theme: str = Form(default=""),
                      prompt: str = Form(default=""), l1: str = Form(default=""),
                      l2: str = Form(default=""), l3: str = Form(default=""),
                      keywords: str = Form(default=""), tags: str = Form(default=""),
                      editing_technique: str = Form(default=""), voice_tone: str = Form(default=""),
                      subtitle_style: str = Form(default=""), sticker_style: str = Form(default=""),
                      source_url: str = Form(default=""), author: str = Form(default=""),
                      platform: str = Form(default=""), creation_mode: str = Form(default=""),
                      ai_model: str = Form(default=""), edit_tool: str = Form(default=""),
                      edit_workflow: str = Form(default=""), source_kind: str = Form(default="")):
    keys = ("note", "title", "theme", "prompt", "l1", "l2", "l3", "keywords", "tags", "editing_technique",
            "voice_tone", "subtitle_style", "sticker_style", "source_url", "author", "platform",
            "creation_mode", "ai_model", "edit_tool", "edit_workflow", "source_kind")
    relay = _req_relay(request)
    ctype = request.headers.get("content-type", "")
    tmp_path: Path | None = None
    filename = ""
    try:
        if "application/json" in ctype:
            body = await request.json() or {}
            meta = {k: body.get(k, "") for k in keys}
            url_val = str(body.get("url") or "").strip()
            if not url_val and body.get("content_base64"):
                import base64
                filename = str(body.get("filename") or "upload.bin")
                with tempfile.NamedTemporaryFile(delete=False, suffix=Path(filename).suffix or ".bin") as tmp:
                    tmp.write(base64.b64decode(body["content_base64"]))
                    tmp_path = Path(tmp.name)
        else:
            vals = locals()
            meta = {k: vals.get(k, "") for k in keys}
            url_val = (url or "").strip()
            if not url_val and file is not None:
                raw_bytes = await file.read()
                if raw_bytes:
                    filename = file.filename or "upload.bin"
                    with tempfile.NamedTemporaryFile(delete=False, suffix=Path(filename).suffix or ".bin") as tmp:
                        tmp.write(raw_bytes)
                        tmp_path = Path(tmp.name)
        if not url_val and tmp_path is None:
            return JSONResponse({"ok": False, "error": "请粘贴链接或上传文件二选一"}, status_code=400)
        if str(meta.get("prompt") or "").strip():
            meta["original_prompt"] = str(meta.pop("prompt")).strip()
            meta["prompt_source"] = meta.get("prompt_source") or "用户提供原文"
        item = await run_in_threadpool(_drop_from_payload, url_val, meta, tmp_path, filename)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    except Exception as e:
        return JSONResponse({"ok": False, "error": f"入库失败：{e}"}, status_code=500)
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    from .mcp_tools import DROP_TASK_TRIGGER
    return {"ok": True, **_with_urls(item, relay), "pending_count": len(list_pending(500)),
            "hint": f"已加入待处理队列。对接入 MCP 的智能体说「{DROP_TASK_TRIGGER}」或「灵感圣坛丢了灵感帮我处理」即可开始拆解。"}


@app.post("/api/ai-search")
async def ai_search(request: Request):
    body = await request.json() or {}
    query = str(body.get("query") or "").strip()[:500]
    if not query:
        return JSONResponse({"ok": False, "error": "请先输入需求"}, status_code=400)
    denied = _client_search_denied(request, "allow_ai_search")
    if denied:
        return denied
    is_creator = _is_creator_view(request)
    stage = "fast" if str(body.get("stage") or "").lower() == "fast" else "full"
    # 快速阶段不调用大模型，单独放宽限流；完整阶段（会调用大模型）按原规则限流
    if not is_creator and not _rate_ok("ai-search-fast" if stage == "fast" else "ai-search", _client_ip(request),
                                       300 if stage == "fast" else 60):
        return JSONResponse({"ok": False, "error": "搜索太频繁了，请稍后再试"}, status_code=429)
    relay = _req_relay(request)
    from .search import recommend
    import time as _t
    t0 = _t.monotonic()
    r = await run_in_threadpool(recommend, query, "done", 15, stage)
    elapsed = int((_t.monotonic() - t0) * 1000)
    recs = [_with_urls(it, relay) for it in r["recommendations"]]
    if not is_creator:
        from .ingest import has_visual as _has_visual
        perms = _client_perms_of(request)
        recs = [{**_sanitize_for_client(it, perms), "reason": it.get("reason", "")} for it in recs if _has_visual(it)]
        return {"ok": True, "query": query, "mode": r["mode"], "stage": stage, "elapsed_ms": elapsed,
                "recommendations": recs, "_client_perms": perms}
    return {"ok": True, "query": query, "parsed": r["parsed"], "mode": r["mode"], "stage": stage, "elapsed_ms": elapsed,
            "public_url": relay["public_url"], "recommendations": recs, "suggestion": r["suggestion"]}


@app.get("/api/qr")
def make_qr(url: str = ""):
    import io
    from fastapi.responses import Response
    if not url or not url.startswith(("http://", "https://")) or len(url) > 2000:
        return JSONResponse({"ok": False, "error": "缺少有效的 http(s) 链接"}, status_code=400)
    try:
        import qrcode
        img = qrcode.make(url)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return Response(content=buf.getvalue(), media_type="image/png")
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@app.post("/api/proposals")
async def create_proposal(request: Request):
    body = await request.json() or {}
    is_creator = _is_creator_view(request)
    if not is_creator and not _rate_ok("proposal", _client_ip(request), 20):
        return JSONResponse({"ok": False, "error": "提交太频繁了，请稍后再试"}, status_code=429)
    record = await run_in_threadpool(proposals.create, body)
    if is_creator:
        return {"ok": True, "proposal": record}
    return {"ok": True, "proposal": {"id": record["id"], "result": proposals.client_view(record)}}


@app.get("/api/proposals")
def list_proposals(limit: int = 50, status: str = "", q: str = ""):
    rows = proposals.list_all(max(1, min(int(limit or 50), 200)), status=status, q=q)
    return {"ok": True, "proposals": rows, "pending_orders": proposals.pending_count()}


@app.get("/api/proposals/{pid}")
def get_proposal(pid: str):
    rec = proposals.get(pid)
    return {"ok": True, "proposal": rec} if rec else JSONResponse({"ok": False, "error": "没找到这张意向单"}, status_code=404)


@app.post("/api/proposals/{pid}/regenerate")
async def regenerate_proposal(pid: str, request: Request):
    body = await request.json() or {}
    rec = await run_in_threadpool(proposals.regenerate, pid, str(body.get("model") or ""), str(body.get("tool") or ""),
                                  body.get("per_item") or {})
    return {"ok": True, "proposal": rec} if rec else JSONResponse({"ok": False, "error": "没找到这张意向单"}, status_code=404)


@app.post("/api/proposals/{pid}/status")
async def proposal_status(pid: str, request: Request):
    body = await request.json() or {}
    note = body.get("creator_note") if "creator_note" in body else None
    rec = proposals.set_status(pid, str(body.get("status") or ""), creator_note=note)
    return {"ok": True, "proposal": rec, "pending_orders": proposals.pending_count()} if rec else JSONResponse({"ok": False, "error": "没找到这张意向单"}, status_code=404)


@app.delete("/api/proposals/{pid}")
def delete_proposal(pid: str):
    if not proposals.delete(pid):
        return JSONResponse({"ok": False, "error": "没找到这张意向单"}, status_code=404)
    return {"ok": True, "deleted": pid, "pending_orders": proposals.pending_count()}


@app.get("/api/trends")
async def get_trends(platform: str = ""):
    from .trends import get_cached_trends
    return await run_in_threadpool(get_cached_trends, platform)


@app.get("/api/trends/config")
def trends_config_get():
    from .trends import TREND_PLATFORMS, trends_cfg
    return {"ok": True, "config": trends_cfg(), "platforms": TREND_PLATFORMS}


@app.post("/api/trends/refresh")
async def refresh_trends(request: Request):
    from .trends import fetch_daily_trends
    try:
        body = await request.json()
    except Exception:
        body = {}
    platform = str((body or {}).get("platform") or "all").strip()
    return await run_in_threadpool(fetch_daily_trends, platform, True)


@app.post("/api/trends/search")
async def search_trends(request: Request):
    from .trends import creator_search_trends
    body = await request.json() or {}
    return await run_in_threadpool(
        creator_search_trends,
        str(body.get("keyword") or ""),
        str(body.get("platform") or "douyin"),
    )


@app.post("/api/trends/config")
async def trends_config_save(request: Request):
    from .trends import update_trends_cfg
    body = await request.json() or {}
    return {"ok": True, "config": update_trends_cfg(body)}


@app.post("/api/admin/rebuild")
async def rebuild():
    return {"ok": True, **(await run_in_threadpool(db.rebuild_index))}


@app.get("/mcp")
def mcp_discovery(request: Request):
    if "text/event-stream" in (request.headers.get("accept") or "").lower():
        return JSONResponse({"error": "此 MCP 服务不提供 SSE 推送，请使用 POST"}, status_code=405, headers={"Allow": "POST"})
    relay = _req_relay(request)
    ip = _client_ip(request)
    mcp_audit.record_mcp_event(
        agent=mcp_audit.resolve_agent_label(ip, request.headers.get("x-agent-name", ""), request.headers.get("user-agent", "")),
        ip=ip,
        transport="streamable-http",
        method="discovery",
        status="ok",
    )
    return {
        "ok": True,
        "service": "linggan-shengtan",
        "transport": "streamable-http",
        "mcp_url": relay["mcp_url"],
        "public_url": relay["public_url"],
        "api_base_url": relay["api_base_url"],
        "files_base_url": relay["files_base_url"],
        "tools": [t["name"] for t in TOOLS],
        "mcp_client_config": relay["mcp_client_config"],
    }


@app.post("/mcp")
async def mcp_http(request: Request):
    from fastapi.responses import Response
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "请求体不是合法 JSON"}}, status_code=400)
    headers = {str(k).lower(): v for k, v in request.headers.items()}
    label = auth.token_label(_token_of(request))
    if label and not headers.get("x-agent-name"):
        headers["x-agent-name"] = label
    scheme = request.url.scheme
    ip = _client_ip(request)
    if isinstance(body, list):
        res = [await run_in_threadpool(handle_one, b, headers, scheme, ip) for b in body]
        res = [r for r in res if r is not None]
        return res if res else Response(status_code=202)
    out = await run_in_threadpool(handle_one, body, headers, scheme, ip)
    return out if out is not None else Response(status_code=202)


def handle_one(req: dict, request_headers: dict | None = None, request_scheme: str = "http", client_ip: str = "") -> dict | None:
    from .mcp_server import handle
    return handle(req, request_headers=request_headers, request_scheme=request_scheme, client_ip=client_ip, transport="streamable-http")


ensure_dirs()
_SERVABLE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}


@app.get("/files/{file_path:path}")
def serve_library_file(file_path: str, request: Request):
    lib_root = get_library_dir().resolve()
    target = (lib_root / file_path).resolve()
    try:
        target.relative_to(lib_root)
    except ValueError:
        return JSONResponse({"ok": False, "error": "非法路径"}, status_code=403)
    if target.suffix.lower() not in _SERVABLE_EXTS:
        return JSONResponse({"ok": False, "error": "不允许访问该类型文件"}, status_code=403)
    if target.name.lower().startswith("original") and not _creator_authed(request):
        return JSONResponse({"ok": False, "error": "原图仅创作者可查看"}, status_code=403)
    if not target.is_file():
        return JSONResponse({"ok": False, "error": "文件不存在"}, status_code=404)
    return FileResponse(str(target))


if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")


def _bind_dual_stack_sockets(host: str, port: int) -> list:
    import socket
    if host not in ("0.0.0.0", "::", "auto"):
        return []
    sockets = []
    if host in ("0.0.0.0", "auto"):
        s4 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s4.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s4.bind(("0.0.0.0", port))
        s4.listen(128)
        sockets.append(s4)
    if host in ("::", "auto", "0.0.0.0"):
        try:
            s6 = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            s6.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            s6.bind(("::", port))
            s6.listen(128)
            sockets.append(s6)
        except Exception:
            pass
    return sockets


def run():
    import argparse, threading, uvicorn, webbrowser
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--data-dir", default=None, help="数据目录，优先于环境变量")
    ap.add_argument("--no-minimize", action="store_true", help="启动时不最小化到任务栏")
    ap.add_argument("--open-browser", action="store_true", help="启动后自动打开网页")
    ap.add_argument("--enable-autostart", action="store_true", help="开启 Windows 开机自启后退出")
    ap.add_argument("--disable-autostart", action="store_true", help="关闭 Windows 开机自启后退出")
    ap.add_argument("--autostart-status", action="store_true", help="查看开机自启状态后退出")
    args = ap.parse_args()

    os.environ["LINGGAN_PORT"] = str(args.port)
    data_dir = Path(args.data_dir).expanduser() if args.data_dir else None
    if args.data_dir:
        os.environ["LINGGAN_DATA_DIR"] = args.data_dir

    if args.enable_autostart:
        print(json.dumps(set_autostart(True, host=args.host, port=args.port, data_dir=data_dir), ensure_ascii=False, indent=2))
        return
    if args.disable_autostart:
        print(json.dumps(set_autostart(False, host=args.host, port=args.port, data_dir=data_dir), ensure_ascii=False, indent=2))
        return
    if args.autostart_status:
        print(json.dumps(get_autostart_status(host=args.host, port=args.port), ensure_ascii=False, indent=2))
        return

    if not args.no_minimize and os.environ.get("LINGGAN_NO_MINIMIZE", "").strip() != "1":
        minimize_console_to_taskbar(f"灵感圣坛 ({args.host}:{args.port})")

    if args.open_browser:
        url = f"http://{'127.0.0.1' if args.host in ('0.0.0.0', '::', 'auto') else args.host}:{args.port}"
        threading.Thread(target=lambda: (time.sleep(1.2), webbrowser.open(url)), daemon=True).start()

    sockets = _bind_dual_stack_sockets(args.host, args.port)
    if sockets:
        cfg = uvicorn.Config(app, host=args.host, port=args.port)
        uvicorn.Server(cfg).run(sockets=sockets)
    else:
        uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    run()
