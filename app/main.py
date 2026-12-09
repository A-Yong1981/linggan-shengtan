"""FastAPI 入口。启动：uvicorn app.main:app --host 127.0.0.1 --port 8080"""
import json
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import auth, db
from .ai import parse_query, summarize_recommendations
from .config import DATA_DIR, LIBRARY_DIR, PROJECT_ROOT, ensure_dirs, load_taxonomy
from .ingest import ingest_file, ingest_url
from .mcp_tools import call_tool

app = FastAPI(title="灵感圣坛", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

WEB_DIR = PROJECT_ROOT / "web"

@app.on_event("startup")
def _startup():
    ensure_dirs()
    db.init_db()

WEB_DIR = PROJECT_ROOT / "web"


def _token_of(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    if h.lower().startswith("bearer "):
        return h[7:].strip()
    return request.cookies.get("linggan_session")


def _authed(request: Request) -> bool:
    # OTP 模式未启用，或未绑定，都不挡（绑定流程本身要能走通）；已绑定才校验会话
    if auth.auth_mode() != "otp":
        return True
    if not auth.is_bound():
        return True
    return auth.check_token(_token_of(request))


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
    return await call_next(request)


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
def health():
    return {"ok": True, "service": "linggan-shengtan", "data_dir": str(DATA_DIR),
            "count": db.count_items()}

@app.get("/api/taxonomy")
def taxonomy():
    return load_taxonomy()

@app.get("/api/items")
def list_items(q: str = "", media_type: str = "", l1: str = "", l2: str = "", l3: str = "",
                keywords: str = "", creation_mode: str = "", limit: int = 100):
    # keywords 参数拼进 q 一起全文搜
    qq = " ".join(x for x in [q, keywords] if x)
    return {"count": 0, "items": []} if False else {
        "items": db.list_items({"q": qq, "media_type": media_type, "l1": l1, "l2": l2, "l3": l3,
                                "creation_mode": creation_mode}, limit=limit)}

@app.get("/api/items/{item_id}")
def get_one(item_id: str):
    item = db.get_item(item_id)
    if not item:
        return JSONResponse({"ok": False, "error": "没找到这个编号"}, status_code=404)
    return item


@app.post("/api/items/{item_id}/plan")
async def set_plan(item_id: str, request: Request):
    """给已入库的素材补 / 改创作方案：AI 复刻（选视频模型）或视频剪辑创作（选剪辑工具+工作流）。"""
    item = db.get_item(item_id)
    if not item:
        return JSONResponse({"ok": False, "error": "没找到这个编号"}, status_code=404)
    body = await request.json()
    for k in ("creation_mode", "ai_model", "edit_tool", "edit_workflow"):
        if k in (body or {}):
            item[k] = str(body[k] or "").strip()
    if item.get("creation_mode") not in ("ai_recreate", "video_edit", ""):
        return JSONResponse({"ok": False, "error": "creation_mode 只能是 ai_recreate（AI复刻）或 video_edit（视频剪辑创作）"}, status_code=400)
    # meta.json 跟文件夹走，一起改，数据库丢了能重建
    from .config import DATA_DIR
    meta_path = DATA_DIR / (item.get("rel_path") or "") / "meta.json"
    if meta_path.exists():
        with open(meta_path, encoding="utf-8") as f:
            old = json.load(f)
        old.update({k: item[k] for k in ("creation_mode", "ai_model", "edit_tool", "edit_workflow")})
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(old, f, ensure_ascii=False, indent=2)
    return {"ok": True, **db.upsert_item(item)}

@app.post("/api/items")
async def create_item(request: Request, file: UploadFile | None = File(default=None),
                      url: str = Form(default=""), title: str = Form(default=""),
                      prompt: str = Form(default=""), l1: str = Form(default=""),
                      l2: str = Form(default=""), l3: str = Form(default=""),
                      keywords: str = Form(default=""), tags: str = Form(default=""),
                      editing_technique: str = Form(default=""), voice_tone: str = Form(default=""),
                      subtitle_style: str = Form(default=""), sticker_style: str = Form(default=""),
                      source_url: str = Form(default=""), author: str = Form(default=""),
                      platform: str = Form(default=""), creation_mode: str = Form(default=""),
                      ai_model: str = Form(default=""), edit_tool: str = Form(default=""),
                      edit_workflow: str = Form(default="")):
    # 也支持纯 JSON：{url, prompt, title, ...} 或 {filename, content_base64}
    ctype = request.headers.get("content-type", "")
    meta: dict = {}
    if "application/json" in ctype:
        body = await request.json()
        meta = {k: body.get(k, "") for k in
                ("title", "prompt", "l1", "l2", "l3", "keywords", "tags", "editing_technique",
                 "voice_tone", "subtitle_style", "sticker_style", "source_url", "author", "platform",
                 "creation_mode", "ai_model", "edit_tool", "edit_workflow")}
        if body.get("url"):
            item = ingest_url(body["url"], meta=meta)
            return {"ok": True, **item}
        if body.get("content_base64"):
            import base64
            suffix = Path(body.get("filename", "upload.bin")).suffix or ".bin"
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                tmp.write(base64.b64decode(body["content_base64"]))
                tmp_path = Path(tmp.name)
            try:
                item = ingest_file(tmp_path, filename=body.get("filename", "upload"), meta=meta)
            finally:
                tmp_path.unlink(missing_ok=True)
            return {"ok": True, **item}
        return JSONResponse({"ok": False, "error": "JSON 请给 url 或 content_base64"}, status_code=400)
    meta = {"title": title, "prompt": prompt, "l1": l1, "l2": l2, "l3": l3,
            "keywords": keywords, "tags": tags, "editing_technique": editing_technique,
            "voice_tone": voice_tone, "subtitle_style": subtitle_style, "sticker_style": sticker_style,
            "source_url": source_url or url, "author": author, "platform": platform,
            "creation_mode": creation_mode, "ai_model": ai_model, "edit_tool": edit_tool,
            "edit_workflow": edit_workflow}
    if url:
        return {"ok": True, **ingest_url(url, meta=meta)}
    if file is not None:
        suffix = Path(file.filename or "upload.bin").suffix or ".bin"
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(await file.read())
            tmp_path = Path(tmp.name)
        try:
            item = ingest_file(tmp_path, filename=file.filename or "upload", meta=meta)
        finally:
            tmp_path.unlink(missing_ok=True)
        return {"ok": True, **item}
    return JSONResponse({"ok": False, "error": "请给 url 或上传文件二选一"}, status_code=400)

@app.post("/api/ai-search")
async def ai_search(request: Request):
    body = await request.json()
    query = (body or {}).get("query", "")
    if not query:
        return JSONResponse({"ok": False, "error": "请先输入需求"}, status_code=400)
    taxonomy = load_taxonomy()
    parsed = parse_query(query, taxonomy)
    filters: dict = {}
    for k in ("l1", "l2", "l3", "media_type"):
        if parsed.get(k):
            filters[k] = parsed[k]
    q = " ".join(parsed.get("keywords") or []) or query
    items = db.list_items({**filters, "q": q}, limit=5)
    if not items and filters:
        items = db.list_items({"q": q}, limit=5)
    if not items:
        items = db.list_items({}, limit=5)
    recs = []
    for it in items:
        reasons = []
        if parsed.get("l2") and it.get("l2") == parsed["l2"]:
            reasons.append(f"行业场景是{it.get('l2')}")
        if parsed.get("l3") and it.get("l3") == parsed["l3"]:
            reasons.append(f"艺术风格是{it.get('l3')}")
        if it.get("editing_technique"):
            reasons.append(f"剪辑手法是{it.get('editing_technique')}")
        recs.append({**it, "reason": "；".join(reasons) or "提示词/关键词贴合"})
    return {"ok": True, "query": query, "parsed": parsed,
            "recommendations": recs, "suggestion": summarize_recommendations(items)}

@app.post("/api/admin/rebuild")
def rebuild():
    return {"ok": True, **db.rebuild_index()}

@app.post("/mcp")
async def mcp_http(request: Request):
    """Streamable HTTP：POST 一个 JSON-RPC 请求，返回一个 JSON-RPC 响应。"""
    body = await request.json()
    if isinstance(body, list):
        return [r for r in (handle_one(b) for b in body) if r is not None]
    return handle_one(body) or {}

def handle_one(req: dict) -> dict | None:
    # 复用 stdio 的处理逻辑（initialize / tools/list / tools/call / ping）
    from .mcp_server import handle
    return handle(req)

# 静态文件：/files/... 对应 data/library 下的预览图/3帧/原图；/ 对应 WebUI
ensure_dirs()
if LIBRARY_DIR.exists():
    app.mount("/files", StaticFiles(directory=str(LIBRARY_DIR)), name="files")
if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")

def run():
    import argparse, uvicorn
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--data-dir", default=None, help="数据目录，优先于环境变量")
    args = ap.parse_args()
    if args.data_dir:
        import os
        os.environ["LINGGAN_DATA_DIR"] = args.data_dir
    uvicorn.run("app.main:app", host=args.host, port=args.port)

if __name__ == "__main__":
    run()
