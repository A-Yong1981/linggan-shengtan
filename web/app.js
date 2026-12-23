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
let mediaType = '';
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
  loadVectorConfig();
  loadStorage();
  loadAutostart();
  loadCreatorPwdBox();
  loadBackupBox();
  loadMonitorSummary();
  loadTrendsConfig();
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
  // 客户展厅直接打开；点「创作者工作台」才验证：开了 OTP 只验 OTP，没开 OTP 验创作者密码
  const st = await checkCreatorStatus();
  if(st.unlocked){
    setViewMode('creator');
    loadAiConfig(); loadResolverConfig(); loadRelay(); loadMcpStatus(); loadVectorConfig(); loadStorage(); loadAutostart(); loadCreatorPwdBox(); loadBackupBox();
    loadQueue();
    if(st.otp_mode && !st.otp_bound && st.can_bind_otp) showBind();   // Docker 部署还没绑 OTP：进了工作台先提示绑定
    return;
  }
  if(st.otp_bound){ openCreatorAuthModal('otp'); return; }
  if(st.otp_mode && !st.password_set){
    if(st.can_bind_otp){ showBind(); return; }
    alert('这台服务器开启了 OTP 但还没绑定。\n请在电脑上运行「NAS一键更新.bat」，选择“绑定/换绑 OTP”完成绑定后再进入创作者工作台。');
    return;
  }
  openCreatorAuthModal(st.require_setup ? 'setup' : 'unlock');
}
function openCreatorAuthModal(kind){
  const m = document.getElementById('creatorAuthModal');
  const title = document.getElementById('creatorAuthTitle');
  const body = document.getElementById('creatorAuthBody');
  if(!m || !title || !body) return;
  if(kind === 'otp'){
    title.textContent = '🔐 OTP 验证';
    body.innerHTML = `<p style="color:#475569;margin:0 0 10px">进入「🛠️ 创作者工作台」需要先验证 OTP：打开手机验证器 App，输入 6 位数。</p>
      <input id="caPwd1" class="set-input" inputmode="numeric" maxlength="6" placeholder="6 位验证码" style="font-size:20px;letter-spacing:4px" onkeydown="if(event.key==='Enter')submitCreatorAuth('otp')">
      <div class="set-row" style="margin-top:12px">
        <span id="caMsg" style="color:#dc2626;font-size:12px;margin-right:auto"></span>
        <button type="button" class="btn-ghost" onclick="closeCreatorAuthModal()">取消</button>
        <button type="button" class="btn-accent" onclick="submitCreatorAuth('otp')">验证</button>
      </div>`;
  }else if(kind === 'setup'){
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
  if(kind === 'otp'){
    if(!/^\d{6}$/.test(p1)){ if(msg) msg.textContent = '请输入 6 位数字验证码'; return; }
    const r = await fetch('/api/auth/login', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({code: p1})});
    const d = await r.json();
    if(!r.ok || !d.ok){ if(msg) msg.textContent = d.error || '验证码不对'; return; }
    closeCreatorAuthModal();
    await enterCreatorMode();   // OTP 通过后，继续验证（或首次设置）创作者密码
    return;
  }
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
    if(d.otp_required){ openCreatorAuthModal('otp'); return; }
    if(!r.ok || !d.ok){ if(msg) msg.textContent = d.error || '密码错误'; return; }
  }
  creatorPwdSet = true;
  closeCreatorAuthModal();
  await enterCreatorMode();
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
    <p style="margin:2px 0 6px;color:#64748b">客户展厅无需登录。进入「🛠️ 创作者工作台」：NAS/Docker 开了 OTP 时只验 OTP；本地运行没有 OTP 时验下面这个创作者密码。点“立即锁定”后需重新验证。</p>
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
  return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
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
      <p style="margin:2px 0 6px;color:#64748b">支持对接局域网 Cobalt 实例与下载代理：调用局域网 Cobalt 与国内平台直连，下载国外视频（X / YouTube / TikTok 等）自动走配置的代理。</p>
      <div class="set-row">
        <input id="resCobalt" class="set-input" style="flex:1;min-width:220px" value="${escHtml(res.cobalt_api_url||'')}" placeholder="局域网 Cobalt 地址，如 http://192.168.1.x:9000">
        <input id="resTikhub" type="password" class="set-input" style="flex:1;min-width:190px" value="${escHtml(res.tikhub_api_key||'')}" placeholder="TikHub API Key（可选）">
      </div>
      <div class="set-row">
        <input id="resProxy" class="set-input" style="flex:1;min-width:220px" value="${escHtml(res.download_proxy||'')}" placeholder="国外视频下载代理，如 http://192.168.1.x:7890 或 socks5h://192.168.1.x:7891">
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
  if(msg){ msg.style.color = '#64748b'; msg.textContent = '正在测试 Cobalt 与下载代理…'; }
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
      <div id="mcpClientBox"></div>
    `;
    loadMcpClients();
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
  copyToClipboard(relayInfo?.mcp_url || '', '已复制 MCP 地址', 'relaySaveMsg');
}
function copyMcpToken(){
  copyToClipboard((relayInfo?.mcp_auth && relayInfo.mcp_auth.token) || '', '已复制 MCP 接入密钥', 'relaySaveMsg');
}
function copyRelayConfig(){
  if(!relayInfo){
    alert('配置还在加载中，请稍后再试');
    return;
  }
  copyToClipboard(JSON.stringify(relayInfo.mcp_client_config || {}, null, 2), '已复制远程 MCP 客户端配置', 'relaySaveMsg');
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
    const r = await fetch('/api/mcp-status?limit=1');
    const d = await r.json();
    if(!r.ok || !d.ok){ badge.textContent = '需先解锁创作者工作台'; return; }
    badge.textContent = `在线 ${d.active_agents||0} / 累计 ${d.total_agents||0} 个智能体 · 调用 ${d.total_calls||0} 次 · 守门${d.require_auth?'已开启':'已关闭'}`;
    badge.style.color = (d.active_agents||0) > 0 ? '#16a34a' : '#64748b';
    const top = (d.agents||[]).slice(0, 3).map(a=>`<span class="agent-chip ${a.online?'on':''}" title="${escHtml(a.ip||'')}">${escHtml(a.agent||'unknown')}</span>`).join('');
    box.innerHTML = `<div class="set-row">
        ${top || '<span class="muted">暂无智能体连接记录</span>'}
        ${(d.agents||[]).length>3?`<span class="muted">等 ${(d.agents||[]).length} 个</span>`:''}
      </div>
      <div class="set-row" style="margin-top:6px">
        <button type="button" class="set-btn primary" onclick="openMcpLogModal()">📜 查看连接与操作日志${d.error_calls?`（失败 ${d.error_calls}）`:''}</button>
        <button type="button" class="set-btn" onclick="loadMcpStatus()">刷新</button>
      </div>`;
  }catch(e){}
}
let mcpLogTab = 'logs', mcpLogOffset = 0, mcpLogRows = [], mcpLogAgents = [];
function openMcpLogModal(){ document.getElementById('mcpLogModal').style.display='block'; switchLogTab('logs'); }
function closeMcpLogModal(){ document.getElementById('mcpLogModal').style.display='none'; loadMcpStatus(); }
function switchLogTab(tab){
  mcpLogTab = tab;
  document.getElementById('logTabLogs').classList.toggle('on', tab==='logs');
  document.getElementById('logTabAgents').classList.toggle('on', tab==='agents');
  document.getElementById('logFilters').style.visibility = tab==='logs' ? 'visible' : 'hidden';
  reloadMcpLogs();
}
function reloadMcpLogs(){ mcpLogOffset = 0; mcpLogRows = []; fetchMcpLogs(); }
async function fetchMcpLogs(){
  const scroll = document.getElementById('mcpLogScroll'); if(!scroll) return;
  const p = new URLSearchParams({limit: 100, offset: mcpLogOffset,
    status: document.getElementById('logStatus').value, agent: document.getElementById('logAgent').value,
    q: document.getElementById('logQ').value.trim()});
  let d; try{ d = await (await fetch('/api/mcp-status?'+p)).json(); }catch(_){ return; }
  if(!d.ok) return;
  mcpLogAgents = d.agents || [];
  const sel = document.getElementById('logAgent'), cur = sel.value;
  const names = Array.from(new Set(mcpLogAgents.map(a=>a.agent)));
  sel.innerHTML = '<option value="">全部智能体</option>' + names.map(n=>`<option value="${escHtml(n)}" ${n===cur?'selected':''}>${escHtml(n)}</option>`).join('');
  if(mcpLogTab === 'agents'){
    scroll.innerHTML = mcpLogAgents.length ? mcpLogAgents.map(a=>`<div class="agent-row ${a.online?'on':''}">
        <div><span class="dot"></span><b>${escHtml(a.agent||'unknown')}</b> <span class="muted">${escHtml(a.ip||'-')} · ${escHtml(a.transport||'http')}</span></div>
        <div class="muted">最近：<code>${escHtml(a.last_tool || a.last_method || '-')}</code> · 成功 ${a.ok_count||0} / 异常 ${a.error_count||0} · ${escHtml((a.last_seen||'').replace('T',' ').slice(0,19))}</div>
      </div>`).join('') : '<p class="muted" style="padding:12px">暂无智能体连接记录</p>';
    document.getElementById('mcpLogCount').textContent = `共 ${mcpLogAgents.length} 个智能体`;
    return;
  }
  mcpLogRows = mcpLogRows.concat(d.recent_logs || []);
  mcpLogOffset += (d.recent_logs || []).length;
  scroll.innerHTML = `<table class="log-table"><thead><tr><th>时间</th><th>智能体 / IP</th><th>方法 / 工具</th><th>参数 / 说明</th><th>状态</th></tr></thead><tbody>
    ${mcpLogRows.map(l=>{
      const cls = l.status==='ok' ? 'ok' : (l.status==='unauthorized' ? 'warn' : 'err');
      return `<tr><td class="nowrap">${escHtml((l.ts||'').slice(5,19))}</td>
        <td>${escHtml(l.agent||'-')}<div class="muted">${escHtml(l.ip||'-')}</div></td>
        <td><code>${escHtml(l.tool || l.method || '-')}</code></td>
        <td class="wrap">${escHtml(l.args_summary || l.detail || '-')}</td>
        <td class="st ${cls}">${escHtml(l.status||'-')}<div class="muted">${l.duration_ms||0}ms</div></td></tr>`;
    }).join('') || '<tr><td colspan="5" class="muted" style="padding:12px">没有符合条件的日志</td></tr>'}</tbody></table>
    ${d.has_more?'<div style="text-align:center;padding:10px"><button type="button" class="btn-ghost sm" onclick="fetchMcpLogs()">加载更多</button></div>':''}`;
  document.getElementById('mcpLogCount').textContent = `显示 ${mcpLogRows.length} / ${d.filtered_total||0} 条（全部 ${d.total_calls||0} 条）`;
}
async function clearMcpStatus(){
  if(!confirm('确认清空 MCP 连接统计与操作日志？')) return;
  await fetch('/api/mcp-status', {method:'DELETE'});
  reloadMcpLogs(); loadMcpStatus();
}

// ---------- 多平台智能体接入配置 ----------
let mcpClientsInfo = null;
async function loadMcpClients(){
  const box = document.getElementById('mcpClientBox'); if(!box) return;
  let d; try{ d = await (await fetch('/api/mcp-clients')).json(); }catch(_){ return; }
  if(!d.ok){ box.innerHTML=''; return; }
  mcpClientsInfo = d;
  const prev = {p: document.getElementById('mcpPlatform')?.value, a: document.getElementById('mcpAddress')?.value, t: document.getElementById('mcpTokenSel')?.value};
  box.innerHTML = `<div class="client-cfg mcp-json-box">
      <b>🧾 MCP JSON 配置（一键复制即可用）</b>
      <div class="log-tabs" style="margin:8px 0 4px">
        <button type="button" id="mjTabStd" class="on" onclick="switchMcpJson('std')">通用 JSON · 直接粘贴到客户端</button>
        <button type="button" id="mjTabAgent" onclick="switchMcpJson('agent')">智能体自助配置 JSON · 发给智能体</button>
      </div>
      <p class="muted" id="mcpJsonTip" style="margin:4px 0"></p>
      <pre id="mcpJsonText" class="cfg-pre mcp-json-pre">生成中…</pre>
      <div class="set-row"><button type="button" class="set-btn primary" onclick="copyMcpJson()">📋 一键复制 JSON</button>
        <span id="mcpJsonMsg" class="muted"></span></div>
    </div>
    <div class="client-cfg">
      <b>🔌 智能体接入配置（按平台自动生成，可接入多个平台）</b>
      <div class="set-row" style="margin-top:6px">
        <label>平台 <select id="mcpPlatform" onchange="renderMcpClientConfig()">${(d.platforms||[]).map(p=>`<option value="${escHtml(p.id)}">${escHtml(p.name)}</option>`).join('')}</select></label>
        <label>智能体在哪 <select id="mcpAddress" onchange="renderMcpClientConfig()">${(d.addresses||[]).map(a=>`<option value="${escHtml(a.id)}">${escHtml(a.name)} · ${escHtml(a.base)}</option>`).join('')}</select></label>
        <label>密钥 <select id="mcpTokenSel" onchange="renderMcpClientConfig()"><option value="">主密钥</option>${(d.tokens||[]).map(t=>`<option value="${escHtml(t.name)}">${escHtml(t.name)} 专用</option>`).join('')}</select></label>
      </div>
      <div class="set-row">
        <button type="button" class="set-btn" onclick="createPlatformToken()">为当前平台生成专用密钥</button>
        ${(d.tokens||[]).length?`<span class="muted">已有专用密钥：${(d.tokens||[]).map(t=>`${escHtml(t.name)} <a href="javascript:void(0)" data-n="${escHtml(t.name)}" onclick="deletePlatformToken(this.dataset.n)">吊销</a>`).join('，')}</span>`:'<span class="muted">每个平台用自己的密钥：日志按平台名显示，某个平台不用了单独吊销即可</span>'}
      </div>
      <p class="muted" id="mcpCfgFile" style="margin:6px 0 2px"></p>
      <pre id="mcpCfgText" class="cfg-pre"></pre>
      <div class="set-row"><button type="button" class="set-btn primary" onclick="copyToClipboard(document.getElementById('mcpCfgText').textContent,'已复制配置')">复制配置</button>
        <span id="mcpCfgNote" class="muted"></span></div>
    </div>`;
  if(prev.p) document.getElementById('mcpPlatform').value = prev.p;
  if(prev.a && [...document.getElementById('mcpAddress').options].some(o=>o.value===prev.a)) document.getElementById('mcpAddress').value = prev.a;
  else if((d.addresses||[]).some(a=>a.id==='public')) document.getElementById('mcpAddress').value = 'public';
  if(prev.t) document.getElementById('mcpTokenSel').value = prev.t;
  renderMcpClientConfig();
}
async function renderMcpClientConfig(){
  const platform = document.getElementById('mcpPlatform')?.value; if(!platform) return;
  const body = {platform, address: document.getElementById('mcpAddress').value, token_name: document.getElementById('mcpTokenSel').value};
  const d = await (await fetch('/api/mcp-clients/config', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)})).json();
  if(!d.ok) return;
  document.getElementById('mcpCfgFile').textContent = `写到：${d.file}　｜　MCP 地址：${d.mcp_url}　｜　密钥：${d.uses_token ? d.token_name : '不需要'}`;
  document.getElementById('mcpCfgText').textContent = d.config;
  document.getElementById('mcpCfgNote').textContent = [d.note, (d.address||{}).note, d.after].filter(Boolean).join(' ');
  renderMcpJson();
}
async function createPlatformToken(){
  const sel = document.getElementById('mcpPlatform');
  const name = (sel.options[sel.selectedIndex]?.text || '').replace(/（.*?）/g,'').trim();
  const custom = prompt('专用密钥的平台名称（日志里会显示这个名字）：', name);
  if(!custom) return;
  const d = await (await fetch('/api/mcp-clients/token', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({name: custom})})).json();
  if(!d.ok){ alert(d.error || '生成失败'); return; }
  await loadMcpClients();
  document.getElementById('mcpTokenSel').value = d.name;
  renderMcpClientConfig();
}
async function deletePlatformToken(name){
  if(!confirm(`吊销「${name}」的专用密钥？使用它的智能体将无法再连接。`)) return;
  await fetch('/api/mcp-clients/token/' + encodeURIComponent(name), {method:'DELETE'});
  loadMcpClients();
}

// ---------- 向量模型配置 ----------
async function loadVectorConfig(){
  const badge = document.getElementById('vectorBadge'), box = document.getElementById('vectorBox');
  if(!badge || !box) return;
  let d; try{ d = await (await fetch('/api/vector-config')).json(); }catch(_){ return; }
  if(!d.ok){ badge.textContent = '需先解锁创作者工作台'; return; }
  const c = d.config || {};
  const textOn = String(d.active_backend||'').startsWith('svc:');
  badge.textContent = `文本：${textOn ? '向量服务 ' + d.active_backend : (d.active_backend||'本地')} ｜ 图文：${d.clip_configured ? (d.clip_available ? '可用' : '暂不可用') : '未配置'}`;
  badge.style.color = textOn || d.clip_available ? '#16a34a' : '#64748b';
  const rx = d.reindex || {}, w = d.image_worker || {};
  box.innerHTML = `
    <p class="muted" style="margin:2px 0 8px">服务只在局域网内使用，不需要密钥。文本向量用于标题/标签/简介/字幕的语义检索；图文向量（Chinese-CLIP）用于以文搜图、以图搜图、找相似画面。两套向量分开存，维度都是 512。视频只对保留下来的前 / 中 / 尾 3 帧建图片向量。</p>
    <div class="set-row"><span style="min-width:96px">文本向量服务</span><input id="vecTextUrl" class="set-input" style="flex:1" value="${escHtml(c.text_url||'')}" placeholder="http://192.168.68.200:18767/v1/embeddings"></div>
    <div class="set-row"><span style="min-width:96px">文本模型名</span><input id="vecTextModel" class="set-input" style="flex:1" value="${escHtml(c.text_model||'bge-small-zh-v1.5')}"></div>
    <div class="set-row"><span style="min-width:96px">图文向量服务</span><input id="vecClipUrl" class="set-input" style="flex:1" value="${escHtml(c.clip_url||'')}" placeholder="http://192.168.68.200:18768"></div>
    <div class="set-row"><span style="min-width:96px">超时（秒）</span><input id="vecTimeout" class="set-input" style="width:80px" value="${escHtml(c.timeout||10)}">
      <label><input type="checkbox" id="vecImgOn" ${c.image_enabled!==false?'checked':''}> 入库时生成图片向量（CPU 推理约 1 秒/张，后台逐张排队）</label></div>
    <div class="set-row">
      <button type="button" class="set-btn" onclick="testVectorConfig()">测试连接</button>
      <button type="button" class="set-btn primary" onclick="saveVectorConfig()">保存并重建向量索引</button>
      <button type="button" class="set-btn" onclick="reindexVectors()">仅重建索引</button>
      <span id="vecMsg" class="muted"></span>
    </div>
    <p class="muted" style="margin:6px 0 0">文本向量 ${d.vectors||0} 条（好用 ${d.rated_good||0}）· 图片向量 ${d.image_vectors||0} 张 / ${d.image_items||0} 个素材 · 图片排队 ${d.image_queue||0}${rx.running?' · 正在重建索引…':''}${w.last_error?' · 最近错误：'+escHtml(w.last_error):''}</p>`;
}
function collectVectorPayload(){
  return {text_url: document.getElementById('vecTextUrl').value.trim(), text_model: document.getElementById('vecTextModel').value.trim(),
    clip_url: document.getElementById('vecClipUrl').value.trim(), timeout: document.getElementById('vecTimeout').value.trim(),
    image_enabled: document.getElementById('vecImgOn').checked};
}
async function testVectorConfig(){
  const m = document.getElementById('vecMsg'); m.textContent = '测试中…';
  const d = await (await fetch('/api/vector-config/test', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(collectVectorPayload())})).json();
  const parts = [];
  if(d.text) parts.push(d.text.ok ? `文本 ✓ ${d.text.dim} 维 ${d.text.ms}ms` : `文本 ✗ ${d.text.error||('HTTP '+d.text.http)}`);
  if(d.clip) parts.push(d.clip.ok ? `图文 ✓ ${d.clip.dim} 维 ${d.clip.ms}ms` : `图文 ✗ ${d.clip.error||d.clip.health_error||'失败'}`);
  m.textContent = parts.join(' ｜ ') || d.error || '';
  m.style.color = d.ok ? '#16a34a' : '#dc2626';
}
async function saveVectorConfig(){
  const m = document.getElementById('vecMsg'); m.textContent = '保存中…';
  const d = await (await fetch('/api/vector-config', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({...collectVectorPayload(), reindex: true})})).json();
  m.textContent = d.ok ? '已保存，后台正在重建向量索引' : (d.error||'保存失败');
  setTimeout(loadVectorConfig, 1500);
}
async function reindexVectors(){
  await fetch('/api/memory/reindex', {method:'POST'});
  document.getElementById('vecMsg').textContent = '后台正在重建索引…';
  setTimeout(loadVectorConfig, 1500);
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
  loadAiConfig(); loadResolverConfig(); loadRelay(true); loadMcpStatus(); loadVectorConfig(); loadStorage(); load();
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
      <div style="font-size:12px;color:#64748b;margin-top:4px">启动项路径：<code>${escHtml(d.vbs_path||'')}</code></div>`;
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
    // 客户展厅不再需要 OTP 登录，直接打开；OTP 改在点「创作者工作台」时验证（见 enterCreatorMode）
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
  if(!d.ok){ alert('OTP 绑定失败：'+(d.error||r.status)); return; }
  showAuth('📱 第一次用：扫码绑定 OTP', `<p>用手机验证器 App（Google / 微软验证器都行）扫下面二维码，扫完输 6 位数确认。</p>
    ${d.qr?`<img src="${d.qr}" style="width:220px;height:220px">`:'<p>二维码生成不了，手动输密钥：</p>'}
    <p>密钥：<code>${d.secret}</code>（也可手动输进验证器 App）</p>
    <input id="bindCode" placeholder="6 位验证码" maxlength="6" style="font-size:20px;width:160px">
    <button class="primary" onclick="doBind()">确认绑定</button> <span id="authMsg"></span>
    <p><button onclick="location.reload()">稍后再绑，返回展厅</button></p>`);
}
async function doBind(){
  const code=document.getElementById('bindCode').value.trim();
  const r=await fetch('/api/auth/bind',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code})});
  const d=await r.json();
  if(!d.ok){ document.getElementById('authMsg').textContent='失败：'+(d.error||r.status); return; }
  alert('绑定成功，以后进入创作者工作台都要输 OTP'); location.reload();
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
  return (arr||[]).filter(x=>!media || x.media===media || x.media==='both' || (Array.isArray(x.media) && x.media.includes(media))).map(x=>`<option value="${escHtml(x.id)}" ${x.id===cur?'selected':''}>${escHtml(x.name)}</option>`).join('');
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
    ${(it.keywords||[]).length?`<p class="muted">关键词：${(it.keywords||[]).map(escHtml).join('，')}</p>`:''}
    <div id="similarBox"></div>`;
  if(creator){
    html += `<div class="creator-only creator-panel">
      <h3>状态：${escHtml(STATUS_LABEL[it.analysis_status||'']||it.analysis_status)} ${it.analysis_mode?`<small>（${escHtml(it.analysis_mode)}）</small>`:''}</h3>
      ${it.analysis_error?`<p class="warn">${escHtml(it.analysis_error)}</p>`:''}
      ${it.user_note?`<pre class="note">${escHtml(it.user_note)}</pre>`:''}
      <p>素材来源：<select id="kindSel"><option value="" ${!it.source_kind?'selected':''}>未判定</option><option value="ai_generated" ${it.source_kind==='ai_generated'?'selected':''}>AI 生成</option><option value="real_shot" ${it.source_kind==='real_shot'?'selected':''}>实拍</option><option value="hybrid" ${it.source_kind==='hybrid'?'selected':''}>虚实合成（实拍 + AI）</option></select>
        <button type="button" class="btn-ghost" onclick="saveKind('${escHtml(it.id)}')">保存</button> <span id="kindMsg" class="muted"></span></p>
      ${it.original_prompt?`<h3>📜 原帖提示词原文 <small>（${escHtml(it.prompt_source||'原帖原文')}，一字不改，智能体不会覆盖）</small></h3><pre>${escHtml(it.original_prompt)}</pre>`
        :`<h3>通用提示词 <small>（来源：${escHtml(it.prompt_source||'—')}）</small></h3><pre>${escHtml(it.prompt||'（暂无，等待智能体拆解）')}</pre>`}
      ${(it.analysis_slots||{}).agent_prompt?`<h3>🤖 智能体拆解版 <small>（原文已保留，拆解结果另存）</small></h3><pre>${escHtml(it.analysis_slots.agent_prompt)}</pre>`:''}
      ${(it.analysis_slots||{}).cn_prompt_template?`<h3>🧩 中文复刻模板 <small>（${(it.analysis_slots.cn_prompt_template_source==='auto')?'按规则自动占位符化：{{核心主体}} 等替换成客户的内容':'智能体 / 创作者撰写'}）</small>
        <button type="button" class="btn-ghost sm" data-t="${escHtml(it.analysis_slots.cn_prompt_template)}" onclick="copyToClipboard(this.dataset.t,'已复制模板')">复制</button></h3><pre>${escHtml(it.analysis_slots.cn_prompt_template)}</pre>`:''}
      <p class="muted">剪辑手法：${escHtml(it.editing_technique||'—')} ｜ 配音：${escHtml(it.voice_tone||'—')} ｜ 字幕：${escHtml(it.subtitle_style||'—')} ｜ 贴纸：${escHtml(it.sticker_style||'—')}</p>
      ${renderBreakdown(it)}
      ${(()=>{
        const sl = it.analysis_slots || {};
        const hs = sl.hybrid_spec || {};
        const ais = sl.ai_production_spec || {};
        const ics = sl.image_commercial_spec || {};
        const parts = [];
        if(sl.en_prompt_template) parts.push(`<div><b>🌐 英文 AI 模板：</b><pre style="margin:4px 0">${escHtml(sl.en_prompt_template)}</pre></div>`);
        if(sl.negative_prompt) parts.push(`<div><b>🚫 负面防崩坏词：</b>${escHtml(sl.negative_prompt)}</div>`);
        if(ais && Object.keys(ais).length){
          parts.push(`<div><b>🎨 AI 视觉引擎规格：</b>介质=${escHtml(ais.art_medium||'—')} ｜ 推荐模型=${escHtml(ais.recommended_models||'—')}<br>布光材质：${escHtml(ais.lighting_and_material||'—')}<br>构图画幅：${escHtml(ais.composition_and_ratio||'—')}<br>生成链路：${escHtml(ais.recommended_workflow||'—')}<br>排版留白：${escHtml(ais.text_layout_tip||'—')}</div>`);
        }
        if(ics && Object.keys(ics).length){
          parts.push(`<div><b>🖼️ 商业图片与排版规格：</b>用途=${escHtml(ics.usage_type||'—')} ｜ 工艺=${escHtml(ics.product_integration_mode||'—')}<br>构图焦点：${escHtml(ics.composition_and_focus||'—')}<br>配色布光：${escHtml(ics.color_and_lighting||'—')}<br>文字安全区：${escHtml(ics.text_safe_zone||'—')}<br>精修排版：${escHtml(ics.retouch_and_design_steps||'—')}<br>客户素材：${escHtml(ics.client_material_needed||'—')}</div>`);
        }
        if(sl.hook_formula) parts.push(`<div><b>🎯 口播/标题公式：</b>${escHtml(sl.hook_formula)}</div>`);
        if(sl.storyboard_template) parts.push(`<div><b>🎞️ 15秒通用分镜：</b><pre style="margin:4px 0">${escHtml(sl.storyboard_template)}</pre></div>`);
        if(hs && Object.keys(hs).length){
          parts.push(`<div><b>🧩 虚实与实拍接单清单：</b>模式=${escHtml(hs.ai_intervention_mode||'无')} ｜ 门槛=${escHtml(hs.client_threshold||'—')}<br>实拍层：${escHtml(hs.real_shot_checklist||'—')}<br>AI 加工：${escHtml(hs.ai_generation_task||'无')} ｜ 切换机关：${escHtml(hs.transition_trigger||'无')}<br>防穿帮：${escHtml(hs.consistency_anchor||'—')}</div>`);
        }
        return parts.length ? `<div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px;margin:8px 0;font-size:12px;line-height:1.6">${parts.join('')}</div>` : '';
      })()}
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
      <p style="display:flex;gap:8px;flex-wrap:wrap">
        <a class="btn-ghost" href="/api/items/${encodeURIComponent(it.id)}/export.motion" download>📦 导出 .motion 模板</a>
        <button type="button" class="btn-ghost" onclick="deleteItem('${escHtml(it.id)}')">🗑 删除素材</button>
      </p>
    </div>`;
  }else{
    const cp = it._client_perms || window.__LG_CLIENT_PERMS__ || {};
    const sl = it.analysis_slots || {};
    const parts = [];
    if(cp.allow_shooting && (sl.shooting || sl.storyboard_template || sl.hook_formula)){
      const sh = sl.shooting || {};
      const lines = [];
      if(sl.hook_formula) lines.push(`<div><b>🎯 黄金钩子公式：</b>${escHtml(sl.hook_formula)}</div>`);
      if(sl.storyboard_template) lines.push(`<div><b>🎞️ 分镜骨架：</b><pre style="margin:4px 0">${escHtml(sl.storyboard_template)}</pre></div>`);
      if(sh.camera_setup) lines.push(`<div><b>🎥 机位与运镜：</b>${escHtml(sh.camera_setup)}</div>`);
      if(sh.scene_lighting) lines.push(`<div><b>💡 场景与布光：</b>${escHtml(sh.scene_lighting)}</div>`);
      if(sh.client_shoot_script) lines.push(`<div><b>📝 客户拍摄脚本：</b><pre style="margin:4px 0">${escHtml(sh.client_shoot_script)}</pre></div>`);
      if(lines.length) parts.push(`<div class="client-unlocked-box" style="background:#f0fdf4;border:1px solid #bbf7d0;border-radius:10px;padding:12px;margin:10px 0;font-size:13px;line-height:1.65"><h3 style="margin:0 0 8px">🎬 已为您开放 · 实拍拍摄方案</h3>${lines.join('')}</div>`);
    }
    if(cp.allow_ai_prompts && (it.prompt || sl.cn_prompt_template || Object.keys(it.recreate_prompts||{}).length)){
      const rp = it.recreate_prompts || {};
      const pLines = [];
      if(it.prompt) pLines.push(`<div><b>通用提示词：</b><pre style="margin:4px 0">${escHtml(it.prompt)}</pre></div>`);
      if(sl.cn_prompt_template) pLines.push(`<div><b>中文复刻模板：</b><pre style="margin:4px 0">${escHtml(sl.cn_prompt_template)}</pre></div>`);
      Object.entries(rp).forEach(([mk, mv])=>{
        const txt = typeof mv === 'string' ? mv : (mv && mv.text ? mv.text : '');
        if(txt) pLines.push(`<div><b>${escHtml(mk)}：</b><pre style="margin:4px 0">${escHtml(txt)}</pre></div>`);
      });
      if(pLines.length) parts.push(`<div class="client-unlocked-box" style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:10px;padding:12px;margin:10px 0;font-size:13px;line-height:1.65"><h3 style="margin:0 0 8px">✨ 已为您开放 · AI 生成提示词</h3>${pLines.join('')}</div>`);
    }
    if(parts.length) html += parts.join('');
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
  loadSimilar(it.id);
}
async function loadSimilar(id){
  const box = document.getElementById('similarBox'); if(!box) return;
  try{
    const d = await (await fetch('/api/items/'+encodeURIComponent(id)+'/similar?limit=8')).json();
    if(!d.ok || !d.available || !(d.items||[]).length){ box.innerHTML = ''; return; }
    (d.items||[]).forEach(x=>{ if(!items.find(y=>y.id===x.id)) items.push(x); });
    box.innerHTML = `<h3>🖼️ 画面相似的案例</h3><div class="sim-row">${d.items.map(x=>`<div class="sim-card" data-id="${escHtml(x.id)}" onclick="show(this.dataset.id)">
      <img src="${escHtml(fileUrl(x.preview_path||x.frame_middle))}"><span>${escHtml((x.title||'').slice(0,14))}</span><small>${escHtml(String(x.similarity||''))}</small></div>`).join('')}</div>`;
  }catch(_){ box.innerHTML=''; }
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
      <button type="button" class="btn-ghost sm rate-btn" onclick="ratePack('${escHtml(id)}','recreate:${escHtml(rc.model||'')}',1)">${ICON_THUMB_UP} 好用</button>
      <button type="button" class="btn-ghost sm rate-btn" title="不好用" onclick="ratePack('${escHtml(id)}','recreate:${escHtml(rc.model||'')}',-1)">${ICON_THUMB_DOWN} 不好用</button></span></div>
      <pre>${escHtml(rc.text||'')}</pre>
      ${rc.negative?`<p class="muted">负向提示词：${escHtml(rc.negative)}</p>`:''}
      ${rc.note?`<p class="warn">${escHtml(rc.note)}</p>`:''}
      ${rc.params&&rc.params.syntax?`<p class="muted">参数：${escHtml(rc.params.syntax)}</p>`:''}</div>
    ${ew?`<div class="pack-box"><div class="pack-head"><b>🎬 AI 操控 ${escHtml(ew.tool_name||'')} 工作流</b><small>${escHtml(srcLabel(ew.source))}</small>
      <span><button type="button" class="btn-ghost sm" onclick="copyToClipboard(lastPack.edit_workflow.text, '已复制工作流')">复制</button>
      <button type="button" class="btn-ghost sm rate-btn" onclick="ratePack('${escHtml(id)}','edit:${escHtml(ew.tool||'')}',1)">${ICON_THUMB_UP} 好用</button>
      <button type="button" class="btn-ghost sm rate-btn" title="不好用" onclick="ratePack('${escHtml(id)}','edit:${escHtml(ew.tool||'')}',-1)">${ICON_THUMB_DOWN} 不好用</button></span></div>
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
let aiSearchSeq = 0;
function renderAiResult(d, pending){
  const box = document.getElementById('aiResult');
  (d.recommendations||[]).forEach(x=>{ if(!items.find(y=>y.id===x.id)) items.push(x); });
  const s = d.suggestion;
  const secs = d.elapsed_ms ? `（${(d.elapsed_ms/1000).toFixed(1)} 秒）` : '';
  box.innerHTML = `<div class="ai-head"><h3>✨ 为你找到 ${(d.recommendations||[]).length} 个贴合案例</h3><small class="muted">${escHtml(d.mode||'')}${secs}${pending?' · <span class="ai-pending">AI 正在精排并写推荐理由…</span>':''}</small>
      <button type="button" class="btn-ghost sm" onclick="document.getElementById('aiResult').style.display='none'">收起</button></div>
    ${s && !pending && isCreatorView()?`<p><b>剪辑手法：</b>${escHtml(s.editing_technique||'')} ｜ <b>配音：</b>${escHtml(s.voice_tone||'')} ｜ <b>字幕：</b>${escHtml(s.subtitle_style||'')} ｜ <b>贴纸：</b>${escHtml(s.sticker_style||'')}</p><p class="muted">${escHtml(s.reason||'')}</p>`:''}
    <div class="ai-recs">${(d.recommendations||[]).map(x=>`<div class="ai-rec" data-id="${escHtml(x.id)}" onclick="show(this.dataset.id)">
      <img src="${escHtml(fileUrl(x.preview_path||x.frame_middle))}"><div><b>${escHtml(x.title||'')}</b><p class="muted">${escHtml(x.l2||'')} / ${escHtml(x.l3||'')}</p><p>${escHtml(x.reason||'')}</p></div></div>`).join('') || '<p class="muted">暂无贴合的案例，换个说法试试</p>'}</div>`;
}
async function aiSearchCall(q, stage){
  const r = await fetch('/api/ai-search',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({query:q, stage})});
  let d; try{ d = await r.json(); }catch(_){ throw new Error(`服务器返回 HTTP ${r.status}`); }
  if(!r.ok || !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
}
async function aiSearch(){
  const q = document.getElementById('aiQuery').value.trim(); if(!q){ alert('请先输入需求'); return; }
  const seq = ++aiSearchSeq;
  const box = document.getElementById('aiResult'); box.style.display='block'; box.innerHTML='正在检索贴合的案例…';
  // 第一步：快速结果（关键词 + 向量，不调用大模型），通常 1 秒内出来
  let fast = null;
  try{ fast = await aiSearchCall(q, 'fast'); if(seq === aiSearchSeq) renderAiResult(fast, true); }
  catch(e){ if(seq === aiSearchSeq) box.innerHTML = '正在理解你的需求、检索贴合的案例…'; }
  // 第二步：AI 解析 + 精排（有超时回退），完成后替换
  try{
    const full = await aiSearchCall(q, 'full');
    if(seq === aiSearchSeq) renderAiResult(full, false);
  }catch(e){
    if(seq !== aiSearchSeq) return;
    if(fast){ renderAiResult({...fast, mode: (fast.mode||'') + ' · AI 精排失败：' + (e.message||e)}, false); }
    else box.innerHTML = '搜索失败：' + escHtml(e.message || e);
  }
}

// ---------- 以图搜图（需配置图文向量服务） ----------
function pickSearchImage(){ document.getElementById('imgSearchFile')?.click(); }
async function imageSearch(input){
  const f = input.files && input.files[0]; if(!f) return;
  const box = document.getElementById('aiResult'); box.style.display='block'; box.innerHTML='正在按画面找相似案例…';
  const fd = new FormData(); fd.append('file', f);
  try{
    const r = await fetch('/api/image-search', {method:'POST', body: fd});
    const d = await r.json();
    if(!d.ok){ box.innerHTML = escHtml(d.error || '没找到相似案例'); return; }
    if(d.hint && !(d.recommendations||[]).length){ box.innerHTML = `<p class="muted">🖼️ ${escHtml(d.hint)}</p>`; return; }
    renderSearchResults(d, '🖼️ 画面相似的案例');
  }catch(e){ box.innerHTML = '搜索失败：' + escHtml(e?.message || e); }
  finally{ input.value = ''; }
}
function renderSearchResults(d, title){
  const box = document.getElementById('aiResult');
  (d.recommendations||[]).forEach(x=>{ if(!items.find(y=>y.id===x.id)) items.push(x); });
  box.innerHTML = `<div class="ai-head"><h3>${escHtml(title)}：${(d.recommendations||[]).length} 个</h3><small class="muted">${escHtml(d.mode||'')}</small>
      <button type="button" class="btn-ghost sm" onclick="document.getElementById('aiResult').style.display='none'">收起</button></div>
    <div class="ai-recs">${(d.recommendations||[]).map(x=>`<div class="ai-rec" data-id="${escHtml(x.id)}" onclick="show(this.dataset.id)">
      <img src="${escHtml(fileUrl(x.preview_path||x.frame_middle))}"><div><b>${escHtml(x.title||'')}</b><p class="muted">${escHtml(x.l2||'')} / ${escHtml(x.l3||'')}</p><p>${escHtml(x.reason||'')}</p></div></div>`).join('') || '<p class="muted">暂无相似案例</p>'}</div>`;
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
  const forceClient = new URLSearchParams(location.search).get('view') === 'client';
  if(!forceClient && st.unlocked && localStorage.getItem('linggan_view_mode') === 'creator'){
    setViewMode('creator');
    loadAiConfig(); loadResolverConfig(); loadRelay(); loadMcpStatus(); loadVectorConfig(); loadStorage(); loadAutostart(); loadCreatorPwdBox(); loadBackupBox();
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


// ---------- 实拍视频拆解报告（v3.3）----------
// 评价按钮用内联 SVG：不依赖系统 emoji 字体（部分 Windows 字体下 👎 会显示成白色 / 单色）
const ICON_THUMB_UP = '<svg class="rate-ico" viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path fill="#16a34a" d="M2 21h4V9H2v12zm20-11a2 2 0 0 0-2-2h-6.3l1-4.6.03-.32a1.5 1.5 0 0 0-.44-1.06L13.2 1 6.6 7.6A2 2 0 0 0 6 9v10a2 2 0 0 0 2 2h9a2 2 0 0 0 1.84-1.22l3.02-7.05A2 2 0 0 0 22 12v-2z"/></svg>';
const ICON_THUMB_DOWN = '<svg class="rate-ico" viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path fill="#dc2626" d="M22 3h-4v12h4V3zM2 14a2 2 0 0 0 2 2h6.3l-1 4.6-.03.32c0 .4.17.78.44 1.06L10.8 23l6.6-6.6A2 2 0 0 0 18 15V5a2 2 0 0 0-2-2H7a2 2 0 0 0-1.84 1.22L2.14 11.27A2 2 0 0 0 2 12v2z"/></svg>';
const CT_LABEL = {event:'突发 / 不可重拍（只拆后期包装）', staged:'可重拍（后期包装 + 拍摄手法）'};
const PP_LABEL = [['editing_tricks','✂️ 剪辑包装手法'],['visual_effects','✨ 画面特效'],['captions','🔤 字幕特效'],['stickers','🏷️ 贴纸特效'],
  ['voice','🎙️ 配音音色'],['sfx','🔔 音效'],['bgm','🎵 背景音乐'],['narration','📝 配音叙事文案']];
const SH_LABEL = [['shot_list','镜头清单'],['camera_setup','机位与运镜'],['talent','出镜方式'],['product_display','产品展示'],
  ['scene_lighting','场景与光线'],['performance','表演与口播节奏'],['client_shoot_script','给客户的拍摄脚本']];
const BD_CN = {fit_scene:'适配画面',trigger:'触发时机',ref_t:'原片参考',role:'镜头角色',phase:'叙事阶段',
  applicable_scenes:'适配画面',usage_rule:'套用规则',
  how:'做法',params:'参数',position:'位置',motion:'动效',purpose:'作用',style:'样式',speaker:'说话人',size:'景别',
  camera:'机位/运镜',talent:'人物',duration:'建议时长',source:'声音来源',timbre:'音色',pace:'语速',emotion:'情绪',mix:'混音',
  tts_suggestion:'推荐配音音色',bpm_feel:'节奏',entry:'切入时机',beat_sync:'卡点画面',ducking:'人声闪避',title_bar:'顶部标题条',
  subtitle:'底部字幕',emphasis:'关键词强调',items:'屏幕花字/文案示例',font:'字体',transcript:'叙事段落与原片参考',structure:'叙事结构',
  copy_template:'可复用文案模板'};
const BD_MAIN = ['trick','effect','element','sound','text','line','shot'];
function bdEmpty(v){
  if(v===null||v===undefined) return true;
  if(typeof v==='string') return !v.trim();
  if(Array.isArray(v)) return !v.some(x=>!bdEmpty(x));
  if(typeof v==='object') return Object.values(v).every(bdEmpty);
  return false;
}
function bdEv(ev){ return ev ? ` <span class="bd-ev ${ev.includes('推断')?'guess':'seen'}">${escHtml(ev)}</span>` : ''; }
function bdEntry(x){
  if(x===null||typeof x!=='object') return escHtml(String(x));
  const role = x.role || x.phase || '';
  const fit = x.fit_scene || x.trigger || '';
  const refT = x.ref_t || x.t || x.time || '';
  const main = BD_MAIN.map(k=>x[k]).filter(Boolean).join('；');
  const skip = ['fit_scene','trigger','role','phase','ref_t','t','time','evidence',...BD_MAIN];
  const rest = Object.entries(x).filter(([k,v])=>!skip.includes(k) && !bdEmpty(v))
    .map(([k,v])=>`${BD_CN[k]||k}：${typeof v==='object'?JSON.stringify(v):v}`).join('；');
  const badge = (role && fit) ? `${role} · 适配：${fit}` : (fit ? `适配：${fit}` : role);
  const head = badge ? `<code>${escHtml(String(badge))}</code> ` : (refT ? `<code>${escHtml(String(refT))}</code> ` : '');
  const refTag = (badge && refT) ? ` <span class="muted">（原片参考 ${escHtml(String(refT))}）</span>` : '';
  return `${head}${escHtml(main)}${rest?` <span class="muted">${escHtml(rest)}</span>`:''}${refTag}${bdEv(x.evidence)}`;
}
function bdVal(v){
  if(bdEmpty(v)) return '<span class="muted">—</span>';
  if(Array.isArray(v)) return '<ul class="bd-list">' + v.filter(x=>!bdEmpty(x)).map(x=>`<li>${bdEntry(x)}</li>`).join('') + '</ul>';
  if(typeof v==='object') return '<div class="bd-kv">' + Object.entries(v).filter(([k,x])=>k!=='evidence' && !bdEmpty(x))
    .map(([k,x])=>`<div><b>${escHtml(BD_CN[k]||k)}：</b>${(typeof x==='object')?bdVal(x):escHtml(String(x))}</div>`).join('') + bdEv(v.evidence) + '</div>';
  return escHtml(String(v));
}
function renderBreakdown(it){
  if(it.media_type!=='video' || !['real_shot','hybrid'].includes(it.source_kind||'')) return '';
  const sl = it.analysis_slots || {};
  const ct = sl.content_type || '';
  const pp = sl.post_production || {};
  const sh = sl.shooting || {};
  const kfs = sl.keyframes || [];
  const tr = sl.transcript || {};
  const miss = sl.breakdown_missing || [];
  const sel = `<select id="ctSel"><option value="" ${!ct?'selected':''}>未判定</option>
      <option value="event" ${ct==='event'?'selected':''}>${CT_LABEL.event}</option>
      <option value="staged" ${ct==='staged'?'selected':''}>${CT_LABEL.staged}</option></select>
    <button type="button" class="btn-ghost sm" onclick="saveContentType('${escHtml(it.id)}')">保存</button> <span id="ctMsg" class="muted"></span>`;
  let h = `<div class="bd-box"><h3>🎬 实拍视频拆解报告 <small>（第一层：按适配画面与语境触发拆解，跨剧情/跨时长可直接复用）</small></h3>
    <p><b>内容类型：</b>${sel}${sl.content_type_reason?`<br><span class="muted">理由：${escHtml(sl.content_type_reason)}</span>`:''}</p>`;
  if(miss.length) h += `<p class="warn">⚠ 待补充：${miss.map(escHtml).join('；')}</p>`;
  if(kfs.length) h += `<div class="kf-row">${kfs.map((k,i)=>`<figure><img src="${escHtml(fileUrl(k.path))}" onclick="openLightbox(this.src)" loading="lazy"><figcaption>${escHtml(String(k.t))}s${k.kind==='scene'?' · 切镜':''}</figcaption></figure>`).join('')}</div>`;
  const anyPP = PP_LABEL.some(([k])=>!bdEmpty(pp[k]));
  if(anyPP){
    h += '<div class="bd-grid">' + PP_LABEL.map(([k,label])=>`<div class="bd-item${bdEmpty(pp[k])?' bd-missing':''}"><h4>${label}</h4>${bdVal(pp[k])}</div>`).join('') + '</div>';
  }else{
    h += '<p class="muted">智能体还没有回写后期包装拆解（字幕 / 贴纸 / 配音 / 音效 / 叙事文案）。</p>';
  }
  if(ct==='staged'){
    h += '<h4 style="margin:10px 0 4px">📷 拍摄手法</h4><div class="bd-grid">' + SH_LABEL.map(([k,label])=>`<div class="bd-item${bdEmpty(sh[k])?' bd-missing':''}"><h4>${label}</h4>${bdVal(sh[k])}</div>`).join('') + '</div>';
  }
  if((tr.segments||[]).length){
    h += `<details style="margin-top:8px"><summary>🎙️ 自动语音转写（${escHtml(tr.engine||'')}，${tr.segments.length} 句，未经校对）</summary><pre>${escHtml(tr.segments.map(s=>`[${s.start}-${s.end}s] ${s.text}`).join('\n'))}</pre></details>`;
  }else if(tr.note){
    h += `<p class="muted">🎙️ 自动语音转写：${escHtml(tr.note)}</p>`;
  }
  return h + '</div>';
}
async function saveContentType(id){
  const v = document.getElementById('ctSel').value;
  const r = await fetch('/api/items/'+encodeURIComponent(id)+'/meta', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({content_type:v})});
  const d = await r.json();
  const m = document.getElementById('ctMsg'); if(m) m.textContent = d.ok ? '已保存' : ('失败：'+(d.error||r.status));
  if(d.ok){ const i = items.findIndex(x=>x.id===id); if(i>=0) items[i] = {...items[i], ...d}; show(id); }
}

// ---------- 语音转写设置（v3.5：硅基流动/Groq 一键预设 + 拉取筛选模型 + 代理 + 测速） ----------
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
      ${presets.map(m=>`<button type="button" class="set-btn" data-m="${escHtml(m)}" onclick="pickAsrModel(this.dataset.m)">${escHtml(m)}</button>`).join('')}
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
  if(chips) chips.innerHTML = presets.map(m=>`<button type="button" class="set-btn" data-m="${escHtml(m)}" onclick="pickAsrModel(this.dataset.m)">${escHtml(m)}</button>`).join('');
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
  if(chips) chips.innerHTML = models.slice(0, 16).map(x=>`<button type="button" class="set-btn" data-m="${escHtml(x)}" onclick="pickAsrModel(this.dataset.m)">${escHtml(x)}</button>`).join('');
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
}

// 打开设置 / 进入工作台时，向量设置加载完顺带加载语音转写设置
const _loadVectorConfigOrig = loadVectorConfig;
loadVectorConfig = async function(){ await _loadVectorConfigOrig(); loadAsrConfig(); };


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
  const bEl = document.getElementById('monTikhubBudget');
  if(bEl) bEl.value = (cfg.tikhub_budget_rmb !== undefined && cfg.tikhub_budget_rmb !== null) ? cfg.tikhub_budget_rmb : 20;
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
  const body = {
    enabled: document.getElementById('monEnabled')?.checked !== false,
    interval_minutes: Number(document.getElementById('monInterval')?.value || 15),
    disk_warn_mb: Number(document.getElementById('monDiskWarn')?.value || 1024),
    tikhub_budget_rmb: Number(document.getElementById('monTikhubBudget')?.value ?? 20),
  };
  const d = await (await fetch('/api/monitor/config', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)})).json();
  if(m){ m.style.color = d.ok ? '#16a34a' : '#dc2626'; m.textContent = d.ok ? '已保存（含 TikHub 预算上限）' : '保存失败'; }
}


// ========== v3.7：每日热门风向（分平台缓存 + 自动采集周期设置） ==========
let cachedTrendItems = [];
let currentTrendPlatform = '';
let cachedTrendSummary = {};

function renderTrendsConfigBox(d){
  const cfg = d.config || {};
  const plats = d.platforms || [
    {id:'douyin', label:'抖音热门'}, {id:'xiaohongshu', label:'小红书热门'},
    {id:'bilibili', label:'B站热门'}, {id:'tiktok', label:'TikTok 热门'}
  ];
  const selPlats = new Set(cfg.platforms || ['douyin', 'xiaohongshu']);
  const badge = document.getElementById('trendsCfgBadge');
  if(badge){
    badge.style.color = cfg.auto_daily ? '#16a34a' : '#64748b';
    badge.textContent = cfg.auto_daily ? `已开启 · 每 ${cfg.interval_hours || 24} 小时采集 ${selPlats.size} 个平台` : '已关闭自动采集';
  }
  const box = document.getElementById('trendsCfgBox');
  if(!box) return;
  const iv = Number(cfg.interval_hours || 24);
  box.innerHTML = `
    <div class="set-row">
      <label><input type="checkbox" id="trCfgAutoDaily" ${cfg.auto_daily ? 'checked' : ''}> <b>启用定时自动采集热门榜单</b>（到点自动刷新，客户展厅 0 消耗）</label>
    </div>
    <div class="set-row">
      <label>采集周期：<select id="trCfgIntervalPreset" class="set-input" style="width:auto" onchange="const el=document.getElementById('trCfgInterval');if(this.value!=='custom'&&el)el.value=this.value">
        <option value="6" ${iv===6?'selected':''}>每 6 小时</option>
        <option value="12" ${iv===12?'selected':''}>每 12 小时</option>
        <option value="24" ${iv===24?'selected':''}>每日一次（24 小时）</option>
        <option value="48" ${iv===48?'selected':''}>每 2 天（48 小时）</option>
        <option value="72" ${iv===72?'selected':''}>每 3 天（72 小时）</option>
        <option value="custom" ${![6,12,24,48,72].includes(iv)?'selected':''}>自定义小时数</option>
      </select></label>
      <label>周期（小时）<input id="trCfgInterval" type="number" min="1" max="720" value="${iv}" class="set-input" style="width:76px"></label>
      <label>每日首选时段（点）<input id="trCfgHour" type="number" min="0" max="23" value="${Number(cfg.refresh_hour ?? 8)}" class="set-input" style="width:68px"></label>
      <label>默认打开展示：<select id="trCfgDefaultPlat" class="set-input" style="width:auto">
        ${plats.map(p=>`<option value="${escHtml(p.id)}" ${cfg.default_platform===p.id?'selected':''}>${escHtml(p.label)}</option>`).join('')}
      </select></label>
    </div>
    <div class="set-row">
      <span style="font-weight:600">采集哪些平台：</span>
      ${plats.map(p=>`<label style="display:inline-flex;align-items:center;gap:4px;padding:3px 10px;border:1px solid #cbd5e1;border-radius:999px;background:#fff;cursor:pointer"><input type="checkbox" name="trCfgPlat" value="${escHtml(p.id)}" ${selPlats.has(p.id)?'checked':''}> ${escHtml(p.label)}</label>`).join('')}
    </div>
    <div class="set-row">
      <button type="button" class="set-btn primary" onclick="saveTrendsConfig(false)">保存热门采集设置</button>
      <button type="button" class="set-btn" onclick="saveTrendsConfig(true)">💾 保存并立即采集已选平台</button>
      <span id="trCfgMsg" class="muted"></span>
    </div>`;
}
async function loadTrendsConfig(){
  try{
    const d = await (await fetch('/api/trends/config')).json();
    if(d.ok) renderTrendsConfigBox(d);
  }catch(_){}
}
async function saveTrendsConfig(runNow){
  const msg = document.getElementById('trCfgMsg');
  const plats = Array.from(document.querySelectorAll('input[name="trCfgPlat"]:checked')).map(el=>el.value);
  if(!plats.length){
    if(msg){ msg.style.color='#dc2626'; msg.textContent='请至少勾选 1 个采集平台'; }
    return;
  }
  const body = {
    auto_daily: !!document.getElementById('trCfgAutoDaily')?.checked,
    interval_hours: Number(document.getElementById('trCfgInterval')?.value || 24),
    refresh_hour: Number(document.getElementById('trCfgHour')?.value ?? 8),
    default_platform: document.getElementById('trCfgDefaultPlat')?.value || plats[0],
    platforms: plats,
  };
  if(msg){ msg.style.color='#2563eb'; msg.textContent='正在保存…'; }
  const r = await fetch('/api/trends/config', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  const d = await r.json();
  if(!d.ok){
    if(msg){ msg.style.color='#dc2626'; msg.textContent = d.error || '保存失败'; }
    return;
  }
  await loadTrendsConfig();
  const msg2 = document.getElementById('trCfgMsg');
  if(runNow){
    if(msg2){ msg2.style.color='#2563eb'; msg2.textContent=`已保存，正在采集 ${plats.join('、')}…`; }
    const dr = await (await fetch('/api/trends/refresh', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({platform:'all'})})).json();
    if(msg2){ msg2.style.color = dr.ok ? '#16a34a' : '#dc2626'; msg2.textContent = dr.note || dr.error || '采集完成'; }
  }else if(msg2){
    msg2.style.color='#16a34a'; msg2.textContent=`已保存（每 ${d.config.interval_hours} 小时采集 ${d.config.platforms.length} 个平台）`;
  }
}

function renderTrendPlatformTabs(platforms, activePlat, summary){
  cachedTrendSummary = summary || cachedTrendSummary || {};
  const tabs = document.getElementById('trendsTabs');
  const plats = platforms || [
    {id:'douyin', label:'抖音热门'}, {id:'xiaohongshu', label:'小红书热门'},
    {id:'bilibili', label:'B站热门'}, {id:'tiktok', label:'TikTok 热门'}
  ];
  if(tabs){
    tabs.innerHTML = plats.map(p=>{
      const info = cachedTrendSummary[p.id] || {};
      const cnt = Number(info.count || 0);
      const badgeTxt = cnt > 0 ? ` (${cnt})` : ' · 未采集';
      const on = activePlat === p.id ? 'on' : '';
      return `<button type="button" class="${on}" onclick="switchTrendPlatform('${escHtml(p.id)}')">${escHtml(p.label)}<small style="opacity:.8">${escHtml(badgeTxt)}</small></button>`;
    }).join('');
  }
  const sel = document.getElementById('trPlatform');
  if(sel && activePlat) sel.value = activePlat;
}

function openTrendsModal(){
  const m = document.getElementById('trendsModal');
  if(m){ m.style.display = 'block'; loadCachedTrends(currentTrendPlatform); }
}
function closeTrendsModal(){
  const m = document.getElementById('trendsModal');
  if(m) m.style.display = 'none';
}
function switchTrendPlatform(pid){
  if(!pid) return;
  currentTrendPlatform = pid;
  loadCachedTrends(pid);
}
function renderTrendsGrid(itemsArr, updatedAt, note, activePlat, platforms, summary){
  cachedTrendItems = itemsArr || [];
  if(activePlat) currentTrendPlatform = activePlat;
  if(platforms || summary || activePlat) renderTrendPlatformTabs(platforms, currentTrendPlatform, summary);
  const up = document.getElementById('trendsUpdated');
  if(up && updatedAt !== null && updatedAt !== undefined) up.textContent = updatedAt ? (`更新于 ${updatedAt}` + (note ? ` · ${note}` : '')) : (note || '');
  const box = document.getElementById('trendsGrid');
  if(!box) return;
  const creator = isCreatorView();
  box.innerHTML = cachedTrendItems.map((it, idx)=>{
    const cover = it.is_local_cover ? fileUrl(it.cover) : (it.cover || '');
    const src = safeUrl(it.source_url);
    const inCart = selectedCart.has(it.id);
    return `<div class="card" style="cursor:default">
      ${cover ? `<img src="${escHtml(cover)}" loading="lazy" referrerpolicy="no-referrer" style="height:165px" onerror="this.onerror=null;this.style.opacity='0.15'">` : ''}
      <span class="media-badge">🔥 ${escHtml(it.hot_value || ('TOP '+(idx+1)))}</span>
      <div class="body">
        <h3 style="font-size:14px;margin:0 0 6px">${escHtml(it.title || '热门参考')}</h3>
        <div style="margin-bottom:6px">
          <span class="tag">${escHtml(it.platform || '')}</span>
          <span class="tag">${escHtml(it.category || '')}</span>
          ${it.author ? `<span class="muted">@${escHtml(it.author)}</span>` : ''}
        </div>
        <div class="card-footer-actions">
          ${src ? `<a href="${escHtml(src)}" target="_blank" rel="noopener noreferrer">▶ 看原片</a>
          <button type="button" data-url="${escHtml(src)}" onclick="openQrModal(event, this.dataset.url)">📱 扫码</button>` : '<span class="muted">本库案例</span>'}
          ${creator && src ? `<button type="button" onclick="dropTrendToQueue(${idx})">➕ 入待处理</button>` : ''}
        </div>
      </div>
      <button type="button" class="cart-btn ${inCart?'selected':''}" data-id="${escHtml(it.id)}" onclick="toggleTrendCart(event, ${idx})">${inCart?'✓ 已加入意向单':'+ 加入意向单'}</button>
    </div>`;
  }).join('') || '<p class="empty">暂无热门数据</p>';
}
async function loadCachedTrends(platform){
  const box = document.getElementById('trendsGrid');
  if(box) box.innerHTML = '<p class="muted" style="padding:16px">正在加载热门缓存…</p>';
  try{
    const qs = platform ? ('?platform=' + encodeURIComponent(platform)) : '';
    const d = await (await fetch('/api/trends' + qs)).json();
    if(d.ok) renderTrendsGrid(d.items || [], d.updated_at, d.note, d.platform, d.platforms, d.cached_platforms);
  }catch(e){ if(box) box.innerHTML = '<p class="warn">加载失败</p>'; }
}
async function refreshDailyTrends(mode){
  const msg = document.getElementById('trMsg');
  const plat = mode === 'all' ? 'all' : (document.getElementById('trPlatform')?.value || currentTrendPlatform || 'douyin');
  if(msg){ msg.style.color='#2563eb'; msg.textContent = (plat==='all') ? '正在批量采集所有已选平台榜单…' : `正在刷新 ${plat} 榜单…`; }
  const d = await (await fetch('/api/trends/refresh', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({platform:plat})})).json();
  if(d.ok){
    renderTrendsGrid(d.items || [], d.updated_at, d.note, d.platform || (plat==='all' ? currentTrendPlatform : plat), d.platforms, d.cached_platforms);
    if(msg){ msg.style.color='#16a34a'; msg.textContent=d.note || '已更新'; }
  }else{
    if(d.cached_platforms) renderTrendPlatformTabs(d.platforms, d.platform || currentTrendPlatform, d.cached_platforms);
    if(msg){ msg.style.color='#dc2626'; msg.textContent=d.error || '刷新失败'; }
  }
}
async function searchCreatorTrends(){
  const kw = (document.getElementById('trKeyword')?.value || '').trim();
  const plat = document.getElementById('trPlatform')?.value || currentTrendPlatform || 'douyin';
  const msg = document.getElementById('trMsg');
  if(!kw){ alert('请先输入关键词'); return; }
  if(msg){ msg.style.color='#2563eb'; msg.textContent='正在实时拉取…'; }
  const d = await (await fetch('/api/trends/search', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({keyword:kw, platform:plat})})).json();
  if(d.ok){
    renderTrendsGrid(d.items || [], d.updated_at, d.note, plat, null, cachedTrendSummary);
    if(msg){ msg.style.color='#16a34a'; msg.textContent=d.note || '拉取完成'; }
  }else{
    if(msg){ msg.style.color='#dc2626'; msg.textContent=d.error || '拉取失败'; }
  }
}
function toggleTrendCart(ev, idx){
  if(ev) ev.stopPropagation();
  const it = cachedTrendItems[idx]; if(!it) return;
  if(selectedCart.has(it.id)){ selectedCart.delete(it.id); }
  else{
    selectedCart.set(it.id, {
      title: it.title || '热门参考',
      preview: it.is_local_cover ? it.cover : '',
      media_type: 'video',
      requirement: '',
      files: '',
      source_url: it.source_url || '',
    });
  }
  updateCartUI();
  renderTrendsGrid(cachedTrendItems, null, '');
}
async function dropTrendToQueue(idx){
  const it = cachedTrendItems[idx]; if(!it || !it.source_url) return;
  const r = await fetch('/api/items', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({url: it.source_url, title: it.title || '', note: '来自每日热门风向'})});
  const d = await r.json();
  if(d.ok){ alert(`已加入待处理队列（编号 ${d.id}）`); loadQueue(); }
  else alert('入队失败：' + (d.error || r.status));
}

async function submitProposal(){
  const payload = {
    shop_name: document.getElementById('pShop').value.trim(),
    industry: document.getElementById('pIndustry').value,
    platform: document.getElementById('pPlatform').value,
    contact: (document.getElementById('pContact')?.value || '').trim(),
    selling_points: document.getElementById('pSelling').value.trim(),
    items: Array.from(selectedCart.entries()).map(([id, v])=>({
      item_id: id, requirement: v.requirement, files: v.files,
      source_url: v.source_url || '', title: v.title || ''
    }))
  };
  const btn = document.getElementById('propSubmit'); if(btn){ btn.disabled = true; btn.textContent = '生成中…'; }
  try{
    const r = await fetch('/api/proposals', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    const d = await r.json();
    if(!d.ok){ alert('提交失败：' + (d.error || r.status)); return; }
    renderProposal(d.proposal);
    if(isCreatorView()){ loadOrdersBadge(); loadQueue(); }
  }finally{ if(btn){ btn.disabled = false; btn.textContent = '✨ 提交意向单，生成确认单'; } }
}

let orderStatusFilter = 'active';
const ORD_STATUS_MAP = {
  new: ['新提交', '#dc2626', '#fee2e2'],
  confirmed: ['已确认', '#2563eb', '#dbeafe'],
  in_progress: ['制作中', '#d97706', '#fef3c7'],
  delivered: ['已交付', '#0d9488', '#ccfbf1'],
  closed: ['已完结', '#16a34a', '#dcfce7'],
};
function updateOrdersBadge(n){
  const el = document.getElementById('ordersCount');
  if(el) el.textContent = n || 0;
}
async function loadOrdersBadge(){
  if(!isCreatorView()) return;
  try{
    const d = await (await fetch('/api/proposals?limit=1')).json();
    if(d.ok) updateOrdersBadge(d.pending_orders || 0);
  }catch(_){}
}
function openOrdersModal(){
  const m = document.getElementById('ordersModal');
  if(m){ m.style.display = 'block'; loadOrders(); }
}
function closeOrdersModal(){
  const m = document.getElementById('ordersModal');
  if(m) m.style.display = 'none';
  loadOrdersBadge();
}
function setOrderFilter(st){
  orderStatusFilter = st;
  document.getElementById('ordTabActive')?.classList.toggle('on', st==='active');
  document.getElementById('ordTabClosed')?.classList.toggle('on', st==='closed');
  document.getElementById('ordTabAll')?.classList.toggle('on', st==='');
  loadOrders();
}
async function loadOrders(){
  const box = document.getElementById('ordersList');
  if(!box) return;
  const q = (document.getElementById('ordQ')?.value || '').trim();
  const p = new URLSearchParams({limit: 100, status: orderStatusFilter, q});
  const d = await (await fetch('/api/proposals?' + p)).json();
  if(!d.ok){ box.innerHTML = '<p class="warn">读取订单失败</p>'; return; }
  updateOrdersBadge(d.pending_orders || 0);
  const rows = d.proposals || [];
  const sum = document.getElementById('ordersSummary');
  if(sum) sum.textContent = `当前筛选共 ${rows.length} 单 · 未完结 ${d.pending_orders || 0} 单`;
  box.innerHTML = rows.map(rec=>{
    const c = rec.client || {};
    const st = rec.status || 'new';
    const [lbl, fg, bg] = ORD_STATUS_MAP[st] || ORD_STATUS_MAP.new;
    const titles = (rec.item_titles || []).filter(Boolean).join('、') || '通用推广方向';
    return `<div style="border:1px solid #e2e8f0;border-radius:12px;padding:12px;margin-bottom:10px;background:#fff">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
        <div>
          <b style="font-size:15px">${escHtml(c.shop_name || '未命名客户')}</b>
          <span class="tag">${escHtml(c.industry || '通用')}</span>
          <span class="tag">${escHtml(c.platform || '')}</span>
          <span class="muted">单号：${escHtml(rec.id)} · ${escHtml(rec.created_at || '')}</span>
        </div>
        <span style="padding:3px 10px;border-radius:999px;font-size:12px;font-weight:700;color:${fg};background:${bg}">${lbl}</span>
      </div>
      <div class="muted" style="margin:6px 0">
        联系方式：${escHtml(c.contact || '未留')} ｜ 卖点：${escHtml(c.selling_points || '—')}<br>
        意向案例：${escHtml(titles)}
        ${rec.closed_at ? `<br>完结时间：${escHtml(rec.closed_at)}` : ''}
      </div>
      <div class="set-row" style="margin:6px 0 0">
        <button type="button" class="set-btn primary" onclick="viewOrderDetail('${escHtml(rec.id)}')">📄 查看确认单 & 执行包</button>
        ${st!=='in_progress' && st!=='closed' ? `<button type="button" class="set-btn" onclick="changeOrderStatus('${escHtml(rec.id)}','in_progress')">🛠️ 接单制作</button>` : ''}
        ${st!=='closed' ? `<button type="button" class="set-btn" style="background:#dcfce7;color:#166534;border-color:#bbf7d0" onclick="changeOrderStatus('${escHtml(rec.id)}','closed')">✅ 完结订单</button>` : `<button type="button" class="set-btn" onclick="changeOrderStatus('${escHtml(rec.id)}','in_progress')">↩ 重新打开</button>`}
        <button type="button" class="set-btn" style="color:#dc2626;border-color:#fecaca;background:#fff5f5" onclick="deleteOrder('${escHtml(rec.id)}')">🗑 删除</button>
      </div>
    </div>`;
  }).join('') || '<p class="empty">当前筛选下没有订单记录</p>';
}
async function viewOrderDetail(pid){
  closeOrdersModal();
  const d = await (await fetch('/api/proposals/' + encodeURIComponent(pid))).json();
  if(d.ok){
    document.getElementById('propModal').style.display = 'block';
    renderProposal(d.proposal);
  }
}
async function changeOrderStatus(pid, status){
  if(status==='closed' && !confirm('确定将此客户订单标记为「已完结」吗？')) return;
  const r = await fetch('/api/proposals/' + encodeURIComponent(pid) + '/status', {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({status})
  });
  const d = await r.json();
  if(d.ok){ loadOrders(); }
}
async function deleteOrder(pid){
  if(!confirm(`确定永久删除客户订单 ${pid} 吗？（不可恢复）`)) return;
  const r = await fetch('/api/proposals/' + encodeURIComponent(pid), {method:'DELETE'});
  const d = await r.json();
  if(d.ok){ loadOrders(); loadOrdersBadge(); }
  else alert('删除失败：' + (d.error || r.status));
}

const _origLoadQueueV37 = typeof loadQueue === 'function' ? loadQueue : null;
if(_origLoadQueueV37){
  window.loadQueue = async function(){
    await _origLoadQueueV37();
    loadOrdersBadge();
  };
}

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


// ---------- 设置弹窗：多标签切换（v3.7.14）----------
// 标签由 #setBody 里每个 .settings-section 的 data-tab / data-tab-label 自动生成；以后新增配置区块会自动出现新标签。
// 区块本身 style.display='none'（如未开 OTP 时的 OTP 换绑）不生成标签。上次停留的标签记在 localStorage。
function buildSettingsTabs(){
  const nav = document.getElementById('setTabs'), body = document.getElementById('setBody');
  if(!nav || !body) return;
  // 兜底：mobile_client.js 还没把「👥 微信客户」区块放进来时先放进来（传 false：只注入，不反过来再调本函数）
  if(typeof window.__lgInjectAdminClientsTab === 'function'){ try{ window.__lgInjectAdminClientsTab(false); }catch(_){} }
  // 幂等：每次都按 #setBody 里当前的区块整体重建标签栏（nav.innerHTML 整体替换），重复调用不会出现重复标签
  const secs = Array.from(body.children).filter(s => s.classList.contains('settings-section'));
  secs.forEach((s, i) => { if(!s.dataset.tab) s.dataset.tab = 'sec' + i; });
  const visible = secs.filter(s => s.style.display !== 'none');
  let cur = '';
  try{ cur = localStorage.getItem('linggan_settings_tab') || ''; }catch(_){}
  if(!visible.some(s => s.dataset.tab === cur)) cur = visible.length ? visible[0].dataset.tab : '';
  nav.innerHTML = visible.map(s => {
    const label = s.dataset.tabLabel || ((s.querySelector('h3') || {}).textContent || '').trim().slice(0, 8);
    return `<button type="button" role="tab" class="set-tab" data-tab="${escHtml(s.dataset.tab)}" aria-selected="false">${escHtml(label)}</button>`;
  }).join('');
  nav.querySelectorAll('.set-tab').forEach(b => { b.onclick = () => switchSettingsTab(b.dataset.tab); });
  nav.onkeydown = (e) => {   // ← → 键切换标签
    if(e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    const btns = Array.from(nav.querySelectorAll('.set-tab'));
    const i = btns.findIndex(b => b.classList.contains('on'));
    const n = btns[(i + (e.key === 'ArrowRight' ? 1 : -1) + btns.length) % btns.length];
    if(n){ switchSettingsTab(n.dataset.tab); n.focus(); e.preventDefault(); }
  };
  switchSettingsTab(cur);
}
function switchSettingsTab(tab){
  const body = document.getElementById('setBody');
  if(!body) return;
  Array.from(body.children).forEach(s => {
    if(s.classList.contains('settings-section')) s.classList.toggle('tab-off', s.dataset.tab !== tab);
  });
  document.querySelectorAll('#setTabs .set-tab').forEach(b => {
    const on = b.dataset.tab === tab;
    b.classList.toggle('on', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
    if(on && b.scrollIntoView) b.scrollIntoView({block:'nearest', inline:'nearest'});
  });
  body.scrollTop = 0;
  try{ localStorage.setItem('linggan_settings_tab', tab); }catch(_){}
}
window.buildSettingsTabs = buildSettingsTabs;
const _openSettingsModalOrig = openSettingsModal;
openSettingsModal = function(){ _openSettingsModalOrig(); buildSettingsTabs(); };


// ---------- MCP JSON 配置框（v3.7.16）----------
let mcpJsonData = null, mcpJsonTab = 'std';
async function renderMcpJson(){
  const pre = document.getElementById('mcpJsonText'); if(!pre) return;
  const body = {address: document.getElementById('mcpAddress')?.value || '', token_name: document.getElementById('mcpTokenSel')?.value || ''};
  try{
    const d = await (await fetch('/api/mcp-clients/universal', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)})).json();
    if(!d.ok){ pre.textContent = d.error || '生成失败'; return; }
    mcpJsonData = d;
  }catch(e){ pre.textContent = '生成失败：' + e; return; }
  switchMcpJson(mcpJsonTab);
}
function switchMcpJson(tab){
  mcpJsonTab = tab;
  document.getElementById('mjTabStd')?.classList.toggle('on', tab==='std');
  document.getElementById('mjTabAgent')?.classList.toggle('on', tab==='agent');
  const pre = document.getElementById('mcpJsonText'), tip = document.getElementById('mcpJsonTip');
  if(!pre || !mcpJsonData) return;
  const obj = tab==='std' ? mcpJsonData.standard : mcpJsonData.agent;
  pre.textContent = JSON.stringify(obj, null, 2);
  const where = `地址：${mcpJsonData.mcp_url} ｜ 密钥：${mcpJsonData.token_name}（在上面“智能体在哪 / 密钥”里切换）`;
  if(tip) tip.textContent = (tab==='std'
    ? '标准 mcpServers 格式：Cursor、Trae、Cherry Studio、Cline / Roo Code 等支持远程 HTTP MCP 的客户端，粘贴进 MCP 配置合并即可。'
    : '整段发给任何智能体（Claude Code、Codex、Copilot、Gemini 等），说“按这个 JSON 帮我接入 MCP”：里面写了地址、鉴权、入口工具和各客户端的配置格式，它会自己写配置。') + '　' + where;
}
function copyMcpJson(){
  const t = document.getElementById('mcpJsonText')?.textContent || '';
  try{ JSON.parse(t); }catch(_){ document.getElementById('mcpJsonMsg').textContent = '还没生成好，稍等再复制'; return; }
  copyToClipboard(t, '已复制 JSON（含密钥，请勿发到公开场合）', 'mcpJsonMsg');
}
