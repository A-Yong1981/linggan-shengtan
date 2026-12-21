"""测试客户界面与创作者工作台密码隔离、Docker OTP + 创作者密码双重验证、修改密码、以及多样化事件/事物关键词检索。
用法：
  python tests/test_creator_auth.py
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
    tmp_dir = Path(tempfile.mkdtemp(prefix="linggan-creator-auth-"))
    os.environ["LINGGAN_DATA_DIR"] = str(tmp_dir / "data")
    os.environ["LINGGAN_CONFIG_FILE"] = str(tmp_dir / "linggan.config.json")
    os.environ["LINGGAN_AUTH_MODE"] = "none"
    os.environ["LINGGAN_CREATOR_PASSWORD"] = ""

    import requests
    import uvicorn
    from PIL import Image

    from app import auth, db
    from app.ai import _fallback_parse
    from app.config import load_taxonomy
    from app.ingest import ingest_file
    from app.main import app

    # 1. 验证 AI 视频分析提示词明确要求多样化事件/事物关键词，且 _fallback_parse 能精准提取痛点词
    parsed = _fallback_parse("想拍一个景区门票太贵和二次收费的视频", load_taxonomy())
    assert "门票太贵" in parsed["keywords"] and "二次收费" in parsed["keywords"], parsed

    # 2. 种入含事件/事物关键词的素材，验证 FTS5 搜索
    img = tmp_dir / "banana.jpg"
    Image.new("RGB", (320, 240), (240, 220, 80)).save(img, "JPEG")
    it = ingest_file(img, filename="banana.jpg", meta={
        "title": "水果保鲜实测", "l1": "实拍剪辑", "l2": "水果店", "l3": "写实",
        "prompt": "对比不同保鲜膜下香蕉发黑速度", "keywords": "香蕉发黑,水果保鲜,对比实验",
        "tags": "避坑,生活常识",
    })

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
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
        # 3. 首次设置创作者密码
        st0 = requests.get(f"{base}/api/creator/status", timeout=5).json()
        assert st0["require_setup"] is True and st0["unlocked"] is False, st0

        creator_sess = requests.Session()
        r_setup = creator_sess.post(f"{base}/api/creator/setup", json={"password": "pass1234"}, timeout=5)
        assert r_setup.status_code == 200 and r_setup.json()["unlocked"] is True, r_setup.text

        # 4. 客户无创作者 cookie 时：只能看脱敏展示，无法访问创作者接口
        client_sess = requests.Session()
        assert client_sess.get(f"{base}/api/ai-config", timeout=5).status_code == 401
        assert client_sess.get(f"{base}/api/storage", timeout=5).status_code == 401
        assert client_sess.get(f"{base}/api/relay", timeout=5).status_code == 401
        r_cs = client_sess.post(f"{base}/api/ai-search", json={"query": "香蕉发黑"}, timeout=5)
        # v3.8.7 起客户端 AI 搜索默认需要微信认证+创作者审核（见 app/clients.py GUEST_PERMS）；
        # 未审核的访客一律 403，这条权限+脱敏的完整回归在 test_client_perms.py 的第 6c 节覆盖。
        assert r_cs.status_code == 403 and r_cs.json()["perm_required"] == "allow_ai_search", r_cs.text
        assert client_sess.get(f"{base}/api/proposals", timeout=5).status_code == 401
        assert client_sess.post(f"{base}/api/items", json={"url": "https://example.com/a.jpg"}, timeout=5).status_code == 401

        r_c_items = client_sess.get(f"{base}/api/items", params={"q": "香蕉发黑"}, timeout=5).json()
        assert len(r_c_items["items"]) == 1 and r_c_items["items"][0]["id"] == it["id"], r_c_items
        assert "prompt" not in r_c_items["items"][0] and "rel_path" not in r_c_items["items"][0], r_c_items["items"][0]

        # 客户仍可提交意向单
        r_prop = client_sess.post(f"{base}/api/proposals", json={"shop_name": "鲜果园", "items": [
            {"item_id": it["id"], "requirement": "按这个对比实验拍我们店的香蕉，素材 001.jpg"}]}, timeout=5)
        assert r_prop.status_code == 200 and r_prop.json()["ok"] is True
        assert "cn_prompt" not in r_prop.text and "001.jpg" in r_prop.json()["proposal"]["result"]["client_brief"]
        print("1. 客户界面只读脱敏 + 创作者接口拦截通过")

        # 5. 错误密码不能解锁，正确密码解锁并可见完整字段，改密码后旧会话失效
        assert client_sess.post(f"{base}/api/creator/unlock", json={"password": "wrong"}, timeout=5).status_code == 401
        assert client_sess.post(f"{base}/api/creator/unlock", json={"password": "pass1234"}, timeout=5).status_code == 200
        r_u_items = client_sess.get(f"{base}/api/items", params={"q": "香蕉发黑"}, timeout=5).json()
        assert "prompt" in r_u_items["items"][0] and "rel_path" in r_u_items["items"][0]

        # creator_sess 修改密码 -> client_sess 旧 token 失效
        r_chg = creator_sess.post(f"{base}/api/creator/change-password", json={
            "old_password": "pass1234", "new_password": "newpass999",
        }, timeout=5)
        assert r_chg.status_code == 200
        assert client_sess.get(f"{base}/api/ai-config", timeout=5).status_code == 401
        assert creator_sess.get(f"{base}/api/ai-config", timeout=5).status_code == 200
        print("2. 创作者密码解锁、修改密码与旧会话失效通过")

        # 6. Docker OTP + 创作者密码双重门禁验证
        os.environ["LINGGAN_AUTH_MODE"] = "otp"
        setup_info = auth.start_setup()
        otp_code = auth.totp(setup_info["secret"])
        assert auth.confirm_setup(otp_code) is True

        # 客户展厅不需要 OTP：匿名可浏览（脱敏），但创作者接口仍拦截，且只有密码没有 OTP 也进不去
        anon = requests.Session()
        r_anon = anon.get(f"{base}/api/items", timeout=5)
        assert r_anon.status_code == 200 and "prompt" not in (r_anon.json()["items"] or [{}])[0], r_anon.text
        st_anon = anon.get(f"{base}/api/creator/status", timeout=5).json()
        assert st_anon["otp_mode"] and st_anon["otp_bound"] and not st_anon["otp_authed"] and not st_anon["unlocked"], st_anon
        r_ai = anon.get(f"{base}/api/ai-config", timeout=5)
        assert r_ai.status_code == 401 and r_ai.json()["otp_required"] is True, r_ai.text
        r_pw = anon.post(f"{base}/api/creator/unlock", json={"password": "newpass999"}, timeout=5)
        assert r_pw.status_code == 401 and r_pw.json()["otp_required"] is True, r_pw.text
        # 已解锁的创作者密码会话，在 OTP 开启后也必须补 OTP
        assert creator_sess.get(f"{base}/api/ai-config", timeout=5).status_code == 401
        assert anon.post(f"{base}/api/auth/setup", timeout=5).status_code == 401   # 已绑定，换绑要先登录

        otp_only = requests.Session()
        assert otp_only.post(f"{base}/api/auth/login", json={"code": auth.totp(setup_info["secret"])}, timeout=5).status_code == 200
        # 开了 OTP：过了 OTP 直接进创作者，不再要创作者密码
        st_otp = otp_only.get(f"{base}/api/creator/status", timeout=5).json()
        assert st_otp["unlocked"] and st_otp["otp_replaces_password"] and not st_otp["require_setup"], st_otp
        assert otp_only.get(f"{base}/api/ai-config", timeout=5).status_code == 200
        assert otp_only.post(f"{base}/api/creator/unlock", json={}, timeout=5).status_code == 200
        assert otp_only.post(f"{base}/api/creator/setup", json={"password": "xxxx"}, timeout=5).status_code == 400
        print("3. 客户展厅免 OTP 直接打开 + 开了 OTP 只验 OTP（免创作者密码）通过")

        # 7. 默认 /mcp Bearer 守门 + MCP 连接状态与操作日志验证
        r_unauth = requests.post(f"{base}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, timeout=5)
        assert r_unauth.status_code == 401
        r_auth_info = otp_only.get(f"{base}/api/relay", timeout=5).json()
        tok = r_auth_info["mcp_auth"]["token"]
        assert tok.startswith("lg_mcp_")
        r_init = requests.post(
            f"{base}/mcp",
            headers={"Authorization": f"Bearer {tok}"},
            json={"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"clientInfo": {"name": "muse.ai"}}},
            timeout=5,
        )
        assert r_init.status_code == 200 and r_init.json()["result"]["serverInfo"]["name"] == "linggan-shengtan"
        r_call = requests.post(
            f"{base}/mcp",
            headers={"Authorization": f"Bearer {tok}"},
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search_inspiration", "arguments": {"query": "香蕉发黑"}}},
            timeout=5,
        )
        assert r_call.status_code == 200
        st = otp_only.get(f"{base}/api/mcp-status", timeout=5).json()
        assert st["ok"] and st["total_agents"] >= 1
        assert any(a["agent"] == "muse.ai" and a["online"] for a in st["agents"])
        assert any(l["status"] == "unauthorized" for l in st["recent_logs"])
        assert any(l["tool"] == "search_inspiration" and l["status"] == "ok" for l in st["recent_logs"])

        r_regen = otp_only.post(f"{base}/api/mcp-auth", json={"regenerate": True}, timeout=5).json()
        new_tok = r_regen["token"]
        assert new_tok != tok
        assert requests.post(f"{base}/mcp", headers={"Authorization": f"Bearer {tok}"}, json={"jsonrpc": "2.0", "id": 4, "method": "ping"}, timeout=5).status_code == 401
        assert requests.post(f"{base}/mcp", headers={"Authorization": f"Bearer {new_tok}"}, json={"jsonrpc": "2.0", "id": 5, "method": "ping"}, timeout=5).status_code == 200
        print("4. /mcp 默认守门、Bearer Token 重置与智能体审计日志验证通过")

        # 8. 系统配置备份与还原（清空 DB 后从配置包恢复并自动重建数据目录索引）
        bak = otp_only.get(f"{base}/api/config/backup", timeout=5).json()
        assert bak["format"] == "linggan-config-backup-v1"
        conn = db.connect()
        try:
            conn.execute("DELETE FROM items")
            conn.commit()
        finally:
            conn.close()
        assert db.count_items() == 0
        r_res = otp_only.post(f"{base}/api/config/restore", json=bak, timeout=5).json()
        assert r_res["ok"] and r_res["rebuilt"] >= 1, r_res
        assert len(db.list_items({"q": "香蕉发黑"})) >= 1
        print("5. 系统配置备份导出与还原重建索引验证通过")

        # 9. 退出创作者：OTP 会话与创作者密码会话一起作废
        os.environ["LINGGAN_AUTH_MODE"] = "otp"
        assert otp_only.get(f"{base}/api/ai-config", timeout=5).status_code == 200
        assert otp_only.post(f"{base}/api/creator/lock", timeout=5).status_code == 200
        r_after = otp_only.get(f"{base}/api/ai-config", timeout=5)
        assert r_after.status_code == 401 and r_after.json()["otp_required"] is True, r_after.text
        assert otp_only.get(f"{base}/api/items", timeout=5).status_code == 200
        os.environ["LINGGAN_AUTH_MODE"] = "none"
        print("6. 退出创作者后 OTP 会话失效、客户展厅仍可直接打开 通过")
    finally:
        server.should_exit = True
        t.join(timeout=3)


def test_main():
    """pytest 能收集到的入口：直接复用上面现成的 main()，原有的所有断言和覆盖面一字不改，
    只是加这层薄壳，让 pytest tests/ 能发现它（见 P0-P3 强化方案第 6 项的约定）。"""
    main()


if __name__ == "__main__":
    main()
