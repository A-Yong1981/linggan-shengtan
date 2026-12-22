"""配置：数据目录、分类表。密钥绝不写在这里，只读环境变量。"""
import json
import os
import sys
from pathlib import Path

VERSION = "3.8.7"

IS_FROZEN = bool(getattr(sys, "frozen", False))
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
if IS_FROZEN:
    _exe_dir = Path(sys.executable).resolve().parent
    if _exe_dir.name.lower() == "dist" and (_exe_dir.parent / "app").is_dir():
        PROJECT_ROOT = _exe_dir.parent
    else:
        PROJECT_ROOT = _exe_dir
else:
    PROJECT_ROOT = Path(__file__).resolve().parent.parent

def get_data_dir() -> Path:
    """数据目录：环境变量 LINGGAN_DATA_DIR（若未设或由工作台设置覆盖）→ 工作台设置 → 默认 ./data。"""
    try:
        from .settings import load_settings
        st = (load_settings().get("storage") or {})
        mode = str(st.get("mode") or "local").lower()
        custom = ""
        if mode == "smb":
            custom = str(st.get("data_dir") or st.get("smb_share") or "").strip()
        elif mode == "nfs":
            custom = str(st.get("nfs_mount_path") or st.get("data_dir") or "").strip()
        else:
            custom = str(st.get("data_dir") or "").strip()
        if custom:
            return Path(custom).expanduser()
    except Exception:
        pass
    raw = os.environ.get("LINGGAN_DATA_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    return PROJECT_ROOT / "data"


def get_library_dir() -> Path:
    return get_data_dir() / "library"


def get_db_path() -> Path:
    return get_data_dir() / "linggan.db"


DATA_DIR = get_data_dir()
LIBRARY_DIR = get_library_dir()
DB_PATH = get_db_path()


def load_taxonomy() -> dict:
    p = Path(__file__).resolve().parent / "taxonomy.json"
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def ensure_dirs() -> None:
    d = get_data_dir()
    lib = get_library_dir()
    for sub in ("images", "videos"):
        (lib / sub).mkdir(parents=True, exist_ok=True)
    d.mkdir(parents=True, exist_ok=True)
