"""平台链接解析路由层（v3.7：多平台免费优先轮转 + TikHub 兜底 + 记账与预算熔断）。

轮转策略：
  * 国外与通用平台（X / YouTube / TikTok / Instagram / B站）：Cobalt → yt-dlp → TikHub（免费优先，不行再切付费）；
  * 国内短视频/图文平台（抖音 / 小红书 / 快手）：
      - 抖音：内置免密钥解析 → TikHub → yt-dlp（已知 Cobalt 不支持抖音，毫秒级跳过避免无效等待）；
      - 小红书：TikHub → yt-dlp（已知 Cobalt 同样不支持小红书，毫秒级跳过避免无效等待）；
      - 快手：Cobalt → TikHub → yt-dlp；
  * 当月 TikHub 触及可调预算上限时自动熔断跳过 TikHub，绝不超支。
"""
import json
import os
import re
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlparse

import requests

from .config import PROJECT_ROOT
from .settings import load_settings, redact_settings, save_settings
from .tikhub_meter import allow_tikhub, record_usage

_FULLWIDTH = "\u3000-\u303f\uff00-\uffef\u2018-\u201f\u2026\u4e00-\u9fff"
URL_RE = re.compile(r"https?://[^\s<>\x22\x27" + _FULLWIDTH + r"]+")
_TRAIL = ".,;:!?)]}>'\"，。！？；：、）】》」』…"
SHORT_PLATFORMS = ("douyin.com", "iesdouyin.com", "xiaohongshu.com", "xhslink.com", "kuaishou.com")
YTDLP_PLATFORMS = ("x.com", "twitter.com", "bilibili.com", "b23.tv", "youtube.com", "youtu.be", "tiktok.com", "instagram.com")
COBALT_UNSUPPORTED = ("douyin.com", "iesdouyin.com", "xiaohongshu.com", "xhslink.com")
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

_TRACE = threading.local()


def _note(msg: str) -> None:
    lst = getattr(_TRACE, "notes", None)
    if lst is not None:
        lst.append(str(msg)[:240])


def _http_get(url: str, **kw):
    return requests.get(url, **kw)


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


def _host_matches(host: str, domains: tuple[str, ...]) -> bool:
    h = (host or "").split(":")[0].strip().lower()
    return any(h == d or h.endswith("." + d) for d in domains)


def is_foreign_url(url: str) -> bool:
    host = (urlparse(url).netloc or "").split(":")[0].lower()
    if not host or _is_lan_host(host):
        return False
    if _host_matches(host, DOMESTIC_HOST_HINTS):
        return False
    return _host_matches(host, FOREIGN_HOST_HINTS)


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


def _find_ytdlp_bin() -> str | None:
    env_bin = os.environ.get("LINGGAN_YTDLP", "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin
    hit = shutil.which("yt-dlp")
    if hit:
        return hit
    search_dirs = [PROJECT_ROOT, PROJECT_ROOT / "bin"]
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        search_dirs = [exe_dir, exe_dir / "bin"] + search_dirs
    for d in search_dirs:
        for name in ("yt-dlp.exe", "yt-dlp"):
            cand = d / name
            if cand.is_file():
                return str(cand)
    return None


def _can_import_ytdlp() -> bool:
    try:
        import yt_dlp  # noqa: F401
        return True
    except Exception:
        return False


def _ytdlp_base_cmd() -> list[str] | None:
    exe = _find_ytdlp_bin()
    if exe:
        return [exe]
    if not getattr(sys, "frozen", False) and _can_import_ytdlp():
        return [sys.executable, "-m", "yt_dlp"]
    return None


def get_resolver_status() -> dict:
    s = redact_settings(load_settings())
    eff = _resolver_cfg()
    return {
        "ok": True,
        "resolver": s.get("resolver") or {},
        "ytdlp_available": bool(_ytdlp_base_cmd()),
        "cobalt_configured": bool(eff["cobalt_api_url"]),
        "tikhub_configured": bool(eff["tikhub_api_key"]),
        "download_proxy_configured": bool(eff["download_proxy"]),
    }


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
                r = requests.get(f"{cfg['cobalt_api_url']}{ep}", proxies={"http": None, "https": None}, timeout=8)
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
    host = (urlparse(url).netloc or "").lower()
    matched = next((p for p in COBALT_UNSUPPORTED if p in host), None)
    if matched:
        plat = "抖音" if matched in ("douyin.com", "iesdouyin.com") else "小红书" if matched in ("xiaohongshu.com", "xhslink.com") else matched
        _note(f"Cobalt 不支持{plat}，已毫秒级跳过并轮转下一引擎")
        return None
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    for endpoint, payload in (
        (f"{api}/", {"url": url, "videoQuality": "720"}),
        (f"{api}/api/json", {"url": url, "vQuality": "720"}),
    ):
        try:
            r = requests.post(endpoint, json=payload, headers=headers, proxies={"http": None, "https": None}, timeout=25)
            if r.status_code in (404, 405):
                continue
            try:
                d = r.json()
            except Exception:
                d = {}
            if r.status_code != 200 or d.get("status") == "error":
                err = d.get("error") if isinstance(d.get("error"), (dict, str)) else ""
                code = err.get("code") if isinstance(err, dict) else (err or d.get("text") or "")
                _note(f"Cobalt 返回 HTTP {r.status_code} {code}".strip())
                continue
            media_url = d.get("url") or ""
            if not media_url and isinstance(d.get("picker"), list) and d["picker"]:
                media_url = d["picker"][0].get("url", "")
            if media_url:
                record_usage("cobalt", action="parse", platform=host, ok=True)
                return {
                    "media_url": media_url,
                    "cover_url": "",
                    "title": d.get("filename", ""),
                    "caption": "",
                    "author": "",
                    "platform": host,
                    "headers": {"User-Agent": DEFAULT_UA},
                    "resolver": "cobalt",
                    "needs_foreign_proxy": is_foreign_url(url),
                }
        except Exception as e:
            _note(f"Cobalt 连接失败：{e}")
            continue
    return None


_TIKHUB_BASES = ("https://api.tikhub.io", "https://api.tikhub.dev")


def _tikhub_req(
    method: str,
    path: str,
    *,
    key: str = "",
    params: dict | None = None,
    json_body: dict | None = None,
    timeout: int = 25,
) -> tuple[requests.Response | None, str]:
    """调用 TikHub API：支持 api.tikhub.io / api.tikhub.dev 主备切换，并按代理配置自动路由。"""
    cfg = _resolver_cfg()
    api_key = (key or cfg.get("tikhub_api_key") or "").strip()
    if not api_key:
        return None, "TikHub 未配置 API Key"
    headers = {"Authorization": f"Bearer {api_key}", "User-Agent": DEFAULT_UA}
    proxy = (cfg.get("download_proxy") or "").strip()
    scope = (cfg.get("download_proxy_scope") or "foreign_only").strip().lower()
    proxy_routes: list[tuple[str, dict | None]] = []
    if proxy and scope != "none":
        proxy_routes.append(("proxy", {"http": proxy, "https": proxy}))
    proxy_routes.append(("direct", {"http": None, "https": None}))

    last_err = ""
    for base in _TIKHUB_BASES:
        url = f"{base}{path}"
        for route_name, pdict in proxy_routes:
            try:
                r = requests.request(
                    method.upper(),
                    url,
                    params=params,
                    json=json_body,
                    headers=headers,
                    proxies=pdict,
                    timeout=timeout,
                )
                if r.status_code == 200:
                    return r, ""
                # TikHub 偶发上游风控 400 明确提示 "Please retry"，允许切主备域名重试一次
                if r.status_code == 400 and "please retry" in (r.text or "").lower():
                    last_err = f"{base}({route_name}) HTTP 400 retryable"
                    continue
                if r.status_code in (400, 401, 403, 404, 422):
                    return r, f"HTTP {r.status_code}"
                last_err = f"{base}({route_name}) HTTP {r.status_code}"
            except Exception as e:
                last_err = f"{base}({route_name}) {type(e).__name__}: {str(e)[:120]}"
                continue
    return None, last_err or "TikHub 请求失败"


def _try_tikhub(url: str) -> dict | None:
    key = _resolver_cfg()["tikhub_api_key"]
    if not key:
        _note("TikHub 未配置 API Key，已跳过")
        return None
    ok_budget, reason = allow_tikhub("parse")
    if not ok_budget:
        _note(reason)
        return None
    host = (urlparse(url).netloc or "").lower()
    foreign = is_foreign_url(url)
    try:
        r, err = _tikhub_req("GET", "/api/v1/hybrid/video_data", key=key,
                             params={"url": url, "minimal": "true"}, timeout=30)
        if r is not None and r.status_code == 200:
            data = (r.json() or {}).get("data") or {}
            video_data = data.get("video_data") or {}
            media_url = ""
            if isinstance(video_data, dict):
                media_url = (
                    video_data.get("nwm_video_url_HQ")
                    or video_data.get("nwm_video_url")
                    or video_data.get("wm_video_url_HQ")
                    or video_data.get("wm_video_url")
                    or ""
                )
            if not media_url:
                img_data = data.get("image_data") or {}
                if isinstance(img_data, dict):
                    imgs = img_data.get("no_watermark_image_list") or img_data.get("watermark_image_list") or []
                    if imgs and isinstance(imgs[0], str):
                        media_url = imgs[0]
                media_url = media_url or data.get("nwm_video_url") or ""
            cover_data = data.get("cover_data") if isinstance(data.get("cover_data"), dict) else {}
            cover_url = (
                cover_data.get("origin_cover")
                or cover_data.get("cover")
                or data.get("cover")
                or ""
            )
            if isinstance(cover_url, dict):
                cover_url = ((cover_url.get("url_list") or [""])[0])
            desc = str(data.get("desc") or data.get("title") or "").strip()
            author_obj = data.get("author")
            author = author_obj.get("nickname", "") if isinstance(author_obj, dict) else str(author_obj or "")
            if media_url:
                record_usage("tikhub", action="parse", platform=data.get("platform") or host, ok=True)
                return {
                    "media_url": media_url,
                    "cover_url": str(cover_url),
                    "title": desc[:60],
                    "caption": desc[:500],
                    "author": author,
                    "platform": data.get("platform") or host,
                    "headers": {"User-Agent": DEFAULT_UA, "Referer": url},
                    "resolver": "tikhub",
                    "needs_foreign_proxy": foreign,
                }

        # 平台专用端点兜底（当 hybrid/video_data 返回 400 或空媒体时）
        if "douyin" in host:
            dr, derr = _tikhub_req("GET", "/api/v1/douyin/web/fetch_one_video_by_share_url", key=key,
                                   params={"share_url": url}, timeout=25)
            if dr is not None and dr.status_code == 200:
                aweme = ((dr.json() or {}).get("data") or {}).get("aweme_detail") or {}
                vid_obj = aweme.get("video") or {}
                play_list = ((vid_obj.get("play_addr") or {}).get("url_list") or [])
                murl = play_list[0].replace("playwm", "play") if play_list else ""
                if not murl and isinstance(aweme.get("images"), list) and aweme["images"]:
                    murl = ((aweme["images"][0] or {}).get("url_list") or [""])[0]
                cov = ((vid_obj.get("cover") or {}).get("url_list") or [""])[0] or \
                      ((vid_obj.get("origin_cover") or {}).get("url_list") or [""])[0]
                desc = str(aweme.get("desc") or "").strip()
                if murl or cov:
                    record_usage("tikhub", action="parse", platform="douyin", ok=True)
                    return {
                        "media_url": murl, "cover_url": cov, "title": desc[:60], "caption": desc[:500],
                        "author": (aweme.get("author") or {}).get("nickname", ""), "platform": "douyin",
                        "headers": {"User-Agent": DEFAULT_UA, "Referer": "https://www.douyin.com/"},
                        "resolver": "tikhub", "needs_foreign_proxy": False,
                    }
        elif "xiaohongshu" in host or "xhslink" in host:
            xhs_url = url
            if "xhslink" in host:
                try:
                    rr = _http_get(url, headers={"User-Agent": DEFAULT_UA}, allow_redirects=True, timeout=10)
                    if rr is not None and rr.url:
                        xhs_url = rr.url
                except Exception:
                    pass
            m_id = re.search(r"/(?:item|explore|discovery/item)/([0-9a-fA-F]{24})", xhs_url)
            if m_id:
                nid = m_id.group(1)
                xr, _ = _tikhub_req("GET", "/api/v1/xiaohongshu/app_v2/get_video_note_detail", key=key,
                                    params={"note_id": nid}, timeout=25)
                if xr is not None and xr.status_code == 200:
                    xd = (xr.json() or {}).get("data") or {}
                    items = xd.get("data") if isinstance(xd.get("data"), list) else ([xd] if isinstance(xd, dict) else [])
                    note = (items[0].get("note_list") or [items[0]])[0] if items and isinstance(items[0], dict) else {}
                    if isinstance(note, dict):
                        vstreams = (((note.get("video") or {}).get("media") or {}).get("stream") or {})
                        h264 = vstreams.get("h264") or []
                        murl = (h264[0].get("master_url") or "") if h264 and isinstance(h264[0], dict) else ""
                        imgs = note.get("images_list") or note.get("image_list") or []
                        if not murl and imgs and isinstance(imgs[0], dict):
                            murl = imgs[0].get("url_size_large") or imgs[0].get("url") or ""
                        cov = (imgs[0].get("url") if isinstance(imgs, list) and imgs and isinstance(imgs[0], dict) else "") or ""
                        desc = str(note.get("desc") or note.get("title") or "").strip()
                        if murl or cov:
                            record_usage("tikhub", action="parse", platform="xiaohongshu", ok=True)
                            return {
                                "media_url": murl, "cover_url": cov, "title": str(note.get("title") or desc)[:60],
                                "caption": desc[:500], "author": (note.get("user") or {}).get("nickname", ""),
                                "platform": "xiaohongshu",
                                "headers": {"User-Agent": DEFAULT_UA, "Referer": "https://www.xiaohongshu.com/"},
                                "resolver": "tikhub", "needs_foreign_proxy": False,
                            }
        elif "bilibili" in host or "b23.tv" in host:
            m_bv = re.search(r"(BV[0-9A-Za-z]{8,14})", url)
            if m_bv:
                bvid = m_bv.group(1)
                vr, _ = _tikhub_req("GET", "/api/v1/bilibili/web/fetch_one_video", key=key,
                                    params={"bv_id": bvid}, timeout=20)
                if vr is not None and vr.status_code == 200:
                    vd = ((vr.json() or {}).get("data") or {}).get("data") or {}
                    cid = vd.get("cid") or ((vd.get("pages") or [{}])[0].get("cid") if vd.get("pages") else "")
                    murl = ""
                    if cid:
                        pr, _ = _tikhub_req("GET", "/api/v1/bilibili/web/fetch_video_playurl", key=key,
                                            params={"bv_id": bvid, "cid": cid}, timeout=20)
                        if pr is not None and pr.status_code == 200:
                            pd = ((pr.json() or {}).get("data") or {}).get("data") or {}
                            durl = pd.get("durl") or []
                            if durl and isinstance(durl[0], dict):
                                murl = durl[0].get("url") or ""
                            if not murl:
                                v_dash = ((pd.get("dash") or {}).get("video") or [])
                                if v_dash and isinstance(v_dash[0], dict):
                                    murl = v_dash[0].get("baseUrl") or v_dash[0].get("base_url") or ""
                    cov = vd.get("pic") or ""
                    if cov.startswith("http://"):
                        cov = "https://" + cov[7:]
                    if murl or cov:
                        record_usage("tikhub", action="parse", platform="bilibili", ok=True)
                        return {
                            "media_url": murl, "cover_url": cov,
                            "title": str(vd.get("title") or "")[:60],
                            "caption": str(vd.get("desc") or vd.get("title") or "")[:500],
                            "author": (vd.get("owner") or {}).get("name", ""),
                            "platform": "bilibili",
                            "headers": {"User-Agent": DEFAULT_UA, "Referer": f"https://www.bilibili.com/video/{bvid}"},
                            "resolver": "tikhub", "needs_foreign_proxy": False,
                        }

        detail = err or (f"HTTP {r.status_code}" if r is not None else "empty_media")
        record_usage("tikhub", action="parse", platform=host, ok=False, detail=detail)
        _note(f"TikHub 未拿到媒体地址（{detail}）")
    except Exception as e:
        record_usage("tikhub", action="parse", platform=host, ok=False, detail=str(e)[:80])
        _note(f"TikHub 异常：{e}")
        return None
    return None


def download_with_ytdlp(url: str, max_mb: int = 150, timeout: int = 240) -> Path | None:
    import subprocess
    base_cmd = _ytdlp_base_cmd()
    if not base_cmd:
        _note("未找到 yt-dlp")
        return None
    tmp_dir = Path(tempfile.mkdtemp(prefix="linggan-dl-"))
    cmd = [*base_cmd, "--no-warnings", "--no-playlist", "--max-filesize", f"{max_mb}M",
           "-f", "b[height<=720][protocol^=http]/bv*[height<=720]+ba/b[height<=720]/b",
           "--merge-output-format", "mp4", "-o", str(tmp_dir / "media.%(ext)s"), url]
    cookies = _resolver_cfg()["ytdlp_cookies_file"]
    if cookies and os.path.exists(cookies):
        cmd[len(base_cmd):len(base_cmd)] = ["--cookies", cookies]
    dl_proxy = _download_proxy_for_url(url)
    if dl_proxy:
        cmd[len(base_cmd):len(base_cmd)] = ["--proxy", dl_proxy]
    try:
        from .frames import _find_bin
        cmd[len(base_cmd):len(base_cmd)] = ["--ffmpeg-location", _find_bin("ffmpeg")]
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
    base_cmd = _ytdlp_base_cmd()
    if not base_cmd:
        _note("未找到 yt-dlp")
        return None
    host = (urlparse(url).netloc or "").lower()
    cmd = [*base_cmd, "--no-warnings", "--dump-single-json",
           "-f", "b[height<=720][protocol^=http]/bv*[height<=720]+ba/b[height<=720]/b/best", url]
    cookies = _resolver_cfg()["ytdlp_cookies_file"]
    if cookies and os.path.exists(cookies):
        cmd[len(base_cmd):len(base_cmd)] = ["--cookies", cookies]
    dl_proxy = _download_proxy_for_url(url)
    if dl_proxy:
        cmd[len(base_cmd):len(base_cmd)] = ["--proxy", dl_proxy]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        if out.returncode != 0 or not out.stdout.strip():
            tail = [ln for ln in (out.stderr or "").strip().splitlines() if ln.strip()][-1:] or ["无输出"]
            _note(f"yt-dlp 失败：{tail[0][:180]}")
            return None
        info = json.loads(out.stdout)
        media_url = info.get("url") or ""
        if not media_url and isinstance(info.get("formats"), list) and info["formats"]:
            media_url = info["formats"][-1].get("url", "")
        if media_url:
            record_usage("yt-dlp", action="parse", platform=host, ok=True)
            raw_title = str(info.get("title") or "").strip()
            raw_desc = str(info.get("description") or "").strip()
            return {
                "media_url": media_url,
                "cover_url": info.get("thumbnail") or "",
                "title": raw_title[:60],
                "caption": (f"{raw_title}\n{raw_desc}" if raw_desc else raw_title)[:500],
                "author": info.get("uploader") or info.get("channel") or "",
                "platform": info.get("extractor_key") or host,
                "headers": info.get("http_headers") or {"User-Agent": DEFAULT_UA, "Referer": url},
                "resolver": "yt-dlp",
                "needs_foreign_proxy": is_foreign_url(url),
            }
    except Exception:
        return None
    return None


MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
_DY_ID_RES = (re.compile(r"/(?:video|note|slides)/(\d{8,25})"), re.compile(r"(?:modal_id|aweme_id|item_ids)=(\d{8,25})"))


def _douyin_id(url: str) -> str:
    for rx in _DY_ID_RES:
        m = rx.search(url or "")
        if m:
            return m.group(1)
    return ""


def _try_douyin_share(url: str) -> dict | None:
    host = (urlparse(url).netloc or "").lower()
    if "douyin" not in host:
        return None
    headers = {"User-Agent": MOBILE_UA, "Referer": "https://www.douyin.com/"}
    vid = _douyin_id(url)
    try:
        if not vid:
            r = _http_get(url, headers=headers, timeout=15, allow_redirects=True, proxies={"http": None, "https": None})
            vid = _douyin_id(str(getattr(r, "url", "") or "")) or _douyin_id(getattr(r, "text", "") or "")
        if not vid:
            _note("抖音内置解析：短链跳转后没拿到作品 ID")
            return None
        page = _http_get(f"https://www.iesdouyin.com/share/video/{vid}/", headers=headers, timeout=15,
                         proxies={"http": None, "https": None})
        html = getattr(page, "text", "") or ""
        m = re.search(r"window\._ROUTER_DATA\s*=\s*(\{.*?\})\s*</script>", html, re.S)
        if not m:
            _note(f"抖音内置解析：分享页无 _ROUTER_DATA（HTTP {getattr(page, 'status_code', '?')}）")
            return None
        data = json.loads(m.group(1))
        info = None
        for v in (data.get("loaderData") or {}).values():
            if isinstance(v, dict) and isinstance(v.get("videoInfoRes"), dict):
                lst = v["videoInfoRes"].get("item_list") or []
                if lst:
                    info = lst[0]
                    break
        if not info:
            _note("抖音内置解析：作品信息为空")
            return None
        video = info.get("video") or {}
        urls = ((video.get("play_addr") or {}).get("url_list") or [])
        media_url = urls[0].replace("playwm", "play") if urls else ""
        images = info.get("images") or []
        if not media_url and images:
            media_url = ((images[0] or {}).get("url_list") or [""])[0]
        cover = ((video.get("cover") or {}).get("url_list") or [""])[0] or \
                ((video.get("origin_cover") or {}).get("url_list") or [""])[0]
        desc = str(info.get("desc") or "").strip()
        if not media_url and not cover:
            _note("抖音内置解析：没找到播放地址和封面")
            return None
        record_usage("douyin-share", action="parse", platform="douyin", ok=True)
        return {"media_url": media_url, "cover_url": cover, "title": desc[:60], "caption": desc[:500],
                "author": (info.get("author") or {}).get("nickname", ""), "platform": "douyin",
                "headers": headers, "resolver": "douyin-share", "needs_foreign_proxy": False,
                "image_count": len(images)}
    except Exception as e:
        _note(f"抖音内置解析异常：{e}")
        return None


def _log_resolver_error(message: str) -> None:
    try:
        from .monitor import _append_event
        _append_event("error", "视频解析", message)
    except Exception:
        pass


# v3.7.12: douyin /search/ fallback (self-contained)
def _extract_first_douyin_aweme_id(obj):
    if isinstance(obj, dict):
        aid = str(obj.get("aweme_id") or "").strip()
        if aid.isdigit() and len(aid) >= 18:
            return aid
        for v in obj.values():
            found = _extract_first_douyin_aweme_id(v)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj[:15]:
            found = _extract_first_douyin_aweme_id(item)
            if found:
                return found
    return ""


def _expand_douyin_search_url(raw_url: str, notes: list) -> str:
    import re as _re
    from urllib.parse import unquote as _unquote
    clean_raw = extract_clean_url(raw_url)
    m = _re.search(r"https?://(?:www\.)?douyin\.com/search/([^/?#\s]+)", clean_raw or "", _re.I)
    if not m:
        return raw_url
    kw = _unquote(m.group(1)).strip()[:40]
    if not kw:
        return raw_url
    key = _resolver_cfg().get("tikhub_api_key", "")
    if not key:
        notes.append("douyin_search_skip: no tikhub_api_key")
        return raw_url
    try:
        from .tikhub_meter import allow_tikhub, record_usage
        ok_budget, reason = allow_tikhub("search")
        if not ok_budget:
            notes.append(f"douyin_search_skip: {reason}")
            return raw_url
    except Exception:
        record_usage = None
    for ep in ("/api/v1/douyin/search/fetch_general_search_v1", "/api/v1/douyin/search/fetch_general_search_v2"):
        try:
            r, err = _tikhub_req("POST", ep, key=key, json_body={"keyword": kw, "cursor": 0, "sort_type": "1"}, timeout=20)
            ok_http = r is not None and r.status_code == 200
            if record_usage:
                record_usage("tikhub", action="search", platform="douyin", ok=ok_http,
                             detail=f"search_fallback kw={kw[:16]} " + (f"HTTP {r.status_code}" if r is not None else str(err)[:40]))
            if ok_http:
                aid = _extract_first_douyin_aweme_id(r.json())
                if aid:
                    notes.append(f"douyin_search_expanded: {kw[:16]} -> video/{aid}")
                    return f"https://www.douyin.com/video/{aid}"
        except Exception as e:
            notes.append(f"douyin_search_err: {str(e)[:60]}")
    notes.append(f"douyin_search_empty: {kw[:16]}")
    return raw_url


def resolve_url(raw_url: str) -> dict:
    """多平台免费优先轮转：Cobalt / 内置解析 / yt-dlp 先上，搞不定自动转 TikHub 兜底。"""
    _TRACE.notes = []
    try:
        if "douyin.com/search/" in (raw_url or ""):
            raw_url = _expand_douyin_search_url(raw_url, _TRACE.notes)
        res = _resolve(raw_url)
    finally:
        notes = list(getattr(_TRACE, "notes", []) or [])
        _TRACE.notes = None
    res["resolver_trace"] = notes
    if res.get("resolver") == "direct" and notes:
        src = str(res.get("source_url") or raw_url or "")[:80]
        _log_resolver_error(f"链接解析失败（{src}）：" + " | ".join(notes[-3:]))
    return res


def _resolve(raw_url: str) -> dict:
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

    # 1. 国内短视频/图文：优先免费内置解析 / Cobalt，失败自动转 TikHub 兜底
    if any(p in host for p in SHORT_PLATFORMS):
        if "douyin" in host:
            chain = (_try_douyin_share, _try_tikhub, _try_ytdlp)
        else:
            chain = (_try_cobalt, _try_tikhub, _try_ytdlp)
        for fn in chain:
            res = fn(clean_url)
            if res:
                return {**base, **res, "source_url": clean_url}
        _note("免费解析与 TikHub 兜底均未成功")
        return base

    # 2. 国外与通用平台（X/YouTube/TikTok/B站/IG）：Cobalt 优先 → yt-dlp → TikHub 兜底
    if any(p in host for p in YTDLP_PLATFORMS):
        for fn in (_try_cobalt, _try_ytdlp, _try_tikhub):
            res = fn(clean_url)
            if res:
                return {**base, **res, "source_url": clean_url}
        _note("Cobalt、yt-dlp 与 TikHub 均未解析出媒体地址")
        return base

    # 3. 其他未知平台：Cobalt → yt-dlp → TikHub
    for fn in (_try_cobalt, _try_ytdlp, _try_tikhub):
        res = fn(clean_url)
        if res:
            return {**base, **res, "source_url": clean_url}
    return base
