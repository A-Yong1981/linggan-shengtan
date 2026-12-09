# 🏮 灵感圣坛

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
- 换目录：设环境变量 `LINGGAN_DATA_DIR`，例如 Windows 上 `set LINGGAN_DATA_DIR=D:\灵感圣坛\data`，Docker 里改 `docker-compose.yml` 的 `volumes` 那行（冒号左边改成你的目录）。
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

工具（描述都是中文）：`ingest_inspiration`（丢链接/文件入库）、`search_inspiration`（搜素材）、`get_inspiration`（看一件的完整信息）、`list_by_category`（按分类列）、`ai_recommend`（AI 推荐）。入库后返回本地路径（`rel_path` + `abs_path`），文件就落在数据目录里。

REST 接口：`GET /health`、`GET /api/taxonomy`、`GET /api/items`（筛 q、L1/L2/L3、keywords、media_type）、`GET /api/items/{id}`、`POST /api/items`（传文件或 JSON `{url, prompt, title, L1, L2, L3, keywords, tags, editing_technique, voice_tone, subtitle_style, sticker_style}`）、`POST /api/ai-search`、`POST /api/admin/rebuild`。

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
