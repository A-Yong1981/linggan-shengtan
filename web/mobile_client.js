// ???? v3.8.2????? + ???????? + ???????????? + ??????
(function () {
  const LS_TOKEN = 'lg_client_token';
  const LS_PORTRAIT = 'lg_mobile_portrait';

  function isCreatorMode() {
    // ???????.creator-only?????????????????
    const el = document.querySelector('.creator-only');
    if (!el) return false;
    return window.getComputedStyle(el).display !== 'none';
  }

  // 1. ????????????????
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
    if (!qs.get('media')) {
      [tabImg, tabVid].forEach(el => el && el.classList.remove('on'));
      if (tabAll) tabAll.classList.add('on');
      if (typeof window.setMedia === 'function') {
        try { window.setMedia(''); } catch (e) {}
      }
    }
  }

  // 2. ??????????? ??????????????????????
  function syncPortraitButton() {
    let btn = document.getElementById('btnMobilePortrait');
    if (!btn) {
      // ??????????????????????????
      const topBtns = Array.from(document.querySelectorAll('header button, .topbar button, button'));
      const hallBtn = topBtns.find(b => (b.textContent || '').includes('??????'));
      const workBtn = topBtns.find(b => (b.textContent || '').includes('??????'));
      const anchor = workBtn || hallBtn;
      if (!anchor || !anchor.parentElement) return;

      btn = document.createElement('button');
      btn.id = 'btnMobilePortrait';
      btn.type = 'button';
      btn.className = 'mobile-toggle-btn';
      btn.textContent = '?? ??';
      btn.title = '??????????';
      btn.onclick = () => {
        const on = document.body.classList.toggle('mobile-portrait-preview');
        btn.classList.toggle('active', on);
        localStorage.setItem(LS_PORTRAIT, on ? '1' : '0');
      };
      // ????????????????????????
      if (workBtn && workBtn.nextSibling) {
        anchor.parentElement.insertBefore(btn, workBtn.nextSibling);
      } else {
        anchor.parentElement.appendChild(btn);
      }
    }

    const creator = isCreatorMode();
    if (creator) {
      // ????????????????????????????????
      btn.style.display = 'none';
      document.body.classList.remove('mobile-portrait-preview');
    } else {
      // ??????????????????
      btn.style.display = 'inline-flex';
      if (localStorage.getItem(LS_PORTRAIT) === '1') {
        document.body.classList.add('mobile-portrait-preview');
        btn.classList.add('active');
      }
    }
  }

  // 3. ??????????????????????? div????????????
  function buildSettingsBookmarkTabs() {
    const modal = document.getElementById('settingsModal');
    if (!modal || modal.dataset.bmApplied === '1') return;
    const box = modal.firstElementChild;
    if (!box) return;

    const allH3 = Array.from(box.querySelectorAll('h3'));
    if (allH3.length < 2) return;

    // ????????????????????? ??????????
    const headerRow = box.firstElementChild;
    if (headerRow) headerRow.classList.add('bm-modal-header');

    const tabsBar = document.createElement('div');
    tabsBar.className = 'bm-tabs-bar';
    const pagePanel = document.createElement('div');
    pagePanel.className = 'bm-page-panel';

    // ??? h3 ??????????????? .bm-section
    const sections = [];
    allH3.forEach(h3 => {
      let block = null;
      // ?? h3 ???????????????????? 1 ? h3??? box ???
      let cur = h3.parentElement;
      while (cur && cur !== box) {
        if (cur.querySelectorAll('h3').length === 1) {
          block = cur;
          break;
        }
        cur = cur.parentElement;
      }

      const sec = document.createElement('div');
      sec.className = 'bm-section';
      if (block) {
        // ?????????
        sec.appendChild(block);
      } else {
        // h3 ???? box ?????? h3 ??????????????? h3 ????????? sec
        let node = h3;
        while (node) {
          const next = node.nextSibling;
          if (node !== h3 && node.nodeType === 1 && (node.tagName === 'H3' || node.querySelector('h3'))) {
            break;
          }
          sec.appendChild(node);
          node = next;
        }
      }
      pagePanel.appendChild(sec);
      sections.push({ h3, sec });
    });

    // ?? box ?? headerRow ?????????????????
    Array.from(box.children).forEach(ch => {
      if (ch !== headerRow) ch.remove();
    });
    box.appendChild(tabsBar);
    box.appendChild(pagePanel);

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
      let label = (clone.textContent || item.h3.textContent || '').trim();
      // ????????????????????
      label = label.replace(/?[^?]{8,}?/g, '').trim();
      tab.textContent = label || ('??? ' + (idx + 1));
      tab.onclick = () => activateTab(idx);
      tabsBar.appendChild(tab);
    });

    window.__lgActivateSettingsTab = activateTab;
    const savedIdx = parseInt(sessionStorage.getItem('lg_settings_tab') || '0', 10);
    const total = pagePanel.querySelectorAll('.bm-section').length;
    activateTab(savedIdx >= 0 && savedIdx < total ? savedIdx : 0);
    modal.dataset.bmApplied = '1';
  }

  // 4. ?????????????
  async function loadAdminClients() {
    const box = document.getElementById('adminClientsList');
    if (!box) return;
    box.innerHTML = '<div style="font-size:13px;color:#64748b">????</div>';
    try {
      const r = await fetch('/api/clients');
      const d = await r.json();
      const rows = d.clients || [];
      if (!rows.length) {
        box.innerHTML = '<div style="font-size:13px;color:#64748b;padding:16px;background:#f8fafc;border-radius:10px">?????????????????????????????????????</div>';
        return;
      }
      const stMap = { pending: '? ???', approved: '? ???', rejected: '? ???', disabled: '?? ???' };
      box.innerHTML = rows.map(c => {
        const p = c.perms || {};
        return `
          <div class="client-admin-row" data-cid="${c.id}">
            <div class="client-admin-top">
              <div>
                <b>${c.nickname || c.wechat_id}</b>
                <span style="font-size:12px;color:#475569">????${c.wechat_id}?</span>
                <span style="font-size:12px;font-weight:700;margin-left:6px">${stMap[c.status] || c.status}</span>
              </div>
              <div style="display:flex;gap:6px">
                <button type="button" class="set-btn" style="padding:4px 12px;font-size:12px;background:#16a34a;color:#fff;border:none;border-radius:6px;cursor:pointer" onclick="window.__lgReviewClient('${c.id}','approved')">??</button>
                <button type="button" class="set-btn" style="padding:4px 12px;font-size:12px;background:#dc2626;color:#fff;border:none;border-radius:6px;cursor:pointer" onclick="window.__lgReviewClient('${c.id}','rejected')">??</button>
                <button type="button" class="set-btn" style="padding:4px 10px;font-size:12px;border-radius:6px;cursor:pointer" onclick="window.__lgDeleteClient('${c.id}')">??</button>
              </div>
            </div>
            ${c.note ? `<div style="font-size:12px;color:#64748b">???${c.note}</div>` : ''}
            <div class="client-admin-perms">
              <label><input type="checkbox" ${p.allow_shooting ? 'checked' : ''} onchange="window.__lgTogglePerm('${c.id}','allow_shooting',this.checked)"> ??????????</label>
              <label><input type="checkbox" ${p.allow_ai_prompts ? 'checked' : ''} onchange="window.__lgTogglePerm('${c.id}','allow_ai_prompts',this.checked)"> ???AI??/??????</label>
              <span style="color:#94a3b8">?? ?????????????</span>
            </div>
          </div>`;
      }).join('');
    } catch (e) {
      box.innerHTML = '<div style="font-size:13px;color:#dc2626">?????' + e + '</div>';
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
    if (!confirm('???????????')) return;
    await fetch(`/api/clients/${cid}`, { method: 'DELETE' });
    loadAdminClients();
  };

  function injectAdminClientsTab() {
    const modal = document.getElementById('settingsModal');
    if (!modal || document.getElementById('adminClientsCard')) return;
    const panel = modal.querySelector('.bm-page-panel');
    const bar = modal.querySelector('.bm-tabs-bar');
    if (!panel || !bar) return;

    const sec = document.createElement('div');
    sec.id = 'adminClientsCard';
    sec.className = 'bm-section';
    sec.innerHTML = `
      <h3>?? ??????????? <button type="button" class="set-btn" style="float:right;padding:4px 12px;font-size:12px;cursor:pointer" onclick="window.__lgReloadClients()">?? ????</button></h3>
      <p style="margin:0 0 14px;font-size:13px;color:#64748b">??????????????????????????AI ?????<b>????????????????????</b>?</p>
      <div id="adminClientsList"></div>`;
    panel.appendChild(sec);

    const tab = document.createElement('button');
    tab.type = 'button';
    tab.className = 'bm-tab';
    tab.textContent = '?? ??????';
    const newIdx = panel.querySelectorAll('.bm-section').length - 1;
    tab.onclick = () => {
      if (window.__lgActivateSettingsTab) window.__lgActivateSettingsTab(newIdx);
    };
    bar.appendChild(tab);

    const savedIdx = parseInt(sessionStorage.getItem('lg_settings_tab') || '0', 10);
    if (savedIdx === newIdx && window.__lgActivateSettingsTab) {
      window.__lgActivateSettingsTab(newIdx);
    }
    window.__lgReloadClients = loadAdminClients;
    loadAdminClients();
  }

  // 5. ???????????????????
  function ensureApplyModal() {
    if (document.getElementById('clientApplyModal')) return;
    const div = document.createElement('div');
    div.id = 'clientApplyModal';
    div.innerHTML = `
      <div class="cam-box">
        <h3>?? ????????</h3>
        <p>?????????????????????????????????????AI ???????</p>
        <input id="camWechat" placeholder="????????????">
        <input id="camNick" placeholder="???? / ????????-????">
        <input id="camNote" placeholder="????????">
        <div id="camMsg" style="font-size:12px;color:#dc2626;min-height:18px;margin-bottom:6px"></div>
        <div class="cam-actions">
          <button type="button" style="background:#e2e8f0;color:#334155" onclick="document.getElementById('clientApplyModal').classList.remove('open')">??</button>
          <button type="button" style="background:#2563eb;color:#fff" id="camSubmitBtn">????</button>
        </div>
      </div>`;
    document.body.appendChild(div);
    document.getElementById('camSubmitBtn').onclick = async () => {
      const wechat_id = (document.getElementById('camWechat').value || '').trim();
      const nickname = (document.getElementById('camNick').value || '').trim();
      const note = (document.getElementById('camNote').value || '').trim();
      const msg = document.getElementById('camMsg');
      if (!wechat_id) { msg.textContent = '???????'; return; }
      msg.style.color = '#2563eb';
      msg.textContent = '?????';
      try {
        const r = await fetch('/api/client/apply', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ wechat_id, nickname, note })
        });
        const d = await r.json();
        if (!d.ok) { msg.style.color = '#dc2626'; msg.textContent = d.error || '????'; return; }
        if (d.token) localStorage.setItem(LS_TOKEN, d.token);
        msg.style.color = '#16a34a';
        msg.textContent = d.message || '????';
        setTimeout(() => {
          document.getElementById('clientApplyModal').classList.remove('open');
          syncClientAuthBar();
        }, 900);
      } catch (e) {
        msg.style.color = '#dc2626';
        msg.textContent = '?????' + e;
      }
    };
  }

  async function syncClientAuthBar() {
    let bar = document.getElementById('clientAuthBar');
    if (isCreatorMode()) {
      if (bar) bar.style.display = 'none';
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
      window.__LG_CLIENT_PERMS__ = d.perms || { allow_ai_prompts: false, allow_shooting: false, allow_edit_workflows: false };
      if (d.status === 'approved') {
        const p = window.__LG_CLIENT_PERMS__;
        bar.innerHTML = `
          <div>
            <div><b>? ??????</b>${d.nickname || d.wechat_id}</div>
            <div class="cab-badges">
              <span class="cab-badge ${p.allow_shooting ? '' : 'locked'}">${p.allow_shooting ? '? ??????' : '?? ???????'}</span>
              <span class="cab-badge ${p.allow_ai_prompts ? '' : 'locked'}">${p.allow_ai_prompts ? '? AI?????' : '?? AI??????'}</span>
              <span class="cab-badge locked">?? ?????(???)</span>
            </div>
          </div>`;
      } else if (d.status === 'pending') {
        bar.innerHTML = `
          <div><b>? ????</b>??? ${d.wechat_id || ''} ?????????</div>
          <button type="button" class="cab-btn" onclick="location.reload()">????</button>`;
      } else {
        bar.innerHTML = `
          <div><b>?? ???????</b>?????????????????</div>
          <button type="button" class="cab-btn" onclick="document.getElementById('clientApplyModal').classList.add('open')">????</button>`;
      }
    } catch (e) {}
  }

  function refreshAll() {
    enforceDefaultAll();
    syncPortraitButton();
    buildSettingsBookmarkTabs();
    injectAdminClientsTab();
    syncClientAuthBar();
  }

  // ????????????? / ????????????????????????
  document.addEventListener('click', (e) => {
    const btn = e.target.closest('button');
    if (!btn) return;
    const txt = btn.textContent || '';
    if (txt.includes('??????') || txt.includes('??????')) {
      setTimeout(() => {
        syncPortraitButton();
        syncClientAuthBar();
      }, 60);
    }
  });

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', refreshAll);
  else refreshAll();
  setTimeout(refreshAll, 500);
})();
