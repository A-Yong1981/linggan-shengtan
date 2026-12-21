"""实测：图片入库 + 视频 3 帧入库 + 全文检索 + AI 检索兜底。不用 pytest 也能跑：
  python tests/test_ingest_frames.py
"""
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

def main():
    import os
    tmp_data = Path(tempfile.mkdtemp(prefix="linggan-test-"))
    os.environ["LINGGAN_DATA_DIR"] = str(tmp_data)
    os.environ["LINGGAN_CONFIG_FILE"] = str(tmp_data / "linggan.config.json")
    os.environ["LINGGAN_ASR_PROVIDER"] = "none"
    # config 在 import 时读环境变量，所以要在 import app 之前设好
    from PIL import Image
    from app import db
    from app.ai import parse_query, summarize_recommendations
    from app.config import load_taxonomy
    from app.ingest import ingest_file

    # 1. 测试图 800x600
    img = tmp_data / "test.jpg"
    Image.new("RGB", (800, 600), (255, 120, 40)).save(img, "JPEG")
    item = ingest_file(img, filename="test.jpg", meta={
        "title": "测试水果图", "l1": "AI创作", "l2": "水果店", "l3": "写实",
        "prompt": "砂糖橘特写测试提示词", "keywords": "水果店,砂糖橘",
        "editing_technique": "快剪卡点", "voice_tone": "温柔女声",
        "subtitle_style": "大字字幕", "sticker_style": "可爱贴纸"}, keep_temp_video=False)
    assert item["media_type"] == "image", item
    assert Path(tmp_data, item["preview_path"]).exists(), "预览图不存在"
    assert Path(tmp_data, item["original_path"]).exists(), "原图不存在"
    assert item["prompt"] == "砂糖橘特写测试提示词"
    assert item["l2"] == "水果店" and item["l3"] == "写实"
    print("图片入库通过：", item["id"], item["rel_path"])

    # 2. 6 秒测试视频
    vid = tmp_data / "test.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=30:duration=6",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vid)],
                   capture_output=True, check=True)
    vitem = ingest_file(vid, filename="test.mp4", meta={
        "title": "测试水果视频", "l1": "实拍剪辑", "l2": "水果店", "l3": "写实",
        "prompt": "水果店视频测试提示词", "keywords": "水果店,视频",
        "editing_technique": "快剪卡点", "voice_tone": "温柔女声",
        "subtitle_style": "大字字幕", "sticker_style": "可爱贴纸",
        "source_url": "https://example.com/test-video",
        "accept_incomplete": True})   # 只测入库与抽帧；拆解完整性规则在 test_video_breakdown.py 里测
    assert vitem["media_type"] == "video"
    assert vitem["duration"] and abs(vitem["duration"] - 6) < 1, vitem["duration"]
    for k in ("frame_start", "frame_middle", "frame_end"):
        assert vitem[k] and Path(tmp_data, vitem[k]).exists(), f"{k} 不存在"
    assert not vitem.get("original_path"), "视频不应存原视频路径"
    assert vitem["source_url"] == "https://example.com/test-video"
    print("视频 3 帧通过：", vitem["id"], vitem["frame_start"], vitem["frame_middle"], vitem["frame_end"])

    # 3. 全文检索：搜提示词里的字、关键词
    hits = db.list_items({"q": "砂糖橘"})
    assert any(h["id"] == item["id"] for h in hits), "FTS 搜不到砂糖橘"
    hits2 = db.list_items({"l2": "水果店", "media_type": "video"})
    assert any(h["id"] == vitem["id"] for h in hits2), "分类筛选失败"
    print("全文检索 + 分类筛选通过")

    # 4. AI 检索兜底（无 key 也能出推荐）
    parsed = parse_query("给一家水果店拍的视频适合那种剪辑手法，配音音色，字幕与贴纸风格", load_taxonomy())
    assert parsed["l2"] == "水果店", parsed
    items = db.list_items({"l2": "水果店"}, limit=5)
    s = summarize_recommendations(items)
    assert s["editing_technique"] and s["voice_tone"] and s["subtitle_style"] and s["sticker_style"]
    print("AI 检索兜底通过：", s)
    print("全部测试通过")

def test_main():
    """pytest 能收集到的入口：直接复用上面现成的 main()，原有的所有断言和覆盖面一字不改，
    只是加这层薄壳，让 pytest tests/ 能发现它（见 P0-P3 强化方案第 6 项的约定）。"""
    main()


if __name__ == "__main__":
    main()
