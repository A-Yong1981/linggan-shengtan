# 错误码约定（ERROR_CODES.md）

本项目历史接口统一用 `{"ok": false, "error": "人话错误信息"}` 返回错误，前端一直按这个格式解析，
**这个格式不变**。

从本次重构（2026-12）新增/改动的模块开始，在此基础上追加一个稳定的英文 `error_code` 字段，
方便程序化判断（不用解析中文文案做分支）：

```json
{"ok": false, "error": "不允许访问该类型文件", "error_code": "FORBIDDEN_FILE_TYPE"}
```

## 使用范围

目前只在以下新增/拆分出的模块里使用：

- `app/routers/files_api.py`（`/files/{path}`）
- `app/routers/items.py` 里新增的 `GET /api/items/{id}/export.motion`（.motion 模板导出接口，
  是本次新增的接口，不是从 `main.py` 原样搬运的老接口，所以从一开始就带 `error_code`；
  `items.py` 里其余原有接口仍维持老格式，不受影响）

其余老接口（`app/routers/items.py`、`settings_api.py`、`admin.py`、`mcp.py`、`auth_api.py` 等，
均原样从 `app/main.py` 搬运）暂未补 `error_code`，避免这次重构顺带改动大量既有响应结构。
后续谁改到哪个老接口，顺手给那个接口补上即可，不需要一次性全量改造。

## 已定义的错误码

| error_code | 含义 | 出现位置 |
|---|---|---|
| `INVALID_PATH` | 请求路径解析后超出允许的目录范围（路径穿越） | `files_api.serve_library_file` |
| `FORBIDDEN_FILE_TYPE` | 文件类型不在允许的白名单里 | `files_api.serve_library_file` |
| `FORBIDDEN_ORIGINAL` | 原图类文件需要创作者鉴权才能访问 | `files_api.serve_library_file` |
| `FILE_NOT_FOUND` | 目标文件不存在 | `files_api.serve_library_file` |
| `ITEM_NOT_FOUND` | 素材编号不存在 | `items.item_export_motion` |

## 新增错误码时的约定

- 全大写 + 下划线，`SCREAMING_SNAKE_CASE`，见名知意，不要用递增数字编号。
- 同一种语义全项目只用一个码（比如"路径非法"不要在不同模块分别发明不同名字）。
- 加完记得回来这张表登记一行，否则后来人不知道这个码存在。
