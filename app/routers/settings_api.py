"""原 app/main.py 里存储 / AI / 解析器 / 向量模型 / ASR / 自启动 / 分类法 / 配置备份还原
等设置类接口，原样搬运，逻辑不变（含各处函数内的局部 import，保持和拆分前一致）。"""
from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .. import backup, storage
from ..ai import fetch_ai_models, get_ai_status, test_ai_connection, update_ai_settings
from ..config import load_taxonomy
from ..desktop import get_autostart_status, set_autostart
from ..resolver import get_resolver_status, test_resolver_connection, update_resolver_settings

import json
import time

router = APIRouter()


@router.get("/api/storage")
def storage_status():
    return storage.get_storage_status()


@router.post("/api/storage")
async def storage_save(request: Request):
    body = await request.json()
    res = storage.update_storage_settings(body or {})
    if not res.get("ok"):
        return JSONResponse(res, status_code=400)
    return res


@router.post("/api/storage/test")
async def storage_test(request: Request):
    from ..config import get_data_dir
    body = await request.json() or {}
    mode = str(body.get("mode") or "local").strip().lower()
    if mode == "smb":
        from ..settings import load_settings
        pwd = str(body.get("smb_password") or "")
        if pwd == "******":
            pwd = str((load_settings().get("storage") or {}).get("smb_password") or "")
        return storage.test_smb_connection(
            str(body.get("data_dir") or body.get("smb_share") or ""),
            str(body.get("smb_username") or ""),
            pwd,
        )
    if mode == "nfs":
        return storage.test_nfs_or_local(str(body.get("nfs_mount_path") or body.get("data_dir") or ""), "NFS 挂载目录")
    if mode == "webdav":
        from ..settings import load_settings
        pwd = str(body.get("webdav_password") or "")
        if pwd == "******":
            pwd = str((load_settings().get("storage") or {}).get("webdav_password") or "")
        return storage.test_webdav_connection(
            str(body.get("webdav_url") or ""),
            str(body.get("webdav_username") or ""),
            pwd,
        )
    return storage.test_nfs_or_local(str(body.get("data_dir") or str(get_data_dir())), "本地数据目录")


@router.post("/api/storage/sync")
async def storage_sync():
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(storage.push_dir_to_webdav)


@router.post("/api/storage/pull")
async def storage_pull():
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(storage.pull_from_webdav)


@router.get("/api/ai-config")
def ai_config_get():
    return get_ai_status()


@router.post("/api/ai-config")
async def ai_config_save(request: Request):
    body = await request.json()
    return update_ai_settings(body or {})


@router.post("/api/ai-config/test")
async def ai_config_test(request: Request):
    body = await request.json()
    return test_ai_connection(body or {})


@router.post("/api/ai-config/models")
async def ai_config_models(request: Request):
    body = await request.json()
    return fetch_ai_models(body or {})


@router.get("/api/resolver-config")
def resolver_config_get():
    return get_resolver_status()


@router.post("/api/resolver-config")
async def resolver_config_save(request: Request):
    body = await request.json()
    return update_resolver_settings(body or {})


@router.post("/api/resolver-config/test")
async def resolver_config_test(request: Request):
    body = await request.json()
    return test_resolver_connection(body or {})


@router.get("/api/vector-config")
def vector_config_get():
    from ..vector_memory import status
    return {"ok": True, **status()}


@router.post("/api/vector-config")
async def vector_config_save(request: Request):
    from ..settings import save_settings
    from ..vector_memory import reindex_in_background, status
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


@router.post("/api/vector-config/test")
async def vector_config_test(request: Request):
    from ..vector_memory import test_services
    body = await request.json() or {}
    return await run_in_threadpool(test_services, body)


@router.get("/api/asr-config")
def asr_config_get():
    from ..transcribe import ASR_PLATFORMS, asr_cfg, engine, _has_faster_whisper
    c = asr_cfg()
    return {
        "ok": True,
        "platforms": ASR_PLATFORMS,
        "config": {**{k: v for k, v in c.items() if k != "api_key"}, "has_api_key": bool(c["api_key"])},
        "engine": engine() or "",
        "faster_whisper_installed": _has_faster_whisper(),
    }


@router.post("/api/asr-config")
async def asr_config_save(request: Request):
    from ..settings import save_settings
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


@router.post("/api/asr-config/models")
async def asr_config_models(request: Request):
    from ..transcribe import fetch_asr_models
    body = await request.json() or {}
    return await run_in_threadpool(fetch_asr_models, body)


@router.post("/api/asr-config/test")
async def asr_config_test(request: Request):
    from ..transcribe import test_asr
    try:
        body = await request.json()
    except Exception:
        body = {}
    return await run_in_threadpool(test_asr, body or {})


@router.get("/api/config/backup")
def config_backup_export():
    from fastapi.responses import Response
    payload = backup.export_config_backup()
    fname = f"linggan-config-backup-{time.strftime('%Y%m%d-%H%M%S')}.json"
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.post("/api/config/restore")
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


@router.get("/api/autostart")
def autostart_status():
    from ..relay import get_local_port
    return get_autostart_status(port=get_local_port())


@router.post("/api/autostart")
async def autostart_toggle(request: Request):
    from ..relay import get_local_port
    body = await request.json()
    enabled = bool((body or {}).get("enabled"))
    return set_autostart(enabled, port=get_local_port())


@router.get("/api/taxonomy")
def taxonomy():
    return load_taxonomy()
