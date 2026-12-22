"""视频帧：ffprobe 读时长，ffmpeg 在 5%、50%、95% 各抽 1 帧（720p JPG）。
ffmpeg/ffprobe 查找顺序：PATH → 程序目录（exe 同目录）→ 项目根目录。"""
import json
import os
import shutil
from pathlib import Path


class FFmpegMissing(RuntimeError):
    pass


def _find_bin(name: str) -> str:
    env = os.environ.get(f"LINGGAN_{name.upper()}", "").strip()
    if env and Path(env).is_file():
        return env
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
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        data = json.loads(out.stdout or "{}")
        return float(data.get("format", {}).get("duration") or 0)
    except Exception:
        return 0.0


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
        out_file.unlink(missing_ok=True)
        for try_sec in (sec, max(0.0, sec - 0.5), 0.0):
            cmd = [ffmpeg, "-y", "-ss", str(round(try_sec, 3)), "-i", str(video_path),
                   "-frames:v", "1", "-vf", "scale=-2:720", "-q:v", "2", str(out_file)]
            try:
                subprocess.run(cmd, capture_output=True, timeout=120, check=True)
            except Exception:
                continue
            if out_file.is_file() and out_file.stat().st_size > 0:
                break
        if out_file.is_file() and out_file.stat().st_size > 0:
            result[key] = str(out_file)
    return result


def _scene_times(video_path: Path, threshold: float = 0.30, timeout: int = 180) -> list[float]:
    """用 ffmpeg 场景检测找镜头切换点（秒）。失败返回空列表。"""
    import re
    import subprocess
    cmd = [_find_bin("ffmpeg"), "-hide_banner", "-nostats", "-i", str(video_path),
           "-vf", f"scale=320:-2,format=rgb24,select='gt(scene,{threshold})',showinfo", "-an", "-f", "null", "-"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
    except Exception:
        return []
    return [float(m.group(1)) for m in re.finditer(r"pts_time:([0-9.]+)", p.stderr or "")]


def keyframe_budget(duration: float) -> int:
    """关键帧张数：约每 10 秒一张，最少 6 张、最多 30 张（105 秒≈10 张，238 秒≈24 张，401 秒=30 张）。"""
    try:
        d = float(duration or 0)
    except Exception:
        d = 0
    return max(6, min(30, int(round(d / 10))))


def extract_keyframes(video_path: Path, out_dir: Path, duration: float = 0, min_n: int = 6, max_n: int = 12) -> list[dict]:
    """按镜头切换多抽关键帧（让智能体看清镜头节奏、字幕和贴纸出现的时间）。

    镜头切换点 + 均匀补点，相邻 0.8 秒内优先保留真实切镜点，最多 max_n 张，480p JPG，文件名 kf_01.jpg…
    返回 [{"t": 秒, "path": 绝对路径, "kind": "scene" | "uniform"}]，按时间排序。
    """
    import subprocess
    out_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg = _find_bin("ffmpeg")
    dur = duration or get_duration(video_path) or 6.0
    scenes = [t for t in _scene_times(video_path) if 0.2 < t < dur - 0.2]
    picked: list[tuple[float, str]] = []
    for t in sorted(scenes):
        if not picked or t - picked[-1][0] >= 0.8:
            picked.append((t, "scene"))
    fillers: list[float] = [0.3]
    for t in fillers:
        if 0.0 <= t <= dur and all(abs(t - pt) >= 0.8 for pt, _ in picked):
            picked.append((t, "uniform"))
    picked.sort(key=lambda x: x[0])
    while len(picked) < min_n:
        bounds = [0.0] + [pt for pt, _ in picked] + [dur]
        best_gap, best_mid = 0.0, 0.0
        for a, b in zip(bounds, bounds[1:]):
            gap = b - a
            if gap > best_gap:
                best_gap, best_mid = gap, (a + b) / 2.0
        if best_gap < 0.8 or any(abs(best_mid - pt) < 0.4 for pt, _ in picked):
            break
        picked.append((best_mid, "uniform"))
        picked.sort(key=lambda x: x[0])
    if len(picked) > max_n:   # 太多：均匀挑 max_n 个，首尾保留
        idx = sorted({round(i * (len(picked) - 1) / (max_n - 1)) for i in range(max_n)})
        picked = [picked[i] for i in idx]
    for old in out_dir.glob("kf_*.jpg"):
        old.unlink(missing_ok=True)
    out = []
    for i, (t, kind) in enumerate(picked, 1):
        f = out_dir / f"kf_{i:02d}.jpg"
        cmd = [ffmpeg, "-y", "-ss", str(round(t, 3)), "-i", str(video_path), "-frames:v", "1",
               "-vf", "scale=-2:480", "-q:v", "4", str(f)]
        try:
            subprocess.run(cmd, capture_output=True, timeout=60, check=True)
        except Exception:
            continue
        if f.is_file():
            out.append({"t": round(t, 2), "path": str(f), "kind": kind})
    return out


def extract_audio_wav(video_path: Path, out_file: Path, max_seconds: int = 600) -> bool:
    """抽 16k 单声道 WAV 给语音转写用（用完由调用方删除）。没有音轨返回 False。"""
    import subprocess
    cmd = [_find_bin("ffmpeg"), "-y", "-hide_banner", "-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000",
           "-t", str(max_seconds), "-f", "wav", str(out_file)]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=180)
    except Exception:
        return False
    return p.returncode == 0 and out_file.is_file() and out_file.stat().st_size > 2000
