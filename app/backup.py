"""系统配置备份与还原（仅导出/恢复配置，还原后自动按数据目录重建索引）。"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from . import db
from .config import ensure_dirs, get_data_dir, load_taxonomy
from .settings import DEFAULT_SETTINGS, get_settings_path, load_settings, save_settings

BACKUP_FORMAT = "linggan-config-backup-v1"


def export_config_backup() -> dict[str, Any]:
    return {
        "format": BACKUP_FORMAT,
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "settings": load_settings(),
        "taxonomy": load_taxonomy(),
    }


def restore_config_backup(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {"ok": False, "error": "备份文件格式不正确，应为 JSON 对象"}
    fmt = payload.get("format")
    settings = payload.get("settings")
    if fmt != BACKUP_FORMAT or not isinstance(settings, dict):
        return {"ok": False, "error": "不是有效的灵感圣坛配置备份文件"}

    # 只允许合并已知配置段
    clean_settings: dict[str, Any] = {}
    for k in DEFAULT_SETTINGS.keys():
        if k in settings:
            clean_settings[k] = settings[k]

    saved = save_settings(clean_settings)

    tax = payload.get("taxonomy")
    taxonomy_restored = False
    if isinstance(tax, dict) and all(k in tax for k in ("L1", "L2", "L3")):
        tax_path = Path(__file__).resolve().parent / "taxonomy.json"
        if not getattr(sys, "frozen", False) and tax_path.parent.exists():
            try:
                tax_path.write_text(json.dumps(tax, ensure_ascii=False, indent=2), encoding="utf-8")
                taxonomy_restored = True
            except Exception:
                pass

    ensure_dirs()
    db.init_db()
    rebuilt = db.rebuild_index()
    return {
        "ok": True,
        "settings_path": str(get_settings_path()),
        "active_data_dir": str(get_data_dir()),
        "taxonomy_restored": taxonomy_restored,
        "rebuilt": rebuilt.get("rebuilt", 0),
        "has_public_url": bool(saved.get("public_url") or (saved.get("relay") or {}).get("active_mode")),
    }
