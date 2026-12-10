const app = getApp();
Page({
  data: { item: null, perms: {}, shootingText: '', promptList: [] },
  onLoad(opts) {
    wx.request({
      url: `${app.globalData.apiBase}/api/items/${opts.id}?view=client`,
      header: { 'X-Client-Token': app.globalData.clientToken, 'X-View-Mode': 'client' },
      success: (res) => {
        const d = res.data || {};
        const item = d.item || d;
        const perms = d._client_perms || app.globalData.perms || {};
        const sh = (item.analysis_slots && item.analysis_slots.shooting) || null;
        const rp = item.recreate_prompts || {};
        const promptList = Object.keys(rp).map(k => ({ model: k, text: (rp[k] && rp[k].text) || String(rp[k] || '') }));
        this.setData({ item, perms, shootingText: sh ? JSON.stringify(sh, null, 2) : '', promptList });
      }
    });
  }
});
