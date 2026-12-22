"""存储与远程同步：支持本地目录、SMB 网络共享、NFS 挂载目录及 WebDAV 远程同步。"""
from __future__ import annotations

import platform
from pathlib import Path
from typing import Any
from urllib.parse import quote
from xml.etree import ElementTree as ET

import requests

from .config import get_data_dir, get_library_dir
from .settings import load_settings, redact_settings, save_settings


def _normalize_webdav_url(url: str) -> str:
    return (url or "").strip().rstrip("/")


def _webdav_auth(st: dict) -> tuple[str, str] | None:
    user = (st.get("webdav_username") or "").strip()
    pwd = st.get("webdav_password") or ""
    return (user, pwd) if (user or pwd) else None


def test_smb_connection(share_path: str, username: str = "", password: str = "") -> dict[str, Any]:
    p_str = (share_path or "").strip()
    if not p_str:
        return {"ok": False, "error": "请填写 SMB 共享路径（如 \\\\192.168.1.10\\share\\linggan 或已挂载盘符）"}
    if platform.system().lower() == "windows" and p_str.startswith("\\\\") and username:
        # 提取 \\host\share 用于 net use 建立会话
        parts = [x for x in p_str.lstrip("\\").split("\\") if x]
        if len(parts) >= 2:
            import subprocess
            unc_root = f"\\\\{parts[0]}\\{parts[1]}"
            cmd = ["net", "use", unc_root]
            if password:
                cmd.append(password)
            cmd.append(f"/user:{username}")
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
                if res.returncode != 0:
                    err = (res.stderr or res.stdout or "").strip()
                    if "1219" not in err:  # 1219 表示已存在同主机连接，可继续测路径
                        return {"ok": False, "error": f"SMB 连接失败：{err or res.returncode}"}
            except Exception as e:
                return {"ok": False, "error": f"SMB 连接异常：{e}"}
    try:
        target = Path(p_str).expanduser()
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ".linggan_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return {"ok": True, "path": str(target), "message": "SMB 路径读写测试成功"}
    except Exception as e:
        return {"ok": False, "error": f"SMB 路径不可读写：{e}"}


def test_nfs_or_local(path_str: str, label: str = "目录") -> dict[str, Any]:
    p_str = (path_str or "").strip()
    if not p_str:
        return {"ok": False, "error": f"请填写{label}路径"}
    try:
        target = Path(p_str).expanduser()
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ".linggan_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return {"ok": True, "path": str(target), "message": f"{label}读写测试成功"}
    except Exception as e:
        return {"ok": False, "error": f"{label}不可读写：{e}"}


def test_webdav_connection(url: str, username: str = "", password: str = "") -> dict[str, Any]:
    base = _normalize_webdav_url(url)
    if not base:
        return {"ok": False, "error": "请填写 WebDAV 地址（如 https://nas.example.com:5006/linggan）"}
    auth = (username.strip(), password) if (username.strip() or password) else None
    try:
        r = requests.request("OPTIONS", base + "/", auth=auth, timeout=15)
        if r.status_code in (200, 204, 207):
            return {"ok": True, "message": "WebDAV 连接成功"}
        r2 = requests.request("PROPFIND", base + "/", auth=auth, headers={"Depth": "0"}, timeout=15)
        if r2.status_code in (200, 207):
            return {"ok": True, "message": "WebDAV PROPFIND 测试成功"}
        return {"ok": False, "error": f"WebDAV 返回状态码 {r2.status_code}"}
    except Exception as e:
        return {"ok": False, "error": f"WebDAV 连接失败：{e}"}


def _webdav_ensure_dir(base: str, rel_dir: str, auth: tuple[str, str] | None) -> None:
    cur = base
    for seg in [s for s in rel_dir.replace("\\", "/").split("/") if s]:
        cur = f"{cur}/{quote(seg, safe='')}"
        requests.request("MKCOL", cur, auth=auth, timeout=15)


def _webdav_upload_file(base: str, rel_path: str, local_file: Path, auth: tuple[str, str] | None) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("/")
    parent = "/".join(norm.split("/")[:-1])
    if parent:
        _webdav_ensure_dir(base, parent, auth)
    url = f"{base}/{quote(norm, safe='/')}"
    with open(local_file, "rb") as f:
        r = requests.put(url, data=f, auth=auth, timeout=60)
    return r.status_code in (200, 201, 204)


def sync_item_to_webdav(item_dir: Path) -> dict[str, Any]:
    st = (load_settings().get("storage") or {})
    if st.get("mode") != "webdav" or not st.get("webdav_auto_sync"):
        return {"ok": True, "skipped": True}
    return push_dir_to_webdav(item_dir, st)


def push_dir_to_webdav(target_dir: Path | None = None, st: dict | None = None) -> dict[str, Any]:
    st = st or (load_settings().get("storage") or {})
    base = _normalize_webdav_url(st.get("webdav_url") or "")
    if not base:
        return {"ok": False, "error": "未配置 WebDAV 地址"}
    auth = _webdav_auth(st)
    data_root = get_data_dir()
    scan_root = target_dir or get_library_dir()
    if not scan_root.exists():
        return {"ok": True, "uploaded": 0}
    _webdav_ensure_dir(base, "", auth)
    uploaded = 0
    failed = 0
    for f in scan_root.rglob("*"):
        if not f.is_file():
            continue
        try:
            rel = f.relative_to(data_root).as_posix()
        except ValueError:
            rel = f.name
        try:
            if _webdav_upload_file(base, rel, f, auth):
                uploaded += 1
            else:
                failed += 1
        except Exception:
            failed += 1
    return {"ok": failed == 0, "uploaded": uploaded, "failed": failed}


def _webdav_list_files(base: str, rel_prefix: str, auth: tuple[str, str] | None) -> list[str]:
    url = f"{base}/{quote(rel_prefix.strip('/'), safe='/')}" if rel_prefix.strip("/") else base + "/"
    r = requests.request("PROPFIND", url, auth=auth, headers={"Depth": "infinity"}, timeout=30)
    if r.status_code not in (200, 207):
        return []
    files: list[str] = []
    try:
        root = ET.fromstring(r.text)
    except Exception:
        return []
    from urllib.parse import unquote, urlparse
    base_path = urlparse(base).path.rstrip("/")
    for resp in root.findall(".//{*}response"):
        href_el = resp.find("{*}href")
        if href_el is None or not href_el.text:
            continue
        href_path = unquote(urlparse(href_el.text).path)
        if href_path.endswith("/"):
            continue
        if base_path and href_path.startswith(base_path):
            rel = href_path[len(base_path):].lstrip("/")
        else:
            rel = href_path.lstrip("/")
        if rel and not rel.endswith(".linggan_write_test"):
            files.append(rel)
    return files


def pull_from_webdav(st: dict | None = None) -> dict[str, Any]:
    st = st or (load_settings().get("storage") or {})
    base = _normalize_webdav_url(st.get("webdav_url") or "")
    if not base:
        return {"ok": False, "error": "未配置 WebDAV 地址"}
    auth = _webdav_auth(st)
    data_root = get_data_dir().resolve()
    files = _webdav_list_files(base, "library", auth)
    downloaded = 0
    skipped_unsafe = 0
    for rel in files:
        norm_rel = rel.replace("\\", "/").lstrip("/")
        dest = (data_root / norm_rel).resolve()
        try:
            dest.relative_to(data_root)
        except ValueError:
            skipped_unsafe += 1
            continue
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        r = requests.get(f"{base}/{quote(norm_rel, safe='/')}", auth=auth, timeout=60)
        if r.status_code == 200:
            dest.write_bytes(r.content)
            downloaded += 1
    from . import db
    rebuilt = db.rebuild_index()
    return {"ok": True, "downloaded": downloaded, "skipped_unsafe": skipped_unsafe, **rebuilt}


def get_storage_status() -> dict[str, Any]:
    s = redact_settings(load_settings())
    st = s.get("storage") or {}
    return {
        "ok": True,
        "storage": st,
        "active_data_dir": str(get_data_dir()),
        "active_library_dir": str(get_library_dir()),
    }


def update_storage_settings(payload: dict[str, Any]) -> dict[str, Any]:
    cur = load_settings().get("storage") or {}
    mode = str(payload.get("mode") or cur.get("mode") or "local").strip().lower()
    if mode not in ("local", "smb", "nfs", "webdav"):
        return {"ok": False, "error": "存储模式仅支持 local / smb / nfs / webdav"}

    new_st: dict[str, Any] = {"mode": mode}
    for k in ("data_dir", "smb_share", "smb_username", "nfs_mount_path", "webdav_url", "webdav_username"):
        if k in payload:
            new_st[k] = str(payload.get(k) or "").strip()
    if "webdav_auto_sync" in payload:
        new_st["webdav_auto_sync"] = bool(payload.get("webdav_auto_sync"))
    # 密码保留原值（前端传 ****** 或留空时不覆盖，除非显式传 clear_xxx）
    for pk in ("smb_password", "webdav_password"):
        val = payload.get(pk)
        if payload.get(f"clear_{pk}"):
            new_st[pk] = ""
        elif val is not None and str(val) != "" and str(val) != "******":
            new_st[pk] = str(val)

    merged_preview = {**cur, **new_st}
    # 校验并初始化目标目录
    if mode == "smb":
        target = merged_preview.get("data_dir") or merged_preview.get("smb_share") or ""
        chk = test_smb_connection(target, merged_preview.get("smb_username", ""), merged_preview.get("smb_password", ""))
        if not chk.get("ok"):
            return chk
        if not merged_preview.get("data_dir") and merged_preview.get("smb_share"):
            new_st["data_dir"] = merged_preview["smb_share"]
    elif mode == "nfs":
        target = merged_preview.get("nfs_mount_path") or merged_preview.get("data_dir") or ""
        chk = test_nfs_or_local(target, "NFS 挂载目录")
        if not chk.get("ok"):
            return chk
        new_st["data_dir"] = target
    elif mode == "local" and new_st.get("data_dir"):
        chk = test_nfs_or_local(new_st["data_dir"], "本地数据目录")
        if not chk.get("ok"):
            return chk
    elif mode == "webdav":
        if new_st.get("data_dir"):
            chk = test_nfs_or_local(new_st["data_dir"], "本地缓存目录")
            if not chk.get("ok"):
                return chk

    save_settings({"storage": new_st})
    from . import db
    from .config import ensure_dirs
    ensure_dirs()
    db.init_db()
    return get_storage_status()
