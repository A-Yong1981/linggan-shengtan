const app = getApp();
Page({
  data: { items: [], status: 'guest', wechatId: '' },
  onLoad() { this.checkAuth(); this.loadItems(); },
  onWechatInput(e) { this.setData({ wechatId: e.detail.value }); },
  checkAuth() {
    wx.request({
      url: `${app.globalData.apiBase}/api/client/me`,
      header: { 'X-Client-Token': app.globalData.clientToken },
      success: (res) => {
        if (res.data && res.data.ok) {
          app.globalData.perms = res.data.perms || {};
          this.setData({ status: res.data.status || 'guest' });
        }
      }
    });
  },
  submitApply() {
    if (!this.data.wechatId) return wx.showToast({ title: '请填微信号', icon: 'none' });
    wx.request({
      url: `${app.globalData.apiBase}/api/client/apply`,
      method: 'POST',
      data: { wechat_id: this.data.wechatId },
      success: (res) => {
        const d = res.data || {};
        if (d.token) { app.globalData.clientToken = d.token; wx.setStorageSync('lg_client_token', d.token); }
        wx.showToast({ title: d.message || '已提交', icon: 'none' });
        this.checkAuth();
      }
    });
  },
  loadItems() {
    wx.request({
      url: `${app.globalData.apiBase}/api/items?view=client`,
      header: { 'X-Client-Token': app.globalData.clientToken, 'X-View-Mode': 'client' },
      success: (res) => { this.setData({ items: (res.data && res.data.items) || res.data || [] }); }
    });
  },
  openDetail(e) { wx.navigateTo({ url: `/pages/detail/detail?id=${e.currentTarget.dataset.id}` }); }
});
