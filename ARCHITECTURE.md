# 架构说明（ARCHITECTURE.md）

> 2026-12 评测报告强化方案落地后补充的架构文档。只讲模块关系和数据流，不配图，需要图示可以把下面的
> mermaid 代码块贴到支持 mermaid 的编辑器里看。

## 1. 整体分层

```
web/ (原生 JS 前端)
  │  HTTP / fetch
  ▼
app/main.py  — FastAPI 实例化、全局中间件（CORS / 无缓存 / OTP 鉴权门禁）、路由挂载、进程启动
  │
  ├─ app/deps.py           — 跨路由共用的请求态判定（谁是创作者 / token 怎么取 / 给客户端脱敏）
  ├─ app/routers/*.py      — 按领域拆分的 HTTP 接口（见下）
  ├─ app/auth.py           — 门面模块，重新导出 session_auth / creator_auth / mcp_auth
  │     ├─ app/session_auth.py   OTP 登录 + 会话 token
  │     ├─ app/creator_auth.py   创作者密码（PBKDF2）
  │     └─ app/mcp_auth.py       MCP 多端密钥 + agent_token
  ├─ app/rate_store.py     — 限流状态存储抽象（默认进程内内存，预留 SQLite/将来 Redis 实现）
  └─ app/logging_conf.py   — 结构化日志配置（stdout，时间/级别/模块名）
  （另外 app/motion_export.py — 把一条素材打包成 .motion 模板 zip，供 items.py 的导出接口调用）
```

## 2. app/routers/ 里各文件对应的领域

| 文件 | 端点前缀/示例 | 职责 |
|---|---|---|
| `auth_api.py` | `/api/creator/*`、`/api/auth/*` | 创作者密码解锁、OTP 绑定登录 |
| `relay_api.py` | `/health`、`/api/relay` | 外网中转探测与配置（Cloudflare / frp / Caddy 等） |
| `settings_api.py` | `/api/storage*`、`/api/ai-config*`、`/api/resolver-config*`、`/api/vector-config*`、`/api/asr-config*`、`/api/autostart`、`/api/taxonomy`、`/api/config/backup\|restore` | 各类可配置项的读写与连通性测试 |
| `mcp.py` | `/mcp`、`/api/mcp-status`、`/api/mcp-clients*`、`/api/mcp-auth` | MCP JSON-RPC 入口与多端密钥管理 |
| `items.py` | `/api/items*`、`/api/tasks*`、`/api/temp-video*`、`/api/image-search`、`/api/ai-search`、`/api/qr` | 素材 CRUD、任务队列、以图/以文搜索 |
| 同上 | `/api/items/{id}/export.motion` | 把素材导出为 .motion 模板包（zip），原图/原视频仅创作者鉴权后打包，依赖 `app/motion_export.py` |
| `admin.py` | `/api/library`、`/api/memory*`、`/api/monitor*`、`/api/trends*`、`/api/proposals*`、`/api/admin/rebuild` | 创作者管理台：全貌统计、链路监控、热点、客户意向单 |
| `files_api.py` | `/files/{path}` | 素材库静态图片文件服务（路径穿越防护 + 原图鉴权） |

拆分原则：**路径、方法、鉴权逻辑与拆分前的 `app/main.py` 完全一致**，只是把代码挪到了对应文件，
互相之间不直接 import 对方的路由模块，公共判定逻辑统一走 `app/deps.py`，避免循环依赖。

## 3. 核心数据流：从"丢一个灵感"到"检索推荐"

```mermaid
flowchart LR
  A[用户/微信小程序\n粘贴链接或上传文件] -->|POST /api/items| B(app/routers/items.py)
  B --> C[app/ingest.py\ncreate_drop_task / ingest_file]
  C --> D[app/resolver.py\n链接清洗/多平台解析/下载临时视频]
  C --> E[app/frames.py\n抽取开头/中间/结尾 3 帧]
  C --> F[(app/db.py\nSQLite + FTS5)]
  F --> G[app/vector_memory.py\n图文向量索引]
  H[MCP 智能体] -->|POST /mcp tools/call| I(app/routers/mcp.py)
  I --> J[app/mcp_tools.py TOOLS\ncall_tool]
  J --> C
  J --> F
  K[用户检索/AI搜索] -->|GET /api/items, POST /api/ai-search| B
  B --> F
  B --> G
  B --> L[app/ai.py\nparse_query / recommend 语义重排]
  L --> M[外部大模型 API\nOpenAI/DeepSeek/Gemini/...]
```

要点：
- **后端本地 AI 不分析素材本身**（不看图/看视频）；素材拆解（主题/分类/关键词/各平台复刻提示词）
  由接入 MCP 的智能体完成，回写走 `app/ingest.py::update_item_fields`。
- 本地 `app/ai.py` 只做两件事：解析用户的大白话检索需求（`parse_query`），以及对检索候选做语义重排
  （`recommend`）；都允许失败回退到纯规则/向量检索（见下面的异常处理说明）。
- 入库后素材最终只保留 3 帧图片 + 原链接，不保留完整视频（除非一次性临时直链给智能体读取）。

## 4. 鉴权体系（三块职责，`app/auth.py` 门面统一对外）

- **session_auth**：Docker 部署下的 OTP（标准库手写 TOTP）+ 会话 token，本地 EXE/本地跑默认关闭。
- **creator_auth**：创作者工作台密码隔离（PBKDF2-HMAC-SHA256），本地与 Docker 通用。
- **mcp_auth**：MCP 远程访问令牌（主密钥 + 每平台一把专用密钥）+ 非本机智能体的静态 agent_token。

`app/deps.py` 里的 `creator_authed()` / `is_creator_view()` 等函数组合判断"这个请求是不是创作者"，
是所有路由模块共用的唯一判定入口，避免各路由各写一套鉴权逻辑。

## 5. 限流 / 状态存储（app/rate_store.py）

当前实现仍是单进程内存字典（`_InMemoryRateStore`），和重构前 `main.py` 里的 `_RATE` 字典行为
完全一致，带自动过期清理。接口是 `rate_ok(bucket, ip, limit, window)`，调用方不关心底层实现。
如果以后要多进程（`uvicorn --workers > 1`）或多容器实例共享限流状态，换成 Redis 或启用文件里
预留的 `SQLiteRateStore` 骨架即可，调用方代码不用改。

## 6. 外部调用超时审计（resolver.py）

审计了 `app/resolver.py` 里所有对外部服务的调用（Cobalt / TikHub / yt-dlp / 抖音直连解析等），
结论：**已覆盖的 `requests.get/post/request` 和 `subprocess.run(yt-dlp)` 调用都带有显式 timeout**
（5~45 秒不等，`download_with_ytdlp` 的下载超时可由调用方传参，默认 240 秒），没有发现遗漏。
`_http_get()` 是对 `requests.get` 的一层透传包装，timeout 由调用方通过 `**kw` 传入——检查了全部
调用点，均显式传了 `timeout=`。本次未发现需要修补的地方。

## 7. 错误码约定

见 `ERROR_CODES.md`。本次只在新拆分出的 `files_api.py` 开始使用 `error_code` 字段，老接口的
`{"ok": false, "error": "..."}` 格式不变。

## 8. 异常处理（P2 新增结构化日志）

`app/db.py`、`app/ai.py`、`app/ingest.py` 里原本一些 `except Exception: pass`（完全吞异常、不留痕迹）
的地方，补上了 `logger.exception(...)` 记录一次完整堆栈再继续——**不改变"失败不阻塞"的原有行为**，
只是现在出问题能在日志里看到，不是无声无息地过去了。日志统一经 `app/logging_conf.py` 配置，输出到
stdout，Docker/systemd 等场景下可直接被日志收集器按行采集。
