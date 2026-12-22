"""v3 回归测试：丢个灵感队列 → MCP 智能体领取（完整视频 / 3 帧）→ 回写；客户隔离；意向单；模型提示词库；向量记忆。
用法（不依赖 pytest）：
  python tests/test_v3_pipeline.py
没装 ffmpeg 时自动用 Pillow 模拟抽帧，其余逻辑照常测试。
"""
import atexit
import json
import shutil
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _mcp(client, name, args, headers=None):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": name, "arguments": args}}, headers=headers or {})
    assert r.status_code == 200, r.text
    return json.loads(r.json()["result"]["content"][0]["text"])


def _make_client(app):
    """优先用 FastAPI TestClient；环境里没有时退回 httpx ASGI 传输（同样是本机 127.0.0.1 直连）。"""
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


def main():
    tmp = Path(tempfile.mkdtemp(prefix="linggan-v3-"))
    if os.environ.get("LINGGAN_KEEP_TEST_DATA") != "1":
        atexit.register(shutil.rmtree, str(tmp), True)   # 测试素材用完即删
    os.environ["LINGGAN_DATA_DIR"] = str(tmp / "data")
    os.environ["LINGGAN_CONFIG_FILE"] = str(tmp / "linggan.config.json")
    os.environ["LINGGAN_AUTH_MODE"] = "none"
    os.environ["LINGGAN_MCP_REQUIRE_AUTH"] = "0"
    os.environ["LINGGAN_CREATOR_PASSWORD"] = ""
    os.environ["LINGGAN_RELAY_CACHE_TTL"] = "0"
    os.environ["LINGGAN_RELAY_AUTO_TUNNEL"] = "0"
    os.environ["LINGGAN_ASR_PROVIDER"] = "none"
    os.environ["LINGGAN_RELAY_CONFIG_PATHS"] = ""
    os.environ["LINGGAN_DDNS_CONFIG_PATH"] = str(tmp / "no_ddns.yaml")
    os.environ["LINGGAN_PUBLIC_URL"] = ""
    for k in ("GEMINI_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "OLLAMA_URL", "MODELSCOPE_API_KEY"):
        os.environ[k] = ""

    from PIL import Image

    from app import db, ingest, library, resolver
    from app.frames import ffmpeg_available
    from app.main import app

    simulated = False
    if not ffmpeg_available():
        simulated = True

        def fake_frames(video_path, out_dir):
            out_dir.mkdir(parents=True, exist_ok=True)
            res = {"duration": 12.0}
            for i, k in enumerate(("start", "middle", "end")):
                p = out_dir / f"{k}.jpg"
                Image.new("RGB", (405, 720), (40 * i, 120, 200)).save(p, "JPEG")
                res[f"frame_{k}"] = str(p)
            return res
        ingest.extract_frames = fake_frames

    # ---------- 1. 分享口令清洗 ----------
    cases = {
        "7.94 复制打开抖音，看看【水果店老板的作品】香蕉为什么会发黑 https://v.douyin.com/iABCdEF/ Cuf:/ 04/12": "https://v.douyin.com/iABCdEF/",
        "【好吃的砂糖橘】 😆 3hT9 😆 http://xhslink.com/a/AbCd1234，复制本条信息，打开【小红书】App": "http://xhslink.com/a/AbCd1234",
        "https://b23.tv/AbC123。快来看": "https://b23.tv/AbC123",
        "【标题】https://www.bilibili.com/video/BV1xx411c7mD?share_source=copy_web！": "https://www.bilibili.com/video/BV1xx411c7mD?share_source=copy_web",
        "https://x.com/user/status/1234567890）": "https://x.com/user/status/1234567890",
        "https://v.douyin.com/iABCdEF/【水果】": "https://v.douyin.com/iABCdEF/",
    }
    for raw, want in cases.items():
        got = resolver.extract_clean_url(raw)
        assert got == want, (raw, got)
    print("1. 抖音/小红书/B站/X 分享口令清洗通过")

    c = _make_client(app)   # 本机直连，未设创作者密码 → 视为创作者

    # ---------- 2. 丢个灵感：链接入队（不下载）+ 原链存清洗后的地址 ----------
    r = c.post("/api/items", data={"url": "7.94 复制打开抖音 https://v.douyin.com/iABCdEF/ 看看", "note": "想给水果店拍这种感觉"})
    assert r.status_code == 200 and r.json()["ok"], r.text
    queued = r.json()
    assert queued["analysis_status"] == "queued" and queued["source_url"] == "https://v.douyin.com/iABCdEF/", queued
    assert "把我丢个灵感的任务完成" in queued["hint"]
    print("2. 丢个灵感链接入队 + 原链清洗通过")

    # ---------- 3. 上传视频 → 抽 3 帧，视频暂存等智能体；MCP 用 file_path 不删本机文件 ----------
    user_video = tmp / "my_local_video.mp4"
    if simulated:
        user_video.write_bytes(b"\x00\x00\x00\x18ftypmp42fake-video-bytes" * 100)
    else:
        import subprocess
        from app.frames import _find_bin
        subprocess.run([
            _find_bin("ffmpeg"), "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=15:duration=3",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(user_video),
        ], capture_output=True, check=True)
    with open(user_video, "rb") as f:
        r = c.post("/api/items", files={"file": ("shot.mp4", f, "video/mp4")}, data={"note": "门店实拍"})
    up = r.json()
    assert up["ok"] and up["analysis_status"] == "ready" and up["frame_start"] and up["frame_end"], up
    assert ingest._pending_video(up["id"]) is not None, "上传视频应暂存等待智能体"

    one = _mcp(c, "ingest_inspiration", {"file_path": str(user_video), "keep_temp_video": True})
    assert one["ok"] and one["analysis_mode"] == "agent_full_video" and one["temp_video_token"], one
    assert user_video.exists(), "MCP file_path 入库不能删除用户本机原视频"
    assert c.get(f"/api/temp-video/{one['temp_video_token']}").status_code == 200
    done = _mcp(c, "complete_inspiration", {"id": one["id"], "temp_video_token": one["temp_video_token"],
                                            "source_kind": "real_shot", "title": "门店一镜到底", "theme": "老板带逛店介绍当季水果",
                                            "prompt": "水果店老板手持镜头一镜到底逛店", "l1": "实拍剪辑", "l2": "水果店", "l3": "烟火气探店",
                                            "accept_incomplete": True})   # 拆解完整性规则单独在 test_video_breakdown.py 里测
    assert done["ok"] and done["item"]["analysis_status"] == "done"
    assert c.get(f"/api/temp-video/{one['temp_video_token']}").status_code == 404, "回写后临时视频应立即删除"
    print("3. 上传视频抽 3 帧 + 本机文件不删 + 完整视频临时直链用完即删通过")

    # ---------- 4. 队列：list → claim(images 立即删临时视频) → complete ----------
    pend = _mcp(c, "list_pending_inspirations", {})
    ids = [x["id"] for x in pend["items"]]
    assert up["id"] in ids and queued["id"] in ids, ids
    assert "把我丢个灵感的任务完成" in pend["workflow"]
    cl = _mcp(c, "claim_inspiration", {"id": up["id"], "analysis_capability": "images"})
    assert cl["ok"] and cl["analysis_mode"] == "three_frames" and not cl["temp_video_token"], cl
    assert ingest._pending_video(up["id"]) is None, "只能看图的智能体领取后应立即删除临时视频"
    assert cl["item"]["frame_start_abs"] and Path(cl["item"]["frame_start_abs"]).exists()
    req = cl["instructions"]["required_outputs"]
    assert "kling" in req["recreate_prompts"]["targets"] and "jianying" in req["edit_workflows"]["targets"]
    fin = _mcp(c, "complete_inspiration", {
        "id": up["id"], "source_kind": "实拍", "title": "砂糖橘快剪", "theme": "现摘砂糖橘快剪卡点，突出新鲜多汁",
        "prompt": "砂糖橘剥开特写，汁水飞溅", "l1": "实拍剪辑", "l2": "水果店", "l3": "写实",
        "keywords": "砂糖橘,现摘,水果店老板", "editing_technique": "快剪卡点", "voice_tone": "热情老板原声",
        "subtitle_style": "大字字幕", "sticker_style": "促销角标",
        "analysis_slots": {"subject": "剥开的砂糖橘", "action": "手指掰开果肉", "scene": "水果店木质台面",
                           "camera": "微距特写缓慢推进", "lighting": "暖色自然光", "style": "写实商业", "mood": "新鲜诱人",
                           "frames": {"start": "整箱砂糖橘俯拍", "middle": "剥开特写", "end": "老板举牌报价"},
                           "en": {"subject": "a peeled mandarin orange", "action": "fingers pulling the segments apart",
                                  "scene": "on a wooden fruit-shop counter", "camera": "Macro slow push-in",
                                  "lighting": "Warm natural light", "style": "photorealistic commercial", "mood": "fresh and juicy"}},
        "recreate_prompts": {"kling": "剥开的砂糖橘在木质台面上，手指缓慢掰开果肉，微距特写缓慢推进，暖色自然光，写实商业风"},
        "edit_workflows": {"jianying": "1. 新建 9:16 项目 2. 导入 3 段素材 ..."},
        "accept_incomplete": True,
    })
    assert fin["ok"] and fin["item"]["source_kind"] == "real_shot" and fin["item"]["analysis_mode"] == "three_frames", fin
    print("4. 丢个灵感队列 领取→3帧→回写闭环 + 实拍/AI 来源归一化通过")

    # ---------- 5. 模型提示词库 / 剪辑软件工作流 / 打分 + 向量记忆 ----------
    item = db.get_item(up["id"])
    p_kling = library.render_recreate_prompt(item, "kling")
    assert p_kling["source"] == "agent" and "砂糖橘" in p_kling["text"]
    p_mj = library.render_recreate_prompt(item, "midjourney", files=["001.jpg"])
    assert p_mj["source"] == "template" and "--ar" in p_mj["text"] and "001.jpg" in p_mj["text"] and "mandarin" in p_mj["text"], p_mj
    p_sd = library.render_recreate_prompt(item, "sd_comfyui")
    assert p_sd["negative"], p_sd
    w_pr = library.render_edit_workflow(item, "premiere", requirement="换成我们店的橙子", files=["001.mp4"])
    assert "Premiere" in w_pr["text"] and "001.mp4" in w_pr["text"] and "00:00" in w_pr["text"] and "Lumetri" in w_pr["text"], w_pr
    pack = library.build_pack(item, model="wan22", tool="hypit")
    assert pack["recreate"]["model"] == "wan22" and pack["edit_workflow"]["tool"] == "hypit"
    r = c.post(f"/api/items/{up['id']}/rate", json={"key": "recreate:kling", "rating": 1})
    assert r.json()["prompt_ratings"]["recreate:kling"] == 1
    guide = _mcp(c, "get_prompt_guide", {"model": "kling", "query": "砂糖橘 剥开 特写"})
    assert guide["ok"] and guide["guide"]["id"] == "kling" and guide["good_examples"], guide
    assert guide["good_examples"][0]["rating"] == 1
    tg = _mcp(c, "get_edit_tool_guide", {"tool": "剪映"})
    assert tg["ok"] and tg["guide"]["id"] == "jianying"
    print("5. 模型提示词库 + AI 操控剪辑工作流 + 好用打分 + 向量记忆检索通过")

    # ---------- 6. 客户展厅隔离 ----------
    client_h = {"X-View-Mode": "client"}
    lst = c.get("/api/items", headers=client_h).json()["items"]
    assert all(x["id"] != queued["id"] for x in lst), "未拆解的任务不能出现在客户展厅"
    got = next(x for x in lst if x["id"] == up["id"])
    for k in ("prompt", "edit_workflows", "rel_path", "original_path", "user_note", "editing_technique"):
        assert k not in got, k
    assert not got.get("recreate_prompts"), got.get("recreate_prompts")
    assert c.get(f"/api/items/{queued['id']}", headers=client_h).status_code == 404
    rel = item["rel_path"]
    lib_rel = rel.split("library/", 1)[1]
    assert c.get(f"/files/{lib_rel}/meta.json").status_code == 403, "meta.json 不能对外"
    assert c.get(f"/files/{lib_rel}/middle.jpg").status_code == 200
    # 远程访问（经隧道转发）且未设密码 → 按客户处理
    remote = {"X-Forwarded-For": "8.8.8.8"}
    assert c.get("/api/ai-config", headers=remote).status_code == 401
    assert c.post("/api/creator/setup", json={"password": "abcd1234"}, headers=remote).status_code in (401, 403)
    rlist = c.get("/api/items", headers=remote).json()["items"]
    assert rlist and "prompt" not in rlist[0]
    print("6. 客户展厅隔离（待处理隐藏、字段脱敏、meta.json 禁止、远程不能抢设密码）通过")

    # ---------- 7. 推广意向单：逐条需求 + 客户素材文件名 ----------
    img = tmp / "cartoon.png"
    Image.new("RGB", (600, 600), (250, 200, 30)).save(img)
    ai_img = ingest.ingest_file(img, filename="cartoon.png", meta={
        "title": "卡通水果海报", "prompt": "Q版卡通橙子角色海报", "l2": "水果店", "l3": "动漫", "source_kind": "ai_generated"})
    assert ai_img["analysis_status"] == "done" and img.exists()
    body = {"shop_name": "鲜果园", "industry": "水果店", "platform": "小红书爆款图文 (3:4)", "selling_points": "现摘现发",
            "items": [{"item_id": ai_img["id"], "requirement": "这个卡通图配001.jpg按我们店的橙子来复刻，加上“鲜果园”店名"},
                      {"item_id": up["id"], "requirement": "用我们门店视频 002.mp4 按这个节奏剪", "files": "002.mp4"}]}
    r = c.post("/api/proposals", json=body, headers=remote)
    assert r.status_code == 200, r.text
    cv = r.json()["proposal"]
    assert "cn_prompt" not in json.dumps(cv, ensure_ascii=False) and "internal_pack" not in cv["result"]
    brief = cv["result"]["client_brief"]
    assert "001.jpg" in brief and "002.mp4" in brief and "鲜果园" in brief, brief
    full = c.get(f"/api/proposals/{cv['id']}").json()["proposal"]
    rows = full["result"]["items"]
    assert rows[0]["files"] == ["001.jpg"] and "edit_workflow" not in rows[0]["pack"], rows[0]   # AI 生成图：只给复刻提示词
    assert "001.jpg" in rows[0]["pack"]["recreate"]["text"]
    assert rows[1]["pack"]["edit_workflow"]["tool"] == "jianying" and "002.mp4" in rows[1]["pack"]["edit_workflow"]["text"]
    regen = c.post(f"/api/proposals/{cv['id']}/regenerate", json={"model": "", "tool": "premiere"}).json()["proposal"]
    assert regen["result"]["items"][1]["pack"]["edit_workflow"]["tool"] == "premiere"
    assert c.get("/api/proposals", headers=remote).status_code == 401, "客户不能看意向单列表"
    pr = _mcp(c, "get_proposal", {"id": cv["id"]})
    assert pr["ok"] and pr["proposal"]["result"]["items"][0]["requirement"].startswith("这个卡通图")
    print("7. 推广意向单 逐条需求+素材文件名 → 对客确认单/对内执行包（按来源区分）通过")

    # ---------- 8. 大白话检索（无 AI 也能用，客户脱敏） ----------
    # v3.8.7 起客户端 AI 搜索默认需审核开通 allow_ai_search
    c_app = c.post("/api/client/apply", json={"wechat_id": "wx_ai_search"}, headers=client_h).json()
    c_cid = next(x["id"] for x in c.get("/api/clients").json()["clients"] if x["wechat_id"] == "wx_ai_search")
    c.post(f"/api/clients/{c_cid}/review", json={"status": "approved", "perms": {"allow_ai_search": True}})
    r = c.post("/api/ai-search", json={"query": "水果店砂糖橘快剪视频怎么拍"},
               headers={**client_h, "X-Client-Token": c_app["token"]}).json()
    assert r["ok"] and r["recommendations"] and "prompt" not in r["recommendations"][0] and "suggestion" not in r
    r2 = c.post("/api/ai-search", json={"query": "砂糖橘"}).json()
    assert r2["suggestion"] and any(x["id"] == up["id"] for x in r2["recommendations"])
    hits = db.list_items({"q": "现摘砂糖橘"})
    assert any(h["id"] == up["id"] for h in hits), "中文短语检索应命中"
    print("8. 大白话检索（客户脱敏）+ 中文短语检索通过")

    # ---------- 9. 删库重建 ----------
    conn = db.connect()
    conn.execute("DELETE FROM items")
    conn.commit()
    conn.close()
    assert db.rebuild_index()["rebuilt"] >= 4
    again = db.get_item(up["id"])
    assert again["recreate_prompts"]["kling"]["text"] and again["prompt_ratings"]["recreate:kling"] == 1
    print("9. meta.json 重建（含复刻提示词、打分）通过")
    # ---------- 10. 虚实合成 + 一层分类自动对齐 + 老“电商视觉”迁移 ----------
    from app.library import align_l1_kind, required_outputs
    assert align_l1_kind({"l1": "电商视觉"})["source_kind"] == "hybrid"
    assert align_l1_kind({"source_kind": "实拍+AI", "l1": "AI创作"})["l1"] == "虚实合成"
    assert align_l1_kind({"l1": "视频剪辑"}) == {"l1": "实拍剪辑", "source_kind": "real_shot"}
    assert db.get_item(up["id"])["l1"] == "实拍剪辑"
    assert any(x["id"] == up["id"] for x in db.list_items({"l1": "视频剪辑"})), "旧一层名筛选应自动映射"
    ro = required_outputs("video", "hybrid")
    assert ro["edit_workflows"]["required"] and ro["l1"] == "虚实合成" and ro.get("segments_required")
    hy = _mcp(c, "lingganshengtan", {"file_path": str(user_video), "analysis_capability": "images"})
    assert hy["ok"] and hy["analysis_mode"] == "three_frames", hy
    assert "剥肉留骨，跨行业复刻" in (hy["instructions"].get("video_analysis_prompt") or "")
    assert "{{核心主体}}" in (hy["instructions"].get("video_analysis_prompt") or "")
    assert "剥离主体，提取可跨行业复刻的 AI 视觉引擎模板" in (hy["instructions"].get("ai_analysis_prompt") or "")
    assert "{{核心动态/状态}}" in (hy["instructions"].get("ai_analysis_prompt") or "")
    assert "{{SUBJECT}}" in (hy["instructions"].get("ai_analysis_prompt") or "")
    # 验证纯 AI 图片入库后给出 ai_analysis_prompt 及 cn/en/negative/ai_production_spec 落盘与复刻渲染
    from io import BytesIO as _BIO
    import base64 as _b64
    _ibuf = _BIO()
    Image.new("RGB", (240, 240), (220, 120, 30)).save(_ibuf, "PNG")
    ai_in = _mcp(c, "lingganshengtan", {"content_base64": _b64.b64encode(_ibuf.getvalue()).decode(), "filename": "ai_box.png"})
    assert ai_in["ok"] and "剥离主体" in (ai_in["instructions"].get("ai_analysis_prompt") or "")
    ai_done = _mcp(c, "complete_inspiration", {
        "id": ai_in["id"], "l2": "茶饮烘焙", "l3": "高质感商业风",
        "cn_prompt_template": "C4D微缩3D粘土风，{{核心主体}}放在{{环境场景}}，呈现{{核心动态/状态}}，主色调{{品牌色调}}",
        "en_prompt_template": "C4D miniature 3D clay style, {{SUBJECT}} in {{SCENE}}, {{ACTION}}, palette {{COLOR_PALETTE}} --ar 3:4",
        "negative_prompt": "塑料感皮肤, 畸形手指, 乱码文字, plastic skin, deformed hands",
        "ai_production_spec": {
            "art_medium": "C4D+OC微缩3D粘土风",
            "lighting_and_material": "顶侧柔光箱+柔和轮廓光",
            "composition_and_ratio": "俯视等距微缩-适合小红书3:4",
            "recommended_workflow": "文生图直出",
            "recommended_models": "即梦AI / Midjourney",
            "text_layout_tip": "顶部1/4留白放Logo与价格",
        },
    })
    assert ai_done["item"]["source_kind"] == "ai_generated" and ai_done["item"]["l1"] == "AI创作"
    assert "{{SUBJECT}}" in ai_done["item"]["analysis_slots"]["en_prompt_template"]
    ai_pack = library.build_pack(db.get_item(ai_in["id"]), model="midjourney")
    assert "{{SUBJECT}}" in ai_pack["recreate"]["text"] and "畸形手指" in ai_pack["recreate"]["negative"]
    assert ai_pack["recreate"]["ai_production_spec"]["art_medium"] == "C4D+OC微缩3D粘土风"
    # 验证商业图片专用提示词 + 实拍后期->实拍剪辑映射 + image_commercial_spec 落盘与 PS 排版输出
    img_in = _mcp(c, "lingganshengtan", {"content_base64": _b64.b64encode(_ibuf.getvalue()).decode(), "filename": "poster.png"})
    assert "剥离原商品，提取可跨行业复刻的商业视觉与版式模板" in (img_in["instructions"].get("image_analysis_prompt") or "")
    assert "{{核心卖点道具}}" in (img_in["instructions"].get("image_analysis_prompt") or "")
    img_done = _mcp(c, "complete_inspiration", {
        "id": img_in["id"], "l1": "实拍后期", "l2": "餐饮美食", "l3": "烟火气探店",
        "cn_prompt_template": "商业俯拍，{{核心主体}}放在{{环境场景}}，搭配{{核心卖点道具}}，{{品牌主色调}}，上方1/3纯色留白",
        "en_prompt_template": "Top-down shot, {{SUBJECT}} in {{SCENE}} with {{PROPS}}, {{COLOR_PALETTE}} --ar 3:4",
        "negative_prompt": "乱码文字, 水印, 畸形",
        "image_commercial_spec": {
            "usage_type": "小红书爆款封面 3:4",
            "composition_and_focus": "中心大特写+上方留白",
            "color_and_lighting": "暖橙食欲感+侧逆光",
            "product_integration_mode": "实拍后期：原图调色精修+平面排版",
            "text_safe_zone": "顶部1/3纯色留白放主标题与价格角标",
            "retouch_and_design_steps": "拉高暖色饱和度+无衬线粗体大字",
            "client_material_needed": "手机俯拍无遮挡原图",
        },
    })
    assert img_done["item"]["source_kind"] == "real_shot" and img_done["item"]["l1"] == "实拍剪辑"
    img_pack = library.build_pack(db.get_item(img_in["id"]), model="midjourney", tool="photoshop")
    assert "顶部1/3纯色留白放主标题与价格角标" in img_pack["edit_workflow"]["text"]
    assert img_pack["recreate"]["image_commercial_spec"]["usage_type"] == "小红书爆款封面 3:4"
    hd = _mcp(c, "complete_inspiration", {"id": hy["id"], "source_kind": "hybrid", "l1": "AI创作", "title": "实拍老板 + AI 果园",
        "prompt": "水果店老板站在 AI 生成的梦幻果园里", "l2": "水果店", "accept_incomplete": True,
        "analysis_slots": {"segments": [{"start": "00:00", "end": "00:03", "kind": "real", "desc": "老板实拍口播"},
                                        {"start": "00:03", "end": "00:08", "kind": "ai", "desc": "AI 生成金色橙子果园航拍"}]}})
    assert hd["item"]["l1"] == "虚实合成" and hd["item"]["source_kind"] == "hybrid", hd["item"]
    # 验证 is_hybrid + hook_formula + storyboard_template + hybrid_spec 自动联动
    hy2 = _mcp(c, "lingganshengtan", {"file_path": str(user_video), "analysis_capability": "images"})
    hd2 = _mcp(c, "complete_inspiration", {
        "id": hy2["id"], "is_hybrid": True, "l2": "餐饮美食", "l3": "烟火气探店", "accept_incomplete": True,
        "prompt": "第一人称POV，{{核心主体}}在{{环境场景}}中{{核心动态}}，{{人物互动}}",
        "hook_formula": "{{城市/商圈}}爆火的{{核心主体}}，只要{{核心卖点}}！{{转化钩子}}",
        "storyboard_template": "【0-3秒 黄金钩子】特写切入【3-10秒 卖点证明】【10-15秒 行动号召】【音效与BGM】保留ASMR环境音",
        "hybrid_spec": {
            "ai_intervention_mode": "实拍+AI巨物奇观",
            "real_shot_checklist": "手机横竖屏实拍{{核心主体}}在{{环境场景}}的开箱特写",
            "ai_generation_task": "前3秒后景由AI生成金色奇观天幕",
            "transition_trigger": "手部遮挡转场",
            "consistency_anchor": "锁死门头招牌与Logo不可重绘",
            "client_threshold": "中-需手机随手拍短视频",
        },
    })
    assert hd2["item"]["source_kind"] == "hybrid" and hd2["item"]["l1"] == "虚实合成", hd2["item"]
    assert hd2["item"]["analysis_slots"]["hook_formula"] and hd2["item"]["analysis_slots"]["hybrid_spec"]["transition_trigger"] == "手部遮挡转场"
    hp2 = library.build_pack(db.get_item(hy2["id"]), tool="jianying")
    assert "手部遮挡转场" in hp2["edit_workflow"]["text"] and "15秒通用分镜骨架" in hp2["edit_workflow"]["text"]
    hp = library.build_pack(db.get_item(hy["id"]), tool="jianying")
    assert "虚实合成" in hp["edit_workflow"]["text"] and "抠像" in hp["edit_workflow"]["text"], hp["edit_workflow"]["text"]
    assert "AI 生成金色橙子果园航拍" in hp["recreate"]["text"]
    conn = db.connect()
    conn.execute("UPDATE items SET l1='电商视觉', source_kind='' WHERE id=?", (hy["id"],))
    conn.commit()
    conn.close()
    db.init_db()
    mig = db.get_item(hy["id"])
    assert mig["l1"] == "虚实合成" and mig["source_kind"] == "hybrid", mig
    # ---------- 11. 灵感圣坛总入口：对话上传(base64) / 无参数=处理队列 ----------
    import base64
    from io import BytesIO
    buf = BytesIO()
    Image.new("RGB", (300, 300), (10, 200, 90)).save(buf, "PNG")
    up64 = _mcp(c, "lingganshengtan", {"content_base64": base64.b64encode(buf.getvalue()).decode(), "filename": "chat.png",
                                       "note": "帮我提取到灵感圣坛", "source_kind": "ai_generated", "prompt": "绿色极简海报", "l2": "通用"})
    assert up64["ok"] and up64["item"]["analysis_status"] == "done" and up64["item"]["l1"] == "AI创作", up64
    qv = _mcp(c, "lingganshengtan", {})
    assert qv["mode"] == "drop_queue" and "灵感圣坛丢了灵感帮我处理" in qv["workflow"]
    tl = c.post("/mcp", json={"jsonrpc": "2.0", "id": 9, "method": "tools/list"}).json()["result"]["tools"]
    assert tl[0]["name"] == "lingganshengtan" and "灵感圣坛" in tl[0]["description"]
    init = c.post("/mcp", json={"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {}}).json()["result"]
    assert init["serverInfo"]["title"] == "灵感圣坛" and "帮我分析到灵感圣坛" in init["instructions"]
    pget = c.post("/mcp", json={"jsonrpc": "2.0", "id": 11, "method": "prompts/get",
                                "params": {"name": "video_skeleton_prompt", "arguments": {"context_text": "测试门店文案"}}}).json()["result"]
    assert "剥肉留骨，跨行业复刻" in pget["messages"][0]["content"]["text"] and "测试门店文案" in pget["messages"][0]["content"]["text"]
    assert "{{核心主体}}" in pget["messages"][0]["content"]["text"]
    pget_ai = c.post("/mcp", json={"jsonrpc": "2.0", "id": 12, "method": "prompts/get",
                                   "params": {"name": "ai_skeleton_prompt", "arguments": {"context_text": "盲盒手办"}}}).json()["result"]
    assert "剥离主体，提取可跨行业复刻的 AI 视觉引擎模板" in pget_ai["messages"][0]["content"]["text"]
    assert "{{SUBJECT}}" in pget_ai["messages"][0]["content"]["text"] and "盲盒手办" in pget_ai["messages"][0]["content"]["text"]
    pget_img = c.post("/mcp", json={"jsonrpc": "2.0", "id": 13, "method": "prompts/get",
                                    "params": {"name": "image_skeleton_prompt", "arguments": {"context_text": "奶茶主图"}}}).json()["result"]
    assert "剥离原商品，提取可跨行业复刻的商业视觉与版式模板" in pget_img["messages"][0]["content"]["text"]
    assert "{{PROPS}}" in pget_img["messages"][0]["content"]["text"] and "奶茶主图" in pget_img["messages"][0]["content"]["text"]
    print("10. 虚实合成分类 + 一层自动对齐 + 电商视觉迁移通过")
    print("11. 灵感圣坛激活词 + 总入口（对话上传 / 处理队列）通过")
    print("全部通过" + ("（本机未检测到 ffmpeg，抽帧为模拟）" if simulated else ""))


def test_main():
    """pytest 能收集到的入口：直接复用上面现成的 main()，原有的所有断言和覆盖面一字不改，
    只是加这层薄壳，让 pytest tests/ 能发现它（见 P0-P3 强化方案第 6 项的约定）。"""
    main()


if __name__ == "__main__":
    main()
