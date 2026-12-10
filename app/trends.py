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
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

from . import db
from .config import get_data_dir
from .resolver import DEFAULT_UA, _resolver_cfg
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


def trends_cfg() -> dict[str, Any]:
    st = dict(load_settings().get("trends") or {})
    return {
        "auto_daily": bool(st.get("auto_daily", True)),
        "refresh_hour": max(0, min(int(st.get("refresh_hour", 8)), 23)),
        "default_platform": str(st.get("default_platform") or "douyin").strip().lower(),
    }


def update_trends_cfg(patch: dict[str, Any]) -> dict[str, Any]:
    cur = trends_cfg()
    if "auto_daily" in patch:
        cur["auto_daily"] = bool(patch["auto_daily"])
    if "refresh_hour" in patch:
        try:
            cur["refresh_hour"] = max(0, min(int(patch["refresh_hour"]), 23))
        except Exception:
            pass
    if "default_platform" in patch and str(patch["default_platform"]).strip():
        cur["default_platform"] = str(patch["default_platform"]).strip().lower()
    save_settings({"trends": cur})
    return cur


def _cache_path() -> Path:
    d = get_data_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "hot_trends_cache.json"


def _read_cache() -> dict[str, Any]:
    p = _cache_path()
    if p.is_file():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {"updated_at": "", "updated_day": "", "platform": "douyin", "source": "empty", "items": []}


def _write_cache(payload: dict[str, Any]) -> None:
    p = _cache_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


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


def _tikhub_headers() -> dict[str, str]:
    key = _resolver_cfg().get("tikhub_api_key", "")
    return {"Authorization": f"Bearer {key}", "User-Agent": DEFAULT_UA} if key else {}


def _extract_list_items(raw: Any, platform: str, category: str) -> list[dict[str, Any]]:
    """兼容 TikHub 不同榜单/搜索接口的返回结构，统一标准化字段。"""
    data = raw.get("data") if isinstance(raw, dict) else raw
    cand = None
    if isinstance(data, list):
        cand = data
    elif isinstance(data, dict):
        for k in ("aweme_list", "data", "list", "items", "word_list", "video_list", "notes", "itemList"):
            v = data.get(k)
            if isinstance(v, list) and v:
                cand = v
                break
        if cand is None and isinstance(data.get("data"), dict):
            for k in ("aweme_list", "list", "items", "video_list"):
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
        # 兼容 aweme_info 嵌套
        obj = x.get("aweme_info") if isinstance(x.get("aweme_info"), dict) else x
        title = str(obj.get("desc") or obj.get("title") or obj.get("word") or obj.get("sentence") or "").strip()
        if not title:
            continue
        aweme_id = str(obj.get("aweme_id") or obj.get("item_id") or obj.get("id") or obj.get("bvid") or f"{idx}")
        url = str(obj.get("share_url") or obj.get("url") or obj.get("link") or "").strip()
        if not url and platform == "douyin" and aweme_id.isdigit():
            url = f"https://www.douyin.com/video/{aweme_id}"
        elif not url and platform == "bilibili" and aweme_id.startswith("BV"):
            url = f"https://www.bilibili.com/video/{aweme_id}"

        video = obj.get("video") if isinstance(obj.get("video"), dict) else {}
        cover = ""
        for ck in ("cover", "origin_cover", "dynamic_cover"):
            cv = video.get(ck)
            if isinstance(cv, dict) and cv.get("url_list"):
                cover = str(cv["url_list"][0])
                break
        if not cover:
            cover = str(obj.get("cover") or obj.get("pic") or obj.get("thumbnail") or "").strip()

        author_obj = obj.get("author") if isinstance(obj.get("author"), dict) else {}
        author = str(author_obj.get("nickname") or author_obj.get("name") or obj.get("owner", {}).get("name", "") if isinstance(obj.get("owner"), dict) else "").strip()

        stats = obj.get("statistics") if isinstance(obj.get("statistics"), dict) else {}
        digg = stats.get("digg_count") or obj.get("hot_value") or obj.get("play") or obj.get("likes") or ""
        if isinstance(digg, (int, float)) and digg >= 10000:
            hot_str = f"{digg / 10000:.1f}w"
        else:
            hot_str = str(digg) if digg else f"TOP {idx}"

        out.append({
            "rank": idx,
            "id": f"trend_{platform}_{aweme_id}",
            "title": title[:80],
            "author": author[:40],
            "platform": platform,
            "category": category or "综合商业爆款",
            "hot_value": hot_str,
            "cover": cover,
            "is_local_cover": False,
            "source_url": url,
        })
    return out


def fetch_daily_trends(platform: str = "douyin", force: bool = False) -> dict[str, Any]:
    """拉取每日热门榜单并写入本地缓存（$0.001/次）。供后台定时任务或创作者手动刷新调用。"""
    platform = (platform or trends_cfg()["default_platform"] or "douyin").strip().lower()
    key = _resolver_cfg().get("tikhub_api_key", "")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    today = datetime.now().strftime("%Y-%m-%d")

    if not key:
        items = _fallback_local_items(20)
        payload = {
            "ok": True, "updated_at": now_str, "updated_day": today,
            "platform": platform, "source": "local_fallback",
            "note": "未配置 TikHub API Key，当前展示本库精选案例（配置后每日自动拉取平台热门）",
            "items": items,
        }
        _write_cache(payload)
        return payload

    ok_budget, reason = allow_tikhub("trends")
    if not ok_budget:
        cache = _read_cache()
        return {
            "ok": False, "error": reason,
            "updated_at": cache.get("updated_at", ""),
            "items": cache.get("items") or _fallback_local_items(20),
        }

    # 按平台映射 TikHub $0.001 榜单端点
    endpoint_map = {
        "douyin": ("https://api.tikhub.io/api/v1/douyin/billboard/fetch_hot_video_list", {"page": 1, "page_size": 20}),
        "xiaohongshu": ("https://api.tikhub.io/api/v1/xiaohongshu/web/get_home_feed", {"category": "homefeed_recommend"}),
        "bilibili": ("https://api.tikhub.io/api/v1/bilibili/web/fetch_com_popular", {"pn": 1, "ps": 20}),
        "tiktok": ("https://api.tikhub.io/api/v1/tiktok/app/v3/fetch_trending_feed", {"count": 20}),
    }
    ep, params = endpoint_map.get(platform, endpoint_map["douyin"])
    try:
        r = requests.get(ep, params=params, headers=_tikhub_headers(), timeout=25)
        record_usage("tikhub", action="trends", platform=platform, ok=(r.status_code == 200), detail=f"HTTP {r.status_code}")
        if r.status_code != 200:
            return {"ok": False, "error": f"TikHub 榜单接口返回 HTTP {r.status_code}", "items": _read_cache().get("items") or []}
        items = _extract_list_items(r.json(), platform=platform, category="每日热门风向")
        if not items:
            items = _fallback_local_items(20)
            note = "平台榜单返回为空，已回退显示本库精选"
            src = "local_fallback"
        else:
            note = f"已更新 {platform} 每日热门 {len(items)} 条"
            src = "tikhub_daily"
        payload = {
            "ok": True, "updated_at": now_str, "updated_day": today,
            "platform": platform, "source": src, "note": note, "items": items,
        }
        _write_cache(payload)
        return payload
    except Exception as e:
        record_usage("tikhub", action="trends", platform=platform, ok=False, detail=str(e)[:80])
        return {"ok": False, "error": f"拉取热榜失败：{type(e).__name__}: {str(e)[:140]}", "items": _read_cache().get("items") or []}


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
        ep = "https://api.tikhub.io/api/v1/xiaohongshu/web/search_notes"
        params = {"keyword": kw, "page": 1}
    elif platform == "bilibili":
        ep = "https://api.tikhub.io/api/v1/bilibili/web/fetch_general_search"
        params = {"keyword": kw, "page": 1}
    elif platform == "tiktok":
        ep = "https://api.tikhub.io/api/v1/tiktok/app/v3/fetch_video_search_result"
        params = {"keyword": kw, "count": 20}
    else:
        ep = "https://api.tikhub.io/api/v1/douyin/search/fetch_video_search_v1"
        params = {"keyword": kw, "count": 20, "sort_type": 1}

    try:
        r = requests.get(ep, params=params, headers=_tikhub_headers(), timeout=30)
        record_usage("tikhub", action="search", platform=platform, ok=(r.status_code == 200), detail=f"kw={kw[:20]} HTTP {r.status_code}")
        if r.status_code != 200:
            return {"ok": False, "error": f"TikHub 搜索返回 HTTP {r.status_code}：{(r.text or '')[:120]}"}
        items = _extract_list_items(r.json(), platform=platform, category=f"自定义搜索：{kw}")
        return {
            "ok": True,
            "platform": platform,
            "keyword": kw,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": "tikhub_creator_search",
            "note": f"创作者实时拉取「{kw}」共 {len(items)} 条（本次预估 $0.01）",
            "items": items,
        }
    except Exception as e:
        record_usage("tikhub", action="search", platform=platform, ok=False, detail=str(e)[:80])
        return {"ok": False, "error": f"自定义拉取失败：{type(e).__name__}: {str(e)[:140]}"}


def get_cached_trends() -> dict[str, Any]:
    """客户与创作者默认查看入口：只读本地缓存，绝不触发实时付费请求。"""
    cache = _read_cache()
    items = cache.get("items") or []
    if not items:
        items = _fallback_local_items(16)
        cache["source"] = "local_fallback"
        cache["note"] = "尚未拉取今日平台热榜，当前展示本库精选案例"
    return {
        "ok": True,
        "updated_at": cache.get("updated_at") or "尚未更新",
        "platform": cache.get("platform") or trends_cfg()["default_platform"],
        "source": cache.get("source") or "cache",
        "note": cache.get("note") or "",
        "platforms": TREND_PLATFORMS,
        "categories": COMMERCIAL_CATEGORIES,
        "config": trends_cfg(),
        "items": items,
    }


def start_daily_trends_scheduler() -> None:
    """后台守护线程：每天定时刷新一次热门缓存，避免客户频繁触发 API。"""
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
                    cache = _read_cache()
                    today = datetime.now().strftime("%Y-%m-%d")
                    now_hour = datetime.now().hour
                    if cache.get("updated_day") != today and now_hour >= cfg["refresh_hour"]:
                        fetch_daily_trends(platform=cfg["default_platform"])
            except Exception:
                pass
            time.sleep(1800)  # 每 30 分钟检查一次是否到了每日刷新时间

    threading.Thread(target=_loop, daemon=True, name="linggan-daily-trends").start()
