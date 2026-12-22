"""门面模块：app/auth.py 原有的所有函数现在分散在三个按职责拆分的模块里：

  - app/session_auth.py  OTP 登录 + 会话 token（SESSION_DAYS、auth_mode、login/logout/check_token ...）
  - app/creator_auth.py  创作者工作台密码隔离（PBKDF2，set/verify/create_creator_token ...）
  - app/mcp_auth.py      MCP 多端密钥 + agent_token（mcp_token、mcp_clients、add/remove_mcp_client ...）

这里把三者的公开函数重新导出，保持 `from . import auth` 后 `auth.xxx(...)` 的老调用方式
不变，避免一次性改动 main.py / mcp_server.py / mcp_tools.py 等所有引用处。
新代码建议直接 import 对应的子模块（session_auth / creator_auth / mcp_auth）。
"""
from .session_auth import (  # noqa: F401
    SESSION_DAYS,
    auth_mode,
    is_bound,
    new_secret,
    otpauth_url,
    qr_data_uri,
    totp,
    verify,
    start_setup,
    confirm_setup,
    login,
    check_session_token,
    check_token,
    logout,
)
from .creator_auth import (  # noqa: F401
    is_creator_password_set,
    set_creator_password,
    verify_creator_password,
    create_creator_token,
    check_creator_token,
)
from .mcp_auth import (  # noqa: F401
    agent_token,
    mcp_token,
    regenerate_mcp_token,
    mcp_require_auth,
    set_mcp_auth,
    mcp_clients,
    token_label,
    add_mcp_client,
    remove_mcp_client,
)

__all__ = [
    "SESSION_DAYS", "auth_mode", "is_bound", "new_secret", "otpauth_url", "qr_data_uri",
    "totp", "verify", "start_setup", "confirm_setup", "login", "check_session_token", "check_token", "logout",
    "is_creator_password_set", "set_creator_password", "verify_creator_password",
    "create_creator_token", "check_creator_token",
    "agent_token", "mcp_token", "regenerate_mcp_token", "mcp_require_auth", "set_mcp_auth",
    "mcp_clients", "token_label", "add_mcp_client", "remove_mcp_client",
]
