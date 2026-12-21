"""原 app/main.py 里的 /api/creator/* 与 /api/auth/* 接口，原样搬运，逻辑不变。"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .. import auth
from ..deps import (
    can_first_bind_otp,
    creator_authed,
    is_local_request,
    otp_active,
    token_of,
)

router = APIRouter()


@router.get("/api/creator/status")
def creator_status(request: Request):
    pset = auth.is_creator_password_set()
    otp_mode = auth.auth_mode() == "otp"
    otp_on = otp_active()
    unlocked = creator_authed(request) if (pset or otp_on) else False
    return {"ok": True, "password_set": pset, "unlocked": unlocked,
            "require_setup": (not pset) and not otp_on,
            "otp_mode": otp_mode, "otp_bound": otp_on,
            "otp_authed": (auth.check_token(token_of(request)) if otp_on else (not otp_mode)),
            "otp_replaces_password": otp_on,
            "can_bind_otp": otp_mode and not otp_on and can_first_bind_otp(request),
            "can_setup": (not pset) and (is_local_request(request) or _agent_token_hdr_ok(request)
                                         or (otp_on and auth.check_token(token_of(request))))}


def _agent_token_hdr_ok(request: Request) -> bool:
    from ..deps import agent_token_valid
    return agent_token_valid(request)


@router.post("/api/creator/setup")
async def creator_setup(request: Request):
    if otp_active():
        return JSONResponse({"ok": False, "otp_required": True, "error": "已开启 OTP，用 OTP 验证即可，不需要创作者密码"}, status_code=400)
    if auth.is_creator_password_set():
        return JSONResponse({"ok": False, "error": "已设置过密码，请先解锁后再在设置中修改"}, status_code=401)
    otp_ok = auth.auth_mode() == "otp" and auth.check_token(token_of(request))
    if not (is_local_request(request) or _agent_token_hdr_ok(request) or otp_ok):
        return JSONResponse({"ok": False, "error": "首次设置创作者密码只能在本机（127.0.0.1）完成，或在 Docker OTP 登录后设置"}, status_code=403)
    body = await request.json() or {}
    res = auth.set_creator_password(str(body.get("password") or ""))
    if not res.get("ok"):
        return JSONResponse(res, status_code=400)
    tok = auth.create_creator_token()
    resp = JSONResponse({"ok": True, "token": tok, "unlocked": True, "password_set": True})
    resp.set_cookie("linggan_creator", tok, httponly=True, samesite="lax", max_age=auth.SESSION_DAYS * 86400)
    return resp


@router.post("/api/creator/unlock")
async def creator_unlock(request: Request):
    if otp_active():
        if auth.check_token(token_of(request)):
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


@router.post("/api/creator/change-password")
async def creator_change_password(request: Request):
    if auth.is_creator_password_set() and not creator_authed(request):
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


@router.post("/api/creator/lock")
def creator_lock(request: Request):
    auth.logout(request.cookies.get("linggan_session"))
    resp = JSONResponse({"ok": True, "unlocked": False})
    resp.delete_cookie("linggan_creator")
    resp.delete_cookie("linggan_session")
    return resp


@router.get("/api/auth/status")
def auth_status(request: Request):
    from ..deps import authed
    return {"auth_mode": auth.auth_mode(), "bound": auth.is_bound(),
            "authed": authed(request) if auth.auth_mode() == "otp" else True}


@router.post("/api/auth/setup")
async def auth_setup(request: Request):
    if auth.auth_mode() != "otp":
        return {"ok": False, "error": "当前是免 OTP 模式（本地 EXE / 本地运行），不用绑定"}
    if auth.is_bound() and not auth.check_token(token_of(request)):
        return JSONResponse({"ok": False, "error": "换绑请先用旧 OTP 登录"}, status_code=401)
    if not auth.is_bound() and not can_first_bind_otp(request):
        return JSONResponse({"ok": False, "error": "首次绑定 OTP 请在 NAS 部署脚本里完成（NAS一键更新.bat），或先用创作者密码解锁"}, status_code=403)
    return {"ok": True, **auth.start_setup()}


@router.post("/api/auth/bind")
async def auth_bind(request: Request):
    if auth.auth_mode() != "otp":
        return JSONResponse({"ok": False, "error": "当前是免 OTP 模式"}, status_code=400)
    body = await request.json()
    if auth.confirm_setup((body or {}).get("code", "")):
        return {"ok": True, "message": "绑定成功，以后登录都要输 OTP"}
    return JSONResponse({"ok": False, "error": "验证码不对，请看好手机上的 6 位数再输"}, status_code=400)


@router.post("/api/auth/login")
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


@router.post("/api/auth/logout")
async def auth_logout(request: Request):
    auth.logout(token_of(request))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("linggan_session")
    return resp
