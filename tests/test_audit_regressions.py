"""全仓代码审查修复回归测试：覆盖 P0/P1 核心安全、数据完整性、路由与导出修复。"""
from __future__ import annotations

import io
import json
import os
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image


def _setup_env(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LINGGAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LINGGAN_CONFIG_FILE", str(tmp_path / "linggan.config.json"))
    monkeypatch.setenv("LINGGAN_AUTH_MODE", "none")
    monkeypatch.setenv("LINGGAN_MCP_REQUIRE_AUTH", "0")
    monkeypatch.setenv("LINGGAN_CREATOR_PASSWORD", "")
    monkeypatch.setenv("LINGGAN_ASR_PROVIDER", "none")
    monkeypatch.setenv("LINGGAN_RELAY_AUTO_TUNNEL", "0")


def test_change_password_blocks_unauthenticated_remote_takeover(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    from app.main import app
    c = TestClient(app)
    r = c.post(
        "/api/creator/change-password",
        json={"new_password": "hacked123"},
        headers={"X-Forwarded-For": "203.0.113.9"},
    )
    assert r.status_code == 403, r.text


def test_cors_preflight_not_blocked_by_otp_guard(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    from app.main import app
    c = TestClient(app)
    r = c.options(
        "/api/clients",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "X-Client-Token, Authorization",
        },
    )
    assert r.status_code == 200, r.text
    assert "x-client-token" in r.headers.get("access-control-allow-headers", "").lower()


def test_fts5_upsert_does_not_corrupt_index(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    from app import db
    db.init_db(force=True)
    db.upsert_item({"id": "fts-1", "title": "旧标题苹果", "theme": "水果", "prompt": "apple", "analysis_status": "done"})
    db.upsert_item({"id": "fts-1", "title": "新标题草莓", "theme": "莓果", "prompt": "strawberry", "analysis_status": "done"})
    # 查询旧词与新词均不应触发 fts5 missing row 异常
    conn = db.connect()
    try:
        old_rows = conn.execute("SELECT id FROM items_fts WHERE items_fts MATCH ?", ('"旧标题苹果"',)).fetchall()
        new_rows = conn.execute("SELECT id FROM items_fts WHERE items_fts MATCH ?", ('"新标题草莓"',)).fetchall()
        assert old_rows == []
        assert [r[0] for r in new_rows] == ["fts-1"]
    finally:
        conn.close()


def test_export_motion_real_library_path_and_client_redaction(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    from app import ingest
    from app.main import app
    img = tmp_path / "demo.png"
    Image.new("RGB", (200, 200), (120, 180, 240)).save(img)
    it = ingest.ingest_file(
        img,
        filename="demo.png",
        meta={
            "title": "测试导出",
            "source_kind": "ai_generated",
            "prompt": "秘密提示词 {{核心主体}}",
            "original_prompt": "秘密原文",
            "recreate_prompts": {"kling": "可灵秘密提示词"},
            "edit_workflows": {"jianying": "内部剪映指令"},
            "l2": "通用",
        },
        keep_temp_video=False,
    )
    assert it["analysis_status"] == "done"

    c = TestClient(app)
    # 访客导出：应成功返回 zip（不再双拼 library/ 报 404），且不包含敏感提示词与剪辑工作流
    r_guest = c.get(f"/api/items/{it['id']}/export.motion", headers={"X-Forwarded-For": "203.0.113.5"})
    assert r_guest.status_code == 200, r_guest.text
    with zipfile.ZipFile(io.BytesIO(r_guest.content)) as zf:
        mj = json.loads(zf.read("motion.json").decode("utf-8"))
        ext = mj["extensions"]["linggan-shengtan.com:source"]
        assert ext["prompt"] == ""
        assert ext["original_prompt"] == ""
        assert ext["recreate_prompts"] == {}
        assert ext["edit_workflows"] == {}

    # 创作者导出：应包含完整 v3 字段
    r_creator = c.get(f"/api/items/{it['id']}/export.motion")
    assert r_creator.status_code == 200, r_creator.text
    with zipfile.ZipFile(io.BytesIO(r_creator.content)) as zf:
        mj = json.loads(zf.read("motion.json").decode("utf-8"))
        ext = mj["extensions"]["linggan-shengtan.com:source"]
        assert ext["prompt"] == "秘密原文"
        assert "秘密提示词" in ext["analysis_slots"]["agent_prompt"]
        assert ext["recreate_prompts"].get("kling")
        assert ext["edit_workflows"].get("jianying")


def test_trends_mark_auto_and_desktop_utf16_vbs(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    monkeypatch.setenv("LINGGAN_STARTUP_DIR", str(tmp_path / "startup"))
    from app import desktop, trends
    # 1. trends.fetch_selected_trends 支持 mark_auto=True
    res = trends.fetch_selected_trends(["douyin"], mark_auto=True)
    assert res["ok"] is True
    # 2. desktop.set_autostart 写入 UTF-16 BOM
    st = desktop.set_autostart(True, data_dir=tmp_path / "中文目录")
    assert st["ok"] and st["enabled"]
    raw = Path(st["vbs_path"]).read_bytes()
    assert raw.startswith((b"\xff\xfe", b"\xfe\xff"))
    assert "中文目录" in raw.decode("utf-16")


def test_misc_p1_fixes(tmp_path, monkeypatch):
    _setup_env(tmp_path, monkeypatch)
    from app import ai, mcp_server, resolver, settings

    # 1. asr.api_key 脱敏
    s = settings.load_settings()
    s["asr"]["api_key"] = "secret-asr-key"
    red = settings.redact_settings(s)
    assert red["asr"]["api_key"] == "******" and red["asr"]["api_key_set"] is True

    # 2. 切换 AI 厂商重置 base_url 与 model
    ai.update_ai_settings({"provider": "deepseek", "api_key": "k1"})
    st2 = ai.update_ai_settings({"provider": "qwen"})
    assert "dashscope" in (st2["ai"].get("base_url") or "")

    # 3. MCP 畸形请求体不崩溃
    err = mcp_server.handle(["not-a-dict"])  # type: ignore[arg-type]
    assert err and err["error"]["code"] == -32600
    err2 = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": []})
    assert err2 and err2["error"]["code"] == -32602

    # 4. x.com 子串不误判 netflix.com
    assert resolver.is_foreign_url("https://www.netflix.com/watch/1") is False
    assert resolver.is_foreign_url("https://x.com/user/status/1") is True


def test_mainstream_models_available_for_both_media():
    from app.library import catalog, models, reload_libraries, render_recreate_prompt

    reload_libraries()
    expected = {"gemini", "chatgpt", "museai", "claude", "grok", "bot"}
    video_ids = {m["id"] for m in models("video")}
    image_ids = {m["id"] for m in models("image")}
    cat_ids = {m["id"] for m in catalog()["models"]}
    assert expected.issubset(video_ids)
    assert expected.issubset(image_ids)
    assert expected.issubset(cat_ids)

    sample = {"title": "口腔科普", "media_type": "video", "source_kind": "real_shot", "prompt": "专家坐姿科普口播"}
    for mid in expected:
        res = render_recreate_prompt(sample, mid)
        assert res["model"] == mid
        assert res["text"]


def test_scene_matched_breakdown_rendering_and_legacy_compat():
    from app.library import render_breakdown

    item = {
        "media_type": "video",
        "source_kind": "real_shot",
        "analysis_slots": {
            "content_type": "staged",
            "post_production": {
                "editing_tricks": [
                    {"fit_scene": "口播抛核心观点画面", "trick": "切中近景放大", "how": "缩放112%", "ref_t": "00:13", "evidence": "看到"},
                    {"t": "00:05", "trick": "老数据兼容跳剪", "how": "删气口", "evidence": "看到"},
                ],
                "visual_effects": [
                    {"fit_scene": "强调痛点句画面", "effect": "圆形聚光遮罩", "params": "背景压暗", "evidence": "看到"}
                ],
            },
            "shooting": {
                "shot_list": [
                    {"role": "主口播定场镜", "fit_scene": "开场抛观点", "shot": "专家坐姿", "size": "中景", "camera": "固定机位"}
                ]
            },
        },
    }
    text = "\n".join(render_breakdown(item))
    assert "【适配：口播抛核心观点画面】切中近景放大" in text
    assert "（原片参考 00:13）" in text
    assert "00:05  老数据兼容跳剪" in text
    assert "【主口播定场镜 · 适配：开场抛观点】" in text


def test_builtin_weixin_sph_skill_exposed_via_mcp():
    import json
    from app.mcp_server import handle
    from app.skills import get_skill, list_skills

    skills = list_skills()
    assert any(s["name"] == "weixin-sph-download" for s in skills)
    sk = get_skill("weixin-sph-download")
    assert sk is not None
    assert "get_parse_result" in sk["skill_md"]
    assert "download_weixin_sph.mjs" in sk["scripts"]

    # 1) initialize 暴露 resources 能力
    init_resp = handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert "resources" in init_resp["result"]["capabilities"]
    assert "weixin-sph-download" in init_resp["result"]["instructions"]

    # 2) resources/list & resources/read
    rlist = handle({"jsonrpc": "2.0", "id": 2, "method": "resources/list", "params": {}})
    uris = [r["uri"] for r in rlist["result"]["resources"]]
    assert "skill://weixin-sph-download/SKILL.md" in uris
    assert "skill://weixin-sph-download/scripts/download_weixin_sph.mjs" in uris

    rread = handle({"jsonrpc": "2.0", "id": 3, "method": "resources/read",
                    "params": {"uri": "skill://weixin-sph-download/scripts/download_weixin_sph.mjs"}})
    assert "get_feed_info" in rread["result"]["contents"][0]["text"]

    # 3) get_skill 工具
    tcall = handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                    "params": {"name": "get_skill", "arguments": {"name": "weixin-sph-download"}}})
    tdata = json.loads(tcall["result"]["content"][0]["text"])
    assert tdata["ok"] is True
    assert "download_weixin_sph.mjs" in tdata["skill"]["scripts"]

    # 4) 传入视频号链接时自动拦截并下发技能
    icall = handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                    "params": {"name": "lingganshengtan", "arguments": {"url": "https://weixin.qq.com/sph/A6XIVaOdyB"}}})
    idata = json.loads(icall["result"]["content"][0]["text"])
    assert idata["ok"] is False
    assert idata["skill_required"] == "weixin-sph-download"
    assert idata["source_url"] == "https://weixin.qq.com/sph/A6XIVaOdyB"
    assert "download_weixin_sph.mjs" in idata["skill"]["scripts"]

    # 5) prompts/get
    pcall = handle({"jsonrpc": "2.0", "id": 6, "method": "prompts/get",
                    "params": {"name": "weixin_sph_download_skill"}})
    assert "get_parse_result" in pcall["result"]["messages"][0]["content"]["text"]

