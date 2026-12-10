"""一键无损应用 v3.7 升级补丁（TikHub 多平台轮转 + 每日热门双模式 + 可调熔断 + 创作者订单管理）。"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MAIN_TRENDS_ROUTES = '\n# ---------- 每日热门风向（v3.7：客户只读缓存，创作者自由拉取） ----------\n\n@app.get("/api/trends")\ndef trends_cached():\n    """客户与创作者通用：只读本地每日定时缓存，消耗 0 次 API。"""\n    from .trends import get_cached_trends\n    return get_cached_trends()\n\n\n@app.post("/api/trends/refresh")\nasync def trends_refresh(request: Request):\n    """仅创作者：手动刷新指定平台的每日热门缓存。"""\n    from .trends import fetch_daily_trends\n    try:\n        body = await request.json()\n    except Exception:\n        body = {}\n    platform = str((body or {}).get("platform") or "douyin").strip()\n    return await run_in_threadpool(fetch_daily_trends, platform, True)\n\n\n@app.post("/api/trends/search")\nasync def trends_creator_search(request: Request):\n    """仅创作者：按自定义关键词实时拉取爆款参考（TikHub 搜索接口）。"""\n    from .trends import creator_search_trends\n    body = await request.json() or {}\n    return await run_in_threadpool(\n        creator_search_trends,\n        str(body.get("keyword") or ""),\n        str(body.get("platform") or "douyin"),\n    )\n\n\n@app.post("/api/trends/config")\nasync def trends_config_save(request: Request):\n    from .trends import update_trends_cfg\n    body = await request.json() or {}\n    return {"ok": True, "config": update_trends_cfg(body)}\n'
MAIN_PROPOSALS_UPGRADE = '@app.get("/api/proposals")\ndef list_proposals(limit: int = 50, status: str = "", q: str = ""):\n    rows = proposals.list_all(max(1, min(int(limit or 50), 200)), status=status, q=q)\n    return {"ok": True, "proposals": rows, "pending_orders": proposals.pending_count()}\n\n\n@app.get("/api/proposals/{pid}")\ndef get_proposal(pid: str):\n    rec = proposals.get(pid)\n    return {"ok": True, "proposal": rec} if rec else JSONResponse({"ok": False, "error": "没找到这张意向单"}, status_code=404)\n\n\n@app.post("/api/proposals/{pid}/regenerate")\nasync def regenerate_proposal(pid: str, request: Request):\n    body = await request.json() or {}\n    rec = await run_in_threadpool(proposals.regenerate, pid, str(body.get("model") or ""), str(body.get("tool") or ""),\n                                  body.get("per_item") or {})\n    return {"ok": True, "proposal": rec} if rec else JSONResponse({"ok": False, "error": "没找到这张意向单"}, status_code=404)\n\n\n@app.post("/api/proposals/{pid}/status")\nasync def proposal_status(pid: str, request: Request):\n    body = await request.json() or {}\n    note = body.get("creator_note") if "creator_note" in body else None\n    rec = proposals.set_status(pid, str(body.get("status") or ""), creator_note=note)\n    return {"ok": True, "proposal": rec, "pending_orders": proposals.pending_count()} if rec else JSONResponse({"ok": False, "error": "没找到这张意向单"}, status_code=404)'
HTML_TRENDS_AND_ORDERS_MODALS = '\n<!-- 每日热门风向弹窗（v3.7：客户只读每日缓存，创作者解锁刷新与自定义搜索） -->\n<div id="trendsModal" class="prop-modal" onclick="if(event.target===this)closeTrendsModal()">\n  <div class="prop-box log-box" style="max-width:1100px">\n    <div class="modal-head">\n      <h2>🔥 每日热门风向 <small id="trendsUpdated" class="muted" style="font-weight:500;font-size:12px"></small></h2>\n      <button type="button" class="btn-ghost" onclick="closeTrendsModal()">关闭 ✕</button>\n    </div>\n    <p class="muted" style="margin:0 0 8px">客户可浏览每日精选热门风向并直接「+ 加入意向单」；提交意向单后，勾选的热门参考会自动进入制作队列。</p>\n    <div class="creator-only" style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:10px 12px;margin-bottom:10px">\n      <div class="set-row" style="margin:0 0 6px">\n        <span style="font-weight:700;font-size:12.5px">🛠️ 创作者专属拉取：</span>\n        <select id="trPlatform" class="set-input" style="width:auto;min-width:130px">\n          <option value="douyin">抖音热门</option>\n          <option value="xiaohongshu">小红书热门</option>\n          <option value="bilibili">B站热门</option>\n          <option value="tiktok">TikTok 热门</option>\n        </select>\n        <button type="button" class="set-btn primary" onclick="refreshDailyTrends()">🔄 立即刷新每日榜单（约 $0.001）</button>\n      </div>\n      <div class="set-row" style="margin:0">\n        <input id="trKeyword" class="set-input" style="flex:1;min-width:220px" placeholder="创作者自定义关键词实时拉取（如：水果店团购、火锅探店，约 $0.01/次）" onkeydown="if(event.key===\'Enter\')searchCreatorTrends()">\n        <button type="button" class="set-btn" onclick="searchCreatorTrends()">🔍 自定义拉取</button>\n        <span id="trMsg" class="muted"></span>\n      </div>\n    </div>\n    <div id="trendsGrid" class="log-scroll" style="padding:12px;display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:14px;background:#f8fafc"></div>\n  </div>\n</div>\n\n<!-- 创作者专用：客户订单管理面板（v3.7：查看意向单、一键完结、历史订单检索） -->\n<div id="ordersModal" class="prop-modal creator-only" onclick="if(event.target===this)closeOrdersModal()">\n  <div class="prop-box log-box" style="max-width:1040px">\n    <div class="modal-head">\n      <h2>📋 客户意向单与历史订单管理</h2>\n      <button type="button" class="btn-ghost" onclick="closeOrdersModal()">关闭 ✕</button>\n    </div>\n    <div class="log-tabs">\n      <button type="button" id="ordTabActive" class="on" onclick="setOrderFilter(\'active\')">待处理 / 制作中</button>\n      <button type="button" id="ordTabClosed" onclick="setOrderFilter(\'closed\')">已完结订单</button>\n      <button type="button" id="ordTabAll" onclick="setOrderFilter(\'\')">全部历史订单</button>\n      <span class="log-filters">\n        <input id="ordQ" placeholder="搜店铺名 / 联系方式 / 行业 / 案例 / 单号" style="min-width:230px" onkeydown="if(event.key===\'Enter\')loadOrders()">\n        <button type="button" class="btn-ghost sm" onclick="loadOrders()">搜索</button>\n        <button type="button" class="btn-ghost sm" onclick="loadOrders()">刷新</button>\n      </span>\n    </div>\n    <div id="ordersList" class="log-scroll" style="padding:10px"></div>\n    <div class="log-foot"><span id="ordersSummary" class="muted"></span></div>\n  </div>\n</div>\n'
JS_V37 = '\n// ========== v3.7：每日热门风向（双模式）+ 创作者订单管理 + 可调 TikHub 熔断 ==========\nlet cachedTrendItems = [];\n\nfunction openTrendsModal(){\n  const m = document.getElementById(\'trendsModal\');\n  if(m){ m.style.display = \'block\'; loadCachedTrends(); }\n}\nfunction closeTrendsModal(){\n  const m = document.getElementById(\'trendsModal\');\n  if(m) m.style.display = \'none\';\n}\nfunction renderTrendsGrid(itemsArr, updatedAt, note){\n  cachedTrendItems = itemsArr || [];\n  const up = document.getElementById(\'trendsUpdated\');\n  if(up) up.textContent = updatedAt ? (`每日缓存更新于 ${updatedAt}` + (note ? ` · ${note}` : \'\')) : (note || \'\');\n  const box = document.getElementById(\'trendsGrid\');\n  if(!box) return;\n  const creator = isCreatorView();\n  box.innerHTML = cachedTrendItems.map((it, idx)=>{\n    const cover = it.is_local_cover ? fileUrl(it.cover) : (it.cover || \'\');\n    const src = safeUrl(it.source_url);\n    const inCart = selectedCart.has(it.id);\n    return `<div class="card" style="cursor:default">\n      ${cover ? `<img src="${escHtml(cover)}" loading="lazy" style="height:165px" onerror="this.style.display=\'none\'">` : \'\'}\n      <span class="media-badge">🔥 ${escHtml(it.hot_value || (\'TOP \'+(idx+1)))}</span>\n      <div class="body">\n        <h3 style="font-size:14px;margin:0 0 6px">${escHtml(it.title || \'热门参考\')}</h3>\n        <div style="margin-bottom:6px">\n          <span class="tag">${escHtml(it.platform || \'\')}</span>\n          <span class="tag">${escHtml(it.category || \'\')}</span>\n          ${it.author ? `<span class="muted">@${escHtml(it.author)}</span>` : \'\'}\n        </div>\n        <div class="card-footer-actions">\n          ${src ? `<a href="${escHtml(src)}" target="_blank" rel="noopener noreferrer">▶ 看原片</a>\n          <button type="button" data-url="${escHtml(src)}" onclick="openQrModal(event, this.dataset.url)">📱 扫码</button>` : \'<span class="muted">本库案例</span>\'}\n          ${creator && src ? `<button type="button" onclick="dropTrendToQueue(${idx})">➕ 入待处理</button>` : \'\'}\n        </div>\n      </div>\n      <button type="button" class="cart-btn ${inCart?\'selected\':\'\'}" data-id="${escHtml(it.id)}" onclick="toggleTrendCart(event, ${idx})">${inCart?\'✓ 已加入意向单\':\'+ 加入意向单\'}</button>\n    </div>`;\n  }).join(\'\') || \'<p class="empty">暂无热门数据</p>\';\n}\nasync function loadCachedTrends(){\n  const box = document.getElementById(\'trendsGrid\');\n  if(box) box.innerHTML = \'<p class="muted" style="padding:16px">正在加载每日热门缓存…</p>\';\n  try{\n    const d = await (await fetch(\'/api/trends\')).json();\n    if(d.ok) renderTrendsGrid(d.items || [], d.updated_at, d.note);\n  }catch(e){ if(box) box.innerHTML = \'<p class="warn">加载失败</p>\'; }\n}\nasync function refreshDailyTrends(){\n  const msg = document.getElementById(\'trMsg\');\n  const plat = document.getElementById(\'trPlatform\')?.value || \'douyin\';\n  if(msg){ msg.style.color=\'#2563eb\'; msg.textContent=\'正在拉取最新榜单…\'; }\n  const d = await (await fetch(\'/api/trends/refresh\', {method:\'POST\', headers:{\'Content-Type\':\'application/json\'}, body:JSON.stringify({platform:plat})})).json();\n  if(d.ok){\n    renderTrendsGrid(d.items || [], d.updated_at, d.note);\n    if(msg){ msg.style.color=\'#16a34a\'; msg.textContent=d.note || \'已更新\'; }\n  }else{\n    if(msg){ msg.style.color=\'#dc2626\'; msg.textContent=d.error || \'刷新失败\'; }\n  }\n}\nasync function searchCreatorTrends(){\n  const kw = (document.getElementById(\'trKeyword\')?.value || \'\').trim();\n  const plat = document.getElementById(\'trPlatform\')?.value || \'douyin\';\n  const msg = document.getElementById(\'trMsg\');\n  if(!kw){ alert(\'请先输入关键词\'); return; }\n  if(msg){ msg.style.color=\'#2563eb\'; msg.textContent=\'正在实时拉取…\'; }\n  const d = await (await fetch(\'/api/trends/search\', {method:\'POST\', headers:{\'Content-Type\':\'application/json\'}, body:JSON.stringify({keyword:kw, platform:plat})})).json();\n  if(d.ok){\n    renderTrendsGrid(d.items || [], d.updated_at, d.note);\n    if(msg){ msg.style.color=\'#16a34a\'; msg.textContent=d.note || \'拉取完成\'; }\n  }else{\n    if(msg){ msg.style.color=\'#dc2626\'; msg.textContent=d.error || \'拉取失败\'; }\n  }\n}\nfunction toggleTrendCart(ev, idx){\n  if(ev) ev.stopPropagation();\n  const it = cachedTrendItems[idx]; if(!it) return;\n  if(selectedCart.has(it.id)){ selectedCart.delete(it.id); }\n  else{\n    selectedCart.set(it.id, {\n      title: it.title || \'热门参考\',\n      preview: it.is_local_cover ? it.cover : \'\',\n      media_type: \'video\',\n      requirement: \'\',\n      files: \'\',\n      source_url: it.source_url || \'\',\n    });\n  }\n  updateCartUI();\n  renderTrendsGrid(cachedTrendItems, document.getElementById(\'trendsUpdated\')?.textContent || \'\', \'\');\n}\nasync function dropTrendToQueue(idx){\n  const it = cachedTrendItems[idx]; if(!it || !it.source_url) return;\n  const r = await fetch(\'/api/items\', {method:\'POST\', headers:{\'Content-Type\':\'application/json\'}, body:JSON.stringify({url: it.source_url, title: it.title || \'\', note: \'来自每日热门风向\'})});\n  const d = await r.json();\n  if(d.ok){ alert(`已加入待处理队列（编号 ${d.id}）`); loadQueue(); }\n  else alert(\'入队失败：\' + (d.error || r.status));\n}\n\nasync function submitProposal(){\n  const payload = {\n    shop_name: document.getElementById(\'pShop\').value.trim(),\n    industry: document.getElementById(\'pIndustry\').value,\n    platform: document.getElementById(\'pPlatform\').value,\n    contact: (document.getElementById(\'pContact\')?.value || \'\').trim(),\n    selling_points: document.getElementById(\'pSelling\').value.trim(),\n    items: Array.from(selectedCart.entries()).map(([id, v])=>({\n      item_id: id, requirement: v.requirement, files: v.files,\n      source_url: v.source_url || \'\', title: v.title || \'\'\n    }))\n  };\n  const btn = document.getElementById(\'propSubmit\'); if(btn){ btn.disabled = true; btn.textContent = \'生成中…\'; }\n  try{\n    const r = await fetch(\'/api/proposals\', {method:\'POST\', headers:{\'Content-Type\':\'application/json\'}, body:JSON.stringify(payload)});\n    const d = await r.json();\n    if(!d.ok){ alert(\'提交失败：\' + (d.error || r.status)); return; }\n    renderProposal(d.proposal);\n    if(isCreatorView()){ loadOrdersBadge(); loadQueue(); }\n  }finally{ if(btn){ btn.disabled = false; btn.textContent = \'✨ 提交意向单，生成确认单\'; } }\n}\n\nlet orderStatusFilter = \'active\';\nconst ORD_STATUS_MAP = {\n  new: [\'新提交\', \'#dc2626\', \'#fee2e2\'],\n  confirmed: [\'已确认\', \'#2563eb\', \'#dbeafe\'],\n  in_progress: [\'制作中\', \'#d97706\', \'#fef3c7\'],\n  delivered: [\'已交付\', \'#0d9488\', \'#ccfbf1\'],\n  closed: [\'已完结\', \'#16a34a\', \'#dcfce7\'],\n};\nfunction updateOrdersBadge(n){\n  const el = document.getElementById(\'ordersCount\');\n  if(el) el.textContent = n || 0;\n}\nasync function loadOrdersBadge(){\n  if(!isCreatorView()) return;\n  try{\n    const d = await (await fetch(\'/api/proposals?limit=1\')).json();\n    if(d.ok) updateOrdersBadge(d.pending_orders || 0);\n  }catch(_){}\n}\nfunction openOrdersModal(){\n  const m = document.getElementById(\'ordersModal\');\n  if(m){ m.style.display = \'block\'; loadOrders(); }\n}\nfunction closeOrdersModal(){\n  const m = document.getElementById(\'ordersModal\');\n  if(m) m.style.display = \'none\';\n  loadOrdersBadge();\n}\nfunction setOrderFilter(st){\n  orderStatusFilter = st;\n  document.getElementById(\'ordTabActive\')?.classList.toggle(\'on\', st===\'active\');\n  document.getElementById(\'ordTabClosed\')?.classList.toggle(\'on\', st===\'closed\');\n  document.getElementById(\'ordTabAll\')?.classList.toggle(\'on\', st===\'\');\n  loadOrders();\n}\nasync function loadOrders(){\n  const box = document.getElementById(\'ordersList\');\n  if(!box) return;\n  const q = (document.getElementById(\'ordQ\')?.value || \'\').trim();\n  const p = new URLSearchParams({limit: 100, status: orderStatusFilter, q});\n  const d = await (await fetch(\'/api/proposals?\' + p)).json();\n  if(!d.ok){ box.innerHTML = \'<p class="warn">读取订单失败</p>\'; return; }\n  updateOrdersBadge(d.pending_orders || 0);\n  const rows = d.proposals || [];\n  const sum = document.getElementById(\'ordersSummary\');\n  if(sum) sum.textContent = `当前筛选共 ${rows.length} 单 · 未完结 ${d.pending_orders || 0} 单`;\n  box.innerHTML = rows.map(rec=>{\n    const c = rec.client || {};\n    const st = rec.status || \'new\';\n    const [lbl, fg, bg] = ORD_STATUS_MAP[st] || ORD_STATUS_MAP.new;\n    const titles = (rec.item_titles || []).filter(Boolean).join(\'、\') || \'通用推广方向\';\n    return `<div style="border:1px solid #e2e8f0;border-radius:12px;padding:12px;margin-bottom:10px;background:#fff">\n      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">\n        <div>\n          <b style="font-size:15px">${escHtml(c.shop_name || \'未命名客户\')}</b>\n          <span class="tag">${escHtml(c.industry || \'通用\')}</span>\n          <span class="tag">${escHtml(c.platform || \'\')}</span>\n          <span class="muted">单号：${escHtml(rec.id)} · ${escHtml(rec.created_at || \'\')}</span>\n        </div>\n        <span style="padding:3px 10px;border-radius:999px;font-size:12px;font-weight:700;color:${fg};background:${bg}">${lbl}</span>\n      </div>\n      <div class="muted" style="margin:6px 0">\n        联系方式：${escHtml(c.contact || \'未留\')} ｜ 卖点：${escHtml(c.selling_points || \'—\')}<br>\n        意向案例：${escHtml(titles)}\n        ${rec.closed_at ? `<br>完结时间：${escHtml(rec.closed_at)}` : \'\'}\n      </div>\n      <div class="set-row" style="margin:6px 0 0">\n        <button type="button" class="set-btn primary" onclick="viewOrderDetail(\'${escHtml(rec.id)}\')">📄 查看确认单 & 执行包</button>\n        ${st!==\'in_progress\' && st!==\'closed\' ? `<button type="button" class="set-btn" onclick="changeOrderStatus(\'${escHtml(rec.id)}\',\'in_progress\')">🛠️ 接单制作</button>` : \'\'}\n        ${st!==\'closed\' ? `<button type="button" class="set-btn" style="background:#dcfce7;color:#166534;border-color:#bbf7d0" onclick="changeOrderStatus(\'${escHtml(rec.id)}\',\'closed\')">✅ 完结订单</button>` : `<button type="button" class="set-btn" onclick="changeOrderStatus(\'${escHtml(rec.id)}\',\'in_progress\')">↩ 重新打开</button>`}\n      </div>\n    </div>`;\n  }).join(\'\') || \'<p class="empty">当前筛选下没有订单记录</p>\';\n}\nasync function viewOrderDetail(pid){\n  closeOrdersModal();\n  const d = await (await fetch(\'/api/proposals/\' + encodeURIComponent(pid))).json();\n  if(d.ok){\n    document.getElementById(\'propModal\').style.display = \'block\';\n    renderProposal(d.proposal);\n  }\n}\nasync function changeOrderStatus(pid, status){\n  if(status===\'closed\' && !confirm(\'确定将此客户订单标记为「已完结」吗？\')) return;\n  const r = await fetch(\'/api/proposals/\' + encodeURIComponent(pid) + \'/status\', {\n    method:\'POST\', headers:{\'Content-Type\':\'application/json\'}, body:JSON.stringify({status})\n  });\n  const d = await r.json();\n  if(d.ok){ loadOrders(); }\n}\n\nconst _origRenderMonV37 = typeof renderMonitorReport === \'function\' ? renderMonitorReport : null;\nif(_origRenderMonV37){\n  window.renderMonitorReport = function(d){\n    _origRenderMonV37(d);\n    const cfg = d.config || {};\n    const bEl = document.getElementById(\'monTikhubBudget\');\n    if(bEl) bEl.value = (cfg.tikhub_budget_rmb !== undefined && cfg.tikhub_budget_rmb !== null) ? cfg.tikhub_budget_rmb : 20;\n  };\n}\nconst _origSaveMonV37 = typeof saveMonitorConfig === \'function\' ? saveMonitorConfig : null;\nif(_origSaveMonV37){\n  window.saveMonitorConfig = async function(){\n    const m = document.getElementById(\'monCfgMsg\');\n    const body = {\n      enabled: document.getElementById(\'monEnabled\')?.checked !== false,\n      interval_minutes: Number(document.getElementById(\'monInterval\')?.value || 15),\n      disk_warn_mb: Number(document.getElementById(\'monDiskWarn\')?.value || 1024),\n      tikhub_budget_rmb: Number(document.getElementById(\'monTikhubBudget\')?.value ?? 20),\n    };\n    const d = await (await fetch(\'/api/monitor/config\', {method:\'POST\', headers:{\'Content-Type\':\'application/json\'}, body:JSON.stringify(body)})).json();\n    if(m){ m.style.color = d.ok ? \'#16a34a\' : \'#dc2626\'; m.textContent = d.ok ? \'已保存（含 TikHub 预算上限）\' : \'保存失败\'; }\n  };\n}\n\nconst _origLoadQueueV37 = typeof loadQueue === \'function\' ? loadQueue : null;\nif(_origLoadQueueV37){\n  window.loadQueue = async function(){\n    await _origLoadQueueV37();\n    loadOrdersBadge();\n  };\n}\n'


def patch_settings():
    p = ROOT / "app" / "settings.py"
    if not p.is_file():
        return
    text = p.read_text(encoding="utf-8")
    changed = False
    if '"tikhub_budget_rmb"' not in text:
        if '"monitor":' in text and '"disk_warn_mb": 1024' in text:
            text = text.replace(
                '"disk_warn_mb": 1024',
                '"disk_warn_mb": 1024, "tikhub_budget_rmb": 20.0, "usd_cny_rate": 7.0, "tikhub_warn_pct": 80',
                1,
            )
            changed = True
        elif '"asr": {' in text:
            text = text.replace(
                '"asr": {',
                '"monitor": {"enabled": True, "interval_minutes": 15, "disk_warn_mb": 1024, "tikhub_budget_rmb": 20.0, "usd_cny_rate": 7.0, "tikhub_warn_pct": 80},\n    "asr": {',
                1,
            )
            changed = True
    if '"trends":' not in text and '"asr": {' in text:
        text = text.replace(
            '"asr": {',
            '"trends": {"auto_daily": True, "refresh_hour": 8, "default_platform": "douyin"},\n    "asr": {',
            1,
        )
        changed = True
    if changed:
        p.write_text(text, encoding="utf-8")
        print("✓ 已更新 app/settings.py")
    else:
        print("✓ app/settings.py 已包含 v3.7 字段")


def patch_main():
    p = ROOT / "app" / "main.py"
    if not p.is_file():
        return
    text = p.read_text(encoding="utf-8")
    changed = False

    if "start_daily_trends_scheduler" not in text:
        text = text.replace(
            "start_background_purger()",
            "start_background_purger()\n    from .trends import start_daily_trends_scheduler\n    start_daily_trends_scheduler()",
            1,
        )
        changed = True

    if '"/api/trends/refresh"' not in text and '"/api/asr-config"' in text:
        text = text.replace(
            '"/api/asr-config"',
            '"/api/asr-config", "/api/trends/refresh", "/api/trends/search", "/api/trends/config"',
            1,
        )
        changed = True

    if "/api/trends/refresh" not in text:
        text = text.replace('@app.get("/api/taxonomy")', MAIN_TRENDS_ROUTES + '\n@app.get("/api/taxonomy")', 1)
        changed = True

    if "pending_orders" not in text:
        pat = re.compile(
            r'@app\.get\("/api/proposals"\).*?@app\.post\("/api/proposals/\{pid\}/status"\).*?status_code=404\)',
            re.S,
        )
        if pat.search(text):
            text = pat.sub(MAIN_PROPOSALS_UPGRADE, text, count=1)
            changed = True

    if changed:
        p.write_text(text, encoding="utf-8")
        print("✓ 已更新 app/main.py")
    else:
        print("✓ app/main.py 已包含 v3.7 改动")


def patch_html():
    p = ROOT / "web" / "index.html"
    if not p.is_file():
        return
    text = p.read_text(encoding="utf-8")
    changed = False

    if "openTrendsModal()" not in text:
        text = text.replace(
            '<button id="tabAll" onclick="setMedia(\'\')">全部</button>',
            '<button id="tabAll" onclick="setMedia(\'\')">全部</button>\n    <button type="button" onclick="openTrendsModal()" style="border-color:#f97316;color:#ea580c">🔥 每日热门</button>',
            1,
        )
        changed = True

    if "openOrdersModal()" not in text:
        text = text.replace(
            'onclick="openQueueModal()"',
            'onclick="openOrdersModal()" title="查看客户提交的推广意向单、完结与检索历史订单">📋 客户订单 <span class="badge" id="ordersCount">0</span></button>\n    <button class="btn-header-settings" onclick="openQueueModal()"',
            1,
        )
        changed = True

    if 'id="monTikhubBudget"' not in text and 'id="monDiskWarn"' in text:
        text = text.replace(
            '<button type="button" class="set-btn" onclick="saveMonitorConfig()">保存监控配置</button>',
            '<label>TikHub月预算(¥,0不限)<input id="monTikhubBudget" type="number" min="0" step="1" class="set-input" style="width:78px"></label>\n      <button type="button" class="set-btn" onclick="saveMonitorConfig()">保存监控配置</button>',
            1,
        )
        changed = True

    if 'id="trendsModal"' not in text:
        text = text.replace("</body>", HTML_TRENDS_AND_ORDERS_MODALS + "\n</body>", 1)
        changed = True

    if changed:
        p.write_text(text, encoding="utf-8")
        print("✓ 已更新 web/index.html")
    else:
        print("✓ web/index.html 已包含 v3.7 改动")


def patch_js():
    p = ROOT / "web" / "app.js"
    if not p.is_file():
        return
    text = p.read_text(encoding="utf-8")
    if "openOrdersModal" not in text:
        p.write_text(text + "\n" + JS_V37, encoding="utf-8")
        print("✓ 已更新 web/app.js")
    else:
        print("✓ web/app.js 已包含 v3.7 逻辑")


if __name__ == "__main__":
    patch_settings()
    patch_main()
    patch_html()
    patch_js()
    print("\nv3.7 升级挂载完成！重启服务并 Ctrl+F5 强刷浏览器即可体验。")
