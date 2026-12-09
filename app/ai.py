"""AI：提示词反推 + AI 检索。全部可插拔，没配 key 也能用，不编造。"""
import base64
import json
import os
import re
from collections import Counter
from pathlib import Path

import requests

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5vl:3b")

def _gemini_text(prompt: str, image_path: Path | None = None) -> str | None:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    try:
        parts: list = [{"text": prompt}]
        if image_path and Path(image_path).exists():
            b64 = base64.b64encode(Path(image_path).read_bytes()).decode()
            mime = "image/jpeg" if str(image_path).lower().endswith((".jpg", ".jpeg")) else "image/png"
            parts.append({"inline_data": {"mime_type": mime, "data": b64}})
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={key}"
        r = requests.post(url, json={"contents": [{"parts": parts}]}, timeout=60)
        if r.status_code != 200:
            return None
        data = r.json()
        cands = data.get("candidates") or []
        if not cands:
            return None
        parts_out = (cands[0].get("content") or {}).get("parts") or []
        return "".join(p.get("text", "") for p in parts_out).strip() or None
    except Exception:
        return None

def _ollama_text(prompt: str, image_path: Path | None = None) -> str | None:
    try:
        payload: dict = {"model": OLLAMA_MODEL, "prompt": prompt, "stream": False}
        if image_path and Path(image_path).exists():
            payload["images"] = [base64.b64encode(Path(image_path).read_bytes()).decode()]
        r = requests.post(f"{OLLAMA_URL}/api/generate", json=payload, timeout=120)
        if r.status_code != 200:
            return None
        return (r.json().get("response") or "").strip() or None
    except Exception:
        return None

def llm_text(prompt: str, image_path: Path | None = None) -> str | None:
    """先 Gemini，再 Ollama，都没有返回 None（调用方走模板兜底）。"""
    out = _gemini_text(prompt, image_path)
    if out:
        return out
    return _ollama_text(prompt, image_path)

def has_llm() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY", "").strip()) or bool(os.environ.get("OLLAMA_URL", "").strip())

def reverse_prompt(image_path: Path | None) -> tuple[str, str]:
    """提示词反推。返回 (prompt, prompt_source)。没模型就返回空，不编造。"""
    if image_path is None:
        return "", "无原文未反推"
    text = llm_text(
        "请把这张图片/视频帧还原成一段可直接用于 AI 生图的中文提示词，只输出提示词本身，不要解释，不要加多余的话。",
        image_path,
    )
    if text:
        provider = "Gemini反推" if os.environ.get("GEMINI_API_KEY") else "Ollama反推"
        return text, provider
    return "", "无原文未反推"

# ---------- AI 检索 ----------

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
    # 关键词：只留 2-4 字的短词（长句进 FTS 搜不到），并把命中的 L2/L3 也放进去
    words = [w for w in re.split(r"[，。、；：？！\s]+", q) if 2 <= len(w) <= 4]
    # 长分句里再切出常见词
    for cand in ("水果店", "剪辑手法", "配音", "字幕", "贴纸", "视频", "图片"):
        if cand in q and cand not in words:
            words.append(cand)
    parsed["keywords"] = words[:8]
    return parsed

def parse_query(query: str, taxonomy: dict) -> dict:
    """有 LLM 时让它解析成结构化筛选，否则走关键词抽取。"""
    if has_llm():
        prompt = (
            "你是素材检索助手。把用户需求解析成 JSON，只输出 JSON，不要解释。\n"
            f"可选 L1：{[x['value'] for x in taxonomy.get('L1', [])]}；"
            f"可选 L2：{taxonomy.get('L2', [])}；可选 L3：{taxonomy.get('L3', [])}。\n"
            "JSON 字段：l1,l2,l3,keywords(数组),media_type(image/video/空)。\n"
            f"用户需求：{query}"
        )
        out = llm_text(prompt)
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
            "reason": "库里没有贴合的素材，以上是通用建议；多存几条水果店素材后推荐会更准。",
        }
    return {
        "editing_technique": "、".join(top("editing_technique")) or "快剪卡点",
        "voice_tone": "、".join(top("voice_tone")) or "温柔女声",
        "subtitle_style": "、".join(top("subtitle_style")) or "大字字幕",
        "sticker_style": "、".join(top("sticker_style")) or "可爱贴纸",
        "reason": f"根据 {len(items)} 条匹配素材里出现最多的选项归纳，出现次数越多的越贴合你的需求。",
    }
