"""大白话检索：本地 AI 解读需求 → 结构化筛选 + 关键词 → 全文检索 ∪ 向量召回 → 轻量 RRF 融合重排 → AI 语义重排。

多路召回（关键词全文检索 / 文本向量召回 / 以文搜图）各自内部已经是相关性排序的列表，
但彼此的打分量纲不同（关键词是加权命中数，向量是余弦相似度 0-1），直接比较数值没有意义。
这里用 Reciprocal Rank Fusion（RRF：score = Σ 1/(k+rank)，只看各路召回内部的名次，不比较原始分数）
把它们融合成同一个排序，再把结果交给 AI 语义重排/归纳——这是零额外依赖、CPU 友好的轻量级 rerank 步骤。"""
from __future__ import annotations

from . import db
from .ai import ai_recommend_search, parse_query
from .config import load_taxonomy


import threading
import time

_CACHE: dict = {}
_CACHE_LOCK = threading.Lock()
CACHE_TTL = 300   # 同一句话 5 分钟内再搜直接返回
RRF_K = 60        # RRF 平滑常数，沿用信息检索社区的常见默认值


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
    kw_items = db.list_items({**filters, "q": q}, limit=limit)
    pool: dict[str, dict] = {}
    rrf: dict[str, float] = {}

    def _matches_filters(it: dict) -> bool:
        st = (status or "all").lower()
        it_st = it.get("analysis_status") or ""
        if st == "done" and it_st in db.PENDING_STATUSES:
            return False
        if st == "pending" and it_st not in db.PENDING_STATUSES:
            return False
        for k in ("l1", "l2", "l3", "media_type"):
            fv = filters.get(k)
            if fv and (it.get(k) or "") != fv:
                return False
        return True

    def add(rows, rank_weight: float = 0.0, check_filters: bool = False):
        """把一路召回结果并入候选池；rank_weight>0 时按该路内部名次计入 RRF 融合分数。"""
        rank = 0
        for x in rows:
            if check_filters and not _matches_filters(x):
                continue
            xid = x["id"]
            if rank_weight:
                rrf[xid] = rrf.get(xid, 0.0) + rank_weight / (RRF_K + rank + 1)
                rank += 1
            if xid not in pool:
                pool[xid] = x

    add(kw_items, rank_weight=1.0)
    # 向量召回：语义相近但字面不重合的素材 —— 与关键词命中按 RRF 融合排序，而不是简单拼接在后面
    try:
        from .vector_memory import search as vsearch
        hits = vsearch(query, kind="item", k=limit)
        good = [h["item_id"] for h in hits if h["similarity"] > 0.05]
        add(db.get_items(good), rank_weight=1.0, check_filters=True)
    except Exception:
        import logging
        logging.getLogger(__name__).debug("vector recall failed", exc_info=True)
    # 以文搜图：CLIP 文本向量 vs 画面向量（配置了图文向量服务时）
    try:
        from .vector_memory import clip_available, search_images_by_text
        if clip_available():
            ih = search_images_by_text(query, k=limit)
            good_ih = [h["item_id"] for h in ih if h["similarity"] > 0.18]
            # 图文向量是辅助召回信号（标题/文案没写到的画面线索），融合权重略低于文本向量与关键词
            add(db.get_items(good_ih), rank_weight=0.6, check_filters=True)
    except Exception:
        import logging
        logging.getLogger(__name__).debug("clip recall failed", exc_info=True)
    if len(pool) < 5 and len(filters) > 1:
        add(db.list_items(filters, limit=limit))
    if len(pool) < 5:
        add(db.list_items({"q": q, "status": status}, limit=limit))
    if not pool:
        add(db.list_items({"status": status}, limit=limit))
    items = list(pool.values())
    # 轻量 rerank：按融合后的 RRF 分数重新排序，再截断至 limit
    items.sort(key=lambda it: rrf.get(it["id"], 0.0), reverse=True)
    items = items[:limit]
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
