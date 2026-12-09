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

app = FastAPI(title="灵感圣坛", version="3.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

WEB_DIR = BUNDLE_DIR / "web"

@app.on_event("startup")
def _startup():
    ensure_dirs()
    db.init_db()
    start_background_purger()


_RATE: dict[str, list[float]] = {}


def _rate_ok(bucket: str, ip: str, limit: int, window: int = 3600) -> bool:
    """简单的内存限流：客户端（非创作者）调用会消耗 AI 额度或写盘的接口时用。"""
    import time as _t
    now = _t.time()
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


def _creator_authed(request: Request) -> bool:
    if _agent_token_valid(request):
        return True
    if not auth.is_creator_password_set():
        # 没设创作者密码时：只有本机直连视为创作者（外网访问一律按客户处理）
        return _is_local_request(request)
    return auth.check_creator_token(_creator_token_of(request))


def _is_creator_view(request: Request) -> bool:
    """创作者身份 + 当前不是“客户展厅视图”（创作者切到客户展厅给客户看时，接口也按客户脱敏）。"""
    if (request.headers.get("x-view-mode") or "").lower() == "client":
        return False
    return _creator_authed(request)


def _is_creator_only_request(request: Request) -> bool:
    p = request.url.path
    m = request.method.upper()
    if p.startswith(("/api/relay", "/api/storage", "/api/ai-config", "/api/resolver-config",
                     "/api/autostart", "/api/admin/", "/api/temp-video", "/api/tasks", "/api/library",
                     "/api/memory", "/api/mcp-status", "/api/mcp-auth", "/api/config/")):
        return True
    if p.startswith("/api/proposals") and (m != "POST" or p != "/api/proposals"):
        return True
    if p.startswith("/api/items") and m in ("POST", "PUT", "PATCH", "DELETE"):
        return True
    return False


_CLIENT_HIDDEN = ("prompt", "prompt_source", "creation_mode", "ai_model", "edit_tool", "edit_workflow", "rel_path",
                  "abs_path", "original_path", "original_url", "recreate_prompts", "edit_workflows", "analysis_slots",
                  "prompt_ratings", "user_note", "analysis_status", "analysis_mode", "analysis_error",
                  "editing_technique", "voice_tone", "subtitle_style", "sticker_style", "author", "updated_at")


def _sanitize_for_client(item: dict) -> dict:
    out = dict(item)
    for k in _CLIENT_HIDDEN:
        out.pop(k, None)
    return out


def _authed(request: Request) -> bool:
    # OTP 模式未启用，或未绑定，都不挡（绑定流程本身要能走通）；已绑定才校验会话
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
    if auth.auth_mode() == "otp" and auth.is_bound():
        if p.startswith("/api/") and not p.startswith("/api/auth/") and p != "/health":
            if not auth.check_token(_token_of(request)):
                return JSONResponse({"ok": False, "error": "请先用 OTP 登录"}, status_code=401)
        if p.startswith("/files/"):
            if not auth.check_token(_token_of(request)):
                return JSONResponse({"ok": False, "error": "请先用 OTP 登录"}, status_code=401)
    if p == "/mcp" and (auth.mcp_require_auth() or (auth.auth_mode() == "otp" and auth.is_bound())):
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
    if _is_creator_only_request(request) and not _creator_authed(request):
        return JSONResponse({"ok": False, "creator_locked": True, "error": "请先验证创作者工作台密码"}, status_code=401)
    return await call_next(request)


@app.get("/api/creator/status")
def creator_status(request: Request):
    pset = auth.is_creator_password_set()
    unlocked = _creator_authed(request) if pset else False
    return {"ok": True, "password_set": pset, "unlocked": unlocked, "require_setup": not pset,
            "can_setup": (not pset) and (_is_local_request(request) or _agent_token_valid(request)
                                         or (auth.auth_mode() == "otp" and auth.check_token(_token_of(request))))}


@app.post("/api/creator/setup")
async def creator_setup(request: Request):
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
def creator_lock():
    resp = JSONResponse({"ok": True, "unlocked": False})
    resp.delete_cookie("linggan_creator")
    return resp


@app.get("/api/auth/status")
def auth_status(request: Request):
    return {"auth_mode": auth.auth_mode(), "bound": auth.is_bound(),
            "authed": _authed(request) if auth.auth_mode() == "otp" else True}


@app.post("/api/auth/setup")
async def auth_setup(request: Request):
    """初次绑定：未绑定时直接给二维码；已绑定时换绑，必须先登录（验旧码进来的会话）。"""
    if auth.auth_mode() != "otp":
        return {"ok": False, "error": "当前是免 OTP 模式（本地 EXE / 本地运行），不用绑定"}
    if auth.is_bound() and not auth.check_token(_token_of(request)):
        return JSONResponse({"ok": False, "error": "换绑请先用旧 OTP 登录"}, status_code=401)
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
    """返回外网中转域名、DDNS-go 填充候选、MCP 地址与非本机智能体对接配置。"""
    return _req_relay(request, refresh=refresh)


@app.post("/api/relay")
async def relay_save(request: Request):
    """保存勾选的外网方式（Cloudflare Tunnel / DDNS-go / none）与对应域名。"""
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
    """临时完整视频直链（供支持视频流的智能体短期分析，默认 5 分钟自动清理，不永久占盘）。"""
    path = get_temp_video(token)
    if not path:
        return JSONResponse({"ok": False, "error": "临时视频不存在或已过期清理"}, status_code=404)
    return FileResponse(str(path), media_type="video/mp4", filename=path.name)


@app.delete("/api/temp-video/{token}")
def delete_temp_video(token: str):
    return {"ok": True, "deleted": cleanup_temp_video(token)}


@app.get("/api/mcp-status")
def mcp_status_get(limit: int = 50):
    st = mcp_audit.get_mcp_status(limit=limit)
    st["require_auth"] = auth.mcp_require_auth()
    return st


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
    import time as _time
    payload = backup.export_config_backup()
    fname = f"linggan-config-backup-{_time.strftime('%Y%m%d-%H%M%S')}.json"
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
    out = [_with_urls(it, relay) if is_creator else _sanitize_for_client(_with_urls(it, relay)) for it in rows]
    return {"items": out, "public_url": relay["public_url"] if is_creator else "",
            "pending_count": len(list_pending(500)) if is_creator else 0}


@app.get("/api/items/{item_id}")
def get_one(item_id: str, request: Request):
    item = db.get_item(item_id)
    is_creator = _is_creator_view(request)
    if not item or (not is_creator and (item.get("analysis_status") or "") in db.PENDING_STATUSES):
        return JSONResponse({"ok": False, "error": "没找到这个编号"}, status_code=404)
    out = _with_urls(item, _req_relay(request))
    return out if is_creator else _sanitize_for_client(out)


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
    """创作者 / 智能体补充修改素材字段（含 source_kind、各模型复刻提示词、各软件工作流）。"""
    body = await request.json() or {}
    res = update_item_fields(item_id, body)
    if not res.get("ok"):
        return JSONResponse(res, status_code=404)
    return {"ok": True, **_with_urls(res["item"], _req_relay(request))}


@app.post("/api/items/{item_id}/pack")
async def item_pack(item_id: str, request: Request):
    """对内执行包：按目标模型生成复刻提示词 + 按剪辑/修图软件生成 AI 操控工作流。"""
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
    from .vector_memory import reindex_all
    n = await run_in_threadpool(reindex_all)
    return {"ok": True, "indexed": n}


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
    """丢个灵感：加入“待 MCP 智能体处理”队列。链接先不下载，智能体领取时再解析；上传的文件先抽帧/存原图。"""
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
    """大白话检索：客户与创作者都可用。本地 AI 只用来解读需求与重排检索结果。"""
    body = await request.json() or {}
    query = str(body.get("query") or "").strip()[:500]
    if not query:
        return JSONResponse({"ok": False, "error": "请先输入需求"}, status_code=400)
    is_creator = _is_creator_view(request)
    if not is_creator and not _rate_ok("ai-search", _client_ip(request), 60):
        return JSONResponse({"ok": False, "error": "搜索太频繁了，请稍后再试"}, status_code=429)
    relay = _req_relay(request)
    from .search import recommend
    r = await run_in_threadpool(recommend, query, "done")
    recs = [_with_urls(it, relay) for it in r["recommendations"]]
    if not is_creator:
        recs = [{**_sanitize_for_client(it), "reason": it.get("reason", "")} for it in recs]
        return {"ok": True, "query": query, "mode": r["mode"], "recommendations": recs}
    return {"ok": True, "query": query, "parsed": r["parsed"], "mode": r["mode"],
            "public_url": relay["public_url"], "recommendations": recs, "suggestion": r["suggestion"]}


@app.get("/api/qr")
def make_qr(url: str = ""):
    """为原视频链接生成二维码 PNG，客户手机一扫直接跳 App 看完整原片。"""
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
    """客户提交推广意向单：每个勾选的案例写需求说明 + 提供的素材文件名（如：这个卡通图配 001.jpg 按…复刻）。"""
    body = await request.json() or {}
    is_creator = _is_creator_view(request)
    if not is_creator and not _rate_ok("proposal", _client_ip(request), 20):
        return JSONResponse({"ok": False, "error": "提交太频繁了，请稍后再试"}, status_code=429)
    record = await run_in_threadpool(proposals.create, body)
    if is_creator:
        return {"ok": True, "proposal": record}
    return {"ok": True, "proposal": {"id": record["id"], "result": proposals.client_view(record)}}


@app.get("/api/proposals")
def list_proposals(limit: int = 50):
    return {"ok": True, "proposals": proposals.list_all(max(1, min(int(limit or 50), 200)))}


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
    rec = proposals.set_status(pid, str(body.get("status") or ""))
    return {"ok": True, "proposal": rec} if rec else JSONResponse({"ok": False, "error": "没找到这张意向单"}, status_code=404)

@app.post("/api/admin/rebuild")
async def rebuild():
    return {"ok": True, **(await run_in_threadpool(db.rebuild_index))}

@app.get("/mcp")
def mcp_discovery(request: Request):
    """MCP 端点自描述信息（方便远程智能体发现外网中转地址与工具清单）。"""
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
    """Streamable HTTP：POST 一个 JSON-RPC 请求，返回一个 JSON-RPC 响应。"""
    body = await request.json()
    headers = dict(request.headers)
    scheme = request.url.scheme
    ip = _client_ip(request)
    if isinstance(body, list):
        res = [await run_in_threadpool(handle_one, b, headers, scheme, ip) for b in body]
        return [r for r in res if r is not None]
    return (await run_in_threadpool(handle_one, body, headers, scheme, ip)) or {}


def handle_one(req: dict, request_headers: dict | None = None, request_scheme: str = "http", client_ip: str = "") -> dict | None:
    # 复用 stdio 的处理逻辑（initialize / tools/list / tools/call / ping）
    from .mcp_server import handle
    return handle(req, request_headers=request_headers, request_scheme=request_scheme, client_ip=client_ip, transport="streamable-http")

# 动态静态文件：/files/... 对应当前配置的 data/library（支持工作台切换数据目录立即生效）
ensure_dirs()


_SERVABLE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}


@app.get("/files/{file_path:path}")
def serve_library_file(file_path: str, request: Request):
    """只放行图片（3 帧 / 预览图）；meta.json 等元数据一律不对外；原图仅创作者可看。"""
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
    import argparse, threading, time, uvicorn, webbrowser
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
