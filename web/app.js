let mediaType = 'image';
let items = [];
let authMode = 'none';
async function checkAuth(){
  try{
    const s = await (await fetch('/api/auth/status')).json();
    authMode = s.auth_mode || 'none';
    document.getElementById('rebindBtn').style.display = authMode==='otp' ? '' : 'none';
    if(authMode !== 'otp') return true;
    if(!s.bound){ showBind(); return false; }
    if(!s.authed){ showLogin(); return false; }
    return true;
  }catch(e){ return true; }
}
function showAuth(title, html){
  document.getElementById('authBox').style.display='block';
  document.getElementById('mainBox').style.display='none';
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
  document.getElementById('planAi').style.display = v==='ai_recreate' ? '' : 'none';
  document.getElementById('planEdit').style.display = v==='video_edit' ? '' : 'none';
}
function planText(it){
  if(it.creation_mode==='ai_recreate') return '创作方案：AI 复刻，视频模型：'+(it.ai_model||'未选');
  if(it.creation_mode==='video_edit') return '创作方案：视频剪辑创作，剪辑工具：'+(it.edit_tool||'未选')+(it.edit_workflow?('，工作流：'+it.edit_workflow):'');
  return '创作方案：未定';
}
async function savePlan(id){
  const mode=document.getElementById('planMode2').value;
  const body={creation_mode:mode,
    ai_model:document.getElementById('planAi2').value,
    edit_tool:document.getElementById('planEdit2').value,
    edit_workflow:document.getElementById('planWf2').value};
  const r=await fetch('/api/items/'+id+'/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const d=await r.json();
  document.getElementById('planMsg').textContent = d.ok ? '已保存创作方案' : ('失败：'+(d.error||r.status));
  if(d.ok){ const it=items.find(x=>x.id===id); if(it) Object.assign(it, body); load(); }
}
function copyPrompt(id){
  const it=items.find(x=>x.id===id); if(!it) return;
  const text=(it.prompt||'（无提示词）')+'\n'+planText(it);
  navigator.clipboard.writeText(text).then(()=>alert('已复制提示词 + 创作方案'));
}
function openLightbox(src){ if(!src) return; document.getElementById('lightboxImg').src=src; document.getElementById('lightbox').style.display='flex'; }
function closeLightbox(){ document.getElementById('lightbox').style.display='none'; }
function hoverFrames(ev, id){
  const it = items.find(x=>x.id===id); if(!it || it.media_type!=='video') return;
  const pop = document.getElementById('hoverPop');
  document.getElementById('hoverFrames').innerHTML = ['frame_start','frame_middle','frame_end'].map(k=>
    `<img src="${fileUrl(it[k])}" style="width:32%;border-radius:6px">`).join('');
  pop.style.display='block';
  const x = Math.min(ev.clientX + 16, window.innerWidth - 440);
  const y = Math.min(ev.clientY + 16, window.innerHeight - 200);
  pop.style.left = Math.max(8, x)+'px'; pop.style.top = Math.max(8, y)+'px';
}
function hideHover(){ document.getElementById('hoverPop').style.display='none'; }
async function loadTaxonomy(){
  const t = await (await fetch('/api/taxonomy')).json();
  const fill = (id, arr) => { const s = document.getElementById(id); arr.forEach(v=>{ const o=document.createElement('option'); o.value=v.value||v; o.textContent=v.label||v; s.appendChild(o); }); };
  fill('fL1', t.L1||[]); fill('fL2', t.L2||[]); fill('fL3', t.L3||[]);
}
function setMedia(m){ mediaType=m; document.getElementById('tabImage').className=m==='image'?'on':''; document.getElementById('tabVideo').className=m==='video'?'on':''; document.getElementById('tabAll').className=m===''?'on':''; load(); }
async function load(){
  const p = new URLSearchParams({q:document.getElementById('q').value, media_type:mediaType,
    l1:document.getElementById('fL1').value, l2:document.getElementById('fL2').value, l3:document.getElementById('fL3').value});
  const d = await (await fetch('/api/items?'+p)).json();
  items = d.items||[];
  document.getElementById('count').textContent = '共 '+items.length+' 条';
  document.getElementById('grid').innerHTML = items.map(it=>{
    // 视频卡片只显示一张主图（中帧）；鼠标移上去才弹三帧预览；图片点一下放大
    const imgs = it.media_type==='video'
      ? `<img src="${fileUrl(it.frame_middle||it.frame_start)}" onmouseenter="hoverFrames(event,'${it.id}')" onmouseleave="hideHover()" onclick="event.stopPropagation();openLightbox('${fileUrl(it.frame_middle||it.frame_start)}')">`
      : `<img src="${fileUrl(it.preview_path||it.original_path)}" onclick="event.stopPropagation();openLightbox('${fileUrl(it.preview_path||it.original_path)}')">`;
    return `<div class="card" onclick="show('${it.id}')">${imgs}<div class="body"><h3>${it.title||''}</h3>
      <p>${(it.prompt||'').slice(0,60)}</p>
      <span class="tag">${it.l1||''}</span><span class="tag">${it.l2||''}</span><span class="tag">${it.l3||''}</span>
      ${it.creation_mode==='ai_recreate'?`<span class="tag">AI复刻·${it.ai_model||'未选模型'}</span>`:it.creation_mode==='video_edit'?`<span class="tag">剪辑·${it.edit_tool||'未选工具'}</span>`:''}
      ${(it.keywords||[]).map(k=>`<span class="tag">${k}</span>`).join('')}</div></div>`;
  }).join('') || '<p style="padding:20px">库里暂无素材，先在下面新增一条，或跑 seed 脚本。</p>';
}
function show(id){
  const it = items.find(x=>x.id===id); if(!it) return;
  const imgs = it.media_type==='video'
    ? ['frame_start','frame_middle','frame_end'].map((k,i)=>`<p>第 ${['前','中','尾'][i]} 帧</p><img class="big" src="${fileUrl(it[k])}" onclick="openLightbox('${fileUrl(it[k])}')" style="cursor:zoom-in">`).join('')
    : `<img class="big" src="${fileUrl(it.original_path||it.preview_path)}" onclick="openLightbox('${fileUrl(it.original_path||it.preview_path)}')" style="cursor:zoom-in">`;
  document.getElementById('detailBox').innerHTML = `<h2>${it.title}</h2>
    <p>${it.l1} / ${it.l2} / ${it.l3} · ${it.media_type==='video'?'视频（只存3帧）':'图片'} ${it.duration?('· '+it.duration+' 秒'):''}</p>
    ${imgs}
    <h3>提示词 <small>（来源：${it.prompt_source||''}）</small></h3><pre>${it.prompt||'（无提示词）'}</pre>
    <h3>🎬 创作方案</h3>
    <p><select id="planMode2" onchange="document.getElementById('planAiRow').style.display=this.value==='ai_recreate'?'':'none';document.getElementById('planEditRow').style.display=this.value==='video_edit'?'':'none'">
      <option value="" ${!it.creation_mode?'selected':''}>不选（以后再定）</option>
      <option value="ai_recreate" ${it.creation_mode==='ai_recreate'?'selected':''}>AI 复刻</option>
      <option value="video_edit" ${it.creation_mode==='video_edit'?'selected':''}>视频剪辑创作</option>
    </select></p>
    <p id="planAiRow" style="display:${it.creation_mode==='ai_recreate'?'':'none'}">视频模型：<input id="planAi2" list="aiModels" value="${it.ai_model||''}" placeholder="如 Muse / SD / Wan2.2 / 可灵 / 即梦"></p>
    <p id="planEditRow" style="display:${it.creation_mode==='video_edit'?'':'none'}">剪辑工具：<input id="planEdit2" list="editTools" value="${it.edit_tool||''}" placeholder="如 剪映 / PR / 喵兴影业 / Hypit"> 工作流：<input id="planWf2" value="${it.edit_workflow||''}" placeholder="如 AI 配音+自动字幕+贴纸"></p>
    <p><button onclick="savePlan('${it.id}')">保存创作方案</button> <span id="planMsg"></span></p>
    <p>${planText(it)}</p>
    <button class="primary" onclick="copyPrompt('${it.id}')">📋 复制提示词 + 创作方案</button>
    ${it.source_url?`<button onclick="window.open('${it.source_url}','_blank')">🔗 打开来源链接</button>`:''}
    <p>剪辑手法：${it.editing_technique||'—'} ｜ 配音：${it.voice_tone||'—'} ｜ 字幕：${it.subtitle_style||'—'} ｜ 贴纸：${it.sticker_style||'—'}</p>
    <p>关键词：${(it.keywords||[]).join('，')} ｜ 本地路径：${it.rel_path||''}</p>
    <button onclick="document.getElementById('detail').style.display='none'">关闭</button>`;
  document.getElementById('detail').style.display='flex';
}
async function aiSearch(){
  const q = document.getElementById('aiQuery').value.trim(); if(!q){ alert('请先输入需求'); return; }
  const box = document.getElementById('aiResult'); box.style.display='block'; box.innerHTML='AI 正在分析需求、找贴合的素材…';
  const d = await (await fetch('/api/ai-search',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({query:q})})).json();
  if(!d.ok){ box.innerHTML='没找到，先存几条素材再试。'; return; }
  const s = d.suggestion||{};
  box.innerHTML = `<h3>✨ AI 推荐（解析：${[d.parsed.l1,d.parsed.l2,d.parsed.l3].filter(Boolean).join(' / ')||'按关键词匹配'}）</h3>
    <p><b>剪辑手法：</b>${s.editing_technique||''} ｜ <b>配音音色：</b>${s.voice_tone||''} ｜ <b>字幕风格：</b>${s.subtitle_style||''} ｜ <b>贴纸风格：</b>${s.sticker_style||''}</p>
    <p>${s.reason||''}</p>
    ${(d.recommendations||[]).map(r=>`<p>• <b>${r.title}</b>（${r.l2}/${r.l3}）— ${r.reason||''}</p>`).join('')}`;
}
async function addItem(e){
  e.preventDefault();
  const fd = new FormData(e.target);
  document.getElementById('addMsg').textContent='正在入库…';
  const r = await fetch('/api/items',{method:'POST',body:fd});
  const d = await r.json();
  document.getElementById('addMsg').textContent = d.ok ? ('已入库，编号 '+d.id+'，本地：'+(d.rel_path||'')) : ('失败：'+(d.error||r.status));
  if(d.ok) load();
  return false;
}
(async()=>{ if(await checkAuth()){ loadTaxonomy(); load(); } })();
