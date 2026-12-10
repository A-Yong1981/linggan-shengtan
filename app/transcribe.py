"""语音转写（可选）：领取实拍视频时自动把口播 / 原声转成带时间点的文字，交给智能体拆配音文案和叙事结构。

引擎（设置 → 🎙️ 语音转写，或环境变量）：
  * openai_compat：任何 OpenAI 兼容的 /v1/audio/transcriptions 服务（局域网自建 Whisper / SenseVoice、
    硅基流动、OpenAI 等）。设置里填 url（完整到 /audio/transcriptions）、model、api_key（可空）。
  * faster_whisper：本机装了 faster-whisper（pip install faster-whisper）时本地推理，首次使用会下载模型。
  * auto（默认）：填了 url 用 openai_compat；否则本机有 faster-whisper 就用它；都没有就跳过。
  * none：不转写。
转写失败或没配置时不影响入库：智能体会在拆解里把“听不到”的部分标为（推断）。
临时音频用完即删，不留在素材库。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from .frames import extract_audio_wav
from .settings import load_settings

MAX_SECONDS = 600


def asr_cfg() -> dict:
    st = load_settings().get("asr") or {}
    env = os.environ
    return {
        "provider": (env.get("LINGGAN_ASR_PROVIDER") or st.get("provider") or "auto").strip().lower(),
        "url": (env.get("LINGGAN_ASR_URL") or st.get("url") or "").strip(),
        "model": (env.get("LINGGAN_ASR_MODEL") or st.get("model") or "").strip(),
        "api_key": (env.get("LINGGAN_ASR_API_KEY") or st.get("api_key") or "").strip(),
        "language": (st.get("language") or "zh").strip(),
        "timeout": float(st.get("timeout") or 120),
    }


def _has_faster_whisper() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec("faster_whisper") is not None
    except Exception:
        return False


def engine() -> str:
    c = asr_cfg()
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


def _openai_compat(wav: Path, c: dict) -> list[dict]:
    import requests
    headers = {"Authorization": f"Bearer {c['api_key']}"} if c["api_key"] else {}
    data = {"model": c["model"] or "whisper-1", "response_format": "verbose_json", "language": c["language"],
            "timestamp_granularities[]": "segment"}
    with open(wav, "rb") as f:
        r = requests.post(c["url"], headers=headers, data=data, files={"file": ("audio.wav", f, "audio/wav")},
                          timeout=c["timeout"])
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


def _faster_whisper(wav: Path, c: dict) -> list[dict]:
    global _FW_MODEL
    from faster_whisper import WhisperModel
    if _FW_MODEL is None:
        _FW_MODEL = WhisperModel(c["model"] or "small", device="cpu", compute_type="int8")
    segs, _info = _FW_MODEL.transcribe(str(wav), language=c["language"] or None, vad_filter=True)
    return [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()} for s in segs if s.text.strip()]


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
        return {"ok": False, "engine": eng, "segments": [], "text": "", "note": f"转写失败：{type(e).__name__}: {str(e)[:200]}"}
    finally:
        wav.unlink(missing_ok=True)


def test_asr() -> dict:
    eng = engine()
    c = asr_cfg()
    out = {"ok": bool(eng), "engine": eng or "未启用", "provider": c["provider"], "url": c["url"], "model": c["model"],
           "faster_whisper_installed": _has_faster_whisper()}
    if eng == "openai_compat":
        import requests
        try:
            r = requests.get(c["url"].rsplit("/audio/", 1)[0] + "/models", timeout=8,
                             headers={"Authorization": f"Bearer {c['api_key']}"} if c["api_key"] else {})
            out["reachable"] = r.status_code < 500
            out["status"] = r.status_code
        except Exception as e:
            out["ok"] = False
            out["reachable"] = False
            out["error"] = f"{type(e).__name__}: {str(e)[:160]}"
    return out
