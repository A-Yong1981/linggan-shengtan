"""main.py 拆分出的领域路由包（P1 重构）：每个文件对应原 main.py 里的一块端点，
路径、方法、鉴权逻辑保持和拆分前完全一致，只是搬了文件位置。

  auth_api.py      /api/creator/* 、/api/auth/*（创作者密码 + OTP 登录相关 HTTP 接口）
  relay_api.py     /health 、/api/relay（外网中转探测与配置）
  settings_api.py  /api/storage*、/api/ai-config*、/api/resolver-config*、/api/vector-config*、
                    /api/asr-config*、/api/autostart、/api/taxonomy、/api/config/backup|restore
  mcp.py           /mcp（JSON-RPC discovery + 调用）、/api/mcp-status、/api/mcp-clients*、/api/mcp-auth
  items.py         /api/items*、/api/tasks*、/api/temp-video*、/api/image-search、/api/ai-search、/api/qr
  admin.py         /api/library、/api/memory*、/api/monitor*、/api/trends*、/api/proposals*、/api/admin/rebuild
  files_api.py     /files/{path} 静态素材文件服务（原图鉴权 + 路径穿越防护）

公共的"谁是创作者 / token 怎么取 / 给客户端脱敏"等判定逻辑在 app/deps.py，各路由模块都从那里取，
不互相 import，避免循环依赖。
"""
