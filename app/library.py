"""模型提示词库 + 剪辑/修图软件工作流库 + 按素材来源决定产出。

- app/prompt_library/*.json：每个 AI 生成模型一份模板（结构、语言、长度、运镜词、负向词、参数写法）。
- app/edit_tool_library/*.json：每个剪辑/修图软件一份 AI 操控指令模板。
后端不调用大模型做素材分析：提示词由 MCP 智能体按库里的规则写好回传；
没有智能体写好的版本时，这里用智能体拆解出的结构化要素（analysis_slots）做模板填充兜底。
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

_BASE = Path(__file__).resolve().parent
PROMPT_DIR = _BASE / "prompt_library"
EDIT_DIR = _BASE / "edit_tool_library"

DEFAULT_MODEL = {"video": "kling", "image": "jimeng_image"}
DEFAULT_TOOL = {"video": "jianying", "image": "photoshop"}

SOURCE_KIND_LABEL = {"ai_generated": "AI 生成", "real_shot": "实拍", "hybrid": "虚实合成", "": "未判定"}

# 一层分类与素材来源一一对应（AI创作 / 实拍剪辑 / 虚实合成）
KIND_TO_L1 = {"ai_generated": "AI创作", "real_shot": "实拍剪辑", "hybrid": "虚实合成"}
L1_TO_KIND = {v: k for k, v in KIND_TO_L1.items()}
L1_LEGACY = {"电商视觉": "虚实合成", "视频剪辑": "实拍剪辑", "实拍后期": "实拍剪辑"}

CLASSIFY_RULE = (
    "素材来源三分类（决定一层分类）：\n"
    "• ai_generated → AI创作：画面主体与场景全部由 AI 生成（文生/图生视频、AI 绘图），没有真实拍摄画面。\n"
    "• real_shot → 实拍剪辑：全部是真实拍摄的画面（视频或图片）；只用 AI 做后期辅助（AI 配音、自动字幕、调色、去水印、补帧、超分）仍算实拍。\n"
    "• hybrid → 虚实合成：真实拍摄画面和 AI 生成画面同时出现，例如实拍人物/产品 + AI 生成背景或场景、实拍片段与 AI 生成镜头穿插、"
    "AI 换脸/AI 角色/AI 特效叠加在实拍上、AI 扩图或生成式填充改动了画面主体。\n"
    "判断要点：只要“AI 生成的画面内容”和“真实拍摄的画面内容”同时存在就是 hybrid，与占比无关；拿不准时按 hybrid 处理，并在 analysis_error 写明理由。\n"
    "hybrid 必须在 analysis_slots.segments 列出每段/每个元素的来源：[{start, end, kind: 'real' | 'ai', desc}]（图片按元素列，start/end 留空）。"
)


def normalize_l1(v) -> str:
    s = str(v or "").strip()
    return L1_LEGACY.get(s, s)


def align_l1_kind(item: dict) -> dict:
    """保证一层分类与素材来源一致：有来源就按来源定一层；只有一层就反推来源。"""
    item["l1"] = normalize_l1(item.get("l1"))
    kind = normalize_source_kind(item.get("source_kind"))
    if kind:
        item["source_kind"] = kind
        item["l1"] = KIND_TO_L1[kind]
    elif item.get("l1") in L1_TO_KIND:
        item["source_kind"] = L1_TO_KIND[item["l1"]]
    return item

_KIND_ALIASES = {
    "ai": "ai_generated", "ai_generated": "ai_generated", "aigc": "ai_generated", "ai生成": "ai_generated",
    "ai 生成": "ai_generated", "生成": "ai_generated",
    "real": "real_shot", "real_shot": "real_shot", "实拍": "real_shot", "真实拍摄": "real_shot",
    "拍摄": "real_shot", "真实": "real_shot", "photo": "real_shot", "footage": "real_shot",
    "hybrid": "hybrid", "mixed": "hybrid", "composite": "hybrid", "混合": "hybrid", "合成": "hybrid",
    "虚实合成": "hybrid", "双料": "hybrid", "ai+实拍": "hybrid", "实拍+ai": "hybrid", "ai合成": "hybrid",
    "ai创作": "ai_generated", "实拍剪辑": "real_shot", "实拍后期": "real_shot", "视频剪辑": "real_shot", "电商视觉": "hybrid",
}


def normalize_source_kind(v) -> str:
    s = str(v or "").strip().lower()
    return _KIND_ALIASES.get(s, s if s in ("ai_generated", "real_shot", "hybrid") else "")


# ---------- 实拍视频拆解：两类内容 + 必拆维度 ----------

CONTENT_TYPE_LABEL = {
    "event": "突发 / 不可重拍（只拆后期包装）",
    "staged": "可重拍（后期包装 + 拍摄手法）",
    "": "未判定",
}
CONTENT_TYPE_RULE = (
    "实拍 / 虚实视频先判断内容类型 content_type：\n"
    "• event（突发 / 不可重拍）：突发事件、街头冲突、意外抓拍、监控画面、新闻现场、偶发名场面等，客户无法照着重拍。"
    "只拆可以套到别的视频上的后期包装（字幕特效、贴纸特效、画面特效、配音音色、音效与 BGM、剪辑包装手法、文案套路），不拆拍摄手法。\n"
    "• staged（可重拍）：探店、摆拍、试吃美食、试用产品、试穿衣服、开箱、口播测评、剧情摆拍等。后期包装全部照拆，"
    "另外必须拆拍摄手法（镜头清单、机位运镜、出镜方式、产品展示、场景光线、表演与口播节奏），并给出客户能照着拍的拍摄脚本。\n"
    "拿不准按 staged 处理（多拆不吃亏），并在 content_type_reason 写明理由。"
)
_CT_ALIASES = {
    "event": "event", "突发": "event", "突发事件": "event", "不可重拍": "event", "不可复刻": "event", "unreproducible": "event",
    "news": "event", "抓拍": "event", "监控": "event",
    "staged": "staged", "可重拍": "staged", "可复刻": "staged", "reproducible": "staged", "摆拍": "staged", "探店": "staged",
}
# 后期包装必拆项（两类都要）
POST_KEYS = [
    ("editing_tricks", "剪辑包装手法"), ("visual_effects", "画面特效"), ("captions", "字幕特效"), ("stickers", "贴纸特效"),
    ("voice", "配音音色"), ("sfx", "音效"), ("bgm", "背景音乐"), ("narration", "配音叙事文案"),
]
# 可重拍类必拆项
SHOOT_KEYS = [
    ("shot_list", "镜头清单"), ("camera_setup", "机位与运镜"), ("talent", "出镜方式"), ("product_display", "产品展示方式"),
    ("scene_lighting", "场景与光线"), ("performance", "表演与口播节奏"), ("client_shoot_script", "给客户的拍摄脚本"),
]
MIN_WORKFLOW_CHARS = 200


def normalize_content_type(v) -> str:
    s = str(v or "").strip().lower()
    return _CT_ALIASES.get(s, "")


def _empty(v) -> bool:
    if v is None:
        return True
    if isinstance(v, str):
        return not v.strip()
    if isinstance(v, (list, tuple)):
        return not any(not _empty(x) for x in v)
    if isinstance(v, dict):
        return all(_empty(x) for x in v.values())
    return False


def needs_breakdown(item: dict) -> bool:
    return (item.get("media_type") == "video"
            and normalize_source_kind(item.get("source_kind")) in ("real_shot", "hybrid"))


def breakdown_gaps(item: dict) -> list[str]:
    """实拍 / 虚实视频回写后检查拆解是否完整，返回缺失项（中文说明）。其它素材返回空列表。"""
    if not needs_breakdown(item):
        return []
    sl = item.get("analysis_slots") if isinstance(item.get("analysis_slots"), dict) else {}
    gaps = []
    ct = normalize_content_type(sl.get("content_type"))
    if not ct:
        gaps.append("content_type（突发不可重拍 event / 可重拍 staged）")
    pp = sl.get("post_production") if isinstance(sl.get("post_production"), dict) else {}
    for k, label in POST_KEYS:
        if _empty(pp.get(k)):
            gaps.append(f"post_production.{k}（{label}）")
    if ct == "staged":
        sh = sl.get("shooting") if isinstance(sl.get("shooting"), dict) else {}
        for k, label in SHOOT_KEYS:
            if _empty(sh.get(k)):
                gaps.append(f"shooting.{k}（{label}）")
    wfs = item.get("edit_workflows") or {}
    longest = max([len(str((v or {}).get("text") if isinstance(v, dict) else v or "")) for v in wfs.values()] or [0])
    if longest < MIN_WORKFLOW_CHARS:
        gaps.append(f"edit_workflows（至少一个软件的完整执行指令，≥{MIN_WORKFLOW_CHARS} 字）")
    return gaps


def _fmt_entry(x) -> str:
    """把 {fit_scene, trigger, role, phase, xxx, ref_t, evidence} 排成一行（优先展示适配画面/触发时机，时间码仅作原片参考）。"""
    if isinstance(x, str):
        return x
    if not isinstance(x, dict):
        return str(x)
    role = str(x.get("role") or x.get("phase") or "").strip()
    fit = str(x.get("fit_scene") or x.get("trigger") or "").strip()
    ref_t = str(x.get("ref_t") or x.get("t") or x.get("time") or "").strip()
    ev = str(x.get("evidence") or "").strip()
    skip = ("fit_scene", "trigger", "role", "phase", "ref_t", "t", "time", "evidence")
    body = "；".join(
        f"{v}" if k in ("trick", "effect", "element", "sound", "text", "line", "shot") else f"{_FIELD_CN.get(k, k)}：{v}"
        for k, v in x.items() if k not in skip and not _empty(v)
    )
    if role and fit:
        prefix = f"【{role} · 适配：{fit}】"
    elif fit:
        prefix = f"【适配：{fit}】"
    elif role:
        prefix = f"【{role}】"
    else:
        prefix = ""
    ref_part = f"（原片参考 {ref_t}）" if ref_t and prefix else (f"{ref_t}  " if ref_t else "")
    ev_part = f"（{ev}）" if ev else ""
    if prefix:
        return f"{prefix}{body}{ref_part}{ev_part}"
    return f"{ref_part}{body}{ev_part}"


_FIELD_CN = {"fit_scene": "适配画面", "trigger": "触发时机", "ref_t": "原片参考", "role": "镜头角色", "phase": "叙事阶段",
             "applicable_scenes": "适配画面", "usage_rule": "套用规则",
             "how": "做法", "params": "参数", "position": "位置", "motion": "动效", "purpose": "作用", "style": "样式",
             "speaker": "说话人", "size": "景别", "camera": "机位/运镜", "talent": "人物", "duration": "建议时长",
             "source": "声音来源", "timbre": "音色", "pace": "语速", "emotion": "情绪", "mix": "混音",
             "tts_suggestion": "推荐配音音色", "bpm_feel": "节奏", "entry": "切入时机", "beat_sync": "卡点画面", "ducking": "人声闪避",
             "title_bar": "顶部标题条", "subtitle": "底部字幕", "emphasis": "关键词强调", "font": "字体", "structure": "叙事结构",
             "items": "屏幕花字/文案示例", "transcript": "叙事段落与原片参考", "copy_template": "可复用文案模板", "camera_setup": "机位与运镜",
             "product_display": "产品展示", "scene_lighting": "场景与光线", "performance": "表演与口播节奏", "client_shoot_script": "客户拍摄脚本"}


def _block(title: str, val, indent: str = "  ") -> list[str]:
    if _empty(val):
        return []
    out = [title]
    if isinstance(val, list):
        out += [indent + _fmt_entry(x) for x in val if not _empty(x)]
    elif isinstance(val, dict):
        for k, v in val.items():
            if _empty(v) or k == "evidence":
                continue
            if isinstance(v, list):
                out.append(f"{indent}{_FIELD_CN.get(k, k)}：")
                out += [indent * 2 + _fmt_entry(x) for x in v if not _empty(x)]
            else:
                out.append(f"{indent}{_FIELD_CN.get(k, k)}：{v}")
        if val.get("evidence"):
            out.append(f"{indent}（依据：{val['evidence']}）")
    else:
        out.append(indent + str(val))
    return out


def render_breakdown(item: dict) -> list[str]:
    """实拍 / 虚实视频的“拆解报告”部分（与用什么软件无关）。"""
    if not needs_breakdown(item):
        return []
    sl = item.get("analysis_slots") if isinstance(item.get("analysis_slots"), dict) else {}
    ct = normalize_content_type(sl.get("content_type"))
    pp = sl.get("post_production") if isinstance(sl.get("post_production"), dict) else {}
    lines = ["", "━━━━ 第一层 · 拆解报告（按适配画面拆解，跨剧情/跨时长可直接复用）━━━━",
             f"【内容类型】{CONTENT_TYPE_LABEL.get(ct, '未判定')}" + (f"：{sl['content_type_reason']}" if sl.get("content_type_reason") else "")]
    names = dict(POST_KEYS)
    order = ["editing_tricks", "visual_effects", "captions", "stickers", "voice", "sfx", "bgm"]
    letters = "ABCDEFGHIJ"
    n = 0
    for k in order:
        b = _block(f"【{letters[n]}. {names[k]}】", pp.get(k))
        if b:
            lines += b
            n += 1
    nar = pp.get("narration") if isinstance(pp.get("narration"), dict) else ({"transcript": pp.get("narration")} if pp.get("narration") else {})
    tr_auto = sl.get("transcript") if isinstance(sl.get("transcript"), dict) else {}
    if nar or tr_auto.get("segments"):
        lines.append(f"【{letters[n]}. 配音叙事文案】")
        n += 1
        rows = nar.get("transcript") if isinstance(nar.get("transcript"), list) else []
        if rows:
            lines += ["  " + _fmt_entry(x) for x in rows if not _empty(x)]
        elif tr_auto.get("segments"):
            lines.append(f"  （自动转写 · {tr_auto.get('engine') or ''}，未经智能体校对）")
            lines += [f"  {_tc(s.get('start') or 0)}  {s.get('text', '')}" for s in tr_auto["segments"][:80]]
        for k in ("structure", "copy_template"):
            if nar.get(k):
                lines.append(f"  {_FIELD_CN[k]}：{nar[k]}")
    if ct == "staged":
        sh = sl.get("shooting") if isinstance(sl.get("shooting"), dict) else {}
        b = _block(f"【{letters[n]}. 拍摄手法】", sh)
        if b:
            lines += b
    gaps = sl.get("breakdown_missing") or []
    if gaps:
        lines.append("【⚠ 待补充】" + "；".join(gaps))
    return lines


def _skills_line(sm: dict) -> str:
    line = f"【可用 Skills / MCP 操控方式】{sm.get('preferred') or ''}"
    links = [l for l in (sm.get("links") or []) if isinstance(l, dict) and l.get("url")]
    if links:
        line += "\n  安装 / 文档：" + "；".join(f"{l.get('name', '')}（{l.get('type', '')}）{l['url']}" for l in links)
    if sm.get("packages"):
        line += f"\n  可用组件 / 命令：{'、'.join(sm['packages'])}"
    return line


@lru_cache(maxsize=8)
def _load_dir(path: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for p in sorted(Path(path).glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("id"):
                out[d["id"]] = d
        except Exception:
            continue
    return out


def reload_libraries() -> None:
    _load_dir.cache_clear()


def _match_media(item_media, media: str) -> bool:
    if not media:
        return True
    if isinstance(item_media, list):
        return media in item_media or "both" in item_media
    return item_media in (media, "both")


def models(media: str = "") -> list[dict]:
    return [m for m in _load_dir(str(PROMPT_DIR)).values() if _match_media(m.get("media"), media)]


def tools(media: str = "") -> list[dict]:
    return [t for t in _load_dir(str(EDIT_DIR)).values() if _match_media(t.get("media"), media)]


def _find(lib: dict[str, dict], key: str) -> dict | None:
    k = (key or "").strip()
    if not k:
        return None
    if k in lib:
        return lib[k]
    kl = k.lower()
    for v in lib.values():
        if kl in (v["id"].lower(), str(v.get("name", "")).lower()) or kl in str(v.get("name", "")).lower():
            return v
    return None


def get_model(key: str) -> dict | None:
    return _find(_load_dir(str(PROMPT_DIR)), key)


def get_tool(key: str) -> dict | None:
    return _find(_load_dir(str(EDIT_DIR)), key)


def catalog() -> dict:
    return {
        "models": [{"id": m["id"], "name": m["name"], "media": m["media"], "lang": m.get("lang")} for m in models()],
        "tools": [{"id": t["id"], "name": t["name"], "media": t["media"]} for t in tools()],
        "defaults": {"model": DEFAULT_MODEL, "tool": DEFAULT_TOOL},
        "source_kinds": SOURCE_KIND_LABEL,
    }


def required_outputs(media_type: str, source_kind: str) -> dict:
    """按“图片/视频 × AI 生成/实拍”决定智能体需要产出什么。"""
    media = "video" if media_type == "video" else "image"
    kind = normalize_source_kind(source_kind)
    out = {
        "media_type": media,
        "source_kind": kind,
        "recreate_prompts": {"required": True, "targets": [m["id"] for m in models(media)],
                             "purpose": ("AI 复刻：按目标模型优化的生成提示词" if kind == "ai_generated"
                                         else "只写 AI 生成部分（segments 里 kind=ai 的镜头/元素）的生成提示词" if kind == "hybrid"
                                         else "用 AI 重新生成同款（图生/文生）的提示词")},
        "edit_workflows": {"required": kind in ("real_shot", "hybrid"), "targets": [t["id"] for t in tools(media)],
                           "purpose": ("AI 操控软件把实拍与 AI 生成部分抠像、合成、剪辑的工作流指令" if kind == "hybrid"
                                       else "AI 操控剪辑软件的剪辑工作流指令" if media == "video"
                                       else "AI 操控修图/排版软件的工作流指令")},
        "l1": KIND_TO_L1.get(kind, ""),
        "classify_rule": CLASSIFY_RULE,
    }
    if kind == "hybrid":
        out["segments_required"] = True
    if media == "video" and kind in ("real_shot", "hybrid", ""):
        out["breakdown"] = {
            "required": kind in ("real_shot", "hybrid"),
            "content_type_rule": CONTENT_TYPE_RULE,
            "post_production_keys": {k: v for k, v in POST_KEYS},
            "shooting_keys_when_staged": {k: v for k, v in SHOOT_KEYS},
            "evidence_rule": "每一条都标依据：看到 / 听到 / 推断。听不到、看不清的不要编，写“（推断）”。",
            "scene_match_rule": "【重要】post_production（A–H）与 shooting（I）禁止按原视频绝对时间线写死，必须写明 fit_scene（适配什么画面/语义/情绪节点时触发），原片时间点仅作为可选参考 ref_t，确保换剧情、换时长也能直接复用。",
            "edit_workflows_min_chars": MIN_WORKFLOW_CHARS,
            "check": "回写时后端会检查以上各项；缺项会被退回（ok=false, missing=[…]），补齐后再回写。"
                     "确实无法补齐（如视频无声）时传 accept_incomplete=true 并在 analysis_error 说明原因。",
        }
    if not kind:
        out["note"] = "请先按 classify_rule 判断 source_kind（ai_generated / real_shot / hybrid），一层分类会自动跟随。real_shot 与 hybrid 必须给出 edit_workflows，hybrid 还要给 analysis_slots.segments。"
    return out


def model_guide(key: str) -> dict | None:
    m = get_model(key)
    if not m:
        return None
    return {**m, "how_to_write": (
        f"为 {m['name']} 写提示词：语言 {m.get('lang')}，不超过 {m.get('max_chars')} 字符，"
        f"按 {' → '.join(m.get('structure') or [])} 的顺序组织。"
        + ("负向提示词：" + (m['negative'].get('default') or m['negative'].get('syntax') or '支持') if (m.get('negative') or {}).get('supported') else "不支持负向提示词，只描述想要的画面。")
        + f" 参数写法：{(m.get('params') or {}).get('syntax', '')}"
    )}


def tool_guide(key: str) -> dict | None:
    t = get_tool(key)
    if not t:
        return None
    return {**t, "how_to_write": (
        f"为 {t['name']} 写一份 AI 操控指令（这是“第二层·执行指令”，第一层拆解报告写在 post_production / shooting 里）。"
        "开头用 agent_preamble 交代角色；content_type=event（突发不可重拍）时，目标是把客户自己的素材套上同款包装，不写重拍场景；"
        "content_type=staged（可重拍）时先写“拍摄脚本”（按镜头角色与适配画面写清：拍什么、景别、机位运镜、人物动作与台词、建议时长，不写死绝对时间码），再写剪辑。"
        "剪辑部分按“新建项目→导入素材→按新脚本叙事阶段自动切段（钩子/痛点/原理/佐证/收尾，兼容任意时长与剧情）→按适配画面自动套用剪辑包装手法（回放/定格/慢放/局部放大）→按适配画面叠画面特效→按语义节点配字幕特效（标题条/底部字幕/关键词强调）"
        "→按适配画面配贴纸特效→配音（音色/语速/情绪，给出该软件里的具体音色或 TTS）→按触发事件加音效（而非原片死秒数）→按画面情绪配 BGM 与人声闪避→调色→导出”逐步写清，"
        f"每步写出在该软件里的具体菜单 / 组件 / API（参考 ops）。不少于 {MIN_WORKFLOW_CHARS} 字。"
        "Skills / MCP 只写可公开访问的 GitHub 或官网地址（见 skills_mcp.links），不要写本机路径。"
        if t.get("media") == "video" else
        f"为 {t['name']} 写一份 AI 操控指令：开头交代角色，然后按“新建画布→置入素材→抠图→修图→调色→排版→文字→装饰→导出”逐步写清，每步写出具体操作（参考 ops）。"
    )}


# ---------- 模板填充兜底 ----------

# 文件名只认 ASCII 名（中文句子里没有空格分隔，无法判断中文文件名从哪开始）；中文文件名请填到“素材文件名”栏
FILE_RE = re.compile(r"(?<![A-Za-z0-9_\-.])[A-Za-z0-9_\-]+\.(?:jpg|jpeg|png|webp|gif|heic|mp4|mov|m4v|avi|mkv|psd|pdf)(?![A-Za-z0-9])", re.I)


def extract_filenames(text: str) -> list[str]:
    return list(dict.fromkeys(FILE_RE.findall(text or "")))


def _slots(item: dict, lang: str) -> dict:
    s = item.get("analysis_slots") or {}
    if not isinstance(s, dict):
        s = {}
    src = s.get("en") if lang == "en" and isinstance(s.get("en"), dict) else s
    base_prompt = (item.get("prompt") or "").strip()
    return {
        "subject": src.get("subject") or item.get("title") or base_prompt[:60] or "主体",
        "action": src.get("action") or "",
        "scene": src.get("scene") or "",
        "camera": src.get("camera") or item.get("editing_technique") or "",
        "lighting": src.get("lighting") or "",
        "style": src.get("style") or item.get("l3") or "",
        "mood": src.get("mood") or "",
        "audio": src.get("audio") or item.get("voice_tone") or "",
        "aspect": src.get("aspect") or "9:16",
    }


def _fill(template: str, slots: dict) -> str:
    """只替换 {字段名} 占位符（不用 str.format，模板文件可被编辑，避免格式化注入）。"""
    return re.sub(r"\{(\w+)\}", lambda m: str(slots.get(m.group(1), "")), template or "")


def _client_line(requirement: str, files: list[str] | None, lang: str) -> str:
    files = [f for f in (files or []) if f]
    if not requirement and not files:
        return ""
    if lang == "en":
        parts = []
        if files:
            parts.append(f"Use the client's assets {', '.join(files)} as the main subject/reference image")
        if requirement:
            parts.append(f"client request (translate if needed): {requirement}")
        return "; ".join(parts) + "."
    parts = []
    if files:
        parts.append(f"以客户提供的 {'、'.join(files)} 作为主体/参考图（图生图/参考图模式，保持产品外观一致）")
    if requirement:
        parts.append(f"客户要求：{requirement}")
    return "；".join(parts) + "。"


# ---------- 提示词质量评分 + 长提示词裁剪（参考 Google Veo / Midjourney / Runway 官方提示词结构与
#   GitHub 开源提示词工程实践：subject→action→scene→camera→lighting→style(→audio) 的槽位顺序，
#   以及"负向提示词需覆盖常见崩坏点"的通用经验）----------

# 常见质量缺陷关键词：中英文都检查一遍，命中就扣分并给出整改提示
_QUALITY_BAD_WORDS = ("非常精美", "超级好看", "很高级", "很好看", "amazing quality", "very beautiful",
                      "高级感十足")
# 结构槽位关键词（用于粗粒度检测模板是否覆盖了官方推荐的核心维度，而非语义级校验）
_SLOT_HINTS = {
    "subject": ("主体", "subject", "人物", "产品"),
    "action": ("动作", "动态", "action", "动态/状态", "状态"),
    "scene": ("场景", "环境", "scene", "setting", "environment"),
    "camera": ("镜头", "运镜", "camera", "构图", "composition", "景别"),
    "lighting": ("光", "lighting", "布光", "光影"),
    "style": ("风格", "style", "质感", "渲染"),
}


def score_prompt_quality(text: str, model_key: str = "", negative: str = "") -> dict:
    """对一条复刻提示词做可量化打分（0-100）+ 具体问题清单，用于前端/MCP 展示，不影响主流程。

    评分维度（参考 Veo/Midjourney/Runway 官方 prompt 指南与开源 prompt-engineering 仓库总结的通用经验）：
    1. 占位符覆盖：是否用 {{xxx}} / {XXX} 把具体品牌/店铺抽象成了可替换槽位；
    2. 槽位顺序覆盖：主体/动作/场景/镜头/光线/风格 六个核心槽位命中了几个；
    3. 长度：是否超出该模型官方建议的 max_chars（超出的模型更容易被截断或降权）；
    4. 负向提示词：模型支持负向时是否给了负向提示词，且覆盖了常见崩坏点（肢体/文字/水印/畸变等）；
    5. 空泛形容词：是否出现"很高级/超级好看"这类无法被模型理解为具体参数的废话。
    """
    t = (text or "").strip()
    issues: list[str] = []
    score = 100
    if not t:
        return {"score": 0, "issues": ["提示词为空"], "checks": {}}
    has_placeholder = bool(re.search(r"\{\{[^{}]{1,30}\}\}|\{[A-Z_]{2,20}\}", t))
    if not has_placeholder:
        score -= 20
        issues.append("没有 {{占位符}}，可能把具体品牌/店铺写死了，无法直接套壳复用")
    t_low = t.lower()
    hit_slots = [k for k, words in _SLOT_HINTS.items() if any(w.lower() in t_low for w in words)]
    slot_coverage = len(hit_slots) / len(_SLOT_HINTS)
    if slot_coverage < 0.5:
        score -= 20
        issues.append(f"只覆盖了 {len(hit_slots)}/{len(_SLOT_HINTS)} 个核心槽位（主体/动作/场景/镜头/光线/风格），建议补齐")
    m = get_model(model_key) if model_key else None
    max_chars = int((m or {}).get("max_chars") or 0)
    if max_chars and len(t) > max_chars:
        score -= 15
        issues.append(f"超出 {m['name']} 官方建议长度（{len(t)}/{max_chars} 字符），建议精简或分段生成")
    neg_supported = bool((m or {}).get("negative", {}).get("supported")) if m else None
    if neg_supported and not (negative or "").strip():
        score -= 15
        issues.append(f"{m['name']} 支持负向提示词但未填写，建议补充防崩坏负向词")
    elif neg_supported and negative:
        neg_low = negative.lower()
        bad_cov = sum(1 for kw in ("手", "hand", "文字", "text", "水印", "watermark") if kw in neg_low)
        if bad_cov == 0:
            score -= 5
            issues.append("负向提示词未覆盖常见崩坏点（畸形手指/乱码文字/水印），建议补充")
    hit_bad = [w for w in _QUALITY_BAD_WORDS if w.lower() in t_low]
    if hit_bad:
        score -= 10 * len(hit_bad)
        issues.append("出现空泛形容词（" + "、".join(hit_bad) + "），建议换成具体做法/参数")
    score = max(0, min(100, score))
    return {"score": score, "issues": issues, "checks": {
        "has_placeholder": has_placeholder, "slot_coverage": round(slot_coverage, 2),
        "hit_slots": hit_slots, "within_max_chars": (not max_chars) or len(t) <= max_chars,
        "negative_supported": neg_supported, "has_negative": bool((negative or "").strip()),
    }}


def _smart_truncate(text: str, max_chars: int) -> str:
    """超长提示词裁剪：不在 {{占位符}} 或 {XXX} 中间硬切，优先退到最近的逗号/顿号/句号边界，
    保留最前面的主体与核心信息（多数生成模型对靠前的 token 赋权更高）。"""
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    # 若切断点落在占位符内部，退回到该占位符开始之前
    last_open = cut.rfind("{")
    if last_open != -1 and cut.rfind("}") < last_open:
        cut = cut[:last_open]
    # 再退到最近的分隔符，避免把一个短语从中间切断
    m2 = re.search(r"[，。,.;；、]\s*$", cut) or None
    if not m2:
        boundary = max(cut.rfind("，"), cut.rfind(","), cut.rfind("；"), cut.rfind(";"), cut.rfind("。"))
        if boundary > max_chars * 0.6:
            cut = cut[: boundary + 1]
    return cut.rstrip(" ，,")


def render_recreate_prompt(item: dict, model_key: str, requirement: str = "", files: list[str] | None = None) -> dict:
    """返回 {model, model_name, text, negative, params, source}。优先用智能体写好的版本。"""
    m = get_model(model_key) or get_model(DEFAULT_MODEL.get(item.get("media_type") or "image", "kling"))
    if not m:
        return {"model": model_key, "text": item.get("prompt") or "", "source": "base_prompt"}
    lang = "en" if m.get("lang") == "en" else "zh"
    stored = (item.get("recreate_prompts") or {}).get(m["id"])
    stored_text = stored.get("text") if isinstance(stored, dict) else (stored or "")
    sl_raw = item.get("analysis_slots") if isinstance(item.get("analysis_slots"), dict) else {}
    neg = (m.get("negative") or {}).get("default", "") if (m.get("negative") or {}).get("supported") else ""
    if (m.get("negative") or {}).get("supported") and sl_raw.get("negative_prompt"):
        neg = f"{sl_raw['negative_prompt']}" + (f", {neg}" if neg else "")
    if isinstance(stored, dict) and stored.get("negative"):
        neg = stored["negative"]
    client = _client_line(requirement, files, lang)
    ais = sl_raw.get("ai_production_spec") if isinstance(sl_raw.get("ai_production_spec"), dict) else {}
    ics = sl_raw.get("image_commercial_spec") if isinstance(sl_raw.get("image_commercial_spec"), dict) else {}
    if stored_text:
        text = stored_text + ((" " if lang == "en" else "") + client if client else "")
        out = {"model": m["id"], "model_name": m["name"], "text": text.strip(), "negative": neg,
               "quality": score_prompt_quality(text, m["id"], neg),
               "params": m.get("params"), "source": "agent", "lang": m.get("lang")}
        if ais:
            out["ai_production_spec"] = ais
        if ics:
            out["image_commercial_spec"] = ics
        return out
    sl = _slots(item, lang)
    if lang == "en" and sl_raw.get("en_prompt_template"):
        text = str(sl_raw["en_prompt_template"]).strip()
    elif lang == "zh" and sl_raw.get("cn_prompt_template"):
        text = str(sl_raw["cn_prompt_template"]).strip()
    else:
        text = _fill(m.get("template") or "", sl) or (item.get("prompt") or "")
        text = re.sub(r"(，|,|\.|。)\s*(?=(，|,|\.|。))", "", text)
        text = re.sub(r"[：:]\s*[。.]", "。", text).strip(" ，,")
        base = (item.get("prompt") or "").strip()
        if base and lang != "en" and base not in text:
            text = f"{text} 参考画面：{base}"
    note = ""
    if lang == "en" and not (sl_raw.get("en_prompt_template") or isinstance(sl_raw.get("en"), dict)):
        note = "该模型建议英文提示词：当前为中文要素填充，请让智能体按 get_prompt_guide 生成英文版。"
    if normalize_source_kind(item.get("source_kind")) == "hybrid":
        ai_parts = [str(sg.get("desc") or "") for sg in (_segments(item)) if sg.get("kind") == "ai" and sg.get("desc")]
        if ai_parts:
            text = f"{text} 仅生成 AI 部分：{'；'.join(ai_parts)}" if lang != "en" else f"{text} Generate only the AI parts: {'; '.join(ai_parts)}"
        note = (note + " " if note else "") + "虚实合成素材：此提示词只用于生成 AI 部分，实拍部分按剪辑工作流合成。"
    if client:
        text = f"{text} {client}"
    if ais:
        extra_note = "；".join(x for x in (
            f"推荐链路：{ais.get('recommended_workflow')}" if ais.get("recommended_workflow") else "",
            f"排版留白：{ais.get('text_layout_tip')}" if ais.get("text_layout_tip") else "",
        ) if x)
        if extra_note:
            note = (note + " " if note else "") + extra_note
    if ics:
        extra_img = "；".join(x for x in (
            f"用途画幅：{ics.get('usage_type')}" if ics.get("usage_type") else "",
            f"留白安全区：{ics.get('text_safe_zone')}" if ics.get("text_safe_zone") else "",
            f"客户素材：{ics.get('client_material_needed')}" if ics.get("client_material_needed") else "",
        ) if x)
        if extra_img:
            note = (note + " " if note else "") + extra_img
    if len(text) > int(m.get("max_chars") or 2000):
        text = _smart_truncate(text, int(m["max_chars"]))
    out = {"model": m["id"], "model_name": m["name"], "text": text.strip(), "negative": neg,
           "params": m.get("params"), "source": "template", "note": note, "lang": m.get("lang")}
    out["quality"] = score_prompt_quality(out["text"], m["id"], neg)
    if ais:
        out["ai_production_spec"] = ais
    if ics:
        out["image_commercial_spec"] = ics
    return out


def _segments(item: dict) -> list:
    sl = item.get("analysis_slots") or {}
    seg = sl.get("segments") if isinstance(sl, dict) else None
    return [x for x in seg if isinstance(x, dict)] if isinstance(seg, list) else []


def _tc(sec: float) -> str:
    sec = max(0, int(round(sec)))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def _platform_spec(platform: str, media: str) -> dict:
    p = platform or ""
    if "3:4" in p or "小红书" in p:
        return {"ratio": "3:4", "res": "1080×1440"}
    if "1:1" in p or "主图" in p or "淘宝" in p:
        return {"ratio": "1:1", "res": "1080×1080" if media == "video" else "800×800"}
    if "长图" in p or "详情" in p:
        return {"ratio": "750 宽长图", "res": "750×不限"}
    return {"ratio": "9:16", "res": "1080×1920"}


def _one_line(v, limit: int = 160) -> str:
    """把拆解里的某一项压成一行，给执行步骤引用。"""
    if _empty(v):
        return ""
    if isinstance(v, list):
        s = "；".join(_fmt_entry(x) for x in v[:6] if not _empty(x))
    elif isinstance(v, dict):
        s = "；".join(f"{_FIELD_CN.get(k, k)}：{_fmt_entry(x) if not isinstance(x, list) else '、'.join(_fmt_entry(y) for y in x[:4])}"
                     for k, x in v.items() if not _empty(x) and k != "evidence")
    else:
        s = str(v)
    return s if len(s) <= limit else s[:limit] + "…"


def _video_steps(item: dict, t: dict, files: list[str], spec: dict) -> list[str]:
    ops = t.get("ops") or {}
    sl = item.get("analysis_slots") if isinstance(item.get("analysis_slots"), dict) else {}
    pp = sl.get("post_production") if isinstance(sl.get("post_production"), dict) else {}
    sh = sl.get("shooting") if isinstance(sl.get("shooting"), dict) else {}
    ct = normalize_content_type(sl.get("content_type"))
    dur = float(item.get("duration") or 15) or 15
    dur = min(max(dur, 6), 60)
    fr = (sl.get("frames") or {}) if isinstance(sl.get("frames"), dict) else {}
    timeline = sl.get("timeline") if isinstance(sl.get("timeline"), list) else None
    lines: list[str] = []
    if ct == "event":
        lines.append("【执行思路】原片是突发 / 不可重拍内容：不要重拍原场景。用客户自己的素材（或客户提供的同类现场片段），"
                     "套上下面同款的剪辑包装、画面特效、字幕、贴纸、配音、音效与 BGM。")
    elif ct == "staged":
        lines.append("【执行思路】原片可重拍：先按“拍摄脚本”让客户拍素材，再按下面步骤剪辑，后期包装与原片保持同款。")
        script = sh.get("client_shoot_script") or sh.get("shot_list")
        if not _empty(script):
            lines += _block("【0. 拍摄脚本（发给客户照着拍）】", script if isinstance(script, list) else [script])
            for k in ("camera_setup", "talent", "product_display", "scene_lighting", "performance"):
                if sh.get(k):
                    lines.append(f"  {_FIELD_CN.get(k, k)}：{_one_line(sh[k], 200)}")
    lines += [f"【1. 新建项目】{ops.get('project', '')}。比例 {spec['ratio']}，分辨率 {spec['res']}，30fps。",
              f"【2. 导入素材】{ops.get('import', '')}。" + (f"素材：{'、'.join(files)}。" if files else "")]
    lines.append("【3. 叙事结构与画面匹配（不绑定原片死时间码，按新视频实际剧情与时长伸缩）】" + ops.get("cut", ""))
    if timeline:
        for seg in timeline:
            phase = seg.get("phase") or seg.get("fit_scene") or f"{seg.get('start', '')}-{seg.get('end', '')}".strip("-")
            lines.append(f"  【{phase}】{seg.get('desc', '')}")
    else:
        a, b = 0, min(3, dur * 0.2)
        c = dur * 0.75
        lines += [f"  【开场钩子段】（原片参考 {_tc(a)}-{_tc(b)}）{fr.get('start') or '抛出强反差/痛点问题，用中景或强冲击画面 + 大字标题吸睛'}",
                  f"  【核心展开/佐证段】（原片参考 {_tc(b)}-{_tc(c)}）{fr.get('middle') or '口播推进时切中近景，讲原理或举证时穿插图示/实操 B-roll'}",
                  f"  【收尾转化段】（原片参考 {_tc(c)}-{_tc(dur)}）{fr.get('end') or '金句总结 / 反转 / 行动引导，配收尾特效定格'}"]
    if normalize_source_kind(item.get("source_kind")) == "hybrid":
        segs = _segments(item)
        lines.append("【3+. 虚实合成】先用 AI 生成下列 AI 镜头/元素（提示词见复刻包），再与实拍素材合成：" + ops.get("composite", ""))
        for sg in segs:
            lines.append(f"  {sg.get('start', '')}-{sg.get('end', '')} [{'AI 生成' if sg.get('kind') == 'ai' else '实拍'}] {sg.get('desc', '')}")
        if not segs:
            lines.append("  （智能体未给出 segments：请对照关键帧标出哪些镜头/元素是 AI 生成，哪些是实拍）")
    def pick(key, fallback):
        return _one_line(pp.get(key)) or fallback
    lines += [
        f"【4. 剪辑包装手法】按适配画面自动触发：{pick('editing_tricks', item.get('editing_technique') or '快剪卡点')}。{ops.get('transition', '')}；{ops.get('speed', '')}",
        f"【5. 画面特效】按适配画面自动触发：{pick('visual_effects', '在重点强调、转场或情绪高点画面添加推近/遮罩/震屏/慢放等')}",
        f"【6. 字幕特效】按语义节点自动触发：{pick('captions', item.get('subtitle_style') or '大字描边字幕')}。{ops.get('captions', '')}",
        f"【7. 贴纸特效】按适配画面自动触发：{pick('stickers', item.get('sticker_style') or '按适配画面加常驻铭牌或强调贴纸')}。{ops.get('stickers', '')}",
        f"【8. 配音】按情绪与画面匹配：{pick('voice', item.get('voice_tone') or '按原片音色')}。{ops.get('tts', '')}",
        f"【9. 音效】按画面/花字/转场事件触发：{pick('sfx', '在转场、大花字弹出、反转点自动对齐音效')}",
        f"【10. BGM 卡点】按口播/空镜动态调整：{pick('bgm', '')}。{ops.get('music', '')}",
        f"【11. 调色】参考风格：{item.get('l3') or '写实'}。{ops.get('color', '')}",
        f"【12. 导出】{ops.get('export', '')}",
    ]
    nar = pp.get("narration") if isinstance(pp.get("narration"), dict) else {}
    if nar.get("copy_template"):
        lines.append(f"【文案模板（换客户内容）】{nar['copy_template']}")
    if sl.get("hook_formula"):
        lines.append(f"【口播/标题钩子公式】{sl['hook_formula']}")
    if sl.get("storyboard_template"):
        lines.append(f"【15秒通用分镜骨架】{sl['storyboard_template']}")
    hs = sl.get("hybrid_spec") if isinstance(sl.get("hybrid_spec"), dict) else {}
    if hs:
        lines += [
            f"【客户实拍层清单】{hs.get('real_shot_checklist') or '—'}（客户配合门槛：{hs.get('client_threshold') or '—'}）",
            f"【AI 加工层与切换】介入模式：{hs.get('ai_intervention_mode') or '无'}；AI 任务：{hs.get('ai_generation_task') or '无'}；切换机关：{hs.get('transition_trigger') or '无'}",
            f"【防穿帮约束】{hs.get('consistency_anchor') or '—'}",
        ]
    return lines


def render_edit_workflow(item: dict, tool_key: str, requirement: str = "", files: list[str] | None = None,
                         platform: str = "") -> dict:
    """视频（实拍 / 虚实）= 第一层拆解报告 + 第二层执行指令；图片 = 修图排版步骤。"""
    media = "video" if item.get("media_type") == "video" else "image"
    t = get_tool(tool_key) or get_tool(DEFAULT_TOOL[media])
    if not t:
        return {"tool": tool_key, "text": item.get("edit_workflow") or "", "source": "none"}
    stored = (item.get("edit_workflows") or {}).get(t["id"])
    stored_text = stored.get("text") if isinstance(stored, dict) else (stored or "")
    files = [f for f in (files or []) if f]
    head = [f"【角色】{t.get('agent_preamble', '')}",
            f"【参考素材】《{item.get('title') or '参考案例'}》" + (f"（原片：{item['source_url']}）" if item.get("source_url") else ""),
            f"【主题】{item.get('theme') or '—'}"]
    if requirement:
        head.append(f"【客户需求】{requirement}")
    if files:
        head.append("【客户素材】" + "；".join(f"{f}：按需求放入对应镜头/位置" for f in files))
    sm = t.get("skills_mcp") or {}
    if isinstance(sm, dict) and (sm.get("preferred") or sm.get("packages") or sm.get("links")):
        head.append(_skills_line(sm))
    spec = _platform_spec(platform, media)
    sl = item.get("analysis_slots") or {}
    if media == "video":
        breakdown = render_breakdown(item)
        title2 = f"━━━━ 第二层 · 执行指令（{t['name']}）━━━━" if breakdown else ""
        if stored_text:
            lines = head + breakdown + ["", title2, stored_text] if title2 else head + ["", stored_text]
            if len(stored_text) < MIN_WORKFLOW_CHARS:
                lines += ["", "（智能体写的执行指令过短，下面附上按拆解自动生成的通用步骤）"] + _video_steps(item, t, files, spec)
            return {"tool": t["id"], "tool_name": t["name"], "text": "\n".join(x for x in lines if x is not None),
                    "source": "agent"}
        lines = head + breakdown + ["", title2 or "", *_video_steps(item, t, files, spec)]
    else:
        if stored_text:
            return {"tool": t["id"], "tool_name": t["name"], "text": "\n".join(head + ["", stored_text]),
                    "source": "agent"}
        ops = t.get("ops") or {}
        lines = list(head)
        lines += ["", f"【1. 新建画布】{ops.get('project', '')}。比例 {spec['ratio']}，尺寸 {spec['res']}。",
                  f"【2. 置入素材】{ops.get('import', '置入客户素材')}" + (f"：{'、'.join(files)}" if files else ""),
                  f"【3. 抠图】{ops.get('cutout', '')}",
                  f"【4. 修图】{ops.get('retouch', '')}",
                  *([f"【4+. 虚实合成】AI 生成元素：{'；'.join(str(sg.get('desc', '')) for sg in _segments(item) if sg.get('kind') == 'ai') or '按参考图判断'}。{ops.get('composite', '')}"]
                    if normalize_source_kind(item.get("source_kind")) == "hybrid" else []),
                  f"【5. 调色】参考风格：{item.get('l3') or '写实'}。{ops.get('color', '')}",
                  f"【6. 排版】参考原图构图：{(sl.get('composition') if isinstance(sl, dict) else '') or item.get('prompt', '')[:80]}。{ops.get('layout', '')}",
                  f"【7. 文字】{ops.get('text', '')}",
                  f"【8. 装饰】{ops.get('stickers', '')}",
                  f"【9. 导出】{ops.get('export', '')}"]
        ics = sl.get("image_commercial_spec") if isinstance(sl, dict) and isinstance(sl.get("image_commercial_spec"), dict) else {}
        if ics:
            lines += [
                f"【商业用途与构图】{ics.get('usage_type') or '—'} ｜ {ics.get('composition_and_focus') or '—'}",
                f"【配色与布光】{ics.get('color_and_lighting') or '—'} ｜ 工艺：{ics.get('product_integration_mode') or '—'}",
                f"【文字安全区与排版】{ics.get('text_safe_zone') or '—'}",
                f"【精修排版要点】{ics.get('retouch_and_design_steps') or '—'}",
                f"【客户接单素材要求】{ics.get('client_material_needed') or '—'}",
            ]
    lines.append("【执行要求】每步完成后截图/汇报；素材缺失或需求不明确时先停下来询问创作者，不要自行编造。")
    if t.get("note"):
        lines.append(f"（模板说明：{t['note']}）")
    return {"tool": t["id"], "tool_name": t["name"], "text": "\n".join(lines), "source": "template"}


def build_pack(item: dict, requirement: str = "", files: list[str] | None = None, model: str = "",
               tool: str = "", platform: str = "") -> dict:
    """单个素材的对内执行包：按来源决定给复刻提示词还是剪辑/修图工作流（实拍两者都给）。"""
    media = "video" if item.get("media_type") == "video" else "image"
    kind = normalize_source_kind(item.get("source_kind"))
    pack = {"item_id": item.get("id"), "media_type": media, "source_kind": kind,
            "source_kind_label": SOURCE_KIND_LABEL.get(kind, "未判定")}
    pack["recreate"] = render_recreate_prompt(item, model or DEFAULT_MODEL[media], requirement, files)
    if kind != "ai_generated":
        pack["edit_workflow"] = render_edit_workflow(item, tool or DEFAULT_TOOL[media], requirement, files, platform)
    return pack



# ---------- 原始提示词保留 + 自动占位符模板化 ----------

# 这些来源的提示词视为“原文”：一字不改保存在 original_prompt，智能体回写不能覆盖，prompt_source 锁定
ORIGINAL_SOURCES = ("用户提供原文", "原帖原文", "原帖自带提示词", "创作者填写", "客户提供原文")
PLACEHOLDER_RE = re.compile(r"\{\{[^{}]{1,30}\}\}")
_PRICE_RE = re.compile(r"(?:[¥￥]\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:元|块钱|块)(?:/\S{1,4})?|\d+(?:\.\d)?\s*折|第[二三四五六七八九十\d]+件半价)")
_QUOTE_RE = re.compile(r"[“「『\"]([^”」』\"]{1,24})[”」』\"]")


def is_original_source(src: str) -> bool:
    s = str(src or "").strip()
    return bool(s) and any(s.startswith(x) for x in ORIGINAL_SOURCES)


def has_placeholders(text: str) -> bool:
    return bool(PLACEHOLDER_RE.search(text or ""))


def templatize_prompt(text: str, item: dict | None = None) -> tuple[str, list[str]]:
    """把具体商品、场景、店名、价格、画面文字替换成 {{占位符}}，得到可跨行业复刻的模板（纯规则，不调用 AI）。

    已经带占位符的文本原样返回。返回 (模板文本, 使用到的占位符列表)。
    """
    text = str(text or "").strip()
    if not text:
        return "", []
    if has_placeholders(text):
        return text, list(dict.fromkeys(PLACEHOLDER_RE.findall(text)))
    item = item or {}
    sl = item.get("analysis_slots") if isinstance(item.get("analysis_slots"), dict) else {}
    pairs: list[tuple[str, str]] = []

    def add(val, ph):
        for v in (val if isinstance(val, (list, tuple)) else [val]):
            v = str(v or "").strip(" ，,。.")
            if 2 <= len(v) <= 30:
                pairs.append((v, ph))
    add(sl.get("subject"), "{{核心主体}}")
    add(sl.get("product"), "{{核心主体}}")
    add(sl.get("scene"), "{{环境场景}}")
    add(sl.get("action"), "{{核心动态}}")
    add(sl.get("brand") or item.get("author"), "{{品牌/店名}}")
    add(sl.get("shop_name"), "{{品牌/店名}}")
    add(sl.get("selling_point"), "{{核心卖点}}")
    l2 = str(item.get("l2") or "")
    if l2 and l2 != "通用":
        add(l2, "{{店铺类型}}")
    out = text
    for val, ph in sorted(pairs, key=lambda x: len(x[0]), reverse=True):
        if val in out:
            out = out.replace(val, ph)
    out = _PRICE_RE.sub("{{价格/优惠}}", out)
    out = _QUOTE_RE.sub("“{{画面文字}}”", out)
    used = list(dict.fromkeys(PLACEHOLDER_RE.findall(out)))
    if not used:
        # 没有可识别的具体元素：在开头挂一个主体占位，提示复刻时替换主体
        out = f"{{{{核心主体}}}}，{out}"
        used = ["{{核心主体}}"]
    return out, used


def apply_prompt_rules(item: dict, data: dict, actor: str = "agent") -> dict:
    """统一处理 prompt / original_prompt / prompt_source / cn_prompt_template：

    1. 原文保留：original_prompt 一旦有值，智能体回写不能修改；智能体写的 prompt 存到 analysis_slots.agent_prompt，
       展示用的 prompt 仍是原文。只有创作者（actor='creator'）能改原文。
    2. prompt_source 不被覆盖：已有来源时，智能体回写不改它；prompt 为空时才由本次写入者设定。
    3. 自动模板化：没有智能体给的 cn_prompt_template 时，用原文（没有原文就用 prompt）按规则生成带 {{占位符}} 的模板，
       标记 cn_prompt_template_source='auto'；后续有了更多结构化要素会重新生成；智能体/创作者给的模板不被自动覆盖。
    """
    data = data or {}
    slots = dict(item.get("analysis_slots") or {}) if isinstance(item.get("analysis_slots"), dict) else {}
    orig = str(item.get("original_prompt") or "").strip()
    new_orig = str(data.get("original_prompt") or "").strip()
    if new_orig and (not orig or actor == "creator"):
        orig = new_orig
        item["original_prompt"] = orig
        item["prompt"] = orig
        src = str(data.get("prompt_source") or "").strip()
        item["prompt_source"] = src if is_original_source(src) else ("原帖原文" if actor == "agent" else "创作者填写")
    new_prompt = str(data.get("prompt") or "").strip() if "prompt" in data and data.get("prompt") is not None else None
    if new_prompt is not None:
        if orig and actor != "creator":
            if new_prompt and new_prompt != orig:
                slots["agent_prompt"] = new_prompt
            item["prompt"] = orig
        else:
            had_prompt = bool(str(item.get("prompt") or "").strip())
            item["prompt"] = new_prompt
            if actor == "creator" and orig and new_prompt:
                item["original_prompt"] = new_prompt
                orig = new_prompt
            if actor == "creator" and data.get("prompt_source"):
                item["prompt_source"] = str(data["prompt_source"])
            elif not had_prompt or not item.get("prompt_source"):
                item["prompt_source"] = str(data.get("prompt_source") or ("智能体拆解" if actor == "agent" else "创作者填写"))
    elif orig and not item.get("prompt"):
        item["prompt"] = orig
    if orig and not is_original_source(item.get("prompt_source")):
        item["prompt_source"] = "原帖原文"
    if not item.get("prompt") and slots.get("cn_prompt_template"):
        item["prompt"] = slots["cn_prompt_template"]
        if not item.get("prompt_source"):
            item["prompt_source"] = "智能体模板"
    # 模板
    if data.get("cn_prompt_template"):
        slots["cn_prompt_template_source"] = "agent" if actor == "agent" else "creator"
    if slots.get("cn_prompt_template") and slots.get("cn_prompt_template_source") not in ("auto", None, ""):
        pass
    else:
        base = orig or str(item.get("prompt") or "").strip()
        if base:
            tpl, used = templatize_prompt(base, {**item, "analysis_slots": slots})
            slots["cn_prompt_template"] = tpl
            slots["cn_prompt_template_source"] = "auto"
            slots["template_placeholders"] = used
    if slots:
        item["analysis_slots"] = slots
    return item
