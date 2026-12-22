"""种子示例：生成 3 条水果店视频剪辑素材（用 ffmpeg 生成 6 秒测试视频再入库，抽 3 帧）。
用法：先启动服务也行，不启动也行——本脚本直接调 ingest，不依赖服务。
  python scripts/seed_demo.py
"""
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.ingest import ingest_file  # noqa: E402

DEMOS = [
    {"title": "水果店砂糖橘快剪", "l1": "实拍剪辑", "l2": "水果店", "l3": "写实",
     "prompt": "水果店砂糖橘特写快剪，新鲜多汁，暖光，9:16竖屏，适合抖音团购",
     "keywords": "水果店,砂糖橘,快剪,抖音,团购", "tags": "水果,快剪",
     "editing_technique": "快剪卡点", "voice_tone": "温柔女声",
     "subtitle_style": "大字字幕", "sticker_style": "可爱贴纸",
     "source_url": "https://example.com/fruit-1", "author": "示例作者", "platform": "示例"},
    {"title": "赣南脐橙开箱慢镜头", "l1": "实拍剪辑", "l2": "水果店", "l3": "写实",
     "prompt": "赣南脐橙切开慢镜头，果肉饱满，汁水飞溅，自然光，适合水果店宣传",
     "keywords": "水果店,脐橙,慢镜头,开箱", "tags": "水果,慢镜头",
     "editing_technique": "慢镜头", "voice_tone": "深沉男声",
     "subtitle_style": "大字字幕", "sticker_style": "简约线条",
     "source_url": "https://example.com/fruit-2", "author": "示例作者", "platform": "示例"},
    {"title": "柚子一镜到底逛店", "l1": "实拍剪辑", "l2": "水果店", "l3": "剧情短剧",
     "prompt": "水果店一镜到底，顾客挑柚子，老板热情介绍，温馨生活感，9:16竖屏",
     "keywords": "水果店,柚子,一镜到底,逛店", "tags": "水果,一镜到底",
     "editing_technique": "一镜到底", "voice_tone": "温柔女声",
     "subtitle_style": "描边字幕", "sticker_style": "可爱贴纸",
     "source_url": "https://example.com/fruit-3", "author": "示例作者", "platform": "示例"},
]

def main():
    for i, meta in enumerate(DEMOS):
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp4") as tmp:
            tmp_path = Path(tmp.name)
        color = ["orange", "gold", "green"][i % 3]
        try:
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=30:duration=6",
                            "-vf", f"hue=h=20,drawbox=x=0:y=0:w=1280:h=720:color={color}@0.3:t=fill",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(tmp_path)],
                           capture_output=True, check=True)
            item = ingest_file(tmp_path, filename=f"fruit-{i+1}.mp4", meta={**meta, "source_kind": "real_shot"}, is_temp=True)
        finally:
            tmp_path.unlink(missing_ok=True)
        print(f"已种：{item['id']} {item['title']} -> {item['rel_path']}")
    print("种子完成：3 条水果店视频素材")

if __name__ == "__main__":
    main()
