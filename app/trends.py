"""每日热门风向引擎（v3.7）：后台定时拉取缓存 + 客户只读防浪费 + 创作者自由拉取。

设计原则：
  * 客户界面只能读取本地缓存的每日定时热门（消耗 0 次 API），不能手动刷新或自定义搜索；
  * 创作者工作台可以随时切换平台/分类手动刷新，或输入任意自定义关键词拉取爆款参考；
  * 后台守护线程默认每 24 小时（每日一次）自动刷新默认商业垂类榜单；
  * 触发月度预算熔断或未配置 TikHub 时，自动回退展示本地素材库中的热门精选，展厅永不开天窗。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import db
from .config import get_data_dir
from .resolver import _resolver_cfg, _tikhub_req
from .settings import load_settings, save_settings
from .tikhub_meter import allow_tikhub, record_usage

_LOCK = threading.Lock()
_SCHED_STARTED = False

TREND_PLATFORMS = [
    {"id": "douyin", "label": "抖音热门"},
    {"id": "xiaohongshu", "label": "小红书热门"},
    {"id": "bilibili", "label": "B站热门"},
    {"id": "tiktok", "label": "TikTok 热门"},
]

# 商业垂类（过滤娱乐八卦，贴合实体店与电商接单）
COMMERCIAL_CATEGORIES = [
    {"id": "all", "label": "综合商业爆款", "keyword": "探店 种草 爆款"},
    {"id": "food", "label": "餐饮美食/茶饮", "keyword": "美食探店 团购"},
    {"id": "fruit", "label": "水果生鲜/烘焙", "keyword": "水果店 烘焙"},
    {"id": "fashion", "label": "服装鞋包/穿搭", "keyword": "穿搭 服装"},
    {"id": "beauty", "label": "美业丽人/美妆", "keyword": "美甲 美发 美妆"},
    {"id": "digital", "label": "3C数码/好物", "keyword": "数码 测评 开箱"},
    {"id": "home", "label": "家居百货/本地生活", "keyword": "家居 好物 实体店"},
]


TREND_PLATFORM_IDS = tuple(p["id"] for p in TREND_PLATFORMS)


def _normalize_platforms(raw: Any) -> list[str]:
    if isinstance(raw, str):
        items = [x.strip().lower() for x in raw.replace("，", ",").split(",") if x.strip()]
    elif isinstance(raw, (list, tuple, set)):
        items = [str(x).strip().lower() for x in raw if str(x).strip()]
    else:
        items = []
    valid = []
    for p in items:
        if p in TREND_PLATFORM_IDS and p not in valid:
            valid.append(p)
    return valid


def trends_cfg() -> dict[str, Any]:
    st = dict(load_settings().get("trends") or {})
    try:
        interval = max(1, min(int(st.get("interval_hours", 24)), 720))
    except Exception:
        interval = 24
    try:
        hour = max(0, min(int(st.get("refresh_hour", 8)), 23))
    except Exception:
        hour = 8
    def_plat = str(st.get("default_platform") or "douyin").strip().lower()
    if def_plat not in TREND_PLATFORM_IDS:
        def_plat = "douyin"
    plats = _normalize_platforms(st.get("platforms")) or ["douyin", "xiaohongshu"]
    return {
        "auto_daily": bool(st.get("auto_daily", True)),
        "interval_hours": interval,
        "refresh_hour": hour,
        "default_platform": def_plat,
        "platforms": plats,
    }


def update_trends_cfg(patch: dict[str, Any]) -> dict[str, Any]:
    cur = trends_cfg()
    if "auto_daily" in patch:
        cur["auto_daily"] = bool(patch["auto_daily"])
    if "interval_hours" in patch:
        try:
            cur["interval_hours"] = max(1, min(int(patch["interval_hours"]), 720))
        except Exception:
            pass
    if "refresh_hour" in patch:
        try:
            cur["refresh_hour"] = max(0, min(int(patch["refresh_hour"]), 23))
        except Exception:
            pass
    if "default_platform" in patch:
        dp = str(patch["default_platform"] or "").strip().lower()
        if dp in TREND_PLATFORM_IDS:
            cur["default_platform"] = dp
    if "platforms" in patch:
        plats = _normalize_platforms(patch["platforms"])
        if plats:
            cur["platforms"] = plats
    save_settings({"trends": cur})
    return cur


def _cache_path() -> Path:
    d = get_data_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "hot_trends_cache.json"


def _read_cache() -> dict[str, Any]:
    p = _cache_path()
    base: dict[str, Any] = {"active_platform": "", "last_auto_epoch": 0.0, "last_auto_day": "", "platforms": {}}
    if p.is_file():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                if isinstance(d.get("platforms"), dict):
                    base["active_platform"] = str(d.get("active_platform") or "")
                    base["last_auto_epoch"] = float(d.get("last_auto_epoch") or 0.0)
                    base["last_auto_day"] = str(d.get("last_auto_day") or "")
                    for k, v in d["platforms"].items():
                        if k in TREND_PLATFORM_IDS and isinstance(v, dict):
                            base["platforms"][k] = v
                elif isinstance(d.get("items"), list):
                    # 兼容旧单平台缓存格式：自动迁移为分平台缓存
                    old_p = str(d.get("platform") or "douyin").strip().lower()
                    if old_p not in TREND_PLATFORM_IDS:
                        old_p = "douyin"
                    base["active_platform"] = old_p
                    base["last_auto_day"] = str(d.get("updated_day") or "")
                    base["platforms"][old_p] = {
                        "updated_at": d.get("updated_at") or "",
                        "updated_day": d.get("updated_day") or "",
                        "platform": old_p,
                        "source": d.get("source") or "cache",
                        "note": d.get("note") or "",
                        "items": d.get("items") or [],
                    }
        except Exception:
            pass
    return base


def _write_cache(cache_root: dict[str, Any]) -> None:
    p = _cache_path()
    tmp = p.with_name(f"{p.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    tmp.write_text(json.dumps(cache_root, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _write_platform_cache(platform: str, payload: dict[str, Any], *, mark_auto: bool = False) -> dict[str, Any]:
    with _LOCK:
        root = _read_cache()
        plats = dict(root.get("platforms") or {})
        plats[platform] = {
            "updated_at": payload.get("updated_at") or "",
            "updated_day": payload.get("updated_day") or "",
            "platform": platform,
            "source": payload.get("source") or "cache",
            "note": payload.get("note") or "",
            "items": payload.get("items") or [],
        }
        root["platforms"] = plats
        root["active_platform"] = platform
        if mark_auto:
            root["last_auto_epoch"] = time.time()
            root["last_auto_day"] = datetime.now().strftime("%Y-%m-%d")
        _write_cache(root)
        return root


def _cached_summary(root: dict[str, Any]) -> dict[str, dict[str, Any]]:
    plats = root.get("platforms") or {}
    out: dict[str, dict[str, Any]] = {}
    for p in TREND_PLATFORMS:
        pid = p["id"]
        entry = plats.get(pid) or {}
        items = entry.get("items") or []
        src = str(entry.get("source") or "")
        out[pid] = {
            "label": p["label"],
            "count": len(items) if src != "local_fallback" else 0,
            "updated_at": entry.get("updated_at") or "",
            "source": src or "empty",
        }
    return out


def _fallback_local_items(limit: int = 20) -> list[dict[str, Any]]:
    """无 TikHub Key 或触发熔断时的兜底：展示本库已入库的精选案例。"""
    rows = db.list_items({"status": "done"}, limit=limit)
    out = []
    for idx, it in enumerate(rows, 1):
        out.append({
            "rank": idx,
            "id": f"local_{it.get('id', idx)}",
            "title": it.get("title") or "精选参考案例",
            "author": it.get("author") or "",
            "platform": it.get("platform") or "本地精选",
            "category": it.get("l2") or "通用",
            "hot_value": "本库精选",
            "cover": it.get("preview_path") or it.get("frame_middle") or "",
            "is_local_cover": True,
            "source_url": it.get("source_url") or "",
            "local_item_id": it.get("id") or "",
        })
    return out


_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _https_cover(u: str) -> str:
    s = str(u or "").strip()
    if s.startswith("//"):
        s = "https:" + s
    elif s.startswith("http://") and "hdslb.com" in s:
        s = "https://" + s[len("http://"):]
    return s


def _find_cand_list(obj: Any, depth: int = 0) -> list | None:
    if depth > 4:
        return None
    if isinstance(obj, list):
        return obj if obj else None
    if isinstance(obj, dict):
        for k in (
            "aweme_list", "search_item_list", "objs", "trending_list", "word_list",
            "trending_search_words", "noteList", "result", "list", "items", "notes",
            "itemList", "video_list", "data",
        ):
            v = obj.get(k)
            if isinstance(v, list) and v:
                return v
        for k in ("data", "result"):
            sub = obj.get(k)
            if isinstance(sub, dict):
                hit = _find_cand_list(sub, depth + 1)
                if hit:
                    return hit
    return None


def _extract_list_items(raw: Any, platform: str, category: str) -> list[dict[str, Any]]:
    """兼容 TikHub 各平台榜单/搜索返回结构，精准提取并拼装可正常打开的原始链接（v3.7.5 修复版）。"""
    from urllib.parse import quote

    data = raw.get("data") if isinstance(raw, dict) else raw
    cand = None
    if isinstance(data, list):
        cand = data
    elif isinstance(data, dict):
        for k in ("aweme_list", "data", "list", "items", "word_list", "video_list", "notes", "itemList", "billboard_data"):
            v = data.get(k)
            if isinstance(v, list) and v:
                cand = v
                break
        if cand is None and isinstance(data.get("data"), dict):
            for k in ("aweme_list", "list", "items", "video_list", "word_list", "billboard_data", "notes"):
                v = data["data"].get(k)
                if isinstance(v, list) and v:
                    cand = v
                    break
    if not cand:
        return []

    out = []
    for idx, x in enumerate(cand[:30], 1):
        if not isinstance(x, dict):
            continue
        # 兼容常见嵌套结构（抖音 aweme_info / 小红书 note_card）
        obj = x.get("aweme_info") if isinstance(x.get("aweme_info"), dict) else x
        note_card = obj.get("note_card") if isinstance(obj.get("note_card"), dict) else {}

        title = str(
            obj.get("desc")
            or obj.get("title")
            or note_card.get("display_title")
            or note_card.get("title")
            or obj.get("word")
            or obj.get("sentence")
            or ""
        ).strip()
        if not title:
            continue

        # 提取各平台真实作品 ID
        raw_aweme_id = str(obj.get("aweme_id") or "").strip()
        raw_bvid = str(obj.get("bvid") or "").strip()
        raw_note_id = str(obj.get("note_id") or note_card.get("note_id") or obj.get("id") or "").strip()
        item_id = raw_aweme_id or raw_bvid or raw_note_id or str(obj.get("item_id") or obj.get("sentence_id") or idx)

        # 提取作者信息
        author_obj = (
            obj.get("author") if isinstance(obj.get("author"), dict)
            else (note_card.get("user") if isinstance(note_card.get("user"), dict)
                  else (obj.get("user") if isinstance(obj.get("user"), dict)
                        else (obj.get("owner") if isinstance(obj.get("owner"), dict) else {})))
        )
        author = str(author_obj.get("nickname") or author_obj.get("nick_name") or author_obj.get("name") or author_obj.get("unique_id") or "").strip()
        unique_id = str(author_obj.get("unique_id") or "").strip()

        # 精准提取或拼装可打开的原始链接（修复抖音 404 及其他平台无链接问题）
        share_info = obj.get("share_info") if isinstance(obj.get("share_info"), dict) else {}
        url = str(
            obj.get("share_url")
            or share_info.get("share_url")
            or obj.get("short_link_v2")
            or obj.get("short_link")
            or obj.get("url")
            or obj.get("link")
            or ""
        ).strip()
        if url and not url.startswith(("http://", "https://")):
            url = ""

        if platform == "douyin":
            # 只有明确存在 18~20 位纯数字 aweme_id（真实视频）才拼 /video/，避免把热搜词条 sentence_id 误拼成死链
            if raw_aweme_id.isdigit() and len(raw_aweme_id) >= 18:
                url = f"https://www.douyin.com/video/{raw_aweme_id}"
            elif not url or "/video/" in url and not (raw_aweme_id.isdigit() and len(raw_aweme_id) >= 18):
                url = f"https://www.douyin.com/search/{quote(title[:30])}"
        elif platform == "xiaohongshu":
            if not url and raw_note_id and len(raw_note_id) >= 16:
                xsec = str(obj.get("xsec_token") or note_card.get("xsec_token") or "").strip()
                url = f"https://www.xiaohongshu.com/explore/{raw_note_id}" + (f"?xsec_token={quote(xsec)}&xsec_source=pc_feed" if xsec else "")
            elif not url:
                url = f"https://www.xiaohongshu.com/search_result?keyword={quote(title[:30])}"
        elif platform == "bilibili":
            if raw_bvid.startswith("BV"):
                url = f"https://www.bilibili.com/video/{raw_bvid}"
            elif not url and str(obj.get("aid") or "").isdigit():
                url = f"https://www.bilibili.com/video/av{obj.get('aid')}"
        elif platform == "tiktok":
            tid = raw_aweme_id or (str(obj.get("id") or "").strip() if str(obj.get("id") or "").strip().isdigit() else "")
            if not url and tid:
                if unique_id:
                    url = f"https://www.tiktok.com/@{unique_id}/video/{tid}"
                else:
                    url = f"https://www.tiktok.com/t/{tid}"

        # 提取封面图
        video = obj.get("video") if isinstance(obj.get("video"), dict) else {}
        cover = ""
        for ck in ("cover", "origin_cover", "dynamic_cover"):
            cv = video.get(ck)
            if isinstance(cv, dict) and cv.get("url_list"):
                cover = str(cv["url_list"][0])
                break
        if not cover:
            wc = obj.get("word_cover")
            if isinstance(wc, dict) and wc.get("url_list"):
                cover = str(wc["url_list"][0])
        if not cover and isinstance(note_card.get("cover"), dict):
            cover = str(note_card["cover"].get("url_default") or note_card["cover"].get("url") or "").strip()
        if not cover:
            cover = str(obj.get("cover") or obj.get("pic") or obj.get("thumbnail") or "").strip()

        stats = obj.get("statistics") if isinstance(obj.get("statistics"), dict) else {}
        interact = note_card.get("interact_info") if isinstance(note_card.get("interact_info"), dict) else {}
        stat_b = obj.get("stat") if isinstance(obj.get("stat"), dict) else {}
        digg = (
            stats.get("digg_count")
            or interact.get("liked_count")
            or stat_b.get("view")
            or obj.get("hot_value")
            or obj.get("play")
            or obj.get("likes")
            or ""
        )
        if isinstance(digg, (int, float)) and digg >= 10000:
            hot_str = f"{digg / 10000:.1f}w"
        else:
            hot_str = str(digg) if digg else f"TOP {idx}"

        # v3.7.7-douyin-hot-fix
        if platform == "douyin" and ("douyin.com/hot/" in url or not __import__("re").search(r"douyin\.com/video/\d{18,}", url)):
            url = f"https://www.douyin.com/search/{__import__('urllib.parse', fromlist=['quote']).quote(title[:30])}"
        out.append({
            "rank": idx,
            "id": f"trend_{platform}_{item_id}",
            "title": title[:80],
            "author": author[:40],
            "platform": platform,
            "category": category or "每日热门风向",
            "hot_value": hot_str,
            "cover": cover,
            "is_local_cover": False,
            "source_url": url,
        })
    return out


def _fetch_one_platform(platform: str, *, mark_auto: bool = False) -> dict[str, Any]:
    """v3.7.8 恢复：拉取单个平台每日热门并写入分桶缓存。"""
    platform = (platform or trends_cfg().get("default_platform") or "douyin").strip().lower()
    key = _resolver_cfg().get("tikhub_api_key", "")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    today = datetime.now().strftime("%Y-%m-%d")
    with _LOCK:
        cache = _read_cache()
    if not isinstance(cache, dict):
        cache = {}
    buckets = cache.get("platforms")
    if not isinstance(buckets, dict):
        buckets = {}

    if not key:
        items = _fallback_local_items(20)
        entry = {
            "updated_at": now_str,
            "updated_day": today,
            "platform": platform,
            "source": "local_fallback",
            "note": "未配置 TikHub API Key，当前展示本库精选案例",
            "items": items,
        }
        with _LOCK:
            cache = _read_cache()
            buckets = dict(cache.get("platforms") or {})
            buckets[platform] = entry
            cache["platforms"] = buckets
            cache["active_platform"] = platform
            _write_cache(cache)
        return {"ok": True, **entry}

    ok_budget, reason = allow_tikhub("trends")
    if not ok_budget:
        old_items = (buckets.get(platform) or {}).get("items") or cache.get("items") or _fallback_local_items(20)
        return {"ok": False, "error": reason, "platform": platform, "updated_at": cache.get("updated_at", ""), "items": old_items}

    endpoints_map = {
        "douyin": [
            ("GET", "/api/v1/douyin/billboard/fetch_hot_video_list", {"page": 1, "page_size": 20}, None),
            ("POST", "/api/v1/douyin/search/fetch_general_search_v1", None, {"keyword": "探店 种草 爆款", "cursor": 0, "sort_type": "1"}),
            ("GET", "/api/v1/douyin/billboard/fetch_hot_rise_list", {"page": 1, "page_size": 20}, None),
            ("GET", "/api/v1/douyin/billboard/fetch_hot_total_list", {"page": 1, "page_size": 20}, None),
        ],
        "xiaohongshu": [
            ("POST", "/api/v1/xiaohongshu/pgy/get_content_square", None, {"biz_type": 1, "page_num": 1, "page_size": 20}),
            ("GET", "/api/v1/xiaohongshu/web/get_home_feed", {"category": "homefeed_recommend"}, None),
        ],
        "bilibili": [
            ("GET", "/api/v1/bilibili/web/fetch_com_popular", {"pn": 1, "ps": 20}, None),
        ],
        "tiktok": [
            ("GET", "/api/v1/tiktok/app/v3/fetch_trending_feed", {"count": 20}, None),
        ],
    }
    ep_list = endpoints_map.get(platform, endpoints_map["douyin"])
    last_err = ""

    for method, ep, params, jbody in ep_list:
        r, err = _tikhub_req(method, ep, key=key, params=params, json_body=jbody, timeout=25)
        ok_http = r is not None and r.status_code == 200
        record_usage(
            "tikhub",
            action="trends",
            platform=platform,
            ok=ok_http,
            detail=f"{ep.rsplit('/', 1)[-1]} " + (f"HTTP {r.status_code}" if r is not None else str(err)[:60]),
        )
        if r is not None and r.status_code in (401, 402, 403):
            old_items = (buckets.get(platform) or {}).get("items") or cache.get("items") or []
            return {
                "ok": False,
                "error": f"TikHub 鉴权或余额异常（HTTP {r.status_code}）：{(r.text or '')[:160]}",
                "platform": platform,
                "items": old_items,
            }
        if not ok_http:
            last_err = f"HTTP {r.status_code} ({ep.rsplit('/', 1)[-1]})" if r is not None else str(err)
            continue
        try:
            items = _extract_list_items(r.json(), platform=platform, category="每日热门风向")
        except Exception as e:
            last_err = f"响应解析失败：{e}"
            continue
        if items:
            entry = {
                "updated_at": now_str,
                "updated_day": today,
                "platform": platform,
                "source": "tikhub_daily",
                "note": f"已更新 {platform} 每日热门 {len(items)} 条",
                "items": items,
            }
            with _LOCK:
                cache = _read_cache()
                buckets = dict(cache.get("platforms") or {})
                buckets[platform] = entry
                cache["platforms"] = buckets
                cache["active_platform"] = platform
                if mark_auto:
                    cache["last_auto_epoch"] = time.time()
                    cache["last_auto_day"] = datetime.now().strftime("%Y-%m-%d")
                _write_cache(cache)
            return {"ok": True, **entry}
        last_err = f"接口返回 200 但未解析到列表数据（{ep.rsplit('/', 1)[-1]}）"

    old_items = (buckets.get(platform) or {}).get("items") or cache.get("items") or []
    return {"ok": False, "error": f"拉取 {platform} 热榜失败：{last_err}", "platform": platform, "items": old_items}

def fetch_selected_trends(platforms: list[str] | None = None, mark_auto: bool = False) -> dict[str, Any]:
    """v3.7.8 恢复：批量拉取多个平台热门榜单。"""
    targets = platforms or [p["id"] for p in TREND_PLATFORMS]
    results = {}
    ok_any = False
    last_items = []
    for plat in targets:
        res = _fetch_one_platform(plat, mark_auto=mark_auto)
        results[plat] = {"ok": bool(res.get("ok")), "count": len(res.get("items") or []), "error": res.get("error", "")}
        if res.get("ok"):
            ok_any = True
            last_items = res.get("items") or last_items
    return {
        "ok": ok_any,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "results": results,
        "items": last_items,
        "note": "已完成所选平台热门刷新",
    }


def fetch_daily_trends(platform: str = "douyin", force: bool = False) -> dict[str, Any]:
    """拉取单个或全部已选平台每日热门榜单并分桶缓存。"""
    raw = (platform or "").strip().lower()
    if raw == "all":
        return fetch_selected_trends()
    if "," in raw:
        return fetch_selected_trends(_normalize_platforms(raw))
    return _fetch_one_platform(raw or trends_cfg()["default_platform"])


def creator_search_trends(keyword: str, platform: str = "douyin") -> dict[str, Any]:
    """仅创作者可用：按自定义关键词实时拉取爆款参考（TikHub 搜索接口约 $0.01/次）。"""
    kw = (keyword or "").strip()[:60]
    if not kw:
        return {"ok": False, "error": "请输入搜索关键词"}
    key = _resolver_cfg().get("tikhub_api_key", "")
    if not key:
        return {"ok": False, "error": "请先在「设置 → 平台视频解析链路」填写 TikHub API Key"}

    ok_budget, reason = allow_tikhub("search")
    if not ok_budget:
        return {"ok": False, "error": reason}

    platform = (platform or "douyin").strip().lower()
    if platform == "xiaohongshu":
        ep_list = [
            ("POST", "/api/v1/xiaohongshu/pgy/get_content_square", None, {"biz_type": 1, "page_num": 1, "page_size": 20, "search_word": kw}),
            ("GET", "/api/v1/xiaohongshu/app_v2/search_notes", {"keyword": kw, "page": 1, "sort_type": "general", "note_type": "不限", "time_filter": "不限"}, None),
        ]
    elif platform == "bilibili":
        ep_list = [
            ("GET", "/api/v1/bilibili/web/fetch_general_search", {"keyword": kw, "order": "totalrank", "page": 1, "page_size": 20}, None),
        ]
    elif platform == "tiktok":
        ep_list = [
            ("GET", "/api/v1/tiktok/app/v3/fetch_video_search_result", {"keyword": kw, "offset": 0, "count": 20, "sort_type": 0, "publish_time": 0, "region": "US"}, None),
            ("GET", "/api/v1/tiktok/web/fetch_general_search", {"keyword": kw, "offset": 0}, None),
        ]
    else:
        ep_list = [
            ("POST", "/api/v1/douyin/search/fetch_general_search_v1", None, {"keyword": kw, "cursor": 0, "sort_type": "0"}),
            ("POST", "/api/v1/douyin/search/fetch_general_search_v2", None, {"keyword": kw, "cursor": 0, "sort_type": "0"}),
        ]

    last_err = ""
    for method, ep, params, jbody in ep_list:
        r, err = _tikhub_req(method, ep, key=key, params=params, json_body=jbody, timeout=30)
        ok_http = r is not None and r.status_code == 200
        record_usage("tikhub", action="search", platform=platform, ok=ok_http,
                     detail=f"kw={kw[:20]} " + (f"HTTP {r.status_code}" if r is not None else err[:60]))
        if ok_http:
            try:
                items = _extract_list_items(r.json(), platform=platform, category=f"自定义搜索：{kw}")
            except Exception as e:
                last_err = f"响应解析失败：{e}"
                continue
            if not items:
                last_err = f"接口返回 200 但未解析到搜索结果（{ep.rsplit('/', 1)[-1]}）"
                continue
            return {
                "ok": True,
                "platform": platform,
                "keyword": kw,
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "source": "tikhub_creator_search",
                "note": f"创作者实时拉取「{kw}」共 {len(items)} 条（本次预估 $0.01）",
                "items": items,
            }
        last_err = err or (f"HTTP {r.status_code}：{(r.text or '')[:100]}" if r is not None else "连接失败")
    return {"ok": False, "error": f"TikHub 搜索失败：{last_err}"}


def get_cached_trends(platform: str = "") -> dict[str, Any]:
    """客户与创作者分平台查看入口：只读对应平台的本地缓存，绝不触发实时付费请求。"""
    root = _read_cache()
    cfg = trends_cfg()
    req_plat = (platform or "").strip().lower()
    if req_plat not in TREND_PLATFORM_IDS:
        act = str(root.get("active_platform") or "").strip().lower()
        req_plat = cfg["default_platform"] if cfg["default_platform"] in TREND_PLATFORM_IDS else (act if act in TREND_PLATFORM_IDS else "douyin")
    entry = dict((root.get("platforms") or {}).get(req_plat) or {})
    items = entry.get("items") or []
    src = entry.get("source") or "cache"
    note = entry.get("note") or ""
    updated_at = entry.get("updated_at") or ""
    if not items:
        items = _fallback_local_items(16)
        src = "local_fallback"
        plat_label = next((p["label"] for p in TREND_PLATFORMS if p["id"] == req_plat), req_plat)
        note = f"{plat_label} 尚未采集，当前展示本库精选案例"
        updated_at = updated_at or "尚未采集"
    return {
        "ok": True,
        "updated_at": updated_at,
        "platform": req_plat,
        "source": src,
        "note": note,
        "platforms": TREND_PLATFORMS,
        "cached_platforms": _cached_summary(root),
        "categories": COMMERCIAL_CATEGORIES,
        "config": cfg,
        "items": items,
    }


def start_daily_trends_scheduler() -> None:
    """后台守护线程：按配置的开关、采集周期与已选平台自动定时刷新热门缓存。"""
    global _SCHED_STARTED
    with _LOCK:
        if _SCHED_STARTED:
            return
        _SCHED_STARTED = True

    def _loop():
        time.sleep(25)
        while True:
            try:
                cfg = trends_cfg()
                if cfg["auto_daily"] and _resolver_cfg().get("tikhub_api_key"):
                    root = _read_cache()
                    last_ep = float(root.get("last_auto_epoch") or 0.0)
                    last_day = str(root.get("last_auto_day") or "")
                    now_ep = time.time()
                    now = datetime.now()
                    today = now.strftime("%Y-%m-%d")
                    interval_sec = int(cfg["interval_hours"]) * 3600
                    due = False
                    if cfg["interval_hours"] == 24:
                        due = (last_day != today and now.hour >= cfg["refresh_hour"]) or (
                            last_ep > 0 and now_ep - last_ep >= interval_sec
                        )
                    else:
                        due = (last_ep == 0.0) or ((now_ep - last_ep) >= interval_sec)
                    if due:
                        fetch_selected_trends(cfg["platforms"], mark_auto=True)
            except Exception:
                import logging
                logging.getLogger(__name__).exception("daily trends scheduler error")
            time.sleep(900)  # 每 15 分钟检查一次采集周期

    threading.Thread(target=_loop, daemon=True, name="linggan-daily-trends").start()
