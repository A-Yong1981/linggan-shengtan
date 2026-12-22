"""AI 引擎：国内/美国主流大模型接入、代理、模型拉取、连接测试；
本地配置的 AI 只做两件事：解读客户/创作者的大白话需求（检索条件、意向单需求要点），以及对检索候选做语义重排。
素材本身（图片/视频）的拆解分析一律交给接入 MCP 的智能体，后端不调用大模型看图看视频。"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any

import requests

from .settings import load_settings, redact_settings, save_settings

logger = logging.getLogger(__name__)

AI_PROVIDERS: list[dict[str, Any]] = [
    # 中国国内主流
    {"id": "deepseek", "region": "cn", "label": "DeepSeek（深度求索）", "protocol": "openai",
     "default_base_url": "https://api.deepseek.com/v1", "default_model": "deepseek-chat",
     "preset_models": ["deepseek-chat", "deepseek-reasoner"], "needs_key": True, "needs_proxy_hint": False},
    {"id": "qwen", "region": "cn", "label": "通义千问 Qwen（阿里云百炼）", "protocol": "openai",
     "default_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "default_model": "qwen-plus",
     "preset_models": ["qwen-plus", "qwen-max", "qwen-vl-max", "qwen-vl-plus", "qwen-turbo"], "needs_key": True, "needs_proxy_hint": False},
    {"id": "doubao", "region": "cn", "label": "豆包 Doubao（火山方舟）", "protocol": "openai",
     "default_base_url": "https://ark.cn-beijing.volces.com/api/v3", "default_model": "doubao-1-5-pro-32k-250115",
     "preset_models": ["doubao-1-5-pro-32k-250115", "doubao-1-5-vision-pro-32k-250115"], "needs_key": True, "needs_proxy_hint": False},
    {"id": "zhipu", "region": "cn", "label": "智谱 GLM（BigModel）", "protocol": "openai",
     "default_base_url": "https://open.bigmodel.cn/api/paas/v4", "default_model": "glm-4-flash",
     "preset_models": ["glm-4-flash", "glm-4-plus", "glm-4v-flash", "glm-4v-plus"], "needs_key": True, "needs_proxy_hint": False},
    {"id": "moonshot", "region": "cn", "label": "Kimi（月之暗面 Moonshot）", "protocol": "openai",
     "default_base_url": "https://api.moonshot.cn/v1", "default_model": "moonshot-v1-8k",
     "preset_models": ["moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-8k-vision-preview"], "needs_key": True, "needs_proxy_hint": False},
    {"id": "hunyuan", "region": "cn", "label": "腾讯混元 Hunyuan", "protocol": "openai",
     "default_base_url": "https://api.hunyuan.cloud.tencent.com/v1", "default_model": "hunyuan-turbos-latest",
     "preset_models": ["hunyuan-turbos-latest", "hunyuan-vision", "hunyuan-lite"], "needs_key": True, "needs_proxy_hint": False},
    {"id": "minimax", "region": "cn", "label": "MiniMax", "protocol": "openai",
     "default_base_url": "https://api.minimax.chat/v1", "default_model": "MiniMax-Text-01",
     "preset_models": ["MiniMax-Text-01", "abab6.5s-chat"], "needs_key": True, "needs_proxy_hint": False},
    {"id": "siliconflow", "region": "cn", "label": "硅基流动 SiliconFlow", "protocol": "openai",
     "default_base_url": "https://api.siliconflow.cn/v1", "default_model": "Qwen/Qwen2.5-72B-Instruct",
     "preset_models": ["Qwen/Qwen2.5-72B-Instruct", "Qwen/Qwen2.5-VL-72B-Instruct", "deepseek-ai/DeepSeek-V3"], "needs_key": True, "needs_proxy_hint": False},
    {"id": "modelscope", "region": "cn", "label": "魔搭 ModelScope（API-Inference）", "protocol": "openai",
     "default_base_url": "https://api-inference.modelscope.cn/v1", "default_model": "Qwen/Qwen2.5-72B-Instruct",
     "preset_models": ["Qwen/Qwen2.5-72B-Instruct", "Qwen/Qwen2.5-VL-72B-Instruct", "Qwen/Qwen3-235B-A22B-Instruct-2507", "deepseek-ai/DeepSeek-R1"],
     "console_url": "https://modelscope.cn/my/overview", "needs_key": True, "needs_proxy_hint": False},
    # 美国主流
    {"id": "openai", "region": "us", "label": "OpenAI（GPT-4o / o3-mini）", "protocol": "openai",
     "default_base_url": "https://api.openai.com/v1", "default_model": "gpt-4o-mini",
     "preset_models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"], "needs_key": True, "needs_proxy_hint": True},
    {"id": "gemini", "region": "us", "label": "Google Gemini", "protocol": "gemini",
     "default_base_url": "https://generativelanguage.googleapis.com/v1beta", "default_model": "gemini-2.5-flash",
     "preset_models": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"], "needs_key": True, "needs_proxy_hint": True},
    {"id": "claude", "region": "us", "label": "Anthropic Claude", "protocol": "anthropic",
     "default_base_url": "https://api.anthropic.com/v1", "default_model": "claude-3-5-sonnet-latest",
     "preset_models": ["claude-3-5-sonnet-latest", "claude-3-7-sonnet-latest", "claude-3-5-haiku-latest"], "needs_key": True, "needs_proxy_hint": True},
    {"id": "grok", "region": "us", "label": "xAI Grok", "protocol": "openai",
     "default_base_url": "https://api.x.ai/v1", "default_model": "grok-3-mini",
     "preset_models": ["grok-3-mini", "grok-3", "grok-2-vision-1212"], "needs_key": True, "needs_proxy_hint": True},
    {"id": "openrouter", "region": "us", "label": "OpenRouter（聚合国际模型）", "protocol": "openai",
     "default_base_url": "https://openrouter.ai/api/v1", "default_model": "openai/gpt-4o-mini",
     "preset_models": ["openai/gpt-4o-mini", "anthropic/claude-3.5-sonnet", "google/gemini-2.5-flash"], "needs_key": True, "needs_proxy_hint": True},
    # 本地 / 自定义
    {"id": "ollama", "region": "local", "label": "本地 Ollama", "protocol": "ollama",
     "default_base_url": "http://127.0.0.1:11434", "default_model": "qwen2.5vl:3b",
     "preset_models": ["qwen2.5vl:3b", "qwen2.5:7b", "llama3.2-vision"], "needs_key": False, "needs_proxy_hint": False},
    {"id": "custom", "region": "custom", "label": "自定义 OpenAI 兼容接口（中转站 / vLLM）", "protocol": "openai",
     "default_base_url": "", "default_model": "gpt-4o-mini",
     "preset_models": [], "needs_key": True, "needs_proxy_hint": False},
]

_PROVIDER_MAP = {p["id"]: p for p in AI_PROVIDERS}


def _provider_meta(provider_id: str) -> dict[str, Any]:
    return _PROVIDER_MAP.get((provider_id or "").strip().lower()) or _PROVIDER_MAP["custom"]


def _resolve_active_ai_config(override: dict[str, Any] | None = None) -> dict[str, Any]:
    saved_all = load_settings()
    saved = dict(saved_all.get("ai") or {})
    if override:
        merged = dict(saved)
        for k in ("provider", "base_url", "model", "proxy_mode", "proxy_url"):
            if k in override and override[k] is not None:
                merged[k] = str(override[k]).strip()
        if "api_key" in override:
            ak = str(override["api_key"] or "").strip()
            if override.get("clear_api_key"):
                merged["api_key"] = ""
            elif ak and ak != "******":
                merged["api_key"] = ak
    else:
        merged = saved

    provider = str(merged.get("provider") or "").strip().lower()
    api_key = str(merged.get("api_key") or "").strip()
    base_url = str(merged.get("base_url") or "").strip().rstrip("/")
    model = str(merged.get("model") or "").strip()
    proxy_mode = str(merged.get("proxy_mode") or "").strip().lower()
    proxy_url = str(merged.get("proxy_url") or "").strip()

    # 未在设置里配置时，回退环境变量（保持向后兼容）
    if not provider and not api_key:
        if os.environ.get("GEMINI_API_KEY", "").strip():
            provider = "gemini"
            api_key = os.environ["GEMINI_API_KEY"].strip()
            model = model or os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
        elif os.environ.get("OPENAI_API_KEY", "").strip():
            provider = "openai"
            api_key = os.environ["OPENAI_API_KEY"].strip()
            base_url = base_url or os.environ.get("OPENAI_BASE_URL", "").strip().rstrip("/")
            model = model or os.environ.get("OPENAI_MODEL", "").strip()
        elif os.environ.get("DEEPSEEK_API_KEY", "").strip():
            provider = "deepseek"
            api_key = os.environ["DEEPSEEK_API_KEY"].strip()
        elif os.environ.get("DASHSCOPE_API_KEY", "").strip():
            provider = "qwen"
            api_key = os.environ["DASHSCOPE_API_KEY"].strip()
        elif os.environ.get("MODELSCOPE_API_KEY", "").strip():
            provider = "modelscope"
            api_key = os.environ["MODELSCOPE_API_KEY"].strip()
        elif os.environ.get("OLLAMA_URL", "").strip():
            provider = "ollama"
            base_url = os.environ["OLLAMA_URL"].strip().rstrip("/")
            model = model or os.environ.get("OLLAMA_MODEL", "qwen2.5vl:3b").strip()

    if not proxy_mode:
        env_proxy = os.environ.get("LINGGAN_AI_PROXY", "").strip()
        if env_proxy:
            proxy_mode = "custom"
            proxy_url = proxy_url or env_proxy
        else:
            proxy_mode = "system"

    meta = _provider_meta(provider or "custom")
    if provider and not base_url:
        base_url = meta["default_base_url"]
    if provider and not model:
        model = meta["default_model"]

    return {
        "provider": provider,
        "protocol": meta["protocol"],
        "label": meta["label"] if provider else "未配置",
        "api_key": api_key,
        "base_url": base_url.rstrip("/"),
        "model": model,
        "proxy_mode": proxy_mode,
        "proxy_url": proxy_url,
        "needs_key": meta["needs_key"],
    }


def _build_proxies(cfg: dict[str, Any]) -> dict[str, str | None] | None:
    mode = (cfg.get("proxy_mode") or "system").lower()
    if mode == "none":
        return {"http": None, "https": None}
    if mode == "custom":
        p = (cfg.get("proxy_url") or "").strip()
        if p:
            return {"http": p, "https": p}
    return None


def _image_b64_mime(path: Path) -> tuple[str, str]:
    b64 = base64.b64encode(path.read_bytes()).decode()
    ext = path.suffix.lower()
    mime = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png" if ext == ".png" else "image/webp" if ext == ".webp" else "image/jpeg"
    return b64, mime


def _call_openai_compat(cfg: dict[str, Any], prompt: str, images: list[Path], timeout: int = 60) -> tuple[str | None, str | None]:
    if not cfg.get("base_url") or not cfg.get("model"):
        return None, "缺少 API Base URL 或模型名称"
    content: Any = prompt
    valid_imgs = [Path(p) for p in images if p and Path(p).exists()]
    if valid_imgs:
        parts: list[dict] = [{"type": "text", "text": prompt}]
        for p in valid_imgs[:3]:
            b64, mime = _image_b64_mime(p)
            parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
        content = parts
    headers = {"Content-Type": "application/json"}
    if cfg.get("api_key"):
        headers["Authorization"] = f"Bearer {cfg['api_key']}"
    url = f"{cfg['base_url']}/chat/completions"
    try:
        r = requests.post(
            url,
            json={"model": cfg["model"], "messages": [{"role": "user", "content": content}], "temperature": 0.3},
            headers=headers,
            proxies=_build_proxies(cfg),
            timeout=timeout,
        )
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}: {r.text[:240]}"
        data = r.json()
        choices = data.get("choices") or []
        if not choices:
            return None, "模型返回空 choices"
        msg = (choices[0].get("message") or {}).get("content")
        if isinstance(msg, list):
            text = "".join(x.get("text", "") for x in msg if isinstance(x, dict)).strip()
        else:
            text = str(msg or "").strip()
        return (text or None), (None if text else "模型返回内容为空")
    except Exception as e:
        return None, str(e)


def _call_gemini(cfg: dict[str, Any], prompt: str, images: list[Path], timeout: int = 60) -> tuple[str | None, str | None]:
    key = cfg.get("api_key") or ""
    if not key:
        return None, "缺少 Gemini API Key"
    base = (cfg.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    model = cfg.get("model") or "gemini-2.5-flash"
    parts: list[dict] = [{"text": prompt}]
    for p in [Path(x) for x in images if x and Path(x).exists()][:3]:
        b64, mime = _image_b64_mime(p)
        parts.append({"inline_data": {"mime_type": mime, "data": b64}})
    url = f"{base}/models/{model}:generateContent"
    try:
        r = requests.post(
            url,
            json={"contents": [{"parts": parts}]},
            headers={"x-goog-api-key": key},
            proxies=_build_proxies(cfg),
            timeout=timeout,
        )
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}: {r.text[:240]}"
        cands = r.json().get("candidates") or []
        if not cands:
            return None, "Gemini 返回空 candidates"
        parts_out = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts_out).strip()
        return (text or None), (None if text else "Gemini 返回内容为空")
    except Exception as e:
        return None, str(e)


def _call_anthropic(cfg: dict[str, Any], prompt: str, images: list[Path], timeout: int = 60) -> tuple[str | None, str | None]:
    key = cfg.get("api_key") or ""
    if not key:
        return None, "缺少 Claude API Key"
    base = (cfg.get("base_url") or "https://api.anthropic.com/v1").rstrip("/")
    model = cfg.get("model") or "claude-3-5-sonnet-latest"
    content: Any = prompt
    valid_imgs = [Path(p) for p in images if p and Path(p).exists()]
    if valid_imgs:
        parts: list[dict] = []
        for p in valid_imgs[:3]:
            b64, mime = _image_b64_mime(p)
            parts.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
        parts.append({"type": "text", "text": prompt})
        content = parts
    try:
        r = requests.post(
            f"{base}/messages",
            json={"model": model, "max_tokens": 2048, "messages": [{"role": "user", "content": content}]},
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"},
            proxies=_build_proxies(cfg),
            timeout=timeout,
        )
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}: {r.text[:240]}"
        blocks = r.json().get("content") or []
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
        return (text or None), (None if text else "Claude 返回内容为空")
    except Exception as e:
        return None, str(e)


def _call_ollama(cfg: dict[str, Any], prompt: str, images: list[Path], timeout: int = 120) -> tuple[str | None, str | None]:
    base = (cfg.get("base_url") or "http://127.0.0.1:11434").rstrip("/")
    model = cfg.get("model") or "qwen2.5vl:3b"
    payload: dict[str, Any] = {"model": model, "prompt": prompt, "stream": False}
    valid_imgs = [Path(p) for p in images if p and Path(p).exists()]
    if valid_imgs:
        payload["images"] = [base64.b64encode(p.read_bytes()).decode() for p in valid_imgs[:3]]
    try:
        r = requests.post(f"{base}/api/generate", json=payload, proxies=_build_proxies(cfg), timeout=timeout)
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}: {r.text[:240]}"
        text = (r.json().get("response") or "").strip()
        return (text or None), (None if text else "Ollama 返回为空")
    except Exception as e:
        return None, str(e)


def _invoke_cfg(cfg: dict[str, Any], prompt: str, images: list[Path] | None = None, timeout: int = 60) -> tuple[str | None, str | None]:
    imgs = images or []
    proto = cfg.get("protocol") or "openai"
    if proto == "gemini":
        return _call_gemini(cfg, prompt, imgs, timeout=timeout)
    if proto == "anthropic":
        return _call_anthropic(cfg, prompt, imgs, timeout=timeout)
    if proto == "ollama":
        return _call_ollama(cfg, prompt, imgs, timeout=max(timeout, 90))
    return _call_openai_compat(cfg, prompt, imgs, timeout=timeout)


def has_llm() -> bool:
    cfg = _resolve_active_ai_config()
    if not cfg.get("provider"):
        return False
    if cfg.get("needs_key") and not cfg.get("api_key"):
        return False
    return bool(cfg.get("base_url") and cfg.get("model"))


def llm_text(prompt: str, image_path: Path | None = None, timeout: int | None = None) -> str | None:
    if not has_llm():
        return None
    cfg = _resolve_active_ai_config()
    imgs = [image_path] if image_path else []
    out, _ = _invoke_cfg(cfg, prompt, imgs, timeout=int(timeout or 60))
    return out


# 大白话检索的耗时上限（秒）：解析 + 精排合计不超过约 23 秒，远低于 Cloudflare 隧道 100 秒超时；超时自动回退规则匹配
SEARCH_PARSE_TIMEOUT = int(os.environ.get("LINGGAN_SEARCH_PARSE_TIMEOUT", "8") or 8)
SEARCH_RERANK_TIMEOUT = int(os.environ.get("LINGGAN_SEARCH_RERANK_TIMEOUT", "15") or 15)


def _is_short_keyword(query: str) -> bool:
    """短词 / 单个关键词（如「GIFT」「砂糖橘」）直接走关键词 + 向量检索，不值得调用大模型解析。"""
    q = (query or "").strip()
    return len(q) <= 6 or (len(q) <= 12 and " " not in q and not re.search(r"[，。,.!?！？想要找给帮]", q))


def get_ai_status() -> dict[str, Any]:
    s = redact_settings(load_settings())
    ai_saved = dict(s.get("ai") or {})
    eff = _resolve_active_ai_config()
    return {
        "ok": True,
        "configured": has_llm(),
        "active_label": eff["label"],
        "active_model": eff["model"],
        "ai": ai_saved,
        "providers": AI_PROVIDERS,
    }


def update_ai_settings(payload: dict[str, Any]) -> dict[str, Any]:
    payload = dict(payload or {})
    cur = dict(load_settings().get("ai") or {})
    new_ai: dict[str, Any] = {}
    for k in ("provider", "base_url", "model", "proxy_mode", "proxy_url", "embedding_model"):
        if k in payload:
            new_ai[k] = str(payload.get(k) or "").strip()
    if payload.get("clear_api_key"):
        new_ai["api_key"] = ""
    elif "api_key" in payload:
        ak = str(payload.get("api_key") or "").strip()
        if ak and ak != "******":
            new_ai["api_key"] = ak
    # 校验 provider 如果选了则需要 base_url/model（切换厂商时未显式传则重置为新厂商默认值）
    old_prov = cur.get("provider", "")
    prov = new_ai.get("provider", old_prov)
    switched = bool("provider" in payload and prov and prov != old_prov)
    if prov:
        meta = _provider_meta(prov)
        if not new_ai.get("base_url") and (switched or not cur.get("base_url")):
            new_ai["base_url"] = meta["default_base_url"]
        if not new_ai.get("model") and (switched or not cur.get("model")):
            new_ai["model"] = meta["default_model"]
    save_settings({"ai": new_ai})
    return get_ai_status()


def test_ai_connection(override: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = _resolve_active_ai_config(override)
    if not cfg.get("provider"):
        return {"ok": False, "error": "请先选择 AI 模型厂商"}
    if cfg.get("needs_key") and not cfg.get("api_key"):
        return {"ok": False, "error": f"请填写 {cfg['label']} 的 API Key"}
    t0 = time.monotonic()
    text, err = _invoke_cfg(cfg, "请仅回复两个字：连接成功", [], timeout=30)
    ms = int((time.monotonic() - t0) * 1000)
    if text:
        return {
            "ok": True,
            "provider": cfg["provider"],
            "label": cfg["label"],
            "model": cfg["model"],
            "latency_ms": ms,
            "reply": text[:120],
        }
    return {"ok": False, "provider": cfg["provider"], "model": cfg["model"], "latency_ms": ms, "error": err or "连接失败"}


def fetch_ai_models(override: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = _resolve_active_ai_config(override)
    prov = cfg.get("provider") or "custom"
    meta = _provider_meta(prov)
    presets = list(meta.get("preset_models") or [])
    if cfg.get("needs_key") and not cfg.get("api_key"):
        return {"ok": False, "error": f"请先填写 {cfg['label']} 的 API Key 再拉取可用模型", "models": presets}

    base = cfg.get("base_url") or ""
    proto = cfg.get("protocol") or "openai"
    proxies = _build_proxies(cfg)
    fetched: list[str] = []
    source = "remote"
    note = ""

    try:
        if proto == "ollama":
            r = requests.get(f"{base}/api/tags", proxies=proxies, timeout=15)
            r.raise_for_status()
            fetched = [m.get("name", "") for m in (r.json().get("models") or []) if m.get("name")]
        elif proto == "gemini":
            r = requests.get(f"{base}/models", headers={"x-goog-api-key": cfg["api_key"]}, proxies=proxies, timeout=20)
            r.raise_for_status()
            for m in (r.json().get("models") or []):
                methods = m.get("supportedGenerationMethods") or []
                if "generateContent" in methods and m.get("name"):
                    fetched.append(str(m["name"]).removeprefix("models/"))
        elif proto == "anthropic":
            r = requests.get(
                f"{base}/models",
                headers={"x-api-key": cfg["api_key"], "anthropic-version": "2023-06-01"},
                proxies=proxies,
                timeout=20,
            )
            if r.status_code == 200:
                fetched = [m.get("id", "") for m in (r.json().get("data") or []) if m.get("id")]
            else:
                source = "preset"
                note = f"官方列表接口返回 {r.status_code}，已回退常用模型列表"
        else:
            headers = {"Authorization": f"Bearer {cfg['api_key']}"} if cfg.get("api_key") else {}
            r = requests.get(f"{base}/models", headers=headers, proxies=proxies, timeout=20)
            if r.status_code == 200:
                data = r.json()
                raw_list = data.get("data") if isinstance(data, dict) else data
                if isinstance(raw_list, list):
                    fetched = [str(m.get("id") or "") for m in raw_list if isinstance(m, dict) and m.get("id")]
            else:
                source = "preset"
                note = f"该厂商 /models 接口返回 {r.status_code}，已返回内置常用模型"
    except Exception as e:
        if presets:
            return {"ok": True, "remote_ok": False, "error": str(e), "source": "preset", "models": presets, "note": f"远程拉取失败（{e}），已提供常用预设模型"}
        return {"ok": False, "remote_ok": False, "error": f"拉取可用模型失败：{e}", "models": []}

    merged = list(dict.fromkeys([m for m in fetched if m] + presets))
    if not merged and presets:
        merged = presets
        source = "preset"
    return {"ok": True, "remote_ok": source == "remote", "error": (note if source != "remote" else ""), "source": source, "count": len(merged), "models": merged, "note": note}


# ---------- 提示词反推与自动拆解 ----------


# ---------- AI 检索（解析 + 语义重排） ----------

def _fallback_parse(query: str, taxonomy: dict) -> dict:
    """没 LLM 时的关键词抽取：按 L2/L3 词表 + 媒体词匹配。"""
    q = query or ""
    parsed: dict = {"l1": "", "l2": "", "l3": "", "keywords": [], "media_type": ""}
    for v in taxonomy.get("L2", []):
        if v in q:
            parsed["l2"] = v
            break
    for v in taxonomy.get("L3", []):
        if v in q:
            parsed["l3"] = v
            break
    for item in taxonomy.get("L1", []):
        if item["value"] in q:
            parsed["l1"] = item["value"]
            break
    if "视频" in q:
        parsed["media_type"] = "video"
    elif "图片" in q or "照片" in q:
        parsed["media_type"] = "image"
    raw_chunks = [w for w in re.split(r"[，。、；：？！\s]+", q) if w]
    words: list[str] = []
    for chunk in raw_chunks:
        for sub in re.split(r"(?:的|和|与|或|怎么拍|适合什么|有没有|想拍一个|想拍|给我|关于|这种|那种|视频|图片|照片)", chunk):
            sub = sub.strip()
            if 2 <= len(sub) <= 8 and sub not in words:
                words.append(sub)
            if 4 < len(sub) <= 8:
                for part in (sub[:4], sub[-4:]):
                    if part not in words:
                        words.append(part)
        if 2 <= len(chunk) <= 6 and chunk not in words:
            words.append(chunk)
    for cand in ("水果店", "剪辑手法", "配音", "字幕", "贴纸", "视频", "图片"):
        if cand in q and cand not in words:
            words.append(cand)
    parsed["keywords"] = words[:10]
    return parsed


def parse_query(query: str, taxonomy: dict, use_llm: bool = True) -> dict:
    """有 LLM 时让它解析成结构化筛选与近义扩展关键词，否则走关键词抽取。短关键词不调用大模型。"""
    if use_llm and has_llm() and not _is_short_keyword(query):
        prompt = (
            "你是素材检索助手。把用户的自然语言创作需求解析成结构化检索条件，严格只输出 JSON，不要解释。\n"
            f"可选 L1：{[x['value'] for x in taxonomy.get('L1', [])]}；"
            f"可选 L2：{taxonomy.get('L2', [])}；可选 L3：{taxonomy.get('L3', [])}。\n"
            "JSON 字段：l1, l2, l3, keywords(3-8个检索关键词数组，涵盖主题/事件/事物/人物/明星网红与知名IP及其近义词，如香蕉发黑、毛衣起球、门票太贵、二次收费、肖像侵权、离婚官司、水果店老板、哪吒、周杰伦), media_type(image/video/空)。\n"
            f"用户需求：{query}"
        )
        out = llm_text(prompt, timeout=SEARCH_PARSE_TIMEOUT)
        if out:
            try:
                start, end = out.index("{"), out.rindex("}") + 1
                data = json.loads(out[start:end])
                return {
                    "l1": data.get("l1", "") or "",
                    "l2": data.get("l2", "") or "",
                    "l3": data.get("l3", "") or "",
                    "keywords": data.get("keywords", []) or [],
                    "media_type": data.get("media_type", "") or "",
                }
            except Exception:
                logger.exception('parse_query: 大模型返回内容解析失败，回退到本地规则解析')
                pass
    return _fallback_parse(query, taxonomy)


def summarize_recommendations(items: list[dict]) -> dict:
    """从匹配素材里归纳：出现最多的剪辑手法/配音/字幕/贴纸各取前 1-2 项。"""
    def top(field: str) -> list[str]:
        vals = [i.get(field) for i in items if i.get(field)]
        return [v for v, _ in Counter(vals).most_common(2)]
    if not items:
        return {
            "editing_technique": "库里暂无匹配素材，先按通用做法：快剪卡点 + 大字字幕",
            "voice_tone": "温柔女声（通用亲和）",
            "subtitle_style": "大字字幕",
            "sticker_style": "可爱贴纸",
            "reason": "库里没有贴合的素材，以上是通用建议；多存几条素材后推荐会更准。",
        }
    return {
        "editing_technique": "、".join(top("editing_technique")) or "快剪卡点",
        "voice_tone": "、".join(top("voice_tone")) or "温柔女声",
        "subtitle_style": "、".join(top("subtitle_style")) or "大字字幕",
        "sticker_style": "、".join(top("sticker_style")) or "可爱贴纸",
        "reason": f"根据 {len(items)} 条匹配素材里出现最多的选项归纳，出现次数越多的越贴合你的需求。",
    }


def ai_recommend_search(query: str, candidate_items: list[dict], parsed: dict,
                        use_llm: bool = True) -> tuple[list[dict], dict, str]:
    """当接入了 AI 大模型时，对候选素材进行语义重排、写推荐理由并给出执行建议；否则回退模板归纳。
    use_llm=False（快速阶段）或大模型超时 / 失败时，用规则匹配给结果。"""
    llm_tried = False
    if use_llm and has_llm() and candidate_items:
        llm_tried = True
        cfg = _resolve_active_ai_config()
        brief_list = [
            {
                "id": it.get("id"),
                "title": it.get("title"),
                "theme": it.get("theme") or "",
                "media_type": it.get("media_type"),
                "l1": it.get("l1"), "l2": it.get("l2"), "l3": it.get("l3"),
                "prompt": (it.get("prompt") or "")[:60],
                "keywords": (it.get("keywords") or [])[:6],
                "editing_technique": it.get("editing_technique") or "",
                "voice_tone": it.get("voice_tone") or "",
                "subtitle_style": it.get("subtitle_style") or "",
                "sticker_style": it.get("sticker_style") or "",
            }
            for it in candidate_items[:12]
        ]
        prompt = (
            "你是商业灵感库智能检索顾问。用户用大白话提问，请从候选素材中挑选最贴合的前 5 条并排序，严格输出 JSON（不要 Markdown 代码块）：\n"
            f"用户需求：{query}\n"
            f"候选素材：{json.dumps(brief_list, ensure_ascii=False)}\n"
            "输出 JSON 字段：\n"
            "picks: 数组，每项 {id, reason(针对用户需求的一句话推荐理由)};\n"
            "suggestion: {editing_technique, voice_tone, subtitle_style, sticker_style, reason(综合执行建议)}。"
        )
        out = llm_text(prompt, timeout=SEARCH_RERANK_TIMEOUT)
        if out:
            try:
                s, e = out.index("{"), out.rindex("}") + 1
                data = json.loads(out[s:e])
                by_id = {it.get("id"): it for it in candidate_items}
                recs: list[dict] = []
                for pk in (data.get("picks") or []):
                    it = by_id.get(pk.get("id"))
                    if it:
                        recs.append({**it, "reason": pk.get("reason") or "AI 语义匹配推荐"})
                if recs:
                    sug = data.get("suggestion") or summarize_recommendations(recs)
                    return recs, sug, f"AI 智能检索（{cfg['label']} / {cfg['model']}）"
            except Exception:
                logger.exception('recommend: 大模型推荐结果解析失败，回退到本地检索')
                pass

    recs = []
    for it in candidate_items[:5]:
        reasons = []
        if parsed.get("l2") and it.get("l2") == parsed["l2"]:
            reasons.append(f"行业场景是{it.get('l2')}")
        if parsed.get("l3") and it.get("l3") == parsed["l3"]:
            reasons.append(f"艺术风格是{it.get('l3')}")
        if it.get("editing_technique"):
            reasons.append(f"剪辑手法是{it.get('editing_technique')}")
        recs.append({**it, "reason": "；".join(reasons) or "提示词/关键词贴合"})
    if not has_llm():
        mode = "关键词规则匹配（未接入 AI 模型，可在设置中配置）"
    elif not use_llm:
        mode = "快速匹配（关键词 + 向量）"
    elif llm_tried:
        mode = "关键词 + 向量匹配（AI 精排超时或失败，已用规则排序）"
    else:
        mode = "关键词 + 向量匹配"
    return recs, summarize_recommendations(candidate_items[:5]), mode





def interpret_requirement(text: str, item: dict | None = None) -> dict:
    """解读客户对某个参考案例写的大白话需求（不看素材本身）。无模型时原样返回。"""
    from .library import extract_filenames
    text = (text or "").strip()
    files = extract_filenames(text)
    base = {"goal": text, "keep": [], "change": [], "text_on_screen": [], "files": files, "mode": "原文"}
    if not text or not has_llm():
        return base
    ref = ""
    if item:
        ref = f"参考案例：{item.get('title') or ''}；主题：{item.get('theme') or ''}；行业：{item.get('l2') or ''}；风格：{item.get('l3') or ''}"
    prompt = (
        "你是广告公司的客户需求整理助手。把客户针对某个参考案例写的大白话需求整理成结构化要点，严格只输出 JSON：\n"
        f"{ref}\n客户需求：{text}\n"
        "字段：goal(一句话目标), keep(要保留参考案例的哪些元素，数组), change(要改成什么，数组，如把主体换成客户产品), "
        "text_on_screen(画面上要出现的文字/价格/店名，数组), files(客户提到的素材文件名数组), notes(其他注意事项)。"
    )
    out = llm_text(prompt)
    if not out:
        return base
    try:
        s, e = out.index("{"), out.rindex("}") + 1
        data = json.loads(out[s:e])
        data["files"] = list(dict.fromkeys([*(data.get("files") or []), *files]))
        data["mode"] = "AI 解读"
        return {**base, **data}
    except Exception:
        return base


def generate_commercial_proposal(client_info: dict, selected_items: list[dict], item_requests: list[dict] | None = None,
                                 model: str = "", tool: str = "") -> dict:
    """推广意向单：客户逐条写需求 + 自己的素材文件名 → 对客确认单 + 对内逐条执行包（复刻提示词 / AI 操控剪辑工作流）。"""
    from .library import build_pack, extract_filenames, SOURCE_KIND_LABEL
    shop = (client_info.get("shop_name") or "未命名客户/店铺").strip()
    industry = (client_info.get("industry") or "通用").strip()
    platform = (client_info.get("platform") or "抖音同城团购 (9:16)").strip()
    selling_points = (client_info.get("selling_points") or "").strip()
    contact = (client_info.get("contact") or "").strip()
    req_by_id = {str(r.get("item_id")): r for r in (item_requests or []) if r.get("item_id")}

    rows = []
    for idx, it in enumerate(selected_items, 1):
        r = req_by_id.get(str(it.get("id")), {})
        requirement = str(r.get("requirement") or "").strip()
        files_raw = r.get("files") or []
        if isinstance(files_raw, str):
            files_raw = [x.strip() for x in re.split(r"[,，、;；\s]+", files_raw) if x.strip()]
        files = list(dict.fromkeys([*files_raw, *extract_filenames(requirement)]))
        interp = interpret_requirement(requirement, it) if requirement else {"goal": "", "files": files, "mode": "无"}
        files = list(dict.fromkeys([*files, *(interp.get("files") or [])]))
        req_for_pack = requirement
        if interp.get("mode") == "AI 解读":
            bits = [interp.get("goal") or ""]
            if interp.get("change"):
                bits.append("修改：" + "；".join(map(str, interp["change"])))
            if interp.get("keep"):
                bits.append("保留：" + "；".join(map(str, interp["keep"])))
            if interp.get("text_on_screen"):
                bits.append("画面文字：" + "、".join(map(str, interp["text_on_screen"])))
            req_for_pack = "。".join(b for b in bits if b) or requirement
        pack = build_pack(it, requirement=req_for_pack, files=files, model=r.get("model") or model,
                          tool=r.get("tool") or tool, platform=platform)
        rows.append({
            "no": idx, "item_id": it.get("id"), "title": it.get("title") or "参考案例",
            "media_type": it.get("media_type"), "source_kind": pack["source_kind"],
            "source_kind_label": SOURCE_KIND_LABEL.get(pack["source_kind"], "未判定"),
            "source_url": it.get("source_url") or "", "preview_path": it.get("preview_path") or "",
            "requirement": requirement, "files": files, "interpreted": interp, "pack": pack,
        })

    lines = [f"【{shop} · 媒体推广方向确认单】",
             f"• 行业：{industry} ｜ 投放渠道：{platform}" + (f" ｜ 联系方式：{contact}" if contact else "")]
    if selling_points:
        lines.append(f"• 核心卖点 / 活动：{selling_points}")
    if rows:
        lines.append("• 选定参考方向与需求：")
        for row in rows:
            kind = "视频" if row["media_type"] == "video" else "图片"
            lines.append(f"  {row['no']}. 《{row['title']}》（{kind}）" + (f" 原片：{row['source_url']}" if row["source_url"] else ""))
            lines.append(f"     需求：{row['requirement'] or '按参考案例风格制作'}")
            if row["files"]:
                lines.append(f"     您提供的素材：{'、'.join(row['files'])}")
    else:
        lines.append("• 暂未选择参考案例，按行业通用方向制作。")
    lines.append("• 请确认以上方向与素材对应关系，如有调整直接在本单上标注后回复。")
    client_brief = "\n".join(lines)

    internal = []
    for row in rows:
        p = row["pack"]
        internal.append(f"===== {row['no']}. {row['title']}（{p['source_kind_label']}·{'视频' if row['media_type'] == 'video' else '图片'}） =====")
        if row["files"]:
            internal.append(f"客户素材：{'、'.join(row['files'])}")
        rc = p.get("recreate") or {}
        internal.append(f"【AI 复刻/生成提示词 · {rc.get('model_name', '')}】\n{rc.get('text', '')}")
        if rc.get("negative"):
            internal.append(f"负向提示词：{rc['negative']}")
        ew = p.get("edit_workflow")
        if ew:
            internal.append(f"【AI 操控 {ew.get('tool_name', '')} 工作流】\n{ew.get('text', '')}")
    return {
        "client_brief": client_brief,
        "items": rows,
        "internal_pack": "\n\n".join(internal),
        "cn_prompt": "\n\n".join((r["pack"].get("recreate") or {}).get("text", "") for r in rows),
        "storyboard": "\n\n".join((r["pack"].get("edit_workflow") or {}).get("text", "") for r in rows if r["pack"].get("edit_workflow")),
        "mode": "AI 解读需求 + 模板库生成" if has_llm() else "模板库生成（未接入 AI，需求按原文使用）",
    }
