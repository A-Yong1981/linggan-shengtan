"""一键无损升级 v3.7.11：
1. app/trends.py：将抖音每日热门数据源优先切换为「真实视频榜」（fetch_hot_video_list + 商业爆款视频搜索），
   确保刷出的抖音热门卡片默认自带 19 位真实 /video/ 直链，可直接入库与拆解；
2. app/resolver.py：新增抖音 /search/<关键词> 链接自动兜底转换——遇到搜索页链接时，自动调用 TikHub 搜索
   提取该关键词下排名第 1 的热门视频直链（https://www.douyin.com/video/<aweme_id>）再继续下载拆解。

用法（在项目根目录运行）：
  python scripts/apply_v3711_douyin_video_and_search_fallback.py
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NEW_DOUYIN_ENDPOINTS = '        "douyin": [\n            ("GET", "/api/v1/douyin/billboard/fetch_hot_video_list", {"page": 1, "page_size": 20}, None),\n            ("POST", "/api/v1/douyin/search/fetch_general_search_v1", None, {"keyword": "探店 种草 爆款", "cursor": 0, "sort_type": "1"}),\n            ("GET", "/api/v1/douyin/billboard/fetch_hot_rise_list", {"page": 1, "page_size": 20}, None),\n            ("GET", "/api/v1/douyin/billboard/fetch_hot_total_list", {"page": 1, "page_size": 20}, None),\n        ],'
SEARCH_FALLBACK_HELPER = '\n# v3.7.11: 抖音搜索页链接自动转首条热门视频直链\ndef _extract_first_douyin_aweme_id(obj: Any) -> str:\n    if isinstance(obj, dict):\n        aid = str(obj.get("aweme_id") or "").strip()\n        if aid.isdigit() and len(aid) >= 18:\n            return aid\n        for v in obj.values():\n            found = _extract_first_douyin_aweme_id(v)\n            if found:\n                return found\n    elif isinstance(obj, list):\n        for item in obj[:15]:\n            found = _extract_first_douyin_aweme_id(item)\n            if found:\n                return found\n    return ""\n\n\ndef _expand_douyin_search_url(raw_url: str, notes: list[str]) -> str:\n    """检测到 douyin.com/search/<关键词> 时，自动拉取该关键词下第 1 条热门视频直链。"""\n    import re as _re\n    from urllib.parse import unquote as _unquote\n\n    m = _re.search(r"https?://(?:www\\.)?douyin\\.com/search/([^/?#]+)", raw_url or "", _re.I)\n    if not m:\n        return raw_url\n    kw = _unquote(m.group(1)).strip()[:40]\n    if not kw:\n        return raw_url\n\n    key = _resolver_cfg().get("tikhub_api_key", "")\n    if not key:\n        notes.append("douyin_search_skip: 未配置 TikHub API Key，无法自动转首条视频")\n        return raw_url\n\n    try:\n        from .tikhub_meter import allow_tikhub, record_usage\n        ok_budget, reason = allow_tikhub("search")\n        if not ok_budget:\n            notes.append(f"douyin_search_skip: {reason}")\n            return raw_url\n    except Exception:\n        record_usage = None\n\n    for ep in (\n        "/api/v1/douyin/search/fetch_general_search_v1",\n        "/api/v1/douyin/search/fetch_general_search_v2",\n    ):\n        try:\n            r, err = _tikhub_req(\n                "POST",\n                ep,\n                key=key,\n                json_body={"keyword": kw, "cursor": 0, "sort_type": "1"},\n                timeout=20,\n            )\n            ok_http = r is not None and r.status_code == 200\n            if record_usage:\n                record_usage(\n                    "tikhub",\n                    action="search",\n                    platform="douyin",\n                    ok=ok_http,\n                    detail=f"search_fallback kw={kw[:16]} " + (f"HTTP {r.status_code}" if r is not None else str(err)[:40]),\n                )\n            if ok_http:\n                aid = _extract_first_douyin_aweme_id(r.json())\n                if aid:\n                    video_url = f"https://www.douyin.com/video/{aid}"\n                    notes.append(f"douyin_search_expanded: {kw[:16]} -> video/{aid}")\n                    return video_url\n        except Exception as e:\n            notes.append(f"douyin_search_err({ep.rsplit(\'/\', 1)[-1]}): {str(e)[:60]}")\n\n    notes.append(f"douyin_search_empty: 未找到「{kw[:16]}」对应的真实视频")\n    return raw_url\n'


def patch_trends() -> None:
    p = ROOT / "app" / "trends.py"
    if not p.is_file():
        print("✗ 未找到 app/trends.py")
        return
    text = p.read_text(encoding="utf-8")
    if "fetch_hot_video_list" in text:
        print("✓ app/trends.py 已配置抖音真实视频榜（fetch_hot_video_list），跳过")
        return

    pat = re.compile(r'^[ \t]*"douyin":\s*\[.*?\],', re.M | re.S)
    m = pat.search(text)
    if not m:
        print("⚠ 未在 app/trends.py 中匹配到 \"douyin\": [...] 端点列表，请检查文件。")
        return

    new_text = text[:m.start()] + NEW_DOUYIN_ENDPOINTS + text[m.end():]
    compile(new_text, str(p), "exec")
    p.write_text(new_text, encoding="utf-8")
    print("✓ 已更新 app/trends.py（抖音热门已切换为优先拉取真实视频榜 fetch_hot_video_list）")


def patch_resolver() -> None:
    p = ROOT / "app" / "resolver.py"
    if not p.is_file():
        print("✗ 未找到 app/resolver.py")
        return
    text = p.read_text(encoding="utf-8")
    if "def _expand_douyin_search_url(" in text:
        print("✓ app/resolver.py 已包含抖音 /search/ 自动转首条视频兜底，跳过")
        return

    anchor = "def resolve_url("
    idx = text.find(anchor)
    if idx < 0:
        print("⚠ 未在 app/resolver.py 找到 resolve_url()")
        return

    # 1. 在 resolve_url() 前注入辅助函数
    text = text[:idx] + SEARCH_FALLBACK_HELPER.lstrip("\n") + "\n\n" + text[idx:]

    # 2. 在 resolve_url() 内部初始化 notes 之后插入拦截逻辑
    fn_idx = text.find("def resolve_url(")
    m = re.search(r'^([ \t]*)notes(?:\s*:\s*list\[str\])?\s*=\s*\[\]\s*$', text[fn_idx:], re.M)
    if not m:
        print("⚠ 未在 resolve_url() 内找到 `notes = []` 插入点。")
        return

    indent = m.group(1)
    insert_pos = fn_idx + m.end()
    guard = (
        f'\n{indent}# v3.7.11: 抖音 /search/ 链接自动转为首条热门视频直链\n'
        f'{indent}if "douyin.com/search/" in (raw_url or ""):\n'
        f'{indent}    raw_url = _expand_douyin_search_url(raw_url, notes)\n'
    )
    new_text = text[:insert_pos] + guard + text[insert_pos:]
    compile(new_text, str(p), "exec")
    p.write_text(new_text, encoding="utf-8")
    print("✓ 已更新 app/resolver.py（抖音 /search/ 链接自动转首条热门视频兜底已生效）")


if __name__ == "__main__":
    patch_trends()
    patch_resolver()
    print("\nv3.7.11 升级完成！请运行 NAS一键更新.bat 同步并重启容器，然后重新刷新抖音热门验证。")
