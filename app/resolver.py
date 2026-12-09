"""平台链接解析路由层（方案一）。
职责：
1. 从抖音/小红书复制的分享文案中提取纯 URL；
2. 根据域名路由到 TikHub API / Cobalt / yt-dlp / 直链；
3. 返回临时媒体直链 media_url、封面 cover_url、标题、作者与请求头；
4. 始终保留原始 source_url 供客户点击或扫码观看原片，绝不永久保存原视频。
"""
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import requests

from .settings import load_settings, redact_settings, save_settings

# 全角标点（，。！？；：、【】「」『』（）《》…）与中文都不属于 URL
_FULLWIDTH = "\u3000-\u303f\uff00-\uffef\u2018-\u201f\u2026\u4e00-\u9fff"
URL_RE = re.compile(r"https?://[^\s<>\x22\x27" + _FULLWIDTH + r"]+")
_TRAIL = ".,;:!?)]}>'\"，。！？；：、）】》」』…"
SHORT_PLATFORMS = ("douyin.com", "iesdouyin.com", "xiaohongshu.com", "xhslink.com", "kuaishou.com")
YTDLP_PLATFORMS = ("x.com", "twitter.com", "bilibili.com", "b23.tv", "youtube.com", "youtu.be", "tiktok.com")
FOREIGN_HOST_HINTS = (
    "x.com", "twitter.com", "twimg.com", "youtube.com", "youtu.be", "googlevideo.com", "ytimg.com",
    "tiktok.com", "tiktokcdn.com", "instagram.com", "cdninstagram.com", "fbcdn.net", "facebook.com",
    "threads.net", "vimeo.com", "vimeocdn.com",
)
DOMESTIC_HOST_HINTS = (
    "douyin.com", "iesdouyin.com", "douyincdn.com", "byteimg.com", "xiaohongshu.com", "xhslink.com",
    "xhscdn.com", "kuaishou.com", "kwai.net", "bilibili.com", "b23.tv", "bilivideo.com", "hdslb.com",
)
DIRECT_EXTS = (".mp4", ".mov", ".webm", ".mkv", ".jpg", ".jpeg", ".png", ".webp", ".gif")

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def extract_clean_url(raw_text: str) -> str:
    raw_text = (raw_text or "").strip()
    m = URL_RE.search(raw_text)
    return m.group(0).rstrip(_TRAIL) if m else raw_text


def _resolver_cfg() -> dict:
    saved = dict(load_settings().get("resolver") or {})
    return {
        "cobalt_api_url": (saved.get("cobalt_api_url") or os.environ.get("COBALT_API_URL", "")).strip().rstrip("/"),
        "tikhub_api_key": (saved.get("tikhub_api_key") or os.environ.get("TIKHUB_API_KEY", "")).strip(),
        "ytdlp_cookies_file": (saved.get("ytdlp_cookies_file") or os.environ.get("YTDLP_COOKIES_FILE", "")).strip(),
        "download_proxy": (saved.get("download_proxy") or os.environ.get("LINGGAN_DOWNLOAD_PROXY") or os.environ.get("DOWNLOAD_PROXY", "")).strip(),
        "download_proxy_scope": (saved.get("download_proxy_scope") or "foreign_only").strip().lower() or "foreign_only",
    }


def _is_lan_host(host: str) -> bool:
    h = (host or "").split(":")[0].strip().lower()
    if not h or h in ("localhost", "127.0.0.1", "::1") or h.startswith(("127.", "192.168.", "10.")):
        return True
    if h.startswith("172."):
        parts = h.split(".")
        if len(parts) > 1 and parts[1].isdigit() and 16 <= int(parts[1]) <= 31:
            return True
    return False


def is_foreign_url(url: str) -> bool:
    host = (urlparse(url).netloc or "").split(":")[0].lower()
    if not host or _is_lan_host(host):
        return False
    if any(d in host for d in DOMESTIC_HOST_HINTS):
        return False
    return any(f in host for f in FOREIGN_HOST_HINTS)


def _download_proxy_for_url(url: str, force_foreign: bool = False) -> str:
    cfg = _resolver_cfg()
    proxy = cfg["download_proxy"]
    scope = cfg["download_proxy_scope"]
    if not proxy or scope == "none":
        return ""
    host = (urlparse(url).netloc or "").split(":")[0].lower()
    if _is_lan_host(host):
        return ""
    if scope == "all":
        return proxy
    # foreign_only（默认）：国内站点直连，国外站点走 J4125 代理
    if any(d in host for d in DOMESTIC_HOST_HINTS):
        return ""
    if force_foreign or is_foreign_url(url):
        return proxy
    return ""


def proxies_for_download_url(url: str, force_foreign: bool = False) -> dict | None:
    p = _download_proxy_for_url(url, force_foreign=force_foreign)
    if p:
        return {"http": p, "https": p}
    scope = _resolver_cfg()["download_proxy_scope"]
    if scope == "none":
        return {"http": None, "https": None}
    host = (urlparse(url).netloc or "").split(":")[0].lower()
    if _is_lan_host(host) or (scope == "foreign_only" and any(d in host for d in DOMESTIC_HOST_HINTS)):
        return {"http": None, "https": None}
    return None


def get_resolver_status() -> dict:
    s = redact_settings(load_settings())
    eff = _resolver_cfg()
    return {
        "ok": True,
        "resolver": s.get("resolver") or {},
        "ytdlp_available": bool(shutil.which("yt-dlp") or _can_import_ytdlp()),
        "cobalt_configured": bool(eff["cobalt_api_url"]),
        "tikhub_configured": bool(eff["tikhub_api_key"]),
        "download_proxy_configured": bool(eff["download_proxy"]),
    }


def _can_import_ytdlp() -> bool:
    try:
        import yt_dlp  # noqa: F401
        return True
    except Exception:
        return False


def update_resolver_settings(payload: dict) -> dict:
    payload = dict(payload or {})
    new_res: dict = {}
    for k in ("cobalt_api_url", "ytdlp_cookies_file", "download_proxy", "download_proxy_scope"):
        if k in payload:
            new_res[k] = str(payload.get(k) or "").strip()
    if payload.get("clear_tikhub_api_key"):
        new_res["tikhub_api_key"] = ""
    elif "tikhub_api_key" in payload:
        tk = str(payload.get("tikhub_api_key") or "").strip()
        if tk and tk != "******":
            new_res["tikhub_api_key"] = tk
    save_settings({"resolver": new_res})
    return get_resolver_status()


def test_resolver_connection(override: dict | None = None) -> dict:
    cfg = _resolver_cfg()
    if override:
        for k in ("cobalt_api_url", "download_proxy"):
            if k in override and override[k] is not None:
                cfg[k] = str(override[k]).strip().rstrip("/") if k == "cobalt_api_url" else str(override[k]).strip()

    checks: dict = {"ok": True}
    if cfg["cobalt_api_url"]:
        cobalt_ok = False
        cobalt_msg = ""
        for ep in ("", "/api/serverInfo"):
            try:
                r = requests.get(
                    f"{cfg['cobalt_api_url']}{ep}",
                    proxies={"http": None, "https": None},
                    timeout=8,
                )
                if r.status_code < 500:
                    cobalt_ok = True
                    cobalt_msg = f"Cobalt 连通正常 (HTTP {r.status_code})"
                    break
            except Exception as e:
                cobalt_msg = str(e)
        checks["cobalt"] = {"ok": cobalt_ok, "message": cobalt_msg or "Cobalt 不可达"}
        if not cobalt_ok:
            checks["ok"] = False

    if cfg["download_proxy"]:
        proxy_ok = False
        proxy_msg = ""
        try:
            r = requests.get(
                "https://www.gstatic.com/generate_204",
                proxies={"http": cfg["download_proxy"], "https": cfg["download_proxy"]},
                timeout=5,
            )
            proxy_ok = r.status_code in (200, 204, 301, 302)
            proxy_msg = f"代理连通正常 (HTTP {r.status_code})" if proxy_ok else f"代理返回 HTTP {r.status_code}"
        except Exception as e:
            proxy_msg = f"代理不可达：{e}"
        checks["proxy"] = {"ok": proxy_ok, "message": proxy_msg}
        if not proxy_ok:
            checks["ok"] = False

    if not cfg["cobalt_api_url"] and not cfg["download_proxy"]:
        return {"ok": False, "error": "请先填写 Cobalt 地址或国外视频下载代理"}
    return checks


def _try_cobalt(url: str) -> dict | None:
    api = _resolver_cfg()["cobalt_api_url"]
    if not api:
        return None
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    # 兼容 Cobalt v10 (POST /) 与 v7 (POST /api/json)，局域网 J4125 直连不走代理
    for endpoint, payload in (
        (f"{api}/", {"url": url, "videoQuality": "720"}),
        (f"{api}/api/json", {"url": url, "vQuality": "720"}),
    ):
        try:
            r = requests.post(
                endpoint,
                json=payload,
                headers=headers,
                proxies={"http": None, "https": None},
                timeout=30,
            )
            if r.status_code in (404, 405):
                continue
            if r.status_code != 200:
                continue
            d = r.json()
            media_url = d.get("url") or ""
            if not media_url and isinstance(d.get("picker"), list) and d["picker"]:
                media_url = d["picker"][0].get("url", "")
            if media_url:
                return {
                    "media_url": media_url,
                    "cover_url": "",
                    "title": d.get("filename", ""),
                    "caption": "",
                    "author": "",
                    "platform": urlparse(url).netloc,
                    "headers": {"User-Agent": DEFAULT_UA},
                    "resolver": "cobalt",
                    "needs_foreign_proxy": is_foreign_url(url),
                }
        except Exception:
            continue
    return None


def _try_tikhub(url: str) -> dict | None:
    key = _resolver_cfg()["tikhub_api_key"]
    if not key:
        return None
    try:
        r = requests.get(
            "https://api.tikhub.io/api/v1/hybrid/video_data",
            params={"url": url, "minimal": "true"},
            headers={"Authorization": f"Bearer {key}", "User-Agent": DEFAULT_UA},
            timeout=30,
        )
        if r.status_code != 200:
            return None
        data = (r.json() or {}).get("data") or {}
        video_data = data.get("video_data") or {}
        media_url = (
            video_data.get("nwm_video_url_HQ")
            or video_data.get("nwm_video_url")
            or data.get("nwm_video_url")
            or ""
        )
        cover_url = (data.get("cover_data") or {}).get("cover") or data.get("cover") or ""
        desc = str(data.get("desc") or data.get("title") or "").strip()
        if media_url or cover_url:
            return {
                "media_url": media_url,
                "cover_url": cover_url,
                "title": desc[:60],
                "caption": desc[:500],
                "author": (data.get("author") or {}).get("nickname", ""),
                "platform": data.get("platform") or urlparse(url).netloc,
                "headers": {"User-Agent": DEFAULT_UA, "Referer": url},
                "resolver": "tikhub",
            }
    except Exception:
        return None
    return None


def _ytdlp_base_cmd() -> list[str]:
    exe = shutil.which("yt-dlp")
    return [exe] if exe else [sys.executable, "-m", "yt_dlp"]


def download_with_ytdlp(url: str, max_mb: int = 150, timeout: int = 240) -> Path | None:
    """让 yt-dlp 直接把视频下载到临时目录（处理 B 站音视频分离、X 的 m3u8 等情况），返回文件路径；失败返回 None。"""
    import subprocess
    tmp_dir = Path(tempfile.mkdtemp(prefix="linggan-dl-"))
    cmd = [*_ytdlp_base_cmd(), "--no-warnings", "--no-playlist", "--max-filesize", f"{max_mb}M",
           "-f", "b[height<=720][protocol^=http]/bv*[height<=720]+ba/b[height<=720]/b",
           "--merge-output-format", "mp4", "-o", str(tmp_dir / "media.%(ext)s"), url]
    cookies = _resolver_cfg()["ytdlp_cookies_file"]
    if cookies and os.path.exists(cookies):
        cmd[1:1] = ["--cookies", cookies]
    dl_proxy = _download_proxy_for_url(url)
    if dl_proxy:
        cmd[1:1] = ["--proxy", dl_proxy]
    try:
        from .frames import _find_bin
        cmd[1:1] = ["--ffmpeg-location", _find_bin("ffmpeg")]
    except Exception:
        pass
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        files = [p for p in tmp_dir.iterdir() if p.is_file() and not p.name.endswith((".part", ".ytdl"))]
        if out.returncode == 0 and files:
            return max(files, key=lambda p: p.stat().st_size)
    except Exception:
        pass
    shutil.rmtree(tmp_dir, ignore_errors=True)
    return None


def _try_ytdlp(url: str) -> dict | None:
    import subprocess
    exe = shutil.which("yt-dlp")
    base_cmd = [exe] if exe else [sys.executable, "-m", "yt_dlp"]
    cmd = [*base_cmd, "--no-warnings", "--dump-single-json", "-f", "best[height<=720]/best", url]
    cookies = _resolver_cfg()["ytdlp_cookies_file"]
    if cookies and os.path.exists(cookies):
        cmd[len(base_cmd):len(base_cmd)] = ["--cookies", cookies]
    dl_proxy = _download_proxy_for_url(url)
    if dl_proxy:
        cmd[len(base_cmd):len(base_cmd)] = ["--proxy", dl_proxy]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        if out.returncode != 0 or not out.stdout.strip():
            return None
        info = json.loads(out.stdout)
        media_url = info.get("url") or ""
        if not media_url and isinstance(info.get("formats"), list) and info["formats"]:
            media_url = info["formats"][-1].get("url", "")
        if media_url:
            raw_title = str(info.get("title") or "").strip()
            raw_desc = str(info.get("description") or "").strip()
            return {
                "media_url": media_url,
                "cover_url": info.get("thumbnail") or "",
                "title": raw_title[:60],
                "caption": (f"{raw_title}\n{raw_desc}" if raw_desc else raw_title)[:500],
                "author": info.get("uploader") or info.get("channel") or "",
                "platform": info.get("extractor_key") or urlparse(url).netloc,
                "headers": info.get("http_headers") or {"User-Agent": DEFAULT_UA, "Referer": url},
                "resolver": "yt-dlp",
                "needs_foreign_proxy": is_foreign_url(url),
            }
    except Exception:
        return None
    return None


def resolve_url(raw_url: str) -> dict:
    clean_url = extract_clean_url(raw_url)
    parsed = urlparse(clean_url)
    host = (parsed.netloc or "").lower()
    path_lower = (parsed.path or "").lower()

    base = {
        "source_url": clean_url,
        "media_url": clean_url,
        "cover_url": "",
        "title": "",
        "author": "",
        "platform": host,
        "headers": {"User-Agent": DEFAULT_UA},
        "resolver": "direct",
        "needs_foreign_proxy": is_foreign_url(clean_url),
    }

    if any(path_lower.endswith(ext) for ext in DIRECT_EXTS):
        return base

    if any(p in host for p in SHORT_PLATFORMS):
        for fn in (_try_tikhub, _try_cobalt, _try_ytdlp):
            res = fn(clean_url)
            if res:
                return {**base, **res, "source_url": clean_url}
        return base

    if any(p in host for p in YTDLP_PLATFORMS):
        for fn in (_try_ytdlp, _try_cobalt):
            res = fn(clean_url)
            if res:
                return {**base, **res, "source_url": clean_url}
        return base

    res = _try_ytdlp(clean_url)
    if res:
        return {**base, **res, "source_url": clean_url}
    return base
