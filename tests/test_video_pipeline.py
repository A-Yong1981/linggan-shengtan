"""端到端测试（需要 ffmpeg）：平台分享文案 → Cobalt 解析 → 下载临时视频抽 3 帧 → 按智能体能力给完整视频或只给 3 帧
→ 回写后临时视频销毁；风控时降级存封面；全程后端本地 AI 不参与素材分析。
用法：
  python tests/test_video_pipeline.py
"""
import json
import os
import shutil
import socket
import subprocess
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


def main():
    if not shutil.which("ffmpeg"):
        print("跳过：未安装 ffmpeg")
        return
    tmp_dir = Path(tempfile.mkdtemp(prefix="linggan-video-pipe-"))
    os.environ["LINGGAN_DATA_DIR"] = str(tmp_dir / "data")
    os.environ["LINGGAN_CONFIG_FILE"] = str(tmp_dir / "linggan.config.json")
    os.environ["LINGGAN_MCP_REQUIRE_AUTH"] = "0"
    os.environ["LINGGAN_ASR_PROVIDER"] = "none"
    os.environ["LINGGAN_RELAY_CACHE_TTL"] = "0"
    os.environ["LINGGAN_RELAY_AUTO_TUNNEL"] = "0"
    os.environ["LINGGAN_RELAY_CONFIG_PATHS"] = ""
    os.environ["LINGGAN_DDNS_CONFIG_PATH"] = str(tmp_dir / "no_ddns.yaml")
    os.environ["LINGGAN_PUBLIC_URL"] = ""
    for k in ("GEMINI_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "OLLAMA_URL"):
        os.environ[k] = ""

    import requests
    import uvicorn
    from PIL import Image

    from app.main import app

    mp4_path = tmp_dir / "demo.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=15:duration=4",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(mp4_path)], capture_output=True, check=True)
    mp4_bytes = mp4_path.read_bytes()
    cover_path = tmp_dir / "cover.jpg"
    Image.new("RGB", (400, 300), (20, 140, 220)).save(cover_path, "JPEG")
    cover_bytes = cover_path.read_bytes()
    llm_calls = []

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send(self, code, body=b"", ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/media/demo.mp4":
                return self._send(200, mp4_bytes, "video/mp4")
            if self.path == "/media/cover.jpg":
                return self._send(200, cover_bytes, "image/jpeg")
            return self._send(403 if "blocked" in self.path else 404)

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8", errors="ignore")
            if self.path == "/cobalt/":
                u = json.loads(raw).get("url", "")
                media = "blocked.mp4" if "blocked" in u else "demo.mp4"
                return self._send(200, json.dumps({"url": f"http://127.0.0.1:{srv_port}/media/{media}", "filename": "水果店热卖.mp4"}).encode())
            if self.path.endswith("/chat/completions"):
                llm_calls.append(raw)
                return self._send(200, json.dumps({"choices": [{"message": {"content": "{}"}}]}).encode())
            return self._send(404)

    srv_port = _free_port()
    srv = HTTPServer(("127.0.0.1", srv_port), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    app_port = _free_port()
    os.environ["LINGGAN_PUBLIC_URL"] = f"http://127.0.0.1:{app_port}"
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

    def mcp(name, args):
        r = requests.post(f"{base}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                "params": {"name": name, "arguments": args}}, timeout=60).json()
        return json.loads(r["result"]["content"][0]["text"])

    try:
        requests.post(f"{base}/api/resolver-config", json={"cobalt_api_url": f"http://127.0.0.1:{srv_port}/cobalt"}, timeout=5)
        # 配一个 AI（OpenAI 兼容 mock），用来证明入库时后端不会拿它去分析素材
        requests.post(f"{base}/api/ai-config", json={"provider": "openai", "api_key": "k",
                                                      "base_url": f"http://127.0.0.1:{srv_port}/v1", "model": "gpt-x",
                                                      "proxy_mode": "none"}, timeout=5)

        # 1. 丢个灵感（分享口令）→ 入队不下载
        share = "9.48 复制打开小红书，看看【水果店爆款】 https://www.xiaohongshu.com/explore/abc123/ 砂糖橘"
        q = requests.post(f"{base}/api/items", data={"url": share}, timeout=10).json()
        assert q["ok"] and q["analysis_status"] == "queued" and q["source_url"] == "https://www.xiaohongshu.com/explore/abc123/", q

        # 2. 只能看图的智能体领取 → 下载、抽 3 帧、立即删临时视频
        c1 = mcp("claim_inspiration", {"id": q["id"], "analysis_capability": "images"})
        assert c1["ok"] and c1["analysis_mode"] == "three_frames" and not c1["temp_video_token"], c1
        for k in ("frame_start_abs", "frame_middle_abs", "frame_end_abs"):
            assert Path(c1["item"][k]).exists(), k
        data_dir = Path(os.environ["LINGGAN_DATA_DIR"])
        assert not any((data_dir / ".pending_media").glob("*")), "临时视频应已删除"
        assert not list((data_dir / "library").rglob("*.mp4")), "库里不能存视频"
        print("1. 分享口令入队 → 领取时解析下载 → 抽 3 帧 → 立即删除临时视频通过")

        # 3. 能看完整视频的智能体 → 临时直链，回写即删
        c2 = mcp("ingest_inspiration", {"url": f"http://127.0.0.1:{srv_port}/media/demo.mp4", "keep_temp_video": True})
        assert c2["ok"] and c2["analysis_mode"] == "agent_full_video" and c2["temp_video_url"], c2
        assert requests.get(c2["temp_video_url"], timeout=10).content == mp4_bytes
        done = mcp("complete_inspiration", {"id": c2["id"], "temp_video_token": c2["temp_video_token"],
                                            "source_kind": "ai_generated", "prompt": "完整视频解读提示词", "l2": "水果店"})
        assert done["ok"] and done["item"]["analysis_status"] == "done"
        assert requests.get(c2["temp_video_url"], timeout=5).status_code == 404
        print("2. 完整视频临时直链 → 智能体回写后立即销毁通过")

        # 4. 风控拦截 → 降级存封面（仍是视频素材）
        orig = __import__("app.resolver", fromlist=["_try_cobalt"])._try_cobalt
        q3 = requests.post(f"{base}/api/items", data={"url": "https://www.xiaohongshu.com/explore/blocked/"}, timeout=10).json()
        import app.resolver as res_mod
        res_mod._try_cobalt = lambda u: {"media_url": f"http://127.0.0.1:{srv_port}/media/blocked.mp4",
                                         "cover_url": f"http://127.0.0.1:{srv_port}/media/cover.jpg",
                                         "headers": {}, "resolver": "cobalt", "platform": "douyin"}
        c3 = mcp("claim_inspiration", {"id": q3["id"], "analysis_capability": "images"})
        res_mod._try_cobalt = orig
        assert c3["ok"] and c3["item"]["media_type"] == "video" and c3["analysis_mode"] == "cover_only", c3
        print("3. 风控拦截降级封面（保持视频类型）通过")

        assert not llm_calls, f"后端本地 AI 不应参与素材分析，实际被调用 {len(llm_calls)} 次"
        print("4. 入库全程后端本地 AI 未参与素材分析通过")
    finally:
        server.should_exit = True
        t.join(timeout=3)
        srv.shutdown()


def test_main():
    """pytest 能收集到的入口：直接复用上面现成的 main()，原有的所有断言和覆盖面一字不改，
    只是加这层薄壳，让 pytest tests/ 能发现它（见 P0-P3 强化方案第 6 项的约定）。"""
    main()


if __name__ == "__main__":
    main()
