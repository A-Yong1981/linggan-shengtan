"""一键无损应用 v3.6 全自动链路监控面板补丁（settings.py + main.py + web/index.html + web/app.js）。"""
from __future__ import annotations
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MAIN_ROUTES = """
# ---------- 全自动链路监控（v3.6） ----------

@app.get("/api/monitor/status")
async def monitor_status():
    from .monitor import get_status
    return await run_in_threadpool(get_status)


@app.post("/api/monitor/run")
async def monitor_run(request: Request):
    from .monitor import run_check
    try:
        body = await request.json()
    except Exception:
        body = {}
    deep = bool((body or {}).get("deep", False))
    return await run_in_threadpool(run_check, deep)


@app.post("/api/monitor/config")
async def monitor_config_save(request: Request):
    from .monitor import update_monitor_cfg
    body = await request.json() or {}
    return {"ok": True, "config": update_monitor_cfg(body)}
"""

HTML_SETTING_SECTION = """  <div class="settings-section">
    <h3>🩺 全自动链路监控（磁盘 / API 额度 / 向量 / 代理 / 队列） <span id="monitorBadge" style="font-weight:500;font-size:12px;color:#64748b">加载中…</span></h3>
    <div class="set-row">
      <button type="button" class="set-btn primary" onclick="openMonitorModal()">📊 打开全链路监控面板</button>
      <button type="button" class="set-btn" onclick="loadMonitorSummary()">刷新状态</button>
    </div>
  </div>
"""

HTML_MODAL = """
<!-- 全自动链路监控面板弹窗（v3.6） -->
<div id="monitorModal" class="prop-modal creator-only" onclick="if(event.target===this)closeMonitorModal()">
  <div class="prop-box log-box">
    <div class="modal-head">
      <h2>🩺 全自动链路监控面板</h2>
      <button type="button" class="btn-ghost" onclick="closeMonitorModal()">关闭 ✕</button>
    </div>
    <div class="set-row" style="justify-content:space-between;background:#f8fafc;padding:10px 12px;border-radius:10px;border:1px solid #e2e8f0">
      <div id="monOverall" style="font-size:13.5px;font-weight:700">加载中…</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button type="button" class="set-btn" onclick="runMonitorNow(false)">🔄 立即巡检</button>
        <button type="button" class="set-btn primary" onclick="runMonitorNow(true)">⚡ 深度测速 & 额度探测</button>
      </div>
    </div>
    <div class="set-row" style="margin:8px 0;font-size:12.5px">
      <label><input type="checkbox" id="monEnabled"> 开启后台定时自动巡检</label>
      <label>巡检间隔（分钟）<input id="monInterval" type="number" min="1" max="1440" class="set-input" style="width:76px"></label>
      <label>磁盘预警线（MB）<input id="monDiskWarn" type="number" min="100" max="102400" class="set-input" style="width:92px"></label>
      <button type="button" class="set-btn" onclick="saveMonitorConfig()">保存监控配置</button>
      <span id="monCfgMsg" class="muted"></span>
    </div>
    <div id="monChecks" class="log-scroll" style="padding:10px;min-height:220px"></div>
    <details style="margin-top:10px">
      <summary style="cursor:pointer;font-size:13px;font-weight:700;color:#334155">📜 最近异常告警记录</summary>
      <div id="monEvents" style="max-height:180px;overflow:auto;margin-top:6px;font-size:12px;border:1px solid #e2e8f0;border-radius:8px;padding:8px;background:#fff"></div>
    </details>
  </div>
</div>
"""

JS_APPEND = r"""
// ---------- 全自动链路监控面板（v3.6） ----------
async function loadMonitorSummary(){
  const b = document.getElementById('monitorBadge');
  if(!b) return;
  try{
    const d = await (await fetch('/api/monitor/status')).json();
    if(!d.ok){ b.textContent = '需先解锁工作台'; return; }
    if(d.overall === 'ok'){ b.style.color = '#16a34a'; b.textContent = `全部正常 · 上次巡检 ${d.checked_at}`; }
    else if(d.overall === 'warn'){ b.style.color = '#d97706'; b.textContent = `⚠ ${d.warn_count} 项预警 · ${d.checked_at}`; }
    else{ b.style.color = '#dc2626'; b.textContent = `✗ ${d.error_count} 项异常 / ${d.warn_count} 项预警 · ${d.checked_at}`; }
  }catch(_){ b.textContent = '暂不可用'; }
}
function openMonitorModal(){
  const m = document.getElementById('monitorModal');
  if(m){ m.style.display = 'block'; fetchMonitorReport(); }
}
function closeMonitorModal(){
  const m = document.getElementById('monitorModal');
  if(m) m.style.display = 'none';
  loadMonitorSummary();
}
function renderMonitorReport(d){
  const ov = document.getElementById('monOverall');
  const box = document.getElementById('monChecks');
  const evBox = document.getElementById('monEvents');
  const cfg = d.config || {};
  const en = document.getElementById('monEnabled'); if(en) en.checked = cfg.enabled !== false;
  const iv = document.getElementById('monInterval'); if(iv) iv.value = cfg.interval_minutes || 15;
  const dw = document.getElementById('monDiskWarn'); if(dw) dw.value = cfg.disk_warn_mb || 1024;
  if(ov){
    const txt = d.overall==='ok' ? '✅ 全链路运行正常' : (d.overall==='warn' ? `⚠️ 发现 ${d.warn_count} 项预警` : `❌ 发现 ${d.error_count} 项异常、${d.warn_count} 项预警`);
    ov.style.color = d.overall==='ok' ? '#16a34a' : (d.overall==='warn' ? '#d97706' : '#dc2626');
    ov.textContent = `${txt}（${d.deep?'深度探测':'常规巡检'}，耗时 ${d.duration_ms||0}ms · ${d.checked_at||''}）`;
  }
  const stMap = {ok:['正常','#16a34a','#dcfce7'], warn:['预警','#b45309','#fef3c7'], error:['异常','#dc2626','#fee2e2'], skipped:['未启用','#64748b','#f1f5f9']};
  if(box){
    box.innerHTML = (d.checks||[]).map(c=>{
      const [lbl, fg, bg] = stMap[c.status] || stMap.skipped;
      return `<div style="display:flex;justify-content:space-between;gap:12px;padding:10px;border-bottom:1px solid #f1f5f9;align-items:flex-start">
        <div style="flex:1"><div style="font-weight:700;font-size:13.5px">${escHtml(c.name)} ${c.latency_ms?`<small class="muted">${c.latency_ms}ms</small>`:""}</div>
        <div style="font-size:12.5px;color:#334155;margin-top:3px">${escHtml(c.detail)}</div>
        ${c.advice?`<div style="font-size:12px;color:#b45309;margin-top:2px">建议：${escHtml(c.advice)}</div>`:""}</div>
        <span style="padding:3px 10px;border-radius:999px;font-size:12px;font-weight:700;color:${fg};background:${bg};white-space:nowrap">${lbl}</span>
      </div>`;
    }).join('');
  }
  if(evBox){
    const evs = d.events || [];
    evBox.innerHTML = evs.length ? evs.map(e=>`<div style="padding:4px 0;border-bottom:1px solid #f1f5f9"><span class="muted">${escHtml(e.ts)}</span> <b style="color:${e.level==='error'?'#dc2626':'#d97706'}">[${escHtml(e.module)}]</b> ${escHtml(e.message)}</div>`).join('') : '<span class="muted">暂无异常告警记录</span>';
  }
}
async function fetchMonitorReport(){
  const d = await (await fetch('/api/monitor/status')).json();
  if(d.ok) renderMonitorReport(d);
}
async function runMonitorNow(deep){
  const ov = document.getElementById('monOverall');
  if(ov){ ov.style.color='#2563eb'; ov.textContent = deep ? '正在执行深度测速与额度探测…' : '正在执行全链路巡检…'; }
  const d = await (await fetch('/api/monitor/run', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({deep:!!deep})})).json();
  if(d.ok) renderMonitorReport(d);
}
async function saveMonitorConfig(){
  const m = document.getElementById('monCfgMsg');
  const body = {enabled: document.getElementById('monEnabled').checked, interval_minutes: Number(document.getElementById('monInterval').value||15), disk_warn_mb: Number(document.getElementById('monDiskWarn').value||1024)};
  const d = await (await fetch('/api/monitor/config', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)})).json();
  if(m){ m.style.color = d.ok ? '#16a34a' : '#dc2626'; m.textContent = d.ok ? '已保存' : '保存失败'; }
}
const _origOpenSettingsForMon = typeof openSettingsModal === 'function' ? openSettingsModal : null;
if(_origOpenSettingsForMon){
  window.openSettingsModal = function(){ _origOpenSettingsForMon(); loadMonitorSummary(); };
}
"""

def patch_settings():
    p = ROOT / "app" / "settings.py"
    if not p.is_file(): return
    text = p.read_text(encoding="utf-8")
    if '"monitor":' not in text:
        text = text.replace('"asr": {', '"monitor": {"enabled": True, "interval_minutes": 15, "disk_warn_mb": 1024},\n    "asr": {', 1)
        p.write_text(text, encoding="utf-8")
        print("✓ 已更新 app/settings.py")
    else:
        print("✓ app/settings.py 已包含 monitor 配置")

def patch_main():
    p = ROOT / "app" / "main.py"
    if not p.is_file(): return
    text = p.read_text(encoding="utf-8")
    changed = False
    if "start_background_monitor" not in text:
        text = text.replace("start_background_purger()", "start_background_purger()\n    from .monitor import start_background_monitor\n    start_background_monitor()", 1)
        changed = True
    if '"/api/monitor"' not in text and '"/api/asr-config"' in text:
        text = text.replace('"/api/asr-config"', '"/api/asr-config", "/api/monitor"', 1)
        changed = True
    if "/api/monitor/status" not in text:
        text = text.replace('@app.get("/api/asr-config")', MAIN_ROUTES + '\n@app.get("/api/asr-config")', 1)
        changed = True
    if changed:
        p.write_text(text, encoding="utf-8")
        print("✓ 已更新 app/main.py（后台巡检线程 + 权限守门 + 监控接口）")
    else:
        print("✓ app/main.py 已包含监控接口")

def patch_html():
    p = ROOT / "web" / "index.html"
    if not p.is_file(): return
    text = p.read_text(encoding="utf-8")
    changed = False
    if "openMonitorModal()" not in text:
        marker = '<div class="settings-section">\n    <h3>🤖 AI 检索与拆解智能体'
        if marker in text:
            text = text.replace(marker, HTML_SETTING_SECTION + marker, 1)
            changed = True
        elif '<div id="aiConfigBox"' in text:
            text = text.replace('<div class="settings-section">', HTML_SETTING_SECTION + '<div class="settings-section">', 1)
            changed = True
    if 'id="monitorModal"' not in text:
        text = text.replace("</body>", HTML_MODAL + "\n</body>", 1)
        changed = True
    if changed:
        p.write_text(text, encoding="utf-8")
        print("✓ 已更新 web/index.html（设置入口 + 监控面板弹窗）")
    else:
        print("✓ web/index.html 已包含监控面板")

def patch_js():
    p = ROOT / "web" / "app.js"
    if not p.is_file(): return
    text = p.read_text(encoding="utf-8")
    if "openMonitorModal" not in text:
        p.write_text(text + "\n" + JS_APPEND, encoding="utf-8")
        print("✓ 已更新 web/app.js（监控面板交互逻辑）")
    else:
        print("✓ web/app.js 已包含监控面板逻辑")

if __name__ == "__main__":
    patch_settings()
    patch_main()
    patch_html()
    patch_js()
    print("\n全部升级完成！重启服务并 Ctrl+F5 刷新，在「⚙️ 设置」顶部即可打开全链路监控面板。")
