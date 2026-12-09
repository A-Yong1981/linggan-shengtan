"""OTP 登录（只用于 Docker 部署）。标准库手写 TOTP，不引新重型依赖。
本地 EXE / 本地 Python 默认不用 OTP（LINGGAN_AUTH_MODE=none）。
密钥只存在数据目录 data/auth.json（600 权限），绝不进 git。
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import sys
import time
from pathlib import Path

from .config import get_data_dir
from .settings import load_settings, save_settings

SESSION_DAYS = int(os.environ.get("LINGGAN_SESSION_DAYS", "7") or 7)


def _auth_file() -> Path:
    return get_data_dir() / "auth.json"


def auth_mode() -> str:
    """EXE 打包后（PyInstaller frozen）强制免 OTP；否则看环境变量，默认 none。"""
    if getattr(sys, "frozen", False):
        return "none"
    return os.environ.get("LINGGAN_AUTH_MODE", "none").strip().lower() or "none"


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


def _load() -> dict:
    try:
        with open(_auth_file(), encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(d: dict) -> None:
    data_dir = get_data_dir()
    auth_file = _auth_file()
    data_dir.mkdir(parents=True, exist_ok=True)
    tmp = auth_file.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, auth_file)
    try:
        os.chmod(auth_file, 0o600)
    except Exception:
        pass


def is_bound() -> bool:
    return bool(_load().get("secret"))


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def otpauth_url(secret: str) -> str:
    return f"otpauth://totp/灵感圣坛:灵感圣坛?secret={secret}&issuer=灵感圣坛&digits=6&period=30"


def qr_data_uri(secret: str) -> str:
    """有 qrcode 库就返回二维码 data URI，没有就返回空串，前端改显示密钥手动输。"""
    try:
        import io

        import qrcode

        img = qrcode.make(otpauth_url(secret))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return ""


def totp(secret: str, for_time: int | None = None) -> str:
    """RFC 6238：6 位、30 秒一步。"""
    t = int((for_time if for_time is not None else time.time()) // 30)
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    msg = struct.pack(">Q", t)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{code % 1000000:06d}"


def verify(secret: str, code: str) -> bool:
    code = (code or "").strip()
    if not code.isdigit() or len(code) != 6:
        return False
    now = int(time.time())
    # 前后各容忍一步（共 3 个窗口），防手机时间差几秒
    return any(hmac.compare_digest(totp(secret, now + d * 30), code) for d in (-1, 0, 1))


def start_setup() -> dict:
    """初次绑定或换绑第一步：生成待绑定密钥，不立即生效。"""
    d = _load()
    pending = new_secret()
    d["pending_secret"] = pending
    _save(d)
    return {"secret": pending, "otpauth_url": otpauth_url(pending),
            "qr": qr_data_uri(pending)}


def confirm_setup(code: str) -> bool:
    """用新密钥算的码验证，通过后待绑定密钥才转正，旧密钥立即作废。"""
    d = _load()
    pending = d.get("pending_secret", "")
    if not pending or not verify(pending, code):
        return False
    d["secret"] = pending
    d.pop("pending_secret", None)
    d["sessions"] = {}  # 换绑后旧会话全部作废
    _save(d)
    return True


def login(code: str) -> str | None:
    """登录成功返回会话 token，失败返回 None。"""
    d = _load()
    if not d.get("secret") or not verify(d["secret"], code):
        return None
    token = secrets.token_urlsafe(32)
    sessions = d.get("sessions") or {}
    sessions[token] = int(time.time()) + SESSION_DAYS * 86400
    # 清掉过期会话
    now = int(time.time())
    sessions = {k: v for k, v in sessions.items() if v > now}
    d["sessions"] = sessions
    _save(d)
    return token


def check_token(token: str | None) -> bool:
    if not token:
        return False
    static_tok = agent_token()
    if static_tok and hmac.compare_digest(token, static_tok):
        return True
    m_tok = mcp_token()
    if m_tok and hmac.compare_digest(token, m_tok):
        return True
    if token_label(token):
        return True
    d = _load()
    exp = (d.get("sessions") or {}).get(token)
    return bool(exp and exp > int(time.time()))


def logout(token: str | None) -> None:
    if not token:
        return
    d = _load()
    sessions = d.get("sessions") or {}
    sessions.pop(token, None)
    d["sessions"] = sessions
    _save(d)


# ---------- 创作者工作台密码隔离（本地与 Docker 通用，PBKDF2-HMAC-SHA256） ----------

def _hash_password(password: str, salt: str | None = None) -> str:
    s = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), s.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256${s}${dk.hex()}"


def _verify_password_hash(password: str, stored: str) -> bool:
    try:
        alg, salt, digest = stored.split("$", 2)
        if alg != "pbkdf2_sha256":
            return False
        cand = _hash_password(password, salt=salt)
        return hmac.compare_digest(cand, stored)
    except Exception:
        return False


def _creator_secret() -> str:
    cfg = load_settings().get("creator_auth") or {}
    sec = str(cfg.get("token_secret") or "").strip()
    if not sec:
        sec = secrets.token_hex(32)
        save_settings({"creator_auth": {"token_secret": sec}})
    return sec


def is_creator_password_set() -> bool:
    if os.environ.get("LINGGAN_CREATOR_PASSWORD", "").strip():
        return True
    cfg = load_settings().get("creator_auth") or {}
    return bool(str(cfg.get("password_hash") or "").strip())


def set_creator_password(new_password: str) -> dict:
    pwd = (new_password or "").strip()
    if len(pwd) < 4:
        return {"ok": False, "error": "创作者密码至少需要 4 位"}
    cfg = load_settings().get("creator_auth") or {}
    ver = int(cfg.get("token_version") or 1) + 1
    sec = str(cfg.get("token_secret") or "").strip() or secrets.token_hex(32)
    save_settings({
        "creator_auth": {
            "password_hash": _hash_password(pwd),
            "token_secret": sec,
            "token_version": ver,
        }
    })
    return {"ok": True}


def verify_creator_password(password: str) -> bool:
    pwd = (password or "").strip()
    if not pwd:
        return False
    env_pwd = os.environ.get("LINGGAN_CREATOR_PASSWORD", "").strip()
    cfg = load_settings().get("creator_auth") or {}
    stored = str(cfg.get("password_hash") or "").strip()
    if stored:
        return _verify_password_hash(pwd, stored)
    if env_pwd:
        return hmac.compare_digest(pwd, env_pwd)
    return False


def create_creator_token() -> str:
    cfg = load_settings().get("creator_auth") or {}
    ver = int(cfg.get("token_version") or 1)
    exp = int(time.time()) + SESSION_DAYS * 86400
    payload = f"{ver}.{exp}"
    sig = hmac.new(_creator_secret().encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def check_creator_token(token: str | None) -> bool:
    if not token:
        return False
    try:
        ver_s, exp_s, sig = token.split(".", 2)
        ver = int(ver_s)
        exp = int(exp_s)
    except Exception:
        return False
    if exp <= int(time.time()):
        return False
    cfg = load_settings().get("creator_auth") or {}
    cur_ver = int(cfg.get("token_version") or 1)
    if ver != cur_ver:
        return False
    expected = hmac.new(_creator_secret().encode("utf-8"), f"{ver_s}.{exp_s}".encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)



# ---------- 多平台智能体：每个平台一把专用 MCP 密钥（日志里按平台名显示，可单独吊销） ----------

def mcp_clients() -> list[dict]:
    cfg = load_settings().get("mcp_auth") or {}
    rows = cfg.get("clients") or []
    return [r for r in rows if isinstance(r, dict) and r.get("name") and r.get("token")]


def token_label(token: str | None) -> str:
    """专用密钥 → 平台名；主密钥 / 未知返回空。"""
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
