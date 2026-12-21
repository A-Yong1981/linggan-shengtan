"""MCP 多端密钥鉴权：主 MCP 令牌（mcp_token）、强制鉴权开关、以及每平台一把的专用密钥
（agent_token 是非本机智能体的静态访问令牌，来自环境变量，和 mcp_token 是两套互补的凭证）。

从 app/auth.py 拆分出来（README 中"职责拆分"的第三块），不依赖本包内其它鉴权模块，
被 session_auth.py 的 check_token() 引用。
"""
import os
import secrets
import time

from .settings import load_settings, save_settings


def agent_token() -> str:
    """非本机智能体可选静态访问令牌（LINGGAN_AGENT_TOKEN），用于 Docker OTP 模式下远程免扫码调用。"""
    return os.environ.get("LINGGAN_AGENT_TOKEN", "").strip()


def mcp_token() -> str:
    """MCP 远程访问令牌：优先 LINGGAN_AGENT_TOKEN，其次配置中的 mcp_auth.token（首次自动生成）。"""
    env_tok = agent_token()
    if env_tok:
        return env_tok
    cfg = load_settings().get("mcp_auth") or {}
    tok = str(cfg.get("token") or "").strip()
    if not tok:
        tok = "lg_mcp_" + secrets.token_urlsafe(20)
        save_settings({"mcp_auth": {"token": tok}})
    return tok


def regenerate_mcp_token() -> str:
    tok = "lg_mcp_" + secrets.token_urlsafe(20)
    save_settings({"mcp_auth": {"token": tok}})
    return tok


def mcp_require_auth() -> bool:
    raw = os.environ.get("LINGGAN_MCP_REQUIRE_AUTH", "").strip().lower()
    if raw in ("0", "false", "no"):
        return False
    if raw in ("1", "true", "yes"):
        return True
    cfg = load_settings().get("mcp_auth") or {}
    return bool(cfg.get("require_auth", True))


def set_mcp_auth(require_auth: bool | None = None, regenerate: bool = False) -> dict:
    patch: dict = {}
    if require_auth is not None:
        patch["require_auth"] = bool(require_auth)
    if regenerate:
        patch["token"] = "lg_mcp_" + secrets.token_urlsafe(20)
    if patch:
        save_settings({"mcp_auth": patch})
    return {"require_auth": mcp_require_auth(), "token": mcp_token()}


# ---------- 多平台智能体：每个平台一把专用 MCP 密钥（日志里按平台名显示，可单独吊销） ----------

def mcp_clients() -> list[dict]:
    cfg = load_settings().get("mcp_auth") or {}
    rows = cfg.get("clients") or []
    return [r for r in rows if isinstance(r, dict) and r.get("name") and r.get("token")]


def token_label(token: str | None) -> str:
    """专用密钥 → 平台名；主密钥 / 未知返回空。"""
    import hmac
    if not token:
        return ""
    for c in mcp_clients():
        if hmac.compare_digest(str(c["token"]), str(token)):
            return str(c["name"])
    return ""


def add_mcp_client(name: str) -> dict:
    name = str(name or "").strip()[:40]
    if not name:
        return {"ok": False, "error": "请填写平台名称"}
    rows = [c for c in mcp_clients() if c["name"] != name]
    tok = "lg_mcp_" + secrets.token_urlsafe(20)
    rows.append({"name": name, "token": tok, "created_at": time.strftime("%Y-%m-%d %H:%M:%S")})
    save_settings({"mcp_auth": {"clients": rows}})
    return {"ok": True, "name": name, "token": tok}


def remove_mcp_client(name: str) -> dict:
    rows = [c for c in mcp_clients() if c["name"] != str(name or "").strip()]
    save_settings({"mcp_auth": {"clients": rows}})
    return {"ok": True}
