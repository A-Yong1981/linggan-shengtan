"""原 app/main.py 里的素材 CRUD、任务队列、以图搜图/AI 搜索、二维码等接口，原样搬运，逻辑不变。"""
import io
import tempfile
import urllib.parse
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from .. import db
from ..clients import perms_for_request as _client_perms_of
from ..config import get_library_dir
from ..deps import (
    client_ip,
    client_search_denied,
    creator_authed,
    is_creator_view,
    req_relay,
    sanitize_for_client,
    with_urls,
)
from ..ingest import (
    cleanup_temp_video,
    create_drop_task,
    delete_item,
    get_temp_video,
    list_pending,
    rate_prompt,
    reset_task,
    update_item_fields,
)
from ..library import build_pack
from ..motion_export import build_motion_package
from ..rate_store import rate_ok

router = APIRouter()


@router.get("/api/temp-video/{token}")
def serve_temp_video(token: str):
    path = get_temp_video(token)
    if not path:
        return JSONResponse({"ok": False, "error": "临时视频不存在或已过期清理"}, status_code=404)
    return FileResponse(str(path), media_type="video/mp4", filename=path.name)


@router.delete("/api/temp-video/{token}")
def delete_temp_video(token: str):
    return {"ok": True, "deleted": cleanup_temp_video(token)}


def _image_hits_payload(request: Request, hits: list[dict]) -> list[dict]:
    relay = req_relay(request)
    is_creator = is_creator_view(request)
    perms = None if is_creator else _client_perms_of(request)
    by_id = {it["id"]: it for it in db.get_items([h["item_id"] for h in hits])}
    out = []
    for h in hits:
        it = by_id.get(h["item_id"])
        if not it or (it.get("analysis_status") or "") in db.PENDING_STATUSES:
            continue
        row = with_urls(it, relay)
        row = row if is_creator else sanitize_for_client(row, perms)
        row["similarity"] = h["similarity"]
        row["match_frame"] = h.get("frame", "")
        row["reason"] = f"画面相似度 {h['similarity']:.2f}" + ({"start": "（开头帧）", "middle": "（中间帧）", "end": "（结尾帧）"}.get(h.get("frame"), ""))
        out.append(row)
    return out


@router.post("/api/image-search")
async def image_search(request: Request, file: UploadFile | None = File(default=None)):
    from ..vector_memory import clip_available, image_index_count, search_images_by_image, search_images_by_text
    denied = client_search_denied(request, "allow_image_search")
    if denied:
        return denied
    if not is_creator_view(request) and not rate_ok("image-search", client_ip(request), 60):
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
    perms = None if is_creator_view(request) else _client_perms_of(request)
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


@router.get("/api/items/{item_id}/similar")
async def item_similar(item_id: str, request: Request, limit: int = 8):
    from ..vector_memory import clip_available, similar_items
    if not clip_available():
        return {"ok": True, "available": False, "items": []}
    hits = await run_in_threadpool(similar_items, item_id, max(1, min(int(limit or 8), 24)))
    out = {"ok": True, "available": True, "items": _image_hits_payload(request, hits)}
    if not is_creator_view(request):
        out["_client_perms"] = _client_perms_of(request)
    return out


@router.get("/api/items")
def list_items(request: Request, q: str = "", media_type: str = "", l1: str = "", l2: str = "", l3: str = "",
               keywords: str = "", creation_mode: str = "", source_kind: str = "", status: str = "done",
               limit: int = 100):
    qq = " ".join(x for x in [q, keywords] if x)
    relay = req_relay(request)
    is_creator = is_creator_view(request)
    st = (status or "done").lower() if is_creator else "done"
    rows = db.list_items({"q": qq, "media_type": media_type, "l1": l1, "l2": l2, "l3": l3,
                          "creation_mode": creation_mode, "source_kind": source_kind, "status": st},
                         limit=max(1, min(int(limit or 100), 500)))
    if is_creator:
        return {"items": [with_urls(it, relay) for it in rows], "public_url": relay["public_url"],
                "pending_count": len(list_pending(500))}
    from ..ingest import has_visual as _has_visual
    perms = _client_perms_of(request)
    rows = [it for it in rows if _has_visual(it)]   # 没有画面的素材不进客户展厅
    return {"items": [sanitize_for_client(with_urls(it, relay), perms) for it in rows], "public_url": "",
            "pending_count": 0, "_client_perms": perms}


@router.get("/api/items/{item_id}")
def get_one(item_id: str, request: Request):
    item = db.get_item(item_id)
    is_creator = is_creator_view(request)
    if not item or (not is_creator and (item.get("analysis_status") or "") in db.PENDING_STATUSES):
        return JSONResponse({"ok": False, "error": "没找到这个编号"}, status_code=404)
    out = with_urls(item, req_relay(request))
    if is_creator:
        return out
    perms = _client_perms_of(request)
    return {**sanitize_for_client(out, perms), "_client_perms": perms}


@router.post("/api/items/{item_id}/plan")
async def set_plan(item_id: str, request: Request):
    body = await request.json() or {}
    data = {k: str(body[k] or "").strip() for k in ("creation_mode", "ai_model", "edit_tool", "edit_workflow") if k in body}
    if data.get("creation_mode") not in (None, "ai_recreate", "video_edit", ""):
        return JSONResponse({"ok": False, "error": "creation_mode 只能是 ai_recreate（AI复刻）或 video_edit（视频剪辑创作）"}, status_code=400)
    res = update_item_fields(item_id, data)
    if not res.get("ok"):
        return JSONResponse(res, status_code=404)
    return {"ok": True, **with_urls(res["item"], req_relay(request))}


@router.post("/api/items/{item_id}/meta")
async def update_item_meta(item_id: str, request: Request):
    body = await request.json() or {}
    res = update_item_fields(item_id, body)
    if not res.get("ok"):
        return JSONResponse(res, status_code=404)
    return {"ok": True, **with_urls(res["item"], req_relay(request))}


@router.post("/api/items/{item_id}/pack")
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


@router.post("/api/items/{item_id}/rate")
async def item_rate(item_id: str, request: Request):
    body = await request.json() or {}
    res = await run_in_threadpool(rate_prompt, item_id, str(body.get("key") or "base"), int(body.get("rating") or 0))
    if not res.get("ok"):
        return JSONResponse(res, status_code=404)
    return {"ok": True, "prompt_ratings": res["item"].get("prompt_ratings")}


@router.delete("/api/items/{item_id}")
def item_delete(item_id: str):
    res = delete_item(item_id)
    return res if res.get("ok") else JSONResponse(res, status_code=404)


@router.get(
    "/api/items/{item_id}/export.motion",
    summary="把一条素材导出为 .motion 模板包（zip）",
    description=(
        "组装 motion.json / assets / params.schema.json / guide.json / README.md 等内容打包成 "
        ".motion（zip 容器），给 Claude Code / Codex 等 AI 编程助手读取复用。原图/原视频仅在"
        "创作者已鉴权（creator_authed）时才打包进去，复用 app/deps.py 里现成的判断，不单独发明"
        "一套权限逻辑。按 ERROR_CODES.md 的约定返回 error_code（本接口是新增接口，从一开始就带"
        "error_code，不是从 main.py 原样搬运的老接口）。"
    ),
)
def item_export_motion(item_id: str, request: Request):
    item = db.get_item(item_id)
    is_creator = is_creator_view(request)
    if not item or (not is_creator and (item.get("analysis_status") or "") in db.PENDING_STATUSES):
        return JSONResponse({"ok": False, "error": "没找到这个编号", "error_code": "ITEM_NOT_FOUND"}, status_code=404)
    include_original = is_creator and creator_authed(request)
    export_item = item if is_creator else sanitize_for_client(item, _client_perms_of(request))
    try:
        data = build_motion_package(export_item, get_library_dir(), include_original=include_original)
    except FileNotFoundError:
        return JSONResponse({"ok": False, "error": "素材的媒体文件缺失，无法导出", "error_code": "FILE_NOT_FOUND"},
                            status_code=404)
    title = (item.get("title") or item_id or "motion_item").strip() or "motion_item"
    safe_ascii = "".join(c for c in title if c.isascii() and (c.isalnum() or c in ("-", "_"))) or "motion_item"
    filename_star = urllib.parse.quote(f"{title}.motion")
    headers = {
        "Content-Disposition": f"attachment; filename=\"{safe_ascii}.motion\"; filename*=UTF-8''{filename_star}",
    }
    return StreamingResponse(io.BytesIO(data), media_type="application/zip", headers=headers)


@router.get("/api/tasks")
def tasks_list(request: Request):
    relay = req_relay(request)
    rows = [with_urls(it, relay) for it in list_pending(200)]
    counts: dict = {}
    for it in rows:
        counts[it.get("analysis_status") or ""] = counts.get(it.get("analysis_status") or "", 0) + 1
    from ..mcp_tools import DROP_TASK_TRIGGER, TRIGGER_PHRASES, WORKFLOW_TEXT
    return {"ok": True, "items": rows, "counts": counts, "trigger": DROP_TASK_TRIGGER, "triggers": TRIGGER_PHRASES,
            "workflow": WORKFLOW_TEXT}


@router.post("/api/tasks/{item_id}/reset")
def tasks_reset(item_id: str):
    res = reset_task(item_id)
    return res if res.get("ok") else JSONResponse(res, status_code=404)


def _drop_from_payload(url: str, meta: dict, tmp_path: Path | None = None, filename: str = "") -> dict:
    if url:
        return create_drop_task(url=url, meta=meta)
    return create_drop_task(src_path=tmp_path, filename=filename, meta=meta, is_temp=True)


@router.post("/api/items")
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
    relay = req_relay(request)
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
    from ..mcp_tools import DROP_TASK_TRIGGER
    return {"ok": True, **with_urls(item, relay), "pending_count": len(list_pending(500)),
            "hint": f"已加入待处理队列。对接入 MCP 的智能体说「{DROP_TASK_TRIGGER}」或「灵感圣坛丢了灵感帮我处理」即可开始拆解。"}


@router.post("/api/ai-search")
async def ai_search(request: Request):
    body = await request.json() or {}
    query = str(body.get("query") or "").strip()[:500]
    if not query:
        return JSONResponse({"ok": False, "error": "请先输入需求"}, status_code=400)
    denied = client_search_denied(request, "allow_ai_search")
    if denied:
        return denied
    is_creator = is_creator_view(request)
    stage = "fast" if str(body.get("stage") or "").lower() == "fast" else "full"
    # 快速阶段不调用大模型，单独放宽限流；完整阶段（会调用大模型）按原规则限流
    if not is_creator and not rate_ok("ai-search-fast" if stage == "fast" else "ai-search", client_ip(request),
                                       300 if stage == "fast" else 60):
        return JSONResponse({"ok": False, "error": "搜索太频繁了，请稍后再试"}, status_code=429)
    relay = req_relay(request)
    from ..search import recommend
    import time as _t
    t0 = _t.monotonic()
    r = await run_in_threadpool(recommend, query, "done", 15, stage)
    elapsed = int((_t.monotonic() - t0) * 1000)
    recs = [with_urls(it, relay) for it in r["recommendations"]]
    if not is_creator:
        from ..ingest import has_visual as _has_visual
        perms = _client_perms_of(request)
        recs = [{**sanitize_for_client(it, perms), "reason": it.get("reason", "")} for it in recs if _has_visual(it)]
        return {"ok": True, "query": query, "mode": r["mode"], "stage": stage, "elapsed_ms": elapsed,
                "recommendations": recs, "_client_perms": perms}
    return {"ok": True, "query": query, "parsed": r["parsed"], "mode": r["mode"], "stage": stage, "elapsed_ms": elapsed,
            "public_url": relay["public_url"], "recommendations": recs, "suggestion": r["suggestion"]}


@router.get("/api/qr")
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
