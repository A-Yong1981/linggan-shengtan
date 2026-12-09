"""推广意向单：客户勾选参考案例 → 逐条写需求与自己的素材文件名 → 对客确认单 + 对内执行包。"""
from __future__ import annotations

import json
import re
import secrets
import time

from . import db
from .ai import generate_commercial_proposal
from .config import get_data_dir

_PID_RE = re.compile(r"^prop_[A-Za-z0-9_-]{4,40}$")
CLIENT_KEYS = ("shop_name", "industry", "platform", "selling_points", "contact")


def _dir():
    d = get_data_dir() / "proposals"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _clean_requests(body: dict) -> tuple[list[str], list[dict]]:
    reqs = []
    for r in (body.get("items") or [])[:30]:
        if not isinstance(r, dict) or not r.get("item_id"):
            continue
        files = r.get("files") or []
        if isinstance(files, str):
            files = [x.strip() for x in re.split(r"[,，、;；\s]+", files) if x.strip()]
        reqs.append({"item_id": str(r["item_id"])[:64], "requirement": str(r.get("requirement") or "")[:2000],
                     "files": [str(f)[:120] for f in files][:20],
                     "model": str(r.get("model") or "")[:40], "tool": str(r.get("tool") or "")[:40]})
    ids = [r["item_id"] for r in reqs] or [str(i)[:64] for i in (body.get("item_ids") or [])[:30]]
    return ids, reqs


def create(body: dict) -> dict:
    body = dict(body or {})
    ids, reqs = _clean_requests(body)
    selected = [x for x in db.get_items(ids) if (x.get("analysis_status") or "") not in db.PENDING_STATUSES]
    client = {k: str(body.get(k) or "")[:500] for k in CLIENT_KEYS}
    result = generate_commercial_proposal(client, selected, reqs)
    pid = f"prop_{time.strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(2)}"
    record = {"id": pid, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"), "client": client,
              "item_ids": [x["id"] for x in selected], "item_requests": reqs,
              "item_titles": [x.get("title", "") for x in selected], "result": result, "status": "new"}
    (_dir() / f"{pid}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return record


def client_view(record: dict) -> dict:
    """给客户看的版本：只有确认单与他自己填的需求/文件名，不含提示词与工作流。"""
    res = record.get("result") or {}
    return {"id": record.get("id"), "created_at": record.get("created_at"),
            "client_brief": res.get("client_brief", ""),
            "items": [{"no": r.get("no"), "title": r.get("title"), "requirement": r.get("requirement"),
                       "files": r.get("files"), "source_url": r.get("source_url")} for r in res.get("items") or []]}


def get(pid: str) -> dict | None:
    if not _PID_RE.match(pid or ""):
        return None
    p = _dir() / f"{pid}.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def list_all(limit: int = 50) -> list[dict]:
    rows = []
    for p in sorted(_dir().glob("prop_*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
        try:
            rows.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            pass
    return rows


def regenerate(pid: str, model: str = "", tool: str = "", per_item: dict | None = None) -> dict | None:
    """创作者换目标模型 / 剪辑软件重新生成对内执行包（客户需求与文件名不变）。"""
    rec = get(pid)
    if not rec:
        return None
    reqs = rec.get("item_requests") or [{"item_id": i} for i in rec.get("item_ids") or []]
    for r in reqs:
        o = (per_item or {}).get(r["item_id"]) or {}
        if o.get("model") or model:
            r["model"] = o.get("model") or model
        if o.get("tool") or tool:
            r["tool"] = o.get("tool") or tool
    selected = db.get_items(rec.get("item_ids") or [])
    rec["item_requests"] = reqs
    rec["result"] = generate_commercial_proposal(rec.get("client") or {}, selected, reqs)
    rec["regenerated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    (_dir() / f"{pid}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return rec


def set_status(pid: str, status: str) -> dict | None:
    rec = get(pid)
    if not rec:
        return None
    rec["status"] = status if status in ("new", "confirmed", "in_progress", "delivered", "closed") else rec.get("status")
    (_dir() / f"{pid}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return rec
