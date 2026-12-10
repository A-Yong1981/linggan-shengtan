App({
  globalData: {
    // 后期部署时替换为已做国内 ICP 备案的 HTTPS 域名
    apiBase: 'https://your-icp-domain.cn',
    clientToken: '',
    perms: { allow_ai_prompts: false, allow_shooting: false, allow_edit_workflows: false }
  },
  onLaunch() {
    const token = wx.getStorageSync('lg_client_token') || '';
    if (token) this.globalData.clientToken = token;
  }
});
