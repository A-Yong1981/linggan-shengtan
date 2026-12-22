"""灵感圣坛 v3.8.5：微信客户审核、分级权限管理与客户视图字段裁切（client_view）。

核心安全红线：
1. 剪辑工作流（edit_workflows）对客户永久锁定，后端物理删除，绝不下发；
2. AI 视频/图片生成提示词（recreate_prompts 等）按客户权限 allow_ai_prompts 控制；
3. 实拍拍摄方案（shooting / storyboard_template / hook_formula）按客户权限 allow_shooting 控制；
4. 预留微信小程序 /api/client/wx-login（code2Session）接口，后期配置 WX_APPID/WX_SECRET 即可无缝启用。
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .rate_store import rate_ok

router = APIRouter()
GUEST_PERMS = {"allow_ai_prompts": False, "allow_shooting": False, "allow_ai_search": False,
               "allow_image_search": False, "allow_edit_workflows": False}
_LOCK = threading.Lock()


def _legacy_paths() -> list[Path]:
    """v3.8.1 ~ v3.8.4 的旧存放位置：DATA_DIR 环境变量，或代码目录旁的 ./data（Docker 里是容器内 /app/data，重建即丢）。"""
    out = []
    if os.environ.get("DATA_DIR"):
        out.append(Path(os.environ["DATA_DIR"]) / "clients.json")
    out.append(Path(__file__).resolve().parent.parent / "data" / "clients.json")
    return out


def _data_path() -> Path:
    """客户审核数据与素材库放在同一个数据目录（get_data_dir：LINGGAN_DATA_DIR / 工作台存储设置 / 默认 ./data），
    Docker / NAS 部署时落在挂载卷里，重建容器不丢。新位置还没有文件、旧位置有时，自动复制过来（旧文件保留不删）。"""
    from .config import get_data_dir
    base = Path(get_data_dir())
    base.mkdir(parents=True, exist_ok=True)
    p = base / "clients.json"
    if not p.exists():
        for old in _legacy_paths():
            try:
                if old.is_file() and old.resolve() != p.resolve():
                    import shutil
                    shutil.copy2(old, p)
                    break
            except Exception:
                continue
    return p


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
        "allow_ai_search": bool(p.get("allow_ai_search", False)),        # ✨ 大白话 AI 搜索（消耗大模型 token）
        "allow_image_search": bool(p.get("allow_image_search", False)),  # 📷 以图搜图（占用图文向量服务算力）
        "allow_edit_workflows": False,  # 永久锁定：剪辑工作流绝不对客户开放
    }


def _find_by_token(token: str) -> dict[str, Any] | None:
    if not token:
        return None
    with _LOCK:
        for row in _load_clients():
            rtok = str(row.get("token") or "")
            if rtok and hmac.compare_digest(rtok, token):
                return row
    return None


def _get_client_token(request: Request) -> str:
    return (
        request.headers.get("X-Client-Token")
        or request.cookies.get("lg_client_token")
        or request.query_params.get("client_token")
        or ""
    ).strip()



# 无论什么权限都对客户物理删除的字段：剪辑工作流、内部路径、内部状态与创作者备注
ALWAYS_HIDDEN = ("edit_workflows", "edit_workflow", "edit_tool", "abs_path", "original_path", "original_url", "rel_path",
                 "prompt_source", "creation_mode", "ai_model", "prompt_ratings", "user_note", "analysis_status",
                 "analysis_mode", "analysis_error", "editing_technique", "voice_tone", "subtitle_style", "sticker_style",
                 "author", "updated_at", "temp_video_token", "temp_video_path", "instructions")
# allow_ai_prompts=True 才保留
AI_ITEM_KEYS = ("prompt", "original_prompt")
AI_SLOT_KEYS = ("cn_prompt_template", "en_prompt_template", "negative_prompt", "ai_production_spec", "image_commercial_spec", "en")
# allow_shooting=True 才保留（实拍拍摄方案）
SHOOT_SLOT_KEYS = ("shooting", "storyboard_template", "hook_formula", "hybrid_spec", "segments", "content_type", "content_type_reason")


def perms_for_request(request: Request) -> dict[str, bool]:
    """按请求里的客户令牌（X-Client-Token 头 / lg_client_token cookie / client_token 参数）取权限；
    没有令牌、令牌无效或未审核通过一律按访客最小权限。"""
    token = _get_client_token(request)
    c = _find_by_token(token) if token else None
    if c and c.get("status") == "approved":
        return _normalize_perms(c.get("perms"))
    return dict(GUEST_PERMS)


def client_view(item: dict[str, Any], perms: dict[str, bool] | None = None) -> dict[str, Any]:
    """客户视图的唯一裁切入口（main.py 的 /api/items、/api/items/{id}、ai-search、image-search、similar 都走这里）。
    analysis_slots 按白名单重建：只放权限允许的键，其余（关键帧路径、转写、后期包装拆解、智能体草稿等）一律不下发。"""
    if not isinstance(item, dict):
        return item
    perms = perms or GUEST_PERMS
    out = dict(item)
    for k in ALWAYS_HIDDEN:
        out.pop(k, None)
    for k in list(out.keys()):
        if k.endswith("_abs"):
            out.pop(k, None)
    src = item.get("analysis_slots") if isinstance(item.get("analysis_slots"), dict) else {}
    slots: dict[str, Any] = {}
    if perms.get("allow_ai_prompts"):
        rp = item.get("recreate_prompts")
        out["recreate_prompts"] = rp if isinstance(rp, dict) else {}
        slots.update({k: src[k] for k in AI_SLOT_KEYS if k in src})
    else:
        out["recreate_prompts"] = {}
        for k in AI_ITEM_KEYS:
            out.pop(k, None)
    if perms.get("allow_shooting"):
        slots.update({k: src[k] for k in SHOOT_SLOT_KEYS if k in src})
    if slots:
        out["analysis_slots"] = slots
    else:
        out.pop("analysis_slots", None)
    return out


# 兼容旧名字
filter_item_for_client = client_view


# -------------------- 客户侧接口 --------------------

async def _safe_json(request: Request) -> dict[str, Any]:
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


@router.post("/api/client/apply")
async def client_apply(request: Request):
    """客户在微信浏览器/竖屏页提交微信号申请开通访问（支持附带小程序 openid 绑定）。"""
    from .deps import client_ip
    if not rate_ok("client-apply", client_ip(request), 20, 600):
        return JSONResponse({"ok": False, "error": "提交过于频繁，请稍后再试"}, status_code=429)
    body = await _safe_json(request)
    wechat_id = str(body.get("wechat_id") or "").strip()[:60]
    nickname = str(body.get("nickname") or "").strip()[:40]
    phone = str(body.get("phone") or "").strip()[:30]
    note = str(body.get("note") or "").strip()[:120]
    openid = str(body.get("openid") or "").strip()[:80]
    if not wechat_id:
        return {"ok": False, "error": "请填写您的微信号"}

    req_tok = _get_client_token(request)
    with _LOCK:
        rows = _load_clients()
        existing = next((r for r in rows if (r.get("wechat_id") or "").lower() == wechat_id.lower()), None)
        if existing:
            ex_tok = str(existing.get("token") or "")
            # 只有本来就持有该记录令牌的浏览器才能拿回令牌（防止别人填同一个微信号冒领已审核客户的权限）
            if not (req_tok and ex_tok and hmac.compare_digest(req_tok, ex_tok)):
                return {"ok": True, "status": "exists",
                        "message": "该微信号已提交过申请。如果是您本人换了手机或浏览器，请联系创作者在后台处理。"}
            if nickname:
                existing["nickname"] = nickname
            if phone:
                existing["phone"] = phone
            if note:
                existing["note"] = note
            if openid and not existing.get("openid"):
                existing["openid"] = openid
            existing["updated_at"] = _now()
            _save_clients(rows)
            approved = existing.get("status") == "approved"
            resp = JSONResponse({
                "ok": True,
                "status": existing.get("status", "pending"),
                "token": existing.get("token", "") if approved else "",
                "perms": _normalize_perms(existing.get("perms")) if approved else dict(GUEST_PERMS),
                "message": "已审核通过，欢迎使用" if approved else "您的申请已提交，请等待创作者审核通过",
            })
            if approved and existing.get("token"):
                resp.set_cookie("lg_client_token", existing["token"], max_age=86400 * 90, httponly=True, samesite="lax")
            return resp

        cid = f"cli_{int(time.time())}_{secrets.token_hex(3)}"
        new_row = {
            "id": cid,
            "wechat_id": wechat_id,
            "nickname": nickname or wechat_id,
            "phone": phone,
            "openid": openid,
            "note": note,
            "status": "pending",
            "token": f"lgc_{secrets.token_urlsafe(24)}",
            "perms": _normalize_perms({"allow_ai_prompts": False, "allow_shooting": True}),
            "created_at": _now(),
            "updated_at": _now(),
        }
        rows.insert(0, new_row)
        _save_clients(rows)

    # 令牌当场发给申请人：审核通过前它没有任何权限，通过后同一个令牌自动生效，无需重新申请
    resp = JSONResponse({
        "ok": True,
        "status": "pending",
        "token": new_row["token"],
        "message": "申请已提交，请联系创作者在后台审核通过后刷新即可",
    })
    resp.set_cookie("lg_client_token", new_row["token"], max_age=86400 * 90, httponly=True, samesite="lax")
    return resp


@router.get("/api/client/me")
async def client_me(request: Request):
    """查询当前客户认证状态与已授权权限。"""
    token = _get_client_token(request)
    if not token:
        return {
            "ok": True,
            "status": "guest",
            "perms": dict(GUEST_PERMS),
        }
    c = _find_by_token(token)
    if not c:
        return {
            "ok": True,
            "status": "guest",
            "perms": dict(GUEST_PERMS),
        }
    approved = c.get("status") == "approved"
    return {
        "ok": True,
        "status": c.get("status", "pending"),
        "wechat_id": c.get("wechat_id", ""),
        "nickname": c.get("nickname", ""),
        "perms": _normalize_perms(c.get("perms")) if approved else dict(GUEST_PERMS),
    }


@router.post("/api/client/wx-login")
async def client_wx_login(request: Request):
    """预留给微信小程序的 wx.login code2Session 接口（后期配置 WX_APPID / WX_SECRET 启用）。"""
    import requests as _req
    body = await _safe_json(request)
    code = str(body.get("code") or "").strip()
    appid = os.environ.get("WX_APPID", "").strip()
    secret = os.environ.get("WX_SECRET", "").strip()
    if not appid or not secret:
        return {"ok": False, "error": "服务端尚未配置 WX_APPID / WX_SECRET（小程序暂未启用）"}
    if not code:
        return {"ok": False, "error": "缺少 wx.login code"}
    try:
        def _do_wx():
            return _req.get(
                "https://api.weixin.qq.com/sns/jscode2session",
                params={"appid": appid, "secret": secret, "js_code": code, "grant_type": "authorization_code"},
                timeout=10,
            ).json()
        r = await run_in_threadpool(_do_wx)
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
            "perms": _normalize_perms(c.get("perms")) if approved else dict(GUEST_PERMS),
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
    body = await _safe_json(request)
    with _LOCK:
        rows = _load_clients()
        target = next((r for r in rows if r.get("id") == client_id), None)
        if not target:
            return {"ok": False, "error": "未找到该客户记录"}
        if body.get("status") in ("pending", "approved", "rejected", "disabled"):
            target["status"] = body["status"]
        if isinstance(body.get("perms"), dict):
            cur = _normalize_perms(target.get("perms"))
            for k in ("allow_ai_prompts", "allow_shooting", "allow_ai_search", "allow_image_search"):
                if k in body["perms"]:
                    cur[k] = bool(body["perms"][k])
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
