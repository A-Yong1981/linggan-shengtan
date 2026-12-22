import os as _tz_os, time as _tz_time
_tz_os.environ["TZ"] = "Asia/Shanghai"
if hasattr(_tz_time, "tzset"):
    _tz_time.tzset()
"""FastAPI 入口。启动：uvicorn app.main:app --host 127.0.0.1 --port 8080

v3.4 之前这个文件有 1352 行，把所有接口都塞在一起。现在按领域拆到了 app/routers/ 下
（items / mcp / settings_api / relay_api / auth_api / admin / files_api），这里只保留：
FastAPI 实例化、中间件注册、include_router、/files 兜底静态挂载、进程启动逻辑。
所有原有路由路径、方法、鉴权逻辑未变，只是搬了文件位置——见 app/routers/__init__.py 的说明
和 ARCHITECTURE.md。
"""
if __package__ in (None, ""):
    import sys as _sys
    from pathlib import Path as _Path
    _sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))
    __package__ = "app"

from contextlib import asynccontextmanager
import json
import os
import time

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import db, mcp_audit
from .config import BUNDLE_DIR, VERSION, ensure_dirs
from .deps import is_creator_only_request, is_creator_view, otp_active, token_of
from . import auth
from .logging_conf import configure_logging
from .routers import admin, auth_api, files_api, items, mcp as mcp_router, relay_api, settings_api

configure_logging()


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    ensure_dirs()
    db.init_db()
    from .ingest import start_background_purger
    start_background_purger()
    from .trends import start_daily_trends_scheduler
    start_daily_trends_scheduler()
    from .monitor import start_background_monitor
    start_background_monitor()
    import threading as _th
    from .vector_memory import ensure_backend_consistency
    _th.Thread(target=ensure_backend_consistency, daemon=True, name="linggan-vec-check").start()
    yield


app = FastAPI(title="灵感圣坛", version=VERSION, lifespan=_lifespan)

# 微信客户审核与分级权限路由（必须在 app.mount("/") 静态网页之前注册，否则会被静态挂载截走）
from .clients import router as _clients_router  # noqa: E402
app.include_router(_clients_router)


@app.middleware("http")
async def _no_cache_web(request, call_next):
    """网页本身（html / js / css）每次都向服务器确认版本，改了界面刷新即生效（浏览器、Cloudflare 不再用旧缓存）。"""
    resp = await call_next(request)
    p = request.url.path
    if p == "/" or p.endswith((".html", ".js", ".css")):
        resp.headers["Cache-Control"] = "no-cache, must-revalidate"
    return resp


@app.middleware("http")
async def _otp_guard(request: Request, call_next):
    if request.method.upper() == "OPTIONS":
        return await call_next(request)
    p = request.url.path
    if p == "/mcp" and (auth.mcp_require_auth() or otp_active()):
        tok = token_of(request)
        if not auth.check_token(tok):
            from .deps import client_ip
            ip = client_ip(request)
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
    if is_creator_only_request(request) and not is_creator_view(request):
        need_otp = otp_active()
        return JSONResponse({"ok": False, "creator_locked": True, "otp_required": need_otp,
                             "error": "请先完成 OTP 验证" if need_otp else "请先验证创作者工作台密码"}, status_code=401)
    return await call_next(request)


# 安全加固：收窄 CORS。默认仅放行本机与局域网私网段（同源访问无需 CORS）；
# 如需允许特定外网跨域调用，可通过环境变量 LINGGAN_CORS_ORIGINS="https://a.com,https://b.com" 指定。
# 注意：Starlette 中间件按 LIFO 顺序执行，CORSMiddleware 必须注册在 _otp_guard 之后，
# 才能最先处理 OPTIONS 预检并为 401 响应正确附加 CORS 头。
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
    allow_headers=["Authorization", "Content-Type", "X-Api-Key", "X-Creator-Token", "X-Client-Token", "X-View-Mode", "X-Agent-Name"],
)

WEB_DIR = BUNDLE_DIR / "web"


# ---------- 领域路由（拆分自原 main.py，路径/方法/鉴权逻辑不变） ----------
app.include_router(auth_api.router)
app.include_router(relay_api.router)
app.include_router(settings_api.router)
app.include_router(mcp_router.router)
app.include_router(items.router)
app.include_router(admin.router)

app.include_router(files_api.router)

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
    from pathlib import Path
    from .desktop import get_autostart_status, minimize_console_to_taskbar, set_autostart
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
