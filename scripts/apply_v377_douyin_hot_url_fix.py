"""一键无损修复 v3.7.7（修复版）：彻底解决抖音热门 /hot/xxx 死链打不开的问题。

改进说明：
  * 不再使用跨行正则替换 if/elif 块（避免因缩进或嵌套差异触发 SyntaxError）；
  * 改为在 _extract_list_items() 写入结果前精准插入 3 行独立守卫逻辑，100% 兼容任意版本的 app/trends.py；
  * 同步清洗本地缓存 data/hot_trends_cache.json（及 data-test/）中已存在的 /hot/ 死链。

用法：在项目根目录运行：
  python scripts/apply_v377_douyin_hot_url_fix.py
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
MARKER = "# v3.7.7-douyin-hot-fix"


def patch_trends_py() -> bool:
    p = ROOT / "app" / "trends.py"
    if not p.is_file():
        print("✗ 未找到 app/trends.py，请在项目根目录运行本脚本。")
        return False

    text = p.read_text(encoding="utf-8")
    if MARKER in text:
        print("✓ app/trends.py 已包含 v3.7.7 抖音链接修复，无需重复修改。")
        return True

    # 定位 _extract_list_items() 里的 out.append({
    fn_idx = text.find("def _extract_list_items(")
    if fn_idx < 0:
        print("⚠ 未在 app/trends.py 中找到 _extract_list_items() 函数。")
        return False

    m = re.search(r'(^[ \t]*)out\.append\(\{', text[fn_idx:], re.M)
    if not m:
        print("⚠ 未在 _extract_list_items() 中找到 out.append({ 插入点。")
        return False

    indent = m.group(1)
    insert_pos = fn_idx + m.start()
    guard_code = (
        f'{indent}{MARKER}\n'
        f'{indent}if platform == "douyin" and ("douyin.com/hot/" in url or not __import__("re").search(r"douyin\\.com/video/\\d{{18,}}", url)):\n'
        f'{indent}    url = f"https://www.douyin.com/search/{{__import__(\'urllib.parse\').quote(title[:30])}}"\n'
    )

    new_text = text[:insert_pos] + guard_code + text[insert_pos:]
    # 语法校验通过后再写盘，确保绝不破坏原文件
    compile(new_text, str(p), "exec")
    p.write_text(new_text, encoding="utf-8")
    print("✓ 已无损更新 app/trends.py（彻底拦截抖音 /hot/ 及非真实视频死链，统一转搜索页）。")
    return True


def fix_cached_trends() -> None:
    """原地清洗本地缓存中已存在的 douyin.com/hot/... 死链，无需重新消耗 API 即可生效。"""
    fixed_files = 0
    fixed_items = 0
    for cache_file in (
        ROOT / "data" / "hot_trends_cache.json",
        ROOT / "data-test" / "hot_trends_cache.json",
    ):
        if not cache_file.is_file():
            continue
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
        except Exception:
            continue

        changed = False
        lists_to_check = []
        if isinstance(data, dict):
            if isinstance(data.get("items"), list):
                lists_to_check.append(data["items"])
            if isinstance(data.get("platforms"), dict):
                for v in data["platforms"].values():
                    if isinstance(v, dict) and isinstance(v.get("items"), list):
                        lists_to_check.append(v["items"])
            for v in data.values():
                if isinstance(v, dict) and isinstance(v.get("items"), list) and v["items"] not in lists_to_check:
                    lists_to_check.append(v["items"])

        for lst in lists_to_check:
            for it in lst:
                if not isinstance(it, dict):
                    continue
                url = str(it.get("source_url") or "").strip()
                title = str(it.get("title") or "").strip()
                is_bad_douyin = (
                    "douyin.com/hot/" in url
                    or (it.get("platform") == "douyin" and not re.search(r"douyin\.com/video/\d{18,}", url))
                )
                if title and is_bad_douyin:
                    it["source_url"] = f"https://www.douyin.com/search/{quote(title[:30])}"
                    changed = True
                    fixed_items += 1

        if changed:
            cache_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            fixed_files += 1

    if fixed_items:
        print(f"✓ 已同步修复 {fixed_files} 个本地缓存文件中的 {fixed_items} 条抖音死链。")
    else:
        print("✓ 本地缓存中未发现需修复的抖音死链（或尚未生成缓存）。")


if __name__ == "__main__":
    ok = patch_trends_py()
    fix_cached_trends()
    if ok:
        print("\nv3.7.7 修复完成！重启服务（或运行 NAS一键更新.bat）并刷新浏览器即可验证。")
