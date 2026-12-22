"""TikHub 用量记账、免费轮转省钱统计与可调月度预算熔断（v3.7）。

功能：
  * 记录每次解析/热榜/搜索调用的引擎（tikhub / cobalt / douyin-share / ytdlp / direct）、动作与预估费用；
  * 支持自定义月度费用上限（默认 ¥20，设为 0 表示关闭金额熔断仅统计）；
  * 达到上限 80% 预警，达到 100% 自动熔断暂停 TikHub 调用（免费引擎与热榜缓存不受影响）。
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import get_data_dir
from .settings import load_settings, save_settings

_LOCK = threading.Lock()
_MAX_RECORDS = 10000

# 单次调用基准费用（美元）
ACTION_COST_USD = {
    "parse": 0.001,     # 单条视频解析
    "trends": 0.001,    # 热门榜单拉取
    "search": 0.01,     # 关键词搜索
}


def meter_cfg() -> dict[str, Any]:
    st = dict(load_settings().get("monitor") or {})
    try:
        budget = float(st.get("tikhub_budget_rmb", 20.0))
    except Exception:
        budget = 20.0
    try:
        fx = float(st.get("usd_cny_rate", 7.0))
    except Exception:
        fx = 7.0
    try:
        warn_pct = int(st.get("tikhub_warn_pct", 80))
    except Exception:
        warn_pct = 80
    return {
        "tikhub_budget_rmb": max(0.0, round(budget, 2)),  # 0 = 不限制，仅统计
        "usd_cny_rate": max(5.0, min(fx, 10.0)),
        "tikhub_warn_pct": max(50, min(warn_pct, 99)),
    }


def update_meter_cfg(patch: dict[str, Any]) -> dict[str, Any]:
    cur = dict(load_settings().get("monitor") or {})
    if "tikhub_budget_rmb" in patch:
        try:
            cur["tikhub_budget_rmb"] = max(0.0, round(float(patch["tikhub_budget_rmb"]), 2))
        except Exception:
            pass
    if "usd_cny_rate" in patch:
        try:
            cur["usd_cny_rate"] = max(5.0, min(float(patch["usd_cny_rate"]), 10.0))
        except Exception:
            pass
    if "tikhub_warn_pct" in patch:
        try:
            cur["tikhub_warn_pct"] = max(50, min(int(patch["tikhub_warn_pct"]), 99))
        except Exception:
            pass
    save_settings({"monitor": cur})
    return meter_cfg()


def _log_path() -> Path:
    d = get_data_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "tikhub_usage.jsonl"


def record_usage(
    engine: str,
    action: str = "parse",
    platform: str = "",
    ok: bool = True,
    cost_usd: float | None = None,
    detail: str = "",
) -> None:
    """记录一次解析或热榜调用（TikHub 与免费引擎均记录，用于计算免费轮转省钱比例）。"""
    eng = (engine or "unknown").strip().lower()
    act = (action or "parse").strip().lower()
    if cost_usd is None:
        cost_usd = ACTION_COST_USD.get(act, 0.001) if (eng == "tikhub" and ok) else 0.0
    now = datetime.now()
    entry = {
        "ts": now.strftime("%Y-%m-%d %H:%M:%S"),
        "ym": now.strftime("%Y-%m"),
        "day": now.strftime("%Y-%m-%d"),
        "epoch": round(time.time(), 2),
        "engine": eng,
        "action": act,
        "platform": (platform or "")[:40],
        "ok": bool(ok),
        "cost_usd": round(float(cost_usd), 5),
        "detail": (detail or "")[:120],
    }
    with _LOCK:
        try:
            p = _log_path()
            lines = p.read_text(encoding="utf-8", errors="ignore").splitlines() if p.is_file() else []
            lines.append(json.dumps(entry, ensure_ascii=False))
            if len(lines) > _MAX_RECORDS:
                lines = lines[-_MAX_RECORDS:]
            tmp = p.with_name(f"{p.name}.tmp.{threading.get_ident()}")
            tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
            tmp.replace(p)
        except Exception:
            pass


def _load_records() -> list[dict]:
    with _LOCK:
        p = _log_path()
        if not p.is_file():
            return []
        raw_lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
    rows = []
    for ln in raw_lines:
        ln = ln.strip()
        if ln:
            try:
                rows.append(json.loads(ln))
            except Exception:
                pass
    return rows


def get_stats() -> dict[str, Any]:
    """汇总今日与本月的 TikHub 消耗、免费引擎命中率与预算熔断状态。"""
    cfg = meter_cfg()
    now = datetime.now()
    ym = now.strftime("%Y-%m")
    today = now.strftime("%Y-%m-%d")
    rows = _load_records()

    month_tikhub_calls = 0
    today_tikhub_calls = 0
    month_tikhub_usd = 0.0
    today_tikhub_usd = 0.0
    month_free_hits = 0
    by_action: dict[str, int] = {"parse": 0, "trends": 0, "search": 0}
    by_engine: dict[str, int] = {}

    for r in rows:
        if r.get("ym") != ym:
            continue
        eng = str(r.get("engine") or "unknown")
        by_engine[eng] = by_engine.get(eng, 0) + 1
        if eng == "tikhub":
            month_tikhub_calls += 1
            cost = float(r.get("cost_usd") or 0.0)
            month_tikhub_usd += cost
            act = str(r.get("action") or "parse")
            by_action[act] = by_action.get(act, 0) + 1
            if r.get("day") == today:
                today_tikhub_calls += 1
                today_tikhub_usd += cost
        elif r.get("ok"):
            month_free_hits += 1

    fx = cfg["usd_cny_rate"]
    budget_rmb = cfg["tikhub_budget_rmb"]
    month_rmb = round(month_tikhub_usd * fx, 2)
    today_rmb = round(today_tikhub_usd * fx, 2)
    pct = round((month_rmb / budget_rmb) * 100, 1) if budget_rmb > 0 else 0.0
    tripped = bool(budget_rmb > 0 and month_rmb >= budget_rmb)
    warning = bool(budget_rmb > 0 and not tripped and pct >= cfg["tikhub_warn_pct"])

    total_parse_all = month_free_hits + month_tikhub_calls
    free_ratio = round((month_free_hits / total_parse_all) * 100, 1) if total_parse_all > 0 else 0.0

    return {
        "month": ym,
        "today_tikhub_calls": today_tikhub_calls,
        "today_tikhub_rmb": today_rmb,
        "month_tikhub_calls": month_tikhub_calls,
        "month_tikhub_usd": round(month_tikhub_usd, 4),
        "month_tikhub_rmb": month_rmb,
        "budget_rmb": budget_rmb,
        "usd_cny_rate": fx,
        "warn_pct": cfg["tikhub_warn_pct"],
        "usage_pct": pct,
        "tripped": tripped,
        "warning": warning,
        "month_free_hits": month_free_hits,
        "free_ratio_pct": free_ratio,
        "by_action": by_action,
        "by_engine": by_engine,
    }


def allow_tikhub(action: str = "parse") -> tuple[bool, str]:
    """检查是否允许本次 TikHub 调用（未触发月度熔断）。"""
    st = get_stats()
    if st["budget_rmb"] <= 0:
        return True, ""
    next_rmb = st["month_tikhub_rmb"] + ACTION_COST_USD.get(action, 0.001) * st["usd_cny_rate"]
    if st["tripped"] or next_rmb > st["budget_rmb"]:
        return False, (
            f"TikHub 本月预估消费已达 ¥{st['month_tikhub_rmb']:.2f} / 上限 ¥{st['budget_rmb']:.2f}，"
            "已触发月度预算熔断（可在监控面板调高上限或设为 0 关闭熔断）"
        )
    return True, ""
