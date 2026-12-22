"""持久化工作台设置（外网中转域名 + 自定义/远程数据保存目录）。"""
from __future__ import annotations

import json
import os
import sys
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()


def _project_root() -> Path:
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if exe_dir.name.lower() == "dist" and (exe_dir.parent / "app").is_dir():
            return exe_dir.parent
        return exe_dir
    return Path(__file__).resolve().parent.parent


def get_settings_path() -> Path:
    explicit = os.environ.get("LINGGAN_CONFIG_FILE", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    env_data = os.environ.get("LINGGAN_DATA_DIR", "").strip()
    if env_data and Path("/.dockerenv").exists():
        return Path(env_data).expanduser() / "linggan.config.json"
    return _project_root() / "linggan.config.json"


DEFAULT_SETTINGS: dict[str, Any] = {
    "public_url": "",
    "creator_auth": {
        "password_hash": "",
        "token_secret": "",
        "token_version": 1,
    },
    "mcp_auth": {
        "require_auth": True,
        "token": "",
        "clients": [],   # 多平台专用密钥：[{name, token, created_at}]
    },
    "vector": {
        "text_url": "",                  # 文本向量服务（OpenAI 兼容），如 http://192.168.68.200:18767/v1/embeddings
        "text_model": "bge-small-zh-v1.5",
        "clip_url": "",                  # 图文向量服务（Chinese-CLIP），如 http://192.168.68.200:18768
        "timeout": 10,
        "image_enabled": True,
    },
    "monitor": {"enabled": True, "interval_minutes": 15, "disk_warn_mb": 1024, "tikhub_budget_rmb": 20.0, "usd_cny_rate": 7.0, "tikhub_warn_pct": 80},
    "trends": {
        "auto_daily": True,
        "interval_hours": 24,
        "refresh_hour": 8,
        "default_platform": "douyin",
        "platforms": ["douyin", "xiaohongshu"],
    },
    "asr": {
        "platform": "",
        "provider": "auto",              # auto | openai_compat | faster_whisper | none
        "url": "",                       # OpenAI 兼容转写接口，如 http://192.168.68.200:9000/v1/audio/transcriptions
        "model": "",                     # openai_compat 的模型名；faster_whisper 的模型大小（small / medium）
        "api_key": "",
        "language": "",
        "timeout": 120,
        "proxy_mode": "system",
        "proxy_url": "",
    },
    "relay": {
        "active_mode": "auto",  # auto | cloudflare | ddns | none
        "cloudflare_url": "",
        "ddns_url": "",
    },
    "ai": {
        "provider": "",      # deepseek | qwen | doubao | zhipu | moonshot | hunyuan | minimax | siliconflow | openai | gemini | claude | grok | openrouter | ollama | custom
        "api_key": "",
        "base_url": "",
        "model": "",
        "proxy_mode": "system",  # none | system | custom
        "proxy_url": "",
        "embedding_model": "",  # 可选：向量记忆用的 embedding 模型名；留空则用本地 n-gram 向量
    },
    "resolver": {
        "cobalt_api_url": "",
        "tikhub_api_key": "",
        "ytdlp_cookies_file": "",
        "download_proxy": "",
        "download_proxy_scope": "foreign_only",  # foreign_only | all | none
    },
    "storage": {
        "mode": "local",  # local | smb | nfs | webdav
        "data_dir": "",
        "smb_share": "",
        "smb_username": "",
        "smb_password": "",
        "nfs_mount_path": "",
        "webdav_url": "",
        "webdav_username": "",
        "webdav_password": "",
        "webdav_auto_sync": False,
    },
}


def _deep_merge(base: dict, patch: dict) -> dict:
    out = deepcopy(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_settings() -> dict[str, Any]:
    path = get_settings_path()
    with _LOCK:
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return _deep_merge(DEFAULT_SETTINGS, raw)
            except Exception:
                pass
    return deepcopy(DEFAULT_SETTINGS)


def save_settings(patch: dict[str, Any]) -> dict[str, Any]:
    path = get_settings_path()
    with _LOCK:
        current = deepcopy(DEFAULT_SETTINGS)
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    current = _deep_merge(DEFAULT_SETTINGS, raw)
            except Exception:
                pass
        merged = _deep_merge(current, patch)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except Exception:
            pass
        os.replace(tmp, path)
        return merged


def redact_settings(s: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(s)
    st = out.get("storage") or {}
    for secret_key in ("smb_password", "webdav_password"):
        val = str(st.get(secret_key) or "")
        st[f"{secret_key}_set"] = bool(val)
        st[secret_key] = "******" if val else ""
    ai_cfg = out.get("ai") or {}
    ak = str(ai_cfg.get("api_key") or "")
    ai_cfg["api_key_set"] = bool(ak)
    ai_cfg["api_key"] = "******" if ak else ""
    res_cfg = out.get("resolver") or {}
    tk = str(res_cfg.get("tikhub_api_key") or "")
    res_cfg["tikhub_api_key_set"] = bool(tk)
    res_cfg["tikhub_api_key"] = "******" if tk else ""
    asr_cfg = out.get("asr") or {}
    asr_k = str(asr_cfg.get("api_key") or "")
    asr_cfg["api_key_set"] = bool(asr_k)
    asr_cfg["api_key"] = "******" if asr_k else ""
    ca = out.get("creator_auth") or {}
    out["creator_auth"] = {"password_set": bool(ca.get("password_hash"))}
    ma = out.get("mcp_auth") or {}
    mt = str(ma.get("token") or "")
    out["mcp_auth"] = {
        "require_auth": bool(ma.get("require_auth", True)),
        "token_set": bool(mt),
        "token": "******" if mt else "",
        "clients": [{"name": c.get("name"), "created_at": c.get("created_at"), "token": "******"}
                    for c in (ma.get("clients") or []) if isinstance(c, dict)],
    }
    return out
