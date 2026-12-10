"""灵感圣坛 v3.8.1：微信客户审核、分级权限管理与 API 物理字段裁切中间件。

核心安全红线：
1. 剪辑工作流（edit_workflows）对客户永久锁定，后端物理删除，绝不下发；
2. AI 视频/图片生成提示词（recreate_prompts 等）按客户权限 allow_ai_prompts 控制；
3. 实拍拍摄方案（shooting / storyboard_template / hook_formula）按客户权限 allow_shooting 控制；
4. 预留微信小程序 /api/client/wx-login（code2Session）接口，后期配置 WX_APPID/WX_SECRET 即可无缝启用。
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

router = APIRouter()
_LOCK = threading.Lock()


def _data_path() -> Path:
    base = Path(os.environ.get("DATA_DIR") or Path(__file__).resolve().parent.parent / "data")
    base.mkdir(parents=True, exist_ok=True)
    return base / "clients.json"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _load_clients() -> list[dict[str, Any]]:
    p = _data_path()
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_clients(rows: list[dict[str, Any]]) -> None:
    p = _data_path()
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def _normalize_perms(perms: dict[str, Any] | None) -> dict[str, bool]:
    p = perms or {}
    return {
        "allow_ai_prompts": bool(p.get("allow_ai_prompts", False)),
        "allow_shooting": bool(p.get("allow_shooting", True)),
        "allow_edit_workflows": False,  # 永久锁定：剪辑工作流绝不对客户开放
    }


def _find_by_token(token: str) -> dict[str, Any] | None:
    if not token:
        return None
    with _LOCK:
        for row in _load_clients():
            if row.get("token") == token:
                return row
    return None


def _get_client_token(request: Request) -> str:
    return (
        request.headers.get("X-Client-Token")
        or request.cookies.get("lg_client_token")
        or request.query_params.get("client_token")
        or ""
    ).strip()


def filter_item_for_client(item: dict[str, Any], perms: dict[str, bool]) -> dict[str, Any]:
    """按客户权限物理裁切单条灵感数据，防止前端 F12 抓包泄露未授权字段。"""
    if not isinstance(item, dict):
        return item
    out = dict(item)
    # 1. 剪辑工作流：永久物理删除
    out.pop("edit_workflows", None)
    out.pop("abs_path", None)
    out.pop("original_path", None)

    slots = dict(out.get("analysis_slots") or {}) if isinstance(out.get("analysis_slots"), dict) else {}

    # 2. AI 提示词权限
    if not perms.get("allow_ai_prompts", False):
        out["recreate_prompts"] = {}
        out.pop("original_prompt", None)
        out.pop("prompt", None)
        for k in ("cn_prompt_template", "en_prompt_template", "negative_prompt", "ai_production_spec", "en"):
            slots.pop(k, None)

    # 3. 实拍拍摄方案权限
    if not perms.get("allow_shooting", False):
        for k in ("shooting", "storyboard_template", "hook_formula", "hybrid_spec", "segments"):
            slots.pop(k, None)

    # 后期包装里的剪辑细节也做保护
    if isinstance(slots.get("post_production"), dict):
        pp = dict(slots["post_production"])
        pp.pop("editing_techniques", None)
        pp.pop("剪辑手法", None)
        slots["post_production"] = pp

    if slots:
        out["analysis_slots"] = slots
    return out


class ClientPermissionMiddleware(BaseHTTPMiddleware):
    """拦截客户侧 /api/items 响应，按已审核权限物理裁切敏感字段。"""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        path = request.url.path or ""
        if request.method != "GET" or not path.startswith("/api/items"):
            return response

        token = _get_client_token(request)
        view_mode = (request.headers.get("X-View-Mode") or request.query_params.get("view") or "").lower()
        if not token and view_mode != "client":
            return response

        client = _find_by_token(token) if token else None
        if client and client.get("status") == "approved":
            perms = _normalize_perms(client.get("perms"))
        else:
            perms = {"allow_ai_prompts": False, "allow_shooting": False, "allow_edit_workflows": False}

        ct = (response.headers.get("content-type") or "").lower()
        if "application/json" not in ct:
            return response

        body = b""
        async for chunk in response.body_iterator:
            body += chunk
        try:
            payload = json.loads(body.decode("utf-8"))
        except Exception:
            return Response(content=body, status_code=response.status_code, headers=dict(response.headers))

        if isinstance(payload, dict):
            if isinstance(payload.get("items"), list):
                payload["items"] = [filter_item_for_client(x, perms) for x in payload["items"]]
            elif isinstance(payload.get("item"), dict):
                payload["item"] = filter_item_for_client(payload["item"], perms)
            elif "id" in payload and ("recreate_prompts" in payload or "edit_workflows" in payload):
                payload = filter_item_for_client(payload, perms)
            payload["_client_perms"] = perms
        elif isinstance(payload, list):
            payload = [filter_item_for_client(x, perms) for x in payload]

        headers = dict(response.headers)
        headers.pop("content-length", None)
        return JSONResponse(content=payload, status_code=response.status_code, headers=headers)


# -------------------- 客户侧接口 --------------------

@router.post("/api/client/apply")
async def client_apply(request: Request):
    """客户在微信浏览器/竖屏页提交微信号申请开通访问。"""
    body = await request.json()
    wechat_id = str(body.get("wechat_id") or "").strip()[:60]
    nickname = str(body.get("nickname") or "").strip()[:40]
    phone = str(body.get("phone") or "").strip()[:30]
    note = str(body.get("note") or "").strip()[:120]
    if not wechat_id:
        return {"ok": False, "error": "请填写您的微信号"}

    with _LOCK:
        rows = _load_clients()
        existing = next((r for r in rows if (r.get("wechat_id") or "").lower() == wechat_id.lower()), None)
        if existing:
            if nickname:
                existing["nickname"] = nickname
            if phone:
                existing["phone"] = phone
            if note:
                existing["note"] = note
            existing["updated_at"] = _now()
            _save_clients(rows)
            approved = existing.get("status") == "approved"
            resp = JSONResponse({
                "ok": True,
                "status": existing.get("status", "pending"),
                "token": existing.get("token", "") if approved else "",
                "perms": _normalize_perms(existing.get("perms")) if approved else {"allow_ai_prompts": False, "allow_shooting": False, "allow_edit_workflows": False},
                "message": "已审核通过，欢迎使用" if approved else "您的申请已提交，请等待创作者审核通过",
            })
            if approved and existing.get("token"):
                resp.set_cookie("lg_client_token", existing["token"], max_age=86400 * 90, samesite="lax")
            return resp

        cid = f"cli_{int(time.time())}_{secrets.token_hex(3)}"
        new_row = {
            "id": cid,
            "wechat_id": wechat_id,
            "nickname": nickname or wechat_id,
            "phone": phone,
            "openid": "",
            "note": note,
            "status": "pending",
            "token": f"lgc_{secrets.token_urlsafe(24)}",
            "perms": _normalize_perms({"allow_ai_prompts": False, "allow_shooting": True}),
            "created_at": _now(),
            "updated_at": _now(),
        }
        rows.insert(0, new_row)
        _save_clients(rows)

    return {
        "ok": True,
        "status": "pending",
        "message": "申请已提交，请联系创作者在后台审核通过后刷新即可",
    }


@router.get("/api/client/me")
async def client_me(request: Request):
    """查询当前客户认证状态与已授权权限。"""
    token = _get_client_token(request)
    if not token:
        return {
            "ok": True,
            "status": "guest",
            "perms": {"allow_ai_prompts": False, "allow_shooting": False, "allow_edit_workflows": False},
        }
    c = _find_by_token(token)
    if not c:
        return {
            "ok": True,
            "status": "guest",
            "perms": {"allow_ai_prompts": False, "allow_shooting": False, "allow_edit_workflows": False},
        }
    approved = c.get("status") == "approved"
    return {
        "ok": True,
        "status": c.get("status", "pending"),
        "wechat_id": c.get("wechat_id", ""),
        "nickname": c.get("nickname", ""),
        "perms": _normalize_perms(c.get("perms")) if approved else {"allow_ai_prompts": False, "allow_shooting": False, "allow_edit_workflows": False},
    }


@router.post("/api/client/wx-login")
async def client_wx_login(request: Request):
    """预留给微信小程序的 wx.login code2Session 接口（后期配置 WX_APPID / WX_SECRET 启用）。"""
    import requests as _req
    body = await request.json()
    code = str(body.get("code") or "").strip()
    appid = os.environ.get("WX_APPID", "").strip()
    secret = os.environ.get("WX_SECRET", "").strip()
    if not appid or not secret:
        return {"ok": False, "error": "服务端尚未配置 WX_APPID / WX_SECRET（小程序暂未启用）"}
    if not code:
        return {"ok": False, "error": "缺少 wx.login code"}
    try:
        r = _req.get(
            "https://api.weixin.qq.com/sns/jscode2session",
            params={"appid": appid, "secret": secret, "js_code": code, "grant_type": "authorization_code"},
            timeout=10,
        ).json()
        openid = r.get("openid")
        if not openid:
            return {"ok": False, "error": f"微信登录失败：{r.get('errmsg') or r}"}
    except Exception as e:
        return {"ok": False, "error": f"请求微信接口异常：{e}"}

    with _LOCK:
        rows = _load_clients()
        c = next((x for x in rows if x.get("openid") == openid), None)
        if not c:
            return {"ok": True, "status": "unbound", "openid": openid, "message": "首次登录，请填写微信号提交审核"}
        approved = c.get("status") == "approved"
        return {
            "ok": True,
            "status": c.get("status", "pending"),
            "token": c.get("token", "") if approved else "",
            "nickname": c.get("nickname", ""),
            "perms": _normalize_perms(c.get("perms")) if approved else {"allow_ai_prompts": False, "allow_shooting": False, "allow_edit_workflows": False},
        }


# -------------------- 创作者后台管理接口 --------------------

@router.get("/api/clients")
async def admin_list_clients():
    """后台工作台：列出所有申请/已审核的微信客户。"""
    with _LOCK:
        rows = _load_clients()
    order = {"pending": 0, "approved": 1, "disabled": 2, "rejected": 3}
    rows.sort(key=lambda x: (order.get(x.get("status", "pending"), 9), x.get("updated_at", "")))
    for r in rows:
        r["perms"] = _normalize_perms(r.get("perms"))
    return {"ok": True, "clients": rows}


@router.post("/api/clients/{client_id}/review")
async def admin_review_client(client_id: str, request: Request):
    """后台工作台：审核客户状态并更新分级权限。"""
    body = await request.json()
    with _LOCK:
        rows = _load_clients()
        target = next((r for r in rows if r.get("id") == client_id), None)
        if not target:
            return {"ok": False, "error": "未找到该客户记录"}
        if body.get("status") in ("pending", "approved", "rejected", "disabled"):
            target["status"] = body["status"]
        if isinstance(body.get("perms"), dict):
            cur = _normalize_perms(target.get("perms"))
            if "allow_ai_prompts" in body["perms"]:
                cur["allow_ai_prompts"] = bool(body["perms"]["allow_ai_prompts"])
            if "allow_shooting" in body["perms"]:
                cur["allow_shooting"] = bool(body["perms"]["allow_shooting"])
            cur["allow_edit_workflows"] = False
            target["perms"] = cur
        if "note" in body:
            target["note"] = str(body["note"] or "")[:120]
        target["updated_at"] = _now()
        _save_clients(rows)
        return {"ok": True, "client": target}


@router.delete("/api/clients/{client_id}")
async def admin_delete_client(client_id: str):
    """后台工作台：删除客户记录。"""
    with _LOCK:
        rows = _load_clients()
        new_rows = [r for r in rows if r.get("id") != client_id]
        if len(new_rows) == len(rows):
            return {"ok": False, "error": "未找到该客户记录"}
        _save_clients(new_rows)
    return {"ok": True}
