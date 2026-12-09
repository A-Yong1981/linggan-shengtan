# 灵感圣坛

> **v3 更新要点（2026-12）**
> - **丢个灵感 = 交给 MCP 智能体的待办队列**：网页里「➕ 丢个灵感」只负责入队（链接不下载，上传的文件先抽 3 帧/存原图）。对接入 MCP 的智能体说「**把我丢个灵感的任务完成**」，它会按 `list_pending_inspirations → claim_inspiration → complete_inspiration` 逐条处理。工作台「🧩 待处理」可查看队列、重新排队、删除。
> - **视频分级解读**：智能体能看完整视频（`analysis_capability='video'`）就发 15 分钟有效、回写即删的临时视频直链；只能看图就立即删除临时视频，只给前/中/尾 3 帧。库里永远只存 3 帧 + 原链。
> - **本地配置的 AI 只做需求理解与检索**：解读客户/创作者的大白话需求、精准检索并重排、解读意向单里的客户需求；**不再用于看图看视频做素材分析**（分析全部交给 MCP 智能体）。
> - **AI 生成 / 实拍区分**：每条素材有 `source_kind`。AI 生成 → 按目标模型优化的 AI 复刻提示词；实拍 → AI 操控剪辑/修图软件的工作流指令 + 用 AI 重新生成同款的提示词。图片同理。
> - **模型提示词库**：`app/prompt_library/*.json`（即梦视频/图片、可灵、Wan2.2、Sora、Veo、Runway、Pika、Midjourney、Flux、SD/ComfyUI），规定语言、长度、结构、运镜词、负向词、参数写法，可自行增改。
> - **剪辑软件 AI 操控模板**：`app/edit_tool_library/*.json`（剪映、Premiere、Hypit、喵兴影业、Photoshop、美图秀秀/醒图、Canva）。Hypit / 喵兴影业的菜单名是通用写法，请按你的版本调整。
> - **向量记忆**：素材摘要、各模型提示词、各软件工作流写入 SQLite `memory_vectors` 表；创作者给提示词点「👍 好用」后，智能体调用 `get_prompt_guide` / `get_edit_tool_guide` 时会优先拿到它作参考。配了 `LINGGAN_EMBEDDING_MODEL`（或设置 `ai.embedding_model`）就用服务商 embedding，否则用本地 n-gram 向量（零依赖、离线可用）。
> - **推广意向单**：客户勾选多个案例 → 打开意向单逐条写需求和自己提供的素材文件名（如“这个卡通图配 001.jpg 按我们店的橙子来复刻”）→ 生成对客确认单；对内执行包按每条素材的来源生成复刻提示词 / AI 操控剪辑工作流，创作者可换模型/软件重新生成，智能体可用 `get_proposal` 读取。
> - **安全修复**：`/files/*` 只放行图片（meta.json 不再外露，原图仅创作者可看）；客户拿不到提示词/执行包；没设创作者密码时只有本机直连算创作者，首次设密码只能在本机完成；创作者切回“客户展厅”视图时接口也按客户脱敏；MCP 用 `file_path` 入库不再删除你的本地原视频；分享口令里的全角标点（，。】）不再混进链接；入库/检索/意向单/MCP 不再阻塞整个服务；前端 XSS 修复；编号改为时间戳+随机后缀防撞号；临时视频后台定时清理。
> - **虚实合成（v3.1）**：一层分类改为 **AI创作 / 视频剪辑 / 虚实合成**（原“电商视觉”自动迁移为“虚实合成”），并与素材来源一一对应：全 AI 生成 → AI创作，全实拍（AI 只做配音/字幕/调色等后期也算）→ 视频剪辑，实拍与 AI 生成画面同时出现 → 虚实合成。虚实合成素材由智能体在 `analysis_slots.segments` 标出每段/每个元素是实拍还是 AI，复刻包只为 AI 部分写生成提示词，剪辑工作流增加抠像合成步骤。
> - **MCP 激活词“灵感圣坛”**：在智能体对话里给链接或上传图片/视频后说「帮我提取/处理/分析到灵感圣坛」，或说「灵感圣坛丢了灵感帮我处理」「把我丢个灵感的任务完成」，智能体都会调用总入口工具 `lingganshengtan`（对话上传的文件没有本机路径时用 `content_base64` 传入）。
> - 环境变量：`LINGGAN_TEMP_VIDEO_TTL`（临时完整视频有效期，秒，默认 900）、`LINGGAN_PENDING_VIDEO_DAYS`（上传视频等智能体领取的最长天数，默认 3）、`LINGGAN_EMBEDDING_MODEL`。
> - 测试：`python tests/test_v3_pipeline.py`（无 ffmpeg 也能跑）；`python tests/test_video_pipeline.py`（需要 ffmpeg）。

本机运行的创作灵感采集平台。图片、视频分两大块预览，图片存原图+提示词，视频不存原视频、只存前中尾 3 帧+来源链接，智能体丢个链接就能拆解归纳入库，还能用大白话问 AI 推荐素材。

## 这是什么（大白话）

- 你在 X、抖音上看到好的图片/视频，丢个链接进来，它就自动存好、分好类、写好提示词。
- 打开网页就是图墙：图片看大图，视频看 3 张帧（开头、中间、结尾），下面就是提示词，一键复制。
- 想给水果店拍视频，不知道用什么剪辑手法、配音、字幕、贴纸？在搜索框用大白话问一句，AI 就从库里找贴合的素材推荐，还归纳出建议给你。

## 怎么跑（三条路，选一条）

### 路 1：Docker（推荐，换电脑也方便）

```bash
docker compose up -d --build
```

打开 http://localhost:8080 。数据在项目下的 `./data` 文件夹。

### 路 2：本地 Python

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows 用 .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8080
```

打开 http://127.0.0.1:8080 。

### 路 3：EXE（Windows 双击）

```bat
build_exe.bat
```

打出来在 `dist\灵感圣坛.exe`，双击就跑。注意：ffmpeg 要另装并放 PATH，或把 `ffmpeg.exe` 放到 exe 同目录，不然视频抽不了帧。

## 数据放哪，怎么换目录

- 数据就是 `data/` 文件夹：每件素材一个文件夹，里面是原图/预览图/3 帧 + `meta.json`，数据库 `linggan.db` 也在 `data/` 里。
- 换目录：Windows/本地在工作台「💾 数据保存目录与远程存储」直接修改或设环境变量 `LINGGAN_DATA_DIR`；Docker 部署在 `.env` 设置 `LINGGAN_HOST_DATA_DIR=/vol2/1000/linggan-shengtan`（默认挂载为容器 `/data`），若想在容器内 WebUI 直接切换 NAS 上任意子目录，可在 `.env` 追加 `LINGGAN_NAS_MOUNT=/vol2` 与 `LINGGAN_NAS_MOUNT_TARGET=/vol2`。
- 备份：直接拷走整个 `data/` 文件夹就是备份。数据库丢了也不怕，跑 `POST /api/admin/rebuild` 或 `python -c "from app.db import rebuild_index; print(rebuild_index())"`，能从 `meta.json` 重建。

## 分类三层怎么改

改 `app/taxonomy.json` 就行：

- 一层（L1）：AI创作 / 视频剪辑
- 二层（L2）：水果店、餐饮、服装、美妆、数码店、家居、旅游、教育、通用（可加）
- 三层（L3）：写实、娃娃屋、赛博朋克、复古胶片、国风、动漫、极简、剧情短剧、绿幕口播、擂台动作、舞蹈（可加；娃娃屋、写实、绿幕口播、擂台动作、舞蹈、剧情短剧这 6 个就是你原来的视频风格，已经映射进来了）

媒体类型 image/video 是独立维度，首页图片、视频两大块切换。

## MCP 怎么接智能体

### stdio（给 Claude Desktop / Muse 本地用）

```json
{"mcpServers": {"linggan-shengtan": {"command": "python", "args": ["-m", "app.mcp_server"], "cwd": "<项目目录>"}}}
```

### Streamable HTTP

```bash
python -m app.mcp_server --http --port 8081
# 或直接用主服务：POST http://127.0.0.1:8080/mcp
```

工具（描述都是中文）：`get_relay_info`（自动检测本机/Docker外网中转域名与远程接入配置）、`ingest_inspiration`（丢链接/文件入库）、`search_inspiration`（搜素材）、`get_inspiration`（看一件的完整信息）、`list_by_category`（按分类列）、`ai_recommend`（AI 推荐）。入库与检索除了返回本地路径（`rel_path` + `abs_path`），在检测到外网中转域名时还会自动附带可直接远程访问的 `preview_url`、`original_url`、`frame_start_url`、`frame_middle_url`、`frame_end_url` 与 `item_api_url`。

### 外网中转域名自动检测（方便非本机智能体对接）

服务会自动按以下顺序检测外网中转域名（并展示在首页「🌐 外网中转域名 & 远程智能体对接」面板）：
1. 环境变量 `LINGGAN_PUBLIC_URL`（如 `https://your-domain.example.com`）
2. HTTP 请求头 `X-Forwarded-Host` / `Host` + `X-Forwarded-Proto` / `CF-Visitor`
3. 本机或容器挂载的中转配置：CloudflaredManager `config.json`（如 `D:\software\CF\config.json`）、`~/.cloudflared/config.yml`、`frpc.toml` / `frpc.ini`、`Caddyfile`、`ngrok.yml` 及隧道日志

REST 接口：`GET /health`、`GET /api/relay`（返回外网中转域名、远程 MCP 地址与客户端配置 JSON）、`GET /api/taxonomy`、`GET /api/items`（筛 q、L1/L2/L3、keywords、media_type）、`GET /api/items/{id}`、`POST /api/items`（传文件或 JSON `{url, prompt, title, L1, L2, L3, keywords, tags, editing_technique, voice_tone, subtitle_style, sticker_style}`）、`POST /api/ai-search`、`POST /api/admin/rebuild`。

Docker 部署支持外网中转：
- **方式 A（复用宿主机隧道配置）**：复制 `.env.example` 为 `.env`，设置 `RELAY_CONFIG_DIR=D:\software\CF`（或 `~/.cloudflared`），`docker compose up -d --build` 会只读挂载到 `/relay-config` 并自动检测出公网域名。
- **方式 B（手动指定或请求头透传）**：在 `.env` 设置 `LINGGAN_PUBLIC_URL=https://你的中转域名`，或让反代/Cloudflare Tunnel 透传 `Host` / `X-Forwarded-Host`。
- **方式 C（容器内直跑 cloudflared）**：在 `.env` 设置 `CLOUDFLARE_TUNNEL_TOKEN` 与 `LINGGAN_PUBLIC_URL`，运行 `docker compose --profile tunnel up -d`。
- **远程智能体鉴权与 `/mcp` 守门**：默认开启 `/mcp` Bearer Token 守门（工作台设置「🌐 外网域名 & 远程智能体对接」可直接复制或重置 `mcp_token`；也可在 `.env` 配置 `LINGGAN_AGENT_TOKEN` 固定密钥）。非本机智能体携带 `Authorization: Bearer <token>` 或 `X-API-Key: <token>` 访问 `/mcp`、`/api/*` 与 `/files/*`。工作台「📡 MCP 连接状态与智能体操作日志」可实时查看接入过的智能体与每次工具调用记录（`GET /api/mcp-status`）。
- **系统配置备份与还原**：工作台「💼 系统配置备份与还原」支持一键导出仅包含配置的 `.json`（不含素材本身）；重装或迁移后导入配置包（`POST /api/config/restore`），只要原数据目录完整即可恢复平台设置并自动重建 SQLite 素材索引。

## AI 反推和 AI 检索怎么配 key（不配也能用）

- 提示词反推：有原文就一字不改存原文（`prompt_source` 标来源）；没有原文才反推。顺序：环境变量 `GEMINI_API_KEY`（模型默认 `gemini-2.5-flash`，可改 `GEMINI_MODEL`）→ 本地 Ollama（`OLLAMA_URL` + `OLLAMA_MODEL`，默认 `qwen2.5vl:3b`）→ 都没有就标“无原文未反推”，绝不编造。
- AI 检索：`POST /api/ai-search {"query": "给一家水果店拍的视频适合哪种剪辑手法…"}`。有 key 时先让 LLM 把需求解析成结构化筛选再搜；没 key 时用关键词抽取（按 L2/L3 词表匹配）同样能出推荐，返回 top 5 素材（带理由）+ 归纳建议（剪辑手法、配音音色、字幕风格、贴纸风格）。
- **密钥绝不写进代码、绝不进 git**，只放环境变量或 `docker-compose.yml` 的 environment 里（示例留空）。

## 创作方案（每条素材怎么用它来做）

点开一条素材，提示词下面就是“创作方案”，二选一：

- **AI 复刻**：选视频模型，如 Muse、SD、Wan2.2、可灵、即梦、Sora、Runway、Pika，也可以自己填别的模型名。
- **视频剪辑创作**：选剪辑工具，如剪映、PR、喵兴影业、Hypit，再写一行剪辑工作流（比如“AI 配音 + 自动字幕 + 贴纸”）。

“复制提示词 + 创作方案”会把提示词和这行方案一起复制走；新增素材时也能直接填好。智能体投递（MCP / REST）也支持这四个字段：`creation_mode`（ai_recreate 或 video_edit）、`ai_model`、`edit_tool`、`edit_workflow`。老素材没有方案也能用，库升级时自动补列、不删数据。

## Docker 登录 OTP（只在 Docker 部署时要，本地 EXE 不用）
- Docker Compose 里已设 `LINGGAN_AUTH_MODE: otp`。第一次打开网页，会让你扫码绑定：用手机验证器 App（Google / 微软验证器都行）扫二维码，输 6 位数确认，绑定成功后以后登录都要输 OTP。
- 换绑：网页最下面的“设置：换绑 OTP”里点“开始换绑”，扫新码、输新码确认，通过后旧码立即作废。换绑失败旧码还能用，不会把自己锁外面。
- 丢了手机 / 密钥怎么办：先备份 `data/`，然后删掉 `data/auth.json`，重启服务，就能重新扫码绑定。**删之前一定先备份 data，不然素材还在、只是要重绑。**
- 本地 Python 和本地 EXE 默认 `LINGGAN_AUTH_MODE=none`，不用 OTP，双击直接进；EXE 打包后即使环境变量写了 otp 也强制免 OTP。

## 种子示例

```bash
python scripts/seed_demo.py
```

种 3 条水果店视频素材（含剪辑手法/配音/字幕/贴纸），用来试 AI 检索。

## 目录结构

```
linggan-shengtan/
  README.md  LICENSE  .gitignore  requirements.txt
  Dockerfile  docker-compose.yml  pyinstaller.spec  build_exe.bat  build_exe.sh
  app/  main.py db.py ingest.py frames.py ai.py config.py taxonomy.json mcp_server.py mcp_tools.py
  web/  index.html app.js style.css
  scripts/seed_demo.py
  tests/test_ingest_frames.py
  data/  （运行时生成，不进 git）
```
