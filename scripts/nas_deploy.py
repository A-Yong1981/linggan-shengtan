"""灵感圣坛 · NAS 一键更新（Windows 双击 NAS一键更新.bat 运行）

你只需要输入 NAS 的 SSH 登录信息（地址:端口、用户名、密码），其余全自动：
  SSH 登录 → 自动找到 NAS 上的部署目录 → 备份旧代码和旧镜像 → 上传 app / web / requirements.txt / Dockerfile
  → 重建并重启容器 → 健康检查（失败可一键回滚）→ OTP 没绑定就当场扫码绑定。

安全约定：
  * 密码只在内存里用（sudo 也是从 SSH 通道里喂进去），不保存、不打印、不写日志。
  * 只记住 地址/端口/用户名/部署目录 到 scripts/nas_deploy.local.json（已加入 .gitignore）。
  * 绝不动 NAS 上的 data/（素材、数据库、配置、auth.json）、.env、docker-compose.yml（第一次部署除外）。
"""
from __future__ import annotations

import getpass
import hashlib
import io
import json
import os
import shlex
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROFILE = ROOT / "scripts" / "nas_deploy.local.json"
UPLOAD = ["app", "web", "requirements.txt", "Dockerfile", ".dockerignore"]
FIRST_DEPLOY_EXTRA = ["docker-compose.yml", ".env.example"]
CODE_ITEMS = "app web requirements.txt Dockerfile .dockerignore docker-compose.yml .env"
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache"}
SKIP_SUFFIX = {".pyc", ".pyo", ".log"}
MIRRORS = {"APT_MIRROR": "mirrors.aliyun.com", "PIP_MIRROR": "https://mirrors.aliyun.com/pypi/simple/"}
KEEP_BACKUPS = 5


# ---------------------------------------------------------------- 小工具
def say(msg: str = "") -> None:
    print(msg, flush=True)


def step(n: int, total: int, msg: str) -> None:
    say(f"\n[{n}/{total}] {msg}")


def ask(label: str, default: str = "") -> str:
    tip = f" [{default}]" if default else ""
    v = input(f"{label}{tip}：").strip()
    return v or default


def yes(label: str, default: bool = False) -> bool:
    v = input(f"{label} ({'Y/n' if default else 'y/N'})：").strip().lower()
    return default if not v else v in ("y", "yes", "是", "好")


def ensure_paramiko():
    try:
        import paramiko  # noqa: F401
        return paramiko
    except ImportError:
        say("第一次使用：正在安装 SSH 组件 paramiko（只装一次）…")
        for extra in (["-i", "https://mirrors.aliyun.com/pypi/simple/"], []):
            if subprocess.call([sys.executable, "-m", "pip", "install", "paramiko", *extra]) == 0:
                break
        import paramiko
        return paramiko


def load_profile() -> dict:
    try:
        return json.loads(PROFILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_profile(p: dict) -> None:
    safe = {k: p.get(k) for k in ("host", "port", "user", "remote_dir", "service", "use_mirror") if p.get(k) not in (None, "")}
    PROFILE.write_text(json.dumps(safe, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- SSH 封装
class Remote:
    def __init__(self, paramiko, host: str, port: int, user: str, password: str):
        self.password = password
        self.user = user
        self.sudo = False
        self.cli = paramiko.SSHClient()
        self.cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            self.cli.connect(host, port=port, username=user, password=password, timeout=15,
                             banner_timeout=30, auth_timeout=30, allow_agent=False, look_for_keys=False)
        except paramiko.AuthenticationException:
            raise SystemExit("✗ 登录失败：用户名或密码不对（也可能这个账号没开 SSH 权限）。")
        except paramiko.SSHException as e:
            raise SystemExit(f"✗ {host}:{port} 不像 SSH 端口（{e}）。\n"
                             "  这个端口可能是 NAS 网页管理端口。请在 NAS 设置里开启 SSH，然后填 SSH 端口（默认 22，或你在路由器上转发的端口）。")
        except OSError as e:
            raise SystemExit(f"✗ 连不上 {host}:{port}：{e}\n  请确认地址、端口、端口转发是否正确，NAS 是否在线。")
        key = self.cli.get_transport().get_remote_server_key()
        say(f"  ✓ 已登录 {user}@{host}:{port}（主机指纹 {key.get_name()} {key.get_fingerprint().hex()[:16]}…）")

    def run(self, cmd: str, root: bool = False, show: bool = False, check: bool = False, timeout: float | None = None) -> tuple[int, str]:
        use_sudo = root and self.sudo
        full = ("sudo -S -p '' sh -c " + shlex.quote(cmd)) if use_sudo else cmd
        chan = self.cli.get_transport().open_session()
        chan.set_combine_stderr(True)
        if timeout:
            chan.settimeout(timeout)
        chan.exec_command(full)
        if use_sudo:
            chan.sendall((self.password + "\n").encode("utf-8"))
        chan.shutdown_write()
        lines: list[str] = []
        buf = b""
        while True:
            data = chan.recv(65536)
            if not data:
                break
            buf += data
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                s = raw.decode("utf-8", "replace").rstrip("\r")
                lines.append(s)
                if show:
                    say("   │ " + s[-240:])
        if buf:
            s = buf.decode("utf-8", "replace")
            lines.append(s)
            if show:
                say("   │ " + s[-240:])
        code = chan.recv_exit_status()
        out = "\n".join(lines).strip()
        if check and code != 0:
            raise RuntimeError(f"命令失败（退出码 {code}）：{cmd[:120]}\n{out[-2000:]}")
        return code, out

    def put_bytes(self, data: bytes, remote_path: str) -> None:
        try:
            sftp = self.cli.open_sftp()
        except Exception:
            sftp = None
        if sftp is not None:
            try:
                with sftp.open(remote_path, "wb") as f:
                    f.set_pipelined(True)
                    f.write(data)
                return
            except Exception:
                pass
            finally:
                sftp.close()
        # NAS 没开 SFTP 时：直接经 SSH 通道写文件（之后仍做 SHA-256 校验）
        chan = self.cli.get_transport().open_session()
        chan.set_combine_stderr(True)
        chan.exec_command("cat > " + shlex.quote(remote_path))
        for i in range(0, len(data), 32768):
            chan.sendall(data[i:i + 32768])
        chan.shutdown_write()
        while chan.recv(65536):
            pass
        if chan.recv_exit_status() != 0:
            raise RuntimeError("上传失败：NAS 上无法写入 " + remote_path)

    def close(self) -> None:
        try:
            self.cli.close()
        except Exception:
            pass


# ---------------------------------------------------------------- 本地打包
def build_bundle(first_deploy: bool) -> tuple[bytes, int]:
    items = UPLOAD + (FIRST_DEPLOY_EXTRA if first_deploy else [])
    buf = io.BytesIO()
    n = 0
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in items:
            p = ROOT / name
            if not p.exists():
                continue
            paths = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file())
            for f in paths:
                rel = f.relative_to(ROOT)
                if any(part in SKIP_DIRS for part in rel.parts) or f.suffix.lower() in SKIP_SUFFIX:
                    continue
                info = tar.gettarinfo(str(f), arcname=rel.as_posix())
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                info.mode = 0o644
                with open(f, "rb") as fh:
                    tar.addfile(info, fh)
                n += 1
    return buf.getvalue(), n


# ---------------------------------------------------------------- NAS 端探测
class Deploy:
    def __init__(self, r: Remote, prof: dict):
        self.r = r
        self.prof = prof
        self.dir = ""
        self.compose = ""
        self.compose_args = ""
        self.service = prof.get("service") or "app"
        self.container = "linggan-shengtan"
        self.image = ""

    def detect_privilege(self) -> None:
        code, out = self.r.run("id -u")
        if out.strip() == "0":
            say("  ✓ 当前是 root 账号")
            return
        code, out = self.r.run("docker ps -q >/dev/null 2>&1 && echo DOCKER_OK")
        if "DOCKER_OK" in out:
            # Docker 直接可用；部署目录可能属于 root，能 sudo 就顺带用 sudo 做文件操作
            self.r.sudo = True
            code, _ = self.r.run("true", root=True)
            self.r.sudo = code == 0
            say("  ✓ 账号有 Docker 权限" + ("（文件操作走 sudo）" if self.r.sudo else ""))
            return
        self.r.sudo = True
        code, out = self.r.run("docker ps -q >/dev/null && echo DOCKER_OK", root=True)
        if "DOCKER_OK" not in out:
            self.r.sudo = False
            raise SystemExit("✗ 这个账号没有 Docker 权限，用 sudo 也不行：\n   " + out[-400:] +
                             "\n  请换管理员账号，或在 NAS 上把该账号加入 docker 组 / 管理员组。")
        say("  ✓ 已通过 sudo 获得 Docker 权限（密码经 SSH 通道传入，不会显示）")

    def detect_compose(self) -> None:
        for c in ("docker compose", "docker-compose"):
            code, _ = self.r.run(f"{c} version", root=True)
            if code == 0:
                self.compose = c
                say(f"  ✓ 使用 {c}")
                return
        raise SystemExit("✗ NAS 上找不到 docker compose。请在 NAS 应用中心安装 Docker（含 Compose）。")

    def _label(self, key: str) -> str:
        fmt = "{{ index .Config.Labels \"%s\" }}" % key
        code, out = self.r.run(f"docker inspect -f {shlex.quote(fmt)} {shlex.quote(self.container)} 2>/dev/null", root=True)
        out = out.strip()
        return "" if code != 0 or out in ("<no value>", "") else out

    def find_dir(self) -> bool:
        """返回 True 表示已有部署；False 表示第一次部署。"""
        cand = self.prof.get("remote_dir") or ""
        if cand:
            code, _ = self.r.run(f"test -f {shlex.quote(cand)}/docker-compose.yml", root=True)
            if code == 0:
                self.dir = cand
        wd = self._label("com.docker.compose.project.working_dir")
        if wd and not self.dir:
            self.dir = wd
        if self.dir:
            proj = self._label("com.docker.compose.project")
            files = self._label("com.docker.compose.project.config_files")
            svc = self._label("com.docker.compose.service")
            if svc:
                self.service = svc
            if proj:
                self.compose_args += f" -p {shlex.quote(proj)}"
            for f in [x for x in files.split(",") if x.strip()]:
                self.compose_args += f" -f {shlex.quote(f.strip())}"
            say(f"  ✓ 部署目录：{self.dir}（服务 {self.service}）")
            return True
        code, out = self.r.run("find /vol1 /vol2 /vol3 /volume1 /volume2 /home /opt /srv /root /mnt -maxdepth 5 "
                               "-type f -name docker-compose.yml -path '*linggan*' 2>/dev/null | head -5", root=True)
        hits = [x.rsplit("/", 1)[0] for x in out.splitlines() if x.strip().endswith("docker-compose.yml")]
        if hits:
            say("  找到这些可能的部署目录：")
            for i, h in enumerate(hits, 1):
                say(f"    {i}. {h}")
            pick = ask("  选哪个（填序号，或直接填完整路径）", "1")
            self.dir = hits[int(pick) - 1] if pick.isdigit() and 1 <= int(pick) <= len(hits) else pick
            return True
        say("  没在 NAS 上找到已部署的灵感圣坛。")
        self.dir = ask("  填一个 NAS 上的部署目录（会新建），例如 /vol1/1000/docker/linggan-shengtan")
        if not self.dir.startswith("/"):
            raise SystemExit("✗ 需要填 / 开头的完整路径")
        return False

    def current_container(self) -> str:
        code, out = self.r.run(f"cd {shlex.quote(self.dir)} && {self.compose}{self.compose_args} ps -q {self.service}", root=True)
        cid = out.strip().splitlines()[-1].strip() if code == 0 and out.strip() else ""
        return cid or self.container

    def image_name(self) -> str:
        code, out = self.r.run(f"docker inspect -f '{{{{.Config.Image}}}}' {shlex.quote(self.container)} 2>/dev/null", root=True)
        return out.strip() if code == 0 and out.strip() else "linggan-shengtan:latest"

    @staticmethod
    def rollback_tag(image: str) -> str:
        repo = image.rsplit(":", 1)[0] if ":" in image.rsplit("/", 1)[-1] else image
        return repo + ":rollback"

    # ---------- 动作 ----------
    def backup(self) -> str:
        ts = time.strftime("%Y%m%d-%H%M%S")
        d = shlex.quote(self.dir)
        name = f"backups/code-before-update-{ts}.tar.gz"
        self.r.run(f"cd {d} && mkdir -p backups && files=''; for f in {CODE_ITEMS}; do [ -e \"$f\" ] && files=\"$files $f\"; done; "
                   f"[ -n \"$files\" ] && tar czf {name} $files; "
                   f"ls -1t backups/code-before-update-*.tar.gz 2>/dev/null | tail -n +{KEEP_BACKUPS + 1} | xargs -r rm -f", root=True, check=True)
        self.image = self.image_name()
        code, _ = self.r.run(f"docker image inspect {shlex.quote(self.image)} >/dev/null 2>&1 && "
                             f"docker tag {shlex.quote(self.image)} {shlex.quote(self.rollback_tag(self.image))}", root=True)
        say(f"  ✓ 旧代码已备份到 {self.dir}/{name}" + ("；旧镜像已标记为 " + self.rollback_tag(self.image) if code == 0 else ""))
        return name

    def upload(self, first_deploy: bool) -> None:
        data, n = build_bundle(first_deploy)
        sha = hashlib.sha256(data).hexdigest()
        tmp = f"/tmp/linggan-update-{int(time.time())}.tar.gz"
        say(f"  打包 {n} 个文件（{len(data) / 1024:.0f} KB），上传中…")
        self.r.put_bytes(data, tmp)
        code, out = self.r.run(f"sha256sum {tmp}")
        if sha not in out:
            self.r.run(f"rm -f {tmp}")
            raise SystemExit("✗ 上传后校验不一致，已中止（NAS 上的代码没有改动）。请重试。")
        d = shlex.quote(self.dir)
        self.r.run(f"mkdir -p {d}/data && cd {d} && rm -rf app web && tar xzf {tmp} -C {d} && rm -f {tmp}", root=True, check=True)
        say("  ✓ 上传并校验通过（SHA-256 一致），新代码已放到位，data/ 未触碰")

    def rebuild(self, use_mirror: bool) -> None:
        d = shlex.quote(self.dir)
        args = " ".join(f"--build-arg {k}={shlex.quote(v)}" for k, v in MIRRORS.items()) if use_mirror else ""
        say("  构建镜像（第一次或依赖有变时较慢，几分钟属正常）…")
        code, out = self.r.run(f"cd {d} && BUILDKIT_PROGRESS=plain {self.compose}{self.compose_args} build {args} {self.service}",
                               root=True, show=True)
        if code != 0:
            raise RuntimeError("镜像构建失败：\n" + out[-1500:])
        code, out = self.r.run(f"cd {d} && {self.compose}{self.compose_args} up -d {self.service}", root=True, show=True)
        if code != 0:
            raise RuntimeError("容器启动失败：\n" + out[-1500:])
        say("  ✓ 容器已重建并启动")

    def health(self, tries: int = 30) -> dict | None:
        cid = self.current_container()
        for _ in range(tries):
            code, out = self.r.run(f"docker exec {shlex.quote(cid)} curl -fsS -m 5 http://127.0.0.1:8080/health", root=True)
            if code == 0:
                try:
                    return json.loads(out.splitlines()[-1])
                except Exception:
                    return {"ok": True}
            time.sleep(2)
        return None

    def logs(self, n: int = 60) -> str:
        return self.r.run(f"docker logs --tail {n} {shlex.quote(self.current_container())} 2>&1", root=True)[1]

    def rollback(self) -> None:
        d = shlex.quote(self.dir)
        code, out = self.r.run(f"ls -1t {d}/backups/code-before-update-*.tar.gz 2>/dev/null | head -1", root=True)
        latest = out.strip()
        if not latest:
            raise SystemExit("✗ NAS 上没有可回滚的备份")
        say(f"  使用备份 {latest}")
        self.r.run(f"cd {d} && rm -rf app web && tar xzf {shlex.quote(latest)} -C {d}", root=True, check=True)
        img = self.image or self.image_name()
        rb = self.rollback_tag(img)
        code, _ = self.r.run(f"docker image inspect {shlex.quote(rb)} >/dev/null 2>&1 && docker tag {shlex.quote(rb)} {shlex.quote(img)}", root=True)
        if code == 0:
            self.r.run(f"cd {d} && {self.compose}{self.compose_args} up -d --no-build --force-recreate {self.service}", root=True, show=True)
        else:
            self.rebuild(bool(self.prof.get("use_mirror", True)))
        say("  ✓ 已回滚到更新前的版本")

    def py_in_container(self, code_str: str) -> tuple[int, str]:
        return self.r.run(f"docker exec {shlex.quote(self.current_container())} python -c {shlex.quote(code_str)}", root=True)

    def otp(self, force: bool = False) -> None:
        code, out = self.py_in_container("from app import auth;print('MODE='+auth.auth_mode(), 'BOUND=' + str(auth.is_bound()))")
        if code != 0:
            say("  ! 读不到 OTP 状态：" + out[-300:])
            return
        if "MODE=otp" not in out:
            say("  NAS 上没开 OTP（LINGGAN_AUTH_MODE 不是 otp），进入创作者工作台会用创作者密码。")
            return
        bound = "BOUND=True" in out
        if bound and not force:
            say("  ✓ OTP 已绑定：客户展厅直接打开，进入创作者工作台只验 OTP（不再要创作者密码）")
            return
        if bound and not yes("  换绑后旧验证码立即作废、所有已登录的会话下线。确定换绑", False):
            return
        code, out = self.py_in_container("import json;from app import auth;d=auth.start_setup();print(json.dumps({'secret':d['secret'],'url':d['otpauth_url']}))")
        try:
            info = json.loads(out.splitlines()[-1])
        except Exception:
            say("  ! 生成 OTP 密钥失败：" + out[-300:])
            return
        qr_path = show_qr(info["url"])
        say("\n  用手机验证器 App（Google / 微软验证器都行）扫刚弹出的二维码；")
        say(f"  扫不了就在 App 里手动添加，密钥：{info['secret']}")
        try:
            for _ in range(3):
                c = input("  输入 App 上的 6 位数字：").strip()
                if not (c.isdigit() and len(c) == 6):
                    say("  需要 6 位数字")
                    continue
                code, out = self.py_in_container(f"from app import auth;print('BIND_OK' if auth.confirm_setup('{c}') else 'BIND_BAD')")
                if "BIND_OK" in out:
                    say("  ✓ OTP 绑定成功！以后进入创作者工作台只需输入 OTP。")
                    return
                say("  验证码不对（注意手机时间要准、30 秒会变一次），再试一次")
            say("  ! 3 次都没通过，旧状态保持不变。可以稍后在菜单里选“绑定 / 换绑 OTP”重来。")
        finally:
            if qr_path:
                try:
                    os.remove(qr_path)
                except Exception:
                    pass


def show_qr(url: str) -> str:
    try:
        import qrcode
    except ImportError:
        say("  （本机没装 qrcode，无法显示二维码，请用下面的密钥手动添加）")
        return ""
    fd, path = tempfile.mkstemp(prefix="linggan-otp-", suffix=".png")
    os.close(fd)
    qrcode.make(url).save(path)
    try:
        os.startfile(path)  # Windows：用看图软件打开二维码
    except Exception:
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.print_ascii(invert=True)
    return path


# ---------------------------------------------------------------- 主流程
def main() -> None:
    say("=" * 58)
    say("  灵感圣坛 · NAS 一键更新")
    say("=" * 58)
    say("  1. 一键更新（备份 → 上传 → 重建 → 检查；OTP 没绑定会顺便绑定）")
    say("  2. 只绑定 / 换绑 OTP")
    say("  3. 回滚到上一次更新前")
    say("  4. 查看 NAS 上的运行状态和最近日志")
    say("  0. 退出")
    choice = ask("请选择", "1")
    if choice == "0":
        return

    paramiko = ensure_paramiko()
    prof = load_profile()
    say("\n—— NAS 登录信息（只需要这些；密码不会保存）——")
    host_in = ask("NAS 地址（可带 SSH 端口，如 nas.example.com:22）",
                  f"{prof['host']}:{prof.get('port', 22)}" if prof.get("host") else "")
    if not host_in:
        raise SystemExit("✗ 没填地址")
    host, _, port_s = host_in.rpartition(":") if ":" in host_in else (host_in, "", "")
    host = host or host_in
    port = int(port_s) if port_s.isdigit() else 22
    user = ask("用户名", prof.get("user", ""))
    password = getpass.getpass("密码（输入时不显示）：")
    prof.update({"host": host, "port": port, "user": user})

    r = Remote(paramiko, host, port, user, password)
    dep = Deploy(r, prof)
    try:
        say("\n—— 检查 NAS 环境 ——")
        dep.detect_privilege()
        dep.detect_compose()
        exists = dep.find_dir()
        prof["remote_dir"] = dep.dir
        prof["service"] = dep.service
        prof.setdefault("use_mirror", True)
        save_profile(prof)

        if choice == "2":
            dep.otp(force=True)
        elif choice == "3":
            if yes("确定把 NAS 回滚到上一次更新前的代码和镜像", False):
                dep.rollback()
                h = dep.health()
                say("  ✓ 服务正常" if h else "  ! 回滚后服务仍未就绪，日志：\n" + dep.logs())
        elif choice == "4":
            h = dep.health(tries=1)
            say(f"  健康检查：{'正常' if h else '无响应'} {json.dumps(h, ensure_ascii=False)[:300] if h else ''}")
            say("  最近日志：\n" + dep.logs(40))
        else:
            total = 5
            step(1, total, "备份 NAS 上的旧代码和旧镜像")
            if exists:
                dep.backup()
            else:
                say("  第一次部署，无需备份；会一并上传 docker-compose.yml")
                r.run(f"mkdir -p {shlex.quote(dep.dir)}", root=True, check=True)
            step(2, total, "上传新代码")
            dep.upload(first_deploy=not exists)
            step(3, total, "重建并重启容器")
            try:
                dep.rebuild(bool(prof.get("use_mirror", True)))
            except RuntimeError as e:
                say("  ✗ " + str(e))
                if exists and yes("要回滚到更新前吗", True):
                    dep.rollback()
                raise SystemExit(1)
            step(4, total, "健康检查")
            h = dep.health()
            if not h:
                say("  ✗ 服务 60 秒内没有就绪，最近日志：\n" + dep.logs())
                if exists and yes("要回滚到更新前吗", True):
                    dep.rollback()
                raise SystemExit(1)
            say(f"  ✓ 服务正常：素材 {h.get('count', '?')} 条，登录模式 {h.get('auth_mode', '?')}")
            step(5, total, "OTP")
            dep.otp(force=False)
            say("\n全部完成 ✅  客户展厅直接打开；进「🛠️ 创作者工作台」只输 OTP。")
            sync_script = ROOT / "scripts" / "git_sync.py"
            if sync_script.exists() and yes("\n顺便把这次部署的代码同步到 GitHub", True):
                subprocess.call([sys.executable, str(sync_script), "--once", "-m",
                                 f"NAS 部署 {time.strftime('%Y-%m-%d %H:%M')}"], cwd=str(ROOT))
    finally:
        r.close()
        password = ""  # noqa: F841


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        say("\n已取消")
    except SystemExit as e:
        if e.code not in (None, 0):
            say(str(e.code) if not isinstance(e.code, int) else "")
    except Exception as e:  # 任何意外都给出可读信息，不吐密码
        say(f"\n✗ 出错：{type(e).__name__}: {e}")
    if os.environ.get("LINGGAN_NO_PAUSE") != "1":
        input("\n按回车关闭窗口…")
