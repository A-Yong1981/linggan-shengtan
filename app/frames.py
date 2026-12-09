"""视频帧：ffprobe 读时长，ffmpeg 在 5%、50%、95% 各抽 1 帧（720p JPG）。
ffmpeg/ffprobe 查找顺序：PATH → 程序目录（exe 同目录）→ 项目根目录。"""
import json
import os
import shutil
from pathlib import Path


class FFmpegMissing(RuntimeError):
    pass


def _find_bin(name: str) -> str:
    hit = shutil.which(name)
    if hit:
        return hit
    try:
        from .config import PROJECT_ROOT
        for d in (PROJECT_ROOT, PROJECT_ROOT / "bin"):
            for cand in (d / f"{name}.exe", d / name):
                if cand.is_file():
                    return str(cand)
    except Exception:
        pass
    env = os.environ.get(f"LINGGAN_{name.upper()}", "").strip()
    if env and Path(env).is_file():
        return env
    raise FFmpegMissing(f"没找到 {name}：请安装 ffmpeg 并加入 PATH，或把 {name}.exe 放到程序目录")


def ffmpeg_available() -> bool:
    try:
        _find_bin("ffmpeg")
        _find_bin("ffprobe")
        return True
    except FFmpegMissing:
        return False


def get_duration(video_path: Path) -> float:
    import subprocess
    cmd = [_find_bin("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "json", str(video_path)]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    data = json.loads(out.stdout or "{}")
    return float(data.get("format", {}).get("duration") or 0)


def extract_frames(video_path: Path, out_dir: Path) -> dict:
    """返回 {frame_start, frame_middle, frame_end, duration}，路径为绝对路径字符串。"""
    import subprocess
    out_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg = _find_bin("ffmpeg")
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
        cmd = [ffmpeg, "-y", "-ss", str(round(sec, 3)), "-i", str(video_path),
               "-frames:v", "1", "-vf", "scale=-2:720", "-q:v", "2", str(out_file)]
        subprocess.run(cmd, capture_output=True, timeout=120, check=True)
        result[key] = str(out_file)
    return result
