"""全自动链路监控（v3.6）：后台定时巡检 + 一键即时诊断 + 异常事件记录。

监控覆盖全链路：
  1. 磁盘与存储：数据目录可读写、磁盘剩余空间预警、SQLite 数据库读写；
  2. 核心工具：ffmpeg / ffprobe / yt-dlp 可用性；
  3. 视频解析与代理：Cobalt 连通性、国外下载代理连通性；
  4. 双向量服务：文本向量服务 / 图文 CLIP 服务连通性；
  5. AI 大模型与额度：通过轻量 /models 或状态检查验证连通性与 Key 有效性（不白烧 Token），捕获 401/402/429 额度/限流异常；
  6. 语音转写（ASR）与额度：检查 Groq / 硅基流动等接口连通性、代理与 Key 权限；
  7. 任务队列与 MCP：检查待处理队列积压、失败任务数与近期 MCP 报错。
"""
from __future__ import annotations

import json
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from . import db
from .config import get_data_dir, get_library_dir
from .settings import load_settings, save_settings

_LOCK = threading.Lock()
_STARTED = False
_LAST_REPORT: dict[str, Any] = {}
_MAX_EVENTS = 100


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def monitor_cfg() -> dict[str, Any]:
    st = dict(load_settings().get("monitor") or {})
    return {
        "enabled": bool(st.get("enabled", True)),
        "interval_minutes": max(1, min(int(st.get("interval_minutes") or 15), 1440)),
        "disk_warn_mb": max(100, min(int(st.get("disk_warn_mb") or 1024), 102400)),
    }


def update_monitor_cfg(patch: dict[str, Any]) -> dict[str, Any]:
    cur = monitor_cfg()
    if "enabled" in patch:
        cur["enabled"] = bool(patch["enabled"])
    if "interval_minutes" in patch:
        try:
            cur["interval_minutes"] = max(1, min(int(patch["interval_minutes"]), 1440))
        except Exception:
            pass
    if "disk_warn_mb" in patch:
        try:
            cur["disk_warn_mb"] = max(100, min(int(patch["disk_warn_mb"]), 102400))
        except Exception:
            pass
    save_settings({"monitor": cur})
    return cur


def _events_path() -> Path:
    d = get_data_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "monitor_events.jsonl"


def _append_event(level: str, module: str, message: str) -> None:
    try:
        p = _events_path()
        lines = p.read_text(encoding="utf-8", errors="ignore").splitlines() if p.is_file() else []
        lines.append(json.dumps({"ts": _now(), "level": level, "module": module, "message": message[:240]}, ensure_ascii=False))
        if len(lines) > _MAX_EVENTS:
            lines = lines[-_MAX_EVENTS:]
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception:
        pass


def recent_events(limit: int = 30) -> list[dict]:
    try:
        p = _events_path()
        if not p.is_file():
            return []
        rows = []
        for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines()[-limit:]:
            if ln.strip():
                try:
                    rows.append(json.loads(ln))
                except Exception:
                    pass
        return list(reversed(rows))
    except Exception:
        return []


def _item(key: str, name: str, status: str, detail: str, latency_ms: int = 0, advice: str = "") -> dict[str, Any]:
    return {
        "key": key,
        "name": name,
        "status": status,  # ok | warn | error | skipped
        "detail": detail,
        "latency_ms": latency_ms,
        "advice": advice,
    }


def _check_disk_and_db(cfg: dict) -> dict[str, Any]:
    t0 = time.monotonic()
    try:
        data_dir = get_data_dir()
        lib_dir = get_library_dir()
        data_dir.mkdir(parents=True, exist_ok=True)
        lib_dir.mkdir(parents=True, exist_ok=True)
        probe = data_dir / ".monitor_write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        usage = shutil.disk_usage(str(data_dir))
        free_mb = int(usage.free / (1024 * 1024))
        total_gb = round(usage.total / (1024 ** 3), 1)
        count = db.count_items()
        ms = int((time.monotonic() - t0) * 1000)
        if free_mb < 200:
            return _item("disk", "磁盘与数据库", "error", f"剩余空间仅 {free_mb} MB（总 {total_gb} GB），随时可能写入失败", ms, "立即清理 NAS 磁盘或切换数据目录")
        if free_mb < cfg["disk_warn_mb"]:
            return _item("disk", "磁盘与数据库", "warn", f"读写正常，数据库 {count} 条；剩余空间 {free_mb} MB（低于预警线 {cfg['disk_warn_mb']} MB）", ms, "建议清理磁盘空间")
        return _item("disk", "磁盘与数据库", "ok", f"读写正常，剩余 {round(free_mb / 1024, 1)} GB / {total_gb} GB，数据库 {count} 条", ms)
    except Exception as e:
        return _item("disk", "磁盘与数据库", "error", f"磁盘或数据库无法访问：{type(e).__name__}: {str(e)[:140]}", int((time.monotonic() - t0) * 1000), "检查 NAS 挂载目录、SMB/NFS 连接或目录权限")


def _check_bins() -> dict[str, Any]:
    from .frames import ffmpeg_available
    from .resolver import get_resolver_status
    ff = ffmpeg_available()
    yt = bool(get_resolver_status().get("ytdlp_available"))
    if ff and yt:
        return _item("bins", "核心工具（ffmpeg / yt-dlp）", "ok", "ffmpeg 与 yt-dlp 均已就绪")
    if not ff:
        return _item("bins", "核心工具（ffmpeg / yt-dlp）", "error", f"缺少 ffmpeg（yt-dlp：{'就绪' if yt else '缺失'}）", advice="视频无法抽帧，请安装 ffmpeg 或放到程序目录")
    return _item("bins", "核心工具（ffmpeg / yt-dlp）", "warn", "ffmpeg 就绪，未检测到 yt-dlp", advice="X/B站/YouTube 解析需要 yt-dlp")


def _check_resolver() -> dict[str, Any]:
    from .resolver import get_resolver_status, test_resolver_connection
    st = get_resolver_status()
    if not st.get("cobalt_configured") and not st.get("download_proxy_configured"):
        return _item("resolver", "视频解析与下载代理", "skipped", "未配置 Cobalt 与下载代理（走直连 / 内置解析 / yt-dlp）")
    t0 = time.monotonic()
    res = test_resolver_connection()
    ms = int((time.monotonic() - t0) * 1000)
    parts = []
    if res.get("cobalt"):
        parts.append(res["cobalt"].get("message", ""))
    if res.get("proxy"):
        parts.append(res["proxy"].get("message", ""))
    detail = " ｜ ".join(p for p in parts if p) or res.get("error", "")
    if res.get("ok"):
        return _item("resolver", "视频解析与下载代理", "ok", detail, ms)
    return _item("resolver", "视频解析与下载代理", "error", detail, ms, "检查 Cobalt 容器或代理服务是否在线")


def _check_ai_llm(deep: bool = False) -> dict[str, Any]:
    from .ai import fetch_ai_models, get_ai_status, test_ai_connection
    st = get_ai_status()
    if not st.get("configured"):
        return _item("ai", "AI 检索大模型与额度", "skipped", "未配置 AI 模型（当前走本地关键词 + 向量检索）")
    t0 = time.monotonic()
    # 定时巡检默认用拉取模型列表做轻量鉴权探测（不消耗对话 Token）；手动深度巡检可测真实回复
    res = test_ai_connection() if deep else fetch_ai_models()
    ms = int((time.monotonic() - t0) * 1000)
    if res.get("ok"):
        msg = f"{st.get('active_label', '')} ({st.get('active_model', '')}) 正常"
        if deep and res.get("reply"):
            msg += f" · 回复正常"
        return _item("ai", "AI 检索大模型与额度", "ok", msg, ms)
    err = str(res.get("error") or "连接失败")
    low = err.lower()
    if any(k in low for k in ("402", "insufficient", "quota", "balance", "额度", "余额")):
        return _item("ai", "AI 检索大模型与额度", "error", f"API 额度不足或欠费：{err[:140]}", ms, "请前往模型厂商控制台充值或更换 API Key")
    if any(k in low for k in ("429", "rate limit", "too many")):
        return _item("ai", "AI 检索大模型与额度", "warn", f"触发限流（429）：{err[:140]}", ms, "稍后重试或升级并发配额")
    if any(k in low for k in ("401", "403", "invalid", "unauthorized")):
        return _item("ai", "AI 检索大模型与额度", "error", f"API Key 无效或无权限：{err[:140]}", ms, "在「设置 → AI 检索与拆解智能体」核对 API Key")
    return _item("ai", "AI 检索大模型与额度", "error", err[:160], ms, "检查网络、代理或 Base URL 配置")


def _check_asr(deep: bool = False) -> dict[str, Any]:
    from .transcribe import asr_cfg, engine, fetch_asr_models, test_asr
    eng = engine()
    c = asr_cfg()
    if not eng:
        return _item("asr", "语音转写（ASR）与额度", "skipped", "未启用或未填写 API Key")
    if eng == "faster_whisper":
        return _item("asr", "语音转写（ASR）与额度", "ok", f"本机 faster-whisper 就绪（{c.get('model') or 'small'}）")
    t0 = time.monotonic()
    res = test_asr() if deep else fetch_asr_models()
    ms = int((time.monotonic() - t0) * 1000)
    if res.get("ok"):
        return _item("asr", "语音转写（ASR）与额度", "ok", res.get("message") or res.get("note") or f"{c.get('platform') or 'ASR'} 接口正常", ms)
    err = str(res.get("error") or "连接失败")
    low = err.lower()
    if any(k in low for k in ("402", "quota", "balance", "limit", "429")):
        return _item("asr", "语音转写（ASR）与额度", "error", f"额度耗尽或限流：{err[:140]}", ms, "检查 Groq/硅基流动免费额度或切换平台")
    return _item("asr", "语音转写（ASR）与额度", "error", err[:160], ms, "检查 API Key、接口地址或自定义代理")


def _check_vector() -> dict[str, Any]:
    from .vector_memory import status, test_services
    st = status()
    cfg = st.get("config") or {}
    if not cfg.get("text_url") and not cfg.get("clip_url"):
        return _item("vector", "双向量服务（文本 / 图文 CLIP）", "ok", f"本地零依赖向量运行中（{st.get('vectors', 0)} 条）")
    t0 = time.monotonic()
    res = test_services(cfg)
    ms = int((time.monotonic() - t0) * 1000)
    parts = []
    if res.get("text"):
        parts.append("文本向量正常" if res["text"].get("ok") else f"文本向量异常({res['text'].get('error') or res['text'].get('http')})")
    if res.get("clip"):
        parts.append("图文CLIP正常" if res["clip"].get("ok") else f"图文CLIP异常({res['clip'].get('error') or res['clip'].get('health_error')})")
    detail = " ｜ ".join(parts)
    if res.get("ok"):
        return _item("vector", "双向量服务（文本 / 图文 CLIP）", "ok", detail, ms)
    return _item("vector", "双向量服务（文本 / 图文 CLIP）", "error", detail, ms, "检查局域网向量容器是否运行或网段路由是否可达")


def _check_queue_and_mcp() -> dict[str, Any]:
    from .ingest import list_pending
    from . import mcp_audit
    pending = list_pending(200)
    failed = [x for x in pending if x.get("analysis_status") == "failed"]
    mcp = mcp_audit.get_mcp_status(limit=20)
    err_calls = int(mcp.get("error_calls") or 0)
    detail = f"待处理队列 {len(pending)} 条（失败 {len(failed)} 条）｜ MCP 在线 {mcp.get('active_agents', 0)} 个，累计报错 {err_calls} 次"
    if failed:
        return _item("queue", "任务队列与 MCP 通道", "warn", detail, advice="在「🧩 待处理」查看失败原因并重新排队")
    return _item("queue", "任务队列与 MCP 通道", "ok", detail)


def run_check(deep: bool = False) -> dict[str, Any]:
    """执行一次全链路巡检并缓存结果，异常项自动写入告警历史。"""
    cfg = monitor_cfg()
    t0 = time.monotonic()
    checks = [
        _check_disk_and_db(cfg),
        _check_bins(),
        _check_resolver(),
        _check_ai_llm(deep=deep),
        _check_asr(deep=deep),
        _check_vector(),
        _check_queue_and_mcp(),
    ]
    total_ms = int((time.monotonic() - t0) * 1000)
    errors = [c for c in checks if c["status"] == "error"]
    warns = [c for c in checks if c["status"] == "warn"]
    overall = "error" if errors else ("warn" if warns else "ok")

    for c in errors:
        _append_event("error", c["name"], c["detail"])
    for c in warns:
        _append_event("warn", c["name"], c["detail"])

    report = {
        "ok": True,
        "overall": overall,
        "checked_at": _now(),
        "duration_ms": total_ms,
        "deep": deep,
        "error_count": len(errors),
        "warn_count": len(warns),
        "checks": checks,
        "events": recent_events(30),
        "config": cfg,
    }
    with _LOCK:
        _LAST_REPORT.clear()
        _LAST_REPORT.update(report)
    return report


def get_status() -> dict[str, Any]:
    with _LOCK:
        if _LAST_REPORT:
            return {**_LAST_REPORT, "events": recent_events(30), "config": monitor_cfg()}
    return run_check(deep=False)


def start_background_monitor() -> None:
    global _STARTED
    with _LOCK:
        if _STARTED:
            return
        _STARTED = True

    def _loop():
        time.sleep(15)  # 启动后稍等 15 秒再做首次巡检，不抢启动资源
        while True:
            cfg = monitor_cfg()
            if cfg["enabled"]:
                try:
                    run_check(deep=False)
                except Exception:
                    pass
            time.sleep(max(60, cfg["interval_minutes"] * 60))

    threading.Thread(target=_loop, daemon=True, name="linggan-monitor").start()
