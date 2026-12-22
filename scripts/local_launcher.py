r"""灵感圣坛 · 本地启动器（Windows 双击 本地启动器.bat 运行）

  1. 正式启动       data\ 素材库，监听 0.0.0.0:8080（局域网 / MCP 可连），自动打开网页
  2. 测试模式       独立的 data-test\，端口 8090，绝不碰正式素材；只复制 AI / 向量 / 解析配置
  3. 测试模式+OTP   同上，但模拟 NAS：客户展厅直接打开，进创作者工作台只验 OTP（可本机扫码绑定）
  4. 跑全部自动测试 tests\test_*.py，结果写到 logs\
  5. 环境与连通性自检 依赖 / ffmpeg / yt-dlp / 向量服务 / Cobalt（自动读取配置，无硬编码私网 IP）
  6. 停止服务（8080 / 8090）
  7. 清空测试数据（只删 data-test\）
  8. GitHub 同步（立即同步 / 定时自动同步 / 安全体检）
不打印任何密钥。
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
DATA = ROOT / "data"
TEST_DATA = ROOT / "data-test"
LOGS = ROOT / "logs"
CONFIG = ROOT / "linggan.config.json"
PORT_MAIN, PORT_TEST = 8080, 8090
CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)


def say(s: str = "") -> None:
    print(s, flush=True)


def load_cfg() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def lan_ips() -> list[str]:
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    return [i for i in ips if not i.startswith("127.")]


def http(url: str, body: dict | None = None, timeout: float = 8):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        try:
            return r.status, json.loads(raw)
        except Exception:
            return r.status, raw[:200].decode("utf-8", "replace")


def find_bin(name: str) -> str:
    hit = shutil.which(name)
    if hit:
        return hit
    for d in (ROOT, ROOT / "bin", ROOT / "dist"):
        for cand in (d / f"{name}.exe", d / name):
            if cand.is_file():
                return str(cand)
    return ""


# ---------------------------------------------------------------- 进程管理
def pids_on_port(port: int) -> list[int]:
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, errors="replace").stdout
    except Exception:
        return []
    pids = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[2] in ("0.0.0.0:0", "[::]:0") and parts[-1].isdigit():
            pids.add(int(parts[-1]))
    pids.discard(0)
    return sorted(pids)


def image_of(pid: int) -> str:
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace").stdout
        m = re.match(r'"([^"]+)"', out.strip())
        return m.group(1) if m else ""
    except Exception:
        return ""


def stop_port(port: int, quiet: bool = False) -> None:
    pids = pids_on_port(port)
    if not pids:
        if not quiet:
            say(f"  端口 {port} 没有服务在运行")
        return
    for pid in pids:
        img = image_of(pid)
        ours = "python" in img.lower() or "灵感圣坛" in img or "uvicorn" in img.lower()
        if not ours:
            if input(f"  端口 {port} 被 {img or '未知程序'}（PID {pid}）占用，不像灵感圣坛，仍要结束它吗？(y/N)：").strip().lower() != "y":
                continue
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        say(f"  ✓ 已停止 {img or 'PID'}（PID {pid}，端口 {port}）")
    time.sleep(1)


def start(port: int, data_dir: Path, test: bool, otp: bool = False) -> None:
    stop_port(port, quiet=True)
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["LINGGAN_DATA_DIR"] = str(data_dir)
    env["LINGGAN_AUTH_MODE"] = "otp" if otp else "none"
    if test:
        data_dir.mkdir(parents=True, exist_ok=True)
        cfg_path = data_dir / "linggan.config.json"
        if not cfg_path.exists():
            src = load_cfg()
            safe = {k: src[k] for k in ("ai", "vector", "resolver") if isinstance(src.get(k), dict)}
            cfg_path.write_text(json.dumps(safe, ensure_ascii=False, indent=2), encoding="utf-8")
        env["LINGGAN_CONFIG_FILE"] = str(cfg_path)
        env["LINGGAN_NO_MINIMIZE"] = "1"
    else:
        env.pop("LINGGAN_CONFIG_FILE", None)
    args = [PY, "-m", "app.main", "--host", "0.0.0.0", "--port", str(port), "--data-dir", str(data_dir), "--open-browser"]
    if test:
        args.append("--no-minimize")
    subprocess.Popen(args, cwd=str(ROOT), env=env, creationflags=CREATE_NEW_CONSOLE)
    say("  启动中（新窗口）…")
    for _ in range(40):
        try:
            code, d = http(f"http://127.0.0.1:{port}/health", timeout=1.5)
            if code == 200:
                say(f"  ✓ 已启动：素材 {d.get('count', '?')} 条，登录模式 {d.get('auth_mode', '?')}")
                say(f"    本机    http://127.0.0.1:{port}")
                for ip in lan_ips():
                    say(f"    局域网  http://{ip}:{port}    MCP：http://{ip}:{port}/mcp")
                if otp:
                    say("    OTP 模拟：客户展厅直接打开；点「🛠️ 创作者工作台」→ 首次在本机扫码绑定 → 以后只输 OTP")
                if test:
                    say(f"    测试数据目录：{data_dir}（随便折腾，菜单 7 可清空）")
                return
        except Exception:
            time.sleep(0.5)
    say("  ✗ 20 秒内没启动成功，请看新弹出窗口里的报错（常见：依赖没装，先跑菜单 5 自检）")


# ---------------------------------------------------------------- 自动测试
def run_tests() -> None:
    LOGS.mkdir(exist_ok=True)
    log = LOGS / f"tests-{time.strftime('%Y%m%d-%H%M%S')}.log"
    files = sorted((ROOT / "tests").glob("test_*.py"))
    has_ffmpeg = bool(find_bin("ffmpeg"))
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    for k in ("LINGGAN_DATA_DIR", "LINGGAN_CONFIG_FILE", "LINGGAN_AUTH_MODE"):
        env.pop(k, None)
    results = []
    with open(log, "w", encoding="utf-8") as lf:
        for f in files:
            if f.name == "test_video_pipeline.py" and not has_ffmpeg:
                results.append((f.name, "跳过", "没找到 ffmpeg"))
                say(f"  ⏭ {f.name}：跳过（没找到 ffmpeg）")
                continue
            say(f"  ▶ {f.name} …")
            t0 = time.time()
            try:
                p = subprocess.run([PY, "-m", "pytest", str(f), "-q"], cwd=str(ROOT), env=env, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=600)
                ok, out = p.returncode == 0, (p.stdout or "") + (p.stderr or "")
            except subprocess.TimeoutExpired:
                ok, out = False, "超时（>600 秒）"
            lf.write(f"===== {f.name} {'PASS' if ok else 'FAIL'} {time.time() - t0:.1f}s\n{out}\n")
            passed = len(re.findall(r"通过|PASS|OK", out))
            results.append((f.name, "通过" if ok else "失败", f"{time.time() - t0:.0f}s"))
            if ok:
                say(f"    ✓ 通过（{time.time() - t0:.0f}s，{passed} 组）")
            else:
                say("    ✗ 失败，最后几行：")
                for line in out.strip().splitlines()[-12:]:
                    say("      " + line[-200:])
    bad = [r for r in results if r[1] == "失败"]
    say(f"\n  汇总：{len(results) - len(bad)} / {len(results)} 个测试文件未失败。完整日志：{log}")


# ---------------------------------------------------------------- 自检
def _vec_info(obj) -> str:
    if isinstance(obj, dict):
        keys = list(obj.keys())
        for k in ("data", "embeddings", "vectors", "embedding", "vector", "result", "results"):
            v = obj.get(k)
            if isinstance(v, list) and v:
                first = v[0]
                if isinstance(first, dict):
                    emb = first.get("embedding") or first.get("vector") or []
                    return f"字段 {k}[].{'embedding' if 'embedding' in first else list(first.keys())}，{len(emb)} 维"
                if isinstance(first, list):
                    return f"字段 {k}（二维数组），{len(first)} 维"
                if isinstance(first, (int, float)):
                    return f"字段 {k}（一维数组），{len(v)} 维"
        return f"没认出向量字段，顶层字段 {keys}"
    if isinstance(obj, list):
        return f"直接返回数组，长度 {len(obj)}"
    return f"非 JSON：{str(obj)[:80]}"


def selfcheck() -> None:
    say(f"  Python：{sys.version.split()[0]}（{PY}）")
    missing = []
    for mod, pkg in (("fastapi", "fastapi"), ("uvicorn", "uvicorn"), ("requests", "requests"), ("PIL", "Pillow"),
                     ("multipart", "python-multipart"), ("qrcode", "qrcode")):
        try:
            __import__(mod)
        except Exception:
            missing.append(pkg)
    say("  核心依赖：" + ("✓ 齐全" if not missing else "✗ 缺 " + ", ".join(missing)))
    if missing and input("  现在安装 requirements.txt 吗？(Y/n)：").strip().lower() != "n":
        subprocess.call([PY, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt"), "-i", "https://mirrors.aliyun.com/pypi/simple/"])
    say("  ffmpeg：" + (find_bin("ffmpeg") or "✗ 没找到（视频抽帧需要，装好放 PATH 或项目目录）"))
    ytdlp_bin = find_bin("yt-dlp")
    if not ytdlp_bin:
        try:
            __import__("yt_dlp")
            ytdlp_bin = "python -m yt_dlp（Python 模块）"
        except Exception:
            ytdlp_bin = ""
    say("  yt-dlp：" + (ytdlp_bin or "✗ 没找到（建议放 yt-dlp.exe 到项目目录或 pip install yt-dlp）"))

    cfg = load_cfg()
    vec = cfg.get("vector") or {}
    text_url = (vec.get("text_url") or os.environ.get("LINGGAN_TEXT_EMBED_URL", "")).strip()
    model = (vec.get("text_model") or os.environ.get("LINGGAN_TEXT_EMBED_MODEL", "") or "bge-small-zh-v1.5").strip()
    clip = (vec.get("clip_url") or os.environ.get("LINGGAN_CLIP_URL", "")).strip().rstrip("/")
    cobalt = ((cfg.get("resolver") or {}).get("cobalt_api_url") or os.environ.get("COBALT_API_URL", "")).strip().rstrip("/")

    def check(name, fn):
        try:
            say(f"  {name}：✓ {fn()}")
        except Exception as e:
            say(f"  {name}：✗ {type(e).__name__}: {str(e)[:160]}")

    if text_url:
        check(f"文本向量 {text_url}", lambda: _vec_info(http(text_url, {"model": model, "input": "测试"})[1]))
    else:
        say("  文本向量：未配置（当前走本地 n-gram 零依赖向量，可在设置 → 向量模型填写）")

    if clip:
        check(f"图文向量 health {clip}/health", lambda: str(http(f"{clip}/health")[1])[:160])
        check("图文向量 /embed/text", lambda: _vec_info(http(f"{clip}/embed/text", {"text": "一只猫"})[1]))

        def img():
            from PIL import Image
            b = io.BytesIO()
            Image.new("RGB", (64, 64), (240, 160, 30)).save(b, "PNG")
            return _vec_info(http(f"{clip}/embed/image", {"image_base64": base64.b64encode(b.getvalue()).decode()}, timeout=30)[1])

        check("图文向量 /embed/image", img)
    else:
        say("  图文向量（CLIP）：未配置（可选，配置后开启以图搜图与相似画面）")

    if cobalt:
        def cob():
            try:
                code, d = http(cobalt + "/", timeout=6)
                return f"HTTP {code} {str(d)[:100]}"
            except urllib.error.HTTPError as e:
                return f"可达（HTTP {e.code}）"
        check(f"Cobalt {cobalt}", cob)
    else:
        say("  Cobalt 解析服务：未配置（可选，可在设置 → 平台视频解析链路填写）")


# ---------------------------------------------------------------- 菜单
def main() -> None:
    os.chdir(ROOT)
    while True:
        say("\n" + "=" * 58)
        say("  灵感圣坛 · 本地启动器")
        say("=" * 58)
        say(f"  1. 正式启动           data\\ 素材库，端口 {PORT_MAIN}，局域网可访问")
        say(f"  2. 测试模式启动       独立 data-test\\，端口 {PORT_TEST}，不碰正式素材")
        say(f"  3. 测试模式 + 模拟 OTP 体验 NAS：展厅免登录，工作台只验 OTP")
        say("  4. 跑全部自动测试")
        say("  5. 环境与连通性自检（依赖 / ffmpeg / yt-dlp / 向量 / Cobalt）")
        say(f"  6. 停止服务（{PORT_MAIN} / {PORT_TEST}）")
        say("  7. 清空测试数据（只删 data-test\\）")
        say("  8. GitHub 同步（立即同步 / 定时自动同步 / 安全体检）")
        say("  0. 退出")
        c = input("请选择：").strip()
        if c == "1":
            start(PORT_MAIN, DATA, test=False)
        elif c == "2":
            start(PORT_TEST, TEST_DATA, test=True)
        elif c == "3":
            start(PORT_TEST, TEST_DATA, test=True, otp=True)
        elif c == "4":
            run_tests()
        elif c == "5":
            selfcheck()
        elif c == "6":
            stop_port(PORT_MAIN)
            stop_port(PORT_TEST)
        elif c == "7":
            stop_port(PORT_TEST, quiet=True)
            if TEST_DATA.exists() and input(f"  确认删除 {TEST_DATA} ？(y/N)：").strip().lower() == "y":
                shutil.rmtree(TEST_DATA, ignore_errors=True)
                say("  ✓ 测试数据已清空（正式 data\\ 没动）")
        elif c == "8":
            subprocess.call([PY, str(ROOT / "scripts" / "git_sync.py")], cwd=str(ROOT))
        elif c in ("0", "q"):
            return


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
