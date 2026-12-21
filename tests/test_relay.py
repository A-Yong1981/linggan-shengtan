"""测试 DDNS-go 预填、Cloudflare/DDNS 勾选切换、自定义数据目录、简单丢灵感入库、无价格客户意向、MCP 与 API。
用法：
  python tests/test_relay.py
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    tmp_dir = Path(tempfile.mkdtemp(prefix="linggan-relay-test-"))
    os.environ["LINGGAN_DATA_DIR"] = str(tmp_dir / "data1")
    os.environ["LINGGAN_CONFIG_FILE"] = str(tmp_dir / "linggan.config.json")
    os.environ["LINGGAN_MCP_REQUIRE_AUTH"] = "0"
    os.environ["LINGGAN_RELAY_CACHE_TTL"] = "0"
    os.environ["LINGGAN_PUBLIC_URL"] = ""
    os.environ["LINGGAN_RELAY_AUTO_TUNNEL"] = ""
    os.environ["LINGGAN_RELAY_CONFIG_PATHS"] = ""
    os.environ["LINGGAN_RELAY_SCAN_DIRS"] = ""

    import requests
    import uvicorn
    from PIL import Image

    from app.ingest import ingest_file
    from app.main import app
    from app.relay import detect_relay, enrich_item_urls

    # 1. 测试 DDNS-go 检测与 sub:root 转换
    ddns_file = tmp_dir / ".ddns_go_config.yaml"
    ddns_file.write_text(
        "dnsconf:\n"
        "  - ipv4:\n"
        "      enable: false\n"
        "      domains:\n"
        "        - ''\n"
        "    ipv6:\n"
        "      enable: true\n"
        "      domains:\n"
        "        - ddns-primary.example.asia\n"
        "  - ipv6:\n"
        "      enable: true\n"
        "      domains:\n"
        "        - i5:subtest.example.cc\n",
        encoding="utf-8",
    )
    os.environ["LINGGAN_DDNS_CONFIG_PATH"] = str(ddns_file)
    res = detect_relay(local_port=8080, refresh=True)
    assert res["detected"] is True, res
    assert res["ddns_suggested_url"] == "http://ddns-primary.example.asia:8080", res
    ddns_urls = {c["url"] for c in res["ddns_candidates"]}
    assert "http://i5.subtest.example.cc:8080" in ddns_urls, ddns_urls
    print("1. DDNS-go 域名解析与预填通过：", ddns_urls)

    # 2. 测试 enrich_item_urls
    enriched = enrich_item_urls(
        {
            "id": "20261209-001",
            "preview_path": r"library\images\AI创作\通用\写实\20261209-001-测试\preview.jpg",
        },
        base_url="https://cf.example.net",
        public_url="https://cf.example.net",
    )
    assert enriched["preview_url"].startswith("https://cf.example.net/files/images/"), enriched
    print("2. 素材远程 URL 拼装通过：", enriched["preview_url"])

    # 3. 启动真实 uvicorn 测试全链路
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            if requests.get(f"{base}/health", timeout=1).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)

    try:
        # 3a. 勾选 Cloudflare Tunnel -> MCP 配置切换为 Cloudflare 域名
        r_cf = requests.post(f"{base}/api/relay", json={
            "active_mode": "cloudflare",
            "cloudflare_url": "https://cf-chosen.example.net",
            "ddns_url": "http://ddns-primary.example.asia:8080",
        }, timeout=5)
        assert r_cf.status_code == 200 and r_cf.json()["mcp_url"] == "https://cf-chosen.example.net/mcp", r_cf.json()

        r_init_cf = requests.post(f"{base}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}, timeout=5)
        assert r_init_cf.json()["result"]["serverInfo"]["relay"]["mcp_url"] == "https://cf-chosen.example.net/mcp"

        # 3b. 勾选 DDNS-go（并修改端口）-> MCP 配置切换为 DDNS-go 域名
        r_ddns = requests.post(f"{base}/api/relay", json={
            "active_mode": "ddns",
            "cloudflare_url": "https://cf-chosen.example.net",
            "ddns_url": "https://i5.subtest.example.cc:9443",
        }, timeout=5)
        assert r_ddns.status_code == 200 and r_ddns.json()["mcp_url"] == "https://i5.subtest.example.cc:9443/mcp", r_ddns.json()

        r_tool = requests.post(f"{base}/mcp", json={
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "get_relay_info", "arguments": {"refresh": True}},
        }, timeout=5)
        tool_payload = json.loads(r_tool.json()["result"]["content"][0]["text"])
        assert tool_payload["mcp_url"] == "https://i5.subtest.example.cc:9443/mcp", tool_payload
        print("3. Cloudflare Tunnel vs DDNS-go 勾选切换 MCP 配置通过")

        # 3c. 自定义数据保存目录热切换 + 静态文件动态访问
        data2 = tmp_dir / "data_custom"
        r_st = requests.post(f"{base}/api/storage", json={"mode": "local", "data_dir": str(data2)}, timeout=5)
        assert r_st.status_code == 200 and Path(r_st.json()["active_data_dir"]) == data2, r_st.json()

        img = tmp_dir / "fruit_note.jpg"
        Image.new("RGB", (400, 300), (255, 140, 60)).save(img, "JPEG")
        with open(img, "rb") as f:
            r_up = requests.post(f"{base}/api/items", files={"file": ("fruit.jpg", f, "image/jpeg")},
                                 data={"note": "给水果店拍宣传图参考"}, timeout=10)
        assert r_up.status_code == 200, r_up.text
        up_item = r_up.json()
        assert up_item["analysis_status"] == "ready" and up_item["user_note"] == "给水果店拍宣传图参考", up_item
        assert (data2 / up_item["preview_path"]).is_file(), "未写入自定义数据目录"

        # 验证 /files 动态路由命中新目录
        rel_sub = up_item["preview_path"].replace("\\", "/").removeprefix("library/")
        r_file = requests.get(f"{base}/files/{rel_sub}", timeout=5)
        assert r_file.status_code == 200 and len(r_file.content) > 100

        # 验证智能体调用 update_inspiration 补充字段（v3 由 MCP 智能体完成分类与提示词）
        r_upd = requests.post(f"{base}/mcp", json={
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "update_inspiration", "arguments": {
                "id": up_item["id"], "l2": "水果店", "l3": "高质感商业风", "prompt": "新鲜水果店特写",
            }},
        }, timeout=5)
        upd_payload = json.loads(r_upd.json()["result"]["content"][0]["text"])
        assert upd_payload["item"]["l2"] == "水果店" and upd_payload["item"]["l3"] == "高质感商业风" and upd_payload["item"]["prompt"] == "新鲜水果店特写"
        print("4. 自定义数据目录切换 + 丢灵感队列入库 + 智能体补充通过")

        # 3d. 验证客户意向确认单不包含任何价格/预算字样
        r_prop = requests.post(f"{base}/api/proposals", json={
            "shop_name": "鲜果园", "industry": "水果店", "platform": "抖音同城团购 (9:16)",
            "selling_points": "现摘现发", "item_ids": [up_item["id"]],
        }, timeout=5)
        assert r_prop.status_code == 200
        brief = r_prop.json()["proposal"]["result"]["client_brief"]
        for forbidden in ("预算", "档位", "800-2000", "300-800", "2000-5000", "元"):
            assert forbidden not in brief, f"客户意向不应含价格词 {forbidden}: {brief}"
        print("5. 客户意向无价格校验通过")

        # 3e. 开机自启 VBS
        startup_dir = tmp_dir / "startup"
        os.environ["LINGGAN_STARTUP_DIR"] = str(startup_dir)
        assert requests.post(f"{base}/api/autostart", json={"enabled": True}, timeout=5).json()["enabled"] is True
        assert (startup_dir / "LingganShengtan.vbs").is_file()
        assert requests.post(f"{base}/api/autostart", json={"enabled": False}, timeout=5).json()["enabled"] is False
        print("6. 全部集成测试通过")
    finally:
        server.should_exit = True
        t.join(timeout=3)


def test_main():
    """pytest 能收集到的入口：直接复用上面现成的 main()，原有的所有断言和覆盖面一字不改，
    只是加这层薄壳，让 pytest tests/ 能发现它（见 P0-P3 强化方案第 6 项的约定）。"""
    main()


if __name__ == "__main__":
    main()
