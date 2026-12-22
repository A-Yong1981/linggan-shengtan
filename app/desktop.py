"""桌面运行辅助：Windows 启动后最小化到任务栏 + 免管理员权限开机自启（Startup VBS）。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .config import IS_FROZEN, PROJECT_ROOT, get_data_dir


def _vbs_escape(value: str) -> str:
    return value.replace('"', '""')


def startup_vbs_path() -> Path:
    override = os.environ.get("LINGGAN_STARTUP_DIR", "").strip()
    if override:
        return Path(override).expanduser() / "LingganShengtan.vbs"
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "LingganShengtan.vbs"
    return Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "LingganShengtan.vbs"


def is_autostart_supported() -> bool:
    return sys.platform == "win32" or bool(os.environ.get("LINGGAN_STARTUP_DIR", "").strip())


def minimize_console_to_taskbar(title: str = "灵感圣坛") -> bool:
    """在 Windows 下将当前控制台窗口最小化到任务栏（不抢焦点）。"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        kernel32.SetConsoleTitleW(title)
        hwnd = kernel32.GetConsoleWindow()
        if hwnd:
            # SW_SHOWMINNOACTIVE = 7：最小化到任务栏且不激活抢焦点
            user32.ShowWindow(hwnd, 7)
            return True
    except Exception:
        return False
    return False


def _launch_command(host: str = "0.0.0.0", port: int = 8080, data_dir: Path | None = None) -> tuple[str, Path]:
    target_data = data_dir or get_data_dir()
    if IS_FROZEN:
        exe = Path(sys.executable).resolve()
        cmd = f'"{_vbs_escape(str(exe))}" --host {host} --port {port} --data-dir "{_vbs_escape(str(target_data))}"'
        return cmd, exe.parent
    # 若项目已构建 dist/灵感圣坛.exe，自启优先指向 exe；否则指向当前 Python 解释器
    dist_exe = PROJECT_ROOT / "dist" / "灵感圣坛.exe"
    if dist_exe.is_file():
        cmd = f'"{_vbs_escape(str(dist_exe))}" --host {host} --port {port} --data-dir "{_vbs_escape(str(target_data))}"'
        return cmd, dist_exe.parent
    py = Path(sys.executable).resolve()
    cmd = f'"{_vbs_escape(str(py))}" -m app.main --host {host} --port {port} --data-dir "{_vbs_escape(str(target_data))}"'
    return cmd, PROJECT_ROOT


def get_autostart_status(host: str = "0.0.0.0", port: int = 8080) -> dict:
    supported = is_autostart_supported()
    vbs = startup_vbs_path()
    enabled = bool(supported and vbs.is_file())
    cmd, work_dir = _launch_command(host=host, port=port)
    return {
        "ok": True,
        "supported": supported,
        "enabled": enabled,
        "vbs_path": str(vbs),
        "command": cmd,
        "work_dir": str(work_dir),
    }


def set_autostart(enabled: bool, host: str = "0.0.0.0", port: int = 8080, data_dir: Path | None = None) -> dict:
    if not is_autostart_supported():
        return {"ok": False, "supported": False, "enabled": False, "error": "仅 Windows 本地运行支持开机自启"}
    vbs = startup_vbs_path()
    if enabled:
        vbs.parent.mkdir(parents=True, exist_ok=True)
        cmd, work_dir = _launch_command(host=host, port=port, data_dir=data_dir)
        vbs_text = (
            'Set WshShell = CreateObject("WScript.Shell")\r\n'
            f'WshShell.CurrentDirectory = "{_vbs_escape(str(work_dir))}"\r\n'
            f'WshShell.Run "{_vbs_escape(cmd)}", 7, False\r\n'
        )
        vbs.write_text(vbs_text, encoding="utf-16")
    else:
        if vbs.exists():
            vbs.unlink()
    return get_autostart_status(host=host, port=port)
