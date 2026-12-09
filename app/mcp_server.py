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

from .mcp_tools import TOOLS, call_tool

SERVER_INFO = {"name": "linggan-shengtan", "version": "1.0.0"}

def handle(req: dict) -> dict | None:
    method = req.get("method", "")
    rid = req.get("id")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO}}
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = req.get("params") or {}
        result = call_tool(params.get("name", ""), params.get("arguments") or {})
        return {"jsonrpc": "2.0", "id": rid, "result": result}
    if rid is not None:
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
        resp = handle(req)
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
