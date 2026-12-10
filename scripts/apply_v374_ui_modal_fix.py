"""一键无损应用 v3.7.4 UI 优化补丁：
1. web/style.css：将详情弹窗（#detail）及设置/意向单弹窗的标题栏与「关闭 ✕」按钮吸顶固定，滚动到底部也能随时关闭；
2. web/index.html：移除设置弹窗（#settingsModal）点击空白遮罩自动关闭的逻辑，防止误触丢失未保存配置。

用法：在项目根目录运行：
  python scripts/apply_v374_ui_modal_fix.py
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSS_APPEND = '\n/* === v3.7.4：详情窗与设置窗标题栏（含关闭按钮）吸顶固定 === */\n#detailBox .detail-head{\n  position:sticky;top:-22px;z-index:30;background:#fff;\n  margin:-22px -24px 12px;padding:16px 24px 12px;\n  border-bottom:1px solid var(--border);\n}\n.prop-box:not(.log-box) .modal-head{\n  position:sticky;top:-24px;z-index:30;background:#fff;\n  margin:-24px -26px 12px;padding:18px 26px 12px;\n  border-bottom:1px solid var(--border);border-radius:20px 20px 0 0;\n}\n'


def patch_css() -> None:
    p = ROOT / "web" / "style.css"
    if not p.is_file():
        print("✗ 未找到 web/style.css")
        return
    text = p.read_text(encoding="utf-8")
    if "v3.7.4：详情窗与设置窗标题栏" in text:
        print("✓ web/style.css 已包含吸顶固定样式，跳过")
        return
    p.write_text(text.rstrip() + "\n" + CSS_APPEND, encoding="utf-8")
    print("✓ 已更新 web/style.css（详情窗与设置窗关闭按钮吸顶固定）")


def patch_html() -> None:
    p = ROOT / "web" / "index.html"
    if not p.is_file():
        print("✗ 未找到 web/index.html")
        return
    text = p.read_text(encoding="utf-8")
    old = '<div id="settingsModal" class="prop-modal creator-only" onclick="if(event.target===this)closeSettingsModal()">'
    new = '<div id="settingsModal" class="prop-modal creator-only">'
    if old in text:
        text = text.replace(old, new, 1)
        p.write_text(text, encoding="utf-8")
        print("✓ 已更新 web/index.html（设置界面点击外部空白处不再关闭）")
    elif new in text:
        print("✓ web/index.html 已关闭设置弹窗外部点击关闭，跳过")
    else:
        print("⚠ 未匹配到 settingsModal 原始标签，请检查 web/index.html")


if __name__ == "__main__":
    patch_css()
    patch_html()
    print("\nv3.7.4 补丁应用完成！浏览器按 Ctrl+F5 强制刷新即可生效（Docker 部署请同步更新镜像）。")
