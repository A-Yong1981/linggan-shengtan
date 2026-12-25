---
name: weixin-sph-download
description: >-
  通过腾讯元宝同源解析接口与微信视频号 finder-preview 接口下载微信视频号分享链接（https://weixin.qq.com/sph/<ID>）的原始 MP4 视频文件，无需微信扫码登录。当智能体遇到微信视频号分享链接需要下载、解析或入库灵感圣坛时使用本技能。
---

# 微信视频号视频下载技能（免扫码）

将微信视频号分享链接 `https://weixin.qq.com/sph/<ID>` 解析并下载为本地原始 MP4（`h264 + aac`），支持批量链接与 JSON 元数据输出。

## 核心原理

1. 启动独立 profile、非无头的本机 Google Chrome（调试端口默认 `9229`，避开 Electron/日常 Chrome 端口）打开 `https://yuanbao.tencent.com/`，利用首次访问自动下发的匿名设备 Cookie（`hy_user=a_did_...`，**无需微信扫码**）。
2. 通过 CDP `Runtime.evaluate` 在元宝同源上下文内调用 `POST /api/weixin/get_parse_result`，拿到 `playable_url`（含 `token`、`eid`）、作者、文案与封面。
3. 使用 `playable_url` 查询参数里的 `token` 与 `eid`（**严禁误用顶层 `wx_export_id`**），带 `Referer=playable_url` 和 `Origin=https://channels.weixin.qq.com` 请求 `POST https://channels.weixin.qq.com/finder-preview/api/feed/get_feed_info`，取 `data.feedInfo.h264VideoInfo.videoUrl`（回退 `feedInfo.videoUrl`）。
4. 带 `Referer: https://channels.weixin.qq.com/` 直连下载 MP4，校验 `ftyp` 文件头并用 `ffprobe` 验证音视频流。

## 前置要求

- Node.js >= 22（内置 `WebSocket` 与 `fetch`）
- 本机 Google Chrome（macOS 默认 `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`，可通过环境变量 `CHROME_BIN` 指定其他系统路径）
- 直连 `yuanbao.tencent.com`、`channels.weixin.qq.com`、`finder.video.qq.com`（**不要走代理**；若 shell 配了代理环境变量，执行前清空 `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY`）

## 标准执行步骤

### 1. 运行内置下载脚本

如果本地已有本仓库，直接运行 `.agents/skills/weixin-sph-download/scripts/download_weixin_sph.mjs`；若你是远程接入 MCP 的智能体，可从 `get_skill(name="weixin-sph-download")` 或资源 `skill://weixin-sph-download/scripts/download_weixin_sph.mjs` 获取脚本保存到本地临时目录后执行：

```bash
HTTP_PROXY= HTTPS_PROXY= ALL_PROXY= http_proxy= https_proxy= all_proxy= \
node download_weixin_sph.mjs \
  --out "/tmp/sph_downloads" \
  --json \
  "https://weixin.qq.com/sph/<ID>"
```

参数说明：
- `--out <dir>`：可选，输出目录，默认当前工作目录（不存在时自动创建）。
- `--port <port>`：可选，Chrome 远程调试端口，默认 `9229`（若被占用可换 `9230` 等）。
- `--json`：可选，每条下载完成后输出一行 `RESULT_JSON:{...}`，包含 `path`、`sph_id`、`author`、`desc`、`cover_url`、`size_bytes`。

### 2. 校验下载文件

```bash
ffprobe -v error -show_entries format=duration,size \
  -show_entries stream=codec_name,width,height \
  -of default=noprint_wrappers=1 "<输出文件>.mp4"
```

### 3. 入库到灵感圣坛

拿到下载后的本地 MP4 后：
1. 观看完整视频（或抽帧+音频转写）；
2. 通过 `lingganshengtan(file_path=..., source_url=原链接)` / `content_base64` / `POST <api_base_url>/items` 上传视频；
3. 调用 `complete_inspiration` 回写完整拆解结果并 `get_inspiration` 复核。

## 禁止踩坑（已验证无效）

- 不要直接 `curl https://weixin.qq.com/sph/<ID>`（仅返回 SPA 空壳）。
- 不要匿名 `curl` 调元宝解析接口（缺同源 `hy_user` Cookie 会报 `code: 20000`）。
- 不要给调试 Chrome 加 `--headless`（沙箱会阻断页面/Cookie 初始化）。
- 不要用 `yt-dlp` / Cobalt / TikHub 解析视频号链接。
- 不要在 `get_feed_info` 中遗漏 `baseReq.generalToken` 或误用 `wx_export_id`。
