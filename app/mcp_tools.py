"""MCP 工具逻辑（stdio 与 HTTP 共用同一份）。工具描述写中文。"""
from pathlib import Path

from . import db
from .ai import parse_query, summarize_recommendations
from .config import load_taxonomy
from .ingest import ingest_file, ingest_url

TOOLS = [
    {"name": "ingest_inspiration", "description": "把一个图片/视频链接或本地文件拆解归纳入库。视频只存前中尾 3 帧，不存原视频。参数：url 或 file_path 二选一；title、prompt（原文优先）、l1、l2、l3、keywords、tags、editing_technique、voice_tone、subtitle_style、sticker_style、source_url、author、platform；创作方案 creation_mode 是 ai_recreate（AI复刻，要给 ai_model，如 Muse/SD/Wan2.2）或 video_edit（视频剪辑创作，要给 edit_tool，如剪映/PR/喵兴影业/Hypit，edit_workflow 写剪辑工作流）。",
     "inputSchema": {"type": "object", "properties": {
        "url": {"type": "string"}, "file_path": {"type": "string"}, "title": {"type": "string"},
        "prompt": {"type": "string"}, "l1": {"type": "string"}, "l2": {"type": "string"}, "l3": {"type": "string"},
        "keywords": {"type": "string"}, "tags": {"type": "string"},
        "editing_technique": {"type": "string"}, "voice_tone": {"type": "string"},
        "subtitle_style": {"type": "string"}, "sticker_style": {"type": "string"},
        "creation_mode": {"type": "string"}, "ai_model": {"type": "string"},
        "edit_tool": {"type": "string"}, "edit_workflow": {"type": "string"},
        "source_url": {"type": "string"}, "author": {"type": "string"}, "platform": {"type": "string"}}}},
    {"name": "search_inspiration", "description": "按关键词/标题/提示词/标签/作者/分类搜索素材。参数：q、media_type、l1、l2、l3、limit。",
     "inputSchema": {"type": "object", "properties": {
        "q": {"type": "string"}, "media_type": {"type": "string"}, "l1": {"type": "string"},
        "l2": {"type": "string"}, "l3": {"type": "string"}, "limit": {"type": "integer"}}}},
    {"name": "get_inspiration", "description": "按编号取一件素材的完整信息（提示词、3 帧路径、来源链接、本地路径）。参数：id。",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}},
    {"name": "list_by_category", "description": "按三层分类列出素材。参数：l1、l2、l3、media_type、limit。",
     "inputSchema": {"type": "object", "properties": {
        "l1": {"type": "string"}, "l2": {"type": "string"}, "l3": {"type": "string"},
        "media_type": {"type": "string"}, "limit": {"type": "integer"}}}},
    {"name": "ai_recommend", "description": "AI 检索：输入自然语言需求（如给水果店拍视频适合哪种剪辑手法），返回匹配素材（带理由）+ 归纳出的剪辑手法、配音音色、字幕风格、贴纸风格建议。参数：query。",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
]

def _text(obj) -> dict:
    import json
    return {"content": [{"type": "text", "text": json.dumps(obj, ensure_ascii=False, indent=2)}]}

def _brief(item: dict) -> dict:
    return {"id": item.get("id"), "title": item.get("title"), "media_type": item.get("media_type"),
            "l1": item.get("l1"), "l2": item.get("l2"), "l3": item.get("l3"),
            "keywords": item.get("keywords"), "prompt": (item.get("prompt") or "")[:200],
            "editing_technique": item.get("editing_technique"), "voice_tone": item.get("voice_tone"),
            "subtitle_style": item.get("subtitle_style"), "sticker_style": item.get("sticker_style"),
            "creation_mode": item.get("creation_mode"), "ai_model": item.get("ai_model"),
            "edit_tool": item.get("edit_tool"), "edit_workflow": item.get("edit_workflow"),
            "rel_path": item.get("rel_path"), "preview_path": item.get("preview_path")}

def call_tool(name: str, args: dict) -> dict:
    args = dict(args or {})
    if name == "ingest_inspiration":
        meta = {k: args.get(k, "") for k in
                ("title", "prompt", "l1", "l2", "l3", "keywords", "tags", "editing_technique",
                 "voice_tone", "subtitle_style", "sticker_style", "source_url", "author", "platform",
                 "creation_mode", "ai_model", "edit_tool", "edit_workflow")}
        if args.get("url"):
            item = ingest_url(args["url"], meta=meta)
        elif args.get("file_path"):
            p = Path(args["file_path"])
            item = ingest_file(p, filename=p.name, meta=meta)
        else:
            return _text({"ok": False, "error": "请给 url 或 file_path 二选一"})
        return _text({"ok": True, "id": item["id"], "title": item["title"],
                      "media_type": item["media_type"], "rel_path": item.get("rel_path"),
                      "abs_path": item.get("abs_path"), "preview_path": item.get("preview_path"),
                      "frame_start": item.get("frame_start"), "frame_middle": item.get("frame_middle"),
                      "frame_end": item.get("frame_end")})
    if name == "search_inspiration":
        items = db.list_items({"q": args.get("q", ""), "media_type": args.get("media_type", ""),
                               "l1": args.get("l1", ""), "l2": args.get("l2", ""), "l3": args.get("l3", "")},
                              limit=int(args.get("limit") or 20))
        return _text({"ok": True, "count": len(items), "items": [_brief(i) for i in items]})
    if name == "get_inspiration":
        item = db.get_item(args.get("id", ""))
        if not item:
            return _text({"ok": False, "error": "没找到这个编号"})
        return _text({"ok": True, "item": item})
    if name == "list_by_category":
        items = db.list_items({"media_type": args.get("media_type", ""), "l1": args.get("l1", ""),
                               "l2": args.get("l2", ""), "l3": args.get("l3", "")},
                              limit=int(args.get("limit") or 50))
        return _text({"ok": True, "count": len(items), "items": [_brief(i) for i in items]})
    if name == "ai_recommend":
        query = args.get("query", "")
        taxonomy = load_taxonomy()
        parsed = parse_query(query, taxonomy)
        filters: dict = {}
        for k in ("l1", "l2", "l3", "media_type"):
            if parsed.get(k):
                filters[k] = parsed[k]
        q = " ".join(parsed.get("keywords") or []) or query
        items = db.list_items({**filters, "q": q}, limit=5)
        if not items and filters:
            items = db.list_items({"q": q}, limit=5)
        if not items:
            items = db.list_items({}, limit=5)
        recs = []
        for it in items:
            reasons = []
            if parsed.get("l2") and it.get("l2") == parsed["l2"]:
                reasons.append(f"行业场景是{it.get('l2')}")
            if parsed.get("l3") and it.get("l3") == parsed["l3"]:
                reasons.append(f"艺术风格是{it.get('l3')}")
            if it.get("editing_technique"):
                reasons.append(f"剪辑手法是{it.get('editing_technique')}")
            recs.append({**_brief(it), "reason": "；".join(reasons) or "提示词/关键词贴合"})
        return _text({"ok": True, "query": query, "parsed": parsed,
                      "recommendations": recs, "suggestion": summarize_recommendations(items)})
    return _text({"ok": False, "error": f"没有这个工具：{name}"})
