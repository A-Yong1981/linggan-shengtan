"""原 app/main.py 里的 /mcp JSON-RPC 端点 + MCP 状态/多端密钥管理接口，原样搬运，逻辑不变。"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from .. import auth, mcp_audit
from ..deps import req_relay, token_of
from ..mcp_tools import TOOLS

router = APIRouter()


@router.get("/api/mcp-status")
def mcp_status_get(limit: int = 50, offset: int = 0, status: str = "", q: str = "", agent: str = ""):
    st = mcp_audit.get_mcp_status(limit=limit, offset=offset, status=status, q=q, agent=agent)
    st["require_auth"] = auth.mcp_require_auth()
    return st


def _mcp_client_ctx(request: Request) -> dict:
    from ..mcp_clients import addresses, platforms
    from ..relay import get_local_port
    relay = req_relay(request)
    return {"relay": relay, "addresses": addresses(relay, get_local_port()), "platforms": platforms()}


@router.get("/api/mcp-clients")
def mcp_clients_list(request: Request):
    ctx = _mcp_client_ctx(request)
    return {"ok": True, "platforms": ctx["platforms"], "addresses": ctx["addresses"],
            "require_auth": auth.mcp_require_auth(),
            "tokens": [{"name": c["name"], "created_at": c.get("created_at", ""), "token": c["token"]} for c in auth.mcp_clients()]}


@router.post("/api/mcp-clients/config")
async def mcp_clients_config(request: Request):
    from ..mcp_clients import build_config, project_root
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
    cfg = build_config(str(body.get("platform") or "generic"), f"{addr['base']}/mcp", token=token,
                       require_auth=auth.mcp_require_auth(), project_root=project_root())
    return {"ok": True, **cfg, "address": addr, "token_name": tname or "主密钥"}


@router.post("/api/mcp-clients/universal")
async def mcp_clients_universal(request: Request):
    """设置页 MCP JSON 配置框：标准 mcpServers JSON + 给智能体看的自助配置 JSON（含各客户端格式）。"""
    from ..mcp_clients import build_universal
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


@router.post("/api/mcp-clients/token")
async def mcp_clients_token(request: Request):
    body = await request.json() or {}
    res = auth.add_mcp_client(str(body.get("name") or ""))
    return res if res.get("ok") else JSONResponse(res, status_code=400)


@router.delete("/api/mcp-clients/token/{name}")
def mcp_clients_token_delete(name: str):
    return auth.remove_mcp_client(name)


@router.delete("/api/mcp-status")
def mcp_status_clear():
    return mcp_audit.clear_mcp_logs()


@router.post("/api/mcp-auth")
async def mcp_auth_update(request: Request):
    body = await request.json() or {}
    req_auth = body.get("require_auth") if "require_auth" in body else None
    regen = bool(body.get("regenerate"))
    res = auth.set_mcp_auth(require_auth=req_auth, regenerate=regen)
    return {"ok": True, **res}


@router.get(
    "/mcp",
    summary="MCP 服务自描述（discovery）",
    description="返回本服务的 MCP 接入信息：传输方式、mcp_url、可用工具列表（见 app/mcp_tools.py 的 TOOLS）等，供智能体自助接入。",
)
def mcp_discovery(request: Request):
    from ..deps import client_ip
    if "text/event-stream" in (request.headers.get("accept") or "").lower():
        return JSONResponse({"error": "本 MCP 服务不提供 SSE 推送，请使用 POST"}, status_code=405, headers={"Allow": "POST"})
    relay = req_relay(request)
    ip = client_ip(request)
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


@router.post(
    "/mcp",
    summary="MCP JSON-RPC 入口（streamable-http）",
    description=(
        "标准 MCP JSON-RPC 2.0 入口，支持单个请求或批量（JSON 数组）。需要鉴权时在请求头带 "
        "`Authorization: Bearer <MCP_TOKEN>`。具体工具见 GET /mcp 返回的 tools 列表，"
        "工具参数定义见 app/mcp_tools.py 的 TOOLS。"
    ),
)
async def mcp_http(request: Request):
    from ..deps import client_ip
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "请求体不是合法 JSON"}}, status_code=400)
    headers = {str(k).lower(): v for k, v in request.headers.items()}
    label = auth.token_label(token_of(request))
    if label and not headers.get("x-agent-name"):
        headers["x-agent-name"] = label
    scheme = request.url.scheme
    ip = client_ip(request)
    if isinstance(body, list):
        if not body:
            return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: empty batch"}}, status_code=400)
        res = [await run_in_threadpool(handle_one, b, headers, scheme, ip) for b in body]
        res = [r for r in res if r is not None]
        return res if res else Response(status_code=202)
    out = await run_in_threadpool(handle_one, body, headers, scheme, ip)
    return out if out is not None else Response(status_code=202)


def handle_one(req: dict, request_headers: dict | None = None, request_scheme: str = "http", client_ip: str = "") -> dict | None:
    from ..mcp_server import handle
    return handle(req, request_headers=request_headers, request_scheme=request_scheme, client_ip=client_ip, transport="streamable-http")
