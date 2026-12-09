"""MCP 服务器：JSON-RPC over stdio（默认），--http 走 Streamable HTTP。
不引入 mcp/fastmcp，只用标准库 + FastAPI（HTTP 模式复用 app/main.py 的 /mcp）。
用法：
  python -m app.mcp_server                 # stdio，给 Claude Desktop / Muse 用
  python -m app.mcp_server --http --port 8081   # Streamable HTTP
stdio 配置示例（Claude Desktop）：
  {"mcpServers": {"linggan-shengtan": {"command": "python", "args": ["-m", "app.mcp_server"], "cwd": "<项目目录>"}}}
"""
import argparse
import json
import sys
import time

from . import auth
from .mcp_audit import record_mcp_event, remember_agent_name, resolve_agent_label
from .mcp_tools import PROMPTS, TOOLS, WORKFLOW_TEXT, call_tool
from .relay import build_integration_payload

SERVER_INFO = {"name": "linggan-shengtan", "title": "灵感圣坛", "version": "3.1.0"}

def handle(
    req: dict,
    request_headers: dict | None = None,
    request_scheme: str = "http",
    client_ip: str = "",
    transport: str = "streamable-http",
) -> dict | None:
    method = req.get("method", "")
    rid = req.get("id")
    params = req.get("params") or {}
    t0 = time.monotonic()
    norm_h = {str(k).lower(): str(v) for k, v in dict(request_headers or {}).items()}
    ua = norm_h.get("user-agent", "")
    explicit_name = norm_h.get("x-agent-name", "")

    if method == "initialize":
        agent_label = remember_agent_name(client_ip, params.get("clientInfo")) or resolve_agent_label(client_ip, explicit_name, ua)
        relay = build_integration_payload(
            request_headers=request_headers,
            request_scheme=request_scheme,
            auth_mode=auth.auth_mode(),
            auth_bound=auth.is_bound(),
            agent_token_enabled=bool(auth.agent_token()),
            mcp_require_auth=auth.mcp_require_auth(),
            mcp_token=auth.mcp_token(),
        )
        base_note = (
            f"检测到外网中转域名：{relay['public_url']}；远程 MCP 地址：{relay['mcp_url']}；"
            f"REST API：{relay['api_base_url']}；静态资源前缀：{relay['files_base_url']}"
            if relay["detected"]
            else f"未检测到外网中转域名，当前本地地址：{relay['local_url']}（MCP：{relay['mcp_url']}）"
        )
        record_mcp_event(
            agent=agent_label, ip=client_ip, transport=transport, method=method,
            args=params.get("clientInfo"), status="ok", duration_ms=int((time.monotonic() - t0) * 1000),
        )
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}, "prompts": {}},
            "serverInfo": {
                **SERVER_INFO,
                "relay": {
                    "detected": relay["detected"],
                    "public_url": relay["public_url"],
                    "mcp_url": relay["mcp_url"],
                    "api_base_url": relay["api_base_url"],
                    "files_base_url": relay["files_base_url"],
                    "source": relay["source"],
                    "provider": relay["provider"],
                },
            },
            "instructions": f"{WORKFLOW_TEXT}\n{base_note}。可调用 get_relay_info 获取完整远程接入配置；素材返回的 preview_url / frame_*_url / original_url 可供非本机智能体直接访问。",
        }}
    agent_label = resolve_agent_label(client_ip, explicit_name, ua)
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        record_mcp_event(
            agent=agent_label, ip=client_ip, transport=transport, method=method,
            status="ok", duration_ms=int((time.monotonic() - t0) * 1000),
        )
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        record_mcp_event(
            agent=agent_label, ip=client_ip, transport=transport, method=method,
            status="ok", duration_ms=int((time.monotonic() - t0) * 1000),
        )
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"prompts": PROMPTS}}
    if method == "prompts/get":
        pname = params.get("name") or PROMPTS[0]["name"]
        pdef = next((p for p in PROMPTS if p["name"] == pname), PROMPTS[0])
        url = ((params.get("arguments") or {}).get("url") or "").strip()
        text = WORKFLOW_TEXT if pname != "process_to_lingganshengtan" else (
            (f"帮我把这个提取、分析到灵感圣坛：{url}\n" if url else "帮我把我刚给的链接/图片/视频提取、分析到灵感圣坛。\n") + WORKFLOW_TEXT)
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "description": pdef["description"],
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}}
    if method == "tools/call":
        tool_name = params.get("name", "")
        tool_args = params.get("arguments") or {}
        try:
            result = call_tool(
                tool_name,
                tool_args,
                request_headers=request_headers,
                request_scheme=request_scheme,
            )
            record_mcp_event(
                agent=agent_label, ip=client_ip, transport=transport, method=method,
                tool=tool_name, args=tool_args, status="ok",
                duration_ms=int((time.monotonic() - t0) * 1000),
            )
            return {"jsonrpc": "2.0", "id": rid, "result": result}
        except Exception as e:
            record_mcp_event(
                agent=agent_label, ip=client_ip, transport=transport, method=method,
                tool=tool_name, args=tool_args, status="error",
                duration_ms=int((time.monotonic() - t0) * 1000), detail=str(e),
            )
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "isError": True,
                "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)}]}}
    if rid is not None:
        record_mcp_event(
            agent=agent_label, ip=client_ip, transport=transport, method=method,
            status="error", duration_ms=int((time.monotonic() - t0) * 1000), detail=f"未知方法：{method}",
        )
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"未知方法：{method}"}}
    return None

def run_stdio() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        resp = handle(req, client_ip="local-stdio", transport="stdio")
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()

def run_http(port: int) -> None:
    import uvicorn
    from .main import app
    uvicorn.run(app, host="127.0.0.1", port=port)

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--http", action="store_true", help="走 Streamable HTTP 而不是 stdio")
    ap.add_argument("--port", type=int, default=8081)
    args = ap.parse_args()
    if args.http:
        run_http(args.port)
    else:
        run_stdio()

if __name__ == "__main__":
    main()
