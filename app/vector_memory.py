"""向量记忆：两套互不相通的向量空间，分开存。

1. 文本向量（memory_vectors 表）：素材摘要（标题/标签/主题/简介/字幕）、各模型复刻提示词、各软件剪辑工作流。
   优先级：设置里的“文本向量服务”（OpenAI 兼容 /v1/embeddings，如 OECT bge-small-zh-v1.5，512 维）
   → AI 服务商的 embedding 模型（ai.embedding_model）→ 本地 n-gram 哈希向量（零依赖兜底）。
   单条上限约 512 token：长文本先切段逐段调用，再取平均并归一化。
2. 图文向量（image_vectors 表）：Chinese-CLIP 服务（/embed/text、/embed/image，512 维归一化，图文同空间），
   为每条素材的预览图 / 前中尾 3 帧建向量，支持以文搜图、以图搜图、找相似画面。
   视频不永久保存，所以只对保留下来的 3 帧建向量。图片接口是 CPU 推理，后台单线程排队、逐张调用，不并发压机器。

只比较同一个向量后端生成的向量；切换服务后在设置里点“重建向量索引”（或保存配置时自动后台重建）。
"""
from __future__ import annotations

import base64
import hashlib
import io
import math
import os
import queue
import re
import threading
import time
from array import array
from datetime import datetime
from pathlib import Path

from . import db

LOCAL_DIM = 512
_TOKEN_SPLIT = re.compile(r"[\s,，。！？；：、/|()（）【】\[\]{}\"'“”‘’]+")
TEXT_CHUNK_CHARS = 400          # bge-small-zh 单条 512 token，中文约 1 字 1 token，留余量
CLIP_TEXT_BATCH = 64
_DOWN: dict[str, float] = {}     # 服务暂时不可用的标记：url -> 恢复检测时间
_DOWN_SECONDS = 60


# ---------------- 配置 ----------------

def vector_cfg() -> dict:
    try:
        from .settings import load_settings
        st = dict(load_settings().get("vector") or {})
    except Exception:
        st = {}
    env = os.environ
    return {
        "text_url": (st.get("text_url") or env.get("LINGGAN_TEXT_EMBED_URL", "")).strip(),
        "text_model": (st.get("text_model") or env.get("LINGGAN_TEXT_EMBED_MODEL", "") or "bge-small-zh-v1.5").strip(),
        "clip_url": (st.get("clip_url") or env.get("LINGGAN_CLIP_URL", "")).strip().rstrip("/"),
        "timeout": float(st.get("timeout") or env.get("LINGGAN_EMBED_TIMEOUT", "") or 10),
        "image_enabled": bool(st.get("image_enabled", True)),
    }


def _is_down(url: str) -> bool:
    t = _DOWN.get(url)
    return bool(t and time.time() < t)


def _mark_down(url: str) -> None:
    _DOWN[url] = time.time() + _DOWN_SECONDS


def _mark_up(url: str) -> None:
    _DOWN.pop(url, None)


def _post(url: str, timeout: float, **kw):
    import requests
    return requests.post(url, timeout=(3, timeout), proxies={"http": None, "https": None}, **kw)


def _get(url: str, timeout: float):
    import requests
    return requests.get(url, timeout=(3, timeout), proxies={"http": None, "https": None})


def _norm(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _find_vectors(obj) -> list[list[float]]:
    """兼容多种返回格式：{data:[{embedding}]} / {embedding} / {embeddings:[...]} / {vector(s)} / 直接数组。"""
    def is_vec(x):
        return isinstance(x, list) and x and all(isinstance(t, (int, float)) for t in x[:8])
    if is_vec(obj):
        return [obj]
    if isinstance(obj, list) and obj and all(is_vec(x) for x in obj):
        return obj
    if isinstance(obj, list) and obj and isinstance(obj[0], dict):
        out = []
        for x in obj:
            out += _find_vectors(x)
        return out
    if isinstance(obj, dict):
        for k in ("data", "embeddings", "vectors", "embedding", "vector", "result", "results"):
            if k in obj:
                got = _find_vectors(obj[k])
                if got:
                    return got
    return []


# ---------------- 文本向量 ----------------

def _local_embed(text: str) -> list[float]:
    vec = [0.0] * LOCAL_DIM
    t = (text or "").lower()
    feats: list[str] = []
    for c in [c for c in _TOKEN_SPLIT.split(t) if c]:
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
    return _norm(vec)


def chunk_text(text: str, size: int = TEXT_CHUNK_CHARS) -> list[str]:
    """按句切段，每段不超过 size 字符（长文本逐段向量化）。"""
    text = (text or "").strip()
    if len(text) <= size:
        return [text] if text else []
    parts = re.split(r"(?<=[。！？!?；;\n])", text)
    chunks, cur = [], ""
    for p in parts:
        while len(p) > size:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(p[:size])
            p = p[size:]
        if len(cur) + len(p) > size:
            chunks.append(cur)
            cur = p
        else:
            cur += p
    if cur.strip():
        chunks.append(cur)
    return [c for c in chunks if c.strip()][:16]


def _service_text_embed(text: str) -> tuple[list[float], str] | None:
    cfg = vector_cfg()
    url = cfg["text_url"]
    if not url or _is_down(url):
        return None
    vecs, weights = [], []
    try:
        for ch in chunk_text(text):
            r = _post(url, cfg["timeout"], json={"model": cfg["text_model"], "input": ch})
            if r.status_code != 200:
                _mark_down(url)
                return None
            got = _find_vectors(r.json())
            if not got:
                _mark_down(url)
                return None
            vecs.append(got[0])
            weights.append(len(ch))
    except Exception:
        _mark_down(url)
        return None
    if not vecs:
        return None
    _mark_up(url)
    dim = len(vecs[0])
    avg = [sum(v[i] * w for v, w in zip(vecs, weights)) for i in range(dim)]
    return _norm(avg), f"svc:{cfg['text_model']}:{dim}"


def _provider_text_embed(text: str) -> tuple[list[float], str] | None:
    try:
        from .settings import load_settings
        model = str((load_settings().get("ai") or {}).get("embedding_model") or "").strip()
    except Exception:
        model = ""
    model = model or os.environ.get("LINGGAN_EMBEDDING_MODEL", "").strip()
    if not model:
        return None
    try:
        import requests
        from .ai import _build_proxies, _resolve_active_ai_config
        cfg = _resolve_active_ai_config()
        if not cfg.get("provider") or not cfg.get("base_url"):
            return None
        proto, proxies = cfg.get("protocol"), _build_proxies(cfg)
        if proto == "gemini":
            r = requests.post(f"{cfg['base_url']}/models/{model}:embedContent",
                              headers={"x-goog-api-key": cfg["api_key"]},
                              json={"content": {"parts": [{"text": text[:4000]}]}}, proxies=proxies, timeout=20)
        elif proto == "ollama":
            r = requests.post(f"{cfg['base_url']}/api/embeddings", json={"model": model, "prompt": text[:4000]},
                              proxies=proxies, timeout=30)
        elif proto == "openai":
            h = {"Content-Type": "application/json"}
            if cfg.get("api_key"):
                h["Authorization"] = f"Bearer {cfg['api_key']}"
            r = requests.post(f"{cfg['base_url']}/embeddings", json={"model": model, "input": text[:4000]},
                              headers=h, proxies=proxies, timeout=20)
        else:
            return None
        if r.status_code != 200:
            return None
        got = _find_vectors(r.json())
        if not got:
            return None
        return _norm(got[0]), f"api:{cfg.get('provider')}:{model}"
    except Exception:
        return None


def embed(text: str) -> tuple[list[float], str]:
    return _service_text_embed(text) or _provider_text_embed(text) or (_local_embed(text), "local-ngram-512")


def active_text_backend() -> str:
    cfg = vector_cfg()
    if cfg["text_url"] and not _is_down(cfg["text_url"]):
        r = _service_text_embed("测试")
        if r:
            return r[1]
    r = _provider_text_embed("测试")
    return r[1] if r else "local-ngram-512"


# ---------------- 图文向量（Chinese-CLIP） ----------------

_CLIP_LOCK = threading.Lock()   # 图片接口 CPU 推理：任何时刻只发一个请求


def clip_backend() -> str:
    return "clip:" + hashlib.md5(vector_cfg()["clip_url"].encode()).hexdigest()[:6] + ":512"


def clip_available() -> bool:
    url = vector_cfg()["clip_url"]
    return bool(url) and not _is_down(url)


def clip_embed_texts(texts: list[str]) -> list[list[float]] | None:
    cfg = vector_cfg()
    url = cfg["clip_url"]
    if not url or _is_down(url) or not texts:
        return None
    out: list[list[float]] = []
    try:
        for i in range(0, len(texts), CLIP_TEXT_BATCH):
            batch = [t[:200] for t in texts[i:i + CLIP_TEXT_BATCH]]
            body = {"text": batch[0]} if len(batch) == 1 else {"texts": batch}
            r = _post(f"{url}/embed/text", cfg["timeout"], json=body)
            if r.status_code != 200:
                _mark_down(url)
                return None
            got = _find_vectors(r.json())
            if len(got) != len(batch):
                return None
            out += [_norm(v) for v in got]
    except Exception:
        _mark_down(url)
        return None
    _mark_up(url)
    return out


def _image_b64(src) -> str:
    """缩到长边 448 再传（CLIP 输入 224），减小传输与服务端解码开销。"""
    from PIL import Image
    if isinstance(src, (bytes, bytearray)):
        im = Image.open(io.BytesIO(src))
    else:
        im = Image.open(src)
    with im:
        im2 = im.convert("RGB")
        im2.thumbnail((448, 448))
        buf = io.BytesIO()
        im2.save(buf, "JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode()


def clip_embed_image(src, for_query: bool = False) -> list[float] | None:
    """for_query=True：以图搜图的查询图。image_enabled 只控制“入库时是否给素材建图片向量”，不能挡住搜索。"""
    cfg = vector_cfg()
    url = cfg["clip_url"]
    if not url or _is_down(url) or (not cfg["image_enabled"] and not for_query):
        return None
    try:
        b64 = _image_b64(src)
    except Exception:
        return None
    with _CLIP_LOCK:
        try:
            r = _post(f"{url}/embed/image", max(cfg["timeout"], 30), json={"image_base64": b64})
            if r.status_code != 200:
                _mark_down(url)
                return None
            got = _find_vectors(r.json())
        except Exception:
            _mark_down(url)
            return None
    if not got:
        return None
    _mark_up(url)
    return _norm(got[0])


# ---------------- 存取 ----------------

def _pack(v: list[float]) -> bytes:
    return array("f", v).tobytes()


def _unpack(b: bytes) -> list[float]:
    a = array("f")
    a.frombytes(b)
    return list(a)


def _item_text(it: dict) -> str:
    sl = it.get("analysis_slots") if isinstance(it.get("analysis_slots"), dict) else {}
    parts = [it.get("title"), it.get("theme"), it.get("l1"), it.get("l2"), it.get("l3"),
             " ".join(it.get("keywords") or []), " ".join(it.get("tags") or []),
             it.get("editing_technique"), it.get("voice_tone"), it.get("subtitle_style"),
             it.get("user_note"), sl.get("hook_formula"), (it.get("prompt") or "")[:600]]
    return " ".join(str(p) for p in parts if p)


def _upsert(conn, key, item_id, kind, target, text, rating):
    if not (text or "").strip():
        conn.execute("DELETE FROM memory_vectors WHERE key=?", (key,))
        return
    vec, backend = embed(text)
    conn.execute(
        "INSERT OR REPLACE INTO memory_vectors(key,item_id,kind,target,text,rating,dim,backend,vec,updated_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (key, item_id, kind, target, text[:4000], int(rating or 0), len(vec), backend, _pack(vec),
         datetime.now().isoformat(timespec="seconds")))


def _text_of(v) -> str:
    return str(v.get("text") or "") if isinstance(v, dict) else str(v or "")


def _frames_of(it: dict) -> list[tuple[str, str]]:
    if it.get("media_type") == "video":
        keys = [("start", it.get("frame_start")), ("middle", it.get("frame_middle")), ("end", it.get("frame_end"))]
        out = [(k, p) for k, p in keys if p]
        if not out and it.get("preview_path"):
            out = [("middle", it["preview_path"])]
        return out
    return [("image", it.get("preview_path") or it.get("original_path"))] if (it.get("preview_path") or it.get("original_path")) else []


def index_item(item: dict, enqueue_img: bool = True) -> None:
    """文本向量同步写入；图片向量放进后台队列（CLIP 是 CPU 推理，约 1 秒/张）。只索引已完成拆解的素材。"""
    if not item or not item.get("id"):
        return
    db.init_db()
    conn = db.connect()
    try:
        iid = item["id"]
        conn.execute("DELETE FROM memory_vectors WHERE item_id=?", (iid,))
        if (item.get("analysis_status") or "") in db.PENDING_STATUSES:
            conn.execute("DELETE FROM image_vectors WHERE item_id=?", (iid,))
            conn.commit()
            return
        ratings = item.get("prompt_ratings") or {}
        _upsert(conn, f"{iid}|item", iid, "item", item.get("media_type") or "", _item_text(item), 0)
        if item.get("prompt"):
            _upsert(conn, f"{iid}|base", iid, "recreate", "base", item["prompt"], int(ratings.get("base") or 0))
        for model, v in (item.get("recreate_prompts") or {}).items():
            _upsert(conn, f"{iid}|recreate|{model}", iid, "recreate", model, _text_of(v), int(ratings.get(f"recreate:{model}") or 0))
        for tool, v in (item.get("edit_workflows") or {}).items():
            _upsert(conn, f"{iid}|edit|{tool}", iid, "edit", tool, _text_of(v), int(ratings.get(f"edit:{tool}") or 0))
        conn.commit()
    finally:
        conn.close()
    vcfg = vector_cfg()
    if vcfg.get("clip_url") and vcfg.get("image_enabled", True) and enqueue_img:
        enqueue_images(item["id"])


# ---- 图片向量后台队列 ----
_IMG_Q: "queue.Queue[str]" = queue.Queue()
_IMG_LOCK = threading.Lock()
_IMG_PENDING: set[str] = set()
_IMG_WORKER = {"started": False, "done": 0, "failed": 0, "last_error": ""}


def enqueue_images(item_id: str) -> None:
    with _IMG_LOCK:
        if item_id in _IMG_PENDING:
            return
        _IMG_PENDING.add(item_id)
        _IMG_Q.put(item_id)
    _ensure_worker()


def _ensure_worker() -> None:
    with _IMG_LOCK:
        if _IMG_WORKER["started"]:
            return
        _IMG_WORKER["started"] = True
    threading.Thread(target=_worker_loop, daemon=True, name="linggan-clip-indexer").start()


def _worker_loop() -> None:
    while True:
        iid = _IMG_Q.get()
        with _IMG_LOCK:
            _IMG_PENDING.discard(iid)
        try:
            index_item_images(iid)
        except Exception as e:
            with _IMG_LOCK:
                _IMG_WORKER["failed"] += 1
                _IMG_WORKER["last_error"] = str(e)[:200]


def index_item_images(item_id: str) -> int:
    it = db.get_item(item_id)
    if not it or (it.get("analysis_status") or "") in db.PENDING_STATUSES or not clip_available():
        return 0
    from .config import get_data_dir
    backend = clip_backend()
    n = 0
    conn = db.connect()
    try:
        existing = {r["key"]: (r["src_mtime"], r["backend"]) for r in conn.execute(
            "SELECT key, src_mtime, backend FROM image_vectors WHERE item_id=?", (item_id,)).fetchall()}
    finally:
        conn.close()
    keep = set()
    for frame, rel in _frames_of(it):
        p = Path(get_data_dir()) / rel
        if not p.is_file():
            continue
        key = f"{item_id}|{frame}"
        keep.add(key)
        mt = p.stat().st_mtime
        if existing.get(key) == (mt, backend):
            continue
        vec = clip_embed_image(p)
        if not vec:
            _IMG_WORKER["failed"] += 1
            continue
        conn = db.connect()
        try:
            conn.execute("INSERT OR REPLACE INTO image_vectors(key,item_id,frame,src_mtime,dim,backend,vec,updated_at)"
                         " VALUES(?,?,?,?,?,?,?,?)",
                         (key, item_id, frame, mt, len(vec), backend, _pack(vec), datetime.now().isoformat(timespec="seconds")))
            conn.commit()
        finally:
            conn.close()
        n += 1
        _IMG_WORKER["done"] += 1
    conn = db.connect()
    try:
        for k in set(existing) - keep:
            conn.execute("DELETE FROM image_vectors WHERE key=?", (k,))
        conn.commit()
    finally:
        conn.close()
    return n


def reindex_all(images: bool = True) -> int:
    db.init_db()
    conn = db.connect()
    try:
        conn.execute("DELETE FROM memory_vectors")
        if images:
            conn.execute("DELETE FROM image_vectors")
        conn.commit()
    finally:
        conn.close()
    n = 0
    for it in db.list_items({}, limit=100000):
        index_item(it, enqueue_img=images)
        n += 1
    return n


_REINDEX_LOCK = threading.Lock()
_REINDEX = {"running": False, "started_at": "", "indexed": 0}


def reindex_in_background(images: bool = True) -> dict:
    with _REINDEX_LOCK:
        if _REINDEX["running"]:
            return dict(_REINDEX)
        _REINDEX.update({"running": True, "started_at": datetime.now().isoformat(timespec="seconds"), "indexed": 0})

    def run():
        try:
            cnt = reindex_all(images=images)
            with _REINDEX_LOCK:
                _REINDEX["indexed"] = cnt
        finally:
            with _REINDEX_LOCK:
                _REINDEX["running"] = False
    threading.Thread(target=run, daemon=True, name="linggan-reindex").start()
    return dict(_REINDEX)


def ensure_backend_consistency() -> None:
    """启动时检查：已有文本向量的后端和当前可用后端不一致（比如刚接上 OECT 服务）→ 后台重建。"""
    try:
        conn = db.connect()
        try:
            rows = conn.execute("SELECT backend, COUNT(*) c FROM memory_vectors GROUP BY backend").fetchall()
        finally:
            conn.close()
        if not rows:
            return
        cur = active_text_backend()
        if any(r["backend"] != cur for r in rows):
            reindex_in_background(images=False)
        if vector_cfg()["clip_url"] and clip_available():
            for it in db.list_items({"status": "done"}, limit=100000):
                enqueue_images(it["id"])
    except Exception:
        pass


# ---------------- 检索 ----------------

def _cos(a, b):
    return sum(x * y for x, y in zip(a, b))


def search(text: str, kind: str = "", target: str = "", k: int = 5, min_rating: int | None = None) -> list[dict]:
    """文本向量余弦检索；分数 = 相似度 + 0.08 × 评分。只比较同一向量后端生成的向量。"""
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
        sim = _cos(qv, v)
        out.append({"key": r["key"], "item_id": r["item_id"], "kind": r["kind"], "target": r["target"],
                    "text": r["text"], "rating": r["rating"], "similarity": round(sim, 4),
                    "score": round(sim + 0.08 * (r["rating"] or 0), 4), "backend": r["backend"]})
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:k]


def _image_rank(qv: list[float], k: int, exclude: str = "") -> list[dict]:
    conn = db.connect()
    try:
        rows = conn.execute("SELECT item_id, frame, vec FROM image_vectors WHERE backend=?", (clip_backend(),)).fetchall()
    finally:
        conn.close()
    best: dict[str, dict] = {}
    for r in rows:
        if r["item_id"] == exclude:
            continue
        v = _unpack(r["vec"])
        if len(v) != len(qv):
            continue
        sim = _cos(qv, v)
        cur = best.get(r["item_id"])
        if not cur or sim > cur["similarity"]:
            best[r["item_id"]] = {"item_id": r["item_id"], "frame": r["frame"], "similarity": round(sim, 4)}
    return sorted(best.values(), key=lambda x: x["similarity"], reverse=True)[:k]


def search_images_by_text(text: str, k: int = 12) -> list[dict]:
    """以文搜图：CLIP 文本向量 vs 素材画面向量（按素材取最相似的那一帧）。"""
    vs = clip_embed_texts([text]) if (text or "").strip() else None
    return _image_rank(vs[0], k) if vs else []


def search_images_by_image(src, k: int = 12, exclude_item: str = "") -> list[dict]:
    """以图搜图：上传图片（字节或路径）→ 相似画面。"""
    v = clip_embed_image(src, for_query=True)
    return _image_rank(v, k, exclude=exclude_item) if v else []


def image_index_count() -> int:
    """当前图文向量服务下已建好画面向量的素材数（0 = 以图搜图必然搜不到，需要重建索引）。"""
    conn = db.connect()
    try:
        return int(conn.execute("SELECT COUNT(DISTINCT item_id) FROM image_vectors WHERE backend=?",
                                (clip_backend(),)).fetchone()[0])
    except Exception:
        return 0
    finally:
        conn.close()


def similar_items(item_id: str, k: int = 8) -> list[dict]:
    """找相似画面：用该素材已存的画面向量（视频取中间帧），没有就现算。"""
    conn = db.connect()
    try:
        rows = conn.execute("SELECT frame, vec FROM image_vectors WHERE item_id=? AND backend=?",
                            (item_id, clip_backend())).fetchall()
    finally:
        conn.close()
    if rows:
        pick = next((r for r in rows if r["frame"] in ("middle", "image")), rows[0])
        return _image_rank(_unpack(pick["vec"]), k, exclude=item_id)
    it = db.get_item(item_id)
    if not it:
        return []
    from .config import get_data_dir
    fr = _frames_of(it)
    if not fr:
        return []
    return search_images_by_image(Path(get_data_dir()) / fr[len(fr) // 2][1], k, exclude_item=item_id)


def similar_examples(query_text: str, kind: str, target: str, k: int = 3) -> list[dict]:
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


# ---------------- 状态 / 测试 ----------------

def test_services(override: dict | None = None) -> dict:
    cfg = {**vector_cfg(), **{k: v for k, v in (override or {}).items() if v not in (None, "")}}
    out = {"ok": True}
    if cfg.get("text_url"):
        t0 = time.time()
        try:
            r = _post(cfg["text_url"], float(cfg.get("timeout") or 10),
                      json={"model": cfg.get("text_model") or "bge-small-zh-v1.5", "input": "水果店砂糖橘快剪"})
            got = _find_vectors(r.json()) if r.status_code == 200 else []
            out["text"] = {"ok": bool(got), "dim": len(got[0]) if got else 0, "http": r.status_code,
                           "ms": int((time.time() - t0) * 1000)}
        except Exception as e:
            out["text"] = {"ok": False, "error": str(e)[:200]}
        out["ok"] = out["ok"] and out["text"]["ok"]
    if cfg.get("clip_url"):
        base = str(cfg["clip_url"]).rstrip("/")
        res = {}
        try:
            h = _get(f"{base}/health", float(cfg.get("timeout") or 10))
            res["health"] = h.status_code
        except Exception as e:
            res["health_error"] = str(e)[:160]
        t0 = time.time()
        try:
            r = _post(f"{base}/embed/text", float(cfg.get("timeout") or 10), json={"text": "一只猫"})
            got = _find_vectors(r.json()) if r.status_code == 200 else []
            res.update({"ok": bool(got), "dim": len(got[0]) if got else 0, "ms": int((time.time() - t0) * 1000)})
        except Exception as e:
            res.update({"ok": False, "error": str(e)[:200]})
        out["clip"] = res
        out["ok"] = out["ok"] and res.get("ok", False)
    if not cfg.get("text_url") and not cfg.get("clip_url"):
        return {"ok": False, "error": "请先填写文本向量服务或图文向量服务地址"}
    return out


def status() -> dict:
    db.init_db()
    conn = db.connect()
    try:
        total = conn.execute("SELECT COUNT(*) FROM memory_vectors").fetchone()[0]
        good = conn.execute("SELECT COUNT(*) FROM memory_vectors WHERE rating>0").fetchone()[0]
        backends = [r[0] for r in conn.execute("SELECT DISTINCT backend FROM memory_vectors").fetchall()]
        imgs = conn.execute("SELECT COUNT(*) FROM image_vectors").fetchone()[0]
        img_items = conn.execute("SELECT COUNT(DISTINCT item_id) FROM image_vectors").fetchone()[0]
    finally:
        conn.close()
    cfg = vector_cfg()
    return {"vectors": total, "rated_good": good, "backends": backends, "active_backend": active_text_backend(),
            "image_vectors": imgs, "image_items": img_items, "clip_configured": bool(cfg["clip_url"]),
            "clip_available": clip_available(), "image_queue": _IMG_Q.qsize(), "image_worker": dict(_IMG_WORKER),
            "reindex": dict(_REINDEX), "config": cfg}
