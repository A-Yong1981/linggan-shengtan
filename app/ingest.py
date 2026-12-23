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
import logging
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
from .frames import FFmpegMissing, extract_frames, extract_keyframes, keyframe_budget
from .library import (CLASSIFY_RULE, CONTENT_TYPE_RULE, align_l1_kind, apply_prompt_rules, breakdown_gaps,
                      normalize_content_type, normalize_source_kind, required_outputs)
from .resolver import download_with_ytdlp, extract_clean_url, proxies_for_download_url, resolve_url

logger = logging.getLogger(__name__)

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
MAX_BYTES = 150 * 1024 * 1024
TEMP_TTL = int(os.environ.get("LINGGAN_TEMP_VIDEO_TTL", "900") or 900)          # 临时完整视频直链有效期（秒）
PENDING_DAYS = float(os.environ.get("LINGGAN_PENDING_VIDEO_DAYS", "3") or 3)    # 上传的视频等智能体领取的最长天数
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")

EDITABLE = ("title", "theme", "prompt", "prompt_source", "source_url", "l1", "l2", "l3", "keywords", "tags",
            "editing_technique", "voice_tone", "subtitle_style", "sticker_style",
            "creation_mode", "ai_model", "edit_tool", "edit_workflow", "source_kind",
            "user_note", "author", "platform", "analysis_slots")
_TEMP_LOCK = threading.Lock()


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
            meta_p = d / "meta.json"
            tmp_p = d / f"meta.json.tmp.{os.getpid()}.{threading.get_ident()}"
            with open(tmp_p, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
            os.replace(tmp_p, meta_p)
            try:
                from .storage import sync_item_to_webdav
                sync_item_to_webdav(d)
            except Exception:
                logger.exception('save_item: 同步素材到 WebDAV 失败，本地保存不受影响')
    saved = db.upsert_item(item)
    try:
        from .search import clear_cache as _clear_search_cache
        _clear_search_cache()
    except Exception:
        logger.debug("save_item: 清理搜索缓存失败", exc_info=True)
    try:
        from .vector_memory import index_item
        index_item(saved)
    except Exception:
        logger.exception('save_item: 写入向量索引失败，素材已入库，之后可通过重建索引补上')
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
    with _TEMP_LOCK:
        d = get_data_dir() / ".tmp_videos"
        if not d.is_dir():
            return 0
        now, n = time.time(), 0
        for exp_file in list(d.glob("*.exp")):
            try:
                exp_ts = float(exp_file.read_text(encoding="utf-8").strip() or 0)
            except Exception:
                exp_ts = 0
            if now <= exp_ts:
                continue
            tok = exp_file.stem
            item_file = d / f"{tok}.item"
            try:
                item_id = item_file.read_text(encoding="utf-8").strip() if item_file.is_file() else ""
            except Exception:
                item_id = ""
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
            logger.exception('purge_expired_pending: 清理单个过期待处理文件失败，继续处理下一个')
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
                logger.exception('后台清理循环单轮执行失败，不影响下一轮继续执行')
                pass
            time.sleep(interval)
    try:
        purge_expired_temp_videos()
        purge_expired_pending()
    except Exception:
        logger.exception('start_background_purger: 启动时首次清理过期临时视频/待处理队列失败')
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
                logger.exception('cleanup_temp_video: 删除临时视频文件失败')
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
            logger.exception('按 item_id 清理临时视频失败，继续处理下一个文件')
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
    _enrich_video(item, src, d)


def _enrich_video(item: dict, src: Path, d: Path) -> None:
    """给智能体更多素材：按镜头切换多抽关键帧（看节奏 / 字幕 / 贴纸出现时间）+ 自动语音转写（拆配音文案）。
    任何一步失败都不影响入库；视频本身不留在素材库。"""
    slots = dict(item.get("analysis_slots") or {}) if isinstance(item.get("analysis_slots"), dict) else {}
    if os.environ.get("LINGGAN_KEYFRAMES", "1") != "0":
        try:
            dur = float(item.get("duration") or 0)
            n = keyframe_budget(dur)
            kfs = extract_keyframes(src, d, duration=dur, min_n=n, max_n=max(12, n))
            slots["keyframes"] = [{"t": k["t"], "path": _rel(Path(k["path"])), "kind": k["kind"]} for k in kfs]
            slots.pop("keyframes_error", None)
        except Exception as e:
            slots["keyframes_error"] = f"{type(e).__name__}: {str(e)[:160]}"
    try:
        from .transcribe import transcribe_video
        tr = transcribe_video(src, float(item.get("duration") or 0))
    except Exception as e:
        tr = {"ok": False, "engine": "", "segments": [], "text": "", "note": f"转写异常：{e}"}
    slots["transcript"] = tr
    item["analysis_slots"] = slots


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
        "prompt": "",
        "prompt_source": "",
        "original_prompt": "",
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
    # 原帖/用户提供的提示词原文：一字不改保存（智能体的拆解结果之后通过 complete_item 写入，不会覆盖它）
    orig = str(meta.get("original_prompt") or "").strip()
    if orig:
        apply_prompt_rules(item, {"original_prompt": orig, "prompt_source": meta.get("prompt_source") or "用户提供原文"},
                           actor="creator" if not meta.get("_from_agent") else "agent")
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
            if resolved.get("resolver_trace"):
                item["analysis_error"] += "\n解析记录：" + "；".join(resolved["resolver_trace"])
        else:
            item["analysis_status"] = "failed"
            trace = resolved.get("resolver_trace") or []
            item["analysis_error"] = str(e) + ("\n解析记录：" + "；".join(trace) if trace else "")
    finally:
        if tmp_path is not None:
            tp = Path(tmp_path)
            try:
                if tp.exists():
                    tp.unlink(missing_ok=True)
                if tp.parent.name.startswith("linggan-dl-"):
                    shutil.rmtree(tp.parent, ignore_errors=True)
            except Exception:
                logger.exception('_drop_from_payload/下载清理: 删除下载临时文件或临时目录失败，不影响主流程')
                pass
    return save_item(item)


VIDEO_ANALYSIS_PROMPT_TEMPLATE = """你是资深商业短视频导演、剪辑总监、后期包装设计师与配音导演。
下面提供同一条实拍 / “实拍+AI”短视频的素材：完整视频（如能观看）、按镜头切换抽出的关键帧（带时间点）、开头/中间/结尾帧、自动语音转写（如有），以及原帖标题/文案：
{context_text}

【核心任务：剥肉留骨，跨行业复刻】
目标不是复述原视频拍了什么，而是拆出能套到别的视频上的“后期包装手法”和（可重拍时）“拍摄手法”，并把具体商品、店铺、人物、价格抽象为 {{核心主体}}、{{环境场景}}、{{核心卖点}}、{{价格/优惠}} 等占位符。

【第一步：判断内容类型 content_type】
• event（突发 / 不可重拍）：突发事件、街头冲突、意外抓拍、监控画面、新闻现场。客户无法照着重拍 → 只拆后期包装，不拆拍摄手法。
• staged（可重拍）：探店、摆拍、试吃美食、试用产品、试穿衣服、开箱、口播测评、剧情摆拍 → 后期包装全部照拆，另外必须拆拍摄手法并写客户拍摄脚本。
拿不准按 staged 处理，并在 content_type_reason 写理由。

【第二步：逐项拆后期包装 post_production（两类都必填；禁止按原片绝对时间线写死，全部以 fit_scene 适配画面/触发时机为主，原片时间仅作可选 ref_t 参考）】
核心原则：客户复刻的新视频往往剧情不同、时长也不同，如果只写“第 13 秒加转场”，换了新素材根本无法匹配！因此每一项都要写清「适配什么画面 / 什么语义或情绪节点时使用（fit_scene）」，再写做法与参数：
1. editing_tricks 剪辑包装手法：每条写清 fit_scene（适配什么画面/叙事转折，如“抛反常识观点/情绪拉高口播画面”“解释抽象原理时”“佐证产品优势时”）、trick（手法：切中近景放大/插入回放/定格/慢放/画中画/跳剪/转场/插 B-roll）、how（具体做法）、ref_t（原片参考时间，可选）。
2. visual_effects 画面特效：每条写清 fit_scene（适配什么画面，如“单人口播强调核心痛点句时”“全片结束语收尾时”）、effect（聚光遮罩/推近放大/震屏/模糊/滤镜/速度曲线/光效）、params（幅度、羽化/时长等参数）、ref_t（可选）。
3. captions 字幕特效：title_bar（顶部标题条：适配全片/哪些画面、位置、底色、字体、描边、是否常驻）、subtitle（底部常规字幕：适配口播画面、字体、描边、每行字数、出现方式）、emphasis（关键词强调规则：什么语义词用什么颜色/排版/动效，如“核心数据用斜向黄字、风险痛点用右侧竖排红字”）、items（典型花字触发规则示例，每条含 fit_scene、text、style、可选 ref_t）。
4. stickers 贴纸特效：每条写清 fit_scene（适配什么画面/常驻或转折场景）、element（专家铭牌/录屏框/黑板/箭头/聚焦圈/emoji）、position、motion（入场/退场动效）、ref_t（可选）。
5. voice 配音音色：source（现场原声 / 后期真人解说 / AI 配音 / 无人声）、applicable_scenes（不同画面/段落的语气与语速适配，如“抛痛点时放慢加重、举比喻时亲切自然”）、speaker（性别年龄感）、timbre（音色特征）、pace（语速）、emotion（情绪）、mix（口播画面与空镜 B-roll 的混音关系）、tts_suggestion（可复刻的 TTS 音色类型）。
6. sfx 音效：每条写清 fit_scene（适配什么画面事件，如“大花字弹入瞬间”“聚光遮罩切入时”“章节切换转场时”“反转/金句落地时”）、sound（具体音效类型）、purpose（作用）、ref_t（可选）；确实无音效写一条“全片无明显音效”。
7. bgm 背景音乐：style（风格）、bpm_feel（节奏感）、applicable_scenes（不同画面的配乐策略：如“开场即进轻快铺底，口播画面压低至-22dB，纯 B-roll 画面略抬升”）、entry（切入时机）、beat_sync（适合卡点的画面切换类型）、ducking（人声闪避做法）。
8. narration 配音叙事文案：structure（不绑死秒数的功能段落骨架，如 黄金钩子 → 认知反差/痛点 → 生活化比喻讲原理 → 方案对比收口）、copy_template（带占位符、可换行业与任意时长复用的完整文案模板）、transcript（按叙事阶段 phase + fit_scene 组织的原片参考台词，可选 ref_t，有自动转写时须校对专词）。

【第三步：只有 staged 才拆拍摄手法 shooting（同样按镜头角色与适配画面拆解，不绑死原片时间线）】
shot_list（按镜头角色 role + fit_scene 适配画面归类，如“主口播定场镜”“手势强调中近景”“临床/实操佐证 B-roll”“3D/图示原理画面”，写清 shot 拍什么、size 景别、camera 机位/运镜、talent 人物动作表情、duration 建议时长范围）、camera_setup（手持/云台/固定/焦段感）、talent（出镜方式/走位）、product_display（产品/服务展示手法与适配画面）、scene_lighting（场景道具与布光）、performance（表演与口播节奏控制）、client_shoot_script（按功能段落组织、带占位符、适配任意时长的客户拍摄脚本）。

【依据规则】每一条都在 evidence 标“看到 / 听到 / 推断”。只能看图、听不到声音时，配音、音效、BGM 必须标“推断”，不要编造具体台词。

【严禁事项】
1. 不在模板、文案模板、拍摄脚本里写死原视频的品牌、店名、商品名、人名。
2. 不把后期包装、特效、花字、音效、拍摄手法写死在原片绝对时间码上；必须写清适配什么画面/语境触发（fit_scene），让换剧情、换时长的新视频也能直接复用。
3. 不写空泛形容词（“很好看、很高级”），要写具体做法和参数。
4. 只输出合法的纯 JSON，不用 Markdown 代码块包裹。

【必须输出的 JSON 字段】
{
  "content_type": "event 或 staged",
  "content_type_reason": "一句话理由",
  "prompt": "带 {{核心主体}}、{{环境场景}}、{{核心动态}}、{{人物互动}} 占位符的中文视频提示词模板：按『主体→核心动态→环境场景→镜头运镜→光影色调』顺序组织（参考 Google Veo/Midjourney 官方提示词结构的槽位顺序，顺序错位会让模型误判各元素权重）",
  "l2": "行业（水果店/餐饮美食/茶饮烘焙/服装鞋包/3C数码/美业丽人/家居百货/汽车/通用 中选一）",
  "l3": "视觉风格（写实/高质感商业风/烟火气探店/极简高级/国风/复古胶片/赛博朋克/剧情短剧/街头纪实 中选一）",
  "editing_technique": "剪辑手法一句话总结（细节写在 post_production.editing_tricks）",
  "voice_tone": "配音音色一句话总结", "subtitle_style": "字幕样式一句话总结", "sticker_style": "贴纸一句话总结",
  "post_production": {
    "editing_tricks": [{"fit_scene": "口播抛核心观点/情绪递进画面", "trick": "切中近景放大", "how": "主轨缩放至112%无损切景别", "ref_t": "00:13", "evidence": "看到"}],
    "visual_effects": [{"fit_scene": "单人口播强调痛点/悬念句画面", "effect": "圆形聚光灯遮罩", "params": "背景压暗-2.5EV，圆形蒙版羽化15-35px", "ref_t": "00:03-00:09", "evidence": "看到"}],
    "captions": {"title_bar": "…", "subtitle": "…", "emphasis": "…", "items": [{"fit_scene": "抛核心数据/锚点结论画面", "text": "示例文案", "style": "斜向黄字黑描边弹入", "ref_t": "00:05"}]},
    "stickers": [{"fit_scene": "全片口播画面（常驻建立信任）", "element": "专家铭牌", "position": "左上角", "motion": "常驻无晃动", "ref_t": "全片", "evidence": "看到"}],
    "voice": {"source": "…", "applicable_scenes": "…", "speaker": "…", "timbre": "…", "pace": "…", "emotion": "…", "mix": "…", "tts_suggestion": "…", "evidence": "听到"},
    "sfx": [{"fit_scene": "大花字弹入或遮罩切入瞬间", "sound": "清脆提示叮/转场嗖", "purpose": "强化重点记忆并刷新注意力", "ref_t": "00:05", "evidence": "听到"}],
    "bgm": {"style": "…", "bpm_feel": "…", "applicable_scenes": "…", "entry": "…", "beat_sync": "…", "ducking": "…", "evidence": "听到"},
    "narration": {"structure": "黄金钩子 → 认知反差/痛点 → 生活化比喻讲原理 → 对比收口", "copy_template": "带 {{占位符}} 且可按时长伸缩的句式", "transcript": [{"phase": "开场钩子", "fit_scene": "定场中景口播", "speaker": "专家", "line": "…", "ref_t": "00:00"}]}
  },
  "shooting": {"shot_list": [{"role": "主口播定场镜", "fit_scene": "开场抛观点与常规讲解", "shot": "…", "size": "中景", "camera": "三脚架固定机位", "talent": "…", "duration": "按口播段落自适应"}],
               "camera_setup": "…", "talent": "…", "product_display": "…", "scene_lighting": "…", "performance": "…", "client_shoot_script": "…"},
  "hook_formula": "通用口播/标题句式公式（用占位符）",
  "storyboard_template": "通用分镜骨架（不绑死时长）：【开场钩子段】…【痛点/原理展开段】…【佐证 B-roll 段】…【收尾转化段】…",
  "is_hybrid": false,
  "hybrid_spec": {"ai_intervention_mode": "…（纯实拍填 无）", "real_shot_checklist": "…", "ai_generation_task": "…", "transition_trigger": "…", "consistency_anchor": "…", "client_threshold": "…"}
}
event 类型的 shooting 可以省略。edit_workflows 另外按软件写执行指令：全部按“适配画面/语义节点自动匹配套用”编写（不要写死原片秒数，兼容任意新剧情与新时长）；event 写“把客户素材套上同款包装”，staged 先写按镜头角色组织的拍摄脚本再写剪辑；Skills / MCP 只写公开的 GitHub 或官网地址。"""


def _context_lines(it: dict) -> list[str]:
    parts = [x for x in (
        f"标题：{it.get('title')}" if it.get("title") else "",
        f"文案/备注：{it.get('user_note')}" if it.get("user_note") else "",
        f"平台：{it.get('platform')}" if it.get("platform") else "",
        f"原链：{it.get('source_url')}" if it.get("source_url") else "",
        f"时长：{it.get('duration')}秒" if it.get("duration") else "",
    ) if x]
    sl = it.get("analysis_slots") if isinstance(it.get("analysis_slots"), dict) else {}
    kfs = sl.get("keyframes") or []
    if kfs:
        parts.append("关键帧（按镜头切换抽取，见 item.keyframes 的图片地址）：" +
                     "、".join(f"kf_{i:02d}@{k.get('t')}s{'（切镜）' if k.get('kind') == 'scene' else ''}" for i, k in enumerate(kfs, 1)))
    tr = sl.get("transcript") if isinstance(sl.get("transcript"), dict) else {}
    if tr.get("segments"):
        rows = "\n".join(f"  [{s.get('start')}-{s.get('end')}s] {s.get('text')}" for s in tr["segments"][:120])
        parts.append(f"自动语音转写（{tr.get('engine')}，可能有错字，请校对）：\n{rows}")
    elif tr.get("note"):
        parts.append(f"自动语音转写：无（{tr['note']}）")
    return parts


def build_video_analysis_prompt(item: dict | None = None, context_text: str = "") -> str:
    it = item or {}
    parts = _context_lines(it)
    ctx = (context_text or "").strip() or ("\n".join(parts) if parts else "无额外文案，请仅依据画面与视听语言分析")
    return VIDEO_ANALYSIS_PROMPT_TEMPLATE.replace("{context_text}", ctx)


AI_ANALYSIS_PROMPT_TEMPLATE = """你是资深 AI 视觉艺术总监与多平台提示词工程专家（精通即梦、可灵、Midjourney、Flux、Veo/Sora）。
下面提供一条纯 AI 生成的商业视觉素材（单张图片，或视频的前/中/尾三帧）及原帖参考信息：{context_text}

【核心任务：剥离主体，提取可跨行业复刻的 AI 视觉引擎模板】
目标不是描述画面里画了什么，而是精准反推出它的“艺术流派、渲染引擎质感、材质与布光公式、构图比例、动态物理规律及防崩坏约束”，并将具体商品、人物、文字全部抽象为可替换的 {{占位符}}，以便后续直接套壳替换成任何实体店或电商客户的产品。

【严禁事项】
【提示词结构与质量要求（参考 Google Veo / Midjourney / Runway 官方提示词指南的通用槽位顺序）】
1. cn_prompt_template / en_prompt_template 内部按"主体 → 核心动作或状态 → 环境场景 → 镜头与构图 → 光线与材质 → 风格/渲染引擎（→ 视频再加音频氛围）"的顺序组织，顺序错位会让模型对元素的权重分配变得不可控。
2. 每个模板必须能在 app/prompt_library/*.json 对应模型的 max_chars 限制内说清楚重点：先写完主体与核心动作，材质/布光/风格等修饰性描述放后面；如果信息多到装不下，优先裁剪修饰词而不是裁剪主体与动作，避免模型因截断而抓不住重点。
3. negative_prompt 必须覆盖以下几类常见崩坏点（不是泛泛的"低质量"）：①人体/手部解剖错误（如多指、融手）；②画面文字乱码或多余水印；③材质穿帮（塑料感皮肤、廉价反光）；④构图裁切主体、透视错乱；⑤过曝/欠曝、低分辨率锯齿。缺项要显式补全，不要只写一两个泛化词。
4. 不要堆砌"非常精美、超级好看、很高级"这类模型无法理解为具体参数的空泛形容词，统一换成具体的渲染介质/光源方向/材质反射率等可执行描述。

1. 严禁在模板中写死原素材的具体品牌、商品名、店名或特定人物身份。
2. 严禁使用“非常精美、大师级”等无效废话，必须精确到具体渲染介质（如 C4D/Octane 3D盲盒、微缩移轴、商业棚拍微距、水墨国风）、光源方向、材质反光特性和镜头焦段。
3. 严禁使用 Markdown 代码块包裹，只输出合法的纯 JSON。

【必须输出的 JSON 字段】
{
  "cn_prompt_template": "中文 AI 复刻模板（适配即梦/可灵）。必须包含：画风介质 + 构图景别 + 使用 {{核心主体}}、{{环境场景}}、{{核心动态/状态}}、{{品牌色调}} 占位符串联的主体描写 + 材质细节（如玻璃折射/皮肤纹理/水珠飞溅） + 精确布光（如轮廓光/丁达尔效应/柔光箱） + 镜头与运镜（若为视频，写明缓慢环绕/推进/粒子升腾等AI友好运镜）。",
  "en_prompt_template": "英文 AI 复刻模板（适配 Midjourney/Flux/Veo），与中文模板一一对应，使用 {{SUBJECT}}、{{SCENE}}、{{ACTION}}、{{COLOR_PALETTE}} 占位符，末尾附带画幅与风格参数建议。",
  "negative_prompt": "高密度防崩坏负面词（中文+英文通用，针对该画风精准规避：如塑料感皮肤、畸形手指、乱码文字、多余肢体、构图杂乱、过曝、低画质水印等）。",
  "l1": "AI创作",
  "l2": "最适合复刻的行业（从 水果店/餐饮美食/茶饮烘焙/服装鞋包/3C数码/美业丽人/家居百货/通用 中选一）",
  "l3": "视觉风格（从 写实/高质感商业风/娃娃屋/赛博朋克/复古胶片/国风/动漫/极简高级 中选一）",
  "ai_production_spec": {
    "art_medium": "核心渲染介质与画风（如：C4D+OC微缩3D粘土风 / 8K商业棚拍写实 / 赛博霓虹全息 / 胶片人像）",
    "lighting_and_material": "布光与材质公式（主光/轮廓光方向、色温、核心材质质感与景深控制）",
    "composition_and_ratio": "构图法则与推荐画幅（如：中心对称留白-适合电商1:1主图 / 俯视等距微缩-适合小红书3:4 / 竖屏视觉冲击-适合抖音9:16）",
    "recommended_workflow": "推荐生成链路（如：文生图直出 / 垫客户产品实拍图做图生图换景 / 首尾帧图生视频 / 参考图锁人物一致性）",
    "recommended_models": "首选工具组合（如：即梦AI / Midjourney+可灵 / Flux+ComfyUI）",
    "text_layout_tip": "后期排版建议（画面哪里预留了安全留白区，方便在剪映/PS里贴客户真实Logo和价格，避免AI生成乱码文字）"
  }
}"""


def build_ai_analysis_prompt(item: dict | None = None, context_text: str = "") -> str:
    it = item or {}
    parts = [x for x in (
        f"标题：{it.get('title')}" if it.get("title") else "",
        f"文案/备注：{it.get('user_note')}" if it.get("user_note") else "",
        f"平台：{it.get('platform')}" if it.get("platform") else "",
        f"原链：{it.get('source_url')}" if it.get("source_url") else "",
        f"媒体类型：{it.get('media_type')}" if it.get("media_type") else "",
        f"时长：{it.get('duration')}秒" if it.get("duration") else "",
    ) if x]
    ctx = (context_text or "").strip() or ("\n".join(parts) if parts else "无额外文案，请仅依据画面、材质、布光与渲染风格分析")
    return AI_ANALYSIS_PROMPT_TEMPLATE.replace("{context_text}", ctx)


IMAGE_ANALYSIS_PROMPT_TEMPLATE = """你是资深商业平面视觉总监、电商高点击主图设计师与 AI 提示词专家（精通即梦、Midjourney、Flux、ComfyUI 及商业修图排版）。
【提示词结构与质量要求（参考 Google Veo / Midjourney / Runway 官方提示词指南的通用槽位顺序）】
1. cn_prompt_template / en_prompt_template 内部按"主体 → 核心场景/环境 → 构图与视角 → 光线与材质 → 色彩与风格"的顺序组织，顺序错位会让模型对元素的权重分配变得不可控；文字排版安全区放在风格之后单独说明。
2. 控制在 app/prompt_library/*.json 对应模型的 max_chars 限制内：优先保证主体与构图写清楚，材质/色彩等修饰性描述放后面，超长时先裁剪修饰词。
3. negative_prompt 必须覆盖：①乱码文字/多余水印；②主体变形或透视错乱；③廉价塑料反光/低分辨率锯齿；④构图裁切主体、背景杂乱；⑤低画质水印等。不要只写一两个泛化词。
4. 不要堆砌"非常精美、超级好看、很高级"这类空泛形容词，统一换成具体的构图法则/光源方向/材质反射率等可执行描述。

下面提供一张商业参考图片（电商主图、小红书种草图、实体店宣传海报或产品精修图）及原帖参考信息：{context_text}

【核心任务：剥离原商品，提取可跨行业复刻的商业视觉与版式模板】
目标不是描述图里画了什么，而是精准反推出它的“制作工艺（AI创作/虚实合成/实拍后期）、构图几何、视觉焦点、布光材质、色彩搭配、文字排版安全区与垫图融合方式”，并将具体商品、店名、价格、文案全部抽象为可替换的 {{占位符}}，使这套模板能直接套壳复刻到完全不同的实体店或电商产品上。

【严禁事项】
1. 严禁在提示词模板中写死原图的具体品牌、商品名、店名或价格数字。
2. 严禁让 AI 直接生成大段复杂中文小字（极易乱码），必须明确区分“画面主体区”与“留白排版区”。
3. 严禁使用 Markdown 代码块包裹，只输出合法的纯 JSON。

【必须输出的 JSON 字段】
{
  "l1": "制作类型（从 AI创作 / 虚实合成 / 实拍后期 中三选一）",
  "l2": "最适合复刻的行业（从 水果店/餐饮美食/茶饮烘焙/服装鞋包/3C数码/美业丽人/家居百货/通用 中选一）",
  "l3": "视觉风格（从 写实/高质感商业风/极简高级/烟火气探店/国风/复古胶片/赛博朋克/娃娃屋 中选一）",
  "cn_prompt_template": "中文 AI 生图/换景/精修提示词模板（适配即梦/可灵）。包含：拍摄或渲染介质 + 构图视角 + 使用 {{核心主体}}、{{环境场景}}、{{核心卖点道具}}、{{品牌主色调}} 占位符串联的画面描写 + 布光与材质细节 + 明确的留白要求（如：画面上方1/3纯色/虚化留白，无任何文字水印）。",
  "en_prompt_template": "英文 AI 提示词模板（适配 Midjourney/Flux），与中文模板一一对应，使用 {{SUBJECT}}、{{SCENE}}、{{PROPS}}、{{COLOR_PALETTE}} 占位符，末尾附带推荐画幅参数（如 --ar 3:4 或 --ar 1:1）。",
  "negative_prompt": "高密度防崩坏负面词（如：乱码文字、多余水印、主体畸形、透视错乱、廉价塑料反光、背景杂乱、构图裁切主体、低分辨率）。",
  "image_commercial_spec": {
    "usage_type": "商业用途与画幅（电商高点击主图 1:1 / 小红书爆款封面 3:4 / 朋友圈竖版海报 9:16 / 详情页卖点图）",
    "composition_and_focus": "构图法则与视觉焦点（如：中心大特写+底部倒影 / 左图右文黄金分割 / 对角线冲击构图）",
    "color_and_lighting": "配色公式与布光（如：暖橙高饱和食欲感+侧逆光勾边 / 莫兰迪高级灰+柔光箱漫反射）",
    "product_integration_mode": "工艺执行方式（AI创作：文生图直出 / 虚实合成：客户实拍产品抠图+AI重绘光影背景 / 实拍后期：原图调色精修+平面排版）",
    "text_safe_zone": "文字排版留白区与后期层级：明确画面哪块区域留白，以及主标题、卖点标签、价格角标的排版位置与字号层级",
    "retouch_and_design_steps": "后期精修与排版要点（如：拉高暖色饱和度、增强食物表面高光、用粗体无衬线大字叠在左上角留白区）",
    "client_material_needed": "接单需客户提供的原始素材（如：AI创作填无需原图仅需卖点；虚实合成/实拍后期写明手机拍摄角度、光线与无遮挡要求）"
  }
}"""


def build_image_analysis_prompt(item: dict | None = None, context_text: str = "") -> str:
    it = item or {}
    parts = [x for x in (
        f"标题：{it.get('title')}" if it.get("title") else "",
        f"文案/备注：{it.get('user_note')}" if it.get("user_note") else "",
        f"平台：{it.get('platform')}" if it.get("platform") else "",
        f"原链：{it.get('source_url')}" if it.get("source_url") else "",
    ) if x]
    ctx = (context_text or "").strip() or ("\n".join(parts) if parts else "无额外文案，请仅依据参考图片构图、布光、材质与版式分析")
    return IMAGE_ANALYSIS_PROMPT_TEMPLATE.replace("{context_text}", ctx)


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
        "按素材类型与来源选对应的专用拆解提示词：\n"
        "• 若为【商业图片】（单图）→ 使用 instructions.image_analysis_prompt：输出 l1（AI创作/虚实合成/实拍后期）、cn_prompt_template、en_prompt_template、negative_prompt 与 image_commercial_spec；\n"
        "• 若为【纯 AI 生成视频/视觉引擎】→ 使用 instructions.ai_analysis_prompt：输出 cn_prompt_template、en_prompt_template、negative_prompt、ai_production_spec 与 l1='AI创作'；\n"
        "• 若为【实拍剪辑 / 虚实合成视频】→ 使用 instructions.video_analysis_prompt：输出带 {{核心主体}} 等占位符的 prompt、hook_formula、storyboard_template、is_hybrid 与 hybrid_spec。",
        "同时补充 theme/title/l1/l2/l3/keywords/tags/editing_technique/voice_tone/subtitle_style/sticker_style，"
        "并给出 analysis_slots（subject, action, scene, camera, lighting, style, mood, audio, composition, "
        "frames{start,middle,end}, timeline[{start,end,desc}],英文版放 analysis_slots.en）。",
        "recreate_prompts：按 required_outputs 里的模型逐个写（可先调用 get_prompt_guide 看该模型的写法与已标记“好用”的参考案例）。",
        "real_shot 与 hybrid 还要写 edit_workflows：按剪辑/修图软件逐个写 AI 操控指令（可调用 get_edit_tool_guide）；hybrid 的工作流要包含 AI 部分生成与抠像合成步骤。",
        "调用 complete_inspiration 回写（带上 temp_video_token），临时视频会立即删除。",
    ]
    is_video = (item.get("media_type") or "") == "video"
    if is_video and normalize_source_kind(item.get("source_kind")) != "ai_generated":
        sl = item.get("analysis_slots") if isinstance(item.get("analysis_slots"), dict) else {}
        n_kf = len(sl.get("keyframes") or [])
        tr = sl.get("transcript") if isinstance(sl.get("transcript"), dict) else {}
        extra = [
            "【实拍 / 虚实视频拆解（必做）】" + CONTENT_TYPE_RULE,
            (f"已按镜头切换抽了 {n_kf} 张关键帧（item.keyframes，带时间点和图片地址），用它们判断镜头节奏、字幕/贴纸/特效出现的时间。"
             if n_kf else "没有关键帧（只有 3 帧或封面），节奏和时间点请标“推断”。"),
            ("已有自动语音转写（item.transcript.segments，带时间点）：以它为底稿校对台词，写进 post_production.narration.transcript。"
             if tr.get("segments") else f"没有自动语音转写（{tr.get('note') or '未配置'}）：能看完整视频就自己听写；只能看图就按画面字幕整理，并标“推断”。"),
            "回写字段：content_type、content_type_reason、post_production{editing_tricks, visual_effects, captions, stickers, voice, sfx, bgm, narration}；"
            "content_type=staged 时还要 shooting{shot_list, camera_setup, talent, product_display, scene_lighting, performance, client_shoot_script}；"
            "edit_workflows 至少一个软件写完整执行指令（≥200 字）。后端会检查，缺项会退回（ok=false, missing=[…]），补齐后再回写；"
            "确实无法补齐（如视频无声）时传 accept_incomplete=true 并在 analysis_error 说明原因。",
        ]
        steps[1:1] = extra
    sk = normalize_source_kind(item.get("source_kind"))
    is_vid = (item.get("media_type") or "") == "video" or mode in ("agent_full_video", "three_frames", "cover_only")
    out = {"steps": steps, "required_outputs": required_outputs(item.get("media_type") or "", sk),
           "catalog": catalog()}
    if not is_vid:
        out["image_analysis_prompt"] = build_image_analysis_prompt(item)
        if sk in ("ai_generated", ""):
            out["ai_analysis_prompt"] = build_ai_analysis_prompt(item)
            if not sk:
                out["prompt_routing"] = "商业图片默认按 image_analysis_prompt 拆解（覆盖 AI创作/虚实合成/实拍后期 及排版安全区）；纯 AI 渲染画风也可同时结合 ai_analysis_prompt。"
    elif sk == "ai_generated":
        out["ai_analysis_prompt"] = build_ai_analysis_prompt(item)
    elif sk in ("real_shot", "hybrid"):
        out["video_analysis_prompt"] = build_video_analysis_prompt(item)
    else:
        out["prompt_routing"] = "先判断视频来源：纯 AI 生成视频请按 ai_analysis_prompt 拆解；实拍剪辑或虚实合成视频请按 video_analysis_prompt 拆解。"
        out["ai_analysis_prompt"] = build_ai_analysis_prompt(item)
        out["video_analysis_prompt"] = build_video_analysis_prompt(item)
    return out


def claim_item(item_id: str, capability: str = "auto", ttl: int = TEMP_TTL) -> dict:
    """MCP 智能体领取一条待处理灵感。capability='video' 表示能读完整视频；'images' / 'auto' 只看图。"""
    item = db.get_item(item_id)
    if not item:
        return {"ok": False, "error": "没找到这个编号"}
    if item.get("analysis_status") == "done":
        mode = item.get("analysis_mode") or ("image" if item.get("media_type") != "video" else "three_frames")
        return {"ok": True, "already_done": True, "item": item, "analysis_mode": mode,
                "temp_video_token": "", "temp_video_path": "", "temp_video_ttl_seconds": 0,
                "instructions": agent_instructions(item, mode)}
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


def _apply_fields(item: dict, data: dict, actor: str = "agent") -> dict:
    if "note" in data and "user_note" not in data and data["note"] is not None:
        data = {**data, "user_note": data["note"]}
    for k in EDITABLE:
        if k in ("prompt", "prompt_source"):
            continue   # 交给 apply_prompt_rules：原文保留 + 来源不被覆盖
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
                    val = {"text": val.strip()}
                elif isinstance(val, dict) and not val.get("text"):
                    for alt in ("prompt", "content", "value", "cn", "en"):
                        if val.get(alt):
                            val = {**val, "text": str(val[alt]).strip()}
                            break
                if isinstance(val, dict) and str(val.get("text") or "").strip():
                    val.setdefault("by", "agent")
                    val["updated_at"] = _now()
                    merged[str(key)] = val
            item[k] = merged
    slots = dict(item.get("analysis_slots") or {})
    if data.get("cn_prompt_template"):
        cn_t = str(data["cn_prompt_template"]).strip()
        slots["cn_prompt_template"] = cn_t
    if data.get("en_prompt_template"):
        en_t = str(data["en_prompt_template"]).strip()
        slots["en_prompt_template"] = en_t
        en_slot = dict(slots.get("en") or {}) if isinstance(slots.get("en"), dict) else {}
        en_slot.setdefault("prompt", en_t)
        slots["en"] = en_slot
    if data.get("negative_prompt"):
        slots["negative_prompt"] = str(data["negative_prompt"]).strip()
    if data.get("ai_production_spec"):
        aspec = _json_obj(data["ai_production_spec"])
        if aspec:
            slots["ai_production_spec"] = aspec
            if aspec.get("lighting_and_material") and not slots.get("lighting"):
                slots["lighting"] = str(aspec["lighting_and_material"])
            if aspec.get("composition_and_ratio") and not slots.get("composition"):
                slots["composition"] = str(aspec["composition_and_ratio"])
            if not item.get("source_kind") and "l1" not in data and "is_hybrid" not in data:
                item["source_kind"] = "ai_generated"
    if data.get("image_commercial_spec"):
        ics = _json_obj(data["image_commercial_spec"])
        if ics:
            slots["image_commercial_spec"] = ics
            if ics.get("composition_and_focus") and not slots.get("composition"):
                slots["composition"] = str(ics["composition_and_focus"])
            if ics.get("color_and_lighting") and not slots.get("lighting"):
                slots["lighting"] = str(ics["color_and_lighting"])
    if data.get("content_type") is not None and str(data.get("content_type")).strip():
        ct = normalize_content_type(data["content_type"])
        if ct:
            slots["content_type"] = ct
    if data.get("content_type_reason"):
        slots["content_type_reason"] = str(data["content_type_reason"]).strip()
    for key in ("post_production", "shooting"):
        if data.get(key):
            obj = _json_obj(data[key])
            if obj:
                slots[key] = {**(slots.get(key) if isinstance(slots.get(key), dict) else {}), **obj}
    if data.get("hook_formula"):
        slots["hook_formula"] = str(data["hook_formula"]).strip()
    if data.get("storyboard_template"):
        slots["storyboard_template"] = str(data["storyboard_template"]).strip()
    if data.get("hybrid_spec"):
        hs = _json_obj(data["hybrid_spec"])
        if hs:
            slots["hybrid_spec"] = hs
    if "is_hybrid" in data and data["is_hybrid"] is not None:
        raw_ih = data["is_hybrid"]
        is_hy = raw_ih if isinstance(raw_ih, bool) else str(raw_ih).strip().lower() in ("1", "true", "yes", "是")
        slots["is_hybrid"] = is_hy
        if "source_kind" not in data:
            if is_hy:
                item["source_kind"] = "hybrid"
            elif item.get("source_kind") != "ai_generated":
                item["source_kind"] = "real_shot"
    hs_cur = slots.get("hybrid_spec") if isinstance(slots.get("hybrid_spec"), dict) else {}
    if hs_cur and not slots.get("segments") and (item.get("source_kind") == "hybrid" or slots.get("is_hybrid")):
        segs = []
        if hs_cur.get("real_shot_checklist"):
            segs.append({"start": "", "end": "", "kind": "real", "desc": str(hs_cur["real_shot_checklist"])})
        if hs_cur.get("ai_generation_task") and str(hs_cur["ai_generation_task"]).strip() != "无":
            segs.append({"start": "", "end": "", "kind": "ai", "desc": str(hs_cur["ai_generation_task"])})
        if segs:
            slots["segments"] = segs
    if slots:
        item["analysis_slots"] = slots
    apply_prompt_rules(item, data, actor=actor)
    if str(data.get("l1") or "").strip() and "source_kind" not in data and "is_hybrid" not in data:
        item["source_kind"] = ""   # 只改了一层分类：按一层反推来源
    return align_l1_kind(item)


VISUAL_KEYS = ("frame_start", "frame_middle", "frame_end", "preview_path", "original_path")


def has_visual(item: dict) -> bool:
    """素材是否有任何可展示的画面（3 帧 / 预览图 / 原图）。"""
    return any(str((item or {}).get(k) or "").strip() for k in VISUAL_KEYS)


def complete_item(item_id: str, data: dict, temp_video_token: str = "") -> dict:
    item = db.get_item(item_id)
    if not item:
        return {"ok": False, "error": "没找到这个编号"}
    if item.get("analysis_status") == "queued" and not has_visual(item):
        item = prepare_item(item_id)
    data = data or {}
    item = _apply_fields(item, data, actor="agent")
    if data.get("analysis_mode"):
        item["analysis_mode"] = str(data["analysis_mode"])
    if (item.get("title") or "") == "待智能体拆解" and item.get("theme"):
        item["title"] = item["theme"][:30]
    if not has_visual(item):
        # 下载失败、一张画面都没有：不允许完成（accept_incomplete 也不行），否则客户展厅会出现空卡片。
        # 保持“失败”留在待处理队列，修好下载后在工作台点「重新排队」重新处理。
        why = "没有任何画面（视频 / 图片下载失败），不能完成入库：请修好下载通道后在工作台「🧩 待处理」里点「重新排队」"
        prev = str(item.get("analysis_error") or "").strip()
        extra_err = str(data.get("analysis_error") or "").strip()
        parts_err = [why]
        for seg in (extra_err, prev):
            if seg and seg not in parts_err and seg not in why:
                parts_err.append(seg)
        item["analysis_status"] = "failed"
        item["analysis_error"] = "\n".join(parts_err)
        if temp_video_token:
            cleanup_temp_video(temp_video_token)
        cleanup_temp_for_item(item_id)
        _drop_pending(item_id)
        saved = save_item(item)
        return {"ok": False, "no_media": True, "item": saved,
                "error": why + "。不要强制完成，向用户报告失败原因（analysis_error 里的解析记录）即可。"}
    gaps = list(breakdown_gaps(item) or [])
    has_any_recreate = bool(
        (item.get("recreate_prompts") or {})
        or (item.get("edit_workflows") or {})
        or str(item.get("prompt") or "").strip()
        or str((item.get("analysis_slots") or {}).get("cn_prompt_template") or "").strip()
    )
    if not has_any_recreate and not any("recreate_prompts" in g for g in gaps):
        gaps.append("recreate_prompts（AI 复刻提示词：按 required_outputs 里的模型逐个写）")
    accept = str(data.get("accept_incomplete") or "").strip().lower() in ("1", "true", "yes", "是")
    slots = dict(item.get("analysis_slots") or {}) if isinstance(item.get("analysis_slots"), dict) else {}
    if gaps and not accept:
        # 退回给智能体：已写的内容先保存，任务保持未完成，临时视频也先不删（同一个 token 还能继续看）
        slots["breakdown_missing"] = gaps
        item["analysis_slots"] = slots
        item["analysis_error"] = "拆解不完整，已退回智能体补充：缺 " + "；".join(gaps)
        saved = save_item(item)
        return {"ok": False, "incomplete": True, "missing": gaps, "item": saved,
                "error": "拆解不完整，请补齐后再调用 complete_inspiration（同一个 temp_video_token 仍可用）：缺 " + "；".join(gaps)
                         + "。确实无法补齐时传 accept_incomplete=true，并在 analysis_error 写明原因。"}
    if gaps:
        slots["breakdown_missing"] = gaps
    else:
        slots.pop("breakdown_missing", None)
    if slots:
        item["analysis_slots"] = slots
    item["analysis_status"] = "done"
    item["analysis_error"] = str(data.get("analysis_error") or "")
    if gaps:
        item["analysis_error"] = (item["analysis_error"] + "\n" if item["analysis_error"] else "") + "拆解待补充：" + "；".join(gaps)
    if temp_video_token:
        cleanup_temp_video(temp_video_token)
    cleanup_temp_for_item(item_id)
    _drop_pending(item_id)
    return {"ok": True, "item": save_item(item)}


def update_item_fields(item_id: str, data: dict, actor: str = "creator") -> dict:
    item = db.get_item(item_id)
    if not item:
        return {"ok": False, "error": "没找到这个编号"}
    item = _apply_fields(item, data or {}, actor=actor)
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
    try:
        from .search import clear_cache as _clear_search_cache
        _clear_search_cache()
    except Exception:
        logger.debug("delete_item: 清理搜索缓存失败", exc_info=True)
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
    out["breakdown_missing"] = res.get("breakdown_missing", [])
    return out


_ONE_STEP_KEYS = ("cn_prompt_template", "en_prompt_template", "recreate_prompts", "edit_workflows",
                  "ai_production_spec", "image_commercial_spec", "hybrid_spec", "storyboard_template", "post_production")


def _has_full_analysis(meta: dict) -> bool:
    """调用时已经带上拆解结果 → 一步入库直接完成。仅传 cn_prompt_template（或任一模板/复刻包字段）也算。"""
    m = meta or {}
    if any(m.get(k) for k in _ONE_STEP_KEYS):
        return True
    sl = m.get("analysis_slots")
    if isinstance(sl, dict) and any(sl.get(k) for k in ("cn_prompt_template", "en_prompt_template")):
        return True
    return bool(m.get("prompt") and (m.get("l1") or m.get("l2") or m.get("l3") or m.get("source_kind")
                                     or m.get("is_hybrid") is not None))


def ingest_url(url: str, meta: dict | None = None, keep_temp_video: bool = True) -> dict:
    meta = dict(meta or {})
    item = create_drop_task(url=url, meta=meta)
    res = claim_item(item["id"], "video" if keep_temp_video else "images")
    if res.get("ok") and _has_full_analysis(meta):
        done = complete_item(item["id"], meta, temp_video_token=res.get("temp_video_token", ""))
        res = {**res, "item": done["item"], "breakdown_missing": done.get("missing", [])}
        if done.get("ok"):
            res["temp_video_token"] = ""
            res["temp_video_path"] = ""
            res["temp_video_ttl_seconds"] = 0
    return _flatten(res)


def ingest_file(src_path: Path, filename: str = "", meta: dict | None = None, keep_temp_video: bool = True,
                is_temp: bool = False) -> dict:
    meta = dict(meta or {})
    item = create_drop_task(src_path=Path(src_path), filename=filename, meta=meta, is_temp=is_temp)
    res = claim_item(item["id"], "video" if keep_temp_video else "images")
    if res.get("ok") and _has_full_analysis(meta):
        done = complete_item(item["id"], meta, temp_video_token=res.get("temp_video_token", ""))
        res = {**res, "item": done["item"], "breakdown_missing": done.get("missing", [])}
        if done.get("ok"):
            res["temp_video_token"] = ""
            res["temp_video_path"] = ""
            res["temp_video_ttl_seconds"] = 0
    return _flatten(res)
