"""一键无损升级 v3.7.10：
1. app/resolver.py：视频解析链路全部失败时，自动将失败原因与追踪轨迹写入监控面板「最近异常告警记录」；
2. app/monitor.py + app/main.py：新增 clear_events() 与 POST /api/monitor/events/clear 接口（受创作者权限守门保护）；
3. web/index.html + web/app.js：在监控面板「📜 最近异常告警记录」旁新增「🧹 清空日志」按钮。

用法（在项目根目录运行）：
  python scripts/apply_v3710_resolver_log_and_clear.py
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MONITOR_CLEAR_FN = """

def clear_events() -> dict[str, Any]:
    \"\"\"清空监控面板历史异常告警记录（v3.7.10）。\"\"\"
    try:
        p = _events_path()
        if p.is_file():
            p.write_text("", encoding="utf-8")
    except Exception:
        pass
    with _LOCK:
        if _LAST_REPORT:
            _LAST_REPORT["events"] = []
    return {"ok": True, "events": []}
"""

MAIN_CLEAR_ROUTE = """

@app.post("/api/monitor/events/clear")
async def monitor_events_clear():
    from .monitor import clear_events
    return await run_in_threadpool(clear_events)
"""

RESOLVER_LOG_HELPER = """
def _log_resolver_error(message: str) -> None:
    try:
        from .monitor import _append_event
        _append_event("error", "视频解析", message)
    except Exception:
        pass
"""

JS_CLEAR_FN = """
// ---------- v3.7.10：一键清空监控面板异常告警日志 ----------
async function clearMonitorEvents(ev){
  if(ev){ ev.preventDefault(); ev.stopPropagation(); }
  if(!confirm('确定清空全部历史异常告警记录吗？')) return;
  try{
    const r = await fetch('/api/monitor/events/clear', {method:'POST'});
    const d = await r.json();
    if(d.ok){
      const evBox = document.getElementById('monEvents');
      if(evBox) evBox.innerHTML = '<span class="muted">暂无异常告警记录</span>';
    }else{
      alert('清空失败：' + (d.error || r.status));
    }
  }catch(e){
    alert('清空失败：' + e);
  }
}
"""


def patch_monitor() -> None:
    p = ROOT / "app" / "monitor.py"
    if not p.is_file():
        print("✗ 未找到 app/monitor.py")
        return
    text = p.read_text(encoding="utf-8")
    if "def clear_events(" in text:
        print("✓ app/monitor.py 已包含 clear_events()，跳过")
        return
    anchor = "def recent_events("
    idx = text.find(anchor)
    if idx >= 0:
        # 插在 recent_events 后面、下一个 def 前面
        next_def = text.find("\ndef ", idx + len(anchor))
        if next_def >= 0:
            new_text = text[:next_def] + MONITOR_CLEAR_FN + text[next_def:]
        else:
            new_text = text.rstrip() + MONITOR_CLEAR_FN + "\n"
    else:
        new_text = text.rstrip() + MONITOR_CLEAR_FN + "\n"
    compile(new_text, str(p), "exec")
    p.write_text(new_text, encoding="utf-8")
    print("✓ 已更新 app/monitor.py（新增 clear_events()）")


def patch_main() -> None:
    p = ROOT / "app" / "main.py"
    if not p.is_file():
        print("✗ 未找到 app/main.py")
        return
    text = p.read_text(encoding="utf-8")
    if "/api/monitor/events/clear" in text:
        print("✓ app/main.py 已包含 /api/monitor/events/clear，跳过")
        return
    marker = '@app.post("/api/monitor/config")'
    if marker in text:
        idx = text.find(marker)
        new_text = text[:idx] + MAIN_CLEAR_ROUTE.lstrip("\n") + "\n\n" + text[idx:]
        compile(new_text, str(p), "exec")
        p.write_text(new_text, encoding="utf-8")
        print("✓ 已更新 app/main.py（新增 POST /api/monitor/events/clear）")
    else:
        print("⚠ 未在 app/main.py 找到 @app.post(\"/api/monitor/config\")，请检查监控路由是否已挂载")


def patch_resolver() -> None:
    p = ROOT / "app" / "resolver.py"
    if not p.is_file():
        print("✗ 未找到 app/resolver.py")
        return
    text = p.read_text(encoding="utf-8")
    if "_log_resolver_error" in text:
        print("✓ app/resolver.py 已接入监控异常日志，跳过")
        return

    anchor = "def resolve_url("
    idx = text.find(anchor)
    if idx < 0:
        print("⚠ 未在 app/resolver.py 找到 resolve_url()")
        return

    text = text[:idx] + RESOLVER_LOG_HELPER.lstrip("\n") + "\n\n" + text[idx:]

    old_ret = '    res["resolver_trace"] = notes\n    return res'
    new_ret = (
        '    res["resolver_trace"] = notes\n'
        '    if res.get("resolver") == "direct" and notes:\n'
        '        src = str(res.get("source_url") or raw_url or "")[:80]\n'
        '        _log_resolver_error(f"链接解析失败（{src}）：" + " | ".join(notes[-3:]))\n'
        '    return res'
    )
    if old_ret not in text:
        print("⚠ 未在 app/resolver.py 的 resolve_url() 中匹配到返回语句")
        return

    new_text = text.replace(old_ret, new_ret, 1)
    compile(new_text, str(p), "exec")
    p.write_text(new_text, encoding="utf-8")
    print("✓ 已更新 app/resolver.py（视频解析失败自动写入监控面板日志）")


def patch_html() -> None:
    p = ROOT / "web" / "index.html"
    if not p.is_file():
        print("✗ 未找到 web/index.html")
        return
    text = p.read_text(encoding="utf-8")
    if "clearMonitorEvents(" in text:
        print("✓ web/index.html 已包含清空日志按钮，跳过")
        return
    old_sum = '<summary style="cursor:pointer;font-size:13px;font-weight:700;color:#334155">📜 最近异常告警记录</summary>'
    new_sum = (
        '<summary style="cursor:pointer;font-size:13px;font-weight:700;color:#334155;'
        'display:flex;justify-content:space-between;align-items:center">'
        '<span>📜 最近异常告警记录</span>'
        '<button type="button" class="set-btn" style="padding:2px 10px;font-size:12px" '
        'onclick="clearMonitorEvents(event)">🧹 清空日志</button></summary>'
    )
    if old_sum in text:
        text = text.replace(old_sum, new_sum, 1)
        p.write_text(text, encoding="utf-8")
        print("✓ 已更新 web/index.html（监控面板新增「🧹 清空日志」按钮）")
    else:
        print("⚠ 未在 web/index.html 匹配到监控面板告警记录标题，请检查是否已安装监控面板")


def patch_js() -> None:
    p = ROOT / "web" / "app.js"
    if not p.is_file():
        print("✗ 未找到 web/app.js")
        return
    text = p.read_text(encoding="utf-8")
    if "async function clearMonitorEvents(" in text:
        print("✓ web/app.js 已包含 clearMonitorEvents()，跳过")
        return
    p.write_text(text.rstrip() + "\n" + JS_CLEAR_FN, encoding="utf-8")
    print("✓ 已更新 web/app.js（新增一键清空监控日志逻辑）")


if __name__ == "__main__":
    patch_monitor()
    patch_main()
    patch_resolver()
    patch_html()
    patch_js()
    print("\nv3.7.10 升级完成！重启服务（或运行 NAS一键更新.bat）并 Ctrl+F5 刷新浏览器即可体验。")
