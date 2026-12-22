// 灵感圣坛 v3.8.7：默认全部展示 + 客户端手机竖屏预览 + 微信客户审核与分级权限（设置标签页由 app.js 统一生成）
(function () {
  const LS_TOKEN = 'lg_client_token';
  const LS_PORTRAIT = 'lg_mobile_portrait';
  const esc = (s) => String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  let _defaultAllDone = false;

  // 客户令牌：所有 /api 请求自动带上 X-Client-Token，后端按该客户的审核状态与权限下发字段
  const _fetchPrev = window.fetch.bind(window);
  window.fetch = (url, opts = {}) => {
    try {
      const tok = localStorage.getItem(LS_TOKEN) || '';
      if (tok && String(url).startsWith('/api/')) {
        opts = { ...opts, headers: { ...(opts.headers || {}), 'X-Client-Token': tok } };
      }
    } catch (_) {}
    return _fetchPrev(url, opts);
  };

  function isCreatorMode() {
    // 当前是否在创作者视图（.creator-only 元素可见即为创作者）
    const el = document.querySelector('.creator-only');
    if (!el) return false;
    return window.getComputedStyle(el).display !== 'none';
  }

  // 1. 默认展示「全部」，并把它排在最前
  function enforceDefaultAll() {
    const tabAll = document.getElementById('tabAll');
    const tabImg = document.getElementById('tabImage');
    const tabVid = document.getElementById('tabVideo');
    if (tabAll && tabImg && tabAll.parentElement === tabImg.parentElement) {
      if (tabAll.previousElementSibling === tabVid || tabAll.previousElementSibling === tabImg) {
        tabAll.parentElement.insertBefore(tabAll, tabImg);
      }
    }
    const qs = new URLSearchParams(location.search);
    if (!_defaultAllDone && !qs.get('media')) {
      _defaultAllDone = true;
      [tabImg, tabVid].forEach(el => el && el.classList.remove('on'));
      if (tabAll) tabAll.classList.add('on');
      if (typeof window.setMedia === 'function') {
        try { window.setMedia(''); } catch (e) {}
      }
    }
  }

  // 2. 客户展厅：📱 竖屏按钮（桌面端模拟手机竖屏浏览）；创作者视图自动隐藏
  function syncPortraitButton() {
    let btn = document.getElementById('btnMobilePortrait');
    if (!btn) {
      const allBtns = Array.from(document.querySelectorAll('button'));
      const modeBtn = allBtns.find(b => {
        const t = (b.textContent || '').trim();
        return t.includes('客户选型展厅') || t.includes('创作者工作台');
      });
      if (!modeBtn || !modeBtn.parentElement) return;

      btn = document.createElement('button');
      btn.id = 'btnMobilePortrait';
      btn.type = 'button';
      btn.className = 'mobile-toggle-btn';
      btn.textContent = '📱 竖屏';
      btn.title = '切换手机竖屏预览模式';
      btn.onclick = () => {
        const on = document.body.classList.toggle('mobile-portrait-preview');
        btn.classList.toggle('active', on);
        localStorage.setItem(LS_PORTRAIT, on ? '1' : '0');
      };
      // 放在「客户选型展厅 / 创作者工作台」切换按钮旁边
      modeBtn.parentElement.appendChild(btn);
    }

    if (isCreatorMode()) {
      btn.style.display = 'none';
      document.body.classList.remove('mobile-portrait-preview');
    } else {
      btn.style.display = 'inline-flex';
      const on = localStorage.getItem(LS_PORTRAIT) === '1';
      document.body.classList.toggle('mobile-portrait-preview', on);
      btn.classList.toggle('active', on);
    }
  }

  // 3. 创作者后台：微信客户审核与分级权限列表
  async function loadAdminClients() {
    const box = document.getElementById('adminClientsList');
    if (!box) return;
    box.innerHTML = '<div style="font-size:13px;color:#64748b">加载中…</div>';
    try {
      const r = await fetch('/api/clients');
      const d = await r.json();
      const rows = d.clients || [];
      if (!rows.length) {
        box.innerHTML = '<div style="font-size:13px;color:#64748b;padding:16px;background:#f8fafc;border-radius:10px">暂无微信客户申请记录。把客户页链接发到微信后，客户提交微信号会出现在这里。</div>';
        return;
      }
      const stMap = { pending: '⏳ 待审核', approved: '✅ 已通过', rejected: '❌ 已拒绝', disabled: '🚫 已禁用' };
      box.innerHTML = rows.map(c => {
        const p = c.perms || {};
        const cid = esc(c.id);
        const nick = esc(c.nickname || c.wechat_id);
        const wx = esc(c.wechat_id);
        const stLabel = esc(stMap[c.status] || c.status);
        const noteHtml = c.note ? `<div style="font-size:12px;color:#64748b">备注：${esc(c.note)}</div>` : '';
        return `
          <div class="client-admin-row" data-cid="${cid}">
            <div class="client-admin-top">
              <div>
                <b>${nick}</b>
                <span style="font-size:12px;color:#475569">（微信：${wx}）</span>
                <span style="font-size:12px;font-weight:700;margin-left:6px">${stLabel}</span>
              </div>
              <div style="display:flex;gap:6px">
                <button type="button" class="set-btn" style="padding:4px 12px;font-size:12px;background:#16a34a;color:#fff;border:none;border-radius:6px;cursor:pointer" onclick="window.__lgReviewClient('${cid}','approved')">通过</button>
                <button type="button" class="set-btn" style="padding:4px 12px;font-size:12px;background:#dc2626;color:#fff;border:none;border-radius:6px;cursor:pointer" onclick="window.__lgReviewClient('${cid}','rejected')">拒绝</button>
                <button type="button" class="set-btn" style="padding:4px 10px;font-size:12px;border-radius:6px;cursor:pointer" onclick="window.__lgDeleteClient('${cid}')">删除</button>
              </div>
            </div>
            ${noteHtml}
            <div class="client-admin-perms">
              <label><input type="checkbox" ${p.allow_shooting ? 'checked' : ''} onchange="window.__lgTogglePerm('${cid}','allow_shooting',this.checked)"> 开放「实拍拍摄方案」</label>
              <label><input type="checkbox" ${p.allow_ai_prompts ? 'checked' : ''} onchange="window.__lgTogglePerm('${cid}','allow_ai_prompts',this.checked)"> 开放「AI视频/图片提示词」</label>
              <label title="大白话搜索会调用大模型，消耗 token"><input type="checkbox" ${p.allow_ai_search ? 'checked' : ''} onchange="window.__lgTogglePerm('${cid}','allow_ai_search',this.checked)"> 开放「✨ AI 搜索」</label>
              <label title="以图搜图会占用图文向量服务"><input type="checkbox" ${p.allow_image_search ? 'checked' : ''} onchange="window.__lgTogglePerm('${cid}','allow_image_search',this.checked)"> 开放「📷 以图搜图」</label>
              <span style="color:#94a3b8">🔒 剪辑工作流：永久锁定不开放</span>
            </div>
          </div>`;
      }).join('');
    } catch (e) {
      box.innerHTML = '<div style="font-size:13px;color:#dc2626">加载失败：' + esc(e) + '</div>';
    }
  }

  window.__lgReviewClient = async (cid, status) => {
    try {
      const r = await fetch(`/api/clients/${encodeURIComponent(cid)}/review`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status })
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) { alert(d.error || `审核失败（HTTP ${r.status}）`); return; }
      loadAdminClients();
    } catch (e) { alert('审核请求失败：' + e); }
  };
  window.__lgTogglePerm = async (cid, key, val) => {
    try {
      const r = await fetch(`/api/clients/${encodeURIComponent(cid)}/review`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ perms: { [key]: val } })
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) { alert(d.error || `权限更新失败（HTTP ${r.status}）`); loadAdminClients(); }
    } catch (e) { alert('权限更新失败：' + e); loadAdminClients(); }
  };
  window.__lgDeleteClient = async (cid) => {
    if (!confirm('确定删除该客户记录吗？')) return;
    try {
      const r = await fetch(`/api/clients/${encodeURIComponent(cid)}`, { method: 'DELETE' });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) { alert(d.error || `删除失败（HTTP ${r.status}）`); return; }
      loadAdminClients();
    } catch (e) { alert('删除请求失败：' + e); }
  };

  function injectAdminClientsTab(rebuild) {
    // 作为一个普通 .settings-section 加进 #setBody，再调用 app.js 的 buildSettingsTabs() 重建标签栏，确保「👥 微信客户」标签出现
    const body = document.getElementById('setBody');
    if (!body || document.getElementById('adminClientsCard')) return false;
    const sec = document.createElement('div');
    sec.id = 'adminClientsCard';
    sec.className = 'settings-section';
    sec.dataset.tab = 'clients';
    sec.dataset.tabLabel = '👥 微信客户';
    sec.setAttribute('role', 'tabpanel');
    sec.innerHTML = `
      <h3>👥 微信客户审核与分级权限 <button type="button" class="set-btn" style="float:right;padding:4px 12px;font-size:12px;cursor:pointer" onclick="window.__lgReloadClients()">🔄 刷新列表</button></h3>
      <p style="margin:0 0 10px;font-size:13px;color:#64748b">客户在展厅顶部点「微信认证」提交微信号；审核通过后，可按客户单独勾选开放「实拍拍摄方案」或「AI 提示词」；<b>剪辑工作流后端物理屏蔽，永久不对客户开放</b>。</p>
      <div id="adminClientsList"></div>
      <div style="margin-top:14px;padding:10px 12px;border:1px dashed #cbd5e1;border-radius:10px;font-size:12.5px;color:#475569;line-height:1.7">
        <b>📦 微信小程序（代码已就绪，暂未上线）</b><br>
        源码在项目 <code>miniprogram/</code> 目录（原生竖屏页 <code>pages/index</code> + <code>web-view</code> 套壳页 <code>pages/webview</code>），上线步骤见 <code>miniprogram/README_小程序部署指南.md</code>：
        备案域名 + HTTPS → 注册认证小程序 → 服务端配置 <code>WX_APPID</code> / <code>WX_SECRET</code>（启用 <code>/api/client/wx-login</code>）→ 微信开发者工具导入并修改 <code>appid</code> 与 <code>apiBase</code>。
      </div>`;
    body.appendChild(sec);
    window.__lgReloadClients = loadAdminClients;
    if (rebuild !== false && typeof window.buildSettingsTabs === 'function') window.buildSettingsTabs();
    return true;
  }
  window.__lgInjectAdminClientsTab = injectAdminClientsTab;

  // 4. 客户侧：微信身份认证申请弹窗
  function ensureApplyModal() {
    if (document.getElementById('clientApplyModal')) return;
    const div = document.createElement('div');
    div.id = 'clientApplyModal';
    div.innerHTML = `
      <div class="cam-box">
        <h3>📱 微信客户身份认证</h3>
        <p>填写您的微信号提交申请，创作者审核通过后即可按权限查看「实拍拍摄方案」或「AI 生成提示词」。</p>
        <input id="camWechat" placeholder="请输入您的微信号（必填）">
        <input id="camNick" placeholder="您的称呼 / 店铺名（如：王总-水果店）">
        <input id="camNote" placeholder="备注需求（选填）">
        <div id="camMsg" style="font-size:12px;color:#dc2626;min-height:18px;margin-bottom:6px"></div>
        <div class="cam-actions">
          <button type="button" style="background:#e2e8f0;color:#334155" onclick="document.getElementById('clientApplyModal').classList.remove('open')">取消</button>
          <button type="button" style="background:#2563eb;color:#fff" id="camSubmitBtn">提交审核</button>
        </div>
      </div>`;
    document.body.appendChild(div);
    document.getElementById('camSubmitBtn').onclick = async () => {
      const wechat_id = (document.getElementById('camWechat').value || '').trim();
      const nickname = (document.getElementById('camNick').value || '').trim();
      const note = (document.getElementById('camNote').value || '').trim();
      const msg = document.getElementById('camMsg');
      if (!wechat_id) { msg.textContent = '请先填写微信号'; return; }
      msg.style.color = '#2563eb';
      msg.textContent = '正在提交…';
      try {
        const r = await fetch('/api/client/apply', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ wechat_id, nickname, note })
        });
        const d = await r.json();
        if (!d.ok) { msg.style.color = '#dc2626'; msg.textContent = d.error || '提交失败'; return; }
        if (d.token) localStorage.setItem(LS_TOKEN, d.token);
        msg.style.color = '#16a34a';
        msg.textContent = d.message || '提交成功';
        setTimeout(() => {
          document.getElementById('clientApplyModal').classList.remove('open');
          syncClientAuthBar();
        }, 900);
      } catch (e) {
        msg.style.color = '#dc2626';
        msg.textContent = '网络错误：' + e;
      }
    };
  }

  // 客户端：AI 搜索 / 以图搜图按权限上锁（后端同样校验，这里只是提前提示，不发请求、不消耗 token）
  const GATE = [
    { perm: 'allow_ai_search', fn: 'aiSearch', sel: '.ai button[onclick^="aiSearch"]',
      msg: '✨ AI 搜索需要开通权限：点页面顶部「微信认证」提交微信号，创作者审核并开通后即可使用。现在可以先用上方的关键词搜索。' },
    { perm: 'allow_image_search', fn: 'pickSearchImage', sel: '.ai .btn-img-search',
      msg: '📷 以图搜图需要开通权限：点页面顶部「微信认证」提交微信号，创作者审核并开通后即可使用。' },
  ];
  function gateAllowed(perm) {
    if (isCreatorMode()) return true;
    return !!(window.__LG_CLIENT_PERMS__ || {})[perm];
  }
  function showGateMsg(msg) {
    const box = document.getElementById('aiResult');
    if (!box) { alert(msg); return; }
    box.style.display = 'block';
    box.innerHTML = `<div class="gate-msg">🔒 ${msg} <button type="button" class="cab-btn" onclick="document.getElementById('clientApplyModal')?.classList.add('open')">微信认证</button></div>`;
  }
  GATE.forEach(g => {
    const orig = window[g.fn];
    if (typeof orig !== 'function' || orig.__lgGated) return;
    const wrapped = function (...args) {
      if (!gateAllowed(g.perm)) { showGateMsg(g.msg); return; }
      return orig.apply(this, args);
    };
    wrapped.__lgGated = true;
    window[g.fn] = wrapped;
  });
  function syncSearchGate() {
    GATE.forEach(g => {
      const btn = document.querySelector(g.sel);
      if (!btn) return;
      const ok = gateAllowed(g.perm);
      btn.classList.toggle('gate-locked', !ok);
      if (!btn.dataset.titleOrig) btn.dataset.titleOrig = btn.title || '';
      btn.title = ok ? btn.dataset.titleOrig : '需要创作者开通权限后才能使用';
    });
  }

  async function syncClientAuthBar() {
    let bar = document.getElementById('clientAuthBar');
    if (isCreatorMode()) {
      if (bar) bar.style.display = 'none';
      syncSearchGate();
      return;
    }
    ensureApplyModal();
    if (!bar) {
      bar = document.createElement('div');
      bar.id = 'clientAuthBar';
      const target = document.getElementById('filterPanel') || document.body.firstElementChild;
      if (target && target.parentElement) target.parentElement.insertBefore(bar, target);
      else document.body.prepend(bar);
    }
    bar.style.display = 'flex';
    const token = localStorage.getItem(LS_TOKEN) || '';
    try {
      const r = await fetch('/api/client/me', { headers: token ? { 'X-Client-Token': token } : {} });
      const d = await r.json();
      window.__LG_CLIENT_PERMS__ = d.perms || { allow_ai_prompts: false, allow_shooting: false, allow_ai_search: false, allow_image_search: false, allow_edit_workflows: false };
      syncSearchGate();
      if (d.status === 'approved') {
        const p = window.__LG_CLIENT_PERMS__;
        bar.innerHTML = `
          <div>
            <div><b>✅ 已认证客户：</b>${esc(d.nickname || d.wechat_id)}</div>
            <div class="cab-badges">
              <span class="cab-badge ${p.allow_shooting ? '' : 'locked'}">${p.allow_shooting ? '✅ 实拍拍摄方案' : '🔒 实拍方案未开放'}</span>
              <span class="cab-badge ${p.allow_ai_prompts ? '' : 'locked'}">${p.allow_ai_prompts ? '✅ AI生成提示词' : '🔒 AI提示词未开放'}</span>
              <span class="cab-badge ${p.allow_ai_search ? '' : 'locked'}">${p.allow_ai_search ? '✅ AI 搜索' : '🔒 AI 搜索未开放'}</span>
              <span class="cab-badge ${p.allow_image_search ? '' : 'locked'}">${p.allow_image_search ? '✅ 以图搜图' : '🔒 以图搜图未开放'}</span>
              <span class="cab-badge locked">🔒 剪辑工作流(仅内部)</span>
            </div>
          </div>`;
      } else if (d.status === 'pending') {
        bar.innerHTML = `
          <div><b>⏳ 审核中：</b>微信号 ${esc(d.wechat_id || '')} 正在等待创作者通过</div>
          <button type="button" class="cab-btn" onclick="location.reload()">刷新状态</button>`;
      } else {
        bar.innerHTML = `
          <div><b>👋 欢迎浏览灵感库</b>（认证微信号后可查看专属拍摄方案）</div>
          <button type="button" class="cab-btn" onclick="document.getElementById('clientApplyModal').classList.add('open')">微信认证</button>`;
      }
    } catch (e) { syncSearchGate(); }
  }

  function refreshAll() {
    enforceDefaultAll();
    syncPortraitButton();
    injectAdminClientsTab();
    syncClientAuthBar();
  }

  // 点切换视图 / 打开设置后：同步竖屏按钮与客户状态栏；打开设置时刷新微信客户列表
  document.addEventListener('click', (e) => {
    const btn = e.target.closest('button');
    if (!btn) return;
    const txt = btn.textContent || '';
    if (txt.includes('客户选型展厅') || txt.includes('创作者工作台') || txt.includes('锁定')) {
      setTimeout(() => {
        syncPortraitButton();
        syncClientAuthBar();
      }, 60);
    } else if (txt.includes('设置') && isCreatorMode()) {
      // 打开设置后兜底：标签栏里没有「👥 微信客户」就补上
      setTimeout(() => {
        injectAdminClientsTab();
        if (!document.querySelector('#setTabs .set-tab[data-tab="clients"]') && typeof window.buildSettingsTabs === 'function') window.buildSettingsTabs();
        loadAdminClients();
      }, 60);
    }
  });

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', refreshAll);
  else refreshAll();
  setTimeout(refreshAll, 500);
})();
