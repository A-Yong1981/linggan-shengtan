"""v3.8.5 回归测试：微信客户分级权限端到端（真实 app.main）+ clients.json 存放位置 + 路由顺序 + 网页不缓存。
用法（不需要网络、ffmpeg）：
  python tests/test_client_perms.py
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

EXTERNAL = {"X-Forwarded-For": "8.8.8.8"}   # 模拟外网访客（非本机 → 不是创作者）


def main():
    tmp = Path(tempfile.mkdtemp(prefix="linggan-clients-"))
    if os.environ.get("LINGGAN_KEEP_TEST_DATA") != "1":
        atexit.register(shutil.rmtree, str(tmp), True)
    os.environ["LINGGAN_DATA_DIR"] = str(tmp / "data")
    os.environ["LINGGAN_CONFIG_FILE"] = str(tmp / "linggan.config.json")
    os.environ["LINGGAN_AUTH_MODE"] = "none"
    os.environ["LINGGAN_MCP_REQUIRE_AUTH"] = "0"
    os.environ["LINGGAN_CREATOR_PASSWORD"] = ""
    os.environ["LINGGAN_ASR_PROVIDER"] = "none"
    os.environ["LINGGAN_RELAY_AUTO_TUNNEL"] = "0"
    os.environ.pop("DATA_DIR", None)

    from fastapi.testclient import TestClient
    from PIL import Image

    from app import clients, ingest
    from app.config import get_data_dir
    from app.main import app

    img = tmp / "shop.png"
    Image.new("RGB", (300, 400), (240, 160, 30)).save(img)
    it = ingest.ingest_file(img, filename="shop.png", meta={
        "source_kind": "real_shot", "title": "推门进店试吃", "l2": "餐饮美食", "prompt": "推门进店 {{核心主体}}",
        "recreate_prompts": {"kling": "可灵：推门进店特写"}, "edit_workflows": {"jianying": "剪映：内部工作流"},
        "user_note": "内部备注",
        "analysis_slots": {"content_type": "staged", "shooting": {"shot_list": [{"t": "00:00", "shot": "推门进店"}]},
                           "hook_formula": "{{城市}}爆火的{{核心主体}}", "cn_prompt_template": "中文模板",
                           "post_production": {"captions": "内部"}, "agent_prompt": "草稿"}}, keep_temp_video=False)
    assert it["analysis_status"] == "done", it["analysis_status"]
    iid = it["id"]

    # 1. 路由顺序：/api/client/* 不会被静态网页挂载截走
    guest = TestClient(app)
    r = guest.post("/api/client/apply", json={"wechat_id": "wang_fruit", "nickname": "王总-水果店"}, headers=EXTERNAL)
    assert r.status_code == 200 and r.json()["status"] == "pending", (r.status_code, r.text[:200])
    tok = r.json()["token"]
    assert tok.startswith("lgc_")
    assert guest.get("/api/client/me", headers={**EXTERNAL, "X-Client-Token": tok}).json()["status"] == "pending"
    print("1. /api/client/* 可访问（路由注册在静态挂载之前）+ 申请即发令牌、显示审核中 通过")

    # 2. 客户名单只有创作者能看 / 审核
    assert TestClient(app).get("/api/clients", headers=EXTERNAL).status_code == 401
    assert TestClient(app).post(f"/api/clients/x/review", json={"status": "approved"}, headers=EXTERNAL).status_code == 401
    creator = TestClient(app)   # 本机直连、未设创作者密码 = 创作者
    rows = creator.get("/api/clients").json()["clients"]
    cid = next(c["id"] for c in rows if c["wechat_id"] == "wang_fruit")
    print("2. /api/clients 外网访客 401、创作者可用 通过")

    H = {**EXTERNAL, "X-View-Mode": "client", "X-Client-Token": tok}

    def fetch(headers):
        c = TestClient(app)
        lst = c.get("/api/items", headers=headers).json()
        one = c.get(f"/api/items/{iid}", headers=headers).json()
        x = next(i for i in lst["items"] if i["id"] == iid)
        return lst, x, one

    # 3. 待审核 = 访客最小权限
    lst, x, one = fetch(H)
    assert lst["_client_perms"]["allow_shooting"] is False and one["_client_perms"]["allow_shooting"] is False
    assert "analysis_slots" not in x and x["recreate_prompts"] == {} and "edit_workflows" not in x and "edit_workflows" not in one
    assert "prompt" not in x and "user_note" not in x
    print("3. 待审核客户：只有公开字段 通过")

    # 4. 通过 + 开放实拍
    assert creator.post(f"/api/clients/{cid}/review", json={"status": "approved",
                        "perms": {"allow_shooting": True, "allow_ai_prompts": False}}).json()["ok"]
    lst, x, one = fetch(H)
    for d in (x, one):
        sl = d.get("analysis_slots") or {}
        assert sl.get("shooting") and sl.get("hook_formula"), d
        assert "edit_workflows" not in d and d["recreate_prompts"] == {} and "cn_prompt_template" not in sl and "prompt" not in d
        assert not any(k in sl for k in ("post_production", "agent_prompt", "keyframes", "transcript"))
        assert not any(k in d for k in ("abs_path", "original_path", "rel_path", "user_note"))
    assert one["_client_perms"] == {
        "allow_ai_prompts": False,
        "allow_shooting": True,
        "allow_ai_search": False,
        "allow_image_search": False,
        "allow_edit_workflows": False,
    }
    print("4. 通过 + 实拍：有 analysis_slots.shooting，recreate_prompts 为空，edit_workflows 不存在 通过")

    # 5. 再开放 AI 提示词
    assert creator.post(f"/api/clients/{cid}/review", json={"perms": {"allow_ai_prompts": True}}).json()["ok"]
    lst, x, one = fetch(H)
    for d in (x, one):
        assert d["recreate_prompts"].get("kling"), d
        assert d["analysis_slots"].get("shooting") and d["analysis_slots"].get("cn_prompt_template")
        assert "edit_workflows" not in d
    print("5. 再开 AI：有 recreate_prompts，edit_workflows 仍不存在 通过")

    # 6. 没令牌 / 伪造令牌 / 冒用别人的微信号 都拿不到
    _, x, _ = fetch({**EXTERNAL, "X-View-Mode": "client"})
    assert "analysis_slots" not in x and x["recreate_prompts"] == {}
    _, x, _ = fetch({**EXTERNAL, "X-View-Mode": "client", "X-Client-Token": "lgc_fake"})
    assert "analysis_slots" not in x
    r = TestClient(app).post("/api/client/apply", json={"wechat_id": "wang_fruit", "nickname": "冒充者"}, headers=EXTERNAL).json()
    assert r["status"] == "exists" and not r.get("token")
    assert next(c for c in creator.get("/api/clients").json()["clients"] if c["id"] == cid)["nickname"] == "王总-水果店"
    print("6. 无令牌 / 伪造令牌 / 冒用微信号 均拿不到授权字段 通过")

    # 6b. 被强制完成的无画面旧素材不进客户展厅
    from app import db as _db
    ghost = dict(_db.get_item(iid)); ghost["id"] = "ghost-no-media"
    for k in ("frame_start", "frame_middle", "frame_end", "preview_path", "original_path"):
        ghost[k] = ""
    ingest.save_item(ghost)
    assert all(i["id"] != "ghost-no-media" for i in TestClient(app).get("/api/items", headers=H).json()["items"])
    print("6b. 无画面素材不进客户展厅 通过")

    # 6c. AI 搜索 / 以图搜图：客户需开通权限（未开通 403，不调用大模型 / 向量服务）
    import io as _io
    from app import vector_memory as vm
    buf = _io.BytesIO(); Image.new("RGB", (64, 64), (240, 160, 30)).save(buf, "PNG"); png = buf.getvalue()
    def ai(headers): return TestClient(app).post("/api/ai-search", json={"query": "推门进店", "stage": "fast"}, headers=headers)
    def img(headers, data=png): return TestClient(app).post("/api/image-search", files={"file": ("q.png", data, "image/png")}, headers=headers)
    G = {**EXTERNAL, "X-View-Mode": "client"}
    for hd in (G, H):   # 访客、已审核但未开通
        r1, r2 = ai(hd), img(hd)
        assert r1.status_code == 403 and r1.json()["perm_required"] == "allow_ai_search", r1.text
        assert r2.status_code == 403 and r2.json()["perm_required"] == "allow_image_search", r2.text
    assert creator.post("/api/ai-search", json={"query": "推门进店", "stage": "fast"}).status_code == 200
    assert creator.post(f"/api/clients/{cid}/review", json={"perms": {"allow_ai_search": True, "allow_image_search": True}}).json()["ok"]
    me = TestClient(app).get("/api/client/me", headers=H).json()["perms"]
    assert me["allow_ai_search"] and me["allow_image_search"], me
    r1 = ai(H)
    assert r1.status_code == 200 and all("edit_workflows" not in x for x in r1.json()["recommendations"]), r1.text
    assert img(H).status_code == 503   # 已开通，但本测试没配图文向量服务
    # 模拟图文向量服务，校验以图搜图链路
    orig = (vm.clip_available, vm.image_index_count, vm.search_images_by_image)
    vm.clip_available = lambda: True
    vm.image_index_count = lambda: 0
    r = img(H); assert r.status_code == 200 and r.json()["recommendations"] == [] and r.json()["hint"], r.text
    vm.image_index_count = lambda: 1
    vm.search_images_by_image = lambda data, k=12, exclude_item="": [{"item_id": iid, "frame": "image", "similarity": 0.91}]
    r = img(H).json()
    assert r["ok"] and r["recommendations"][0]["id"] == iid and "edit_workflows" not in r["recommendations"][0], r
    assert img(H, b"not-an-image").status_code == 400
    vm.clip_available, vm.image_index_count, vm.search_images_by_image = orig
    # 关掉“入库时生成图片向量”也不影响以图搜图的查询图
    from app.settings import save_settings
    save_settings({"vector": {"clip_url": "http://clip.test", "image_enabled": False}})
    class _R:
        status_code = 200
        def json(self): return {"embedding": [1.0] + [0.0] * 511}
    _post0 = vm._post; vm._post = lambda url, timeout, **kw: _R()
    assert vm.clip_embed_image(png) is None and vm.clip_embed_image(png, for_query=True), "查询图不应受 image_enabled 影响"
    vm._post = _post0
    save_settings({"vector": {"clip_url": "", "image_enabled": True}})
    print("6c. AI 搜索 / 以图搜图 未开通 403、开通后可用 + 以图搜图链路（空索引提示 / 结果脱敏 / 坏图 400 / 开关不挡查询） 通过")

    # 7. 创作者视图不受影响
    full = creator.get(f"/api/items/{iid}").json()
    assert full.get("edit_workflows") and full.get("user_note") and "_client_perms" not in full
    print("7. 创作者看到完整字段 通过")

    # 8. clients.json 在 get_data_dir() 下，UTF-8
    p = Path(get_data_dir()) / "clients.json"
    assert clients._data_path() == p and p.is_file() and "王总-水果店" in p.read_text(encoding="utf-8")
    print(f"8. clients.json 位于数据目录（{p.parent.name}）且为 UTF-8 通过")

    # 9. 网页文件不缓存
    c = TestClient(app)
    for path in ("/", "/index.html", "/app.js?v=x", "/style.css", "/mobile_client.js", "/mobile_client.css"):
        resp = c.get(path)
        assert resp.status_code == 200 and "no-cache" in resp.headers.get("cache-control", ""), (path, resp.status_code, resp.headers.get("cache-control"))
    print("9. / 与 html / js / css 均为 Cache-Control: no-cache, must-revalidate 通过")
    print("全部 9 组通过")


def test_main():
    """pytest 收集入口：复用上面的 main()，保留原有断言与覆盖面，不改变测试逻辑。"""
    main()


if __name__ == "__main__":
    main()
