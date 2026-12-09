"""配置：数据目录、分类表。密钥绝不写在这里，只读环境变量。"""
import json
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

def get_data_dir() -> Path:
    """数据目录：环境变量 LINGGAN_DATA_DIR，默认项目下的 ./data。"""
    raw = os.environ.get("LINGGAN_DATA_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    return PROJECT_ROOT / "data"

DATA_DIR = get_data_dir()
LIBRARY_DIR = DATA_DIR / "library"
DB_PATH = DATA_DIR / "linggan.db"

def load_taxonomy() -> dict:
    p = Path(__file__).resolve().parent / "taxonomy.json"
    with open(p, encoding="utf-8") as f:
        return json.load(f)

def ensure_dirs() -> None:
    for sub in ("images", "videos"):
        (LIBRARY_DIR / sub).mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
