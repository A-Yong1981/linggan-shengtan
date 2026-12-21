"""原 app/main.py 里的素材库全貌统计、记忆/向量状态、全链路监控、每日热点、客户意向单、
索引重建等“创作者管理台”接口，原样搬运，逻辑不变。"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .. import db, proposals
from ..deps import client_ip, is_creator_view
from ..library import catalog
from ..rate_store import rate_ok

router = APIRouter()


# ---------- 全自动链路监控（v3.6） ----------

@router.get("/api/monitor/status")
async def monitor_status():
    from ..monitor import get_status
    return await run_in_threadpool(get_status)


@router.post("/api/monitor/run")
async def monitor_run(request: Request):
    from ..monitor import run_check
    try:
        body = await request.json()
    except Exception:
        body = {}
    deep = bool((body or {}).get("deep", False))
    return await run_in_threadpool(run_check, deep)


@router.post("/api/monitor/events/clear")
async def monitor_events_clear():
    from ..monitor import clear_events
    return await run_in_threadpool(clear_events)


@router.post("/api/monitor/config")
async def monitor_config_save(request: Request):
    from ..monitor import update_monitor_cfg
    body = await request.json() or {}
    return {"ok": True, "config": update_monitor_cfg(body)}


@router.get("/api/library")
def library_catalog():
    return {"ok": True, **catalog()}


@router.get("/api/memory/status")
def memory_status():
    from ..vector_memory import status
    return {"ok": True, **status()}


@router.post("/api/memory/reindex")
async def memory_reindex():
    from ..vector_memory import reindex_in_background
    return {"ok": True, "reindex": reindex_in_background(images=True)}


@router.post("/api/proposals")
async def create_proposal(request: Request):
    body = await request.json() or {}
    is_creator = is_creator_view(request)
    if not is_creator and not rate_ok("proposal", client_ip(request), 20):
        return JSONResponse({"ok": False, "error": "提交太频繁了，请稍后再试"}, status_code=429)
    record = await run_in_threadpool(proposals.create, body)
    if is_creator:
        return {"ok": True, "proposal": record}
    return {"ok": True, "proposal": {"id": record["id"], "result": proposals.client_view(record)}}


@router.get("/api/proposals")
def list_proposals(limit: int = 50, status: str = "", q: str = ""):
    rows = proposals.list_all(max(1, min(int(limit or 50), 200)), status=status, q=q)
    return {"ok": True, "proposals": rows, "pending_orders": proposals.pending_count()}


@router.get("/api/proposals/{pid}")
def get_proposal(pid: str):
    rec = proposals.get(pid)
    return {"ok": True, "proposal": rec} if rec else JSONResponse({"ok": False, "error": "没找到这张意向单"}, status_code=404)


@router.post("/api/proposals/{pid}/regenerate")
async def regenerate_proposal(pid: str, request: Request):
    body = await request.json() or {}
    rec = await run_in_threadpool(proposals.regenerate, pid, str(body.get("model") or ""), str(body.get("tool") or ""),
                                  body.get("per_item") or {})
    return {"ok": True, "proposal": rec} if rec else JSONResponse({"ok": False, "error": "没找到这张意向单"}, status_code=404)


@router.post("/api/proposals/{pid}/status")
async def proposal_status(pid: str, request: Request):
    body = await request.json() or {}
    note = body.get("creator_note") if "creator_note" in body else None
    rec = proposals.set_status(pid, str(body.get("status") or ""), creator_note=note)
    return {"ok": True, "proposal": rec, "pending_orders": proposals.pending_count()} if rec else JSONResponse({"ok": False, "error": "没找到这张意向单"}, status_code=404)


@router.delete("/api/proposals/{pid}")
def delete_proposal(pid: str):
    if not proposals.delete(pid):
        return JSONResponse({"ok": False, "error": "没找到这张意向单"}, status_code=404)
    return {"ok": True, "deleted": pid, "pending_orders": proposals.pending_count()}


@router.get("/api/trends")
async def get_trends(platform: str = ""):
    from ..trends import get_cached_trends
    return await run_in_threadpool(get_cached_trends, platform)


@router.get("/api/trends/config")
def trends_config_get():
    from ..trends import TREND_PLATFORMS, trends_cfg
    return {"ok": True, "config": trends_cfg(), "platforms": TREND_PLATFORMS}


@router.post("/api/trends/refresh")
async def refresh_trends(request: Request):
    from ..trends import fetch_daily_trends
    try:
        body = await request.json()
    except Exception:
        body = {}
    platform = str((body or {}).get("platform") or "all").strip()
    return await run_in_threadpool(fetch_daily_trends, platform, True)


@router.post("/api/trends/search")
async def search_trends(request: Request):
    from ..trends import creator_search_trends
    body = await request.json() or {}
    return await run_in_threadpool(
        creator_search_trends,
        str(body.get("keyword") or ""),
        str(body.get("platform") or "douyin"),
    )


@router.post("/api/trends/config")
async def trends_config_save(request: Request):
    from ..trends import update_trends_cfg
    body = await request.json() or {}
    return {"ok": True, "config": update_trends_cfg(body)}


@router.post("/api/admin/rebuild")
async def rebuild():
    return {"ok": True, **(await run_in_threadpool(db.rebuild_index))}
