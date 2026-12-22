"""语音转写（v3.5）：集成硅基流动 / Groq 预设、模型拉取自动筛选、真实测速与独立代理配置。"""
from __future__ import annotations

import io
import os
import struct
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

from .frames import extract_audio_wav
from .settings import load_settings

MAX_SECONDS = 600

ASR_PLATFORMS: list[dict[str, Any]] = [
    {
        "id": "siliconflow",
        "label": "硅基流动 SiliconFlow（国内直连 · SenseVoiceSmall）",
        "url": "https://api.siliconflow.cn/v1/audio/transcriptions",
        "models_url": "https://api.siliconflow.cn/v1/models",
        "default_model": "FunAudioLLM/SenseVoiceSmall",
        "preset_models": ["FunAudioLLM/SenseVoiceSmall", "TeleAI/TeleSpeechASR"],
        "needs_proxy_hint": False,
        "console_url": "https://cloud.siliconflow.cn/account/ak",
    },
    {
        "id": "groq",
        "label": "Groq（免费额度大 · Whisper-v3-Turbo · 需代理）",
        "url": "https://api.groq.com/openai/v1/audio/transcriptions",
        "models_url": "https://api.groq.com/openai/v1/models",
        "default_model": "whisper-large-v3-turbo",
        "preset_models": ["whisper-large-v3-turbo", "whisper-large-v3", "distil-whisper-large-v3-en"],
        "needs_proxy_hint": True,
        "console_url": "https://console.groq.com/keys",
    },
    {
        "id": "custom",
        "label": "自定义 OpenAI 兼容接口（局域网 / 其他平台）",
        "url": "",
        "models_url": "",
        "default_model": "whisper-1",
        "preset_models": ["whisper-1", "SenseVoiceSmall"],
        "needs_proxy_hint": False,
        "console_url": "",
    },
]

_ASR_MODEL_KEYWORDS = (
    "whisper", "sensevoice", "asr", "speech", "transcri", "audio", "paraformer", "funasr", "stt",
)


def _platform_meta(pid: str) -> dict[str, Any]:
    for p in ASR_PLATFORMS:
        if p["id"] == pid:
            return p
    return ASR_PLATFORMS[-1]


def asr_cfg(override: dict | None = None) -> dict:
    st = dict(load_settings().get("asr") or {})
    env = os.environ
    ov = dict(override or {})

    platform = str(ov.get("platform") if "platform" in ov else (env.get("LINGGAN_ASR_PLATFORM") or st.get("platform") or "")).strip().lower()
    meta = _platform_meta(platform) if platform else {}

    provider = str(ov.get("provider") if "provider" in ov else (env.get("LINGGAN_ASR_PROVIDER") or st.get("provider") or "auto")).strip().lower()
    url = str(ov.get("url") if "url" in ov else (env.get("LINGGAN_ASR_URL") or st.get("url") or "")).strip()
    if not url and meta.get("url"):
        url = meta["url"]

    model = str(ov.get("model") if "model" in ov else (env.get("LINGGAN_ASR_MODEL") or st.get("model") or "")).strip()
    if not model and meta.get("default_model"):
        model = meta["default_model"]

    saved_key = (env.get("LINGGAN_ASR_API_KEY") or st.get("api_key") or "").strip()
    ov_key = str(ov.get("api_key") or "").strip() if "api_key" in ov else ""
    api_key = saved_key if (not ov_key or ov_key == "******") else ov_key

    proxy_mode = str(ov.get("proxy_mode") if "proxy_mode" in ov else (env.get("LINGGAN_ASR_PROXY_MODE") or st.get("proxy_mode") or "system")).strip().lower()
    if proxy_mode not in ("none", "system", "custom"):
        proxy_mode = "system"
    proxy_url = str(ov.get("proxy_url") if "proxy_url" in ov else (env.get("LINGGAN_ASR_PROXY_URL") or st.get("proxy_url") or "")).strip()

    return {
        "platform": platform,
        "provider": provider,
        "url": url,
        "model": model,
        "api_key": api_key,
        "language": str(ov.get("language") if "language" in ov else (st.get("language") or "")).strip(),
        "timeout": float(st.get("timeout") or 120),
        "proxy_mode": proxy_mode,
        "proxy_url": proxy_url,
    }


def _download_proxy_fallback() -> str:
    """视频解析里配置的国外下载代理（设置 → 🎬 视频解析）。"""
    try:
        return str((load_settings().get("resolver") or {}).get("download_proxy") or os.environ.get("LINGGAN_DOWNLOAD_PROXY") or "").strip()
    except Exception:
        return ""


def _needs_foreign_proxy(c: dict) -> bool:
    u = str(c.get("url") or "").lower()
    return bool(_platform_meta(c.get("platform") or "").get("needs_proxy_hint")) or "groq.com" in u or "openai.com" in u


def _asr_proxies(c: dict) -> dict | None:
    """direct=直连；custom=自定义代理；system=跟随系统。
    国外接口（Groq / OpenAI）在“跟随系统”但系统没设代理时（NAS Docker 常见），自动复用视频解析的国外下载代理；
    国内接口（硅基流动等）“跟随系统”时强制直连，避免被代理套一层导致 SSL 握手失败。"""
    mode = c.get("proxy_mode", "system")
    if mode == "none":
        return {"http": None, "https": None}
    if mode == "custom" and c.get("proxy_url"):
        p = c["proxy_url"]
        return {"http": p, "https": p}
    if _needs_foreign_proxy(c):
        env_has = any(os.environ.get(k) for k in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"))
        dp = _download_proxy_fallback()
        if not env_has and dp:
            return {"http": dp, "https": dp}
        return None
    return {"http": None, "https": None}


def _models_url_of(c: dict) -> str:
    meta = _platform_meta(c.get("platform", ""))
    if meta.get("models_url"):
        return meta["models_url"]
    u = (c.get("url") or "").strip().rstrip("/")
    if not u:
        return ""
    for suffix in ("/audio/transcriptions", "/audio/translations"):
        if u.endswith(suffix):
            return u[: -len(suffix)] + "/models"
    if "/v1/" in u:
        return u.split("/v1/", 1)[0] + "/v1/models"
    return ""


def _is_asr_model(model_id: str) -> bool:
    low = (model_id or "").lower()
    if any(bad in low for bad in ("tts", "embed", "rerank", "image", "flux", "sdxl", "video")):
        return False
    return any(k in low for k in _ASR_MODEL_KEYWORDS)


def _has_faster_whisper() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec("faster_whisper") is not None
    except Exception:
        return False


def engine(override: dict | None = None) -> str:
    c = asr_cfg(override)
    p = c["provider"]
    if p == "none":
        return ""
    if p == "openai_compat":
        return "openai_compat" if c["url"] else ""
    if p == "faster_whisper":
        return "faster_whisper" if _has_faster_whisper() else ""
    if c["url"]:
        return "openai_compat"
    return "faster_whisper" if _has_faster_whisper() else ""


def _silent_wav_bytes(duration_sec: float = 0.5, sample_rate: int = 16000) -> bytes:
    """生成 0.5 秒 16k 单声道静音 WAV，用于真实接口测速与鉴权校验（无需 ffmpeg）。"""
    buf = io.BytesIO()
    n_frames = int(sample_rate * duration_sec)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<" + "h" * n_frames, *([0] * n_frames)))
    return buf.getvalue()


def fetch_asr_models(override: dict | None = None) -> dict:
    """从平台拉取模型列表并自动筛选出语音转写（ASR）模型。"""
    import requests
    c = asr_cfg(override)
    meta = _platform_meta(c.get("platform", ""))
    presets = list(meta.get("preset_models") or ["whisper-1"])
    murl = _models_url_of(c)
    if not murl:
        return {"ok": True, "models": presets, "total_fetched": 0, "note": "未识别到 /models 地址，已返回预设模型"}

    headers = {"Authorization": f"Bearer {c['api_key']}"} if c["api_key"] else {}
    t0 = time.monotonic()
    try:
        r = requests.get(murl, headers=headers, proxies=_asr_proxies(c), timeout=20)
        ms = int((time.monotonic() - t0) * 1000)
        if r.status_code in (401, 403):
            return {"ok": False, "latency_ms": ms, "error": f"API Key 无效或无权限（HTTP {r.status_code}）", "models": presets}
        if r.status_code != 200:
            return {"ok": True, "latency_ms": ms, "models": presets, "note": f"接口返回 HTTP {r.status_code}，已回退到预设模型"}
        data = r.json()
        raw_list = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        all_ids = [str(x.get("id") if isinstance(x, dict) else x).strip() for x in (raw_list or []) if x]
        filtered = [m for m in all_ids if _is_asr_model(m)]
        ordered = [m for m in presets if m in filtered] + [m for m in filtered if m not in presets]
        if not ordered:
            ordered = presets
            return {"ok": True, "latency_ms": ms, "models": ordered, "total_fetched": len(all_ids),
                    "note": f"共拉取 {len(all_ids)} 个模型，未匹配到语音转写关键词，已显示预设模型"}
        return {"ok": True, "latency_ms": ms, "models": ordered, "total_fetched": len(all_ids),
                "note": f"从 {len(all_ids)} 个模型中自动筛选出 {len(ordered)} 个转写模型（{ms}ms）"}
    except Exception as e:
        ms = int((time.monotonic() - t0) * 1000)
        return {"ok": False, "latency_ms": ms, "error": f"拉取失败：{type(e).__name__}: {str(e)[:180]}", "models": presets}


def _openai_compat(wav: Path, c: dict) -> list[dict]:
    import requests
    headers = {"Authorization": f"Bearer {c['api_key']}"} if c["api_key"] else {}
    data = {"model": c["model"] or "whisper-1", "response_format": "verbose_json", **({"language": c["language"]} if c.get("language") and c.get("language").lower() != "auto" else {}),
            "timestamp_granularities[]": "segment"}
    with open(wav, "rb") as f:
        r = requests.post(
            c["url"], headers=headers, data=data,
            files={"file": ("audio.wav", f, "audio/wav")},
            proxies=_asr_proxies(c),
            timeout=c["timeout"],
        )
    r.raise_for_status()
    try:
        j = r.json()
    except Exception:
        return [{"start": 0.0, "end": 0.0, "text": r.text.strip()[:4000]}] if r.text.strip() else []
    segs = j.get("segments") if isinstance(j, dict) else None
    if isinstance(segs, list) and segs:
        return [{"start": round(float(s.get("start") or 0), 2), "end": round(float(s.get("end") or 0), 2),
                 "text": str(s.get("text") or "").strip()} for s in segs if str(s.get("text") or "").strip()]
    text = str((j or {}).get("text") or "").strip() if isinstance(j, dict) else ""
    return [{"start": 0.0, "end": 0.0, "text": text}] if text else []


_FW_MODEL = None
_FW_MODEL_NAME = ""
_FW_LOCK = __import__("threading").Lock()


def _faster_whisper(wav: Path, c: dict) -> list[dict]:
    global _FW_MODEL, _FW_MODEL_NAME
    from faster_whisper import WhisperModel
    wanted = c["model"] or "small"
    with _FW_LOCK:
        if _FW_MODEL is None or _FW_MODEL_NAME != wanted:
            _FW_MODEL = WhisperModel(wanted, device="cpu", compute_type="int8")
            _FW_MODEL_NAME = wanted
        segs, _info = _FW_MODEL.transcribe(
            str(wav),
            language=(c["language"] if c.get("language") and c.get("language").lower() != "auto" else None),
            vad_filter=True,
        )
        return [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()} for s in segs if s.text.strip()]



def _log_asr_error(message: str) -> None:
    try:
        from .monitor import _append_event
        _append_event("error", "语音转写", message)
    except Exception:
        pass

def transcribe_video(video_path: Path, duration: float = 0) -> dict:
    """返回 {ok, engine, segments:[{start,end,text}], text, note}。不会抛异常。"""
    eng = engine()
    if not eng:
        return {"ok": False, "engine": "", "segments": [], "text": "",
                "note": "未配置语音转写（设置 → 🎙️ 语音转写），配音文案只能按画面字幕和原帖文案推断"}
    if duration and duration > MAX_SECONDS:
        return {"ok": False, "engine": eng, "segments": [], "text": "", "note": f"视频超过 {MAX_SECONDS // 60} 分钟，跳过自动转写"}
    fd, tmp = tempfile.mkstemp(prefix="linggan-asr-", suffix=".wav")
    os.close(fd)
    wav = Path(tmp)
    try:
        if not extract_audio_wav(Path(video_path), wav, MAX_SECONDS):
            return {"ok": False, "engine": eng, "segments": [], "text": "", "note": "视频没有音轨（或音轨无法读取）"}
        c = asr_cfg()
        segs = _openai_compat(wav, c) if eng == "openai_compat" else _faster_whisper(wav, c)
        text = "".join(s["text"] for s in segs)
        if not text:
            return {"ok": True, "engine": eng, "segments": [], "text": "", "note": "没识别到人声（可能是纯音乐 / 环境声）"}
        return {"ok": True, "engine": eng, "segments": segs[:400], "text": text[:8000], "note": ""}
    except Exception as e:
        import re as _re
        msg = _re.sub(r"(\w+://)[^@/\s]+@", r"\1***@", str(e))   # 错误信息里的代理账号密码打码
        _log_asr_error(f"语音转写失败（{video_path.name}）：{msg[:300]}")
        return {"ok": False, "engine": eng, "segments": [], "text": "", "note": f"转写失败：{type(e).__name__}: {msg[:200]}"}
    finally:
        wav.unlink(missing_ok=True)


def test_asr(override: dict | None = None) -> dict:
    """真实测速与连通性测试：发送 0.5 秒静音 WAV 验证 API Key、代理与端到端延迟。"""
    eng = engine(override)
    c = asr_cfg(override)
    out: dict[str, Any] = {
        "ok": bool(eng),
        "engine": eng or "未启用",
        "platform": c["platform"],
        "provider": c["provider"],
        "url": c["url"],
        "model": c["model"],
        "faster_whisper_installed": _has_faster_whisper(),
    }
    if eng == "openai_compat":
        import requests
        headers = {"Authorization": f"Bearer {c['api_key']}"} if c["api_key"] else {}
        wav_bytes = _silent_wav_bytes(0.5)
        t0 = time.monotonic()
        try:
            form_data = {"model": c["model"] or "whisper-1"}
            lang = (c.get("language") or "").strip()
            if lang and lang.lower() != "auto":
                form_data["language"] = lang
            r = requests.post(
                c["url"],
                headers=headers,
                data=form_data,
                files={"file": ("ping.wav", io.BytesIO(wav_bytes), "audio/wav")},
                proxies=_asr_proxies(c),
                timeout=25,
            )
            ms = int((time.monotonic() - t0) * 1000)
            out["latency_ms"] = ms
            out["http_status"] = r.status_code
            if r.status_code == 200:
                out["ok"] = True
                out["reachable"] = True
                out["message"] = f"测速通过（{ms}ms，模型 {c['model']}）"
            elif r.status_code in (401, 403):
                out["ok"] = False
                out["reachable"] = True
                out["error"] = f"API Key 无效或无权限（HTTP {r.status_code}，{ms}ms）"
            else:
                out["ok"] = False
                out["reachable"] = True
                out["error"] = f"接口返回 HTTP {r.status_code}（{ms}ms）：{(r.text or '')[:140]}"
        except Exception as e:
            out["latency_ms"] = int((time.monotonic() - t0) * 1000)
            out["ok"] = False
            out["reachable"] = False
            out["error"] = f"连接失败（请检查网络或代理设置）：{type(e).__name__}: {str(e)[:160]}"
    return out
