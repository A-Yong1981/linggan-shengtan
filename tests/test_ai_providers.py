"""测试 AI 多厂商接入（国内/美国兼容协议）、可用模型拉取、连接测试、代理配置与 AI 语义检索重排。
用法：
  python tests/test_ai_providers.py
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _MockAIHandler(BaseHTTPRequestHandler):
    requests_log: list[dict] = []

    def log_message(self, format, *args):
        pass

    def _send(self, code: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.__class__.requests_log.append({"method": "GET", "path": self.path, "headers": dict(self.headers)})
        if self.path.startswith("/v1/models"):
            self._send(200, {"data": [{"id": "deepseek-chat"}, {"id": "deepseek-reasoner"}, {"id": "qwen-vl-max"}]})
            return
        if self.path.startswith("/v1beta/models") and "key=" in self.path:
            self._send(200, {"models": [
                {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/embedding-001", "supportedGenerationMethods": ["embedContent"]},
            ]})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8", errors="ignore")
        self.__class__.requests_log.append({"method": "POST", "path": self.path, "body": raw, "headers": dict(self.headers)})

        if self.path == "/v1/chat/completions":
            data = json.loads(raw)
            msg = str(data["messages"][0]["content"])
            if "连接成功" in msg:
                reply = "连接成功"
            elif "结构化检索条件" in msg:
                reply = json.dumps({"l1": "视频剪辑", "l2": "水果店", "l3": "", "keywords": ["甜橙", "路人"], "media_type": "video"}, ensure_ascii=False)
            elif "挑选最贴合的前 5 条" in msg:
                reply = json.dumps({
                    "picks": [{"id": "20261209-901", "reason": "街头鲜榨橙汁快剪最适合夏天吸引路人"}],
                    "suggestion": {"editing_technique": "快剪卡点", "voice_tone": "热情老板原声",
                                   "subtitle_style": "大字字幕", "sticker_style": "促销角标",
                                   "reason": "AI 语义匹配推荐街头现榨橙汁案例"},
                }, ensure_ascii=False)
            else:
                reply = "ok"
            self._send(200, {"choices": [{"message": {"content": reply}}]})
            return

        if self.path == "/v1/messages":
            self._send(200, {"content": [{"type": "text", "text": "连接成功"}]})
            return

        if ":generateContent" in self.path:
            self._send(200, {"candidates": [{"content": {"parts": [{"text": "连接成功"}]}}]})
            return

        self._send(404, {"error": "unknown endpoint"})


def main():
    tmp_dir = Path(tempfile.mkdtemp(prefix="linggan-ai-test-"))
    os.environ["LINGGAN_DATA_DIR"] = str(tmp_dir / "data")
    os.environ["LINGGAN_CONFIG_FILE"] = str(tmp_dir / "linggan.config.json")
    os.environ["LINGGAN_MCP_REQUIRE_AUTH"] = "0"
    os.environ["GEMINI_API_KEY"] = ""
    os.environ["OPENAI_API_KEY"] = ""
    os.environ["DEEPSEEK_API_KEY"] = ""
    os.environ["OLLAMA_URL"] = ""

    import requests
    import uvicorn

    from app import db
    from app.ai import AI_PROVIDERS, _build_proxies
    from app.main import app

    # 启动 Mock AI 服务器
    mock_port = _free_port()
    mock_srv = HTTPServer(("127.0.0.1", mock_port), _MockAIHandler)
    threading.Thread(target=mock_srv.serve_forever, daemon=True).start()

    # 启动真实 FastAPI 服务
    app_port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=app_port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{app_port}"
    for _ in range(50):
        try:
            if requests.get(f"{base}/health", timeout=1).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)

    try:
        # 1. 验证国内 + 美国主流厂商列表齐全
        ids = {p["id"] for p in AI_PROVIDERS}
        for req_id in ("deepseek", "qwen", "doubao", "zhipu", "moonshot", "hunyuan", "minimax", "siliconflow", "modelscope",
                       "openai", "gemini", "claude", "grok", "openrouter", "ollama", "custom"):
            assert req_id in ids, f"缺少厂商 {req_id}"
        ms_meta = next(p for p in AI_PROVIDERS if p["id"] == "modelscope")
        assert ms_meta["default_base_url"] == "https://api-inference.modelscope.cn/v1"
        print("1. 国内/美国主流模型厂商清单校验通过，共", len(AI_PROVIDERS), "家")

        # 2. 验证代理构造逻辑（none / system / custom）
        assert _build_proxies({"proxy_mode": "none"}) == {"http": None, "https": None}
        assert _build_proxies({"proxy_mode": "system"}) is None
        assert _build_proxies({"proxy_mode": "custom", "proxy_url": "http://127.0.0.1:7890"}) == {
            "http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"
        }
        print("2. 代理配置（直连/系统/自定义）校验通过")

        # 3. 拉取可用模型 + 测试连接（OpenAI 兼容 / DeepSeek 格式）
        r_models = requests.post(f"{base}/api/ai-config/models", json={
            "provider": "deepseek",
            "api_key": "sk-test-123",
            "base_url": f"http://127.0.0.1:{mock_port}/v1",
            "proxy_mode": "none",
        }, timeout=5)
        assert r_models.status_code == 200
        md = r_models.json()
        assert md["ok"] and "deepseek-chat" in md["models"] and "qwen-vl-max" in md["models"], md

        r_test = requests.post(f"{base}/api/ai-config/test", json={
            "provider": "deepseek",
            "api_key": "sk-test-123",
            "base_url": f"http://127.0.0.1:{mock_port}/v1",
            "model": "deepseek-chat",
            "proxy_mode": "none",
        }, timeout=5)
        assert r_test.status_code == 200 and r_test.json()["ok"] and "连接成功" in r_test.json()["reply"], r_test.json()

        # 4. 测试 Gemini 与 Claude 协议拉取/测试
        r_gem_m = requests.post(f"{base}/api/ai-config/models", json={
            "provider": "gemini",
            "api_key": "gem-test",
            "base_url": f"http://127.0.0.1:{mock_port}/v1beta",
            "proxy_mode": "none",
        }, timeout=5).json()
        assert r_gem_m["ok"] and "gemini-2.5-flash" in r_gem_m["models"] and "embedding-001" not in r_gem_m["models"], r_gem_m

        r_claude = requests.post(f"{base}/api/ai-config/test", json={
            "provider": "claude",
            "api_key": "ant-test",
            "base_url": f"http://127.0.0.1:{mock_port}/v1",
            "model": "claude-3-5-sonnet-latest",
            "proxy_mode": "none",
        }, timeout=5).json()
        assert r_claude["ok"] and "连接成功" in r_claude["reply"], r_claude
        print("3. 可用模型拉取与多协议连接测试通过")

        # 5. 保存 AI 配置（验证 api_key 脱敏且 AI 语义检索重排生效）
        r_save = requests.post(f"{base}/api/ai-config", json={
            "provider": "deepseek",
            "api_key": "sk-secret-key",
            "base_url": f"http://127.0.0.1:{mock_port}/v1",
            "model": "deepseek-chat",
            "proxy_mode": "none",
        }, timeout=5).json()
        assert r_save["ok"] and r_save["configured"] is True
        assert r_save["ai"]["api_key"] == "******" and r_save["ai"]["api_key_set"] is True

        # 种入一条与大白话“夏天街头吸引路人”没有直接字面重合的素材，测试 AI 语义挑选
        db.upsert_item({
            "id": "20261209-901", "title": "鲜榨橙汁街头快剪", "media_type": "video",
            "l1": "视频剪辑", "l2": "水果店", "l3": "烟火气探店",
            "prompt": "阳光下鲜榨橙汁冰块飞溅特写", "keywords": ["甜橙", "果汁"],
            "editing_technique": "快剪卡点", "created_at": "2026-12-09T15:00:00",
        })
        r_search = requests.post(f"{base}/api/ai-search", json={
            "query": "适合夏天街头吸引路人的果汁视频怎么拍"
        }, timeout=5).json()
        assert r_search["ok"] and r_search["recommendations"][0]["id"] == "20261209-901", r_search
        assert "AI 智能检索" in r_search["mode"], r_search
        assert "街头鲜榨橙汁" in r_search["recommendations"][0]["reason"], r_search

        r_mcp = requests.post(f"{base}/mcp", json={
            "jsonrpc": "2.0", "id": 10, "method": "tools/call",
            "params": {"name": "ai_recommend", "arguments": {"query": "适合夏天街头吸引路人的果汁视频怎么拍"}},
        }, timeout=5).json()
        mcp_data = json.loads(r_mcp["result"]["content"][0]["text"])
        assert mcp_data["recommendations"][0]["id"] == "20261209-901", mcp_data
        print("4. AI 配置持久化（脱敏）+ 语义检索重排 + MCP ai_recommend 全部通过")
    finally:
        server.should_exit = True
        t.join(timeout=3)
        mock_srv.shutdown()


def test_main():
    """pytest 收集入口：复用上面的 main()，保留原有断言与覆盖面，不改变测试逻辑。"""
    main()


if __name__ == "__main__":
    main()
