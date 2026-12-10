"""一次性无损清理 web/app.js 中的个人设备硬编码文案（如 J4125）。
用法：在项目根目录运行 python scripts/apply_appjs_cleanup.py
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_JS = ROOT / "web" / "app.js"

REPLACEMENTS = [
    (
        "支持对接局域网 J4125 上的 Cobalt 实例与代理：调用 J4125 Cobalt 与国内平台直连，下载国外视频（X / YouTube / TikTok 等）自动走 J4125 代理。",
        "支持对接局域网 Cobalt 实例与下载代理：调用局域网 Cobalt 与国内平台直连，下载国外视频（X / YouTube / TikTok 等）自动走配置的代理。",
    ),
    ("J4125 Cobalt 地址，如 http://192.168.1.x:9000", "局域网 Cobalt 地址，如 http://192.168.1.x:9000"),
    (
        "J4125 国外视频下载代理，如 http://192.168.1.x:7890 或 socks5h://192.168.1.x:7891",
        "国外视频下载代理，如 http://192.168.1.x:7890 或 socks5h://192.168.1.x:7891",
    ),
    ("正在测试 J4125 Cobalt 与代理…", "正在测试 Cobalt 与下载代理…"),
]


def main() -> None:
    if not APP_JS.is_file():
        print("未找到 web/app.js，请在项目根目录运行本脚本。")
        return
    text = APP_JS.read_text(encoding="utf-8")
    changed = 0
    for old, new in REPLACEMENTS:
        if old in text:
            text = text.replace(old, new)
            changed += 1
    if changed:
        APP_JS.write_text(text, encoding="utf-8")
        print(f"✓ 已无损更新 web/app.js 中 {changed} 处个人设备描述为通用文案。")
    else:
        print("✓ web/app.js 已经是通用文案，无需重复修改。")


if __name__ == "__main__":
    main()
