"""SQLite + FTS5 全文检索 + 向量记忆表。数据库文件在数据目录里，删库能从 meta.json 重建。"""
import json
import logging
import sqlite3
from pathlib import Path

from .config import ensure_dirs, get_db_path, get_library_dir

logger = logging.getLogger(__name__)

# 结构化 JSON 字段（数据库里存 JSON 字符串，读出来还原成 dict/list）
JSON_FIELDS = ("recreate_prompts", "edit_workflows", "prompt_ratings", "analysis_slots")

FIELDS = [
    "id", "title", "theme", "media_type", "l1", "l2", "l3", "prompt", "prompt_source",
    "source_url", "author", "platform", "keywords", "tags",
    "editing_technique", "voice_tone", "subtitle_style", "sticker_style",
    "creation_mode", "ai_model", "edit_tool", "edit_workflow",
    "duration", "width", "height", "rel_path", "preview_path",
    "frame_start", "frame_middle", "frame_end", "original_path", "created_at",
    # v3：素材来源 / 智能体拆解任务状态 / 按模型与剪辑软件的复刻包
    "source_kind", "analysis_status", "analysis_mode", "analysis_error", "user_note",
    "recreate_prompts", "edit_workflows", "prompt_ratings", "analysis_slots", "updated_at",
    "original_prompt",
]

NEW_TEXT_COLS = ("theme", "creation_mode", "ai_model", "edit_tool", "edit_workflow",
                 "source_kind", "analysis_status", "analysis_mode", "analysis_error", "user_note",
                 "recreate_prompts", "edit_workflows", "prompt_ratings", "analysis_slots", "updated_at",
                 "original_prompt")

# 一层分类改名：旧名 → (新名, 对应素材来源)
L1_RENAMES = {"电商视觉": ("虚实合成", "hybrid"), "视频剪辑": ("实拍剪辑", "real_shot")}

# 未完成智能体拆解的状态（客户展厅不展示）
PENDING_STATUSES = ("queued", "ready", "claimed", "failed")


_INIT_DONE_PATHS: set[str] = set()


def connect() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(str(get_db_path()), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA recursive_triggers=ON")
    return conn


def _ensure_init() -> None:
    db_path = get_db_path()
    key = str(db_path.resolve())
    if key in _INIT_DONE_PATHS and db_path.is_file():
        return
    init_db()


def init_db(force: bool = True) -> None:
    db_path = get_db_path()
    key = str(db_path.resolve())
    if not force and key in _INIT_DONE_PATHS and db_path.is_file():
        return
    conn = connect()
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS items (
            id TEXT PRIMARY KEY, title TEXT, theme TEXT, media_type TEXT, l1 TEXT, l2 TEXT, l3 TEXT,
            prompt TEXT, prompt_source TEXT, source_url TEXT, author TEXT, platform TEXT,
            keywords TEXT, tags TEXT, editing_technique TEXT, voice_tone TEXT,
            subtitle_style TEXT, sticker_style TEXT,
            creation_mode TEXT, ai_model TEXT, edit_tool TEXT, edit_workflow TEXT,
            duration REAL, width INTEGER,
            height INTEGER, rel_path TEXT, preview_path TEXT, frame_start TEXT,
            frame_middle TEXT, frame_end TEXT, original_path TEXT, created_at TEXT
        )""")
        # 老库升级：补齐缺失列，不删数据
        cols = [r[1] for r in conn.execute("PRAGMA table_info(items)").fetchall()]
        for col in NEW_TEXT_COLS:
            if col not in cols:
                conn.execute(f"ALTER TABLE items ADD COLUMN {col} TEXT")
        fts_cols = [r[1] for r in conn.execute("PRAGMA table_info(items_fts)").fetchall()]
        need_fts_rebuild = False
        if fts_cols and "theme" not in fts_cols:
            conn.execute("DROP TRIGGER IF EXISTS items_ai")
            conn.execute("DROP TRIGGER IF EXISTS items_ad")
            conn.execute("DROP TRIGGER IF EXISTS items_au")
            conn.execute("DROP TABLE IF EXISTS items_fts")
            need_fts_rebuild = True
        elif not fts_cols:
            if conn.execute("SELECT 1 FROM items LIMIT 1").fetchone():
                need_fts_rebuild = True
        conn.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
            id UNINDEXED, title, theme, prompt, keywords, tags, author, l1, l2, l3,
            content='items', content_rowid='rowid', tokenize='unicode61'
        )""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS items_ai AFTER INSERT ON items BEGIN
            INSERT INTO items_fts(rowid, id, title, theme, prompt, keywords, tags, author, l1, l2, l3)
            VALUES (new.rowid, new.id, new.title, new.theme, new.prompt, new.keywords, new.tags, new.author, new.l1, new.l2, new.l3);
        END""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS items_ad AFTER DELETE ON items BEGIN
            INSERT INTO items_fts(items_fts, rowid, id, title, theme, prompt, keywords, tags, author, l1, l2, l3)
            VALUES ('delete', old.rowid, old.id, old.title, old.theme, old.prompt, old.keywords, old.tags, old.author, old.l1, old.l2, old.l3);
        END""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS items_au AFTER UPDATE ON items BEGIN
            INSERT INTO items_fts(items_fts, rowid, id, title, theme, prompt, keywords, tags, author, l1, l2, l3)
            VALUES ('delete', old.rowid, old.id, old.title, old.theme, old.prompt, old.keywords, old.tags, old.author, old.l1, old.l2, old.l3);
            INSERT INTO items_fts(rowid, id, title, theme, prompt, keywords, tags, author, l1, l2, l3)
            VALUES (new.rowid, new.id, new.title, new.theme, new.prompt, new.keywords, new.tags, new.author, new.l1, new.l2, new.l3);
        END""")
        if need_fts_rebuild:
            conn.execute("INSERT INTO items_fts(items_fts) VALUES('rebuild')")
        # 一层分类改名：电商视觉 → 虚实合成（老数据平滑迁移）
        migrated = False
        for old_l1, (new_l1, kind) in L1_RENAMES.items():
            if conn.execute("SELECT 1 FROM items WHERE l1=? LIMIT 1", (old_l1,)).fetchone():
                conn.execute("UPDATE items SET l1=?, source_kind=COALESCE(NULLIF(source_kind,''),?) WHERE l1=?",
                             (new_l1, kind, old_l1))
                migrated = True
        if migrated:
            conn.execute("INSERT INTO items_fts(items_fts) VALUES('rebuild')")
        # 向量记忆：每条素材/每条提示词一行，float32 BLOB
        conn.execute("""CREATE TABLE IF NOT EXISTS memory_vectors (
            key TEXT PRIMARY KEY, item_id TEXT, kind TEXT, target TEXT, text TEXT,
            rating INTEGER DEFAULT 0, dim INTEGER, backend TEXT, vec BLOB, updated_at TEXT
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_mem_item ON memory_vectors(item_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_mem_kind ON memory_vectors(kind, target)")
        # 图文向量（Chinese-CLIP）：与文本向量空间不通，单独建表；每张预览图/每个关键帧一行
        conn.execute("""CREATE TABLE IF NOT EXISTS image_vectors (
            key TEXT PRIMARY KEY, item_id TEXT, frame TEXT, src_mtime REAL, dim INTEGER, backend TEXT,
            vec BLOB, updated_at TEXT
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_imgvec_item ON image_vectors(item_id)")
        conn.commit()
        _INIT_DONE_PATHS.add(key)
    finally:
        conn.close()


def _row_to_dict(row) -> dict:
    if row is None:
        return {}
    d = dict(row)
    for k in ("keywords", "tags"):
        v = d.get(k) or ""
        d[k] = [x for x in v.split(",") if x] if isinstance(v, str) else v
    for k in JSON_FIELDS:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            try:
                d[k] = json.loads(v)
            except Exception:
                d[k] = {}
        elif not isinstance(v, (dict, list)):
            d[k] = {}
    return d


def _list_to_str(v) -> str:
    if isinstance(v, (list, tuple)):
        return ",".join(str(x).strip() for x in v if str(x).strip())
    return str(v or "")


def upsert_item(item: dict) -> dict:
    _ensure_init()
    conn = connect()
    try:
        data = {k: item.get(k, "") for k in FIELDS}
        if data.get("l1") in L1_RENAMES:
            data["l1"] = L1_RENAMES[data["l1"]][0]
        data["keywords"] = _list_to_str(item.get("keywords", []))
        data["tags"] = _list_to_str(item.get("tags", []))
        for k in JSON_FIELDS:
            v = item.get(k)
            data[k] = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v or "")
        for k in ("duration",):
            try:
                data[k] = float(data[k] or 0)
            except Exception:
                data[k] = 0
        for k in ("width", "height"):
            try:
                data[k] = int(data[k] or 0)
            except Exception:
                data[k] = 0
        cols = ", ".join(FIELDS)
        placeholders = ", ".join("?" for _ in FIELDS)
        conn.execute(
            f"INSERT OR REPLACE INTO items ({cols}) VALUES ({placeholders})",
            [data[k] for k in FIELDS],
        )
        conn.commit()
        return get_item(data["id"])
    finally:
        conn.close()


def delete_item(item_id: str) -> bool:
    _ensure_init()
    conn = connect()
    try:
        cur = conn.execute("DELETE FROM items WHERE id=?", (item_id,))
        conn.execute("DELETE FROM memory_vectors WHERE item_id=?", (item_id,))
        conn.execute("DELETE FROM image_vectors WHERE item_id=?", (item_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def get_item(item_id: str) -> dict:
    _ensure_init()
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return _row_to_dict(row)
    finally:
        conn.close()


def get_items(ids: list[str]) -> list[dict]:
    clean = [str(i) for i in (ids or []) if str(i)]
    if not clean:
        return []
    _ensure_init()
    conn = connect()
    try:
        ph = ",".join("?" for _ in clean)
        rows = conn.execute(f"SELECT * FROM items WHERE id IN ({ph})", clean).fetchall()
        by_id = {r["id"]: _row_to_dict(r) for r in rows}
        return [by_id[i] for i in clean if i in by_id]
    finally:
        conn.close()


def count_items(only_done: bool = False) -> int:
    _ensure_init()
    conn = connect()
    try:
        if only_done:
            ph = ",".join("?" for _ in PENDING_STATUSES)
            return conn.execute(
                f"SELECT COUNT(*) FROM items WHERE COALESCE(analysis_status,'') NOT IN ({ph})", PENDING_STATUSES
            ).fetchone()[0]
        return conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    finally:
        conn.close()


def _split_terms(q: str) -> list[str]:
    """把检索词拆成若干独立词；对没有分隔符、又比较长的中文短语（比如用户直接粘贴的一整句
    "水果店砂糖橘快剪新中式"）额外切出首尾子串，提升 LIKE 命中召回——因为 SQLite FTS5 的
    unicode61 分词器会把连续的 CJK 字符当成一个不可再分的 token，这类子串在它上面搜不到，
    真正兜底中文检索的是后面的 LIKE，这里只是让 LIKE 也能命中长语里的局部短语。"""
    import re
    terms = [t for t in re.split(r"[\s,，、;；]+", q or "") if t]
    terms = list(dict.fromkeys(terms))
    extra: list[str] = []
    for t in terms:
        if len(t) > 6 and re.fullmatch(r"[\u4e00-\u9fff]+", t):
            for part in (t[:4], t[-4:]):
                if part and part not in terms and part not in extra:
                    extra.append(part)
    return (terms + extra)[:16]


# 字段权重：标题/主题/关键词命中比正文更能代表“这就是用户要找的素材”，命中数再按权重累加，
# 比“只数命中了几个词”更贴近常见全文检索的字段加权排序思路。
_FIELD_WEIGHTS = (
    ("title", 5), ("theme", 3), ("keywords", 3), ("tags", 3),
    ("l2", 2), ("l3", 2), ("author", 2), ("prompt", 1), ("user_note", 1), ("original_prompt", 1),
)


def relevance_score(it: dict, terms: list[str]) -> float:
    """按字段加权累加关键词命中：标题/主题/关键词权重最高，正文/备注权重最低。"""
    if not terms:
        return 0.0
    score = 0.0
    for field, weight in _FIELD_WEIGHTS:
        v = it.get(field)
        blob = " ".join(v) if isinstance(v, (list, tuple)) else str(v or "")
        if not blob:
            continue
        score += weight * sum(1 for t in terms if t in blob)
    return score


def list_items(filters: dict | None = None, limit: int = 100) -> list[dict]:
    """筛选 + 全文检索。

    filters: media_type/l1/l2/l3/creation_mode/source_kind 精确匹配；
             q 多词检索（FTS5 命中 ∪ 每个词 LIKE 命中，中文短语也能搜到）；
             status: 'done'（默认给客户用，只看已拆解完成）/ 'pending'（待智能体处理）/ 'all'。
    """
    _ensure_init()
    filters = filters or {}
    conn = connect()
    try:
        sql = "SELECT * FROM items WHERE 1=1"
        args: list = []
        if filters.get("l1") in L1_RENAMES:
            filters = {**filters, "l1": L1_RENAMES[filters["l1"]][0]}
        for key in ("media_type", "l1", "l2", "l3", "creation_mode", "ai_model", "edit_tool", "source_kind"):
            if filters.get(key):
                sql += f" AND {key}=?"
                args.append(filters[key])
        status = (filters.get("status") or "all").lower()
        ph = ",".join("?" for _ in PENDING_STATUSES)
        if status == "done":
            sql += f" AND COALESCE(analysis_status,'') NOT IN ({ph})"
            args.extend(PENDING_STATUSES)
        elif status == "pending":
            sql += f" AND COALESCE(analysis_status,'') IN ({ph})"
            args.extend(PENDING_STATUSES)
        q = (filters.get("q") or "").strip()
        if q:
            terms = _split_terms(q)
            fts_ids: list[str] = []
            if terms:
                fts_q = " OR ".join('"' + t.replace('"', "") + '"' for t in terms)
                try:
                    rows = conn.execute(
                        "SELECT id FROM items_fts WHERE items_fts MATCH ? LIMIT 500", (fts_q,)
                    ).fetchall()
                    fts_ids = [r[0] for r in rows]
                except Exception:
                    fts_ids = []
            ors = []
            like_fields = ("title", "theme", "prompt", "original_prompt", "keywords", "tags", "author", "user_note", "l2", "l3")
            for t in terms or [q]:
                like = f"%{t}%"
                ors.append("(" + " OR ".join(f"{f} LIKE ?" for f in like_fields) + ")")
                args.extend([like] * len(like_fields))
            if fts_ids:
                ors.append("id IN (" + ",".join("?" for _ in fts_ids) + ")")
                args.extend(fts_ids)
            sql += " AND (" + " OR ".join(ors) + ")"
        lim = int(limit or 100)
        fetch_lim = max(lim * 4, 200) if q else lim
        sql += " ORDER BY created_at DESC LIMIT ?"
        args.append(fetch_lim)
        rows = conn.execute(sql, args).fetchall()
        items = [_row_to_dict(r) for r in rows]
        if q and len(items) > 1:
            # 命中词越多越靠前
            score_terms = _split_terms(q) or [q]

            def score(it: dict) -> float:
                return relevance_score(it, score_terms)
            items.sort(key=score, reverse=True)
        return items[:lim]
    finally:
        conn.close()


def rebuild_index() -> dict:
    """从 data/library 下所有 meta.json 重建数据库。返回重建条数。"""
    init_db()
    conn = connect()
    try:
        conn.execute("DELETE FROM items")
        conn.execute("DELETE FROM items_fts")
        conn.commit()
    finally:
        conn.close()
    count = 0
    lib_dir = get_library_dir()
    if lib_dir.exists():
        for meta_path in sorted(lib_dir.rglob("meta.json")):
            try:
                with open(meta_path, encoding="utf-8") as f:
                    item = json.load(f)
                if item.get("id"):
                    upsert_item(item)
                    count += 1
            except Exception:
                continue
    try:
        from .vector_memory import reindex_all
        reindex_all()
    except Exception:
        logger.exception('rebuild_index: 重建向量索引失败，索引表仍保持重建前状态')
        pass
    return {"rebuilt": count}
