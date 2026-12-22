"""MCP 智能体连接状态追踪与操作日志记录。"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import get_data_dir

_LOCK = threading.Lock()
_MAX_ENTRIES = 3000
_AGENTS: dict[str, dict[str, Any]] = {}


def _audit_path() -> Path:
    d = get_data_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "mcp_audit.jsonl"


def _summarize_args(args: Any) -> str:
    if not isinstance(args, dict) or not args:
        return ""
    parts: list[str] = []
    for k in ("id", "url", "q", "query", "note", "l1", "l2", "l3", "keep_temp_video", "refresh"):
        if k in args and args[k] not in ("", None):
            v = str(args[k])
            if len(v) > 60:
                v = v[:57] + "..."
            parts.append(f"{k}={v}")
    if not parts:
        keys = [str(k) for k in list(args.keys())[:5]]
        return ", ".join(keys)
    return "; ".join(parts)[:160]


def remember_agent_name(ip: str, client_info: dict | None) -> str:
    if not isinstance(client_info, dict):
        return ""
    name = str(client_info.get("name") or "").strip()
    ver = str(client_info.get("version") or "").strip()
    label = f"{name}/{ver}" if (name and ver) else name
    if label and ip:
        with _LOCK:
            cur = _AGENTS.get(ip) or {}
            cur["agent_name"] = label
            _AGENTS[ip] = cur
    return label


def resolve_agent_label(ip: str, explicit_name: str = "", user_agent: str = "") -> str:
    if explicit_name:
        return explicit_name[:80]
    with _LOCK:
        known = (_AGENTS.get(ip) or {}).get("agent_name")
    if known:
        return known
    if user_agent:
        return user_agent.split(" ")[0][:60]
    return "unknown-agent"


def record_mcp_event(
    *,
    agent: str,
    ip: str,
    transport: str,
    method: str,
    tool: str = "",
    args: Any = None,
    status: str = "ok",
    duration_ms: int = 0,
    detail: str = "",
) -> None:
    now_ts = time.time()
    entry = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "epoch": round(now_ts, 3),
        "agent": (agent or "unknown-agent")[:80],
        "ip": (ip or "")[:64],
        "transport": transport,
        "method": method,
        "tool": tool,
        "args_summary": _summarize_args(args),
        "status": status,
        "duration_ms": int(duration_ms),
        "detail": (detail or "")[:160],
    }
    key = f"{entry['agent']}@{entry['ip']}"
    with _LOCK:
        rec = _AGENTS.get(key) or {
            "agent": entry["agent"],
            "ip": entry["ip"],
            "transport": transport,
            "call_count": 0,
            "ok_count": 0,
            "error_count": 0,
        }
        rec["agent"] = entry["agent"]
        rec["last_seen"] = entry["ts"]
        rec["last_epoch"] = now_ts
        rec["last_method"] = method
        rec["last_tool"] = tool
        rec["last_status"] = status
        rec["call_count"] = int(rec.get("call_count", 0)) + 1
        if status == "ok":
            rec["ok_count"] = int(rec.get("ok_count", 0)) + 1
        else:
            rec["error_count"] = int(rec.get("error_count", 0)) + 1
        _AGENTS[key] = rec

        p = _audit_path()
        lines: list[str] = []
        if p.is_file():
            try:
                lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
            except Exception:
                lines = []
        lines.append(json.dumps(entry, ensure_ascii=False))
        if len(lines) > _MAX_ENTRIES:
            lines = lines[-_MAX_ENTRIES:]
        tmp = p.with_name(f"{p.name}.tmp.{threading.get_ident()}")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tmp.replace(p)


def _load_logs() -> list[dict]:
    p = _audit_path()
    if not p.is_file():
        return []
    rows: list[dict] = []
    try:
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
    except Exception:
        pass
    return rows


def get_mcp_status(limit: int = 50, offset: int = 0, status: str = "", q: str = "", agent: str = "") -> dict[str, Any]:
    now = time.time()
    with _LOCK:
        logs = _load_logs()
        agents_map: dict[str, dict[str, Any]] = {}
        # 从磁盘日志恢复历史智能体聚合，再用内存实时态合并
        for e in logs:
            k = f"{e.get('agent', 'unknown')}@{e.get('ip', '')}"
            rec = agents_map.get(k) or {
                "agent": e.get("agent", "unknown"),
                "ip": e.get("ip", ""),
                "transport": e.get("transport", "streamable-http"),
                "call_count": 0,
                "ok_count": 0,
                "error_count": 0,
                "last_epoch": 0.0,
            }
            rec["last_seen"] = e.get("ts", "")
            rec["last_epoch"] = float(e.get("epoch") or 0)
            rec["last_method"] = e.get("method", "")
            rec["last_tool"] = e.get("tool", "")
            rec["last_status"] = e.get("status", "")
            rec["call_count"] += 1
            if e.get("status") == "ok":
                rec["ok_count"] += 1
            else:
                rec["error_count"] += 1
            agents_map[k] = rec
        for k, v in _AGENTS.items():
            if "@" in k:
                prev = agents_map.get(k)
                if prev:
                    merged = dict(prev)
                    if float(v.get("last_epoch") or 0) >= float(prev.get("last_epoch") or 0):
                        merged.update({fk: v[fk] for fk in ("last_seen", "last_epoch", "last_method", "last_tool", "last_status", "transport") if fk in v})
                    merged["call_count"] = max(int(prev.get("call_count", 0)), int(v.get("call_count", 0)))
                    merged["ok_count"] = max(int(prev.get("ok_count", 0)), int(v.get("ok_count", 0)))
                    merged["error_count"] = max(int(prev.get("error_count", 0)), int(v.get("error_count", 0)))
                    agents_map[k] = merged
                else:
                    agents_map[k] = dict(v)

    agents = sorted(agents_map.values(), key=lambda x: float(x.get("last_epoch") or 0), reverse=True)
    active_count = 0
    for a in agents:
        online = (now - float(a.get("last_epoch") or 0)) <= 300
        a["online"] = online
        if online:
            active_count += 1

    rows = list(reversed(logs))
    st = (status or "").strip().lower()
    if st == "error":
        rows = [e for e in rows if e.get("status") not in ("ok", "unauthorized")]
    elif st:
        rows = [e for e in rows if e.get("status") == st]
    if agent:
        rows = [e for e in rows if e.get("agent") == agent]
    if q:
        ql = q.lower()
        rows = [e for e in rows if ql in json.dumps(e, ensure_ascii=False).lower()]
    limit = max(1, min(int(limit or 50), 500))
    offset = max(0, int(offset or 0))
    page = rows[offset:offset + limit]
    return {
        "ok": True,
        "active_agents": active_count,
        "total_agents": len(agents),
        "total_calls": len(logs),
        "error_calls": sum(1 for e in logs if e.get("status") not in ("ok",)),
        "agents": agents,
        "recent_logs": page,
        "filtered_total": len(rows),
        "offset": offset,
        "has_more": offset + limit < len(rows),
    }


def clear_mcp_logs() -> dict[str, Any]:
    with _LOCK:
        _AGENTS.clear()
        p = _audit_path()
        if p.is_file():
            p.unlink(missing_ok=True)
    return {"ok": True}
