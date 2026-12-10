"""一键修复 v3.7.8：补回被误删的 _fetch_one_platform()（以及必要时的 fetch_selected_trends()）。

用法（在项目根目录或 Docker 容器内运行）：
  python scripts/apply_v378_restore_fetch_one_platform.py
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESTORE_ONE = '\ndef _fetch_one_platform(platform: str) -> dict[str, Any]:\n    """v3.7.8 恢复：拉取单个平台每日热门并写入分桶缓存。"""\n    platform = (platform or trends_cfg().get("default_platform") or "douyin").strip().lower()\n    key = _resolver_cfg().get("tikhub_api_key", "")\n    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")\n    today = datetime.now().strftime("%Y-%m-%d")\n    cache = _read_cache()\n    if not isinstance(cache, dict):\n        cache = {}\n    buckets = cache.get("platforms")\n    if not isinstance(buckets, dict):\n        buckets = {}\n\n    if not key:\n        items = _fallback_local_items(20)\n        entry = {\n            "updated_at": now_str,\n            "updated_day": today,\n            "platform": platform,\n            "source": "local_fallback",\n            "note": "未配置 TikHub API Key，当前展示本库精选案例",\n            "items": items,\n        }\n        buckets[platform] = entry\n        cache.update(entry)\n        cache["platforms"] = buckets\n        _write_cache(cache)\n        return {"ok": True, **entry}\n\n    ok_budget, reason = allow_tikhub("trends")\n    if not ok_budget:\n        old_items = (buckets.get(platform) or {}).get("items") or cache.get("items") or _fallback_local_items(20)\n        return {"ok": False, "error": reason, "platform": platform, "updated_at": cache.get("updated_at", ""), "items": old_items}\n\n    endpoints_map = {\n        "douyin": [\n            ("GET", "/api/v1/douyin/billboard/fetch_hot_rise_list", {"page": 1, "page_size": 20}, None),\n            ("GET", "/api/v1/douyin/billboard/fetch_hot_total_list", {"page": 1, "page_size": 20}, None),\n            ("GET", "/api/v1/douyin/app/v3/fetch_hot_search_list", {}, None),\n        ],\n        "xiaohongshu": [\n            ("POST", "/api/v1/xiaohongshu/pgy/get_content_square", None, {"biz_type": 1, "page_num": 1, "page_size": 20}),\n            ("GET", "/api/v1/xiaohongshu/web/get_home_feed", {"category": "homefeed_recommend"}, None),\n        ],\n        "bilibili": [\n            ("GET", "/api/v1/bilibili/web/fetch_com_popular", {"pn": 1, "ps": 20}, None),\n        ],\n        "tiktok": [\n            ("GET", "/api/v1/tiktok/app/v3/fetch_trending_feed", {"count": 20}, None),\n        ],\n    }\n    ep_list = endpoints_map.get(platform, endpoints_map["douyin"])\n    last_err = ""\n\n    for method, ep, params, jbody in ep_list:\n        r, err = _tikhub_req(method, ep, key=key, params=params, json_body=jbody, timeout=25)\n        ok_http = r is not None and r.status_code == 200\n        record_usage(\n            "tikhub",\n            action="trends",\n            platform=platform,\n            ok=ok_http,\n            detail=f"{ep.rsplit(\'/\', 1)[-1]} " + (f"HTTP {r.status_code}" if r is not None else str(err)[:60]),\n        )\n        if r is not None and r.status_code in (401, 402, 403):\n            old_items = (buckets.get(platform) or {}).get("items") or cache.get("items") or []\n            return {\n                "ok": False,\n                "error": f"TikHub 鉴权或余额异常（HTTP {r.status_code}）：{(r.text or \'\')[:160]}",\n                "platform": platform,\n                "items": old_items,\n            }\n        if not ok_http:\n            last_err = f"HTTP {r.status_code} ({ep.rsplit(\'/\', 1)[-1]})" if r is not None else str(err)\n            continue\n        try:\n            items = _extract_list_items(r.json(), platform=platform, category="每日热门风向")\n        except Exception as e:\n            last_err = f"响应解析失败：{e}"\n            continue\n        if items:\n            entry = {\n                "updated_at": now_str,\n                "updated_day": today,\n                "platform": platform,\n                "source": "tikhub_daily",\n                "note": f"已更新 {platform} 每日热门 {len(items)} 条",\n                "items": items,\n            }\n            buckets[platform] = entry\n            cache.update(entry)\n            cache["platforms"] = buckets\n            _write_cache(cache)\n            return {"ok": True, **entry}\n        last_err = f"接口返回 200 但未解析到列表数据（{ep.rsplit(\'/\', 1)[-1]}）"\n\n    old_items = (buckets.get(platform) or {}).get("items") or cache.get("items") or []\n    return {"ok": False, "error": f"拉取 {platform} 热榜失败：{last_err}", "platform": platform, "items": old_items}\n'
RESTORE_SELECTED = '\ndef fetch_selected_trends(platforms: list[str] | None = None) -> dict[str, Any]:\n    """v3.7.8 恢复：批量拉取多个平台热门榜单。"""\n    targets = platforms or [p["id"] for p in TREND_PLATFORMS]\n    results = {}\n    ok_any = False\n    last_items = []\n    for plat in targets:\n        res = _fetch_one_platform(plat)\n        results[plat] = {"ok": bool(res.get("ok")), "count": len(res.get("items") or []), "error": res.get("error", "")}\n        if res.get("ok"):\n            ok_any = True\n            last_items = res.get("items") or last_items\n    return {\n        "ok": ok_any,\n        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),\n        "results": results,\n        "items": last_items,\n        "note": "已完成所选平台热门刷新",\n    }\n'


def main() -> None:
    p = ROOT / "app" / "trends.py"
    if not p.is_file():
        print("✗ 未找到 app/trends.py")
        return

    text = p.read_text(encoding="utf-8")
    anchor = "def fetch_daily_trends("
    idx = text.find(anchor)
    if idx < 0:
        print("✗ 未找到 def fetch_daily_trends(，请检查 app/trends.py")
        return

    insert_parts = []
    if "def _fetch_one_platform(" not in text:
        insert_parts.append(RESTORE_ONE.strip())
    if "def fetch_selected_trends(" not in text:
        insert_parts.append(RESTORE_SELECTED.strip())

    if not insert_parts:
        print("✓ app/trends.py 已包含 _fetch_one_platform 与 fetch_selected_trends，无需修复。")
        return

    block = "\n\n".join(insert_parts) + "\n\n\n"
    new_text = text[:idx] + block + text[idx:]
    compile(new_text, str(p), "exec")
    p.write_text(new_text, encoding="utf-8")
    print("✓ 已成功补回 _fetch_one_platform()，语法校验通过！")
    print("请重启服务（或 docker restart linggan-shengtan），然后重新点击刷新抖音热门。")


if __name__ == "__main__":
    main()
