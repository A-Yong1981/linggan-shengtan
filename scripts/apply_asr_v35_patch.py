"""一键无损应用 v3.5 语音转写升级补丁（settings.py + main.py + web/app.js）。"""
from __future__ import annotations
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

NEW_MAIN_BLOCK = """@app.get("/api/asr-config")
def asr_config_get():
    from .transcribe import ASR_PLATFORMS, asr_cfg, engine, _has_faster_whisper
    c = asr_cfg()
    return {
        "ok": True,
        "platforms": ASR_PLATFORMS,
        "config": {**{k: v for k, v in c.items() if k != "api_key"}, "has_api_key": bool(c["api_key"])},
        "engine": engine() or "",
        "faster_whisper_installed": _has_faster_whisper(),
    }


@app.post("/api/asr-config")
async def asr_config_save(request: Request):
    from .settings import save_settings
    body = await request.json() or {}
    patch = {}
    if str(body.get("provider") or "") in ("auto", "openai_compat", "faster_whisper", "none"):
        patch["provider"] = body["provider"]
    for k in ("platform", "url", "model", "language", "proxy_mode", "proxy_url"):
        if k in body:
            patch[k] = str(body.get(k) or "").strip()
    if str(body.get("api_key") or "").strip() and str(body.get("api_key")).strip() != "******":
        patch["api_key"] = str(body["api_key"]).strip()
    if body.get("clear_api_key"):
        patch["api_key"] = ""
    if patch:
        save_settings({"asr": patch})
    return asr_config_get()


@app.post("/api/asr-config/models")
async def asr_config_models(request: Request):
    from .transcribe import fetch_asr_models
    body = await request.json() or {}
    return await run_in_threadpool(fetch_asr_models, body)


@app.post("/api/asr-config/test")
async def asr_config_test(request: Request):
    from .transcribe import test_asr
    try:
        body = await request.json()
    except Exception:
        body = {}
    return await run_in_threadpool(test_asr, body or {})"""

NEW_JS_BLOCK = r"""// ---------- 语音转写设置（v3.5：硅基流动/Groq 一键预设 + 拉取筛选模型 + 代理 + 测速） ----------
let asrPlatforms = [];
async function loadAsrConfig(){
  const box = document.getElementById('asrBox'), badge = document.getElementById('asrBadge');
  if(!box) return;
  let d; try{ d = await (await fetch('/api/asr-config')).json(); }catch(_){ return; }
  if(!d.ok){ if(badge) badge.textContent = '需先解锁创作者工作台'; return; }
  asrPlatforms = d.platforms || [];
  const c = d.config || {};
  const curPlat = c.platform || (c.url && c.url.includes('siliconflow') ? 'siliconflow' : (c.url && c.url.includes('groq.com') ? 'groq' : 'custom'));
  const meta = asrPlatforms.find(x=>x.id===curPlat) || asrPlatforms[0] || {};
  const presets = meta.preset_models || [];
  const pMode = c.proxy_mode || 'system';
  if(badge){
    badge.textContent = d.engine ? ('已启用：' + (meta.id && meta.id!=='custom' ? meta.id : d.engine) + (c.model ? ' · ' + c.model : '')) : '未启用';
    badge.style.color = d.engine ? '#16a34a' : '#64748b';
  }
  const opt = (v,l)=>`<option value="${v}" ${c.provider===v?'selected':''}>${l}</option>`;
  box.innerHTML = `
    <p class="muted" style="margin:2px 0 8px">推荐直接选用硅基流动（国内直连）或 Groq（免费额度大，需代理）：选好平台后只需填 API Key，可一键拉取筛选转写模型并测速，NAS 零内存占用。</p>
    <div class="set-row">
      <span style="min-width:80px">快捷平台</span>
      <select id="asrPlatform" class="set-input" style="flex:1" onchange="onAsrPlatformChange()">
        ${asrPlatforms.map(p=>`<option value="${escHtml(p.id)}" ${p.id===curPlat?'selected':''}>${escHtml(p.label)}</option>`).join('')}
      </select>
      <select id="asrProvider" class="set-input" style="width:auto;min-width:170px">
        ${opt('auto','自动（优先云端接口）')}${opt('openai_compat','OpenAI 兼容接口')}${opt('faster_whisper','本机 faster-whisper')}${opt('none','不转写')}
      </select>
    </div>
    <div class="set-row">
      <span style="min-width:80px">API Key</span>
      <input id="asrKey" type="password" class="set-input" style="flex:1" value="" placeholder="${c.has_api_key?'已保存（留空不修改）':'填写该平台的 API Key'}">
      <button type="button" class="set-btn" onclick="fetchAsrModels()">拉取并筛选模型</button>
    </div>
    <div class="set-row">
      <span style="min-width:80px">接口地址</span>
      <input id="asrUrl" class="set-input" style="flex:1" value="${escHtml(c.url||meta.url||'')}" placeholder="https://.../v1/audio/transcriptions">
    </div>
    <div class="set-row">
      <span style="min-width:80px">转写模型</span>
      <input id="asrModel" class="set-input" list="asrModelList" style="flex:1" value="${escHtml(c.model||meta.default_model||'')}" placeholder="点上方拉取或直接选择下方预设">
      <datalist id="asrModelList">${presets.map(m=>`<option value="${escHtml(m)}">`).join('')}</datalist>
    </div>
    <div id="asrModelChips" class="set-row" style="margin-top:2px">
      ${presets.map(m=>`<button type="button" class="set-btn" onclick="pickAsrModel('${m.replace(/'/g,"\\'")}')">${escHtml(m)}</button>`).join('')}
    </div>
    <div class="set-row" style="background:#f8fafc;padding:8px 10px;border-radius:8px;border:1px solid #e2e8f0">
      <span style="font-size:12px;font-weight:700;color:#334155">网络代理：</span>
      <label style="font-size:12px"><input type="radio" name="asrProxyMode" value="system" ${pMode==='system'?'checked':''} onchange="onAsrProxyModeChange('system')"> 跟随系统</label>
      <label style="font-size:12px"><input type="radio" name="asrProxyMode" value="none" ${pMode==='none'?'checked':''} onchange="onAsrProxyModeChange('none')"> 直连</label>
      <label style="font-size:12px"><input type="radio" name="asrProxyMode" value="custom" ${pMode==='custom'?'checked':''} onchange="onAsrProxyModeChange('custom')"> 自定义代理</label>
      <input id="asrProxyUrl" class="set-input" style="flex:1;min-width:190px;display:${pMode==='custom'?'':'none'}" value="${escHtml(c.proxy_url||'')}" placeholder="如 http://127.0.0.1:7890 或 socks5h://192.168.1.x:7890">
    </div>
    <div id="asrPlatformTip" class="muted" style="margin:4px 0">${renderAsrTip(meta)}</div>
    <div class="set-row">
      <button type="button" class="set-btn" onclick="testAsrConfig()">⚡ 测速测试</button>
      <button type="button" class="set-btn primary" onclick="saveAsrConfig()">保存转写配置</button>
      <span id="asrMsg" class="muted"></span>
    </div>`;
}
function renderAsrTip(meta){
  if(!meta) return '';
  const parts = [];
  if(meta.console_url) parts.push(`获取 API Key：<a href="${escHtml(meta.console_url)}" target="_blank" rel="noopener">${escHtml(meta.console_url)}</a>`);
  if(meta.needs_proxy_hint) parts.push('提示：国内网络访问 Groq 建议在上方选择“自定义代理”填写局域网代理地址。');
  return parts.join(' ｜ ');
}
function onAsrPlatformChange(){
  const pid = document.getElementById('asrPlatform')?.value || 'custom';
  const meta = asrPlatforms.find(x=>x.id===pid);
  if(!meta) return;
  if(meta.url) document.getElementById('asrUrl').value = meta.url;
  if(meta.default_model) document.getElementById('asrModel').value = meta.default_model;
  const presets = meta.preset_models || [];
  const dl = document.getElementById('asrModelList');
  const chips = document.getElementById('asrModelChips');
  if(dl) dl.innerHTML = presets.map(m=>`<option value="${escHtml(m)}">`).join('');
  if(chips) chips.innerHTML = presets.map(m=>`<button type="button" class="set-btn" onclick="pickAsrModel('${m.replace(/'/g,"\\'")}')">${escHtml(m)}</button>`).join('');
  const tip = document.getElementById('asrPlatformTip');
  if(tip) tip.innerHTML = renderAsrTip(meta);
}
function onAsrProxyModeChange(mode){
  const el = document.getElementById('asrProxyUrl');
  if(el) el.style.display = mode==='custom' ? '' : 'none';
}
function pickAsrModel(m){
  const el = document.getElementById('asrModel');
  if(el) el.value = m;
}
function collectAsrPayload(){
  const proxy_mode = document.querySelector('input[name="asrProxyMode"]:checked')?.value || 'system';
  return {
    platform: document.getElementById('asrPlatform')?.value || '',
    provider: document.getElementById('asrProvider')?.value || 'auto',
    url: (document.getElementById('asrUrl')?.value || '').trim(),
    model: (document.getElementById('asrModel')?.value || '').trim(),
    api_key: (document.getElementById('asrKey')?.value || '').trim(),
    proxy_mode,
    proxy_url: (document.getElementById('asrProxyUrl')?.value || '').trim(),
  };
}
async function fetchAsrModels(){
  const m = document.getElementById('asrMsg');
  if(m){ m.style.color='#64748b'; m.textContent='正在拉取并筛选语音转写模型…'; }
  const d = await (await fetch('/api/asr-config/models', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(collectAsrPayload())})).json();
  const models = d.models || [];
  const dl = document.getElementById('asrModelList');
  const chips = document.getElementById('asrModelChips');
  if(dl) dl.innerHTML = models.map(x=>`<option value="${escHtml(x)}">`).join('');
  if(chips) chips.innerHTML = models.slice(0, 16).map(x=>`<button type="button" class="set-btn" onclick="pickAsrModel('${x.replace(/'/g,"\\'")}')">${escHtml(x)}</button>`).join('');
  const inp = document.getElementById('asrModel');
  if(inp && models.length && !models.includes(inp.value)) inp.value = models[0];
  if(m){
    m.style.color = d.ok ? '#16a34a' : '#dc2626';
    m.textContent = d.ok ? (d.note || `已筛选出 ${models.length} 个转写模型`) : (d.error || '拉取失败');
  }
}
async function saveAsrConfig(){
  const m = document.getElementById('asrMsg');
  if(m){ m.style.color='#64748b'; m.textContent='正在保存…'; }
  const r = await fetch('/api/asr-config', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(collectAsrPayload())});
  const d = await r.json();
  if(m){
    m.style.color = d.ok ? '#16a34a' : '#dc2626';
    m.textContent = d.ok ? ('已保存：' + (d.engine || '未启用')) : ('失败：'+(d.error||r.status));
  }
  if(d.ok) setTimeout(loadAsrConfig, 600);
}
async function testAsrConfig(){
  const m = document.getElementById('asrMsg');
  if(m){ m.style.color='#64748b'; m.textContent='正在发送测试音频测速…'; }
  const d = await (await fetch('/api/asr-config/test', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(collectAsrPayload())})).json();
  if(m){
    m.style.color = d.ok ? '#16a34a' : '#dc2626';
    m.textContent = d.ok ? ('✓ ' + (d.message || d.engine)) : ('✗ ' + (d.error || d.engine || '测试失败'));
  }
}"""

def patch_settings() -> None:
    p = ROOT / "app" / "settings.py"
    if not p.is_file():
        print("✗ 未找到 app/settings.py"); return
    text = p.read_text(encoding="utf-8")
    changed = False
    if '"asr":' in text:
        seg = text.split('"asr":', 1)[1][:450]
        if '"platform":' not in seg:
            text = text.replace('"asr": {\n        "provider": "auto",', '"asr": {\n        "platform": "",\n        "provider": "auto",', 1)
            text = text.replace('"asr": {\n    "provider": "auto",', '"asr": {\n    "platform": "",\n    "provider": "auto",', 1)
            changed = True
        if '"proxy_mode":' not in seg:
            text = text.replace('"timeout": 120,', '"timeout": 120,\n        "proxy_mode": "system",\n        "proxy_url": "",', 1)
            changed = True
    if changed:
        p.write_text(text, encoding="utf-8")
        print("✓ 已更新 app/settings.py")
    else:
        print("✓ app/settings.py 已包含新字段，跳过")

def patch_main() -> None:
    p = ROOT / "app" / "main.py"
    if not p.is_file():
        print("✗ 未找到 app/main.py"); return
    text = p.read_text(encoding="utf-8")
    if "/api/asr-config/models" in text:
        print("✓ app/main.py 已包含新接口，跳过"); return
    pat = re.compile(r'@app\.get\("/api/asr-config"\).*?@app\.post\("/api/asr-config/test"\)\s*\nasync def asr_config_test\(\):.*?return await run_in_threadpool\(test_asr\)', re.S)
    if pat.search(text):
        text = pat.sub(NEW_MAIN_BLOCK, text, count=1)
        p.write_text(text, encoding="utf-8")
        print("✓ 已更新 app/main.py")
    else:
        print("⚠ 未能自动匹配 app/main.py 中的 asr-config 段落")

def patch_app_js() -> None:
    p = ROOT / "web" / "app.js"
    if not p.is_file():
        print("✗ 未找到 web/app.js"); return
    text = p.read_text(encoding="utf-8")
    if "fetchAsrModels" in text:
        print("✓ web/app.js 已包含新版语音转写界面，跳过"); return
    pat = re.compile(r'// ---------- 语音转写设置 ----------.*?async function testAsrConfig\(\)\{.*?\n\}', re.S)
    if pat.search(text):
        text = pat.sub(NEW_JS_BLOCK, text, count=1)
        p.write_text(text, encoding="utf-8")
        print("✓ 已更新 web/app.js")
    else:
        print("⚠ 未能自动匹配 web/app.js 中的语音转写段落")

if __name__ == "__main__":
    patch_settings()
    patch_main()
    patch_app_js()
    print("\n全部升级完成！重启服务并 Ctrl+F5 刷新网页即可体验。")
