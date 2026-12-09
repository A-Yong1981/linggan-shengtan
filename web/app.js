// 客户展厅视图：所有 /api 请求带上 X-View-Mode: client，后端按客户脱敏（即使本机已解锁创作者）
const _origFetch = window.fetch.bind(window);
window.fetch = (url, opts = {}) => {
  try{
    if(document.body && document.body.classList.contains('client-mode') && String(url).startsWith('/api/')){
      opts = {...opts, headers: {...(opts.headers || {}), 'X-View-Mode': 'client'}};
    }
  }catch(_){}
  return _origFetch(url, opts);
};
let mediaType = 'image';
let selectedL1 = '';
let selectedL2 = '';
let selectedL3 = '';
let items = [];
let authMode = 'none';
let relayInfo = null;
function fileUrl(p){
  if(!p) return '';
  const norm = String(p).replace(/\\/g, '/').replace(/^\/+/, '').replace(/^library\//, '');
  return '/files/' + norm.split('/').map(encodeURIComponent).join('/');
}
function openAddModal(){
  const m = document.getElementById('addModal');
  if(m) m.style.display = 'block';
}
function closeAddModal(){
  const m = document.getElementById('addModal');
  if(m) m.style.display = 'none';
}
function openSettingsModal(){
  loadAiConfig();
  loadResolverConfig();
  loadRelay();
  loadMcpStatus();
  loadStorage();
  loadAutostart();
  loadCreatorPwdBox();
  loadBackupBox();
  const m = document.getElementById('settingsModal');
  if(m) m.style.display = 'block';
}
let creatorUnlocked = false;
let creatorPwdSet = false;
async function checkCreatorStatus(){
  try{
    const d = await (await fetch('/api/creator/status')).json();
    creatorPwdSet = !!d.password_set;
    creatorUnlocked = !!d.unlocked;
    return d;
  }catch(e){ return {password_set:false, unlocked:false, require_setup:true}; }
}
async function enterCreatorMode(){
  const st = await checkCreatorStatus();
  if(st.unlocked){
    setViewMode('creator');
    loadAiConfig(); loadResolverConfig(); loadRelay(); loadMcpStatus(); loadStorage(); loadAutostart(); loadCreatorPwdBox(); loadBackupBox();
    loadQueue();
    return;
  }
  openCreatorAuthModal(st.require_setup ? 'setup' : 'unlock');
}
function openCreatorAuthModal(kind){
  const m = document.getElementById('creatorAuthModal');
  const title = document.getElementById('creatorAuthTitle');
  const body = document.getElementById('creatorAuthBody');
  if(!m || !title || !body) return;
  if(kind === 'setup'){
    title.textContent = '🔐 首次设置创作者工作台密码';
    body.innerHTML = `<p style="color:#475569;margin:0 0 10px">为了避免客户直接看到提示词、AI 配置与内部接口，请先设置进入创作者工作台的密码（至少 4 位，可在「⚙️ 设置」随时修改）。</p>
      <div style="display:flex;flex-direction:column;gap:8px">
        <input id="caPwd1" type="password" class="set-input" placeholder="设置创作者密码（至少 4 位）" onkeydown="if(event.key==='Enter')submitCreatorAuth('setup')">
        <input id="caPwd2" type="password" class="set-input" placeholder="再次确认密码" onkeydown="if(event.key==='Enter')submitCreatorAuth('setup')">
      </div>
      <div class="set-row" style="margin-top:12px">
        <span id="caMsg" style="color:#dc2626;font-size:12px;margin-right:auto"></span>
        <button type="button" class="btn-ghost" onclick="closeCreatorAuthModal()">取消</button>
        <button type="button" class="btn-accent" onclick="submitCreatorAuth('setup')">保存并进入工作台</button>
      </div>`;
  }else{
    title.textContent = '🔐 验证创作者工作台密码';
    body.innerHTML = `<p style="color:#475569;margin:0 0 10px">当前处于客户选型展厅视图，请输入创作者密码以进入工作台。</p>
      <input id="caPwd1" type="password" class="set-input" placeholder="输入创作者密码" onkeydown="if(event.key==='Enter')submitCreatorAuth('unlock')">
      <div class="set-row" style="margin-top:12px">
        <span id="caMsg" style="color:#dc2626;font-size:12px;margin-right:auto"></span>
        <button type="button" class="btn-ghost" onclick="closeCreatorAuthModal()">取消</button>
        <button type="button" class="btn-accent" onclick="submitCreatorAuth('unlock')">解锁进入</button>
      </div>`;
  }
  m.style.display = 'block';
  setTimeout(()=>document.getElementById('caPwd1')?.focus(), 50);
}
function closeCreatorAuthModal(){
  const m = document.getElementById('creatorAuthModal');
  if(m) m.style.display = 'none';
}
async function submitCreatorAuth(kind){
  const p1 = (document.getElementById('caPwd1')?.value || '').trim();
  const msg = document.getElementById('caMsg');
  if(kind === 'setup'){
    const p2 = (document.getElementById('caPwd2')?.value || '').trim();
    if(p1.length < 4){ if(msg) msg.textContent = '密码至少需要 4 位'; return; }
    if(p1 !== p2){ if(msg) msg.textContent = '两次输入的密码不一致'; return; }
    const r = await fetch('/api/creator/setup', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({password: p1})});
    const d = await r.json();
    if(!r.ok || !d.ok){ if(msg) msg.textContent = d.error || '设置失败'; return; }
  }else{
    if(!p1){ if(msg) msg.textContent = '请输入密码'; return; }
    const r = await fetch('/api/creator/unlock', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({password: p1})});
    const d = await r.json();
    if(!r.ok || !d.ok){ if(msg) msg.textContent = d.error || '密码错误'; return; }
  }
  creatorPwdSet = true;
  creatorUnlocked = true;
  closeCreatorAuthModal();
  setViewMode('creator');
  loadAiConfig(); loadResolverConfig(); loadRelay(); loadMcpStatus(); loadStorage(); loadAutostart(); loadCreatorPwdBox(); loadBackupBox();
  loadQueue();
}
async function lockCreatorMode(){
  await fetch('/api/creator/lock', {method:'POST'});
  creatorUnlocked = false;
  setViewMode('client');
}
function loadCreatorPwdBox(){
  const box = document.getElementById('creatorPwdBox');
  if(!box) return;
  box.innerHTML = `
    <p style="margin:2px 0 6px;color:#64748b">进入「🛠️ 创作者工作台」需验证密码（Docker 部署时先验 OTP、再验创作者密码）。</p>
    <div class="set-row">
      <input id="cpOld" type="password" class="set-input" style="flex:1;min-width:160px" placeholder="当前创作者密码">
      <input id="cpNew" type="password" class="set-input" style="flex:1;min-width:160px" placeholder="新密码（至少 4 位）">
      <input id="cpNew2" type="password" class="set-input" style="flex:1;min-width:160px" placeholder="确认新密码">
    </div>
    <div class="set-row">
      <button type="button" class="set-btn primary" onclick="changeCreatorPwd()">修改创作者密码</button>
      <button type="button" class="set-btn" onclick="lockCreatorMode()">立即锁定并返回客户展厅</button>
      <span id="cpMsg" style="font-size:12px;color:#16a34a"></span>
    </div>
  `;
}
async function changeCreatorPwd(){
  const old_password = (document.getElementById('cpOld')?.value || '').trim();
  const new_password = (document.getElementById('cpNew')?.value || '').trim();
  const new2 = (document.getElementById('cpNew2')?.value || '').trim();
  const msg = document.getElementById('cpMsg');
  if(new_password.length < 4){ if(msg){ msg.style.color='#dc2626'; msg.textContent='新密码至少 4 位'; } return; }
  if(new_password !== new2){ if(msg){ msg.style.color='#dc2626'; msg.textContent='两次输入的新密码不一致'; } return; }
  const r = await fetch('/api/creator/change-password', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({old_password, new_password})});
  const d = await r.json();
  if(!r.ok || !d.ok){ if(msg){ msg.style.color='#dc2626'; msg.textContent=d.error || '修改失败'; } return; }
  document.getElementById('cpOld').value = '';
  document.getElementById('cpNew').value = '';
  document.getElementById('cpNew2').value = '';
  if(msg){ msg.style.color='#16a34a'; msg.textContent='创作者密码已更新'; }
}
function closeSettingsModal(){
  const m = document.getElementById('settingsModal');
  if(m) m.style.display = 'none';
}
function escHtml(s){
  return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
async function copyToClipboard(text, okMsg, msgElId){
  const val = String(text ?? '');
  if(!val){
    alert('当前没有可复制的内容');
    return false;
  }
  let copied = false;
  if(window.isSecureContext && navigator.clipboard && navigator.clipboard.writeText){
    try{
      await navigator.clipboard.writeText(val);
      copied = true;
    }catch(_){}
  }
  if(!copied){
    const ta = document.createElement('textarea');
    ta.value = val;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.top = '0';
    ta.style.left = '-9999px';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, val.length);
    try{ copied = document.execCommand('copy'); }catch(_){}
    document.body.removeChild(ta);
  }
  if(copied){
    if(msgElId){
      const el = document.getElementById(msgElId);
      if(el){ el.style.color = '#16a34a'; el.textContent = okMsg || '已复制'; }
    }
    alert(okMsg || '已复制到剪贴板！');
    return true;
  }
  window.prompt('当前浏览器限制自动写入剪贴板，请按 Ctrl+C 复制：', val);
  return false;
}
let aiProviders = [];
async function loadAiConfig(){
  const box = document.getElementById('aiConfigBox');
  const badge = document.getElementById('aiBadge');
  if(!box || !badge) return;
  try{
    const d = await (await fetch('/api/ai-config')).json();
    aiProviders = d.providers || [];
    const ai = d.ai || {};
    const curProv = ai.provider || '';
    if(d.configured){
      badge.textContent = `已启用：${d.active_label}（${d.active_model}）`;
      badge.style.color = '#16a34a';
    }else{
      badge.textContent = '未配置（当前走关键词检索，配置后可智能语义检索与自动拆解）';
      badge.style.color = '#d97706';
    }
    const cnOpts = aiProviders.filter(p=>p.region==='cn').map(p=>`<option value="${p.id}" ${curProv===p.id?'selected':''}>${escHtml(p.label)}</option>`).join('');
    const usOpts = aiProviders.filter(p=>p.region==='us').map(p=>`<option value="${p.id}" ${curProv===p.id?'selected':''}>${escHtml(p.label)}</option>`).join('');
    const localOpts = aiProviders.filter(p=>p.region!=='cn'&&p.region!=='us').map(p=>`<option value="${p.id}" ${curProv===p.id?'selected':''}>${escHtml(p.label)}</option>`).join('');
    const pMode = ai.proxy_mode || 'system';
    const meta = aiProviders.find(p=>p.id===curProv) || {};
    const curBase = ai.base_url || meta.default_base_url || '';
    const curModel = ai.model || meta.default_model || '';
    const presets = meta.preset_models || [];
    box.innerHTML = `
      <div class="set-row">
        <select id="aiProvider" class="set-input" style="flex:1;min-width:220px" onchange="onAiProviderChange()">
          <option value="">请选择 AI 模型厂商（不配也能用关键词检索）</option>
          <optgroup label="🇨🇳 中国国内主流大模型">${cnOpts}</optgroup>
          <optgroup label="🇺🇸 美国主流大模型">${usOpts}</optgroup>
          <optgroup label="💻 本地 / 自定义兼容接口">${localOpts}</optgroup>
        </select>
        <input id="aiApiKey" type="password" class="set-input" style="flex:1;min-width:200px" value="${escHtml(ai.api_key||'')}" placeholder="填写 API Key（本地 Ollama 可留空）">
      </div>
      <div class="set-row">
        <input id="aiBaseUrl" class="set-input" style="flex:1;min-width:220px" value="${escHtml(curBase)}" placeholder="API Base URL（选厂商后自动填充，可改中转地址）">
        <input id="aiModel" class="set-input" list="aiFetchedModels" style="flex:1;min-width:180px" value="${escHtml(curModel)}" placeholder="模型名称（可点右侧拉取）">
        <datalist id="aiFetchedModels">${presets.map(m=>`<option value="${escHtml(m)}">`).join('')}</datalist>
        <button type="button" class="set-btn" onclick="fetchAiModels()">拉取可用模型</button>
      </div>
      <div id="aiModelChips" class="set-row" style="margin-top:2px">
        ${presets.map(m=>`<button type="button" class="set-btn" onclick="pickAiModel('${m.replace(/'/g,"\\'")}')">${escHtml(m)}</button>`).join('')}
      </div>
      <div class="set-row" style="background:#f8fafc;padding:8px 10px;border-radius:8px;border:1px solid #e2e8f0">
        <span style="font-size:12px;font-weight:700;color:#334155">网络代理：</span>
        <label style="font-size:12px"><input type="radio" name="aiProxyMode" value="system" ${pMode==='system'?'checked':''} onchange="onAiProxyModeChange('system')"> 跟随系统代理</label>
        <label style="font-size:12px"><input type="radio" name="aiProxyMode" value="none" ${pMode==='none'?'checked':''} onchange="onAiProxyModeChange('none')"> 不使用代理（直连）</label>
        <label style="font-size:12px"><input type="radio" name="aiProxyMode" value="custom" ${pMode==='custom'?'checked':''} onchange="onAiProxyModeChange('custom')"> 自定义代理</label>
        <input id="aiProxyUrl" class="set-input" style="flex:1;min-width:200px;display:${pMode==='custom'?'':'none'}" value="${escHtml(ai.proxy_url||'')}" placeholder="如 http://127.0.0.1:7890 或 socks5h://127.0.0.1:10808">
      </div>
      <div id="aiProxyTip" style="font-size:12px;color:#64748b">${renderAiProviderTip(meta)}</div>
      <div class="set-row">
        <button type="button" class="set-btn" onclick="testAiConfig()">测试连接</button>
        <button type="button" class="set-btn primary" onclick="saveAiConfig()">保存 AI 配置</button>
        <span id="aiMsg" style="font-size:12px;color:#16a34a"></span>
      </div>
    `;
  }catch(e){}
}
function onAiProviderChange(){
  const pid = document.getElementById('aiProvider')?.value || '';
  const meta = aiProviders.find(p=>p.id===pid);
  if(!meta) return;
  const baseEl = document.getElementById('aiBaseUrl');
  const modelEl = document.getElementById('aiModel');
  const dl = document.getElementById('aiFetchedModels');
  const chips = document.getElementById('aiModelChips');
  const tip = document.getElementById('aiProxyTip');
  if(baseEl) baseEl.value = meta.default_base_url || '';
  if(modelEl) modelEl.value = meta.default_model || '';
  const presets = meta.preset_models || [];
  if(dl) dl.innerHTML = presets.map(m=>`<option value="${escHtml(m)}">`).join('');
  if(chips) chips.innerHTML = presets.map(m=>`<button type="button" class="set-btn" onclick="pickAiModel('${m.replace(/'/g,"\\'")}')">${escHtml(m)}</button>`).join('');
  if(tip) tip.innerHTML = renderAiProviderTip(meta);
}
function renderAiProviderTip(meta){
  const parts = [];
  if(meta && meta.console_url){
    parts.push(`控制台 / 获取 API Key：<a href="${escHtml(meta.console_url)}" target="_blank" rel="noopener">${escHtml(meta.console_url)}</a>`);
  }
  if(meta && meta.needs_proxy_hint){
    parts.push('提示：访问美国官方接口在国内网络环境下建议配置可用代理或填写中转 Base URL。');
  }
  return parts.join(' ｜ ');
}
function onAiProxyModeChange(mode){
  const el = document.getElementById('aiProxyUrl');
  if(el) el.style.display = mode==='custom' ? '' : 'none';
}
function pickAiModel(m){
  const el = document.getElementById('aiModel');
  if(el) el.value = m;
}
function collectAiPayload(){
  const proxy_mode = document.querySelector('input[name="aiProxyMode"]:checked')?.value || 'system';
  return {
    provider: document.getElementById('aiProvider')?.value || '',
    api_key: (document.getElementById('aiApiKey')?.value || '').trim(),
    base_url: (document.getElementById('aiBaseUrl')?.value || '').trim(),
    model: (document.getElementById('aiModel')?.value || '').trim(),
    proxy_mode,
    proxy_url: (document.getElementById('aiProxyUrl')?.value || '').trim(),
  };
}
async function fetchAiModels(){
  const msg = document.getElementById('aiMsg');
  if(msg){ msg.style.color = '#64748b'; msg.textContent = '正在拉取可用模型…'; }
  const r = await fetch('/api/ai-config/models', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(collectAiPayload())});
  const d = await r.json();
  if(!d.ok){
    if(msg){ msg.style.color = '#dc2626'; msg.textContent = d.error || '拉取失败'; }
    return;
  }
  const models = d.models || [];
  const dl = document.getElementById('aiFetchedModels');
  const chips = document.getElementById('aiModelChips');
  if(dl) dl.innerHTML = models.map(m=>`<option value="${escHtml(m)}">`).join('');
  if(chips) chips.innerHTML = models.slice(0, 24).map(m=>`<button type="button" class="set-btn" onclick="pickAiModel('${m.replace(/'/g,"\\'")}')">${escHtml(m)}</button>`).join('') + (models.length>24 ? `<span style="font-size:12px;color:#64748b">等共 ${models.length} 个（输入框下拉可选）</span>` : '');
  const modelEl = document.getElementById('aiModel');
  if(modelEl && !modelEl.value && models.length) modelEl.value = models[0];
  if(msg){ msg.style.color = '#16a34a'; msg.textContent = `已拉取 ${models.length} 个模型${d.note ? '（'+d.note+'）' : ''}`; }
}
async function testAiConfig(){
  const msg = document.getElementById('aiMsg');
  if(msg){ msg.style.color = '#64748b'; msg.textContent = '正在测试连接…'; }
  const r = await fetch('/api/ai-config/test', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(collectAiPayload())});
  const d = await r.json();
  if(d.ok){
    if(msg){ msg.style.color = '#16a34a'; msg.textContent = `连接成功（${d.latency_ms}ms）：${d.reply}`; }
  }else{
    if(msg){ msg.style.color = '#dc2626'; msg.textContent = `测试失败（${d.latency_ms||0}ms）：${d.error || '未知错误'}`; }
  }
}
async function saveAiConfig(){
  const msg = document.getElementById('aiMsg');
  if(msg){ msg.style.color = '#64748b'; msg.textContent = '正在保存…'; }
  const r = await fetch('/api/ai-config', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(collectAiPayload())});
  const d = await r.json();
  if(!r.ok || !d.ok){
    if(msg){ msg.style.color = '#dc2626'; msg.textContent = '保存失败'; }
    return;
  }
  await loadAiConfig();
  const msg2 = document.getElementById('aiMsg');
  if(msg2){ msg2.style.color = '#16a34a'; msg2.textContent = 'AI 配置已保存并生效'; }
}
async function loadResolverConfig(){
  const box = document.getElementById('resolverBox');
  const badge = document.getElementById('resolverBadge');
  if(!box || !badge) return;
  try{
    const d = await (await fetch('/api/resolver-config')).json();
    const res = d.resolver || {};
    const scope = res.download_proxy_scope || 'foreign_only';
    badge.textContent = `yt-dlp：${d.ytdlp_available?'已就绪':'未安装'} ｜ Cobalt：${d.cobalt_configured?'已配置':'未配置'} ｜ 国外代理：${d.download_proxy_configured?'已配置':'未配置'}`;
    badge.style.color = (d.ytdlp_available || d.cobalt_configured || d.tikhub_configured) ? '#16a34a' : '#d97706';
    box.innerHTML = `
      <p style="margin:2px 0 6px;color:#64748b">支持对接局域网 J4125 上的 Cobalt 实例与代理：调用 J4125 Cobalt 与国内平台直连，下载国外视频（X / YouTube / TikTok 等）自动走 J4125 代理。</p>
      <div class="set-row">
        <input id="resCobalt" class="set-input" style="flex:1;min-width:220px" value="${escHtml(res.cobalt_api_url||'')}" placeholder="J4125 Cobalt 地址，如 http://192.168.1.x:9000">
        <input id="resTikhub" type="password" class="set-input" style="flex:1;min-width:190px" value="${escHtml(res.tikhub_api_key||'')}" placeholder="TikHub API Key（可选）">
      </div>
      <div class="set-row">
        <input id="resProxy" class="set-input" style="flex:1;min-width:220px" value="${escHtml(res.download_proxy||'')}" placeholder="J4125 国外视频下载代理，如 http://192.168.1.x:7890 或 socks5h://192.168.1.x:7891">
        <select id="resProxyScope" class="set-input" style="width:auto;min-width:190px">
          <option value="foreign_only" ${scope==='foreign_only'?'selected':''}>仅国外平台走代理（国内直连）</option>
          <option value="all" ${scope==='all'?'selected':''}>全部外网下载走代理</option>
          <option value="none" ${scope==='none'?'selected':''}>不使用下载代理</option>
        </select>
      </div>
      <div class="set-row">
        <input id="resCookies" class="set-input" style="flex:1;min-width:220px" value="${escHtml(res.ytdlp_cookies_file||'')}" placeholder="yt-dlp cookies.txt 路径（可选）">
        <button type="button" class="set-btn" onclick="testResolverConfig()">测试 Cobalt / 代理</button>
        <button type="button" class="set-btn primary" onclick="saveResolverConfig()">保存解析配置</button>
        <span id="resMsg" style="font-size:12px;color:#16a34a"></span>
      </div>
    `;
  }catch(e){}
}
function collectResolverPayload(){
  return {
    tikhub_api_key: (document.getElementById('resTikhub')?.value || '').trim(),
    cobalt_api_url: (document.getElementById('resCobalt')?.value || '').trim(),
    download_proxy: (document.getElementById('resProxy')?.value || '').trim(),
    download_proxy_scope: document.getElementById('resProxyScope')?.value || 'foreign_only',
    ytdlp_cookies_file: (document.getElementById('resCookies')?.value || '').trim(),
  };
}
async function testResolverConfig(){
  const msg = document.getElementById('resMsg');
  if(msg){ msg.style.color = '#64748b'; msg.textContent = '正在测试 J4125 Cobalt 与代理…'; }
  const r = await fetch('/api/resolver-config/test', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(collectResolverPayload())});
  const d = await r.json();
  if(msg){
    const parts = [];
    if(d.cobalt) parts.push(d.cobalt.message);
    if(d.proxy) parts.push(d.proxy.message);
    if(d.error) parts.push(d.error);
    msg.style.color = d.ok ? '#16a34a' : '#dc2626';
    msg.textContent = parts.join(' ｜ ') || (d.ok ? '测试通过' : '测试失败');
  }
}
async function saveResolverConfig(){
  const r = await fetch('/api/resolver-config', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(collectResolverPayload())});
  const d = await r.json();
  if(!r.ok || !d.ok){ alert('保存失败'); return; }
  await loadResolverConfig();
  const msg2 = document.getElementById('resMsg');
  if(msg2) msg2.textContent = '已保存解析与代理配置';
}
async function loadRelay(refresh=false){
  try{
    const r = await fetch('/api/relay' + (refresh ? '?refresh=true' : ''));
    const d = await r.json();
    relayInfo = d;
    const badge = document.getElementById('relayBadge');
    const box = document.getElementById('relayBox');
    if(!badge || !box) return;

    let mode = d.active_mode || 'auto';
    if(mode === 'auto'){
      if(d.provider === 'ddns-go') mode = 'ddns';
      else if(d.cloudflare_url) mode = 'cloudflare';
      else mode = 'none';
    }
    if(d.detected && d.public_url){
      badge.textContent = `当前启用（${mode==='cloudflare'?'Cloudflare Tunnel':mode==='ddns'?'DDNS-go':(d.provider||'外网')}）：` + d.public_url;
      badge.style.color = '#16a34a';
    }else{
      badge.textContent = '仅本机访问（' + (d.local_url||'') + '）';
      badge.style.color = '#d97706';
    }
    const ddnsChips = (d.ddns_candidates || []).map(c =>
      `<button type="button" class="set-btn" onclick="pickDdnsDomain('${(c.url||'').replace(/'/g,"\\'")}')">使用：${escHtml(c.url)}</button>`
    ).join('');
    const cfgJson = JSON.stringify(d.mcp_client_config || {}, null, 2);
    const ma = d.mcp_auth || {};
    const mcpReq = ma.require_auth !== false;
    const mcpTok = ma.token || '';
    box.innerHTML = `
      <div style="display:flex;flex-direction:column;gap:8px;margin-bottom:8px">
        <label style="display:flex;align-items:center;gap:8px;padding:8px 10px;border:1px solid ${mode==='cloudflare'?'#2563eb':'#e2e8f0'};border-radius:10px;background:${mode==='cloudflare'?'#eff6ff':'#fff'};cursor:pointer">
          <input type="radio" name="relayMode" value="cloudflare" ${mode==='cloudflare'?'checked':''} onchange="onRelayModeChange('cloudflare')">
          <span style="min-width:128px;font-weight:700">Cloudflare Tunnel</span>
          <input id="cfDomainInput" class="set-input" style="flex:1" value="${escHtml(d.cloudflare_url||'')}" placeholder="手动填写隧道域名，如 https://linggan.example.com" onclick="event.stopPropagation()">
        </label>
        <div style="padding:8px 10px;border:1px solid ${mode==='ddns'?'#2563eb':'#e2e8f0'};border-radius:10px;background:${mode==='ddns'?'#eff6ff':'#fff'}">
          <label style="display:flex;align-items:center;gap:8px;cursor:pointer">
            <input type="radio" name="relayMode" value="ddns" ${mode==='ddns'?'checked':''} onchange="onRelayModeChange('ddns')">
            <span style="min-width:128px;font-weight:700">DDNS-go</span>
            <input id="ddnsDomainInput" class="set-input" style="flex:1" value="${escHtml(d.ddns_url||d.ddns_suggested_url||'')}" placeholder="自动检测本机 DDNS-go 域名，支持修改协议和端口" onclick="event.stopPropagation()">
          </label>
          ${ddnsChips ? `<div class="set-row" style="margin:6px 0 0 24px"><span style="color:#64748b;font-size:12px">检测到 DDNS-go 域名（点选填充并可改端口）：</span>${ddnsChips}</div>` : '<div style="margin:4px 0 0 24px;font-size:12px;color:#64748b">未检测到 .ddns_go_config.yaml，也可手动填写</div>'}
        </div>
        <label style="display:flex;align-items:center;gap:8px;padding:8px 10px;border:1px solid ${mode==='none'?'#2563eb':'#e2e8f0'};border-radius:10px;background:${mode==='none'?'#eff6ff':'#fff'};cursor:pointer">
          <input type="radio" name="relayMode" value="none" ${mode==='none'?'checked':''} onchange="onRelayModeChange('none')">
          <span style="font-weight:700">仅本机访问（不启用外网域名，MCP 使用 ${escHtml(d.local_url||'')}）</span>
        </label>
      </div>
      <div class="set-row">
        <button type="button" class="set-btn primary" onclick="saveRelaySettings()">保存并应用到 MCP 配置</button>
        <button type="button" class="set-btn" onclick="loadRelay(true)">重新检测 DDNS-go</button>
        <span id="relaySaveMsg" style="font-size:12px;color:#16a34a"></span>
      </div>
      <p style="margin:6px 0 4px"><b>当前 MCP 地址 (Streamable HTTP)：</b><code>${escHtml(d.mcp_url || '')}</code>
        <button type="button" class="set-btn" onclick="copyMcpUrl()">复制</button>
      </p>
      <div style="margin:6px 0;padding:8px 10px;border:1px solid ${mcpReq?'#bbf7d0':'#fecaca'};background:${mcpReq?'#f0fdf4':'#fef2f2'};border-radius:8px">
        <label style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;font-weight:600">
          <input type="checkbox" ${mcpReq?'checked':''} onchange="toggleMcpAuth(this.checked)">
          启用 <code>/mcp</code> 接入守门（推荐开启，必须携带 Bearer Token 才允许智能体访问）
        </label>
        <div class="set-row" style="margin-top:6px">
          <span><b>MCP 接入密钥：</b><code>${escHtml(mcpTok)}</code></span>
          <button type="button" class="set-btn" onclick="copyMcpToken()">复制密钥</button>
          <button type="button" class="set-btn" onclick="regenMcpToken()">重新生成</button>
        </div>
      </div>
      <p style="margin:4px 0"><b>REST API 基地址：</b><code>${escHtml(d.api_base_url || '')}</code> ｜ <b>静态资源前缀：</b><code>${escHtml(d.files_base_url || '')}</code></p>
      <p style="margin:4px 0;color:#64748b">${escHtml((d.auth && d.auth.mcp_note) || '')}</p>
      <pre style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px;overflow:auto;margin:6px 0">${escHtml(cfgJson)}</pre>
      <div class="set-row">
        <button type="button" class="set-btn primary" onclick="copyRelayConfig()">复制远程 MCP 客户端配置</button>
        <span id="relayCopyMsg" style="font-size:12px;color:#16a34a"></span>
      </div>
    `;
  }catch(e){}
}
function pickDdnsDomain(url){
  const el = document.getElementById('ddnsDomainInput');
  if(el){ el.value = url; }
  const r = document.querySelector('input[name="relayMode"][value="ddns"]');
  if(r){ r.checked = true; }
  saveRelaySettings();
}
function onRelayModeChange(mode){
  const cfVal = (document.getElementById('cfDomainInput')?.value || '').trim();
  const ddnsVal = (document.getElementById('ddnsDomainInput')?.value || '').trim();
  if(mode === 'none' || (mode === 'cloudflare' && cfVal) || (mode === 'ddns' && ddnsVal)){
    saveRelaySettings(mode);
  }
}
async function saveRelaySettings(forceMode){
  const checked = document.querySelector('input[name="relayMode"]:checked')?.value;
  const active_mode = forceMode || checked || 'none';
  const cloudflare_url = (document.getElementById('cfDomainInput')?.value || '').trim();
  const ddns_url = (document.getElementById('ddnsDomainInput')?.value || '').trim();
  if(active_mode === 'cloudflare' && !cloudflare_url){
    alert('请先填写 Cloudflare Tunnel 域名'); return;
  }
  if(active_mode === 'ddns' && !ddns_url){
    alert('请先填写或选择 DDNS-go 域名'); return;
  }
  const r = await fetch('/api/relay', {
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({active_mode, cloudflare_url, ddns_url}),
  });
  const d = await r.json();
  if(!r.ok || !d.ok){ alert('保存失败：' + (d.error || r.status)); return; }
  await loadRelay(true);
  const msg = document.getElementById('relaySaveMsg');
  if(msg) msg.textContent = '已切换并应用到 MCP 与 API 配置';
}
function copyMcpUrl(){
  copyToClipboard(relayInfo?.mcp_url || '', '已复制 MCP 地址', 'relayCopyMsg');
}
function copyMcpToken(){
  copyToClipboard((relayInfo?.mcp_auth && relayInfo.mcp_auth.token) || '', '已复制 MCP 接入密钥', 'relayCopyMsg');
}
function copyRelayConfig(){
  if(!relayInfo){
    alert('配置还在加载中，请稍后再试');
    return;
  }
  copyToClipboard(JSON.stringify(relayInfo.mcp_client_config || {}, null, 2), '已复制远程 MCP 客户端配置', 'relayCopyMsg');
}
async function toggleMcpAuth(requireAuth){
  const r = await fetch('/api/mcp-auth', {
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({require_auth: !!requireAuth}),
  });
  const d = await r.json();
  if(!r.ok || !d.ok){ alert('切换失败：' + (d.error || r.status)); return; }
  await loadRelay(true);
  await loadMcpStatus();
}
async function regenMcpToken(){
  if(!confirm('重新生成后，已配置的远程智能体（如 Muse.ai）需要同步更新 Token，确定吗？')) return;
  const r = await fetch('/api/mcp-auth', {
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({regenerate: true}),
  });
  const d = await r.json();
  if(!r.ok || !d.ok){ alert('重置失败：' + (d.error || r.status)); return; }
  await loadRelay(true);
  await loadMcpStatus();
}
async function loadMcpStatus(){
  const badge = document.getElementById('mcpStatusBadge');
  const box = document.getElementById('mcpStatusBox');
  if(!badge || !box) return;
  try{
    const r = await fetch('/api/mcp-status?limit=50');
    const d = await r.json();
    if(!r.ok || !d.ok){
      badge.textContent = '需先解锁创作者工作台';
      return;
    }
    badge.textContent = `最近活跃 ${d.active_agents||0} / 累计 ${d.total_agents||0} 个智能体 · 调用 ${d.total_calls||0} 次 · 守门${d.require_auth?'已开启':'已关闭'}`;
    badge.style.color = (d.active_agents||0) > 0 ? '#16a34a' : '#64748b';
    const agentsHtml = (d.agents || []).length ? d.agents.map(a => `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 10px;border:1px solid #e2e8f0;border-radius:8px;background:${a.online?'#f0fdf4':'#f8fafc'}">
        <div>
          <span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${a.online?'#16a34a':'#94a3b8'};margin-right:6px"></span>
          <b>${escHtml(a.agent||'unknown')}</b>
          <span style="font-size:12px;color:#64748b;margin-left:6px">${escHtml(a.ip||'-')} · ${escHtml(a.transport||'http')}</span>
        </div>
        <div style="font-size:12px;color:#475569">
          最近：<code>${escHtml(a.last_tool || a.last_method || '-')}</code>
          （成功 ${a.ok_count||0} / 异常 ${a.error_count||0} · ${escHtml((a.last_seen||'').replace('T',' ').slice(0,19))}）
        </div>
      </div>
    `).join('') : '<div style="color:#64748b">暂无智能体连接记录（智能体调用 /mcp 后会自动出现在这里）</div>';
    const logsHtml = (d.recent_logs || []).slice(0, 20).map(l => {
      const stColor = l.status==='ok' ? '#16a34a' : (l.status==='unauthorized' ? '#d97706' : '#dc2626');
      return `<tr>
        <td style="padding:4px 6px;border-bottom:1px solid #f1f5f9;white-space:nowrap">${escHtml((l.ts||'').replace('T',' ').slice(5,19))}</td>
        <td style="padding:4px 6px;border-bottom:1px solid #f1f5f9">${escHtml(l.agent||'-')}<div style="font-size:11px;color:#94a3b8">${escHtml(l.ip||'-')}</div></td>
        <td style="padding:4px 6px;border-bottom:1px solid #f1f5f9"><code>${escHtml(l.tool || l.method || '-')}</code></td>
        <td style="padding:4px 6px;border-bottom:1px solid #f1f5f9;max-width:220px;word-break:break-all;font-size:12px;color:#475569">${escHtml(l.args_summary || l.detail || '-')}</td>
        <td style="padding:4px 6px;border-bottom:1px solid #f1f5f9;color:${stColor};font-weight:600;white-space:nowrap">${escHtml(l.status||'-')} (${l.duration_ms||0}ms)</td>
      </tr>`;
    }).join('');
    box.innerHTML = `
      <div class="set-row" style="margin-bottom:8px">
        <button type="button" class="set-btn" onclick="loadMcpStatus()">刷新状态</button>
        <button type="button" class="set-btn" onclick="clearMcpStatus()">清空操作日志</button>
      </div>
      <div style="display:flex;flex-direction:column;gap:6px;margin-bottom:10px">${agentsHtml}</div>
      ${logsHtml ? `<div style="max-height:220px;overflow:auto;border:1px solid #e2e8f0;border-radius:8px"><table style="width:100%;border-collapse:collapse;font-size:12px"><thead><tr style="background:#f8fafc;text-align:left"><th style="padding:5px 6px">时间</th><th style="padding:5px 6px">智能体 / IP</th><th style="padding:5px 6px">方法 / 工具</th><th style="padding:5px 6px">参数摘要</th><th style="padding:5px 6px">状态</th></tr></thead><tbody>${logsHtml}</tbody></table></div>` : ''}
    `;
  }catch(e){}
}
async function clearMcpStatus(){
  if(!confirm('确认清空 MCP 连接统计与操作日志？')) return;
  await fetch('/api/mcp-status', {method:'DELETE'});
  await loadMcpStatus();
}
function loadBackupBox(){
  const box = document.getElementById('backupBox');
  if(!box) return;
  box.innerHTML = `
    <p style="margin:2px 0 8px;color:#64748b">仅备份系统配置（AI 模型与代理、视频解析、DDNS/隧道域名、存储目录、MCP 密钥、创作者密码与分类词表），不含素材文件。重装后只要原数据目录完整，导入该配置包即可自动恢复并重建素材索引。</p>
    <div class="set-row">
      <button type="button" class="set-btn primary" onclick="exportConfigBackup()">导出系统配置备份 (.json)</button>
      <input id="backupRestoreFile" type="file" accept=".json,application/json" style="font-size:12px">
      <button type="button" class="set-btn" onclick="restoreConfigBackup()">导入备份并恢复服务</button>
      <span id="backupMsg" style="font-size:12px;color:#16a34a"></span>
    </div>
  `;
}
function exportConfigBackup(){
  window.location.href = '/api/config/backup';
}
async function restoreConfigBackup(){
  const inp = document.getElementById('backupRestoreFile');
  const msg = document.getElementById('backupMsg');
  const file = inp && inp.files && inp.files[0];
  if(!file){ alert('请先选择导出的配置备份 .json 文件'); return; }
  if(msg){ msg.style.color = '#64748b'; msg.textContent = '正在恢复配置并重建索引…'; }
  const fd = new FormData();
  fd.append('file', file);
  const r = await fetch('/api/config/restore', {method:'POST', body:fd});
  const d = await r.json();
  if(!r.ok || !d.ok){
    if(msg){ msg.style.color = '#dc2626'; msg.textContent = '恢复失败：' + (d.error || r.status); }
    return;
  }
  if(msg){ msg.style.color = '#16a34a'; msg.textContent = `恢复成功，已重建 ${d.rebuilt||0} 条素材索引`; }
  loadAiConfig(); loadResolverConfig(); loadRelay(true); loadMcpStatus(); loadStorage(); load();
}
async function loadStorage(){
  const box = document.getElementById('storageBox');
  if(!box) return;
  try{
    const d = await (await fetch('/api/storage')).json();
    const st = d.storage || {};
    const mode = st.mode || 'local';
    box.innerHTML = `
      <p style="margin:4px 0;color:#475569">当前生效目录：<code>${escHtml(d.active_data_dir || '')}</code></p>
      <div class="set-row">
        <label style="font-size:12px;color:#475569">存储方式：</label>
        <select id="stMode" class="set-input" style="width:auto;min-width:210px" onchange="toggleStorageFields()">
          <option value="local" ${mode==='local'?'selected':''}>本地自定义目录</option>
          <option value="smb" ${mode==='smb'?'selected':''}>SMB 网络共享（UNC / 映射盘符）</option>
          <option value="nfs" ${mode==='nfs'?'selected':''}>NFS 挂载目录</option>
          <option value="webdav" ${mode==='webdav'?'selected':''}>本地目录 + WebDAV 远程同步</option>
        </select>
      </div>
      <div id="stLocalRow" class="set-row">
        <input id="stDataDir" class="set-input" value="${escHtml(st.data_dir||'')}" placeholder="自定义数据目录（留空则用默认 ./data，如 D:\\灵感数据）">
      </div>
      <div id="stSmbRow" style="display:none">
        <div class="set-row"><input id="stSmbShare" class="set-input" value="${escHtml(st.smb_share||'')}" placeholder="SMB 共享路径，如 \\\\192.168.1.10\\share\\linggan 或 Z:\\linggan"></div>
        <div class="set-row">
          <input id="stSmbUser" class="set-input" style="flex:1" value="${escHtml(st.smb_username||'')}" placeholder="SMB 用户名（可选，Windows 无密码共享可留空）">
          <input id="stSmbPass" type="password" class="set-input" style="flex:1" value="${escHtml(st.smb_password||'')}" placeholder="SMB 密码（可选）">
        </div>
      </div>
      <div id="stNfsRow" style="display:none">
        <div class="set-row"><input id="stNfsPath" class="set-input" value="${escHtml(st.nfs_mount_path||'')}" placeholder="已挂载的 NFS 目录路径，如 Z:\\linggan 或 /mnt/nfs/linggan"></div>
      </div>
      <div id="stWebdavRow" style="display:none">
        <div class="set-row"><input id="stDavUrl" class="set-input" value="${escHtml(st.webdav_url||'')}" placeholder="WebDAV 地址，如 https://nas.example.com:5006/linggan"></div>
        <div class="set-row">
          <input id="stDavUser" class="set-input" style="flex:1" value="${escHtml(st.webdav_username||'')}" placeholder="WebDAV 用户名">
          <input id="stDavPass" type="password" class="set-input" style="flex:1" value="${escHtml(st.webdav_password||'')}" placeholder="WebDAV 密码">
        </div>
        <div class="set-row">
          <label style="font-size:12px;display:flex;align-items:center;gap:6px">
            <input type="checkbox" id="stDavAuto" ${st.webdav_auto_sync?'checked':''}> 新入库素材自动同步到 WebDAV
          </label>
        </div>
      </div>
      <div class="set-row">
        <button type="button" class="set-btn" onclick="testStorage()">测试连接/读写</button>
        <button type="button" class="set-btn primary" onclick="saveStorage()">保存并应用目录</button>
        <button type="button" id="stSyncBtn" class="set-btn" style="display:none" onclick="syncStorageNow()">立即上传到 WebDAV</button>
        <button type="button" id="stPullBtn" class="set-btn" style="display:none" onclick="pullStorageNow()">从 WebDAV 拉取恢复</button>
        <span id="stMsg" style="font-size:12px;color:#16a34a"></span>
      </div>
    `;
    toggleStorageFields();
  }catch(e){}
}
function toggleStorageFields(){
  const m = document.getElementById('stMode')?.value || 'local';
  const show = (id, on) => { const el = document.getElementById(id); if(el) el.style.display = on ? '' : 'none'; };
  show('stLocalRow', m==='local' || m==='webdav');
  show('stSmbRow', m==='smb');
  show('stNfsRow', m==='nfs');
  show('stWebdavRow', m==='webdav');
  show('stSyncBtn', m==='webdav');
  show('stPullBtn', m==='webdav');
}
function collectStoragePayload(){
  return {
    mode: document.getElementById('stMode')?.value || 'local',
    data_dir: (document.getElementById('stDataDir')?.value || '').trim(),
    smb_share: (document.getElementById('stSmbShare')?.value || '').trim(),
    smb_username: (document.getElementById('stSmbUser')?.value || '').trim(),
    smb_password: document.getElementById('stSmbPass')?.value || '',
    nfs_mount_path: (document.getElementById('stNfsPath')?.value || '').trim(),
    webdav_url: (document.getElementById('stDavUrl')?.value || '').trim(),
    webdav_username: (document.getElementById('stDavUser')?.value || '').trim(),
    webdav_password: document.getElementById('stDavPass')?.value || '',
    webdav_auto_sync: !!document.getElementById('stDavAuto')?.checked,
  };
}
async function testStorage(){
  const msg = document.getElementById('stMsg');
  if(msg){ msg.style.color = '#64748b'; msg.textContent = '正在测试…'; }
  const r = await fetch('/api/storage/test', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(collectStoragePayload())});
  const d = await r.json();
  if(msg){ msg.style.color = d.ok ? '#16a34a' : '#dc2626'; msg.textContent = d.ok ? (d.message || '测试成功') : ('失败：' + (d.error || r.status)); }
}
async function saveStorage(){
  const msg = document.getElementById('stMsg');
  if(msg){ msg.style.color = '#64748b'; msg.textContent = '正在保存并切换…'; }
  const r = await fetch('/api/storage', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(collectStoragePayload())});
  const d = await r.json();
  if(!r.ok || !d.ok){
    if(msg){ msg.style.color = '#dc2626'; msg.textContent = '失败：' + (d.error || r.status); }
    return;
  }
  await loadStorage();
  const msg2 = document.getElementById('stMsg');
  if(msg2){ msg2.style.color = '#16a34a'; msg2.textContent = '已保存并切换数据目录'; }
  load();
}
async function syncStorageNow(){
  const msg = document.getElementById('stMsg');
  if(msg){ msg.style.color = '#64748b'; msg.textContent = '正在上传到 WebDAV…'; }
  const r = await fetch('/api/storage/sync', {method:'POST'});
  const d = await r.json();
  if(msg){ msg.style.color = d.ok ? '#16a34a' : '#dc2626'; msg.textContent = d.ok ? `已同步 ${d.uploaded||0} 个文件` : ('同步失败：'+(d.error||r.status)); }
}
async function pullStorageNow(){
  const msg = document.getElementById('stMsg');
  if(msg){ msg.style.color = '#64748b'; msg.textContent = '正在从 WebDAV 拉取…'; }
  const r = await fetch('/api/storage/pull', {method:'POST'});
  const d = await r.json();
  if(msg){ msg.style.color = d.ok ? '#16a34a' : '#dc2626'; msg.textContent = d.ok ? `已拉取 ${d.downloaded||0} 个文件，重建索引 ${d.rebuilt||0} 条` : ('拉取失败：'+(d.error||r.status)); }
  if(d.ok) load();
}
async function loadAutostart(){
  const box = document.getElementById('autostartBox');
  if(!box) return;
  try{
    const d = await (await fetch('/api/autostart')).json();
    if(!d.supported){
      box.innerHTML = '<span style="color:#64748b">🚀 开机自启：仅 Windows 本地运行支持（当前为容器/非 Windows 环境）</span>';
      return;
    }
    box.innerHTML = `<b>🚀 Windows 开机自启（启动后自动最小化到任务栏）：</b>
      <span style="color:${d.enabled?'#16a34a':'#64748b'};font-weight:600">${d.enabled?'已开启':'未开启'}</span>
      <button type="button" onclick="toggleAutostart(${!d.enabled})" style="margin-left:8px;padding:3px 10px;border-radius:6px;border:1px solid #cbd5e1;cursor:pointer">${d.enabled?'关闭开机自启':'开启开机自启'}</button>
      <div style="font-size:12px;color:#64748b;margin-top:4px">启动项路径：<code>${d.vbs_path||''}</code></div>`;
  }catch(e){}
}
async function toggleAutostart(enable){
  const r = await fetch('/api/autostart',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:enable})});
  const d = await r.json();
  if(!d.ok){ alert('操作失败：'+(d.error||r.status)); return; }
  loadAutostart();
}
async function checkAuth(){
  try{
    const s = await (await fetch('/api/auth/status')).json();
    authMode = s.auth_mode || 'none';
    const otpSec = document.getElementById('otpSettingsSection');
    if(otpSec) otpSec.style.display = authMode==='otp' ? '' : 'none';
    const rebindBtn = document.getElementById('rebindBtn');
    if(rebindBtn) rebindBtn.style.display = authMode==='otp' ? '' : 'none';
    if(authMode !== 'otp') return true;
    if(!s.bound){ showBind(); return false; }
    if(!s.authed){ showLogin(); return false; }
    return true;
  }catch(e){ return true; }
}
function showAuth(title, html){
  document.getElementById('authBox').style.display='block';
  document.getElementById('mainBox').style.display='none';
  const fab = document.getElementById('cartFab');
  if(fab) fab.style.display='none';
  document.getElementById('authTitle').textContent=title;
  document.getElementById('authBody').innerHTML=html;
}
function showLogin(){
  showAuth('🔐 登录', `<p>Docker 部署需要 OTP 登录。打开手机验证器 App，看 6 位数输进来。</p>
    <input id="loginCode" placeholder="6 位验证码" maxlength="6" style="font-size:20px;width:160px">
    <button class="primary" onclick="doLogin()">登录</button> <span id="authMsg"></span>
    <p>还没绑定？先点下面扫码绑定（第一次用）。<button onclick="showBind()">去扫码绑定</button></p>`);
}
async function doLogin(){
  const code=document.getElementById('loginCode').value.trim();
  const r=await fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code})});
  const d=await r.json();
  if(!d.ok){ document.getElementById('authMsg').textContent='失败：'+(d.error||r.status); return; }
  location.reload();
}
async function showBind(){
  const r=await fetch('/api/auth/setup',{method:'POST'});
  const d=await r.json();
  if(!d.ok){ showAuth('🔐 绑定', `<p>失败：${d.error||''}</p>`); return; }
  showAuth('📱 第一次用：扫码绑定 OTP', `<p>用手机验证器 App（Google / 微软验证器都行）扫下面二维码，扫完输 6 位数确认。</p>
    ${d.qr?`<img src="${d.qr}" style="width:220px;height:220px">`:'<p>二维码生成不了，手动输密钥：</p>'}
    <p>密钥：<code>${d.secret}</code>（也可手动输进验证器 App）</p>
    <input id="bindCode" placeholder="6 位验证码" maxlength="6" style="font-size:20px;width:160px">
    <button class="primary" onclick="doBind()">确认绑定</button> <span id="authMsg"></span>`);
}
async function doBind(){
  const code=document.getElementById('bindCode').value.trim();
  const r=await fetch('/api/auth/bind',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code})});
  const d=await r.json();
  if(!d.ok){ document.getElementById('authMsg').textContent='失败：'+(d.error||r.status); return; }
  alert('绑定成功，以后登录都要输 OTP'); location.reload();
}
async function startRebind(){
  const r=await fetch('/api/auth/setup',{method:'POST'});
  const d=await r.json();
  if(!d.ok){ document.getElementById('rebindMsg').textContent='失败：'+(d.error||'请先登录'); return; }
  document.getElementById('rebindBody').innerHTML=`<p>扫新码，输新码确认。确认通过后旧码立即作废。</p>
    ${d.qr?`<img src="${d.qr}" style="width:200px;height:200px">`:''}<p>新密钥：<code>${d.secret}</code></p>
    <input id="rebindCode" placeholder="新 OTP 的 6 位数" maxlength="6"><button onclick="doRebind()">确认换绑</button> <span id="rebindMsg2"></span>`;
}
async function doRebind(){
  const code=document.getElementById('rebindCode').value.trim();
  const r=await fetch('/api/auth/bind',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code})});
  const d=await r.json();
  document.getElementById('rebindMsg2').textContent = d.ok ? '换绑成功，旧码已作废，请用新码登录' : ('失败：'+(d.error||r.status));
  if(d.ok) setTimeout(()=>location.reload(), 800);
}
function togglePlan(v){
  const a = document.getElementById('planAi'), e = document.getElementById('planEdit');
  if(a) a.style.display = v==='ai_recreate' ? '' : 'none';
  if(e) e.style.display = v==='video_edit' ? '' : 'none';
}
// ---------- 通用 ----------
function isCreatorView(){ return !document.body.classList.contains('client-mode'); }
function safeUrl(u){ const s = String(u||'').trim(); return /^https?:\/\//i.test(s) ? s : ''; }
const KIND_LABEL = {ai_generated:'AI 生成', real_shot:'实拍', hybrid:'虚实合成', '':'未判定'};
const STATUS_LABEL = {queued:'排队中（待智能体领取）', ready:'已抽帧，待拆解', claimed:'智能体拆解中', failed:'失败', done:'已完成', '':'已完成'};
let libCatalog = null;
async function loadLibCatalog(){
  if(libCatalog) return libCatalog;
  try{ const d = await (await fetch('/api/library')).json(); if(d.ok) libCatalog = d; }catch(_){}
  return libCatalog || {models:[], tools:[], defaults:{model:{}, tool:{}}};
}
function optionList(arr, media, cur){
  return (arr||[]).filter(x=>!media || x.media===media).map(x=>`<option value="${escHtml(x.id)}" ${x.id===cur?'selected':''}>${escHtml(x.name)}</option>`).join('');
}
function openLightbox(src){ if(!src) return; document.getElementById('lightboxImg').src=src; document.getElementById('lightbox').style.display='flex'; }
function closeLightbox(){ document.getElementById('lightbox').style.display='none'; }
function hoverFrames(ev, id){
  const it = items.find(x=>x.id===id); if(!it || it.media_type!=='video') return;
  const pop = document.getElementById('hoverPop');
  document.getElementById('hoverFrames').innerHTML = ['frame_start','frame_middle','frame_end'].filter(k=>it[k]).map(k=>
    `<img src="${escHtml(fileUrl(it[k]))}" style="width:32%;border-radius:6px">`).join('');
  pop.style.display='block';
  const x = Math.min(ev.clientX + 16, window.innerWidth - 440);
  const y = Math.min(ev.clientY + 16, window.innerHeight - 200);
  pop.style.left = Math.max(8, x)+'px'; pop.style.top = Math.max(8, y)+'px';
}
function hideHover(){ document.getElementById('hoverPop').style.display='none'; }
function renderPillRow(containerId, arr, allLabel, level){
  const box = document.getElementById(containerId);
  if(!box) return;
  const opts = [{value: '', label: allLabel}, ...(arr||[]).map(v=>({value: v.value||v, label: v.label||v}))];
  box.innerHTML = '';
  opts.forEach(opt=>{
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'ind-pill';
    btn.textContent = opt.label;
    const cur = level===1 ? selectedL1 : level===2 ? selectedL2 : selectedL3;
    if(cur === opt.value) btn.classList.add('active');
    btn.onclick = ()=>{
      if(level===1) selectedL1 = opt.value; else if(level===2) selectedL2 = opt.value; else selectedL3 = opt.value;
      box.querySelectorAll('.ind-pill').forEach(b=>b.classList.remove('active'));
      btn.classList.add('active');
      load();
    };
    box.appendChild(btn);
  });
}
let taxonomyCache = null;
async function loadTaxonomy(){
  const t = await (await fetch('/api/taxonomy')).json();
  taxonomyCache = t;
  renderPillRow('rowL1', t.L1||[], '全部类型', 1);
  renderPillRow('rowL2', t.L2||[], '全部行业', 2);
  renderPillRow('rowL3', t.L3||[], '全部风格', 3);
  const fillSelect = (id, arr, autoLabel) => {
    const s = document.getElementById(id); if(!s) return;
    s.innerHTML = `<option value="">${autoLabel}</option>`;
    (arr||[]).forEach(v=>{ const o = document.createElement('option'); o.value = v.value || v; o.textContent = v.label || v; s.appendChild(o); });
  };
  fillSelect('addL1', t.L1||[], '一层：智能体判断');
  fillSelect('addL2', t.L2||[], '二层行业：智能体判断');
  fillSelect('addL3', t.L3||[], '三层风格：智能体判断');
  const ind = document.getElementById('pIndustry');
  if(ind && (t.L2||[]).length){ ind.innerHTML = (t.L2||[]).map(v=>`<option value="${escHtml(v)}">行业：${escHtml(v)}</option>`).join(''); }
  const plat = document.getElementById('pPlatform');
  if(plat && (t.platforms||[]).length){ plat.innerHTML = (t.platforms||[]).map(v=>`<option value="${escHtml(v)}">平台：${escHtml(v)}</option>`).join(''); }
}
function setMedia(m){ mediaType=m; document.getElementById('tabImage').className=m==='image'?'on':''; document.getElementById('tabVideo').className=m==='video'?'on':''; document.getElementById('tabAll').className=m===''?'on':''; load(); }

// ---------- 图墙 ----------
async function load(){
  const p = new URLSearchParams({q:document.getElementById('q').value, media_type:mediaType, l1:selectedL1, l2:selectedL2, l3:selectedL3});
  const d = await (await fetch('/api/items?'+p)).json();
  items = d.items||[];
  document.getElementById('count').textContent = '共 '+items.length+' 个案例';
  updateQueueBadge(d.pending_count || 0);
  const creator = isCreatorView();
  document.getElementById('grid').innerHTML = items.map(it=>{
    const id = escHtml(it.id);
    const cover = escHtml(fileUrl(it.media_type==='video' ? (it.frame_middle||it.preview_path||it.frame_start) : (it.preview_path||it.original_path)));
    const img = it.media_type==='video'
      ? `<img src="${cover}" loading="lazy" onmouseenter="hoverFrames(event,'${id}')" onmouseleave="hideHover()" onclick="event.stopPropagation();openLightbox(this.src)">`
      : `<img src="${cover}" loading="lazy" onclick="event.stopPropagation();openLightbox(this.src)">`;
    const kind = it.source_kind ? `<span class="tag kind-${escHtml(it.source_kind)}">${escHtml(KIND_LABEL[it.source_kind]||'')}</span>` : '';
    const src = safeUrl(it.source_url);
    const inCart = selectedCart.has(it.id);
    return `<div class="card" onclick="show('${id}')">${img}
      ${it.media_type==='video'?'<span class="media-badge">▶ 视频 · 3 帧</span>':''}
      <div class="body"><h3>${escHtml(it.title||'')}</h3>
      ${it.theme?`<p class="theme">${escHtml(it.theme)}</p>`:''}
      ${creator?`<p class="creator-only muted">${escHtml((it.prompt||'').slice(0,60))}</p>`:''}
      ${kind}<span class="tag">${escHtml(it.l2||'')}</span><span class="tag">${escHtml(it.l3||'')}</span>
      ${(it.keywords||[]).slice(0,4).map(k=>`<span class="tag">${escHtml(k)}</span>`).join('')}
      ${src?`<div class="card-footer-actions"><a href="${escHtml(src)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">▶ 看原片</a>
        <button type="button" onclick="openQrModal(event, this.dataset.url)" data-url="${escHtml(src)}">📱 扫码看原片</button></div>`:''}
      </div>
      <button type="button" class="cart-btn ${inCart?'selected':''}" data-id="${id}" onclick="toggleCart(event, this.dataset.id)">${inCart?'✓ 已加入意向单':'+ 加入意向单'}</button></div>`;
  }).join('') || (creator
    ? '<p class="empty">库里还没有已拆解的素材：点「➕ 丢个灵感」投递链接，再对接入 MCP 的智能体说「把我丢个灵感的任务完成」。</p>'
    : '<p class="empty">暂无符合条件的案例，换个行业或风格看看。</p>');
}
async function getItem(id){
  let it = items.find(x=>x.id===id);
  if(it) return it;
  try{ const r = await fetch('/api/items/'+encodeURIComponent(id)); if(r.ok){ it = await r.json(); if(it && it.id){ items.push(it); return it; } } }catch(_){}
  return null;
}
async function show(id){
  const it = await getItem(id); if(!it) return;
  const creator = isCreatorView();
  const imgs = it.media_type==='video'
    ? ['frame_start','frame_middle','frame_end'].filter(k=>it[k]).map((k,i)=>`<figure><img class="big" src="${escHtml(fileUrl(it[k]))}" onclick="openLightbox(this.src)"><figcaption>${['开头','中间','结尾'][['frame_start','frame_middle','frame_end'].indexOf(k)]}帧</figcaption></figure>`).join('')
    : `<img class="big" src="${escHtml(fileUrl(creator ? (it.original_path||it.preview_path) : it.preview_path))}" onclick="openLightbox(this.src)">`;
  const src = safeUrl(it.source_url);
  const inCart = selectedCart.has(it.id);
  let html = `<div class="detail-head"><h2>${escHtml(it.title)}</h2><button type="button" class="btn-ghost" onclick="closeDetail()">关闭 ✕</button></div>
    <p class="muted">${escHtml(it.l2||'')} · ${escHtml(it.l3||'')} · ${it.media_type==='video'?'视频（仅保留前/中/尾 3 帧）':'图片'} ${it.duration?('· '+escHtml(it.duration)+' 秒'):''} ${it.source_kind?('· '+escHtml(KIND_LABEL[it.source_kind])):''}</p>
    ${it.theme?`<p class="theme-box"><b>核心主题：</b>${escHtml(it.theme)}</p>`:''}
    <div class="frames">${imgs}</div>
    <div class="detail-actions">
      ${src?`<a class="btn-accent" href="${escHtml(src)}" target="_blank" rel="noopener noreferrer">▶ 打开原片</a><button type="button" class="btn-ghost" data-url="${escHtml(src)}" onclick="openQrModal(event, this.dataset.url)">📱 扫码看原片</button>`:''}
      <button type="button" class="btn-ghost" data-id="${escHtml(it.id)}" onclick="toggleCart(event, this.dataset.id);show(this.dataset.id)">${inCart?'✓ 已加入意向单':'+ 加入意向单'}</button>
    </div>
    ${(it.keywords||[]).length?`<p class="muted">关键词：${(it.keywords||[]).map(escHtml).join('，')}</p>`:''}`;
  if(creator){
    html += `<div class="creator-only creator-panel">
      <h3>状态：${escHtml(STATUS_LABEL[it.analysis_status||'']||it.analysis_status)} ${it.analysis_mode?`<small>（${escHtml(it.analysis_mode)}）</small>`:''}</h3>
      ${it.analysis_error?`<p class="warn">${escHtml(it.analysis_error)}</p>`:''}
      ${it.user_note?`<pre class="note">${escHtml(it.user_note)}</pre>`:''}
      <p>素材来源：<select id="kindSel"><option value="" ${!it.source_kind?'selected':''}>未判定</option><option value="ai_generated" ${it.source_kind==='ai_generated'?'selected':''}>AI 生成</option><option value="real_shot" ${it.source_kind==='real_shot'?'selected':''}>实拍</option><option value="hybrid" ${it.source_kind==='hybrid'?'selected':''}>虚实合成（实拍 + AI）</option></select>
        <button type="button" class="btn-ghost" onclick="saveKind('${escHtml(it.id)}')">保存</button> <span id="kindMsg" class="muted"></span></p>
      <h3>通用提示词 <small>（来源：${escHtml(it.prompt_source||'—')}）</small></h3><pre>${escHtml(it.prompt||'（暂无，等待智能体拆解）')}</pre>
      <p class="muted">剪辑手法：${escHtml(it.editing_technique||'—')} ｜ 配音：${escHtml(it.voice_tone||'—')} ｜ 字幕：${escHtml(it.subtitle_style||'—')} ｜ 贴纸：${escHtml(it.sticker_style||'—')}</p>
      <h3>🎯 复刻包（按模型 / 剪辑软件生成）</h3>
      <div class="pack-form">
        <label>目标模型 <select id="packModel"></select></label>
        <label>${it.media_type==='video'?'剪辑软件':'修图软件'} <select id="packTool"></select></label>
        <input id="packFiles" placeholder="客户素材文件名（可选，如 001.jpg, 002.mp4）">
        <input id="packReq" placeholder="客户需求（可选，如 换成我们店的橙子，加店名）">
        <button type="button" class="btn-accent" onclick="genPack('${escHtml(it.id)}')">生成复刻包</button>
      </div>
      <div id="packOut"></div>
      <p class="muted">已由智能体写好的模型：${Object.keys(it.recreate_prompts||{}).map(escHtml).join('、')||'无'} ｜ 软件工作流：${Object.keys(it.edit_workflows||{}).map(escHtml).join('、')||'无'}</p>
      <p class="muted">本地路径：${escHtml(it.rel_path||'')}</p>
      <p><button type="button" class="btn-ghost" onclick="deleteItem('${escHtml(it.id)}')">🗑 删除素材</button></p>
    </div>`;
  }
  document.getElementById('detailBox').innerHTML = html;
  document.getElementById('detail').style.display='flex';
  if(creator){
    const cat = await loadLibCatalog();
    const media = it.media_type==='video' ? 'video' : 'image';
    const kind = it.source_kind || '';
    document.getElementById('packModel').innerHTML = optionList(cat.models, media, (cat.defaults.model||{})[media]);
    document.getElementById('packTool').innerHTML = (kind==='ai_generated' ? '<option value="">（AI 生成素材无需剪辑工作流）</option>' : '') + optionList(cat.tools, media, kind==='ai_generated' ? '' : (cat.defaults.tool||{})[media]);
    genPack(it.id);
  }
}
function closeDetail(){ document.getElementById('detail').style.display='none'; }
async function saveKind(id){
  const v = document.getElementById('kindSel').value;
  const r = await fetch('/api/items/'+encodeURIComponent(id)+'/meta', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({source_kind:v})});
  const d = await r.json();
  document.getElementById('kindMsg').textContent = d.ok ? '已保存' : ('失败：'+(d.error||r.status));
  if(d.ok){ const i = items.findIndex(x=>x.id===id); if(i>=0) items[i] = {...items[i], ...d}; show(id); }
}
let lastPack = null;
async function genPack(id){
  const body = {model: document.getElementById('packModel')?.value || '', tool: document.getElementById('packTool')?.value || '',
    files: document.getElementById('packFiles')?.value || '', requirement: document.getElementById('packReq')?.value || ''};
  const r = await fetch('/api/items/'+encodeURIComponent(id)+'/pack', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  const d = await r.json();
  const out = document.getElementById('packOut'); if(!out) return;
  if(!d.ok){ out.innerHTML = `<p class="warn">${escHtml(d.error||'生成失败')}</p>`; return; }
  lastPack = d.pack;
  const rc = d.pack.recreate || {}, ew = d.pack.edit_workflow;
  const srcLabel = s => s==='agent' ? '智能体按模型优化' : '模板填充（可让智能体按提示词库重写）';
  out.innerHTML = `<div class="pack-box"><div class="pack-head"><b>🎨 ${escHtml(rc.model_name||'')} 提示词</b><small>${escHtml(srcLabel(rc.source))}</small>
      <span><button type="button" class="btn-ghost sm" onclick="copyRecreate()">复制</button>
      <button type="button" class="btn-ghost sm" onclick="ratePack('${escHtml(id)}','recreate:${escHtml(rc.model||'')}',1)">👍 好用</button>
      <button type="button" class="btn-ghost sm" onclick="ratePack('${escHtml(id)}','recreate:${escHtml(rc.model||'')}',-1)">👎</button></span></div>
      <pre>${escHtml(rc.text||'')}</pre>
      ${rc.negative?`<p class="muted">负向提示词：${escHtml(rc.negative)}</p>`:''}
      ${rc.note?`<p class="warn">${escHtml(rc.note)}</p>`:''}
      ${rc.params&&rc.params.syntax?`<p class="muted">参数：${escHtml(rc.params.syntax)}</p>`:''}</div>
    ${ew?`<div class="pack-box"><div class="pack-head"><b>🎬 AI 操控 ${escHtml(ew.tool_name||'')} 工作流</b><small>${escHtml(srcLabel(ew.source))}</small>
      <span><button type="button" class="btn-ghost sm" onclick="copyToClipboard(lastPack.edit_workflow.text, '已复制工作流')">复制</button>
      <button type="button" class="btn-ghost sm" onclick="ratePack('${escHtml(id)}','edit:${escHtml(ew.tool||'')}',1)">👍 好用</button>
      <button type="button" class="btn-ghost sm" onclick="ratePack('${escHtml(id)}','edit:${escHtml(ew.tool||'')}',-1)">👎</button></span></div>
      <pre>${escHtml(ew.text||'')}</pre></div>`:''}
    <p id="rateMsg" class="muted"></p>`;
}
function copyRecreate(){
  if(!lastPack) return;
  const rc = lastPack.recreate || {};
  copyToClipboard((rc.text||'') + (rc.negative ? '\n负向提示词：' + rc.negative : ''), '已复制提示词');
}
async function ratePack(id, key, rating){
  const r = await fetch('/api/items/'+encodeURIComponent(id)+'/rate', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({key, rating})});
  const d = await r.json();
  const m = document.getElementById('rateMsg');
  if(m) m.textContent = d.ok ? (rating>0 ? '已标记好用：以后智能体写同类提示词会优先参考它' : '已标记不好用') : ('失败：'+(d.error||r.status));
}
async function deleteItem(id){
  if(!confirm('确定删除这条素材？（3 帧与元数据一起删除）')) return;
  const r = await fetch('/api/items/'+encodeURIComponent(id), {method:'DELETE'});
  if(r.ok){ closeDetail(); selectedCart.delete(id); updateCartUI(); load(); loadQueue(); }
}

// ---------- 大白话检索（客户 / 创作者都可用） ----------
async function aiSearch(){
  const q = document.getElementById('aiQuery').value.trim(); if(!q){ alert('请先输入需求'); return; }
  const box = document.getElementById('aiResult'); box.style.display='block'; box.innerHTML='正在理解你的需求、检索贴合的案例…';
  const r = await fetch('/api/ai-search',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({query:q})});
  const d = await r.json();
  if(!d.ok){ box.innerHTML = escHtml(d.error || '没找到合适的案例'); return; }
  (d.recommendations||[]).forEach(x=>{ if(!items.find(y=>y.id===x.id)) items.push(x); });
  const s = d.suggestion;
  box.innerHTML = `<div class="ai-head"><h3>✨ 为你找到 ${(d.recommendations||[]).length} 个贴合案例</h3><small class="muted">${escHtml(d.mode||'')}</small>
      <button type="button" class="btn-ghost sm" onclick="document.getElementById('aiResult').style.display='none'">收起</button></div>
    ${s && isCreatorView()?`<p><b>剪辑手法：</b>${escHtml(s.editing_technique||'')} ｜ <b>配音：</b>${escHtml(s.voice_tone||'')} ｜ <b>字幕：</b>${escHtml(s.subtitle_style||'')} ｜ <b>贴纸：</b>${escHtml(s.sticker_style||'')}</p><p class="muted">${escHtml(s.reason||'')}</p>`:''}
    <div class="ai-recs">${(d.recommendations||[]).map(x=>`<div class="ai-rec" data-id="${escHtml(x.id)}" onclick="show(this.dataset.id)">
      <img src="${escHtml(fileUrl(x.preview_path||x.frame_middle))}"><div><b>${escHtml(x.title||'')}</b><p class="muted">${escHtml(x.l2||'')} / ${escHtml(x.l3||'')}</p><p>${escHtml(x.reason||'')}</p></div></div>`).join('')}</div>`;
}

// ---------- 丢个灵感（交给 MCP 智能体）+ 待处理队列 ----------
async function addItem(e){
  e.preventDefault();
  const fd = new FormData(e.target);
  const urlVal = String(fd.get('url') || '').trim();
  const fileVal = fd.get('file');
  const hasFile = fileVal && fileVal.size > 0;
  const msg = document.getElementById('addMsg');
  if(!urlVal && !hasFile){ msg.textContent = '请先粘贴链接或选择要上传的图片/视频文件'; return false; }
  msg.textContent = hasFile ? '正在上传并抽帧…' : '正在加入待处理队列…';
  try{
    const r = await fetch('/api/items',{method:'POST',body:fd});
    const d = await r.json().catch(()=>({ok:false, error:'HTTP '+r.status}));
    if(d.ok){
      msg.innerHTML = `✅ 已加入队列（编号 ${escHtml(d.id)}，当前待处理 ${escHtml(d.pending_count||0)} 条）。${escHtml(d.hint||'')}`;
      e.target.reset(); togglePlan(''); loadQueue();
    }else{
      msg.textContent = '失败：'+(d.error||r.status);
    }
  }catch(err){ msg.textContent = '入库失败：' + (err?.message || err); }
  return false;
}
function updateQueueBadge(n){
  const b = document.getElementById('queueCount'); if(b) b.textContent = n || 0;
}
let queueTrigger = '把我丢个灵感的任务完成';
let queueTriggers = [];
async function loadQueue(){
  if(!isCreatorView()) return;
  let d;
  try{ d = await (await fetch('/api/tasks')).json(); }catch(_){ return; }
  if(!d.ok) return;
  queueTrigger = d.trigger || queueTrigger;
  queueTriggers = d.triggers || [];
  updateQueueBadge((d.items||[]).length);
  const box = document.getElementById('queueBox'); if(!box) return;
  box.innerHTML = `<div class="queue-tip">把下面这句话发给接入 MCP 的智能体（Claude Desktop / Muse / Cursor 等），它会逐条领取、能看视频就完整解读、不能就看前中尾 3 帧，然后回写：
      <div class="trigger"><code>${escHtml(queueTrigger)}</code><button type="button" class="btn-ghost sm" onclick="copyToClipboard(queueTrigger, '已复制，粘贴给你的智能体即可')">复制</button></div>
      <p class="muted" style="margin:8px 0 0">在智能体对话里直接给链接或上传图片/视频，说「帮我提取到灵感圣坛」「帮我分析到灵感圣坛」也会激活；说「灵感圣坛丢了灵感帮我处理」则处理下面这个队列。</p></div>
    ${(d.items||[]).map(it=>`<div class="queue-row">
      <img src="${escHtml(fileUrl(it.preview_path||it.frame_middle))}" onerror="this.style.visibility='hidden'">
      <div class="q-main"><b>${escHtml(it.title||'待智能体拆解')}</b>
        <p class="muted">${escHtml(STATUS_LABEL[it.analysis_status]||it.analysis_status)} · ${escHtml(it.created_at||'')}${it.user_note?(' · '+escHtml(it.user_note.slice(0,40))):''}</p>
        ${safeUrl(it.source_url)?`<a href="${escHtml(safeUrl(it.source_url))}" target="_blank" rel="noopener noreferrer">${escHtml(safeUrl(it.source_url).slice(0,60))}</a>`:''}
        ${it.analysis_error?`<p class="warn">${escHtml(it.analysis_error)}</p>`:''}</div>
      <div class="q-ops"><button type="button" class="btn-ghost sm" data-id="${escHtml(it.id)}" onclick="resetTask(this.dataset.id)">重新排队</button>
        <button type="button" class="btn-ghost sm" data-id="${escHtml(it.id)}" onclick="deleteItem(this.dataset.id)">删除</button></div></div>`).join('') || '<p class="muted">没有待处理任务 🎉</p>'}`;
}
async function resetTask(id){ await fetch('/api/tasks/'+encodeURIComponent(id)+'/reset', {method:'POST'}); loadQueue(); }
function openQueueModal(){ loadQueue(); document.getElementById('queueModal').style.display='block'; }
function closeQueueModal(){ document.getElementById('queueModal').style.display='none'; }

(async()=>{
  if(!(await checkAuth())) return;
  const st = await checkCreatorStatus();
  if(st.unlocked && localStorage.getItem('linggan_view_mode') === 'creator'){
    setViewMode('creator');
    loadAiConfig(); loadResolverConfig(); loadRelay(); loadMcpStatus(); loadStorage(); loadAutostart(); loadCreatorPwdBox(); loadBackupBox();
    loadQueue();
  }else{
    setViewMode('client');
  }
  await loadTaxonomy();
  load();
})();

// ---------- 视图切换 / 扫码 / 推广意向单 ----------
let selectedCart = new Map();
function setViewMode(mode){
  document.body.classList.toggle('client-mode', mode === 'client');
  document.getElementById('btnModeCreator').classList.toggle('active', mode === 'creator');
  document.getElementById('btnModeClient').classList.toggle('active', mode === 'client');
  if(mode === 'client'){ closeAddModal(); closeSettingsModal(); closeQueueModal(); }
  localStorage.setItem('linggan_view_mode', mode);
  if(document.getElementById('grid') && taxonomyCache){ load(); }
}
function openQrModal(ev, url){
  if(ev) ev.stopPropagation();
  const u = safeUrl(url); if(!u) return;
  document.getElementById('qrImg').src = '/api/qr?url=' + encodeURIComponent(u);
  document.getElementById('qrModal').style.display = 'block';
}
function toggleCart(ev, id){
  if(ev) ev.stopPropagation();
  if(selectedCart.has(id)){ selectedCart.delete(id); }
  else{
    const it = items.find(x=>x.id===id) || {};
    selectedCart.set(id, {title: it.title || '参考案例', preview: it.preview_path || it.frame_middle || '', media_type: it.media_type || '', requirement: '', files: ''});
  }
  updateCartUI();
}
function updateCartUI(){
  const cnt = document.getElementById('cartCount');
  if(cnt) cnt.textContent = selectedCart.size;
  document.querySelectorAll('.cart-btn').forEach(btn=>{
    const on = selectedCart.has(btn.getAttribute('data-id'));
    btn.classList.toggle('selected', on);
    btn.textContent = on ? '✓ 已加入意向单' : '+ 加入意向单';
  });
}
function clearCart(){ selectedCart.clear(); updateCartUI(); renderPropItems(); }
function renderPropItems(){
  const box = document.getElementById('propItems'); if(!box) return;
  if(!selectedCart.size){
    box.innerHTML = '<p class="muted">还没有选择参考案例：回到展厅点「+ 加入意向单」，可选多个。也可以直接填写下方信息生成通用方向。</p>';
    return;
  }
  box.innerHTML = Array.from(selectedCart.entries()).map(([id, v], i)=>`<div class="prop-item" data-id="${escHtml(id)}">
      <img src="${escHtml(fileUrl(v.preview))}" onerror="this.style.visibility='hidden'">
      <div class="pi-main">
        <div class="pi-title"><b>${i+1}. ${escHtml(v.title)}</b><span class="muted">${v.media_type==='video'?'视频':'图片'}</span>
          <button type="button" class="btn-ghost sm" data-id="${escHtml(id)}" onclick="selectedCart.delete(this.dataset.id);updateCartUI();renderPropItems()">移除</button></div>
        <textarea rows="2" data-k="requirement" placeholder="这个案例您想怎么做？例如：这个卡通图配 001.jpg，按我们店的橙子来复刻，加上店名" oninput="cartField('${escHtml(id)}','requirement',this.value)">${escHtml(v.requirement)}</textarea>
        <input data-k="files" placeholder="您提供的素材文件名（多个用逗号隔开，如 001.jpg, 002.mp4）" value="${escHtml(v.files)}" oninput="cartField('${escHtml(id)}','files',this.value)">
      </div></div>`).join('');
}
function cartField(id, k, val){ const v = selectedCart.get(id); if(v) v[k] = val; }
function openProposalModal(){
  renderPropItems();
  document.getElementById('propOutput').style.display = 'none';
  document.getElementById('propModal').style.display = 'block';
  if(isCreatorView()) loadPropHistory();
}
function closeProposalModal(){ document.getElementById('propModal').style.display = 'none'; }
let currentProposal = null;
async function submitProposal(){
  const payload = {
    shop_name: document.getElementById('pShop').value.trim(),
    industry: document.getElementById('pIndustry').value,
    platform: document.getElementById('pPlatform').value,
    contact: (document.getElementById('pContact')?.value || '').trim(),
    selling_points: document.getElementById('pSelling').value.trim(),
    items: Array.from(selectedCart.entries()).map(([id, v])=>({item_id:id, requirement:v.requirement, files:v.files}))
  };
  const btn = document.getElementById('propSubmit'); if(btn){ btn.disabled = true; btn.textContent = '生成中…'; }
  try{
    const r = await fetch('/api/proposals', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    const d = await r.json();
    if(!d.ok){ alert('提交失败：' + (d.error || r.status)); return; }
    renderProposal(d.proposal);
  }finally{ if(btn){ btn.disabled = false; btn.textContent = '✨ 提交意向单，生成确认单'; } }
}
function renderProposal(p){
  currentProposal = p;
  const res = p.result || {};
  document.getElementById('outBrief').textContent = res.client_brief || '';
  document.getElementById('propOutput').style.display = 'block';
  const inner = document.getElementById('outInternalWrap');
  if(inner){
    if(isCreatorView() && res.items){
      inner.style.display = '';
      document.getElementById('outInternal').textContent = res.internal_pack || '';
      document.getElementById('propMode').textContent = res.mode || '';
      loadLibCatalog().then(cat=>{
        document.getElementById('regenModel').innerHTML = '<option value="">按素材类型默认模型</option>' + optionList(cat.models, '', '');
        document.getElementById('regenTool').innerHTML = '<option value="">按素材类型默认软件</option>' + optionList(cat.tools, '', '');
      });
    }else{
      inner.style.display = 'none';
    }
  }
  const okMsg = document.getElementById('propDone');
  if(okMsg) okMsg.textContent = isCreatorView() ? `意向单 ${p.id} 已保存` : '已提交！我们会按这张确认单与您沟通细节。';
}
async function regenProposal(){
  if(!currentProposal) return;
  const body = {model: document.getElementById('regenModel').value, tool: document.getElementById('regenTool').value};
  const d = await (await fetch('/api/proposals/'+encodeURIComponent(currentProposal.id)+'/regenerate', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)})).json();
  if(d.ok) renderProposal(d.proposal);
}
async function loadPropHistory(){
  const box = document.getElementById('propHistory'); if(!box) return;
  let d; try{ d = await (await fetch('/api/proposals?limit=20')).json(); }catch(_){ return; }
  if(!d.ok){ box.innerHTML = ''; return; }
  box.innerHTML = (d.proposals||[]).map(p=>`<div class="hist-row" data-id="${escHtml(p.id)}" onclick="openHistory(this.dataset.id)">
      <b>${escHtml((p.client||{}).shop_name||'未命名客户')}</b> <span class="muted">${escHtml(p.created_at||'')} · ${(p.item_ids||[]).length} 个案例</span></div>`).join('') || '<p class="muted">暂无历史意向单</p>';
}
async function openHistory(id){
  const d = await (await fetch('/api/proposals/'+encodeURIComponent(id))).json();
  if(d.ok) renderProposal(d.proposal);
}
function copyText(elId){ copyToClipboard(document.getElementById(elId)?.textContent || '', '已复制到剪贴板！'); }
