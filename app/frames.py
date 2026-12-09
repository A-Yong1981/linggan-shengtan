"""视频帧：ffprobe 读时长，ffmpeg 在 5%、50%、95% 各抽 1 帧（720p JPG）。"""
import json
import subprocess
from pathlib import Path

def get_duration(video_path: Path) -> float:
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration",
           "-of", "json", str(video_path)]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    data = json.loads(out.stdout or "{}")
    return float(data.get("format", {}).get("duration") or 0)

def extract_frames(video_path: Path, out_dir: Path) -> dict:
    """返回 {frame_start, frame_middle, frame_end, duration}，路径为绝对路径字符串。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    duration = get_duration(video_path)
    if duration <= 0:
        duration = 6.0
    points = {
        "frame_start": max(0.1, duration * 0.05),
        "frame_middle": duration * 0.50,
        "frame_end": max(0.1, duration * 0.95),
    }
    result = {"duration": round(duration, 2)}
    for key, sec in points.items():
        out_file = out_dir / f"{key.replace('frame_', '')}.jpg"
        # 720p：高 720，等比缩放；-ss 在 -i 前，快进定位
        cmd = ["ffmpeg", "-y", "-ss", str(round(sec, 3)), "-i", str(video_path),
               "-frames:v", "1", "-vf", "scale=-2:720", "-q:v", "2", str(out_file)]
        subprocess.run(cmd, capture_output=True, timeout=120, check=True)
        result[key] = str(out_file)
    return result
