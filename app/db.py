"""SQLite + FTS5 全文检索。数据库文件在数据目录里，删库能从 meta.json 重建。"""
import json
import sqlite3
from pathlib import Path

from .config import DB_PATH, LIBRARY_DIR, ensure_dirs

FIELDS = [
    "id", "title", "media_type", "l1", "l2", "l3", "prompt", "prompt_source",
    "source_url", "author", "platform", "keywords", "tags",
    "editing_technique", "voice_tone", "subtitle_style", "sticker_style",
    "creation_mode", "ai_model", "edit_tool", "edit_workflow",
    "duration", "width", "height", "rel_path", "preview_path",
    "frame_start", "frame_middle", "frame_end", "original_path", "created_at",
]

def connect() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn

def init_db() -> None:
    conn = connect()
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS items (
            id TEXT PRIMARY KEY, title TEXT, media_type TEXT, l1 TEXT, l2 TEXT, l3 TEXT,
            prompt TEXT, prompt_source TEXT, source_url TEXT, author TEXT, platform TEXT,
            keywords TEXT, tags TEXT, editing_technique TEXT, voice_tone TEXT,
            subtitle_style TEXT, sticker_style TEXT,
            creation_mode TEXT, ai_model TEXT, edit_tool TEXT, edit_workflow TEXT,
            duration REAL, width INTEGER,
            height INTEGER, rel_path TEXT, preview_path TEXT, frame_start TEXT,
            frame_middle TEXT, frame_end TEXT, original_path TEXT, created_at TEXT
        )""")
        # 老库升级：已有的 linggan.db 没有创作方案这 4 列就补上，不删数据
        cols = [r[1] for r in conn.execute("PRAGMA table_info(items)").fetchall()]
        for col in ("creation_mode", "ai_model", "edit_tool", "edit_workflow"):
            if col not in cols:
                conn.execute(f"ALTER TABLE items ADD COLUMN {col} TEXT")
        # FTS5 全文表：标题、提示词、关键词、标签、作者、分类
        conn.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
            id UNINDEXED, title, prompt, keywords, tags, author, l1, l2, l3,
            content='items', content_rowid='rowid', tokenize='unicode61'
        )""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS items_ai AFTER INSERT ON items BEGIN
            INSERT INTO items_fts(rowid, id, title, prompt, keywords, tags, author, l1, l2, l3)
            VALUES (new.rowid, new.id, new.title, new.prompt, new.keywords, new.tags, new.author, new.l1, new.l2, new.l3);
        END""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS items_ad AFTER DELETE ON items BEGIN
            INSERT INTO items_fts(items_fts, rowid, id, title, prompt, keywords, tags, author, l1, l2, l3)
            VALUES ('delete', old.rowid, old.id, old.title, old.prompt, old.keywords, old.tags, old.author, old.l1, old.l2, old.l3);
        END""")
        conn.commit()
    finally:
        conn.close()

def _row_to_dict(row) -> dict:
    if row is None:
        return {}
    d = dict(row)
    for k in ("keywords", "tags"):
        v = d.get(k) or ""
        d[k] = [x for x in v.split(",") if x] if isinstance(v, str) else v
    return d

def _list_to_str(v) -> str:
    if isinstance(v, (list, tuple)):
        return ",".join(str(x) for x in v)
    return str(v or "")

def upsert_item(item: dict) -> dict:
    init_db()
    conn = connect()
    try:
        data = {k: item.get(k, "") for k in FIELDS}
        data["keywords"] = _list_to_str(item.get("keywords", []))
        data["tags"] = _list_to_str(item.get("tags", []))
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

def get_item(item_id: str) -> dict:
    init_db()
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return _row_to_dict(row)
    finally:
        conn.close()

def count_items() -> int:
    init_db()
    conn = connect()
    try:
        return conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    finally:
        conn.close()

def list_items(filters: dict | None = None, limit: int = 100) -> list[dict]:
    init_db()
    filters = filters or {}
    conn = connect()
    try:
        sql = "SELECT * FROM items WHERE 1=1"
        args: list = []
        for key in ("media_type", "l1", "l2", "l3", "creation_mode", "ai_model", "edit_tool"):
            if filters.get(key):
                sql += f" AND {key}=?"
                args.append(filters[key])
        if filters.get("q"):
            # FTS5 全文搜：先查 fts 表拿 id 顺序，再按它过滤
            q = filters["q"].strip()
            # unicode61 分词对中文是按字切，短词直接 MATCH；含空格时用 OR 连接
            terms = [t for t in q.replace(",", " ").split() if t]
            fts_q = " OR ".join(f'"{t}"' for t in terms) if terms else q
            try:
                rows = conn.execute(
                    "SELECT id FROM items_fts WHERE items_fts MATCH ? LIMIT ?",
                    (fts_q, limit),
                ).fetchall()
                ids = [r[0] for r in rows]
            except Exception:
                ids = []
            if ids:
                ph = ",".join("?" for _ in ids)
                sql += f" AND id IN ({ph})"
                args.extend(ids)
            else:
                # FTS 没命中就退回 LIKE 兜底（中文短语常用）
                sql += " AND (title LIKE ? OR prompt LIKE ? OR keywords LIKE ? OR tags LIKE ? OR author LIKE ?)"
                like = f"%{q}%"
                args.extend([like] * 5)
        sql += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        rows = conn.execute(sql, args).fetchall()
        return [_row_to_dict(r) for r in rows]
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
    if LIBRARY_DIR.exists():
        for meta_path in sorted(LIBRARY_DIR.rglob("meta.json")):
            try:
                with open(meta_path, encoding="utf-8") as f:
                    item = json.load(f)
                if item.get("id"):
                    upsert_item(item)
                    count += 1
            except Exception:
                continue
    return {"rebuilt": count}
