"""外网中转域名配置与 DDNS-go 自动填充。

优先级：
1. 环境变量 LINGGAN_PUBLIC_URL（及常见别名 PUBLIC_URL / LINGGAN_RELAY_URL / EXTERNAL_URL）
2. 工作台手动保存的域名（linggan.config.json 中的 public_url）
3. 当前 HTTP 请求头（X-Forwarded-Host / Host + X-Forwarded-Proto / CF-Visitor，仅非本机域名）
4. DDNS-go 检测到的域名（.ddns_go_config.yaml / ddns_go_config.yaml，用于本地部署预填充且支持修改）
5. （可选 / Docker 挂载）显式配置的隧道文件（LINGGAN_RELAY_CONFIG_PATHS 或 Docker /relay-config）
"""
from __future__ import annotations

import json
import os
import platform
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

from .config import PROJECT_ROOT, get_data_dir
from .settings import load_settings, save_settings

_LOCK = threading.Lock()
_CACHE: dict[str, Any] = {"ts": 0.0, "ddns": [], "tunnel": []}
_LAST_REQUEST_PUBLIC_URL: str = ""

_LOCAL_HOSTS = {
    "",
    "127.0.0.1",
    "localhost",
    "::1",
    "[::1]",
    "0.0.0.0",
    "host.docker.internal",
    "testserver",
}
_HOST_HEADER_RE = re.compile(r"^[A-Za-z0-9.\-:\[\]]+$")
_TRYCLOUDFLARE_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)
_IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")


def get_local_port() -> int:
    for key in ("LINGGAN_PORT", "PORT"):
        raw = os.environ.get(key, "").strip()
        if raw.isdigit():
            return int(raw)
    return 8080


def get_local_url(port: int | None = None) -> str:
    p = port or get_local_port()
    return f"http://127.0.0.1:{p}"


def _strip_host_port(host: str) -> str:
    h = (host or "").strip().lower()
    if h.startswith("["):
        end = h.find("]")
        return h[: end + 1] if end != -1 else h
    if h.count(":") == 1:
        return h.split(":", 1)[0]
    return h


def is_local_host(host: str) -> bool:
    bare = _strip_host_port(host)
    return bare in _LOCAL_HOSTS or bare.startswith("127.")


def normalize_base_url(raw: str, default_scheme: str = "https") -> str:
    s = (raw or "").strip().rstrip("/")
    if not s or any(ch in s for ch in ("\r", "\n", "\t", " ")):
        return ""
    if "://" not in s:
        bare = _strip_host_port(s.split("/", 1)[0])
        scheme = "http" if (is_local_host(bare) or _IPV4_RE.match(bare)) else default_scheme
        s = f"{scheme}://{s}"
    try:
        parsed = urlparse(s)
    except Exception:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme}://{parsed.netloc}{path}"


def _split_paths(raw: str) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for part in re.split(r"[,\n;]+", raw):
        part = part.strip()
        if not part:
            continue
        if os.pathsep == ":" and ":" in part:
            out.extend(p.strip() for p in part.split(":") if p.strip())
        else:
            out.append(part)
    return out


def _port_in_service(service: str, target_port: int) -> bool:
    if not service:
        return False
    m = re.search(r":(\d+)(?:/|$)", service.strip())
    return bool(m and int(m.group(1)) == target_port)


def _extract_cf_scheme(headers: dict[str, str], fallback: str = "http") -> str:
    xfp = (headers.get("x-forwarded-proto") or headers.get("x-forwarded-scheme") or "").split(",")[0].strip().lower()
    if xfp in ("http", "https"):
        return xfp
    cfv = headers.get("cf-visitor") or ""
    if cfv:
        try:
            scheme = (json.loads(cfv).get("scheme") or "").lower()
            if scheme in ("http", "https"):
                return scheme
        except Exception:
            pass
    return fallback if fallback in ("http", "https") else "http"


def extract_request_base_url(headers: Any, url_scheme: str = "http") -> tuple[str, bool]:
    """从 HTTP 请求头提取当前访问 URL，返回 (base_url, is_external)。"""
    if not headers:
        return "", False
    norm = {str(k).lower(): str(v) for k, v in dict(headers).items()}
    raw_host = (norm.get("x-forwarded-host") or norm.get("host") or "").split(",")[0].strip()
    if not raw_host or not _HOST_HEADER_RE.match(raw_host):
        return "", False
    scheme = _extract_cf_scheme(norm, fallback=url_scheme)
    base = normalize_base_url(f"{scheme}://{raw_host}", default_scheme=scheme)
    if not base:
        return "", False
    external = not is_local_host(raw_host) and not _IPV4_RE.match(_strip_host_port(raw_host))
    has_proxy_sig = bool(norm.get("cf-ray") or norm.get("cf-connecting-ip") or norm.get("x-forwarded-host"))
    if external and has_proxy_sig:
        global _LAST_REQUEST_PUBLIC_URL
        with _LOCK:
            _LAST_REQUEST_PUBLIC_URL = base
    return base, external


# ---------- DDNS-go 解析 ----------

def _ddns_domain_to_fqdn(raw_dom: str) -> str:
    dom = (raw_dom or "").strip().strip("\"'")
    if not dom or dom in ("@", "*"):
        return ""
    # ddns-go 支持 "sub:root.com" 写法
    if ":" in dom:
        sub, root = dom.split(":", 1)
        sub = sub.strip()
        root = root.strip().lstrip(".")
        if not root:
            return ""
        if not sub or sub == "@":
            return root
        return f"{sub}.{root}"
    return dom


def _parse_ddns_go_yaml(path: Path, target_port: int) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return []
    if not text.strip():
        return []

    domains_found: list[tuple[str, str]] = []  # (fqdn, stack_label)
    try:
        import yaml
        data = yaml.safe_load(text)
        if isinstance(data, dict):
            blocks = data.get("dnsconf")
            if not isinstance(blocks, list):
                blocks = [data]
        elif isinstance(data, list):
            blocks = data
        else:
            blocks = []
        for blk in blocks:
            if not isinstance(blk, dict):
                continue
            for stack in ("ipv4", "ipv6"):
                sec = blk.get(stack)
                if not isinstance(sec, dict):
                    continue
                if sec.get("enable") is False:
                    continue
                for raw_d in (sec.get("domains") or []):
                    fqdn = _ddns_domain_to_fqdn(str(raw_d or ""))
                    if fqdn:
                        domains_found.append((fqdn, stack))
    except Exception:
        # 兜底正则解析（无 PyYAML 时）
        in_domains = False
        for raw_line in text.splitlines():
            s = raw_line.strip()
            if s.startswith("domains:"):
                in_domains = True
                inline = s[len("domains:"):].strip().strip("[]")
                for part in inline.split(","):
                    fqdn = _ddns_domain_to_fqdn(part)
                    if fqdn:
                        domains_found.append((fqdn, "ddns"))
                continue
            if in_domains:
                if s.startswith("- "):
                    fqdn = _ddns_domain_to_fqdn(s[2:])
                    if fqdn:
                        domains_found.append((fqdn, "ddns"))
                elif s and not s.startswith("#"):
                    in_domains = False

    results: list[dict] = []
    seen_fqdn: set[str] = set()
    for fqdn, stack in domains_found:
        if fqdn in seen_fqdn:
            continue
        seen_fqdn.add(fqdn)
        # DDNS-go 直连默认按 http://<domain>:<port> 预填充，用户在设置框里可自行改端口或 https
        url = normalize_base_url(f"http://{fqdn}:{target_port}", default_scheme="http")
        if url:
            results.append({
                "url": url,
                "domain": fqdn,
                "stack": stack,
                "provider": "ddns-go",
                "source": "ddns-go",
                "config_path": str(path),
                "target_service": get_local_url(target_port),
                "port_match": True,
                "score": 90,
            })
    return results


def _ddns_scan_paths() -> list[Path]:
    paths: list[Path] = []
    explicit = os.environ.get("LINGGAN_DDNS_CONFIG_PATH", "").strip()
    if explicit:
        for p in _split_paths(explicit):
            paths.append(Path(p).expanduser())

    for d_raw in _split_paths(os.environ.get("LINGGAN_RELAY_SCAN_DIRS", "")):
        d = Path(d_raw).expanduser()
        paths.extend([d / ".ddns_go_config.yaml", d / "ddns_go_config.yaml"])

    data_dir = get_data_dir()
    paths.extend([
        PROJECT_ROOT / ".ddns_go_config.yaml",
        PROJECT_ROOT / "ddns_go_config.yaml",
        PROJECT_ROOT / "relay-config" / ".ddns_go_config.yaml",
        PROJECT_ROOT / "relay-config" / "ddns_go_config.yaml",
        data_dir / ".ddns_go_config.yaml",
        Path.home() / ".ddns_go_config.yaml",
        Path.home() / "ddns_go_config.yaml",
    ])
    if platform.system().lower() == "windows":
        paths.extend([
            Path(r"D:\software\ddns-go\.ddns_go_config.yaml"),
            Path(r"D:\software\ddns-go\ddns_go_config.yaml"),
            Path(r"C:\software\ddns-go\.ddns_go_config.yaml"),
        ])
    else:
        paths.extend([
            Path("/relay-config/.ddns_go_config.yaml"),
            Path("/relay-config/ddns_go_config.yaml"),
            Path("/etc/ddns-go/.ddns_go_config.yaml"),
            Path("/etc/ddns-go/ddns_go_config.yaml"),
            Path("/root/.ddns_go_config.yaml"),
        ])
    return paths


# ---------- 可选隧道配置解析（仅显式路径 / Docker /relay-config / LINGGAN_RELAY_AUTO_TUNNEL=1） ----------

def _parse_cf_manager_json(path: Path, target_port: int) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    mode = str(data.get("mode") or "").lower()
    if not (any(k in data for k in ("public_hostname", "tunnel_id", "ingress")) or mode in ("quick", "token", "config")):
        return []
    results: list[dict] = []
    service = str(data.get("service") or "")
    ingress = data.get("ingress") if isinstance(data.get("ingress"), list) else []
    port_matched = _port_in_service(service, target_port) or any(
        isinstance(r, dict) and _port_in_service(str(r.get("service") or ""), target_port) for r in ingress
    )
    pub = normalize_base_url(str(data.get("public_hostname") or ""))
    if pub:
        results.append({
            "url": pub,
            "provider": "cloudflared-manager",
            "source": "config_file",
            "config_path": str(path),
            "target_service": service,
            "port_match": port_matched,
            "score": 85 if port_matched else 75,
        })
    for rule in ingress:
        if not isinstance(rule, dict):
            continue
        host = str(rule.get("hostname") or "").strip()
        svc = str(rule.get("service") or "").strip()
        if not host or host.startswith("*") or svc.startswith("http_status:"):
            continue
        url = normalize_base_url(host)
        if url:
            pm = _port_in_service(svc, target_port)
            results.append({
                "url": url,
                "provider": "cloudflared-manager",
                "source": "config_file",
                "config_path": str(path),
                "target_service": svc,
                "port_match": pm,
                "score": 82 if pm else 65,
            })
    return results


def _parse_cloudflared_yaml(path: Path, target_port: int) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return []
    if not text.strip():
        return []
    results: list[dict] = []
    cur_host = ""
    cur_svc = ""

    def _flush():
        nonlocal cur_host, cur_svc
        if cur_host and not cur_host.startswith("*") and not cur_svc.startswith("http_status:"):
            url = normalize_base_url(cur_host)
            if url:
                pm = _port_in_service(cur_svc, target_port)
                results.append({
                    "url": url,
                    "provider": "cloudflared",
                    "source": "config_file",
                    "config_path": str(path),
                    "target_service": cur_svc,
                    "port_match": pm,
                    "score": 82 if pm else 65,
                })
        cur_host = ""
        cur_svc = ""

    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("- "):
            _flush()
            line = line[2:].strip()
        mh = re.match(r'^hostname\s*:\s*["\']?([^"\'\s]+)["\']?$', line)
        if mh:
            cur_host = mh.group(1)
            continue
        ms = re.match(r'^service\s*:\s*["\']?([^"\'\s]+)["\']?$', line)
        if ms:
            cur_svc = ms.group(1)
    _flush()
    return results


def _parse_frp_config(path: Path, target_port: int) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return []
    results: list[dict] = []
    for blk in re.split(r"(?m)^\[", text):
        pm_m = re.search(r"(?im)^\s*(?:local_?port)\s*=\s*(\d+)", blk)
        local_port = int(pm_m.group(1)) if pm_m else None
        pm = local_port == target_port
        dm = re.search(r"(?im)^\s*(?:custom_?domains|customDomains)\s*=\s*(.+)$", blk)
        if dm:
            for item in dm.group(1).strip().strip("[]").split(","):
                url = normalize_base_url(item.strip().strip("\"'"))
                if url:
                    results.append({
                        "url": url,
                        "provider": "frp",
                        "source": "config_file",
                        "config_path": str(path),
                        "target_service": f"127.0.0.1:{local_port}" if local_port else "",
                        "port_match": pm,
                        "score": 80 if pm else 60,
                    })
    return results


def _scan_opt_in_tunnels(target_port: int) -> list[dict]:
    """仅在显式配置路径、Docker /relay-config 或开启 LINGGAN_RELAY_AUTO_TUNNEL=1 时扫描隧道配置。"""
    files_to_check: list[Path] = []
    for raw in _split_paths(os.environ.get("LINGGAN_RELAY_CONFIG_PATHS", "")):
        files_to_check.append(Path(raw).expanduser())

    dirs: list[Path] = []
    for d_raw in _split_paths(os.environ.get("LINGGAN_RELAY_SCAN_DIRS", "")):
        dirs.append(Path(d_raw).expanduser())
    if Path("/.dockerenv").exists() or os.environ.get("LINGGAN_RELAY_AUTO_TUNNEL", "").strip() == "1":
        dirs.extend([Path("/relay-config"), PROJECT_ROOT / "relay-config"])

    seen_dirs: set[Path] = set()
    for d in dirs:
        try:
            rd = d.resolve()
        except Exception:
            rd = d
        if rd in seen_dirs:
            continue
        try:
            is_dir = d.is_dir()
        except OSError:
            continue
        if not is_dir:
            continue
        seen_dirs.add(rd)
        for name in ("config.json", "config.yml", "config.yaml", "tunnel.yml", "tunnel.yaml", "frpc.toml", "frpc.ini"):
            cand = d / name
            try:
                if cand.is_file():
                    files_to_check.append(cand)
            except OSError:
                continue

    candidates: list[dict] = []
    seen_files: set[Path] = set()
    for fp in files_to_check:
        try:
            rfp = fp.resolve()
        except Exception:
            rfp = fp
        if rfp in seen_files or not fp.is_file():
            continue
        seen_files.add(rfp)
        lname = fp.name.lower()
        if lname == "config.json":
            candidates.extend(_parse_cf_manager_json(fp, target_port))
        elif lname in ("config.yml", "config.yaml", "tunnel.yml", "tunnel.yaml"):
            candidates.extend(_parse_cloudflared_yaml(fp, target_port))
        elif lname in ("frpc.toml", "frpc.ini"):
            candidates.extend(_parse_frp_config(fp, target_port))
    return candidates


def _scan_ddns_candidates(target_port: int) -> list[dict]:
    found: list[dict] = []
    seen: set[Path] = set()
    for fp in _ddns_scan_paths():
        try:
            rfp = fp.resolve()
        except Exception:
            rfp = fp
        if rfp in seen:
            continue
        try:
            is_file = fp.is_file()
        except OSError:
            # 候选路径所在目录没有访问权限（如CI/容器里非root用户探测 /root/... 时）：当作不存在，跳过即可
            continue
        if not is_file:
            continue
        seen.add(rfp)
        found.extend(_parse_ddns_go_yaml(fp, target_port))
    return found


def _get_cached_scans(target_port: int, refresh: bool = False) -> tuple[list[dict], list[dict]]:
    ttl = float(os.environ.get("LINGGAN_RELAY_CACHE_TTL", "15") or 0)
    now = time.monotonic()
    with _LOCK:
        if not refresh and ttl > 0 and _CACHE.get("port") == target_port and (now - _CACHE["ts"]) < ttl:
            return list(_CACHE["ddns"]), list(_CACHE["tunnel"])
    ddns = _scan_ddns_candidates(target_port)
    tunnel = _scan_opt_in_tunnels(target_port)
    with _LOCK:
        _CACHE["ts"] = now
        _CACHE["port"] = target_port
        _CACHE["ddns"] = list(ddns)
        _CACHE["tunnel"] = list(tunnel)
    return ddns, tunnel


def save_manual_public_url(raw_url: str) -> dict[str, Any]:
    val = (raw_url or "").strip()
    if not val:
        save_settings({"public_url": ""})
        return {"ok": True, "public_url": ""}
    norm = normalize_base_url(val)
    if not norm:
        return {"ok": False, "error": "域名格式无效，请填写如 https://your-domain.com 或 http://domain:8080"}
    save_settings({"public_url": norm})
    return {"ok": True, "public_url": norm}


def save_relay_settings(payload: dict[str, Any]) -> dict[str, Any]:
    """保存勾选型外网配置：Cloudflare Tunnel（手动）或 DDNS-go（检测预填+可改）或 none。"""
    payload = dict(payload or {})
    if "active_mode" not in payload and "public_url" in payload:
        return save_manual_public_url(str(payload.get("public_url") or ""))

    cur = (load_settings().get("relay") or {})
    mode = str(payload.get("active_mode") or cur.get("active_mode") or "auto").strip().lower()
    if mode not in ("auto", "cloudflare", "ddns", "none"):
        return {"ok": False, "error": "active_mode 仅支持 cloudflare / ddns / none / auto"}

    cf_raw = str(payload.get("cloudflare_url") if "cloudflare_url" in payload else (cur.get("cloudflare_url") or "")).strip()
    ddns_raw = str(payload.get("ddns_url") if "ddns_url" in payload else (cur.get("ddns_url") or "")).strip()

    cf_norm = ""
    if cf_raw:
        cf_norm = normalize_base_url(cf_raw)
        if not cf_norm:
            return {"ok": False, "error": "Cloudflare Tunnel 域名格式无效，请填写如 https://your-domain.com"}

    ddns_norm = ""
    if ddns_raw:
        ddns_norm = normalize_base_url(ddns_raw, default_scheme="http")
        if not ddns_norm:
            return {"ok": False, "error": "DDNS-go 域名格式无效，请填写如 http://domain:8080"}

    active_url = ""
    if mode == "cloudflare":
        active_url = cf_norm
    elif mode == "ddns":
        active_url = ddns_norm

    save_settings({
        "public_url": active_url,
        "relay": {
            "active_mode": mode,
            "cloudflare_url": cf_norm,
            "ddns_url": ddns_norm,
        },
    })
    return {"ok": True, "active_mode": mode, "cloudflare_url": cf_norm, "ddns_url": ddns_norm, "public_url": active_url}


def detect_relay(
    request_headers: Any = None,
    request_scheme: str = "http",
    local_port: int | None = None,
    refresh: bool = False,
    include_internal_paths: bool = True,
) -> dict[str, Any]:
    """检测外网域名：环境变量 > 勾选模式（Cloudflare Tunnel / DDNS-go / none）> 请求头 > DDNS-go 自动填充。"""
    port = local_port or get_local_port()
    settings = load_settings()
    relay_cfg = settings.get("relay") or {}
    active_mode = str(relay_cfg.get("active_mode") or "auto").strip().lower()
    saved_cf = normalize_base_url(str(relay_cfg.get("cloudflare_url") or ""))
    saved_ddns = normalize_base_url(str(relay_cfg.get("ddns_url") or ""), default_scheme="http")
    saved_manual = normalize_base_url(str(settings.get("public_url") or ""))

    ddns_list, tunnel_list = _get_cached_scans(port, refresh=refresh)
    ddns_out = [dict(x) for x in ddns_list]
    ddns_suggested = ddns_out[0]["url"] if ddns_out else ""
    effective_ddns_input = saved_ddns or ddns_suggested
    effective_cf_input = saved_cf or (tunnel_list[0]["url"] if tunnel_list else "")

    candidates: list[dict] = []
    env_url = ""
    env_source = ""
    for env_key in ("LINGGAN_PUBLIC_URL", "PUBLIC_URL", "LINGGAN_RELAY_URL", "EXTERNAL_URL"):
        val = normalize_base_url(os.environ.get(env_key, ""))
        if val:
            env_url = val
            env_source = f"env:{env_key}"
            candidates.append({
                "url": val,
                "provider": "env",
                "source": env_source,
                "config_path": "",
                "target_service": get_local_url(port),
                "port_match": True,
                "score": 250,
            })
            break

    req_url, req_external = extract_request_base_url(request_headers, url_scheme=request_scheme)

    if active_mode == "none":
        pass
    elif active_mode == "cloudflare":
        if effective_cf_input:
            candidates.append({
                "url": effective_cf_input,
                "provider": "cloudflare-tunnel",
                "source": "selected:cloudflare",
                "config_path": "",
                "target_service": get_local_url(port),
                "port_match": True,
                "score": 220,
            })
    elif active_mode == "ddns":
        if effective_ddns_input:
            candidates.append({
                "url": effective_ddns_input,
                "provider": "ddns-go",
                "source": "selected:ddns" if saved_ddns else "ddns-go",
                "config_path": ddns_out[0]["config_path"] if ddns_out else "",
                "target_service": get_local_url(port),
                "port_match": True,
                "score": 220,
            })
    else:
        # auto 模式：保留向后兼容
        if saved_manual:
            candidates.append({
                "url": saved_manual,
                "provider": "manual",
                "source": "manual_setting",
                "config_path": "",
                "target_service": get_local_url(port),
                "port_match": True,
                "score": 180,
            })
        if req_url and req_external:
            candidates.append({
                "url": req_url,
                "provider": "http-proxy",
                "source": "request_header",
                "config_path": "",
                "target_service": get_local_url(port),
                "port_match": True,
                "score": 150,
            })
        candidates.extend(ddns_list)
        candidates.extend(tunnel_list)
        with _LOCK:
            last_req = _LAST_REQUEST_PUBLIC_URL
        if last_req:
            candidates.append({
                "url": last_req,
                "provider": "http-proxy",
                "source": "recent_request",
                "config_path": "",
                "target_service": get_local_url(port),
                "port_match": True,
                "score": 70,
            })

    best_by_url: dict[str, dict] = {}
    for c in candidates:
        u = c.get("url", "")
        if not u:
            continue
        prev = best_by_url.get(u)
        if prev is None or c.get("score", 0) > prev.get("score", 0):
            best_by_url[u] = dict(c)

    ranked = sorted(best_by_url.values(), key=lambda x: x.get("score", 0), reverse=True)
    if not include_internal_paths:
        for item in ranked:
            item["config_path"] = ""
            item["target_service"] = ""
        for item in ddns_out:
            item["config_path"] = ""
            item["target_service"] = ""

    primary = ranked[0] if ranked else None
    public_url = primary["url"] if primary else ""
    local_url = get_local_url(port)
    effective_base = public_url or (local_url if active_mode == "none" else (req_url or local_url))

    return {
        "detected": bool(public_url),
        "public_url": public_url,
        "active_mode": active_mode,
        "cloudflare_url": effective_cf_input,
        "ddns_url": effective_ddns_input,
        "manual_public_url": saved_manual,
        "ddns_suggested_url": ddns_suggested,
        "ddns_candidates": ddns_out,
        "local_url": local_url,
        "effective_base_url": effective_base,
        "source": primary["source"] if primary else ("selected:none" if active_mode == "none" else "none"),
        "provider": primary["provider"] if primary else "",
        "config_path": primary["config_path"] if primary else "",
        "candidates": ranked,
    }


def _to_file_url(rel_path: str, base_url: str) -> str:
    if not rel_path or not base_url:
        return ""
    norm = str(rel_path).replace("\\", "/").lstrip("/")
    if norm.startswith("library/"):
        norm = norm[len("library/"):]
    return f"{base_url.rstrip('/')}/files/{quote(norm, safe='/')}"


def enrich_item_urls(item: dict, base_url: str, public_url: str = "") -> dict:
    """为素材条目附加可远程访问的完整 HTTP(S) URL。"""
    if not item:
        return item
    out = dict(item)
    effective = (public_url or base_url or "").rstrip("/")
    out["public_base_url"] = public_url
    if effective and out.get("id"):
        out["item_api_url"] = f"{effective}/api/items/{quote(str(out['id']), safe='')}"
    for path_key, url_key in (
        ("preview_path", "preview_url"),
        ("original_path", "original_url"),
        ("frame_start", "frame_start_url"),
        ("frame_middle", "frame_middle_url"),
        ("frame_end", "frame_end_url"),
    ):
        val = out.get(path_key) or ""
        out[url_key] = _to_file_url(val, effective) if val else ""
    return out


def build_integration_payload(
    request_headers: Any = None,
    request_scheme: str = "http",
    local_port: int | None = None,
    refresh: bool = False,
    auth_mode: str = "none",
    auth_bound: bool = False,
    agent_token_enabled: bool = False,
    mcp_require_auth: bool = True,
    mcp_token: str = "",
    include_internal_paths: bool = True,
) -> dict[str, Any]:
    info = detect_relay(
        request_headers=request_headers,
        request_scheme=request_scheme,
        local_port=local_port,
        refresh=refresh,
        include_internal_paths=include_internal_paths,
    )
    base = info["effective_base_url"]
    mcp_url = f"{base}/mcp" if base else ""
    api_base_url = f"{base}/api" if base else ""
    files_base_url = f"{base}/files" if base else ""

    headers_hint: dict[str, str] = {}
    if mcp_require_auth or (auth_mode == "otp" and auth_bound):
        if include_internal_paths and mcp_token:
            headers_hint["Authorization"] = f"Bearer {mcp_token}"
        else:
            headers_hint["Authorization"] = "Bearer <MCP_TOKEN>"

    streamable_entry: dict[str, Any] = {
        "type": "streamable-http",
        "url": mcp_url,
    }
    if headers_hint:
        streamable_entry["headers"] = headers_hint

    if mcp_require_auth:
        note = "MCP 已开启令牌鉴权（含 OTP 防护），远程智能体需在请求头携带 Authorization: Bearer <MCP_TOKEN>。"
    elif auth_mode == "otp" and auth_bound:
        note = "OTP 模式已开启，访问 /api/* 和 /files/* 需携带 OTP 会话 Bearer Token 或 LINGGAN_AGENT_TOKEN。"
    else:
        note = "当前为免鉴权模式，建议保持开启 MCP 访问令牌。"

    return {
        "ok": True,
        **info,
        "mcp_url": mcp_url,
        "api_base_url": api_base_url,
        "files_base_url": files_base_url,
        "health_url": f"{base}/health" if base else "",
        "openapi_url": f"{base}/openapi.json" if base else "",
        "mcp_auth": {
            "require_auth": mcp_require_auth,
            "token": mcp_token if include_internal_paths else ("******" if mcp_token else ""),
        },
        "auth": {
            "auth_mode": auth_mode,
            "bound": auth_bound,
            "agent_token_enabled": agent_token_enabled,
            "mcp_require_auth": mcp_require_auth,
            "files_require_auth": auth_mode == "otp" and auth_bound,
            "mcp_note": note,
        },
        "mcp_client_config": {
            "mcpServers": {
                "linggan-shengtan": streamable_entry,
            }
        },
        "api_endpoints": {
            "health": f"{base}/health",
            "relay": f"{base}/api/relay",
            "items": f"{base}/api/items",
            "ai_search": f"{base}/api/ai-search",
            "taxonomy": f"{base}/api/taxonomy",
            "mcp": mcp_url,
        },
    }
