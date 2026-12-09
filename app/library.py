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


@lru_cache(maxsize=1)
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


def models(media: str = "") -> list[dict]:
    return [m for m in _load_dir(str(PROMPT_DIR)).values() if not media or m.get("media") == media]


def tools(media: str = "") -> list[dict]:
    return [t for t in _load_dir(str(EDIT_DIR)).values() if not media or t.get("media") == media]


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
        f"为 {t['name']} 写一份 AI 操控指令：开头用 agent_preamble 交代角色，然后按“新建项目→导入素材→时间线分段（带时间码）"
        "→转场→字幕→配音→贴纸包装→音乐卡点→调色→导出”逐步写清，每步写出在该软件里的具体操作（参考 ops）。"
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
        text = text[: int(m["max_chars"])]
    out = {"model": m["id"], "model_name": m["name"], "text": text.strip(), "negative": neg,
           "params": m.get("params"), "source": "template", "note": note, "lang": m.get("lang")}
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


def render_edit_workflow(item: dict, tool_key: str, requirement: str = "", files: list[str] | None = None,
                         platform: str = "") -> dict:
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
    if isinstance(sm, dict) and (sm.get("preferred") or sm.get("packages")):
        sm_line = f"【可用 Skills / MCP 操控方式】{sm.get('preferred') or ''}"
        if sm.get("packages"):
            sm_line += f"（推荐：{ '、'.join(sm['packages']) }）"
        head.append(sm_line)
    if stored_text:
        return {"tool": t["id"], "tool_name": t["name"], "text": "\n".join(head + ["", stored_text]),
                "source": "agent"}

    ops = t.get("ops") or {}
    spec = _platform_spec(platform, media)
    sl = item.get("analysis_slots") or {}
    lines = list(head)
    if media == "video":
        dur = float(item.get("duration") or 15) or 15
        dur = min(max(dur, 6), 60)
        fr = (sl.get("frames") or {}) if isinstance(sl, dict) else {}
        timeline = sl.get("timeline") if isinstance(sl, dict) and isinstance(sl.get("timeline"), list) else None
        lines += ["", f"【1. 新建项目】{ops.get('project', '')}。比例 {spec['ratio']}，分辨率 {spec['res']}，30fps。",
                  f"【2. 导入素材】{ops.get('import', '')}。" + (f"素材：{'、'.join(files)}。" if files else "")]
        lines.append("【3. 时间线（参考原片节奏）】" + ops.get("cut", ""))
        if timeline:
            for seg in timeline:
                lines.append(f"  {seg.get('start', '')}-{seg.get('end', '')}  {seg.get('desc', '')}")
        else:
            a, b = 0, min(3, dur * 0.2)
            c = dur * 0.75
            lines += [f"  {_tc(a)}-{_tc(b)}  开场钩子：{fr.get('start') or '参考前帧画面，强冲击特写 + 大字卖点'}",
                      f"  {_tc(b)}-{_tc(c)}  主体展示：{fr.get('middle') or '参考中帧画面，多角度展示产品/服务细节'}",
                      f"  {_tc(c)}-{_tc(dur)}  收口转化：{fr.get('end') or '参考尾帧画面，门店/价格/下单引导'}"]
        if normalize_source_kind(item.get("source_kind")) == "hybrid":
            segs = _segments(item)
            lines.append("【3+. 虚实合成】先用 AI 生成下列 AI 镜头/元素（提示词见复刻包），再与实拍素材合成：" + ops.get("composite", ""))
            for sg in segs:
                lines.append(f"  {sg.get('start', '')}-{sg.get('end', '')} [{'AI 生成' if sg.get('kind') == 'ai' else '实拍'}] {sg.get('desc', '')}")
            if not segs:
                lines.append("  （智能体未给出 segments：请对照 3 帧标出哪些镜头/元素是 AI 生成，哪些是实拍）")
        lines += [f"【4. 剪辑手法与转场】{item.get('editing_technique') or '快剪卡点'}。{ops.get('transition', '')}；{ops.get('speed', '')}",
                  f"【5. 字幕】风格：{item.get('subtitle_style') or '大字描边字幕'}。{ops.get('captions', '')}",
                  f"【6. 配音】音色：{item.get('voice_tone') or '热情亲和口播'}。{ops.get('tts', '')}",
                  f"【7. 贴纸包装】风格：{item.get('sticker_style') or '促销角标'}。{ops.get('stickers', '')}",
                  f"【8. 音乐卡点】{ops.get('music', '')}",
                  f"【9. 调色】参考风格：{item.get('l3') or '写实'}。{ops.get('color', '')}",
                  f"【10. 导出】{ops.get('export', '')}"]
        if isinstance(sl, dict) and sl.get("hook_formula"):
            lines.append(f"【口播/标题钩子公式】{sl['hook_formula']}")
        if isinstance(sl, dict) and sl.get("storyboard_template"):
            lines.append(f"【15秒通用分镜骨架】{sl['storyboard_template']}")
        hs = sl.get("hybrid_spec") if isinstance(sl, dict) and isinstance(sl.get("hybrid_spec"), dict) else {}
        if hs:
            lines += [
                f"【客户实拍层清单】{hs.get('real_shot_checklist') or '—'}（客户配合门槛：{hs.get('client_threshold') or '—'}）",
                f"【AI 加工层与切换】介入模式：{hs.get('ai_intervention_mode') or '无'}；AI 任务：{hs.get('ai_generation_task') or '无'}；切换机关：{hs.get('transition_trigger') or '无'}",
                f"【防穿帮约束】{hs.get('consistency_anchor') or '—'}",
            ]
    else:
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
