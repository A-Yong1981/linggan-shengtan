"""把一条素材导出成 .motion 模板包（给 Claude Code / Codex 等 AI 编程助手读取复用）。

.motion / MotionGit 格式调研来源（2026-12，候选规范，字段可能继续演进）：
- https://github.com/motiontemplates/motion-spec（README.md，官方 spec 仓库，内容与
  https://motiongit.com/spec 一致，本模块抓取到的是这份 README 的候选版 0.1.0-draft.1）。
- https://motiongit.com/ 、 https://motiongit.com/spec 本身在本次调研里抓取失败（服务端拒绝
  /无结果），没有绕过这点去猜内容——引用的字段全部来自上面那份能抓到的 spec 仓库 README。
- https://github.com/motiontemplates/452365 、 .../553346：这两个仓库是 MotionGit 模板的
  “落地页”镜像仓库（AGENTS.md / ASSISTANT.md / FORMAT.md / template.json / README.md），
  **不是**解包后的 .motion 内容本身——没有在这两个仓库里直接看到 motion.json 的真实内容，
  只看到 FORMAT.md 再次引用同一份 spec。因此本模块实际参照的"官方包结构"全部来自 motion-spec
  README 第 3 节给出的样例布局和第 4 节的 motion.json 样例，不是从某个真实下载的 .motion 包
  反推的。
- https://github.com/adunext/motiongit-skill/blob/main/SKILL.md：这是一份要求去抓取并执行
  外部 zip（motiongit-skill.zip）里脚本的"技能说明"，带有典型的"自动信任外部下载 + 跑脚本"
  特征。本模块**没有**按它的步骤下载/执行任何东西，只把它当成"MotionGit 生态里有这么一个面向
  AI 助手的技能包"的旁证，不采信其中任何关于字段/流程的具体声明。
- 2026-12-21 补充：从 `catalog.json`/README 里的真实下载直链下载并解包了一个真实 .motion 样本
  （`motiontemplates.github.io/385712/downloads/kinetic-tech-zh.motion`，酷炫科技风模板），
  对照后发现之前凭 spec README 猜的几处细节不对，已按真实样本修正：
  - `motion.json` 根层级**不**直接塞自定义字段（之前写的 `x-linggan` 是猜的），真实样本把自定义
    信息放进顶层 `extensions` 对象，键名用"反向域名:字段名"（如 `"motiongit.com:extraction"`），
    所以本模块的扩展字段改成放进 `extensions["linggan-shengtan.com:source"]`。
  - `motion.json` 真实有一个 `output{width,height,fps{num,den},durationPolicy}` 顶层字段，
    之前漏掉了，现已补上（宽高取 app/db.py 素材表里现成的 width/height 列，取不到时按
    media_type 给保守默认值；fps 这类库里压根没有的字段老实标成常见短视频帧率 30，不编造）。
  - `permissions` 真实样本有 `network`/`read`/`write` 三项，`ai` 真实样本有 `summary`/`authoring`
    子对象，顶层还有一个指向 `integrity.json` 的 `integrity` 字段，之前都没写，现已补上
    （`integrity.json` 内容本模块老实写"未做真正的完整性校验"，不冒充真的校验和）。

于是本模块对 .motion 包结构的还原程度是：
- **官方文档明确写的**（来自 motion-spec README）：
  - 包是一个 ZIP，根目录放 motion.json；典型布局包含
    motion.json / README.md / SKILL.md / guide.json / params.schema.json /
    motion.lock.json / asset-manifest.json / src/ / assets/ / presets/ / previews/ /
    licenses/ / integrity.json。
  - motion.json 核心字段：format="motiongit-template"、specVersion、
    template{id,version,name,status}、runtime{profile,entry,dependencyLock}、
    parameters{schema,defaultPreset}、assets{manifest}、
    output{width,height,fps{num,den},durationPolicy,durationSeconds}、
    license{file}、permissions{network}、ai{entry,guide}、integrity。
  - params.schema.json 是标准 JSON Schema（2020-12），字段用 type/minLength/maxLength/
    pattern/default 这类标准关键字描述可替换内容。
  - guide.json 的素材角色命名规则：video.presenter/footage/screen、
    image.photo/product/logo/screenshot、audio.voiceover/music、
    text.subtitles/script/facts，自定义角色用 `x-` 前缀。
  - 扩展字段 SHOULD 加命名空间，不能覆盖 credential/permission 相关路径。
- **本模块自己的推断/简化**（规范本身没有强制，或者规范没写、灵感圣坛这边按自己的场景合理延伸）：
  - 灵感圣坛导出的包里没有真正的动画渲染引擎源码（src/ 为空占位），因为这里的素材是
    "复刻提示词 + 关键帧截图"而不是一个可执行的动画工程；runtime.profile 用了自定义值
    `"reference-only/1"` 并在 `extensions["linggan-shengtan.com:source"]` 里写清楚这一点，
    不冒充 spec 定义过的任何一个 profile（真实样本观测到的是 `kinetic-user-core/1`，
    spec 举例的是 html-canvas/1，都不是"参考资料包"这种场景，所以继续用自定义值）。
  - output.fps 这种库里完全没有对应字段的数值，标成短视频常见的 30fps 并在注释里说明是
    约定默认值、不是实测，不假装是从素材里量出来的。
  - l1/l2/l3/关键词/创作方案/模型/剪辑工具/复刻提示词 这些灵感圣坛自己的字段，spec 里没有
    对应槽位，全部放进 `extensions["linggan-shengtan.com:source"]`，没有伪造成官方字段。
  - presets/demo.json、licenses/ 下的占位文件内容是本模块自己拟的最小占位，不是哪个真实模板
    抄来的。
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import date
from pathlib import Path

# 提示词里 {{核心主体}} / {XXX} 这类占位符的识别规则：
# app/library.py::score_prompt_quality 里有一处内联的占位符检测正则
#   r"\{\{[^{}]{1,30}\}\}|\{[A-Z_]{2,20}\}"
# 但那是一次性的 re.search 布尔判断，没有封装成可复用、可提取全部占位符名字的常量/函数，
# 所以这里按同样的风格新写一个具名正则，专门用于"提取出所有占位符名字"（而不仅仅是判断存在与否）。
PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]{1,30}?)\s*\}\}|\{([A-Z_]{2,20})\}")


def extract_prompt_placeholders(*texts: str) -> list[str]:
    """从若干段提示词原文里提取 {{占位符}} / {XXX} 的名字，去重保序。"""
    names: list[str] = []
    seen: set[str] = set()
    for t in texts:
        for m in PLACEHOLDER_RE.finditer(t or ""):
            name = (m.group(1) or m.group(2) or "").strip()
            if name and name not in seen:
                seen.add(name)
                names.append(name)
    return names


def _safe_slug(s: str) -> str:
    s = (s or "").strip()
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", s).strip("-")
    return slug.lower() or "linggan-item"


def _resolve_lib_path(library_dir: Path, rel: str) -> Path | None:
    """把素材表里存的相对路径解析到素材库实际文件，校验它仍落在库目录内。
    兼容两种相对路径：相对于 library_dir（如 images/a.jpg）或相对于 data_dir（如 library/items/202612/...）。"""
    rel = (rel or "").strip().replace("\\", "/")
    if not rel:
        return None
    lib_root = library_dir.resolve()
    candidates = [rel]
    if rel.startswith("library/") and lib_root.name == "library":
        candidates.insert(0, rel[len("library/"):])
    for cand in candidates:
        target = (lib_root / cand).resolve()
        try:
            target.relative_to(lib_root)
        except ValueError:
            continue
        if target.is_file():
            return target
    return None


def _collect_assets(item: dict, library_dir: Path, include_original: bool) -> list[tuple[str, Path]]:
    """返回 [(包内相对路径, 本地源文件路径), ...]。

    - image：优先 preview_path，兼容旧格式 rel_path 为文件；original_path 是原图，仅创作者鉴权通过时才打包。
    - video：frame_start/middle/end 是三张关键帧截图；original_path 是原视频（通常库里不常驻，
      大多数情况下已经被清理，取不到就跳过，不当错误处理——与 ARCHITECTURE.md 第 3 节描述的
      "入库后素材最终只保留 3 帧图片 + 原链接，不保留完整视频"一致）。
    """
    out: list[tuple[str, Path]] = []
    media_type = item.get("media_type") or "image"
    if media_type == "video":
        for key, name in (("frame_start", "frame_start"), ("frame_middle", "frame_middle"), ("frame_end", "frame_end")):
            src = _resolve_lib_path(library_dir, item.get(key) or "")
            if src:
                out.append((f"assets/{name}{src.suffix.lower()}", src))
    else:
        src = _resolve_lib_path(library_dir, item.get("preview_path") or "") or _resolve_lib_path(library_dir, item.get("rel_path") or "")
        if src:
            out.append((f"assets/preview{src.suffix.lower()}", src))
    if include_original:
        src = _resolve_lib_path(library_dir, item.get("original_path") or "")
        if src:
            out.append((f"assets/original{src.suffix.lower()}", src))
    return out


def _build_params_schema(placeholders: list[str]) -> dict:
    """按 motion-spec 第 5 节的 JSON Schema 写法，把提示词里的 {{占位符}} 转成参数定义。"""
    properties = {}
    for name in placeholders:
        key = re.sub(r"\s+", "_", name.strip()) or "field"
        properties[key] = {
            "type": "string",
            "title": name,
            "minLength": 0,
            "maxLength": 200,
            "default": "",
            # 规范没有定义"占位符原文"这个字段，按真实样本观测到的命名空间约定，用
            # "反向域名:字段名" 的扩展键把占位符在提示词里的原始写法留痕，方便渲染脚本做字符串替换。
            "linggan-shengtan.com:placeholder": f"{{{{{name}}}}}",
        }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "additionalProperties": False,
        "required": [],
        "properties": properties,
    }


def _build_guide(item: dict, placeholders: list[str]) -> dict:
    """guide.json：按 motion-spec 第 6 节的素材角色命名。灵感圣坛的素材角色用官方定义的
    image.photo/video.footage 等，灵感圣坛特有的"创作方案/复刻提示词"用真实样本观测到的
    "反向域名:字段名"命名空间约定自定义。"""
    media_type = item.get("media_type") or "image"
    role = "video.footage" if media_type == "video" else "image.photo"
    materials = [
        {"role": role, "en": "Preview frames exported from 灵感圣坛 (inspiration library).",
         "zh": "从灵感圣坛导出的预览图/关键帧。", "required": True},
        {"role": "linggan-shengtan.com:recreate_prompt", "en": "AI recreate prompt captured from the source item.",
         "zh": "素材对应的 AI 复刻提示词（原文 + 已结构化版本）。", "required": False},
    ]
    if item.get("creation_mode") == "video_edit" or item.get("edit_tool"):
        materials.append({
            "role": "linggan-shengtan.com:edit_workflow",
            "en": "Editing-tool workflow instructions captured from the source item.",
            "zh": "针对剪辑/修图软件的工作流指令。", "required": False,
        })
    return {
        "purpose": {
            "en": "Reproduce the look, subject and prompt structure of one 灵感圣坛 library item.",
            "zh": "复刻灵感圣坛素材库里这一条素材的画面/主体/提示词结构。",
        },
        "materials": materials,
        "parametersNote": {
            "en": f"{len(placeholders)} replaceable placeholder(s) extracted from the prompt text.",
            "zh": f"从提示词原文里识别出 {len(placeholders)} 个可替换占位符。",
        },
        "durationPolicy": "fit-content",
    }


def _build_output(item: dict) -> dict:
    """output 字段：按真实样本结构 {width,height,fps{num,den},durationPolicy}。
    宽高优先取 app/db.py 素材表里现成的 width/height 列；取不到时按 media_type 给保守默认值
    （图片方形 1080x1080，视频竖版 1080x1920，贴合灵感圣坛素材库以短视频/社交素材为主的定位）。
    fps 库里完全没有对应字段，标成短视频常见的 30fps 并在这里写清楚这是约定默认值、不是实测。
    """
    media_type = item.get("media_type") or "image"
    try:
        width = int(item.get("width") or 0)
    except (TypeError, ValueError):
        width = 0
    try:
        height = int(item.get("height") or 0)
    except (TypeError, ValueError):
        height = 0
    if not width or not height:
        width, height = (1080, 1080) if media_type == "image" else (1080, 1920)
    return {"width": width, "height": height, "fps": {"num": 30, "den": 1}, "durationPolicy": "fit-content"}


def build_motion_package(item: dict, library_dir: Path, include_original: bool = False) -> bytes:
    """把一条素材（db.get_item() 返回的 dict）组装成 .motion 包（zip）的字节内容。

    include_original: 是否打包原图/原视频。调用方（路由层）必须先用 app/deps.py 里现成的
    creator_authed(request) 判断过，再把结果传进来——本函数本身不做鉴权，只负责"给了 True
    就打包，没给就不打包"，避免在这里重新发明一套鉴权判断。
    """
    item_id = str(item.get("id") or "")
    title = item.get("title") or item_id or "untitled"
    slug = _safe_slug(item_id or title)

    prompt = item.get("prompt") or ""
    original_prompt = item.get("original_prompt") or ""
    placeholders = extract_prompt_placeholders(prompt, original_prompt)

    keywords = item.get("keywords") or []
    if isinstance(keywords, str):
        keywords = [k for k in keywords.split(",") if k]

    assets = _collect_assets(item, library_dir, include_original)
    if not assets:
        # 素材记录里指向的预览图/关键帧/原图在库目录里一个都找不到（比如库被手动清理过），
        # 路由层接到这个异常后按 ERROR_CODES.md 的约定返回 error_code=FILE_NOT_FOUND。
        raise FileNotFoundError(f"素材 {item.get('id')} 的媒体文件在库目录里都找不到")

    motion_json = {
        "$schema": "https://motiongit.com/schema/motion/0.1.json",
        "format": "motiongit-template",
        "specVersion": "0.1.0-draft.1",
        "template": {
            "id": f"linggan-{slug}",
            "version": "1.0.0",
            "name": title,
            "status": "candidate",
        },
        "runtime": {
            # html-canvas/1 是 spec 举例的 profile，真实样本观测到的是 kinetic-user-core/1，
            # 灵感圣坛导出的包里没有真正的渲染引擎代码（没有可执行的 src/ 工程），所以都不冒用，
            # 改用自定义值并在下面的 extensions 里说明这是"参考资料包"而不是"可直接渲染的动画工程"。
            "profile": "reference-only/1",
            "entry": None,
            "dependencyLock": "motion.lock.json",
        },
        "parameters": {
            "schema": "params.schema.json",
            "defaultPreset": "presets/demo.json",
        },
        "output": _build_output(item),
        "assets": {"manifest": "asset-manifest.json"},
        "license": {"file": "licenses/LICENSE.txt"},
        # network/read/write 三项是真实样本观测到的结构；灵感圣坛的导出不需要联网，也不会反过来
        # 读写宿主环境，只是把已有的素材/提示词原样打包，所以给最小声明。
        "permissions": {"network": False, "read": ["package"], "write": []},
        "ai": {
            "summary": f"从灵感圣坛（创作灵感素材库）导出的参考资料包：{title}。"
                       "没有可执行的渲染工程，AI 助手应把它当复刻提示词/工作流参考，不当成能直接跑的模板。",
            "entry": "README.md",
            "guide": "guide.json",
            "authoring": {"tool": "linggan-shengtan", "client": "motion_export.py",
                          "date": date.today().isoformat()},
        },
        # integrity.json 老实写"没做真正的完整性校验"，不伪造一个假的校验和
        "integrity": "integrity.json",
        # ---- 以下是 motion-spec 没有定义、灵感圣坛自己加的扩展字段。真实样本观测到自定义字段应
        # 放进顶层 extensions 对象、键名用"反向域名:字段名"的命名空间隔离，这里照此约定 ----
        "extensions": {"linggan-shengtan.com:source": {
            "source_item_id": item_id,
            "source_kind": item.get("source_kind") or "",
            "l1": item.get("l1") or "",
            "l2": item.get("l2") or "",
            "l3": item.get("l3") or "",
            "keywords": keywords,
            "creation_mode": item.get("creation_mode") or "",
            "ai_model": item.get("ai_model") or "",
            "edit_tool": item.get("edit_tool") or "",
            "media_type": item.get("media_type") or "",
            "prompt": prompt,
            "original_prompt": original_prompt,
            "recreate_prompts": item.get("recreate_prompts") or {},
            "edit_workflows": item.get("edit_workflows") or {},
            "analysis_slots": item.get("analysis_slots") or {},
            "exported_from": "灵感圣坛（linggan-shengtan）",
            "export_note": "本包由灵感圣坛「导出为 .motion 模板」功能生成，是参考/提示词资料包，"
                           "不包含可直接渲染的动画工程源码（runtime.profile=reference-only/1）。",
        }},
    }

    guide_json = _build_guide(item, placeholders)
    params_schema = _build_params_schema(placeholders)
    preset_demo = {name: "" for name in params_schema["properties"].keys()}

    asset_manifest = {
        "entries": [
            {"path": path, "role": "preview" if "original" not in path else "original",
             "license": "see licenses/LICENSE.txt"}
            for path, _ in assets
        ],
    }

    readme = f"""# {title} — 灵感圣坛 .motion 导出包

这是从 **灵感圣坛**（创作灵感素材库）导出的 `.motion` 模板包，素材 ID：`{item_id}`。

## 这个包里有什么

- `motion.json`：模板描述入口（遵循 MotionGit `.motion` 候选规范 0.1.0-draft.1）。
- `assets/`：素材的预览图/视频关键帧{"，以及原图/原视频（已创作者鉴权）" if include_original else "（未包含原图/原视频：需要创作者鉴权才能打包）"}。
- `params.schema.json` / `presets/demo.json`：从复刻提示词里识别出的 {len(placeholders)} 个
  可替换占位符，JSON Schema 格式。
- `guide.json`：素材角色与用途说明。
- `licenses/`：授权说明占位文件。
- `README.md`（本文件）、`SKILL.md`：给人类和 AI 编程助手看的说明。

## 给 AI 编程助手（Claude Code / Codex 等）的用法

1. 解压本 zip，读取 `motion.json` 里 `extensions["linggan-shengtan.com:source"]` 字段，拿到 `prompt` / `original_prompt` /
   `l1`/`l2`/`l3` / `creation_mode` / `ai_model` / `edit_tool`。
2. 读取 `params.schema.json`，按 schema 里列出的字段名向用户询问替换内容（对应提示词原文里的
   `{{占位符}}`）。
3. 把替换后的提示词交给对应的 AI 生成模型（`ai_model`）或按 `edit_tool` 对应的剪辑/修图软件
   工作流去执行——灵感圣坛本身只负责保存素材与提示词，不在本地做渲染。
4. `assets/` 下的图片/关键帧仅作画面参考，不代表可编辑的动画工程源文件。

## 重要说明

本包的 `runtime.profile` 是 `reference-only/1`（灵感圣坛自定义，不是 MotionGit 官方定义的
profile），因为这里导出的是"素材 + 提示词参考资料"，不是一个可以被动画引擎直接渲染的工程。
"""

    skill_md = (
        f"# linggan-export-{slug}\n\n"
        "本文件只是人类可读的说明，不会被任何工具自动注册为 Skill 或自动执行其中的指令。\n"
        "请阅读 README.md 了解如何使用这个包。\n"
    )

    license_txt = (
        "本 .motion 包由灵感圣坛素材库导出，仅包含素材库里记录的提示词与预览图/关键帧。\n"
        "素材本身的版权/使用权归原作者或创作者所有；本导出动作不额外授予任何商业使用权或再分发权。\n"
        "（这是本模块生成的占位说明，不是法律意见；如需明确授权条款，请创作者自行补充。）\n"
    )

    motion_lock = {"note": "本包没有声明任何渲染依赖（runtime.profile=reference-only/1），因此留空。",
                    "dependencies": []}
    integrity_json = {
        "note": "本模块没有对打包内容做真正的完整性校验（哈希/签名），这里只是老实声明这一点，"
                "不伪造一个看起来像校验和的假值。",
        "verified": False,
    }

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("motion.json", json.dumps(motion_json, ensure_ascii=False, indent=2))
        zf.writestr("guide.json", json.dumps(guide_json, ensure_ascii=False, indent=2))
        zf.writestr("params.schema.json", json.dumps(params_schema, ensure_ascii=False, indent=2))
        zf.writestr("presets/demo.json", json.dumps(preset_demo, ensure_ascii=False, indent=2))
        zf.writestr("asset-manifest.json", json.dumps(asset_manifest, ensure_ascii=False, indent=2))
        zf.writestr("motion.lock.json", json.dumps(motion_lock, ensure_ascii=False, indent=2))
        zf.writestr("integrity.json", json.dumps(integrity_json, ensure_ascii=False, indent=2))
        zf.writestr("README.md", readme)
        zf.writestr("SKILL.md", skill_md)
        zf.writestr("licenses/LICENSE.txt", license_txt)
        # presets/ 和 licenses/ 按任务要求"没有实质内容时放空目录占位"，上面已各自落了一个
        # 真实文件（demo.json / LICENSE.txt），这里不再额外写 .gitkeep。
        for arc_path, src_path in assets:
            zf.writestr(arc_path, src_path.read_bytes())
    return buf.getvalue()
