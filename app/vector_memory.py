"""向量记忆：素材摘要、各模型复刻提示词、各软件剪辑工作流 → 向量，存在 SQLite（memory_vectors 表）。

- 配了向量模型（设置 ai.embedding_model 或环境变量 LINGGAN_EMBEDDING_MODEL）时调用当前 AI 服务商的 embedding 接口；
- 没配时用本地“字符 n-gram 哈希向量”（纯 Python、零依赖、离线可用），中文短语也能做相似度召回。
- 创作者给提示词打分（好用 +1 / 不好用 -1），检索时好用的排前面，作为智能体写新提示词的参考案例。
"""
from __future__ import annotations

import hashlib
import math
import os
import re
from array import array
from datetime import datetime

from . import db

LOCAL_DIM = 512
_TOKEN_SPLIT = re.compile(r"[\s,，。！？；：、/|()（）【】\[\]{}\"'“”‘’]+")


def _local_embed(text: str) -> list[float]:
    vec = [0.0] * LOCAL_DIM
    t = (text or "").lower()
    chunks = [c for c in _TOKEN_SPLIT.split(t) if c]
    feats: list[str] = []
    for c in chunks:
        if re.fullmatch(r"[a-z0-9_\-]+", c):
            feats.append("w:" + c)
            continue
        feats.extend("1:" + ch for ch in c)
        feats.extend("2:" + c[i:i + 2] for i in range(len(c) - 1))
        feats.extend("3:" + c[i:i + 3] for i in range(len(c) - 2))
    for f in feats:
        h = int.from_bytes(hashlib.md5(f.encode("utf-8")).digest()[:4], "little")
        w = 0.5 if f.startswith("1:") else 1.0
        vec[h % LOCAL_DIM] += w if (h >> 31) & 1 else -w
    n = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / n for x in vec]


def _embedding_model() -> str:
    try:
        from .settings import load_settings
        m = str((load_settings().get("ai") or {}).get("embedding_model") or "").strip()
    except Exception:
        m = ""
    return m or os.environ.get("LINGGAN_EMBEDDING_MODEL", "").strip()


def _remote_embed(text: str) -> tuple[list[float], str] | None:
    model = _embedding_model()
    if not model:
        return None
    try:
        import requests
        from .ai import _build_proxies, _resolve_active_ai_config
        cfg = _resolve_active_ai_config()
        if not cfg.get("provider") or not cfg.get("base_url"):
            return None
        proto = cfg.get("protocol")
        proxies = _build_proxies(cfg)
        if proto == "gemini":
            r = requests.post(f"{cfg['base_url']}/models/{model}:embedContent?key={cfg['api_key']}",
                              json={"content": {"parts": [{"text": text[:4000]}]}}, proxies=proxies, timeout=20)
            if r.status_code != 200:
                return None
            v = (r.json().get("embedding") or {}).get("values") or []
        elif proto == "ollama":
            r = requests.post(f"{cfg['base_url']}/api/embeddings", json={"model": model, "prompt": text[:4000]},
                              proxies=proxies, timeout=30)
            if r.status_code != 200:
                return None
            v = r.json().get("embedding") or []
        elif proto == "openai":
            h = {"Content-Type": "application/json"}
            if cfg.get("api_key"):
                h["Authorization"] = f"Bearer {cfg['api_key']}"
            r = requests.post(f"{cfg['base_url']}/embeddings", json={"model": model, "input": text[:4000]},
                              headers=h, proxies=proxies, timeout=20)
            if r.status_code != 200:
                return None
            v = ((r.json().get("data") or [{}])[0]).get("embedding") or []
        else:
            return None
        if not v:
            return None
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v], f"api:{cfg.get('provider')}:{model}"
    except Exception:
        return None


def embed(text: str) -> tuple[list[float], str]:
    r = _remote_embed(text)
    if r:
        return r
    return _local_embed(text), "local-ngram-512"


def _pack(v: list[float]) -> bytes:
    return array("f", v).tobytes()


def _unpack(b: bytes) -> list[float]:
    a = array("f")
    a.frombytes(b)
    return list(a)


def _item_text(it: dict) -> str:
    parts = [it.get("title"), it.get("theme"), it.get("l1"), it.get("l2"), it.get("l3"),
             " ".join(it.get("keywords") or []), " ".join(it.get("tags") or []),
             it.get("editing_technique"), it.get("user_note"), (it.get("prompt") or "")[:400]]
    return " ".join(str(p) for p in parts if p)


def _upsert(conn, key: str, item_id: str, kind: str, target: str, text: str, rating: int) -> None:
    if not (text or "").strip():
        conn.execute("DELETE FROM memory_vectors WHERE key=?", (key,))
        return
    vec, backend = embed(text)
    conn.execute(
        "INSERT OR REPLACE INTO memory_vectors(key,item_id,kind,target,text,rating,dim,backend,vec,updated_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (key, item_id, kind, target, text[:4000], int(rating or 0), len(vec), backend, _pack(vec),
         datetime.now().isoformat(timespec="seconds")),
    )


def _text_of(v) -> str:
    if isinstance(v, dict):
        return str(v.get("text") or "")
    return str(v or "")


def index_item(item: dict) -> None:
    """把一条素材的摘要、复刻提示词和剪辑工作流写入向量记忆（只索引已完成拆解的素材）。"""
    if not item or not item.get("id"):
        return
    db.init_db()
    conn = db.connect()
    try:
        iid = item["id"]
        conn.execute("DELETE FROM memory_vectors WHERE item_id=?", (iid,))
        if (item.get("analysis_status") or "") in db.PENDING_STATUSES:
            conn.commit()
            return
        ratings = item.get("prompt_ratings") or {}
        _upsert(conn, f"{iid}|item", iid, "item", item.get("media_type") or "", _item_text(item), 0)
        if item.get("prompt"):
            _upsert(conn, f"{iid}|base", iid, "recreate", "base", item["prompt"], int(ratings.get("base") or 0))
        for model, v in (item.get("recreate_prompts") or {}).items():
            _upsert(conn, f"{iid}|recreate|{model}", iid, "recreate", model, _text_of(v),
                    int(ratings.get(f"recreate:{model}") or 0))
        for tool, v in (item.get("edit_workflows") or {}).items():
            _upsert(conn, f"{iid}|edit|{tool}", iid, "edit", tool, _text_of(v),
                    int(ratings.get(f"edit:{tool}") or 0))
        conn.commit()
    finally:
        conn.close()


def reindex_all() -> int:
    db.init_db()
    conn = db.connect()
    try:
        conn.execute("DELETE FROM memory_vectors")
        conn.commit()
    finally:
        conn.close()
    n = 0
    for it in db.list_items({}, limit=100000):
        index_item(it)
        n += 1
    return n


def search(text: str, kind: str = "", target: str = "", k: int = 5, min_rating: int | None = None) -> list[dict]:
    """余弦相似度检索；分数 = 相似度 + 0.08 × 评分。只比较同一向量后端生成的向量。"""
    if not (text or "").strip():
        return []
    db.init_db()
    qv, backend = embed(text)
    conn = db.connect()
    try:
        sql = "SELECT key,item_id,kind,target,text,rating,dim,backend,vec FROM memory_vectors WHERE backend=?"
        args: list = [backend]
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        if target:
            sql += " AND target=?"
            args.append(target)
        if min_rating is not None:
            sql += " AND rating>=?"
            args.append(int(min_rating))
        rows = conn.execute(sql, args).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        v = _unpack(r["vec"])
        if len(v) != len(qv):
            continue
        sim = sum(a * b for a, b in zip(qv, v))
        out.append({"key": r["key"], "item_id": r["item_id"], "kind": r["kind"], "target": r["target"],
                    "text": r["text"], "rating": r["rating"], "similarity": round(sim, 4),
                    "score": round(sim + 0.08 * (r["rating"] or 0), 4), "backend": r["backend"]})
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:k]


def similar_examples(query_text: str, kind: str, target: str, k: int = 3) -> list[dict]:
    """给智能体写新提示词/工作流时用的参考案例：优先同模型/同软件、评分不为负的。"""
    hits = search(query_text, kind=kind, target=target, k=k * 3, min_rating=0)
    if len(hits) < k and kind == "recreate":
        hits += [h for h in search(query_text, kind=kind, k=k * 3, min_rating=0) if h not in hits]
    seen, out = set(), []
    for h in hits:
        if h["key"] in seen:
            continue
        seen.add(h["key"])
        out.append({"item_id": h["item_id"], "target": h["target"], "text": h["text"],
                    "rating": h["rating"], "similarity": h["similarity"]})
        if len(out) >= k:
            break
    return out


def status() -> dict:
    db.init_db()
    conn = db.connect()
    try:
        total = conn.execute("SELECT COUNT(*) FROM memory_vectors").fetchone()[0]
        good = conn.execute("SELECT COUNT(*) FROM memory_vectors WHERE rating>0").fetchone()[0]
        backends = [r[0] for r in conn.execute("SELECT DISTINCT backend FROM memory_vectors").fetchall()]
    finally:
        conn.close()
    return {"vectors": total, "rated_good": good, "backends": backends,
            "embedding_model": _embedding_model() or "", "active_backend": embed("测试")[1]}
