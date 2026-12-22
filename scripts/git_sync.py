r"""灵感圣坛 · GitHub 自动同步（v3.4 安全加固版）

用法：
  双击 GitHub同步.bat                       菜单
  python scripts\git_sync.py --once [-m 说明] 同步一次：提交 → 拉取合并 → 推送
  python scripts\git_sync.py --auto          定时任务用：静默同步，日志写 logs\git-sync.log

安全：
  * 提交前自动拦截：配置 / 密钥 / 数据库 / 素材 / 备份 / 日志 / 虚拟环境 / 大文件，
    以及代码里的 API Key、MCP 密钥、代理明文账密 URL、私钥、明文密码。
  * 新增菜单 8：一键体检并清理已被 Git 误追踪的敏感文件（仅移出追踪，不删本地文件）。
"""
from __future__ import annotations

import argparse
import ast
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "logs" / "git-sync.log"
LOCK = ROOT / ".git" / "linggan-sync.lock"
TASK = "LingganShengtan-GitHubSync"
DEFAULT_MINUTES = 30
SETTLE_SECONDS = 120
MAX_FILE_MB = 20
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

BLOCK_PATHS = [re.compile(p, re.I) for p in (
    r"(^|/)linggan\.config\.json$", r"(^|/)auth\.json$", r"(^|/)\.env(\..+)?$", r"\.db$", r"\.sqlite3?$",
    r"(^|/)data(-test)?/", r"(^|/)backups/", r"(^|/)logs/", r"(^|/)relay-config/", r"nas_deploy\.local\.json$",
    r"(^|/)\.venv/", r"(^|/)venv/", r"(^|/)dist/", r"(^|/)build/",
    r"\.(pem|key|p12|pfx|ppk)$", r"(^|/)id_(rsa|ed25519|ecdsa)", r"mcp_audit\.jsonl$", r"cookies?[^/]*\.txt$",
    r"\.(mp4|mov|mkv|avi|flv|zip|7z|rar|tar\.gz|tgz|exe)$",
)]
ALLOW_PATHS = [re.compile(p, re.I) for p in (r"(^|/)\.env\.example$",)]
SECRET_PATTERNS = [
    ("MCP 密钥", re.compile(r"lg_mcp_[A-Za-z0-9_\-]{16,}")),
    ("OpenAI / DeepSeek 类 API Key", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("Google API Key", re.compile(r"AIza[0-9A-Za-z_\-]{30,}")),
    ("GitHub 令牌", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}")),
    ("私钥", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("密码哈希", re.compile(r"pbkdf2_sha256\$[0-9a-f]{8,}\$")),
    ("Cloudflare 隧道令牌", re.compile(r"eyJhIjoi[A-Za-z0-9+/=]{40,}")),
    ("代理/URL 明文账号密码", re.compile(r"(?:socks5h?|https?)://[^/\s:@]+:[^/\s@]+@")),
]
PASSWORD_RE = re.compile(r"""(?i)\b(password|passwd|pwd|secret|api_key|apikey|access_token)["']?\s*[:=]\s*["']([^"'\s$<{\[][^"'\s]{5,})["']""")

ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="auto")
GIT_BASE = ["-c", "core.quotepath=false", "-c", "i18n.logOutputEncoding=utf-8", "-c", "color.ui=false"]
AUTO = False


def log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    if not AUTO:
        print(msg, flush=True)
    try:
        LOG.parent.mkdir(exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 1_000_000:
            tail = LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-3000:]
            LOG.write_text("\n".join(tail) + "\n", encoding="utf-8")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def yes(q: str, default: bool = False) -> bool:
    if AUTO:
        return default
    v = input(f"{q} ({'Y/n' if default else 'y/N'})：").strip().lower()
    return default if not v else v in ("y", "yes", "是")


def find_git() -> str:
    g = shutil.which("git")
    if g:
        return g
    for c in (r"C:\Program Files\Git\cmd\git.exe", r"C:\Program Files (x86)\Git\cmd\git.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Programs\Git\cmd\git.exe")):
        if os.path.isfile(c):
            return c
    return ""


GIT = find_git()


class R:
    def __init__(self, code: int, out: str):
        self.code, self.out = code, out

    @property
    def ok(self) -> bool:
        return self.code == 0


def git(*args: str, timeout: int = 300) -> R:
    try:
        p = subprocess.run([GIT, *GIT_BASE, *args], cwd=str(ROOT), env=ENV, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, creationflags=CREATE_NO_WINDOW)
        return R(p.returncode, ((p.stdout or "") + (p.stderr or "")).strip())
    except subprocess.TimeoutExpired:
        return R(124, f"git {' '.join(args[:2])} 超时（>{timeout} 秒），可能是网络问题")


def mask(text: str) -> str:
    return re.sub(r"((?:socks5h?|https?)://)[^@/\s]+@", r"\1***@", text)


def auth_hint(out: str) -> str:
    o = out.lower()
    if any(k in o for k in ("authentication", "could not read username", "403", "permission", "denied", "terminal prompts disabled")):
        return (" → GitHub 登录失效或没有权限：在菜单里选 1 手动同步一次，会弹出浏览器让你登录 GitHub（登录一次后定时同步就能用）。\n"
                "   确认登录的账号对仓库有写权限。")
    if any(k in o for k in ("could not resolve", "timed out", "unable to access", "connection", "超时")):
        return " → 连不上 GitHub：检查网络 / 代理（可以 git config --global http.proxy http://127.0.0.1:端口）。"
    if "default branch" in o or "src refspec" in o:
        return " → 远程默认分支名不一致：到 GitHub 仓库 Settings → General → Default branch 改成 main 后重试。"
    return ""


def staged_files() -> list[str]:
    r = git("diff", "--cached", "--name-only", "--diff-filter=ACMR")
    return [x.strip() for x in r.out.splitlines() if x.strip()] if r.ok else []


def staged_all() -> list[str]:
    r = git("diff", "--cached", "--name-only")
    return [x.strip() for x in r.out.splitlines() if x.strip()] if r.ok else []


def check_paths(files: list[str]) -> list[tuple[str, int, str]]:
    hits = []
    for f in files:
        if any(a.search(f) for a in ALLOW_PATHS):
            continue
        if any(b.search(f) for b in BLOCK_PATHS):
            hits.append((f, 0, "不该上传的文件类型（配置 / 数据 / 密钥 / 虚拟环境 / 备份）"))
            continue
        p = ROOT / f
        try:
            if p.is_file() and p.stat().st_size > MAX_FILE_MB * 1024 * 1024:
                hits.append((f, 0, f"文件超过 {MAX_FILE_MB} MB"))
        except OSError:
            pass
    return hits


def scan_diff() -> list[tuple[str, int, str]]:
    r = git("diff", "--cached", "-U0", "--no-color", "--no-ext-diff", "--diff-filter=ACMR")
    hits, cur, ln = [], None, 0
    for line in r.out.splitlines():
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else None
            continue
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            ln = int(m.group(1)) if m else 0
            continue
        if cur and line.startswith("+"):
            text = line[1:]
            for name, pat in SECRET_PATTERNS:
                if pat.search(text):
                    hits.append((cur, ln, name))
            if not cur.startswith("tests/") and not cur.lower().endswith((".md", ".example")):
                m = PASSWORD_RE.search(text)
                if m:
                    hits.append((cur, ln, f"疑似明文密码 / 令牌（{m.group(1)}）"))
            ln += 1
    return hits


def bad_python(files: list[str]) -> list[str]:
    bad = []
    for f in files:
        if f.endswith(".py") and (ROOT / f).is_file():
            try:
                ast.parse((ROOT / f).read_text(encoding="utf-8"))
            except Exception as e:
                bad.append(f"{f}：{type(e).__name__} 第 {getattr(e, 'lineno', '?')} 行")
    return bad


def still_editing() -> list[str]:
    r = git("status", "--porcelain", "-uall")
    now, busy = time.time(), []
    for line in r.out.splitlines():
        path = line[3:].split(" -> ")[-1].strip().strip('"')
        p = ROOT / path
        try:
            if p.is_file() and now - p.stat().st_mtime < SETTLE_SECONDS:
                busy.append(path)
        except OSError:
            pass
    return busy


def security_audit() -> None:
    """菜单 8：检查敏感文件/虚拟环境是否已被 Git 误追踪，支持一键移出索引。"""
    if not preflight():
        return
    r = git("ls-files")
    if not r.ok:
        log("✗ 无法读取 Git 追踪列表")
        return
    tracked = [x.strip() for x in r.out.splitlines() if x.strip()]
    bad = check_paths(tracked)
    if not bad:
        print("✓ 安全体检通过：没有任何敏感配置、密钥、数据库或虚拟环境被 Git 追踪。")
        return
    print(f"⚠ 发现 {len(bad)} 个不该被 Git 追踪的文件（仅显示路径）：")
    for f, _, reason in bad[:40]:
        print(f"  - {f}  ({reason})")
    if yes("把这些文件从 Git 索引移出（本地文件保留不动），并生成一次清理提交", True):
        for f, _, _ in bad:
            git("rm", "--cached", "-q", "--", f)
        print("✓ 已移出 Git 追踪。请执行一次同步（菜单 1）以更新远程仓库。")


def preflight() -> str:
    if not GIT:
        log("✗ 没找到 git。请安装 Git for Windows：https://git-scm.com/download/win（装完重新打开窗口）")
        return ""
    if not (ROOT / ".git").is_dir():
        log("✗ 这个目录还不是 Git 仓库。先在菜单 7 设置 GitHub 仓库地址。")
        return ""
    g = ROOT / ".git"
    if (g / "rebase-merge").exists() or (g / "rebase-apply").exists() or (g / "MERGE_HEAD").exists():
        log("✗ 上一次的合并还没完成（有冲突）。先用 菜单 3 查看状态，处理完或执行 git rebase --abort 后再同步。")
        return ""
    branch = git("rev-parse", "--abbrev-ref", "HEAD").out.strip()
    if not branch or branch == "HEAD":
        log("✗ 当前不在任何分支上（detached HEAD），请先 git checkout main")
        return ""
    if "origin" not in git("remote").out.split():
        log("✗ 还没有设置 GitHub 仓库地址，先用菜单 7 设置")
        return ""
    if not git("config", "user.name").out.strip() or not git("config", "user.email").out.strip():
        if AUTO:
            log("✗ 没设置 Git 提交者名字和邮箱，先手动同步一次（菜单 1）完成设置")
            return ""
        name = input("第一次使用：提交者名字（如 A-Yong1981）：").strip() or "linggan"
        email = input("提交者邮箱（GitHub 账号邮箱，或 用户名@users.noreply.github.com）：").strip() or f"{name}@users.noreply.github.com"
        git("config", "user.name", name)
        git("config", "user.email", email)
    return branch


def commit_local(message: str) -> int | None:
    if AUTO:
        busy = still_editing()
        if busy:
            log(f"… {len(busy)} 个文件 {SETTLE_SECONDS // 60} 分钟内还在改（如 {busy[0]}），这轮先不提交")
            return 0
    git("add", "-A")
    files = staged_all()
    if not files:
        return 0
    problems = check_paths(staged_files() or files) + scan_diff()
    if problems:
        log(f"⚠ 发现 {len(problems)} 处可能泄密 / 不该上传的内容（只列位置，不显示内容）：")
        for f, ln, kind in problems[:30]:
            log(f"  - {f}{':' + str(ln) if ln else ''} {kind}")
        if AUTO or not yes("把这些文件移出本次提交（文件本身不动），其余照常提交", True):
            git("reset", "-q")
            log("✗ 已取消本次提交，什么都没上传。处理好后再同步（或把文件加进 .gitignore）。")
            return None
        for f in sorted({p[0] for p in problems}):
            git("reset", "-q", "--", f)
        files = staged_all()
        if not files:
            log("  移除后没有可提交的文件")
            return 0
    bad = bad_python(files)
    if bad:
        log("⚠ 这些 Python 文件有语法错误：")
        for b in bad:
            log("  - " + b)
        if AUTO or not yes("仍然提交", False):
            git("reset", "-q")
            log("✗ 已取消本次提交（避免把跑不起来的代码推上去）")
            return None
    msg = message.strip() or f"{'自动' if AUTO else '手动'}同步 {time.strftime('%Y-%m-%d %H:%M')} · {len(files)} 个文件"
    r = git("commit", "-q", "-m", msg)
    if not r.ok:
        log("✗ 提交失败：" + mask(r.out)[-600:])
        return None
    log(f"✓ 已提交 {len(files)} 个文件：{msg}")
    return len(files)


def pull(branch: str) -> bool:
    r = git("fetch", "origin", timeout=180)
    if not r.ok:
        log("✗ 拉取 GitHub 失败：" + mask(r.out)[-400:])
        h = auth_hint(r.out)
        if h:
            log(h)
        return False
    if not git("rev-parse", "--verify", "-q", f"origin/{branch}").ok:
        return True
    behind = int((git("rev-list", "--count", f"HEAD..origin/{branch}").out or "0").strip() or 0)
    if behind == 0:
        return True
    log(f"↓ GitHub 上有 {behind} 个新提交，合并中…")
    r = git("pull", "--rebase", "--autostash", "origin", branch, timeout=300)
    if not r.ok:
        conflicts = git("diff", "--name-only", "--diff-filter=U").out.splitlines()
        git("rebase", "--abort")
        log("✗ 和 GitHub 上的改动冲突，已撤回到同步前的状态（本地代码没丢）。冲突文件：")
        for c in conflicts[:20]:
            log("  - " + c)
        log(" → 需要手动合并：用 VS Code 打开项目，执行 git pull --rebase 按提示解决冲突。")
        return False
    log("✓ 已合并 GitHub 上的更新")
    return True


def push(branch: str) -> bool:
    has_remote = git("rev-parse", "--verify", "-q", f"origin/{branch}").ok
    ahead = int((git("rev-list", "--count", f"origin/{branch}..HEAD").out or "0").strip() or 0) if has_remote else 1
    if ahead == 0:
        log("✓ 已是最新，无需推送")
        return True
    r = git("push", "-u", "origin", branch, timeout=300)
    if not r.ok:
        log("✗ 推送失败：" + mask(r.out)[-500:])
        h = auth_hint(r.out)
        if h:
            log(h)
        return False
    url = mask(git("remote", "get-url", "origin").out.strip())
    log(f"↑ 已推送 {ahead if has_remote else '全部'} 个提交到 {url}（{branch}）")
    return True


def sync(message: str = "") -> bool:
    branch = preflight()
    if not branch:
        return False
    try:
        if LOCK.exists() and time.time() - LOCK.stat().st_mtime < 900:
            log("… 另一次同步正在进行，跳过")
            return False
        LOCK.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass
    try:
        if commit_local(message) is None:
            return False
        if not pull(branch):
            return False
        return push(branch)
    finally:
        try:
            LOCK.unlink()
        except OSError:
            pass


def pull_only() -> None:
    branch = preflight()
    if branch and pull(branch):
        log("✓ 本地已是 GitHub 上的最新代码")


def status() -> None:
    if not preflight():
        return
    url = mask(git("remote", "get-url", "origin").out.strip())
    print(f"仓库：{url}")
    git("fetch", "origin", timeout=60)
    print(git("status", "-sb").out or "(干净)")
    print("\n最近 5 次提交：")
    print(git("log", "--oneline", "-5", "--date=short", "--format=%h %ad %s").out)
    print("\n定时自动同步：" + task_state())


def _pythonw() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def task_state() -> str:
    if sys.platform != "win32":
        return "仅 Windows 支持 schtasks"
    r = subprocess.run(["schtasks", "/Query", "/TN", TASK, "/FO", "LIST"], capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        return "未开启"
    nxt = next((l.split(":", 1)[1].strip() for l in r.stdout.splitlines() if "下次运行" in l or "Next Run" in l), "")
    return "已开启" + (f"（下次运行 {nxt}）" if nxt else "")


def schedule_on() -> None:
    if sys.platform != "win32":
        print("✗ 定时自动同步仅支持 Windows（macOS/Linux 请使用 cron / launchd）")
        return
    v = input(f"每隔多少分钟同步一次 [{DEFAULT_MINUTES}]：").strip()
    minutes = int(v) if v.isdigit() and 5 <= int(v) <= 1440 else DEFAULT_MINUTES
    tr = f'"{_pythonw()}" "{Path(__file__).resolve()}" --auto'
    r = subprocess.run(["schtasks", "/Create", "/F", "/SC", "MINUTE", "/MO", str(minutes), "/TN", TASK, "/TR", tr],
                       capture_output=True, text=True, errors="replace")
    if r.returncode == 0:
        print(f"✓ 已开启：每 {minutes} 分钟自动同步一次（只在你登录电脑时运行，后台静默，日志 logs\\git-sync.log）")
        print("  提示：先用菜单 1 手动同步成功一次，确保 GitHub 已登录，定时同步才推得上去。")
    else:
        print("✗ 创建定时任务失败：" + (r.stdout + r.stderr).strip()[-300:])


def schedule_off() -> None:
    if sys.platform != "win32":
        print("✗ 仅 Windows 支持 schtasks")
        return
    r = subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK], capture_output=True, text=True, errors="replace")
    print("✓ 已关闭定时自动同步" if r.returncode == 0 else "定时自动同步本来就没开")


def set_remote() -> None:
    if not GIT:
        preflight()
        return
    if not (ROOT / ".git").is_dir():
        git("init", "-b", "main")
    cur = mask(git("remote", "get-url", "origin").out.strip()) if "origin" in git("remote").out.split() else "（未设置）"
    print(f"当前仓库地址：{cur}")
    url = input("新的 GitHub 仓库地址（https://github.com/用户名/仓库.git，回车不改）：").strip()
    if not url:
        return
    if not re.match(r"^(https://github\.com/|git@github\.com:)[\w.\-]+/[\w.\-]+?(\.git)?$", url):
        print("✗ 地址格式不对，示例：https://github.com/A-Yong1981/linggan-shengtan.git")
        return
    if re.search(r"https://[^/]*@", url):
        print("✗ 不要把令牌写进地址里，直接填 https://github.com/... 即可，推送时会弹出登录")
        return
    r = git("remote", "set-url", "origin", url) if cur != "（未设置）" else git("remote", "add", "origin", url)
    print("✓ 已设置" if r.ok else "✗ " + r.out)


def show_log() -> None:
    if LOG.exists():
        print("\n".join(LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]))
    else:
        print("还没有同步日志")


def menu() -> None:
    while True:
        print("\n" + "=" * 54)
        print("  灵感圣坛 · GitHub 同步")
        print("=" * 54)
        print("  1. 立即同步（提交 → 拉取合并 → 推送）")
        print("  2. 只拉取 GitHub 上的更新")
        print("  3. 查看状态（改了什么 / 领先落后 / 最近提交）")
        print(f"  4. 开启定时自动同步（默认每 {DEFAULT_MINUTES} 分钟）")
        print("  5. 关闭定时自动同步")
        print("  6. 查看同步日志")
        print("  7. 设置 / 更换 GitHub 仓库地址")
        print("  8. 安全体检（检查敏感配置/密钥/虚拟环境是否被 Git 追踪）")
        print("  0. 退出")
        c = input("请选择：").strip()
        if c == "1":
            sync(input("提交说明（回车自动生成）：").strip())
        elif c == "2":
            pull_only()
        elif c == "3":
            status()
        elif c == "4":
            schedule_on()
        elif c == "5":
            schedule_off()
        elif c == "6":
            show_log()
        elif c == "7":
            set_remote()
        elif c == "8":
            security_audit()
        elif c in ("0", "q"):
            return


def main() -> None:
    global AUTO
    ap = argparse.ArgumentParser()
    ap.add_argument("--auto", action="store_true", help="定时任务静默模式")
    ap.add_argument("--once", action="store_true", help="同步一次后退出")
    ap.add_argument("-m", "--message", default="", help="提交说明")
    a = ap.parse_args()
    if a.auto:
        AUTO = True
        sys.exit(0 if sync(a.message) else 1)
    if a.once:
        sys.exit(0 if sync(a.message) else 1)
    menu()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
