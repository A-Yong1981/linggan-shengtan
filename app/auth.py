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

from .config import DATA_DIR

AUTH_FILE = DATA_DIR / "auth.json"
SESSION_DAYS = int(os.environ.get("LINGGAN_SESSION_DAYS", "7") or 7)


def auth_mode() -> str:
    """EXE 打包后（PyInstaller frozen）强制免 OTP；否则看环境变量，默认 none。"""
    if getattr(sys, "frozen", False):
        return "none"
    return os.environ.get("LINGGAN_AUTH_MODE", "none").strip().lower() or "none"


def _load() -> dict:
    try:
        with open(AUTH_FILE, encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(d: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = AUTH_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, AUTH_FILE)
    try:
        os.chmod(AUTH_FILE, 0o600)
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
