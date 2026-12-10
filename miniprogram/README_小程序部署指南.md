# 灵感圣坛 · 微信小程序后期部署指南（代码已就绪）

本目录为预备好的微信小程序源码（同时内置原生竖屏页 `pages/index` 与 `<web-view>` 套壳页 `pages/webview`），当前无需部署，待后期准备上线时按以下 4 步操作即可：

1. **准备国内 ICP 备案域名 + HTTPS**：将域名反代到 J4125 NAS 的 `linggan-shengtan` 服务。
2. **注册并认证小程序**：建议使用个体户/企业营业执照（认证费 30 元/年），在微信公众平台 → 开发管理 → 服务器域名中配置你的 HTTPS 域名。
3. **配置服务端环境变量（可选，用于 wx.login）**：在 NAS 的 `docker-compose.yml` 中增加 `WX_APPID` 与 `WX_SECRET`。
4. **导入微信开发者工具**：打开微信开发者工具，选择本 `miniprogram/` 目录，修改 `project.config.json` 里的 `appid` 和 `app.js` 里的 `apiBase` 为你的备案域名，预览无误后提交审核发布。
