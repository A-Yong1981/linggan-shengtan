"""创作者工作台密码隔离（本地与 Docker 通用，PBKDF2-HMAC-SHA256）。

从 app/auth.py 拆分出来（README 中"职责拆分"的第二块）。创作者 token 的有效期
复用 session_auth.SESSION_DAYS，因此依赖 session_auth；不被 session_auth 依赖，无环。
"""
import hashlib
import hmac
import os
import secrets
import time

from .settings import load_settings, save_settings
from .session_auth import SESSION_DAYS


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
