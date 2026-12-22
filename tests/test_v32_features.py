"""v3.2 回归测试：原文保留 + 自动占位符模板 + prompt_source 锁定、仅传 cn_prompt_template 一步入库、
抖音内置解析与失败原因记录、文本/图文向量服务（模拟）、以图搜图、多平台 MCP 配置与专用密钥、MCP 协议兼容、日志分页。
用法（不依赖 pytest，不需要真实向量服务和网络）：
  python tests/test_v32_features.py
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _make_client(app):
    try:
        from fastapi.testclient import TestClient
        return TestClient(app)
    except Exception:
        import asyncio
        import httpx

        class _Shim:
            def _req(self, method, url, **kw):
                async def go():
                    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
                    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as ac:
                        return await ac.request(method, url, **kw)
                return asyncio.run(go())

            def get(self, url, **kw):
                return self._req("GET", url, **kw)

            def post(self, url, **kw):
                return self._req("POST", url, **kw)

            def delete(self, url, **kw):
                return self._req("DELETE", url, **kw)
        return _Shim()


class _Resp:
    def __init__(self, code, data=None, text="", url=""):
        self.status_code = code
        self._data = data
        self.text = text
        self.url = url

    def json(self):
        return self._data


def _mcp(c, name, args, headers=None):
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}},
               headers=headers or {})
    assert r.status_code == 200, r.text
    return json.loads(r.json()["result"]["content"][0]["text"])


def main():
    tmp = Path(tempfile.mkdtemp(prefix="linggan-v32-"))
    if os.environ.get("LINGGAN_KEEP_TEST_DATA") != "1":
        atexit.register(shutil.rmtree, str(tmp), True)   # 测试素材用完即删
    os.environ["LINGGAN_DATA_DIR"] = str(tmp / "data")
    os.environ["LINGGAN_CONFIG_FILE"] = str(tmp / "linggan.config.json")
    os.environ["LINGGAN_AUTH_MODE"] = "none"
    os.environ["LINGGAN_MCP_REQUIRE_AUTH"] = "0"
    for k in ("GEMINI_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "OLLAMA_URL",
              "LINGGAN_TEXT_EMBED_URL", "LINGGAN_CLIP_URL", "LINGGAN_EMBEDDING_MODEL"):
        os.environ[k] = ""

    from PIL import Image

    from app import db, ingest, library, resolver, vector_memory
    from app.main import app

    # ---------- 1. 原文保留 + 自动占位符模板 + prompt_source 不被覆盖 ----------
    img = tmp / "orig.png"
    Image.new("RGB", (400, 400), (240, 160, 30)).save(img)
    it = ingest.create_drop_task(src_path=img, filename="orig.png", meta={
        "original_prompt": "鲜果园砂糖橘堆满木箱，旁边写着“现摘现发”，9.9元一斤，暖光微距",
        "prompt_source": "用户提供原文"})
    assert it["original_prompt"].startswith("鲜果园砂糖橘") and it["prompt_source"] == "用户提供原文", it
    tpl0 = it["analysis_slots"]["cn_prompt_template"]
    assert "{{价格/优惠}}" in tpl0 and "{{画面文字}}" in tpl0 and it["analysis_slots"]["cn_prompt_template_source"] == "auto", tpl0
    done = ingest.complete_item(it["id"], {"prompt": "智能体：橙色水果特写，商业摄影", "prompt_source": "智能体拆解",
                                           "analysis_slots": {"subject": "砂糖橘", "scene": "木箱"}, "l2": "水果店",
                                           "source_kind": "real_shot"})["item"]
    assert done["prompt"] == done["original_prompt"], "智能体回写不能覆盖原文"
    assert done["prompt_source"] == "用户提供原文", done["prompt_source"]
    assert done["analysis_slots"]["agent_prompt"].startswith("智能体："), done["analysis_slots"]
    tpl = done["analysis_slots"]["cn_prompt_template"]
    assert "{{核心主体}}" in tpl and "{{环境场景}}" in tpl and "砂糖橘" not in tpl, tpl
    # 智能体给了模板 → 不被自动覆盖；再次回写也不改来源
    done2 = ingest.complete_item(it["id"], {"cn_prompt_template": "C4D 粘土风，{{核心主体}} 放在 {{环境场景}}"})["item"]
    assert done2["analysis_slots"]["cn_prompt_template"].startswith("C4D") and done2["analysis_slots"]["cn_prompt_template_source"] == "agent"
    done3 = ingest.complete_item(it["id"], {"theme": "新主题"})["item"]
    assert done3["analysis_slots"]["cn_prompt_template"].startswith("C4D") and done3["prompt_source"] == "用户提供原文"
    # 创作者可以改原文
    cr = ingest.update_item_fields(it["id"], {"original_prompt": "创作者改过的原文"}, actor="creator")["item"]
    assert cr["original_prompt"] == "创作者改过的原文"
    # 没有原文时：智能体首次写入的来源保留，后续回写不改来源
    it2 = ingest.create_drop_task(src_path=img, filename="b.png", meta={})
    a1 = ingest.complete_item(it2["id"], {"prompt": "第一次拆解", "prompt_source": "Claude 完整视频分析", "l2": "通用"})["item"]
    a2 = ingest.complete_item(it2["id"], {"prompt": "第二次拆解"})["item"]
    assert a2["prompt"] == "第二次拆解" and a2["prompt_source"] == "Claude 完整视频分析", (a1["prompt_source"], a2["prompt_source"])
    print("1. 原文一字不改保留 + 自动占位符模板 + prompt_source 不被覆盖 通过")

    # ---------- 2. 仅传 cn_prompt_template 也能一步入库 ----------
    one = ingest.ingest_file(img, filename="c.png", meta={"cn_prompt_template": "极简白底，{{核心主体}} 居中悬浮", "_from_agent": True}, keep_temp_video=False)
    assert one["analysis_status"] == "done", one["analysis_status"]
    assert one["prompt"] == "极简白底，{{核心主体}} 居中悬浮" and img.exists()
    assert library.templatize_prompt("已经是{{核心主体}}模板")[0] == "已经是{{核心主体}}模板"
    print("2. 仅传 cn_prompt_template 一步入库完成 通过")

    # ---------- 3. 抖音内置解析 + 失败原因记录 ----------
    router = {"loaderData": {"video_(id)/page": {"videoInfoRes": {"item_list": [{
        "desc": "水果店老板教你挑砂糖橘", "author": {"nickname": "鲜果老王"},
        "video": {"play_addr": {"url_list": ["https://aweme.snssdk.com/aweme/v1/playwm/?video_id=v0xyz"]},
                  "cover": {"url_list": ["https://p3.douyinpic.com/cover.jpg"]}}}]}}}}
    calls = []

    def fake_get(url, **kw):
        calls.append(url)
        if "v.douyin.com" in url:
            return _Resp(200, text="", url="https://www.iesdouyin.com/share/video/7412345678901234567/?region=CN")
        return _Resp(200, text=f"<script>window._ROUTER_DATA = {json.dumps(router)}</script>")
    resolver._http_get = fake_get
    resolver._try_ytdlp = lambda u: (resolver._note("yt-dlp 失败：mock"), None)[1]
    r = resolver.resolve_url("7.94 复制打开抖音 https://v.douyin.com/iABCdEF/ 看看")
    assert r["resolver"] == "douyin-share" and "/play/" in r["media_url"] and "playwm" not in r["media_url"], r
    assert r["cover_url"].endswith("cover.jpg") and r["author"] == "鲜果老王"
    resolver._http_get = lambda url, **kw: _Resp(200, text="<html>验证码</html>", url="https://www.iesdouyin.com/share/video/7412345678901234567/")
    bad = resolver.resolve_url("https://v.douyin.com/zzz/")
    tr = "；".join(bad["resolver_trace"])
    assert bad["resolver"] == "direct" and "_ROUTER_DATA" in tr and "TikHub 未配置" in tr and "yt-dlp" in tr, tr
    print("3. 抖音内置免密钥解析（无水印地址/封面/作者）+ 失败原因逐步记录 通过")

    # ---------- 4. 文本向量服务（模拟 OECT bge 512 维）+ 切段 ----------
    from app.settings import save_settings
    save_settings({"vector": {"text_url": "http://oect:18767/v1/embeddings", "text_model": "bge-small-zh-v1.5",
                              "clip_url": "http://oect:18768", "timeout": 5}})
    seen_inputs = []

    def color_vec(rgb):
        v = [float(x) for x in rgb] + [0.0] * 509
        return vector_memory._norm(v)

    def fake_post(url, timeout, **kw):
        body = kw.get("json") or {}
        if url.endswith("/v1/embeddings"):
            seen_inputs.append(body["input"])
            assert body["model"] == "bge-small-zh-v1.5"
            return _Resp(200, {"data": [{"embedding": vector_memory._local_embed(body["input"])}], "model": body["model"]})
        if url.endswith("/embed/text"):
            texts = body.get("texts") or [body.get("text")]
            def tv(t):
                if "绿" in t:
                    return color_vec((0, 255, 0))
                if "橙" in t or "黄" in t:
                    return color_vec((255, 160, 0))
                return color_vec((80, 80, 80))
            vs = [tv(t) for t in texts]
            return _Resp(200, {"embedding": vs[0]} if body.get("text") else {"embeddings": vs})
        if url.endswith("/embed/image"):
            import base64
            import io
            im = Image.open(io.BytesIO(base64.b64decode(body["image_base64"]))).convert("RGB").resize((1, 1))
            return _Resp(200, {"embedding": color_vec(im.getpixel((0, 0)))})
        return _Resp(404, {})
    vector_memory._post = fake_post
    vector_memory._get = lambda url, timeout: _Resp(200, {"status": "ok"})
    assert vector_memory.active_text_backend() == "svc:bge-small-zh-v1.5:512"
    long_text = "水果店砂糖橘快剪。" * 120
    vec, backend = vector_memory.embed(long_text)
    assert backend.startswith("svc:") and len(vec) == 512 and len(seen_inputs) >= 3 and all(len(x) <= 400 for x in seen_inputs[-3:])
    print("4. 文本向量服务（OpenAI 兼容 512 维）+ 长文本切段 通过")

    # ---------- 5. 图文向量：以文搜图 / 以图搜图 / 相似画面 ----------
    green = tmp / "green.png"
    Image.new("RGB", (300, 300), (20, 220, 40)).save(green)
    g = ingest.ingest_file(green, filename="green.png", meta={"cn_prompt_template": "绿色极简 {{核心主体}}", "title": "绿色海报"})
    orange = tmp / "orange.png"
    Image.new("RGB", (300, 300), (250, 150, 10)).save(orange)
    o = ingest.ingest_file(orange, filename="orange.png", meta={"cn_prompt_template": "橙色热卖 {{核心主体}}", "title": "橙色海报"})
    for x in (g, o):
        vector_memory.index_item_images(x["id"])
    assert vector_memory.search_images_by_text("绿色清新的海报", 3)[0]["item_id"] == g["id"]
    import io
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (255, 140, 0)).save(buf, "PNG")
    hits = vector_memory.search_images_by_image(buf.getvalue(), 3)
    assert hits[0]["item_id"] == o["id"], hits
    sim = vector_memory.similar_items(o["id"], 3)
    assert sim and sim[0]["item_id"] != o["id"]
    c = _make_client(app)
    # 开通一位测试客户的以图搜图权限以验证客户脱敏（v3.8.7 起未审核访客默认 403）
    c_app = c.post("/api/client/apply", json={"wechat_id": "wx_img_search"}, headers={"X-View-Mode": "client"}).json()
    c_list = c.get("/api/clients").json()["clients"]
    c_cid = next(x["id"] for x in c_list if x["wechat_id"] == "wx_img_search")
    c.post(f"/api/clients/{c_cid}/review", json={"status": "approved", "perms": {"allow_image_search": True}})
    r = c.post("/api/image-search", files={"file": ("q.png", buf.getvalue(), "image/png")},
               headers={"X-View-Mode": "client", "X-Client-Token": c_app["token"]})
    assert r.status_code == 200 and r.json()["recommendations"][0]["id"] == o["id"], r.text
    assert "prompt" not in r.json()["recommendations"][0] and "original_prompt" not in r.json()["recommendations"][0]
    assert c.get(f"/api/items/{o['id']}/similar").json()["available"] is True
    st = c.get("/api/vector-config").json()
    assert st["image_vectors"] >= 2 and st["active_backend"].startswith("svc:"), st
    t = c.post("/api/vector-config/test", json={}).json()
    assert t["ok"] and t["text"]["dim"] == 512 and t["clip"]["dim"] == 512, t
    mres = _mcp(c, "search_similar_images", {"text": "绿色"})
    assert mres["ok"] and mres["items"][0]["id"] == g["id"]
    print("5. 图文向量 以文搜图 / 以图搜图 / 相似画面 + 客户脱敏 + MCP 工具 通过")

    # ---------- 6. 多平台 MCP 配置 + 专用密钥 + 协议兼容 ----------
    os.environ["LINGGAN_MCP_REQUIRE_AUTH"] = "1"
    info = c.get("/api/mcp-clients").json()
    ids = [p["id"] for p in info["platforms"]]
    for need in ("cursor", "claude_desktop_remote", "vscode", "cherry", "codex", "gemini_cli"):
        assert need in ids, ids
    tok = c.post("/api/mcp-clients/token", json={"name": "Cursor"}).json()
    assert tok["ok"] and tok["token"].startswith("lg_mcp_")
    cfg = c.post("/api/mcp-clients/config", json={"platform": "cursor", "address": "local", "token_name": "Cursor"}).json()
    j = json.loads(cfg["config"])
    assert j["mcpServers"]["linggan-shengtan"]["url"].endswith("/mcp") and tok["token"] in j["mcpServers"]["linggan-shengtan"]["headers"]["Authorization"]
    vs = json.loads(c.post("/api/mcp-clients/config", json={"platform": "vscode", "address": "local"}).json()["config"])
    assert vs["servers"]["linggan-shengtan"]["type"] == "http"
    cx = c.post("/api/mcp-clients/config", json={"platform": "codex", "address": "local"}).json()["config"]
    assert cx.startswith("[mcp_servers.linggan-shengtan]") and 'url = "http' in cx and "mcp-remote" not in cx, cx
    ch = json.loads(c.post("/api/mcp-clients/config", json={"platform": "cherry", "address": "local"}).json()["config"])
    che = ch["mcpServers"]["linggan-shengtan"]
    assert che["type"] == "streamableHttp" and che["url"] == che["baseUrl"] and che["url"].endswith("/mcp"), che
    h = {"Authorization": f"Bearer {tok['token']}"}
    init = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "cursor", "version": "1"}}}, headers=h).json()
    assert init["result"]["protocolVersion"] == "2025-03-26"
    old = c.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}}, headers=h).json()
    assert old["result"]["protocolVersion"] == "2025-06-18"
    nt = c.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=h)
    assert nt.status_code == 202, nt.status_code
    assert c.get("/mcp", headers={**h, "Accept": "text/event-stream"}).status_code == 405
    assert c.post("/mcp", json={"jsonrpc": "2.0", "id": 3, "method": "ping"}, headers={"Authorization": "Bearer wrong"}).status_code == 401
    c.post("/mcp", json={"jsonrpc": "2.0", "id": 4, "method": "tools/list"}, headers=h)
    c.delete("/api/mcp-clients/token/Cursor")
    assert c.post("/mcp", json={"jsonrpc": "2.0", "id": 5, "method": "ping"}, headers=h).status_code == 401, "吊销后应无法连接"
    os.environ["LINGGAN_MCP_REQUIRE_AUTH"] = "0"
    print("6. 多平台 MCP 配置（Cursor/VS Code/Codex…）+ 平台专用密钥/吊销 + 协议版本协商/202/405 通过")

    # ---------- 7. MCP 日志分页 / 筛选（弹窗浏览用） ----------
    for i in range(130):
        c.post("/mcp", json={"jsonrpc": "2.0", "id": 100 + i, "method": "ping"})
    p1 = c.get("/api/mcp-status?limit=100&offset=0").json()
    assert len(p1["recent_logs"]) == 100 and p1["has_more"] is True
    p2 = c.get("/api/mcp-status?limit=100&offset=100").json()
    assert p2["recent_logs"] and p2["offset"] == 100
    ua = c.get("/api/mcp-status?status=unauthorized").json()
    assert ua["recent_logs"] and all(x["status"] == "unauthorized" for x in ua["recent_logs"])
    assert any(a["agent"].startswith("Cursor") for a in p1["agents"]), [a["agent"] for a in p1["agents"]]
    print("7. MCP 日志分页 + 状态筛选 + 平台名记录 通过")
    print("全部通过")


def test_main():
    """pytest 能收集到的入口：直接复用上面现成的 main()，原有的所有断言和覆盖面一字不改，
    只是加这层薄壳，让 pytest tests/ 能发现它（见 P0-P3 强化方案第 6 项的约定）。"""
    main()


if __name__ == "__main__":
    main()
