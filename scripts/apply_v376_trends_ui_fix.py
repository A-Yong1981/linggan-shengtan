"""一键无损修复 v3.7.6：
1. web/style.css：修复 #trendsGrid 内 20 张卡片被压扁裁切导致「▶ 看原片」「📱 扫码」消失的布局 Bug；
2. web/app.js：为热门封面图加上 referrerpolicy="no-referrer"，修复 B站/小红书 封面图因防盗链不显示的问题。

用法：在项目根目录运行：
  python scripts/apply_v376_trends_ui_fix.py
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSS_PATCH = '\n/* === v3.7.6：修复每日热门卡片被压扁裁切、底部看原片/扫码按钮消失问题 === */\n#trendsGrid{\n  align-content:start !important;\n  align-items:stretch !important;\n  grid-auto-rows:max-content !important;\n}\n#trendsGrid .card{\n  display:flex;\n  flex-direction:column;\n  height:auto !important;\n  min-height:240px;\n}\n#trendsGrid .card img{\n  width:100%;\n  height:150px !important;\n  object-fit:cover;\n  flex-shrink:0;\n}\n#trendsGrid .card .body{\n  display:flex;\n  flex-direction:column;\n  flex:1;\n  padding:12px 14px;\n}\n#trendsGrid .card h3{\n  display:-webkit-box;\n  -webkit-line-clamp:2;\n  -webkit-box-orient:vertical;\n  overflow:hidden;\n  line-height:1.45;\n  min-height:2.9em;\n}\n#trendsGrid .card .card-footer-actions{\n  margin-top:auto;\n  padding-top:8px;\n}\n'


def patch_css() -> None:
    p = ROOT / "web" / "style.css"
    if not p.is_file():
        print("✗ 未找到 web/style.css")
        return
    text = p.read_text(encoding="utf-8")
    if "v3.7.6：修复每日热门卡片被压扁裁切" in text:
        print("✓ web/style.css 已包含 v3.7.6 修复样式，跳过")
        return
    p.write_text(text.rstrip() + "\n" + CSS_PATCH, encoding="utf-8")
    print("✓ 已更新 web/style.css（修复热门卡片被压扁裁切，底部看原片/扫码按钮完整显示）")


def patch_js() -> None:
    p = ROOT / "web" / "app.js"
    if not p.is_file():
        print("✗ 未找到 web/app.js")
        return
    text = p.read_text(encoding="utf-8")
    changed = False
    # 给热门封面 img 加上 referrerpolicy="no-referrer"，解决 B站/小红书防盗链裂图
    old_img = '<img src="${escHtml(cover)}" loading="lazy"'
    new_img = '<img src="${escHtml(cover)}" loading="lazy" referrerpolicy="no-referrer"'
    if old_img in text and 'referrerpolicy="no-referrer"' not in text:
        text = text.replace(old_img, new_img)
        changed = True
    # 如果封面加载失败，不隐藏 img（避免标题顶到最上方被徽章遮挡），改为显示浅灰占位背景
    old_err = "onerror=\"this.style.display='none'\""
    new_err = "onerror=\"this.onerror=null;this.style.opacity='0.15'\""
    if old_err in text:
        text = text.replace(old_err, new_err)
        changed = True
    if changed:
        p.write_text(text, encoding="utf-8")
        print("✓ 已更新 web/app.js（封面图防盗链修复 + 占位防文字遮挡）")
    else:
        print("✓ web/app.js 无需修改或已修复")


if __name__ == "__main__":
    patch_css()
    patch_js()
    print("\nv3.7.6 修复完成！浏览器按 Ctrl+F5 强制刷新即可看到完整的封面、标题、看原片与扫码按钮。")
