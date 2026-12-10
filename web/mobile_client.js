// 灵感圣坛 v3.8.1：默认全部展示 + 书签式工作台设置 + 手机竖屏预览 + 微信客户审核与分级权限
(function () {
  const LS_TOKEN = 'lg_client_token';
  const LS_PORTRAIT = 'lg_mobile_portrait';

  function isCreatorMode() {
    const btn = document.querySelector('.btn-header-settings');
    if (!btn) return false;
    const style = window.getComputedStyle(btn);
    return style.display !== 'none' && style.visibility !== 'hidden';
  }

  // ---------------------------------------------------------
  // 1. 强制把「全部」按钮排在最前并设为默认高亮
  // ---------------------------------------------------------
  function enforceDefaultAll() {
    const tabAll = document.getElementById('tabAll');
    const tabImg = document.getElementById('tabImage');
    const tabVid = document.getElementById('tabVideo');
    if (tabAll && tabImg && tabAll.parentElement === tabImg.parentElement) {
      if (tabAll !== tabAll.parentElement.firstElementChild) {
        // 移到 tabImage 前面，确保顺序为：全部 -> 图片 -> 视频
        tabAll.parentElement.insertBefore(tabAll, tabImg);
      }
    }
    const qs = new URLSearchParams(location.search);
    if (!qs.get('media')) {
      [tabImg, tabVid].forEach(el => el && el.classList.remove('on'));
      if (tabAll) tabAll.classList.add('on');
      if (typeof window.setMedia === 'function') {
        try { window.setMedia(''); } catch (e) {}
      }
    }
  }

  // ---------------------------------------------------------
  // 2. 工作台设置：文件夹书签式标签页 + 单模块全页展示
  // ---------------------------------------------------------
  function buildSettingsBookmarkTabs() {
    const modal = document.getElementById('settingsModal');
    if (!modal || modal.dataset.bmApplied === '1') return;

    const h3s = Array.from(modal.querySelectorAll('h3'));
    if (h3s.length < 2) return;

    const firstH3 = h3s[0];
    const container = firstH3.parentElement;
    const children = Array.from(container.children);
    const firstIdx = children.indexOf(firstH3);
    if (firstIdx < 0) return;

    if (firstIdx > 0) {
      children[0].classList.add('bm-modal-header');
    }

    const tabsBar = document.createElement('div');
    tabsBar.className = 'bm-tabs-bar';
    const pagePanel = document.createElement('div');
    pagePanel.className = 'bm-page-panel';

    container.insertBefore(tabsBar, firstH3);
    container.insertBefore(pagePanel, firstH3);

    const sections = [];
    let curSec = null;
    for (let i = firstIdx; i < children.length; i++) {
      const el = children[i];
      if (el === tabsBar || el === pagePanel) continue;
      if (el.tagName === 'H3') {
        curSec = document.createElement('div');
        curSec.className = 'bm-section';
        pagePanel.appendChild(curSec);
        sections.push({ h3: el, sec: curSec });
      }
      if (curSec) {
        curSec.appendChild(el);
      }
    }

    function activateTab(idx) {
      const tabs = Array.from(tabsBar.querySelectorAll('.bm-tab'));
      const secs = Array.from(pagePanel.querySelectorAll('.bm-section'));
      tabs.forEach((t, i) => t.classList.toggle('active', i === idx));
      secs.forEach((s, i) => s.classList.toggle('active', i === idx));
      sessionStorage.setItem('lg_settings_tab', String(idx));
    }

    sections.forEach((item, idx) => {
      const tab = document.createElement('button');
      tab.type = 'button';
      tab.className = 'bm-tab';
      const clone = item.h3.cloneNode(true);
      clone.querySelectorAll('span, button').forEach(n => n.remove());
      const label = (clone.textContent || item.h3.textContent || '').trim();
      tab.textContent = label || ('设置项 ' + (idx + 1));
      tab.onclick = () => activateTab(idx);
      tabsBar.appendChild(tab);
    });

    window.__lgActivateSettingsTab = activateTab;
    const savedIdx = parseInt(sessionStorage.getItem('lg_settings_tab') || '0', 10);
    const total = pagePanel.querySelectorAll('.bm-section').length;
    activateTab(savedIdx >= 0 && savedIdx < total ? savedIdx : 0);
    modal.dataset.bmApplied = '1';
  }

  // ---------------------------------------------------------
  // 3. 创作者后台：注入「👥 微信客户审核与分级权限」书签页
  // ---------------------------------------------------------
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
        return `
          <div class="client-admin-row" data-cid="${c.id}">
            <div class="client-admin-top">
              <div>
                <b>${c.nickname || c.wechat_id}</b>
                <span style="font-size:12px;color:#475569">（微信：${c.wechat_id}）</span>
                <span style="font-size:12px;font-weight:700;margin-left:6px">${stMap[c.status] || c.status}</span>
              </div>
              <div style="display:flex;gap:6px">
                <button type="button" class="set-btn" style="padding:4px 12px;font-size:12px;background:#16a34a;color:#fff;border:none;border-radius:6px;cursor:pointer" onclick="window.__lgReviewClient('${c.id}','approved')">通过</button>
                <button type="button" class="set-btn" style="padding:4px 12px;font-size:12px;background:#dc2626;color:#fff;border:none;border-radius:6px;cursor:pointer" onclick="window.__lgReviewClient('${c.id}','rejected')">拒绝</button>
                <button type="button" class="set-btn" style="padding:4px 10px;font-size:12px;border-radius:6px;cursor:pointer" onclick="window.__lgDeleteClient('${c.id}')">删除</button>
              </div>
            </div>
            ${c.note ? `<div style="font-size:12px;color:#64748b">备注：${c.note}</div>` : ''}
            <div class="client-admin-perms">
              <label><input type="checkbox" ${p.allow_shooting ? 'checked' : ''} onchange="window.__lgTogglePerm('${c.id}','allow_shooting',this.checked)"> 开放「实拍拍摄方案」</label>
              <label><input type="checkbox" ${p.allow_ai_prompts ? 'checked' : ''} onchange="window.__lgTogglePerm('${c.id}','allow_ai_prompts',this.checked)"> 开放「AI视频/图片提示词」</label>
              <span style="color:#94a3b8">🔒 剪辑工作流：永久锁定不开放</span>
            </div>
          </div>`;
      }).join('');
    } catch (e) {
      box.innerHTML = '<div style="font-size:13px;color:#dc2626">加载失败：' + e + '</div>';
    }
  }

  window.__lgReviewClient = async (cid, status) => {
    await fetch(`/api/clients/${cid}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status })
    });
    loadAdminClients();
  };
  window.__lgTogglePerm = async (cid, key, val) => {
    await fetch(`/api/clients/${cid}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ perms: { [key]: val } })
    });
  };
  window.__lgDeleteClient = async (cid) => {
    if (!confirm('确定删除该客户记录吗？')) return;
    await fetch(`/api/clients/${cid}`, { method: 'DELETE' });
    loadAdminClients();
  };

  function injectAdminClientsTab() {
    const modal = document.getElementById('settingsModal');
    if (!modal || document.getElementById('adminClientsCard')) return;

    const innerHtml = `
      <h3>👥 微信客户审核与分级权限 <button type="button" class="set-btn" style="float:right;padding:4px 12px;font-size:12px;cursor:pointer" onclick="window.__lgReloadClients()">🔄 刷新列表</button></h3>
      <p style="margin:0 0 14px;font-size:13px;color:#64748b">审核通过后，可按客户单独勾选开放「实拍拍摄方案」或「AI 提示词」；<b>剪辑工作流后端物理屏蔽，永久不对客户开放</b>。</p>
      <div id="adminClientsList"></div>`;

    const panel = modal.querySelector('.bm-page-panel');
    const bar = modal.querySelector('.bm-tabs-bar');
    if (panel && bar) {
      const sec = document.createElement('div');
      sec.id = 'adminClientsCard';
      sec.className = 'bm-section';
      sec.innerHTML = innerHtml;
      panel.appendChild(sec);

      const tab = document.createElement('button');
      tab.type = 'button';
      tab.className = 'bm-tab';
      tab.textContent = '👥 微信客户审核与分级权限';
      const newIdx = panel.querySelectorAll('.bm-section').length - 1;
      tab.onclick = () => {
        if (window.__lgActivateSettingsTab) window.__lgActivateSettingsTab(newIdx);
      };
      bar.appendChild(tab);

      const savedIdx = parseInt(sessionStorage.getItem('lg_settings_tab') || '0', 10);
      if (savedIdx === newIdx && window.__lgActivateSettingsTab) {
        window.__lgActivateSettingsTab(newIdx);
      }
    } else {
      const h3s = modal.querySelectorAll('h3');
      if (!h3s.length) return;
      const container = h3s[0].parentElement;
      const wrap = document.createElement('div');
      wrap.id = 'adminClientsCard';
      wrap.innerHTML = innerHtml;
      while (wrap.firstChild) container.appendChild(wrap.firstChild);
    }

    window.__lgReloadClients = loadAdminClients;
    loadAdminClients();
  }

  // ---------------------------------------------------------
  // 4. 手机竖屏预览开关（桌面端可随时模拟手机效果）
  // ---------------------------------------------------------
  function injectPortraitToggle() {
    if (document.getElementById('btnMobilePortrait')) return;
    const anchor = document.querySelector('.btn-header-settings') || document.querySelector('header button');
    if (!anchor || !anchor.parentElement) return;
    const btn = document.createElement('button');
    btn.id = 'btnMobilePortrait';
    btn.type = 'button';
    btn.className = 'mobile-toggle-btn';
    btn.textContent = '📱 竖屏';
    btn.title = '切换手机竖屏预览模式';
    if (localStorage.getItem(LS_PORTRAIT) === '1') {
      document.body.classList.add('mobile-portrait-preview');
      btn.classList.add('active');
    }
    btn.onclick = () => {
      const on = document.body.classList.toggle('mobile-portrait-preview');
      btn.classList.toggle('active', on);
      localStorage.setItem(LS_PORTRAIT, on ? '1' : '0');
    };
    anchor.parentElement.insertBefore(btn, anchor);
  }

  // ---------------------------------------------------------
  // 5. 客户侧：微信身份申请与权限状态栏
  // ---------------------------------------------------------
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
          refreshClientAuthBar();
        }, 900);
      } catch (e) {
        msg.style.color = '#dc2626';
        msg.textContent = '网络错误：' + e;
      }
    };
  }

  async function refreshClientAuthBar() {
    if (isCreatorMode()) return;
    ensureApplyModal();
    let bar = document.getElementById('clientAuthBar');
    if (!bar) {
      bar = document.createElement('div');
      bar.id = 'clientAuthBar';
      const target = document.getElementById('filterPanel') || document.body.firstElementChild;
      if (target && target.parentElement) target.parentElement.insertBefore(bar, target);
      else document.body.prepend(bar);
    }
    const token = localStorage.getItem(LS_TOKEN) || '';
    try {
      const r = await fetch('/api/client/me', { headers: token ? { 'X-Client-Token': token } : {} });
      const d = await r.json();
      window.__LG_CLIENT_PERMS__ = d.perms || { allow_ai_prompts: false, allow_shooting: false, allow_edit_workflows: false };
      if (d.status === 'approved') {
        const p = window.__LG_CLIENT_PERMS__;
        bar.innerHTML = `
          <div>
            <div><b>✅ 已认证客户：</b>${d.nickname || d.wechat_id}</div>
            <div class="cab-badges">
              <span class="cab-badge ${p.allow_shooting ? '' : 'locked'}">${p.allow_shooting ? '✅ 实拍拍摄方案' : '🔒 实拍方案未开放'}</span>
              <span class="cab-badge ${p.allow_ai_prompts ? '' : 'locked'}">${p.allow_ai_prompts ? '✅ AI生成提示词' : '🔒 AI提示词未开放'}</span>
              <span class="cab-badge locked">🔒 剪辑工作流(仅内部)</span>
            </div>
          </div>`;
      } else if (d.status === 'pending') {
        bar.innerHTML = `
          <div><b>⏳ 审核中：</b>微信号 ${d.wechat_id || ''} 正在等待创作者通过</div>
          <button type="button" class="cab-btn" onclick="location.reload()">刷新状态</button>`;
      } else {
        bar.innerHTML = `
          <div><b>👋 欢迎浏览灵感库</b>（认证微信号后可查看专属拍摄方案）</div>
          <button type="button" class="cab-btn" onclick="document.getElementById('clientApplyModal').classList.add('open')">微信认证</button>`;
      }
    } catch (e) {}
  }

  function boot() {
    enforceDefaultAll();
    injectPortraitToggle();
    buildSettingsBookmarkTabs();
    injectAdminClientsTab();
    refreshClientAuthBar();
    setTimeout(() => {
      enforceDefaultAll();
      buildSettingsBookmarkTabs();
      injectAdminClientsTab();
    }, 500);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
