"""v3.3 回归测试：实拍视频拆解（两类内容 / 必拆维度 / 完整性退回）、关键帧、语音转写接入、剪辑软件库不含本机路径。
用法（需要 ffmpeg；不需要网络和真实转写服务）：
  python tests/test_video_breakdown.py
"""
import atexit
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

LONG_WF = ("【剪映执行】1. 新建 9:16 项目，导入客户素材；2. 00:00-00:03 放冲突开场，顶部加黄底黑字标题条“{{事件标题}}”常驻；"
           "3. 00:03 插入回放：复制冲突片段，加“VCR”角标与老电视滤镜，速度 0.5x；4. 底部字幕用白字黑描边逐字弹出，"
           "关键词变红放大 120%；5. 00:05 加“叮”音效与聚焦圈贴纸；6. 原声保留，人声出现时 BGM 压到 -18dB；"
           "7. 结尾定格 0.8 秒，加文案模板“{{价格}}买的{{产品}}，此刻值{{价格-0.1}}”；8. 导出 1080P。")

FULL_PP = {
    "editing_tricks": [{"t": "00:03-00:06", "trick": "插入回放（VCR）", "how": "复制冲突片段 0.5 倍速重放", "evidence": "看到"}],
    "visual_effects": [{"t": "00:04", "effect": "推近放大 1.3 倍", "params": "0.3 秒缓入", "evidence": "看到"}],
    "captions": {"title_bar": "顶部黄底黑字标题条，常驻", "subtitle": "底部白字黑描边，逐字弹出",
                 "emphasis": "关键词变红放大", "items": [{"t": "00:00", "text": "对方拒绝支付停车费", "style": "标题条"}]},
    "stickers": [{"t": "00:03", "element": "VCR 角标", "position": "左上", "motion": "闪烁入场", "evidence": "看到"}],
    "voice": {"source": "现场原声", "speaker": "中年男声", "timbre": "略沙哑", "pace": "偏快", "emotion": "无奈调侃",
              "mix": "原声为主，无后期解说", "tts_suggestion": "中年男声 · 调侃", "evidence": "推断"},
    "sfx": [{"t": "00:05", "sound": "叮", "purpose": "强调证据出现", "evidence": "推断"}],
    "bgm": {"style": "轻快搞笑", "entry": "00:00", "beat_sync": "回放开始卡重拍", "ducking": "人声时压低", "evidence": "推断"},
    "narration": {"transcript": [{"t": "00:01", "speaker": "车主", "line": "（推断）你不给是吧，那就看录像"}],
                  "structure": "冲突 → 甩证据 → 围观反应 → 保值梗收尾",
                  "copy_template": "{{价格}}买的{{产品}}，此刻值{{价格-0.1}}"},
}


def _mk_video(path: Path) -> None:
    # 三个镜头（红 / 绿 / 蓝）各 2 秒 + 一条音轨，用来测镜头切换关键帧
    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "lavfi", "-i", "color=c=red:s=640x360:d=2:r=25",
           "-f", "lavfi", "-i", "color=c=green:s=640x360:d=2:r=25",
           "-f", "lavfi", "-i", "color=c=blue:s=640x360:d=2:r=25",
           "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
           "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]", "-map", "3:a",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)


def main():
    if not shutil.which("ffmpeg"):
        print("跳过：未安装 ffmpeg")
        return
    tmp = Path(tempfile.mkdtemp(prefix="linggan-v33-"))
    if os.environ.get("LINGGAN_KEEP_TEST_DATA") != "1":
        atexit.register(shutil.rmtree, str(tmp), True)
    os.environ["LINGGAN_DATA_DIR"] = str(tmp / "data")
    os.environ["LINGGAN_CONFIG_FILE"] = str(tmp / "linggan.config.json")
    os.environ["LINGGAN_AUTH_MODE"] = "none"
    os.environ["LINGGAN_MCP_REQUIRE_AUTH"] = "0"
    os.environ["LINGGAN_ASR_PROVIDER"] = "none"

    from app import db, frames, ingest, library, transcribe
    from app.mcp_tools import call_tool

    vid = tmp / "three_shots.mp4"
    _mk_video(vid)

    # ---------- 1. 按镜头切换抽关键帧 ----------
    kdir = tmp / "kf"
    kfs = frames.extract_keyframes(vid, kdir, duration=6.0)
    scene_ts = [k["t"] for k in kfs if k["kind"] == "scene"]
    assert len(kfs) >= 6 and all(Path(k["path"]).is_file() for k in kfs), kfs
    assert any(1.7 <= t <= 2.3 for t in scene_ts) and any(3.7 <= t <= 4.3 for t in scene_ts), scene_ts
    assert not list(kdir.glob("*.mp4")), "关键帧目录里不能留视频"
    print("1. 按镜头切换抽关键帧（命中 2 秒、4 秒两个切镜点）通过")

    # ---------- 2. 语音转写接入（模拟引擎）+ 领取说明 ----------
    real_tv = transcribe.transcribe_video
    transcribe.transcribe_video = lambda p, d=0: {"ok": True, "engine": "mock", "text": "你不给是吧那就看录像",
                                                   "segments": [{"start": 0.8, "end": 2.1, "text": "你不给是吧"},
                                                                {"start": 2.2, "end": 3.5, "text": "那就看录像"}], "note": ""}
    it = ingest.ingest_file(vid, filename="three_shots.mp4", meta={"source_kind": "real_shot"}, keep_temp_video=True)
    transcribe.transcribe_video = real_tv
    sl = it["analysis_slots"]
    assert len(sl["keyframes"]) >= 6 and sl["transcript"]["engine"] == "mock", sl.keys()
    assert all(not str(k["path"]).lower().endswith(".mp4") for k in sl["keyframes"])
    vprompt = it["instructions"].get("video_analysis_prompt") or ""
    assert "剥肉留骨，跨行业复刻" in vprompt and "{{核心主体}}" in vprompt
    assert "自动语音转写" in vprompt and "那就看录像" in vprompt and "关键帧" in vprompt, vprompt[-600:]
    assert "event" in vprompt and "staged" in vprompt and "post_production" in vprompt
    steps = "\n".join(it["instructions"]["steps"])
    assert "突发 / 不可重拍" in steps and "accept_incomplete" in steps
    assert it["instructions"]["required_outputs"]["breakdown"]["required"] is True
    tok = it["temp_video_token"]
    assert tok and ingest.get_temp_video(tok)
    print("2. 关键帧 + 自动转写进入拆解提示词 + 领取说明含两类内容规则 通过")

    # ---------- 3. 拆解不完整 → 退回，任务不算完成，临时视频保留 ----------
    bad = ingest.complete_item(it["id"], {"title": "抬腿豹8 停车费", "theme": "拒付停车费，车主甩 VCR",
                                          "editing_technique": "快剪", "edit_workflows": {"jianying": "导入素材→一键成片"}},
                               temp_video_token=tok)
    assert bad["ok"] is False and bad["incomplete"], bad
    miss = "；".join(bad["missing"])
    for need in ("content_type", "captions", "stickers", "voice", "sfx", "narration", "edit_workflows"):
        assert need in miss, (need, miss)
    cur = db.get_item(it["id"])
    assert cur["analysis_status"] != "done" and ingest.get_temp_video(tok), "退回时不能完成任务、不能删临时视频"
    assert cur["title"] == "抬腿豹8 停车费", "退回前已写的内容要保存"
    # MCP 层：返回 incomplete + missing
    r = json.loads(call_tool("complete_inspiration", {"id": it["id"], "content_type": "event"})["content"][0]["text"])
    assert r["ok"] is False and r["incomplete"] and not any("content_type" in m for m in r["missing"]), r["missing"]
    print("3. 拆解缺项 → 退回智能体（列出缺项、保存已写内容、临时视频保留）通过")

    # ---------- 4. 突发类：补齐后期包装即可完成，不要求拍摄手法 ----------
    ok = ingest.complete_item(it["id"], {"content_type": "event", "content_type_reason": "街头突发冲突，无法重拍",
                                         "post_production": FULL_PP, "edit_workflows": {"jianying": LONG_WF}},
                              temp_video_token=tok)
    assert ok["ok"], ok.get("missing")
    done = ok["item"]
    assert done["analysis_status"] == "done" and not done["analysis_slots"].get("breakdown_missing")
    assert ingest.get_temp_video(tok) is None, "完成后临时视频要删除"
    wf = library.render_edit_workflow(done, "jianying")["text"]
    for need in ("第一层 · 拆解报告", "突发 / 不可重拍", "字幕特效", "贴纸特效", "配音音色", "音效", "配音叙事文案",
                 "VCR", "冲突 → 甩证据", "第二层 · 执行指令", "老电视滤镜"):
        assert need in wf, (need, wf[:1500])
    assert "拍摄手法】" not in wf, "突发类不应输出拍摄手法"
    wf_tpl = library.render_edit_workflow(done, "premiere")["text"]   # 没有智能体写的 PR 版 → 模板，也要带拆解和“套包装”思路
    assert "第一层 · 拆解报告" in wf_tpl and "不要重拍原场景" in wf_tpl and "【6. 字幕特效】" in wf_tpl
    print("4. 突发类：后期包装齐全即完成 + 工作流分“拆解报告 / 执行指令”两层 + 不输出拍摄手法 通过")

    # ---------- 5. 可重拍类：必须有拍摄手法 ----------
    it2 = ingest.ingest_file(vid, filename="tryon.mp4", meta={"source_kind": "real_shot"}, keep_temp_video=False)
    r2 = ingest.complete_item(it2["id"], {"content_type": "可重拍", "post_production": FULL_PP,
                                          "edit_workflows": {"jianying": LONG_WF}})
    assert not r2["ok"] and all(any(k in m for m in r2["missing"]) for k in ("shot_list", "camera_setup", "client_shoot_script")), r2["missing"]
    shooting = {"shot_list": [{"t": "00:00-00:02", "shot": "推门进店", "size": "中景", "camera": "手持跟拍", "talent": "店员挥手", "duration": "2s"}],
                "camera_setup": "手机手持，略仰拍", "talent": "真人露脸，边走边说", "product_display": "试穿后原地转身一圈",
                "scene_lighting": "店内暖光 + 门口自然光", "performance": "开场一句话钩子后停顿 0.5 秒",
                "client_shoot_script": "1. 推门进{{店名}}；2. 拿起{{核心主体}}对镜头说{{核心卖点}}；3. 试穿转身"}
    r3 = ingest.complete_item(it2["id"], {"shooting": shooting})
    assert r3["ok"], r3.get("missing")
    wf2 = library.render_edit_workflow(r3["item"], "hypit")["text"]
    assert "可重拍" in wf2 and "拍摄手法】" in wf2 and "推门进店" in wf2 and "【0. 拍摄脚本" in wf2, wf2[:1200]
    print("5. 可重拍类：缺拍摄手法会退回，补齐后输出拍摄脚本 + 剪辑 通过")

    # ---------- 6. accept_incomplete：确实补不齐时强制完成并标“待补充” ----------
    it3 = ingest.ingest_file(vid, filename="mute.mp4", meta={"source_kind": "real_shot"})
    r4 = ingest.complete_item(it3["id"], {"content_type": "event", "accept_incomplete": True,
                                          "analysis_error": "视频无声，只能看图"})
    assert r4["ok"] and r4["item"]["analysis_status"] == "done"
    assert r4["item"]["analysis_slots"]["breakdown_missing"] and "拆解待补充" in r4["item"]["analysis_error"]
    assert "【⚠ 待补充】" in library.render_edit_workflow(r4["item"], "jianying")["text"]
    # 图片、AI 生成视频不受拆解规则影响
    img = tmp / "a.png"
    from PIL import Image
    Image.new("RGB", (200, 200), (200, 50, 50)).save(img)
    ii = ingest.ingest_file(img, filename="a.png", meta={"source_kind": "real_shot", "prompt": "红色海报", "l2": "通用"})
    assert ii["analysis_status"] == "done"
    print("6. accept_incomplete 强制完成并标待补充 + 图片不受影响 通过")

    # ---------- 7. 剪辑软件库：不写本机路径，Skills / MCP 指向公开地址 ----------
    lib_dir = Path(library.EDIT_DIR)
    for p in lib_dir.glob("*.json"):
        t = p.read_text(encoding="utf-8")
        assert not re.search(r"本机|本地已安装|LOCALAPPDATA|APPDATA|[A-Za-z]:\\\\", t), f"{p.name} 仍含本机路径"
        j = json.loads(t)
        for l in (j.get("skills_mcp") or {}).get("links") or []:
            assert str(l.get("url", "")).startswith("https://"), (p.name, l)
    hy = library.get_tool("hypit")
    assert any("github.com/hypit-ai/hypit" in l["url"] for l in hy["skills_mcp"]["links"])
    assert "https://github.com/hypit-ai/hypit" in wf2 and "D:\\" not in wf2
    print("7. 剪辑软件库不含本机路径，Skills / MCP 指向 GitHub / 官网 通过")
    # ---------- 8. 无画面素材不能完成 + 关键帧按时长 ----------
    q = ingest.create_drop_task(url="https://www.tiktok.com/@x/video/123", meta={})
    rr = ingest.complete_item(q["id"], {"source_kind": "real_shot", "content_type": "event", "accept_incomplete": True,
                                        "analysis_error": "下载 500"})
    cur = db.get_item(q["id"])
    assert rr["ok"] is False and rr.get("no_media") and cur["analysis_status"] == "failed", rr
    assert "下载 500" in cur["analysis_error"] and q["id"] in [x["id"] for x in ingest.list_pending(500)]
    assert [frames.keyframe_budget(x) for x in (6, 105, 238, 401, 3600)] == [6, 10, 24, 30, 30]
    print("8. 无画面素材 accept_incomplete 也不能完成（留在待处理）+ 关键帧约每 10 秒一张（6–30） 通过")
    print("全部 8 组通过")


def test_main():
    """pytest 能收集到的入口：直接复用上面现成的 main()，原有的所有断言和覆盖面一字不改，
    只是加这层薄壳，让 pytest tests/ 能发现它（见 P0-P3 强化方案第 6 项的约定）。"""
    main()


if __name__ == "__main__":
    main()
