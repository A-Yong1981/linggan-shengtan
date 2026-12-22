"""推广意向单与创作者客户订单管理（v3.7）。

升级能力：
  * 客户勾选案例或热门风向提交意向单 → 对客确认单 + 对内执行包；
  * 若客户勾选了「🔥 每日热门风向」里的外部链接，自动丢进待处理队列供 MCP 智能体拆解；
  * 创作者订单管理：未完结订单统计（红点）、状态流转（待处理/制作中/已交付/已完结）、记录完结时间、按状态与关键词检索历史订单。
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from typing import Any

from . import db
from .ai import generate_commercial_proposal
from .config import get_data_dir

_PID_RE = re.compile(r"^prop_[A-Za-z0-9_-]{4,40}$")
CLIENT_KEYS = ("shop_name", "industry", "platform", "selling_points", "contact")
ACTIVE_STATUSES = ("new", "confirmed", "in_progress")
VALID_STATUSES = ("new", "confirmed", "in_progress", "delivered", "closed")


def _dir():
    d = get_data_dir() / "proposals"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _clean_requests(body: dict) -> tuple[list[str], list[dict], list[dict]]:
    reqs = []
    trend_refs = []
    for r in (body.get("items") or [])[:30]:
        if not isinstance(r, dict) or not r.get("item_id"):
            continue
        files = r.get("files") or []
        if isinstance(files, str):
            files = [x.strip() for x in re.split(r"[,，、;；\s]+", files) if x.strip()]
        iid = str(r["item_id"])[:64]
        req_obj = {
            "item_id": iid,
            "requirement": str(r.get("requirement") or "")[:2000],
            "files": [str(f)[:120] for f in files][:20],
            "model": str(r.get("model") or "")[:40],
            "tool": str(r.get("tool") or "")[:40],
            "source_url": str(r.get("source_url") or "")[:500],
            "title": str(r.get("title") or "")[:120],
        }
        reqs.append(req_obj)
        if iid.startswith("trend_") and req_obj["source_url"].startswith(("http://", "https://")):
            trend_refs.append(req_obj)
    ids = [r["item_id"] for r in reqs if not r["item_id"].startswith("trend_")] or [
        str(i)[:64] for i in (body.get("item_ids") or [])[:30] if not str(i).startswith("trend_")
    ]
    return ids, reqs, trend_refs


def create(body: dict) -> dict:
    body = dict(body or {})
    ids, reqs, trend_refs = _clean_requests(body)
    selected = [x for x in db.get_items(ids) if (x.get("analysis_status") or "") not in db.PENDING_STATUSES]

    # 如果客户勾选了「每日热门风向」里的参考视频，自动丢进待处理队列交给 MCP 智能体拆解
    queued_trends = []
    if trend_refs:
        try:
            from .ingest import create_drop_task
            for tr in trend_refs[:5]:
                note = f"客户意向单点选热门：{body.get('shop_name') or '未命名客户'} · {tr.get('requirement') or ''}".strip()
                it = create_drop_task(url=tr["source_url"], meta={"title": tr.get("title") or "", "note": note})
                queued_trends.append({"id": it.get("id"), "title": tr.get("title"), "source_url": tr["source_url"]})
        except Exception:
            pass

    client = {k: str(body.get(k) or "")[:500] for k in CLIENT_KEYS}
    result = generate_commercial_proposal(client, selected, reqs)
    if trend_refs and isinstance(result, dict):
        extra_lines = [f"• 热门参考：{t.get('title') or '热门视频'}（原片：{t.get('source_url')}）" for t in trend_refs]
        result["client_brief"] = (result.get("client_brief") or "") + "\n\n【勾选的热门风向参考】\n" + "\n".join(extra_lines)

    pid = f"prop_{time.strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(2)}"
    record = {
        "id": pid,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "closed_at": "",
        "creator_note": "",
        "client": client,
        "item_ids": [x["id"] for x in selected],
        "item_requests": reqs,
        "item_titles": [x.get("title", "") for x in selected] + [t.get("title", "") for t in trend_refs],
        "queued_trends": queued_trends,
        "result": result,
        "status": "new",
    }
    _write_record(pid, record)
    return record


def _write_record(pid: str, record: dict) -> None:
    p = _dir() / f"{pid}.json"
    tmp = p.with_name(f"{p.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def client_view(record: dict) -> dict:
    res = record.get("result") or {}
    return {
        "id": record.get("id"),
        "created_at": record.get("created_at"),
        "client_brief": res.get("client_brief", ""),
        "items": [
            {
                "no": r.get("no"),
                "title": r.get("title"),
                "requirement": r.get("requirement"),
                "files": r.get("files"),
                "source_url": r.get("source_url"),
            }
            for r in res.get("items") or []
        ],
    }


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


def list_all(limit: int = 50, status: str = "", q: str = "") -> list[dict]:
    """支持按状态（new/in_progress/delivered/closed/active）与关键词检索历史订单。"""
    st_filter = (status or "").strip().lower()
    kw = (q or "").strip().lower()
    rows = []
    for p in sorted(_dir().glob("prop_*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        rec_st = str(rec.get("status") or "new").lower()
        if st_filter == "active":
            if rec_st not in ACTIVE_STATUSES:
                continue
        elif st_filter and rec_st != st_filter:
            continue
        if kw:
            c = rec.get("client") or {}
            hay = " ".join([
                str(rec.get("id") or ""),
                str(c.get("shop_name") or ""),
                str(c.get("industry") or ""),
                str(c.get("platform") or ""),
                str(c.get("contact") or ""),
                str(c.get("selling_points") or ""),
                str(rec.get("creator_note") or ""),
                " ".join(str(t) for t in (rec.get("item_titles") or [])),
            ]).lower()
            if kw not in hay:
                continue
        rows.append(rec)
        if len(rows) >= limit:
            break
    return rows


def pending_count() -> int:
    """统计未完结订单数量（用于创作者工作台顶部红点提醒）。"""
    n = 0
    for p in _dir().glob("prop_*.json"):
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
            if str(rec.get("status") or "new").lower() in ACTIVE_STATUSES:
                n += 1
        except Exception:
            continue
    return n


def regenerate(pid: str, model: str = "", tool: str = "", per_item: dict | None = None) -> dict | None:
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
    selected = [x for x in db.get_items(rec.get("item_ids") or [])
                if (x.get("analysis_status") or "") not in db.PENDING_STATUSES]
    rec["item_requests"] = reqs
    result = generate_commercial_proposal(rec.get("client") or {}, selected, reqs)
    queued_trends = rec.get("queued_trends") or []
    if queued_trends and isinstance(result, dict):
        extra_lines = [f"• 热门参考：{t.get('title') or '热门视频'}（原片：{t.get('source_url')}）" for t in queued_trends]
        result["client_brief"] = (result.get("client_brief") or "") + "\n\n【勾选的热门风向参考】\n" + "\n".join(extra_lines)
    rec["result"] = result
    rec["regenerated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    rec["updated_at"] = rec["regenerated_at"]
    _write_record(pid, rec)
    return rec


def set_status(pid: str, status: str, creator_note: str | None = None) -> dict | None:
    rec = get(pid)
    if not rec:
        return None
    st = (status or "").strip().lower()
    if st in VALID_STATUSES:
        rec["status"] = st
        if st == "closed":
            rec["closed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        elif st in ACTIVE_STATUSES:
            rec["closed_at"] = ""
    if creator_note is not None:
        rec["creator_note"] = str(creator_note)[:1000]
    rec["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _write_record(pid, rec)
    return rec


def delete(pid: str) -> bool:
    if not _PID_RE.match(pid or ""):
        return False
    p = _dir() / f"{pid}.json"
    if not p.is_file():
        return False
    p.unlink()
    return True
