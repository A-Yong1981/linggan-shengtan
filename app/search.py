"""大白话检索：本地 AI 解读需求 → 结构化筛选 + 关键词 → 全文检索 ∪ 向量召回 → AI 语义重排。"""
from __future__ import annotations

from . import db
from .ai import ai_recommend_search, parse_query
from .config import load_taxonomy


import threading
import time

_CACHE: dict = {}
_CACHE_LOCK = threading.Lock()
CACHE_TTL = 300   # 同一句话 5 分钟内再搜直接返回


def recommend(query: str, status: str = "done", limit: int = 15, stage: str = "full") -> dict:
    """stage='fast'：不调用大模型，关键词 + 向量召回 + 规则理由，通常 1 秒内返回；
    stage='full'：大模型解析（短关键词跳过）+ 召回 + 大模型精排，带超时回退。full 结果缓存 5 分钟。"""
    fast = stage == "fast"
    key = (query.strip(), status, limit)
    if not fast:
        with _CACHE_LOCK:
            hit = _CACHE.get(key)
            if hit and time.time() - hit[0] < CACHE_TTL:
                return hit[1]
    taxonomy = load_taxonomy()
    parsed = parse_query(query, taxonomy, use_llm=not fast)
    filters: dict = {"status": status}
    for k in ("l1", "l2", "l3", "media_type"):
        if parsed.get(k):
            filters[k] = parsed[k]
    q = " ".join(parsed.get("keywords") or []) or query
    items = db.list_items({**filters, "q": q}, limit=limit)
    seen = {x["id"] for x in items}

    def add(rows):
        for x in rows:
            if x["id"] not in seen and len(items) < limit:
                items.append(x)
                seen.add(x["id"])
    # 向量召回：语义相近但字面不重合的素材
    try:
        from .vector_memory import search as vsearch
        hits = vsearch(query, kind="item", k=limit)
        add([it for it in db.get_items([h["item_id"] for h in hits if h["similarity"] > 0.05])
             if status != "done" or (it.get("analysis_status") or "") not in db.PENDING_STATUSES])
    except Exception:
        pass
    # 以文搜图：CLIP 文本向量 vs 画面向量（配置了图文向量服务时）
    try:
        from .vector_memory import clip_available, search_images_by_text
        if clip_available():
            ih = search_images_by_text(query, k=limit)
            add([it for it in db.get_items([h["item_id"] for h in ih if h["similarity"] > 0.18])
                 if status != "done" or (it.get("analysis_status") or "") not in db.PENDING_STATUSES])
    except Exception:
        pass
    if len(items) < 5 and len(filters) > 1:
        add(db.list_items(filters, limit=limit))
    if len(items) < 5:
        add(db.list_items({"q": q, "status": status}, limit=limit))
    if not items:
        add(db.list_items({"status": status}, limit=limit))
    recs, suggestion, mode = ai_recommend_search(query, items, parsed, use_llm=not fast)
    out = {"parsed": parsed, "recommendations": recs, "suggestion": suggestion, "mode": mode, "stage": "fast" if fast else "full"}
    if not fast:
        with _CACHE_LOCK:
            if len(_CACHE) > 200:
                _CACHE.clear()
            _CACHE[key] = (time.time(), out)
    return out


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()
