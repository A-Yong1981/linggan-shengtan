"""入库核心（v3）：丢个灵感 → 待智能体处理队列 → MCP 智能体领取 → 回写拆解 → 只存 3 帧 + 原链。

流水线（方案一）：链接清洗 → 解析临时媒体流 → 下载临时视频 → 抽前/中/尾 3 帧
  → 智能体能看完整视频：发 5~15 分钟有效的临时视频直链，读完回写即删；
  → 智能体只能看图：立即删临时视频，智能体看 3 帧联合拆解；
  → 回写：来源（AI 生成/实拍）、主题、分类、关键词、剪辑要素、各模型复刻提示词、各软件 AI 操控工作流。
后端本地 AI 不参与素材分析。
"""
from __future__ import annotations

import io
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

import requests
from PIL import Image

from . import db
from .config import ensure_dirs, get_data_dir, get_library_dir
from .frames import FFmpegMissing, extract_frames
from .library import CLASSIFY_RULE, align_l1_kind, normalize_source_kind, required_outputs
from .resolver import download_with_ytdlp, extract_clean_url, proxies_for_download_url, resolve_url

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
MAX_BYTES = 150 * 1024 * 1024
TEMP_TTL = int(os.environ.get("LINGGAN_TEMP_VIDEO_TTL", "900") or 900)          # 临时完整视频直链有效期（秒）
PENDING_DAYS = float(os.environ.get("LINGGAN_PENDING_VIDEO_DAYS", "3") or 3)    # 上传的视频等智能体领取的最长天数
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")

EDITABLE = ("title", "theme", "prompt", "prompt_source", "l1", "l2", "l3", "keywords", "tags",
            "editing_technique", "voice_tone", "subtitle_style", "sticker_style",
            "creation_mode", "ai_model", "edit_tool", "edit_workflow", "source_kind",
            "user_note", "author", "platform", "analysis_slots")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _new_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)


def _rel(path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(get_data_dir().resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


def _abs(rel: str) -> Path:
    return get_data_dir() / (rel or "")


def _item_dir(item_id: str) -> Path:
    d = get_library_dir() / "items" / item_id[:6] / item_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _lst(v) -> list:
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    if isinstance(v, str) and v.strip():
        return [x.strip() for x in re.split(r"[,，、]", v) if x.strip()]
    return []


def _json_obj(v) -> dict:
    if isinstance(v, dict):
        return v
    if isinstance(v, str) and v.strip():
        try:
            d = json.loads(v)
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}
    return {}


def save_item(item: dict) -> dict:
    item["updated_at"] = _now()
    if item.get("rel_path"):
        d = _abs(item["rel_path"])
        if d.is_dir():
            meta = {k: v for k, v in item.items() if k in db.FIELDS}
            with open(d / "meta.json", "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
            try:
                from .storage import sync_item_to_webdav
                sync_item_to_webdav(d)
            except Exception:
                pass
    saved = db.upsert_item(item)
    try:
        from .vector_memory import index_item
        index_item(saved)
    except Exception:
        pass
    return saved


# ---------------- 临时完整视频（给能看视频的智能体） ----------------

def _tmp_videos_dir() -> Path:
    d = get_data_dir() / ".tmp_videos"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _pending_dir() -> Path:
    d = get_data_dir() / ".pending_media"
    d.mkdir(parents=True, exist_ok=True)
    return d


def purge_expired_temp_videos() -> int:
    d = get_data_dir() / ".tmp_videos"
    if not d.is_dir():
        return 0
    now, n = time.time(), 0
    for exp_file in d.glob("*.exp"):
        try:
            exp_ts = float(exp_file.read_text(encoding="utf-8").strip() or 0)
        except Exception:
            exp_ts = 0
        if now <= exp_ts:
            continue
        tok = exp_file.stem
        item_file = d / f"{tok}.item"
        item_id = item_file.read_text(encoding="utf-8").strip() if item_file.is_file() else ""
        for f in d.glob(f"{tok}.*"):
            f.unlink(missing_ok=True)
        n += 1
        if item_id:
            it = db.get_item(item_id)
            if it and it.get("analysis_status") == "claimed" and it.get("analysis_mode") == "agent_full_video":
                it["analysis_status"] = "ready"
                it["analysis_mode"] = "three_frames"
                it["analysis_error"] = "临时完整视频已过期删除，请按前/中/尾 3 帧拆解"
                save_item(it)
    return n


def purge_expired_pending() -> int:
    d = get_data_dir() / ".pending_media"
    if not d.is_dir():
        return 0
    limit, n = time.time() - PENDING_DAYS * 86400, 0
    for f in d.iterdir():
        try:
            if f.is_file() and f.stat().st_mtime < limit:
                f.unlink(missing_ok=True)
                n += 1
        except Exception:
            pass
    return n


_PURGER_STARTED = False


def start_background_purger(interval: int = 60) -> None:
    """启动时清一次，之后每 interval 秒清理过期临时视频（不依赖有人再访问）。"""
    global _PURGER_STARTED
    if _PURGER_STARTED:
        return
    _PURGER_STARTED = True

    def loop():
        while True:
            try:
                purge_expired_temp_videos()
                purge_expired_pending()
            except Exception:
                pass
            time.sleep(interval)
    try:
        purge_expired_temp_videos()
        purge_expired_pending()
    except Exception:
        pass
    threading.Thread(target=loop, daemon=True, name="linggan-purger").start()


def stage_temp_video(src_path: Path, suffix: str = ".mp4", ttl_seconds: int = TEMP_TTL, item_id: str = "",
                     move: bool = False) -> tuple[str, Path]:
    purge_expired_temp_videos()
    d = _tmp_videos_dir()
    token = secrets.token_urlsafe(18)
    ext = suffix if suffix.startswith(".") else f".{suffix or 'mp4'}"
    dest = d / f"{token}{ext}"
    if move:
        shutil.move(str(src_path), dest)
    else:
        shutil.copyfile(src_path, dest)
    (d / f"{token}.exp").write_text(str(time.time() + ttl_seconds), encoding="utf-8")
    if item_id:
        (d / f"{token}.item").write_text(item_id, encoding="utf-8")
    return token, dest


def get_temp_video(token: str) -> Path | None:
    if not _TOKEN_RE.match(token or ""):
        return None
    purge_expired_temp_videos()
    d = get_data_dir() / ".tmp_videos"
    if not (d / f"{token}.exp").is_file():
        return None
    for f in d.glob(f"{token}.*"):
        if f.suffix not in (".exp", ".item") and f.is_file():
            return f
    return None


def cleanup_temp_video(token: str) -> bool:
    if not _TOKEN_RE.match(token or ""):
        return False
    d = get_data_dir() / ".tmp_videos"
    removed = False
    if d.is_dir():
        for f in d.glob(f"{token}.*"):
            try:
                f.unlink(missing_ok=True)
                removed = True
            except Exception:
                pass
    return removed


def cleanup_temp_for_item(item_id: str) -> int:
    d = get_data_dir() / ".tmp_videos"
    n = 0
    if not d.is_dir():
        return 0
    for f in d.glob("*.item"):
        try:
            if f.read_text(encoding="utf-8").strip() == item_id:
                n += int(cleanup_temp_video(f.stem))
        except Exception:
            pass
    return n


def _pending_video(item_id: str) -> Path | None:
    if not _ID_RE.match(item_id or ""):
        return None
    d = get_data_dir() / ".pending_media"
    if not d.is_dir():
        return None
    for f in d.glob(f"{item_id}.*"):
        if f.is_file():
            return f
    return None


def _stash_pending(item_id: str, src: Path, is_temp: bool) -> Path:
    ext = src.suffix.lower() if src.suffix.lower() in VIDEO_EXTS else ".mp4"
    dest = _pending_dir() / f"{item_id}{ext}"
    if is_temp:
        shutil.move(str(src), dest)
    else:
        shutil.copyfile(src, dest)
    return dest


def _drop_pending(item_id: str) -> None:
    p = _pending_video(item_id)
    if p:
        p.unlink(missing_ok=True)


# ---------------- 媒体处理 ----------------

def _detect_media(path: Path, filename: str = "") -> str:
    ext = Path(filename or path.name).suffix.lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in IMAGE_EXTS:
        return "image"
    try:
        with Image.open(path) as im:
            im.verify()
        return "image"
    except Exception:
        return "video"


def _save_image(item: dict, src: Path, ext: str) -> None:
    d = _abs(item["rel_path"])
    ext = ext if ext in IMAGE_EXTS else ".jpg"
    dest = d / f"original{ext}"
    shutil.copyfile(src, dest)
    with Image.open(dest) as im:
        item["width"], item["height"] = im.size
        im2 = im.convert("RGB")
        im2.thumbnail((800, 800))
        prev = d / "preview.jpg"
        im2.save(prev, "JPEG", quality=85)
    item["original_path"] = _rel(dest)
    item["preview_path"] = _rel(prev)
    item["media_type"] = "image"


def _save_video_frames(item: dict, src: Path) -> None:
    d = _abs(item["rel_path"])
    frames = extract_frames(src, d)
    item["duration"] = frames["duration"]
    item["frame_start"] = _rel(Path(frames["frame_start"]))
    item["frame_middle"] = _rel(Path(frames["frame_middle"]))
    item["frame_end"] = _rel(Path(frames["frame_end"]))
    item["preview_path"] = item["frame_middle"]
    with Image.open(d / "middle.jpg") as im:
        item["width"], item["height"] = im.size
    item["media_type"] = "video"
    item["original_path"] = ""


def _base_item(meta: dict, item_id: str, source_url: str = "") -> dict:
    meta = dict(meta or {})
    title = (meta.get("title") or "").strip()
    note = (meta.get("note") or meta.get("user_note") or "").strip()
    item = {k: "" for k in db.FIELDS}
    item.update({
        "id": item_id,
        "title": title or (note[:40] if note else "") or "待智能体拆解",
        "theme": (meta.get("theme") or "").strip(),
        "media_type": meta.get("media_type") or "",
        "l1": meta.get("l1") or "", "l2": meta.get("l2") or "", "l3": meta.get("l3") or "",
        "prompt": (meta.get("prompt") or "").strip(),
        "prompt_source": meta.get("prompt_source") or ("用户提供原文" if meta.get("prompt") else ""),
        "source_url": source_url or extract_clean_url(meta.get("source_url") or ""),
        "author": meta.get("author") or "", "platform": meta.get("platform") or "",
        "keywords": _lst(meta.get("keywords")), "tags": _lst(meta.get("tags")),
        "source_kind": normalize_source_kind(meta.get("source_kind")),
        "user_note": note,
        "recreate_prompts": _json_obj(meta.get("recreate_prompts")),
        "edit_workflows": _json_obj(meta.get("edit_workflows")),
        "analysis_slots": _json_obj(meta.get("analysis_slots")),
        "prompt_ratings": {},
        "duration": 0, "width": 0, "height": 0,
        "created_at": _now(),
    })
    for k in ("editing_technique", "voice_tone", "subtitle_style", "sticker_style",
              "creation_mode", "ai_model", "edit_tool", "edit_workflow"):
        item[k] = meta.get(k) or ""
    if item["source_url"] and not item["source_url"].startswith(("http://", "https://")):
        item["source_url"] = ""
    item["rel_path"] = _rel(_item_dir(item_id))
    return align_l1_kind(item)


def create_drop_task(url: str = "", src_path: Path | None = None, filename: str = "", meta: dict | None = None,
                     is_temp: bool = False) -> dict:
    """丢个灵感：链接只入队（不下载，等智能体领取时再解析）；上传的文件先落 3 帧/原图，状态 ready。

    is_temp=True 表示 src_path 是本服务自己建的临时文件，处理完可以删；用户本地文件绝不删除。
    """
    ensure_dirs()
    meta = dict(meta or {})
    item_id = _new_id()
    if url:
        clean = extract_clean_url(url)
        if not clean.startswith(("http://", "https://")):
            raise ValueError("没识别出链接：请粘贴包含 http(s):// 的分享文案或网址")
        item = _base_item(meta, item_id, source_url=clean)
        low = clean.split("?")[0].lower()
        if any(low.endswith(e) for e in IMAGE_EXTS):
            item["media_type"] = "image"
        item["analysis_status"] = "queued"
        return save_item(item)
    if src_path is None:
        raise ValueError("请给链接或文件二选一")
    src_path = Path(src_path)
    if not src_path.is_file():
        raise ValueError(f"文件不存在：{src_path}")
    item = _base_item(meta, item_id)
    media = _detect_media(src_path, filename)
    try:
        if media == "image":
            _save_image(item, src_path, Path(filename or src_path.name).suffix.lower())
            if is_temp:
                src_path.unlink(missing_ok=True)
        else:
            _save_video_frames(item, src_path)
            _stash_pending(item_id, src_path, is_temp)
        item["analysis_status"] = "ready"
    except FFmpegMissing as e:
        item["media_type"] = "video"
        item["analysis_status"] = "failed"
        item["analysis_error"] = str(e)
        if is_temp:
            src_path.unlink(missing_ok=True)
    except Exception as e:
        item["analysis_status"] = "failed"
        item["analysis_error"] = f"文件处理失败：{e}"
        if is_temp:
            src_path.unlink(missing_ok=True)
    return save_item(item)


def _download(resolved: dict) -> tuple[Path, str]:
    """下载临时媒体。直链失败、返回网页或是 m3u8 时，退回让 yt-dlp 直接下载。返回 (临时文件, 文件名后缀)。"""
    dl_url = resolved.get("media_url") or resolved["source_url"]
    headers = resolved.get("headers") or {"User-Agent": "linggan-shengtan/3.0"}
    suffix = Path(dl_url.split("?")[0]).suffix.lower()
    use_ytdlp_first = resolved.get("resolver") == "yt-dlp" or ".m3u8" in dl_url.lower()
    if not use_ytdlp_first:
        if suffix not in IMAGE_EXTS and suffix not in VIDEO_EXTS:
            suffix = ".mp4"
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp_path = Path(tmp.name)
        try:
            proxies = proxies_for_download_url(dl_url, force_foreign=bool(resolved.get("needs_foreign_proxy")))
            with requests.get(dl_url, stream=True, timeout=120, headers=headers, proxies=proxies) as r:
                r.raise_for_status()
                ctype = (r.headers.get("content-type") or "").lower()
                if "text/html" in ctype or "mpegurl" in ctype:
                    raise ValueError("平台返回了网页/播放列表而非媒体文件")
                total = 0
                with open(tmp_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1 << 20):
                        if chunk:
                            total += len(chunk)
                            if total > MAX_BYTES:
                                raise ValueError("临时媒体超过 150MB 上限")
                            f.write(chunk)
            if "image/" in ctype and suffix not in IMAGE_EXTS:
                suffix = ".jpg"
            return tmp_path, suffix
        except Exception as e:
            tmp_path.unlink(missing_ok=True)
            first_err = e
    else:
        first_err = None
    p = download_with_ytdlp(resolved["source_url"])
    if p:
        return p, p.suffix.lower() or ".mp4"
    raise ValueError(f"媒体下载失败（{first_err or 'yt-dlp 无法下载'}）：请检查 Cobalt / TikHub / yt-dlp 配置或 Cookie")


def prepare_item(item_id: str) -> dict:
    """领取时才执行：解析链接 → 下载临时媒体 → 图片存原图 / 视频抽 3 帧（视频暂存待智能体决定是否读完整版）。"""
    item = db.get_item(item_id)
    if not item or item.get("analysis_status") != "queued":
        return item
    resolved = resolve_url(item.get("source_url") or "")
    item["source_url"] = resolved.get("source_url") or item["source_url"]
    if (not item.get("title") or item["title"] == "待智能体拆解") and resolved.get("title"):
        item["title"] = str(resolved["title"])[:60]
    if not item.get("author") and resolved.get("author"):
        item["author"] = resolved["author"]
    if not item.get("platform") and resolved.get("platform"):
        item["platform"] = resolved["platform"]
    caption = str(resolved.get("caption") or "").strip()
    if caption and caption not in (item.get("user_note") or ""):
        item["user_note"] = ((item.get("user_note") or "") + f"\n原帖文案：{caption}").strip()
    tmp_path = None
    try:
        tmp_path, suffix = _download(resolved)
        media = _detect_media(tmp_path, f"x{suffix}")
        if media == "image":
            _save_image(item, tmp_path, suffix)
            tmp_path.unlink(missing_ok=True)
        else:
            _save_video_frames(item, tmp_path)
            _stash_pending(item_id, tmp_path, is_temp=True)
        item["analysis_status"] = "ready"
        item["analysis_error"] = ""
    except Exception as e:
        cover = resolved.get("cover_url") or ""
        saved_cover = False
        if cover:
            try:
                proxies = proxies_for_download_url(cover, force_foreign=bool(resolved.get("needs_foreign_proxy")))
                with requests.get(cover, timeout=30, headers=resolved.get("headers") or {}, proxies=proxies) as cr:
                    cr.raise_for_status()
                    d = _abs(item["rel_path"])
                    with Image.open(io.BytesIO(cr.content)) as im:
                        im2 = im.convert("RGB")
                        item["width"], item["height"] = im2.size
                        im2.thumbnail((1280, 1280))
                        im2.save(d / "middle.jpg", "JPEG", quality=88)
                    item["frame_middle"] = item["preview_path"] = _rel(d / "middle.jpg")
                    item["media_type"] = item.get("media_type") or "video"
                    saved_cover = True
            except Exception:
                saved_cover = False
        if saved_cover:
            item["analysis_status"] = "ready"
            item["analysis_error"] = f"视频流下载失败（{e}），只保存了封面；请智能体打开原链接观看或按封面拆解"
        else:
            item["analysis_status"] = "failed"
            item["analysis_error"] = str(e)
    finally:
        if tmp_path is not None:
            tp = Path(tmp_path)
            try:
                if tp.exists():
                    tp.unlink(missing_ok=True)
                if tp.parent.name.startswith("linggan-dl-"):
                    shutil.rmtree(tp.parent, ignore_errors=True)
            except Exception:
                pass
    return save_item(item)


def agent_instructions(item: dict, mode: str) -> dict:
    from .library import catalog
    steps = []
    if mode == "agent_full_video":
        steps.append("用 temp_video_url（或本机 temp_video_path）观看完整视频（画面、运镜、转场节奏、字幕、配音、音乐），这是首选方式。")
        steps.append("前/中/尾 3 帧图（frame_*_url）用来对照关键画面。")
    elif mode == "three_frames":
        steps.append("你无法读取完整视频或临时视频已删除：请依次看【开头帧】【中间帧】【结尾帧】三张图，结合原帖文案联合推断整条视频。")
    elif mode == "cover_only":
        steps.append("只有封面图可用：可打开 source_url 原链接观看，或仅按封面与原帖文案拆解，并在 analysis_error 里说明。")
    else:
        steps.append("观看原图（original_url）进行拆解。")
    steps += [
        CLASSIFY_RULE,
        "拆解 theme/title/l1/l2/l3/keywords/tags/editing_technique/voice_tone/subtitle_style/sticker_style，"
        "并给出 analysis_slots（subject, action, scene, camera, lighting, style, mood, audio, composition, "
        "frames{start,middle,end}, timeline[{start,end,desc}]，英文版放 analysis_slots.en）。",
        "recreate_prompts：按 required_outputs 里的模型逐个写（可先调用 get_prompt_guide 看该模型的写法与已标记“好用”的参考案例）。",
        "real_shot 与 hybrid 还要写 edit_workflows：按剪辑/修图软件逐个写 AI 操控指令（可调用 get_edit_tool_guide）；hybrid 的工作流要包含 AI 部分生成与抠像合成步骤。",
        "调用 complete_inspiration 回写（带上 temp_video_token），临时视频会立即删除。",
    ]
    return {"steps": steps, "required_outputs": required_outputs(item.get("media_type") or "", item.get("source_kind") or ""),
            "catalog": catalog()}


def claim_item(item_id: str, capability: str = "auto", ttl: int = TEMP_TTL) -> dict:
    """MCP 智能体领取一条待处理灵感。capability='video' 表示能读完整视频；'images' / 'auto' 只看图。"""
    item = db.get_item(item_id)
    if not item:
        return {"ok": False, "error": "没找到这个编号"}
    if item.get("analysis_status") == "queued":
        item = prepare_item(item_id)
    if item.get("analysis_status") == "failed":
        return {"ok": False, "error": item.get("analysis_error") or "素材处理失败", "item": item}
    cap = str(capability or "auto").lower()
    want_video = cap in ("video", "full_video", "true", "1")
    token, staged = "", ""
    if item.get("media_type") == "video":
        pv = _pending_video(item_id)
        if want_video and pv:
            token, sp = stage_temp_video(pv, suffix=pv.suffix or ".mp4", ttl_seconds=ttl, item_id=item_id, move=True)
            staged = str(sp)
            mode = "agent_full_video"
        else:
            _drop_pending(item_id)   # 智能体只能看图：立即删除临时视频
            mode = "three_frames" if item.get("frame_start") else "cover_only"
    else:
        mode = "image"
    item["analysis_status"] = "claimed"
    item["analysis_mode"] = mode
    item = save_item(item)
    return {"ok": True, "item": item, "analysis_mode": mode, "temp_video_token": token, "temp_video_path": staged,
            "temp_video_ttl_seconds": ttl if token else 0, "instructions": agent_instructions(item, mode)}


def _apply_fields(item: dict, data: dict) -> dict:
    for k in EDITABLE:
        if k not in data or data[k] is None:
            continue
        v = data[k]
        if k in ("keywords", "tags"):
            item[k] = _lst(v)
        elif k == "source_kind":
            item[k] = normalize_source_kind(v)
        elif k == "analysis_slots":
            item[k] = {**(item.get(k) or {}), **_json_obj(v)}
        else:
            item[k] = v
    for k in ("recreate_prompts", "edit_workflows"):
        if data.get(k):
            merged = dict(item.get(k) or {})
            for key, val in _json_obj(data[k]).items():
                if isinstance(val, str):
                    val = {"text": val}
                if isinstance(val, dict) and val.get("text"):
                    val.setdefault("by", "agent")
                    val["updated_at"] = _now()
                    merged[str(key)] = val
            item[k] = merged
    if "l1" in data and "source_kind" not in data:
        item["source_kind"] = ""   # 只改了一层分类：按一层反推来源
    return align_l1_kind(item)


def complete_item(item_id: str, data: dict, temp_video_token: str = "") -> dict:
    item = db.get_item(item_id)
    if not item:
        return {"ok": False, "error": "没找到这个编号"}
    item = _apply_fields(item, data or {})
    if data.get("prompt") and not data.get("prompt_source"):
        item["prompt_source"] = "智能体拆解"
    if data.get("analysis_mode"):
        item["analysis_mode"] = str(data["analysis_mode"])
    if (item.get("title") or "") == "待智能体拆解" and item.get("theme"):
        item["title"] = item["theme"][:30]
    item["analysis_status"] = "done"
    item["analysis_error"] = str(data.get("analysis_error") or "")
    if temp_video_token:
        cleanup_temp_video(temp_video_token)
    cleanup_temp_for_item(item_id)
    _drop_pending(item_id)
    return {"ok": True, "item": save_item(item)}


def update_item_fields(item_id: str, data: dict) -> dict:
    item = db.get_item(item_id)
    if not item:
        return {"ok": False, "error": "没找到这个编号"}
    item = _apply_fields(item, data or {})
    return {"ok": True, "item": save_item(item)}


def rate_prompt(item_id: str, key: str, rating: int) -> dict:
    """key：base / recreate:<模型id> / edit:<软件id>；rating：1 好用，-1 不好用，0 取消。"""
    item = db.get_item(item_id)
    if not item:
        return {"ok": False, "error": "没找到这个编号"}
    r = dict(item.get("prompt_ratings") or {})
    r[str(key)] = max(-1, min(1, int(rating)))
    item["prompt_ratings"] = r
    return {"ok": True, "item": save_item(item)}


def reset_task(item_id: str) -> dict:
    item = db.get_item(item_id)
    if not item:
        return {"ok": False, "error": "没找到这个编号"}
    has_media = bool(item.get("preview_path") or item.get("frame_middle"))
    item["analysis_status"] = "ready" if has_media else "queued"
    item["analysis_error"] = ""
    return {"ok": True, "item": save_item(item)}


def delete_item(item_id: str) -> dict:
    item = db.get_item(item_id)
    if not item:
        return {"ok": False, "error": "没找到这个编号"}
    cleanup_temp_for_item(item_id)
    _drop_pending(item_id)
    rel = item.get("rel_path") or ""
    if rel:
        d = _abs(rel).resolve()
        lib = get_library_dir().resolve()
        try:
            d.relative_to(lib)
            if d != lib:
                shutil.rmtree(d, ignore_errors=True)
        except ValueError:
            pass
    db.delete_item(item_id)
    return {"ok": True, "deleted": item_id}


def list_pending(limit: int = 50) -> list[dict]:
    items = db.list_items({"status": "pending"}, limit=500)
    order = {"claimed": 0, "ready": 1, "queued": 2, "failed": 3}
    items.sort(key=lambda x: (order.get(x.get("analysis_status") or "", 9), x.get("created_at") or ""))
    return items[:limit]


# ---------------- 一次性入库（兼容旧接口：智能体直接丢链接/文件） ----------------

def _flatten(res: dict) -> dict:
    if not res.get("ok"):
        raise ValueError(res.get("error") or "入库失败")
    out = dict(res["item"])
    out["abs_path"] = str(_abs(out.get("rel_path") or ""))
    out["analysis_mode"] = res.get("analysis_mode", "")
    out["temp_video_token"] = res.get("temp_video_token", "")
    out["temp_video_path"] = res.get("temp_video_path", "")
    out["temp_video_ttl_seconds"] = res.get("temp_video_ttl_seconds", 0)
    out["instructions"] = res.get("instructions", {})
    return out


def _has_full_analysis(meta: dict) -> bool:
    return bool((meta or {}).get("prompt") and ((meta or {}).get("l2") or (meta or {}).get("source_kind")))


def ingest_url(url: str, meta: dict | None = None, keep_temp_video: bool = False) -> dict:
    meta = dict(meta or {})
    item = create_drop_task(url=url, meta=meta)
    res = claim_item(item["id"], "video" if keep_temp_video else "images")
    if res.get("ok") and not keep_temp_video and _has_full_analysis(meta):
        done = complete_item(item["id"], meta)
        res = {**res, "item": done["item"]}
    return _flatten(res)


def ingest_file(src_path: Path, filename: str = "", meta: dict | None = None, keep_temp_video: bool = False,
                is_temp: bool = False) -> dict:
    meta = dict(meta or {})
    item = create_drop_task(src_path=Path(src_path), filename=filename, meta=meta, is_temp=is_temp)
    res = claim_item(item["id"], "video" if keep_temp_video else "images")
    if res.get("ok") and not keep_temp_video and _has_full_analysis(meta):
        done = complete_item(item["id"], meta)
        res = {**res, "item": done["item"]}
    return _flatten(res)
