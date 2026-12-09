"""入库核心：图片存原图+预览图；视频只存前中尾 3 帧，抽完删原视频。"""
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

import requests
from PIL import Image

from . import db
from .ai import reverse_prompt
from .config import DATA_DIR, LIBRARY_DIR, ensure_dirs
from .frames import extract_frames

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}

def _safe_title(title: str) -> str:
    t = re.sub(r'[\\/:*?"<>|]+', "", (title or "未命名").strip()) or "未命名"
    t = re.sub(r"\s+", "-", t)
    return t[:40]

def _next_id() -> str:
    today = datetime.now().strftime("%Y%m%d")
    n = 0
    for item in db.list_items(limit=10000):
        if item.get("id", "").startswith(today):
            n += 1
    return f"{today}-{n + 1:03d}"

def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(DATA_DIR))
    except ValueError:
        return str(path)

def ingest_file(src_path: Path, filename: str = "", meta: dict | None = None) -> dict:
    """src_path 是临时文件或用户上传的文件。视频：抽帧后删源文件；图片：拷原图。"""
    meta = dict(meta or {})
    ensure_dirs()
    ext = Path(filename or src_path.name).suffix.lower()
    if ext in VIDEO_EXTS:
        media_type = "video"
    elif ext in IMAGE_EXTS:
        media_type = "image"
    else:
        # 按内容猜：能用 Pillow 打开就是图，否则当视频试
        try:
            with Image.open(src_path) as im:
                im.verify()
            media_type = "image"
        except Exception:
            media_type = "video"

    l1 = meta.get("l1") or "AI创作"
    l2 = meta.get("l2") or "通用"
    l3 = meta.get("l3") or "写实"
    title = meta.get("title") or Path(filename or "未命名").stem
    item_id = _next_id()
    folder_name = f"{item_id}-{_safe_title(title)}"
    item_dir = LIBRARY_DIR / ("videos" if media_type == "video" else "images") / l1 / l2 / l3 / folder_name
    item_dir.mkdir(parents=True, exist_ok=True)

    prompt = (meta.get("prompt") or "").strip()
    prompt_source = meta.get("prompt_source") or ""
    if prompt:
        prompt_source = prompt_source or "用户提供原文"
    preview_path = ""
    frame_start = frame_middle = frame_end = ""
    original_path = ""
    duration = 0
    width = height = 0

    if media_type == "image":
        dest = item_dir / f"original{ext or '.jpg'}"
        shutil.copyfile(src_path, dest)
        original_path = _rel(dest)
        with Image.open(dest) as im:
            width, height = im.size
            im2 = im.convert("RGB")
            im2.thumbnail((800, 800))
            prev = item_dir / "preview.jpg"
            im2.save(prev, "JPEG", quality=85)
            preview_path = _rel(prev)
        reverse_src = dest
    else:
        # 视频：抽 3 帧，抽完删源文件（src_path 是临时下载/上传文件，直接删）
        frames = extract_frames(src_path, item_dir)
        duration = frames["duration"]
        frame_start = _rel(Path(frames["frame_start"]))
        frame_middle = _rel(Path(frames["frame_middle"]))
        frame_end = _rel(Path(frames["frame_end"]))
        preview_path = frame_middle
        with Image.open(item_dir / "middle.jpg") as im:
            width, height = im.size
        try:
            src_path.unlink(missing_ok=True)
        except Exception:
            pass
        reverse_src = item_dir / "middle.jpg"

    if not prompt:
        p, src = reverse_prompt(reverse_src)
        prompt, prompt_source = p, src

    def _lst(v):
        if isinstance(v, (list, tuple)):
            return list(v)
        if isinstance(v, str) and v:
            return [x.strip() for x in v.split(",") if x.strip()]
        return []

    item = {
        "id": item_id,
        "title": title,
        "media_type": media_type,
        "l1": l1, "l2": l2, "l3": l3,
        "prompt": prompt,
        "prompt_source": prompt_source,
        "source_url": meta.get("source_url", ""),
        "author": meta.get("author", ""),
        "platform": meta.get("platform", ""),
        "keywords": _lst(meta.get("keywords", [])),
        "tags": _lst(meta.get("tags", [])),
        "editing_technique": meta.get("editing_technique", ""),
        "voice_tone": meta.get("voice_tone", ""),
        "subtitle_style": meta.get("subtitle_style", ""),
        "sticker_style": meta.get("sticker_style", ""),
        "creation_mode": meta.get("creation_mode", ""),
        "ai_model": meta.get("ai_model", ""),
        "edit_tool": meta.get("edit_tool", ""),
        "edit_workflow": meta.get("edit_workflow", ""),
        "duration": duration, "width": width, "height": height,
        "rel_path": _rel(item_dir),
        "preview_path": preview_path,
        "frame_start": frame_start, "frame_middle": frame_middle, "frame_end": frame_end,
        "original_path": original_path,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    # meta.json 跟文件夹走，数据库丢了能重建
    import json
    with open(item_dir / "meta.json", "w", encoding="utf-8") as f:
        json.dump(item, f, ensure_ascii=False, indent=2)
    saved = db.upsert_item(item)
    saved["abs_path"] = str(item_dir)
    return saved

def ingest_url(url: str, meta: dict | None = None) -> dict:
    """下载链接到临时文件再入库；视频下载完抽帧后临时文件即删，原视频不落盘进库。"""
    meta = dict(meta or {})
    meta.setdefault("source_url", url)
    suffix = Path(url.split("?")[0]).suffix.lower() or ".bin"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp_path = Path(tmp.name)
    try:
        with requests.get(url, stream=True, timeout=120,
                          headers={"User-Agent": "linggan-shengtan/1.0"}) as r:
            r.raise_for_status()
            with open(tmp_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=1 << 20):
                    if chunk:
                        f.write(chunk)
        filename = meta.get("title") or Path(url.split("?")[0]).name or f"download{suffix}"
        if not Path(filename).suffix:
            filename = filename + suffix
        return ingest_file(tmp_path, filename=filename, meta=meta)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
