"""main.py 拆分出的公共请求态判定辅助函数：谁是创作者 / OTP 是否生效 / 鉴权 token 怎么取 /
给客户端脱敏 / 拼 relay 地址等。被 app/routers/*.py 里的各个路由模块共用，避免相互 import
对方路由模块造成循环依赖 —— 所有路由模块只从这里和具体业务模块（db/ingest/relay/...）拿东西。

从 app/main.py 原样搬运，逻辑不变。
"""
import hmac
import ipaddress

from fastapi import Request
from fastapi.responses import JSONResponse

from . import auth
from .clients import client_view as _client_view, perms_for_request as _client_perms_of
from .relay import build_integration_payload, enrich_item_urls


def token_of(request: Request) -> str | None:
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


def _is_trusted_proxy(peer_host: str) -> bool:
    if not peer_host or peer_host in ("127.0.0.1", "::1", "localhost", "testclient"):
        return True
    try:
        ip = ipaddress.ip_address(peer_host)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


def client_ip(request: Request) -> str:
    peer = (request.client.host if request.client else "") or ""
    if _is_trusted_proxy(peer):
        forwarded = (
            request.headers.get("cf-connecting-ip")
            or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        )
        if forwarded:
            return forwarded
    return peer


def agent_token_valid(request: Request) -> bool:
    tok = token_of(request)
    if not tok:
        return False
    for cand in (auth.agent_token(), auth.mcp_token()):
        if cand and hmac.compare_digest(tok, cand):
            return True
    return False


def creator_token_of(request: Request) -> str | None:
    h = request.headers.get("x-creator-token", "").strip()
    if h:
        return h
    return request.cookies.get("linggan_creator")


def is_local_request(request: Request) -> bool:
    """本机直连（无反代/隧道转发头）的请求。"""
    if request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip"):
        return False
    host = (request.client.host if request.client else "") or ""
    return host in ("127.0.0.1", "::1", "localhost", "testclient") or host.startswith("127.")


def otp_active() -> bool:
    """Docker OTP 模式且已绑定：OTP 就是进入创作者工作台的唯一验证（客户展厅不需要）。"""
    return auth.auth_mode() == "otp" and auth.is_bound()


def otp_ok(request: Request) -> bool:
    return (not otp_active()) or auth.check_token(token_of(request))


def creator_authed(request: Request) -> bool:
    if agent_token_valid(request):
        return True
    if otp_active():
        return auth.check_session_token(token_of(request))
    if not auth.is_creator_password_set():
        return is_local_request(request)
    return auth.check_creator_token(creator_token_of(request))


def can_first_bind_otp(request: Request) -> bool:
    return is_local_request(request) or agent_token_valid(request) or creator_authed(request)


def is_creator_view(request: Request) -> bool:
    if (request.headers.get("x-view-mode") or "").lower() == "client":
        return False
    return creator_authed(request)


def is_creator_only_request(request: Request) -> bool:
    p = request.url.path
    m = request.method.upper()
    if p.startswith(("/api/relay", "/api/storage", "/api/ai-config", "/api/resolver-config",
                     "/api/autostart", "/api/admin/", "/api/temp-video", "/api/tasks", "/api/library",
                     "/api/memory", "/api/mcp-status", "/api/mcp-auth", "/api/mcp-clients", "/api/vector-config",
                     "/api/asr-config", "/api/clients", "/api/trends/refresh", "/api/trends/search", "/api/trends/config", "/api/monitor", "/api/config/")):
        return True
    if p.startswith("/api/proposals") and (m != "POST" or p != "/api/proposals"):
        return True
    if p.startswith("/api/items") and m in ("POST", "PUT", "PATCH", "DELETE"):
        return True
    return False


SEARCH_PERM_MSG = {
    "allow_ai_search": "✨ AI 搜索需要开通权限：请点页面顶部「微信认证」提交微信号，创作者审核并开通后即可使用（可先用上方关键词搜索）。",
    "allow_image_search": "📷 以图搜图需要开通权限：请点页面顶部「微信认证」提交微信号，创作者审核并开通后即可使用。",
}


def client_search_denied(request: Request, perm: str):
    """客户（非创作者）使用 AI 搜索 / 以图搜图前检查权限；没开通返回 403，不调用大模型和向量服务。"""
    if is_creator_view(request):
        return None
    perms = _client_perms_of(request)
    if perms.get(perm):
        return None
    return JSONResponse({"ok": False, "perm_required": perm, "error": SEARCH_PERM_MSG[perm], "_client_perms": perms},
                        status_code=403)


def sanitize_for_client(item: dict, perms: dict | None = None) -> dict:
    """客户视图裁切：统一交给 clients.client_view（访客最小权限；已审核客户按 perms 保留实拍方案 / AI 提示词；
    剪辑工作流与内部路径一律删除）。perms 不传按访客处理。"""
    return _client_view(item, perms)


def authed(request: Request) -> bool:
    if auth.auth_mode() != "otp":
        return True
    if not auth.is_bound():
        return True
    return auth.check_token(token_of(request))


def req_relay(request: Request, refresh: bool = False) -> dict:
    is_creator_or_authed = authed(request) and creator_authed(request)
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


def with_urls(item: dict, relay: dict) -> dict:
    return enrich_item_urls(item, base_url=relay["effective_base_url"], public_url=relay["public_url"])


# 兼容别名：main.py 里原来都是下划线前缀的模块内私有名字，路由模块里保持同名方便对照迁移。
_token_of = token_of
_client_ip = client_ip
_agent_token_valid = agent_token_valid
_creator_token_of = creator_token_of
_is_local_request = is_local_request
_otp_active = otp_active
_otp_ok = otp_ok
_creator_authed = creator_authed
_can_first_bind_otp = can_first_bind_otp
_is_creator_view = is_creator_view
_is_creator_only_request = is_creator_only_request
_SEARCH_PERM_MSG = SEARCH_PERM_MSG
_client_search_denied = client_search_denied
_sanitize_for_client = sanitize_for_client
_authed = authed
_req_relay = req_relay
_with_urls = with_urls
