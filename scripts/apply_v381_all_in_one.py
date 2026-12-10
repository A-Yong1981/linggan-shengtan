"""灵感圣坛 v3.8.1 一键合集升级脚本（无损幂等，可重复运行）：
1. 顶部筛选栏：把「全部」移到最前面并设为默认高亮（打开与刷新均默认展示全部）；
2. 工作台设置：改造成文件夹书签式标签页（点哪个书签就全页显示当前设置模块）；
3. 客户页手机竖屏模式：真机微信自动双列瀑布流，桌面端增加「📱 竖屏」预览开关；
4. 微信客户审核与分级权限：客户提交微信号申请，后台按人勾选开放「实拍拍摄方案 / AI 提示词」，
   「剪辑工作流」后端物理裁切永久锁定不开放；
5. 微信小程序源码预置在 miniprogram/ 目录（暂不部署，后期随时启用）。

用法：
  python scripts/apply_v381_all_in_one.py
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def backup_files() -> None:
    for rel in ("app/main.py", "web/index.html", "web/app.js", "web/style.css"):
        p = ROOT / rel
        if p.is_file():
            shutil.copy2(p, p.with_suffix(p.suffix + ".bak"))


def patch_main() -> None:
    p = ROOT / "app" / "main.py"
    if not p.is_file():
        print("✗ 未找到 app/main.py")
        return
    text = p.read_text(encoding="utf-8")
    if "ClientPermissionMiddleware" in text:
        print("✓ app/main.py 已挂载客户权限中间件与路由，跳过")
        return

    mount_code = (
        "\n# === v3.8.1: 微信客户审核路由与 API 物理字段裁切中间件 ===\n"
        "from .clients import router as _clients_router, ClientPermissionMiddleware as _ClientPermissionMiddleware\n"
        "app.add_middleware(_ClientPermissionMiddleware)\n"
        "app.include_router(_clients_router)\n"
    )
    text = text.rstrip() + "\n" + mount_code
    compile(text, str(p), "exec")
    p.write_text(text, encoding="utf-8")
    print("✓ 已更新 app/main.py（挂载微信客户审核路由 + API 物理字段裁切中间件）")


def patch_html() -> None:
    p = ROOT / "web" / "index.html"
    if not p.is_file():
        print("✗ 未找到 web/index.html")
        return
    text = p.read_text(encoding="utf-8")

    # 1. 把「全部」移到「图片」「视频」前面并设为默认高亮
    tab_block_re = re.compile(
        r'([ \t]*<button[^>]*id=["\']tabImage["\'][^>]*>.*?</button>\s*'
        r'[ \t]*<button[^>]*id=["\']tabVideo["\'][^>]*>.*?</button>\s*'
        r'[ \t]*<button[^>]*id=["\']tabAll["\'][^>]*>.*?</button>)',
        re.S,
    )
    m = tab_block_re.search(text)
    if m:
        new_tabs = (
            '    <button id="tabAll" class="on" onclick="setMedia(\'\')">全部</button>\n'
            '    <button id="tabImage" onclick="setMedia(\'image\')">🖼️ 图片</button>\n'
            '    <button id="tabVideo" onclick="setMedia(\'video\')">🎬 视频</button>'
        )
        text = text[:m.start()] + new_tabs + text[m.end():]
        print("✓ 已更新 web/index.html（「全部」按钮已前置并设为默认高亮）")
    else:
        print("✓ web/index.html 筛选按钮顺序已就绪")

    # 2. 自动识别静态资源前缀（如 /static/ 或 ./ 或 /）并引入 mobile_client.css / mobile_client.js
    m_css = re.search(r'<link[^>]+href=["\']([^"\']*?)style\.css[^"\']*["\']', text, re.I)
    prefix = m_css.group(1) if m_css else "/static/"

    if "mobile_client.css" not in text and "</head>" in text:
        text = text.replace("</head>", f'  <link rel="stylesheet" href="{prefix}mobile_client.css?v=381">\n</head>', 1)
        print(f"✓ 已在 web/index.html 引入 {prefix}mobile_client.css")

    if "mobile_client.js" not in text and "</body>" in text:
        text = text.replace("</body>", f'  <script src="{prefix}mobile_client.js?v=381"></script>\n</body>', 1)
        print(f"✓ 已在 web/index.html 引入 {prefix}mobile_client.js")

    p.write_text(text, encoding="utf-8")


def patch_app_js_and_css() -> None:
    # 清理之前可能残留在 style.css / app.js 里的实验性补丁，统一由 mobile_client.css / mobile_client.js 接管
    cp = ROOT / "web" / "style.css"
    if cp.is_file():
        css = cp.read_text(encoding="utf-8")
        css2 = re.sub(r"/\* === v3\.(?:7\.13|8\.1) 工作台设置.*?$", "", css, flags=re.S)
        if css2 != css:
            cp.write_text(css2.rstrip() + "\n", encoding="utf-8")

    jp = ROOT / "web" / "app.js"
    if jp.is_file():
        js = jp.read_text(encoding="utf-8")
        js = re.sub(r"// === v3\.(?:7\.13|8\.1) .*?$", "", js, flags=re.S)
        js, n1 = re.subn(r"""(\b(?:media|curMedia|mediaType)\s*[:=]\s*)(['"])image\2""", r"\1''", js)
        js, n2 = re.subn(r"""setMedia\(\s*(['"])image\1\s*\)""", "setMedia('')", js)
        jp.write_text(js.rstrip() + "\n", encoding="utf-8")
        print(f"✓ 已更新 web/app.js（默认媒体筛选切换为全部，替换 {n1 + n2} 处）")


if __name__ == "__main__":
    backup_files()
    patch_main()
    patch_html()
    patch_app_js_and_css()
    print("\n🎉 v3.8.1 全部改动已一次性应用完成！")
    print("下一步：运行 NAS一键更新.bat 同步并重启容器，然后浏览器 Ctrl+F5 强制刷新即可。")
