"""多平台智能体接入配置生成：同一个灵感圣坛 MCP，按不同客户端的配置格式自动生成。

地址自适应：本机（127.0.0.1）/ 局域网（自动检测本机网卡 IP）/ 外网中转域名，按智能体所在位置选。
密钥自适应：每个平台可用自己的专用密钥（日志按平台名显示、可单独吊销），没有就用主密钥。
各客户端格式以其官方文档为准；字段写法变化时改这里的 PLATFORMS 即可。
"""
from __future__ import annotations

import json
import os
import socket
import sys
from pathlib import Path

SERVER_NAME = "linggan-shengtan"

PLATFORMS = [
    {"id": "generic", "name": "通用（Streamable HTTP）", "format": "json", "file": "客户端的 MCP 配置",
     "note": "大多数支持远程 MCP 的客户端都能用：类型选 Streamable HTTP，填 URL 和 Authorization 请求头。"},
    {"id": "claude_desktop_local", "name": "Claude Desktop（本机 stdio）", "format": "json", "local_only": True,
     "file": "%APPDATA%\\Claude\\claude_desktop_config.json",
     "note": "智能体和灵感圣坛在同一台电脑时最稳：直接拉起本地进程，不走网络、不需要密钥。"},
    {"id": "claude_desktop_remote", "name": "Claude Desktop（远程，经 mcp-remote）", "format": "json",
     "file": "%APPDATA%\\Claude\\claude_desktop_config.json",
     "note": "需要本机装有 Node.js（npx）。mcp-remote 把远程 HTTP MCP 转成 Claude Desktop 能用的本地进程。"},
    {"id": "claude_code", "name": "Claude Code（命令行）", "format": "shell", "file": "在终端执行",
     "note": "执行一次即可，之后在 Claude Code 里输入 /mcp 查看连接状态。"},
    {"id": "cursor", "name": "Cursor", "format": "json", "file": "~/.cursor/mcp.json（或项目 .cursor/mcp.json）", "note": ""},
    {"id": "vscode", "name": "VS Code / GitHub Copilot", "format": "json", "file": ".vscode/mcp.json（或用户 settings 的 mcp）", "note": ""},
    {"id": "windsurf", "name": "Windsurf", "format": "json", "file": "~/.codeium/windsurf/mcp_config.json", "note": ""},
    {"id": "cline", "name": "Cline / Roo Code", "format": "json", "file": "MCP Servers → Configure → cline_mcp_settings.json", "note": ""},
    {"id": "cherry", "name": "Cherry Studio", "format": "json", "file": "设置 → MCP 服务器 → 添加 → 从 JSON 导入",
     "note": "也可以手动添加：类型选“可流式传输的 HTTP（streamableHttp）”，填 URL 与请求头。"},
    {"id": "trae", "name": "Trae", "format": "json", "file": "AI 设置 → MCP → 手动添加（JSON）", "note": ""},
    {"id": "gemini_cli", "name": "Gemini CLI", "format": "json", "file": "~/.gemini/settings.json", "note": ""},
    {"id": "codex", "name": "OpenAI Codex CLI", "format": "toml", "file": "%USERPROFILE%\\.codex\\config.toml（或项目 .codex/config.toml）",
     "note": "Codex 原生支持 Streamable HTTP（url + http_headers），不需要 Node.js；CLI、IDE 插件、桌面版共用这份配置。旧版 Codex 不认 url 时请先升级。"},
]


def lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))   # 不发包，只为拿到出口网卡 IP
        ips.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    def private(ip):
        return ip.startswith(("10.", "192.168.")) or (ip.startswith("172.") and 16 <= int(ip.split(".")[1]) <= 31)
    return [ip for ip in ips if private(ip)]


def addresses(relay: dict, port: int) -> list[dict]:
    out = [{"id": "local", "name": "本机（同一台电脑）", "base": f"http://127.0.0.1:{port}"}]
    for ip in lan_ips()[:3]:
        out.append({"id": f"lan:{ip}", "name": f"局域网（{ip}）", "base": f"http://{ip}:{port}",
                    "note": "灵感圣坛需监听 0.0.0.0（EXE 默认如此；手动 uvicorn 启动时加 --host 0.0.0.0）"})
    if relay.get("public_url"):
        out.append({"id": "public", "name": "外网中转域名", "base": str(relay["public_url"]).rstrip("/")})
    return out


def _python_cmd(root: Path) -> str:
    for cand in (root / ".venv" / "Scripts" / "python.exe", root / ".venv" / "bin" / "python",
                 root / "venv" / "Scripts" / "python.exe"):
        if cand.is_file():
            return str(cand)
    return "python"


def build_config(platform_id: str, mcp_url: str, token: str = "", require_auth: bool = True,
                 project_root: str = "") -> dict:
    p = next((x for x in PLATFORMS if x["id"] == platform_id), PLATFORMS[0])
    auth = f"Bearer {token}" if (token and require_auth) else ""
    hdr = {"Authorization": auth} if auth else {}
    pid = p["id"]
    if pid == "claude_desktop_local":
        root = Path(project_root or ".")
        cfg = {"mcpServers": {SERVER_NAME: {"command": _python_cmd(root), "args": ["-m", "app.mcp_server"],
                                            "env": {"PYTHONPATH": str(root), "PYTHONIOENCODING": "utf-8"}}}}
        if getattr(sys, "frozen", False):
            cfg = {"_说明": "EXE 版本不支持 stdio 方式，请改用“Claude Desktop（远程，经 mcp-remote）”"}
        text = json.dumps(cfg, ensure_ascii=False, indent=2)
    elif pid == "claude_desktop_remote":
        args = ["-y", "mcp-remote", mcp_url]
        entry: dict = {"command": "npx", "args": args}
        if auth:
            args += ["--header", "Authorization:${LINGGAN_AUTH}"]
            entry["env"] = {"LINGGAN_AUTH": auth}
        if mcp_url.startswith("http://") and "127.0.0.1" not in mcp_url and "localhost" not in mcp_url:
            args.append("--allow-http")
        text = json.dumps({"mcpServers": {SERVER_NAME: entry}}, ensure_ascii=False, indent=2)
    elif pid == "claude_code":
        text = f'claude mcp add --transport http {SERVER_NAME} {mcp_url}' + (f' --header "Authorization: {auth}"' if auth else "")
    elif pid == "cursor" or pid == "trae":
        text = json.dumps({"mcpServers": {SERVER_NAME: {"url": mcp_url, **({"headers": hdr} if hdr else {})}}}, ensure_ascii=False, indent=2)
    elif pid == "vscode":
        text = json.dumps({"servers": {SERVER_NAME: {"type": "http", "url": mcp_url, **({"headers": hdr} if hdr else {})}}}, ensure_ascii=False, indent=2)
    elif pid == "windsurf":
        text = json.dumps({"mcpServers": {SERVER_NAME: {"serverUrl": mcp_url, **({"headers": hdr} if hdr else {})}}}, ensure_ascii=False, indent=2)
    elif pid == "cline":
        text = json.dumps({"mcpServers": {SERVER_NAME: {"type": "streamableHttp", "url": mcp_url,
                                                       **({"headers": hdr} if hdr else {}), "disabled": False}}}, ensure_ascii=False, indent=2)
    elif pid == "cherry":
        # 官方导入示例用 url；Cherry 内部字段是 baseUrl。两个都写，新旧版本都能导入
        text = json.dumps({"mcpServers": {SERVER_NAME: {"name": "灵感圣坛", "type": "streamableHttp", "url": mcp_url, "baseUrl": mcp_url,
                                                       **({"headers": hdr} if hdr else {}), "isActive": True}}}, ensure_ascii=False, indent=2)
    elif pid == "gemini_cli":
        text = json.dumps({"mcpServers": {SERVER_NAME: {"httpUrl": mcp_url, **({"headers": hdr} if hdr else {})}}}, ensure_ascii=False, indent=2)
    elif pid == "codex":
        # 官方文档：Streamable HTTP 服务用 url（必填）+ http_headers（静态请求头）
        text = f'[mcp_servers.{SERVER_NAME}]\nurl = {json.dumps(mcp_url)}\n'
        if auth:
            text += f'http_headers = {{ "Authorization" = {json.dumps(auth)} }}\n'
    else:
        text = json.dumps({"mcpServers": {SERVER_NAME: {"type": "streamable-http", "url": mcp_url,
                                                       **({"headers": hdr} if hdr else {})}}}, ensure_ascii=False, indent=2)
    return {"platform": pid, "name": p["name"], "format": p["format"], "file": p["file"], "note": p.get("note", ""),
            "mcp_url": mcp_url, "uses_token": bool(auth), "config": text,
            "after": "配好后重启该客户端，在对话里说「灵感圣坛丢了灵感帮我处理」或给一个链接说「帮我分析到灵感圣坛」测试。"}


def platforms() -> list[dict]:
    return [{k: v for k, v in p.items()} for p in PLATFORMS]


def project_root() -> str:
    try:
        from .config import PROJECT_ROOT
        return str(PROJECT_ROOT)
    except Exception:
        return os.getcwd()


# ---------- 通用 JSON / 智能体自助配置 JSON（设置页“MCP JSON 配置”框用）----------
UNIVERSAL_SKIP = ("claude_desktop_local",)   # 本机 stdio 写死了项目路径，换电脑不可用，不放进通用包


def build_universal(mcp_url: str, token: str = "", require_auth: bool = True) -> dict:
    """返回 {standard, agent}：
    standard：标准 mcpServers JSON，Cursor / Trae / Cherry Studio / Cline 等大多数客户端可直接粘贴；
    agent：自描述 JSON，发给任何智能体，它能看懂地址、鉴权、入口工具，并按自己所在客户端挑对应格式写入配置。"""
    auth_val = f"Bearer {token}" if (token and require_auth) else ""
    hdr = {"Authorization": auth_val} if auth_val else {}
    standard = {"mcpServers": {SERVER_NAME: {"type": "streamable-http", "url": mcp_url, **({"headers": hdr} if hdr else {})}}}
    try:
        from .mcp_tools import TRIGGER_PHRASES
        triggers = [p for p in TRIGGER_PHRASES if "/" not in p]
    except Exception:
        triggers = ["灵感圣坛丢了灵感帮我处理", "帮我分析到灵感圣坛"]
    clients = {}
    for p in PLATFORMS:
        if p["id"] in UNIVERSAL_SKIP or p["id"] == "generic":
            continue
        c = build_config(p["id"], mcp_url, token=token, require_auth=require_auth)
        entry = {"name": p["name"], "where": p["file"], "format": p["format"]}
        if p["format"] == "json":
            try:
                entry["config"] = json.loads(c["config"])
            except Exception:
                entry["config"] = c["config"]
        else:
            entry["config"] = c["config"]
        if p.get("note"):
            entry["note"] = p["note"]
        clients[p["id"]] = entry
    agent = {
        "$schema_hint": "MCP server connection manifest（灵感圣坛）。智能体读完本 JSON 即可自行完成接入。",
        "server_name": SERVER_NAME,
        "display_name": "灵感圣坛",
        "description": "商业视觉案例库 MCP：入库 / 拆解抖音、小红书等链接与图片视频，检索案例，生成复刻提示词与剪辑工作流。",
        "transport": "streamable-http",
        "protocol": "Model Context Protocol，JSON-RPC 2.0 over HTTP POST（不需要 SSE 长连接）",
        "url": mcp_url,
        "auth": ({"type": "bearer", "header": "Authorization", "value": auth_val} if auth_val else {"type": "none"}),
        "entry_tool": "lingganshengtan",
        "trigger_phrases": triggers,
        "instructions_for_agent": [
            "1. 判断你当前运行在哪个客户端，在 client_configs 里找到同名条目，按 where 指示的位置、按 format 写入 config（JSON 合并到已有的 mcpServers / servers 里，不要覆盖其他服务器）。",
            "2. 列表里没有你的客户端：支持远程 HTTP MCP 的用 standard_config；只支持本地 stdio 的用 client_configs.claude_desktop_remote（经 npx mcp-remote 桥接，需要 Node.js）。",
            "3. 写好后重启或刷新客户端的 MCP 列表，调用 tools/list，应能看到 lingganshengtan 等工具。",
            "4. 返回 401 表示密钥不对或已吊销：请用户在灵感圣坛 设置 → 🌐 外网对接 重新复制配置。",
            "5. 用户说 trigger_phrases 里的话时，调用 lingganshengtan。",
        ],
        "standard_config": standard,
        "client_configs": clients,
    }
    return {"standard": standard, "agent": agent}
