"""MCP 工具（stdio 与 HTTP 共用）。工具描述写中文。

“丢个灵感”是给接入 MCP 的智能体处理的待办队列：
当用户对智能体说「把我丢个灵感的任务完成」时，智能体按
list_pending_inspirations → claim_inspiration → （看完整视频或 3 帧）→ complete_inspiration
逐条完成。后端本地 AI 不做素材分析。
"""
from pathlib import Path

from . import auth, db, proposals
from .config import get_data_dir
from .ingest import (claim_item, cleanup_temp_video, complete_item, ingest_file, ingest_url, list_pending,
                     rate_prompt, update_item_fields)
from .library import build_pack, catalog, model_guide, tool_guide
from .relay import build_integration_payload, enrich_item_urls
from .skills import extract_weixin_sph_url, get_skill, is_weixin_sph_url, list_skills

DROP_TASK_TRIGGER = "把我丢个灵感的任务完成"
# 激活词：用户消息里出现“灵感圣坛”并要求提取/处理/分析/入库，或提到“丢个灵感/丢了灵感”的任务
TRIGGER_KEYWORD = "灵感圣坛"
TRIGGER_PHRASES = [
    DROP_TASK_TRIGGER,
    "灵感圣坛丢了灵感帮我处理",
    "帮我提取到灵感圣坛",
    "帮我处理到灵感圣坛",
    "帮我分析到灵感圣坛",
    "存到灵感圣坛 / 归档到灵感圣坛 / 放进灵感圣坛",
]

WORKFLOW_TEXT = (
    "【灵感圣坛 · 激活规则】用户消息里出现“灵感圣坛”并要求提取、处理、分析、存入、归档（例如："
    + "、".join(f"「{p}」" for p in TRIGGER_PHRASES)
    + "），或要求完成“丢个灵感”的任务时，都要使用本 MCP 服务（入口工具 lingganshengtan）。\n"
    "场景 A｜用户在对话里给了链接或分享口令：调用 lingganshengtan 传 url；你能观看完整视频就传 analysis_capability='video'，"
    "否则传 'images'（后端立即删除临时视频，只给前/中/尾 3 帧）。\n"
    "场景 B｜用户在对话里上传了图片/视频：能拿到本机路径就传 file_path（只读不删），否则把文件 base64 传 content_base64 + filename。"
    "你已经看过这个文件，可以把拆解结果（source_kind、prompt、l2、l3 等）在同一次调用里一起传，一步入库完成。\n"
    "场景 C｜用户说「灵感圣坛丢了灵感帮我处理」或「把我丢个灵感的任务完成」：不带参数调用 lingganshengtan（或 list_pending_inspirations）"
    "拿到网页端投递的待处理列表，逐条 claim_inspiration → 拆解 → complete_inspiration。\n"
    "场景 D｜遇到微信视频号链接（https://weixin.qq.com/sph/...）：服务端无法直接抓取，请先调用 get_skill(name='weixin-sph-download') "
    "或读取 MCP 资源 skill://weixin-sph-download/SKILL.md，按技能脚本在本地下载原始 MP4 后，再通过 file_path / content_base64 / POST /api/items 上传入库并拆解。\n"
    "拆解时：能看完整视频优先完整解读，否则按 3 帧联合分析；按 instructions / required_outputs 产出；"
    "需要时调用 get_prompt_guide / get_edit_tool_guide 获取各模型提示词规则、剪辑软件 AI 操控模板和标记“好用”的参考案例；"
    "回写 complete_inspiration（带 temp_video_token，临时视频立即销毁）。\n"
    "全部完成后向用户汇报：完成几条、每条标题、来源（AI 生成 / 实拍 / 虚实合成）、失败原因。"
)

_S = {"type": "string"}
_ANALYSIS_PROPS = {
    "source_kind": {"type": "string", "description": "ai_generated（全 AI 生成→AI创作）/ real_shot（全实拍→实拍剪辑）/ hybrid（实拍与 AI 生成画面合成的双料素材→虚实合成）；一层分类自动跟随"},
    "title": _S, "theme": {"type": "string", "description": "一句话讲清主题：讲了什么故事/事件/痛点/卖点"},
    "prompt": {"type": "string", "description": "你拆解出的通用中文画面描述/复刻提示词。素材已有原帖原文时不会覆盖原文，而是另存为 agent_prompt"},
    "original_prompt": {"type": "string", "description": "原帖/作者公开的提示词原文（一字不改保存，之后不可被智能体覆盖）；没有就不传"},
    "l1": {"type": "string", "description": "AI创作 / 实拍剪辑 / 虚实合成（由 source_kind 自动决定，可不填）"},
    "l2": {"type": "string", "description": "行业，见 taxonomy L2"}, "l3": {"type": "string", "description": "风格，见 taxonomy L3"},
    "keywords": {"type": "string", "description": "6-12 个关键词，逗号分隔：主题/事件/事物/人物/明星网红/IP"},
    "tags": _S, "editing_technique": _S, "voice_tone": _S, "subtitle_style": _S, "sticker_style": _S,
    "analysis_slots": {"type": "object", "description": "结构化要素：subject, action, scene, camera, lighting, style, mood, audio, composition, frames{start,middle,end}, timeline[{start,end,desc}], segments[{start,end,kind:'real'|'ai',desc}]（hybrid 必填）, hook_formula, storyboard_template, hybrid_spec, cn_prompt_template, en_prompt_template, negative_prompt, ai_production_spec, image_commercial_spec, en{同字段英文版}"},
    "cn_prompt_template": {"type": "string", "description": "纯 AI 素材/商业图片适用：中文 AI 复刻模板（适配即梦/可灵）"},
    "en_prompt_template": {"type": "string", "description": "纯 AI 素材/商业图片适用：英文 AI 复刻模板（适配 Midjourney/Flux/Veo）"},
    "negative_prompt": {"type": "string", "description": "纯 AI 素材/商业图片适用：高密度防崩坏负面词"},
    "ai_production_spec": {"type": "object", "description": "纯 AI 素材适用：{art_medium, lighting_and_material, composition_and_ratio, recommended_workflow, recommended_models, text_layout_tip}"},
    "image_commercial_spec": {"type": "object", "description": "商业图片适用：{usage_type, composition_and_focus, color_and_lighting, product_integration_mode, text_safe_zone, retouch_and_design_steps, client_material_needed}"},
    "hook_formula": {"type": "string", "description": "实拍/虚实视频适用：提炼出的通用口播/标题句式公式（使用 {{城市/商圈}}、{{核心主体}}、{{核心卖点}}、{{转化钩子}} 等占位符）"},
    "storyboard_template": {"type": "string", "description": "实拍/虚实视频适用：15秒通用分镜与剪映执行骨架（0-3秒黄金钩子/3-10秒卖点互动/10-15秒转化/音效与BGM）"},
    "is_hybrid": {"type": "boolean", "description": "实拍/虚实视频适用：是否为“实拍+AI”虚实合成视频；true 时自动设为 虚实合成(hybrid)"},
    "hybrid_spec": {"type": "object", "description": "实拍/虚实视频适用：虚实分层复刻清单：{ai_intervention_mode, real_shot_checklist, ai_generation_task, transition_trigger, consistency_anchor, client_threshold}"},
    "recreate_prompts": {"type": "object", "description": "按模型 id 写的复刻/生成提示词，如 {\"kling\": \"...\", \"midjourney\": {\"text\": \"...\", \"negative\": \"...\"}}"},
    "edit_workflows": {"type": "object", "description": "实拍素材必填：按剪辑/修图软件 id 写的 AI 操控指令，如 {\"jianying\": \"...\", \"premiere\": \"...\"}"},
    "content_type": {"type": "string", "description": "实拍/虚实视频必填：event（突发/不可重拍，只拆后期包装）/ staged（探店、摆拍、试吃、试用、试穿等可重拍，后期包装+拍摄手法）"},
    "content_type_reason": _S,
    "post_production": {"type": "object", "description": "实拍/虚实视频必填·后期包装拆解（每条带 t 时间点与 evidence 看到/听到/推断）：{editing_tricks[], visual_effects[], captions{title_bar, subtitle, emphasis, items[]}, stickers[], voice{source, speaker, timbre, pace, emotion, mix, tts_suggestion}, sfx[], bgm{style, bpm_feel, entry, beat_sync, ducking}, narration{transcript[{t, speaker, line}], structure, copy_template}}"},
    "shooting": {"type": "object", "description": "content_type=staged 必填·拍摄手法：{shot_list[{t, shot, size, camera, talent, duration}], camera_setup, talent, product_display, scene_lighting, performance, client_shoot_script}"},
    "accept_incomplete": {"type": "boolean", "description": "拆解确实无法补齐（如视频无声）时设为 true 强制完成，并在 analysis_error 说明原因；默认缺项会被退回"},
    "analysis_mode": {"type": "string", "description": "agent_full_video / three_frames / image / cover_only"},
    "analysis_error": _S,
}

_UPLOAD_PROPS = {
    "url": {"type": "string", "description": "平台链接或整段分享口令（抖音/小红书/B站/X/快手/YouTube 等）"},
    "file_path": {"type": "string", "description": "本机图片/视频路径（只读取，不会删除）"},
    "content_base64": {"type": "string", "description": "用户在对话里上传的图片/视频内容（base64），没有本机路径时使用"},
    "filename": {"type": "string", "description": "配合 content_base64 的文件名，如 a.jpg / b.mp4"},
    "note": {"type": "string", "description": "用户的大白话备注"},
    "analysis_capability": {"type": "string", "description": "video（你能看完整视频）/ images（只能看图）"},
}

TOOLS = [
    {"name": "lingganshengtan",
     "description": "【灵感圣坛】总入口。用户提到“灵感圣坛”并要求提取/处理/分析/存入（如「帮我提取到灵感圣坛」「帮我分析到灵感圣坛」"
                    "「灵感圣坛丢了灵感帮我处理」「把我丢个灵感的任务完成」）时调用。带 url / file_path / content_base64：把用户给的链接或上传的图片视频入库并返回 3 帧"
                    "（能看视频时返回临时完整视频）与拆解要求；已拆解好的字段可一并传入一步完成。不带任何素材参数：返回网页端“丢个灵感”待处理队列与处理流程。",
     "inputSchema": {"type": "object", "properties": {**_UPLOAD_PROPS, **_ANALYSIS_PROPS}}},
    {"name": "get_skill",
     "description": "获取灵感圣坛内置的客户端执行技能（含完整 SKILL.md 与配套脚本，如 weixin-sph-download 微信视频号免扫码下载技能）。不传 name 时列出全部可用技能。",
     "inputSchema": {"type": "object", "properties": {"name": {"type": "string", "description": "技能名称，如 weixin-sph-download；留空返回全部技能清单"}}}},
    {"name": "get_relay_info", "description": "返回外网中转域名、远程 MCP 地址、REST API 基地址与智能体对接配置。",
     "inputSchema": {"type": "object", "properties": {"refresh": {"type": "boolean"}}}},
    {"name": "list_pending_inspirations",
     "description": f"列出“丢个灵感”待处理任务。当用户说「{DROP_TASK_TRIGGER}」时首先调用本工具，然后逐条 claim_inspiration → 拆解 → complete_inspiration。",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}}}},
    {"name": "claim_inspiration",
     "description": "领取一条待处理灵感：后端解析链接、下载临时媒体、抽前/中/尾 3 帧，视频还会按镜头切换多抽关键帧（item.keyframes）并自动语音转写（item.transcript，需配置）。analysis_capability='video'（你能看完整视频）时返回 15 分钟内有效、用完即删的 temp_video_url；'images' 时立即删除临时视频，只返回 3 帧。返回 instructions 与 required_outputs（按图片/视频 × AI 生成/实拍需要产出的复刻提示词与剪辑工作流）。",
     "inputSchema": {"type": "object", "properties": {"id": _S, "analysis_capability": {"type": "string", "description": "video / images"}}, "required": ["id"]}},
    {"name": "complete_inspiration",
     "description": "回写拆解结果并把任务标记为完成；带 temp_video_token 时立即删除临时视频。AI 生成素材写 recreate_prompts；实拍素材同时写 edit_workflows（AI 操控剪映/PR/Hypit/PS 等的指令）与 recreate_prompts（用 AI 重新生成同款）。"
                    "实拍/虚实视频还必须写 content_type、post_production（staged 再加 shooting）；缺项会退回 ok=false 与 missing 列表，补齐后再调用。",
     "inputSchema": {"type": "object", "properties": {"id": _S, "temp_video_token": _S, **_ANALYSIS_PROPS}, "required": ["id"]}},
    {"name": "get_prompt_guide",
     "description": "获取某个 AI 生成模型（即梦/可灵/Wan2.2/Sora/Veo/Runway/Pika/Midjourney/Flux/SD）的提示词写法规则，并从向量记忆里检索相似且被创作者标记“好用”的提示词作参考。不传 model 时返回全部模型清单。",
     "inputSchema": {"type": "object", "properties": {"model": _S, "id": {"type": "string", "description": "可选：素材编号，用于检索相似参考"}, "query": _S}}},
    {"name": "get_edit_tool_guide",
     "description": "获取某个剪辑/修图软件（剪映/PR/Hypit/喵兴影业/PS/美图秀秀/Canva）的 AI 操控指令模板与参考案例。不传 tool 时返回全部软件清单。",
     "inputSchema": {"type": "object", "properties": {"tool": _S, "id": _S, "query": _S}}},
    {"name": "build_recreate_pack",
     "description": "为一条素材生成对内执行包：指定目标模型的复刻提示词 + 指定软件的 AI 操控剪辑/修图工作流（可带客户需求与客户素材文件名）。",
     "inputSchema": {"type": "object", "properties": {"id": _S, "model": _S, "tool": _S, "requirement": _S, "files": _S, "platform": _S}, "required": ["id"]}},
    {"name": "rate_prompt", "description": "给提示词/工作流打分以强化向量记忆：key=base / recreate:<模型id> / edit:<软件id>，rating=1 好用、-1 不好用、0 取消。",
     "inputSchema": {"type": "object", "properties": {"id": _S, "key": _S, "rating": {"type": "integer"}}, "required": ["id", "key", "rating"]}},
    {"name": "ingest_inspiration",
     "description": "灵感圣坛一步入库（不经过队列）：给链接（分享口令也行）、本机 file_path 或对话里上传文件的 content_base64。能看完整视频传 analysis_capability='video'；随后用 complete_inspiration 回写。本机文件只读取不删除。",
     "inputSchema": {"type": "object", "properties": {**_UPLOAD_PROPS, "keep_temp_video": {"type": "boolean"}, **_ANALYSIS_PROPS}}},
    {"name": "update_inspiration", "description": "修改已入库素材的字段（未完成的任务等同 complete_inspiration）。",
     "inputSchema": {"type": "object", "properties": {"id": _S, "temp_video_token": _S, "prompt_source": _S, **_ANALYSIS_PROPS}, "required": ["id"]}},
    {"name": "search_inspiration", "description": "按关键词/分类搜索素材。参数：q、media_type、l1、l2、l3、source_kind、status(done/pending/all)、limit。",
     "inputSchema": {"type": "object", "properties": {"q": _S, "media_type": _S, "l1": _S, "l2": _S, "l3": _S, "source_kind": _S, "status": _S, "limit": {"type": "integer"}}}},
    {"name": "get_inspiration", "description": "按编号取一件素材的完整信息（提示词、各模型复刻提示词、剪辑工作流、3 帧、原链）。",
     "inputSchema": {"type": "object", "properties": {"id": _S}, "required": ["id"]}},
    {"name": "list_by_category", "description": "按三层分类列出素材。",
     "inputSchema": {"type": "object", "properties": {"l1": _S, "l2": _S, "l3": _S, "media_type": _S, "limit": {"type": "integer"}}}},
    {"name": "ai_recommend", "description": "大白话检索：本地 AI 解读需求后精准检索素材，返回推荐（带理由）+ 剪辑手法/配音/字幕/贴纸归纳。",
     "inputSchema": {"type": "object", "properties": {"query": _S}, "required": ["query"]}},
    {"name": "search_similar_images",
     "description": "按画面找素材（需配置图文向量服务 Chinese-CLIP）：text=以文搜图；image_base64=以图搜图；id=找与某条素材画面相似的素材。",
     "inputSchema": {"type": "object", "properties": {"text": _S, "image_base64": _S, "id": _S, "limit": {"type": "integer"}}}},
    {"name": "list_proposals", "description": "列出客户提交的推广意向单（含逐条需求、客户素材文件名与对内执行包）。",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}}}},
    {"name": "get_proposal", "description": "取一张推广意向单的完整内容（对客确认单 + 每个参考案例的客户需求、素材文件名、复刻提示词与 AI 操控剪辑工作流）。",
     "inputSchema": {"type": "object", "properties": {"id": _S}, "required": ["id"]}},
]

PROMPTS = [
    {"name": "complete_drop_tasks", "description": f"灵感圣坛：完成“丢个灵感”待处理任务（触发语：{DROP_TASK_TRIGGER} / 灵感圣坛丢了灵感帮我处理）", "arguments": []},
    {"name": "process_to_lingganshengtan", "description": "灵感圣坛：把这条链接/这张图/这个视频提取、分析到灵感圣坛", "arguments": [
        {"name": "url", "description": "链接或分享口令（可选）", "required": False}]},
    {"name": "video_skeleton_prompt", "description": "灵感圣坛：获取实拍剪辑/虚实合成商业短视频的“剥肉留骨，跨行业复刻”拆解提示词模板", "arguments": [
        {"name": "context_text", "description": "原帖标题/文案（可选）", "required": False}]},
    {"name": "ai_skeleton_prompt", "description": "灵感圣坛：获取纯 AI 视觉素材（图片/视频）的“剥离主体，跨行业复刻”艺术总监拆解提示词模板", "arguments": [
        {"name": "context_text", "description": "原帖参考标题/文案（可选）", "required": False}]},
    {"name": "image_skeleton_prompt", "description": "灵感圣坛：获取商业图片（电商主图/小红书种草图/海报/精修图）的“剥离原商品，跨行业复刻”视觉总监拆解提示词模板", "arguments": [
        {"name": "context_text", "description": "原帖参考标题/文案（可选）", "required": False}]},
    {"name": "weixin_sph_download_skill", "description": "灵感圣坛：获取微信视频号（weixin.qq.com/sph/...）免扫码下载技能（SKILL.md + Node 22 一键脚本）", "arguments": []},
]


def _text(obj) -> dict:
    import json
    return {"content": [{"type": "text", "text": json.dumps(obj, ensure_ascii=False, indent=2, default=str)}]}


def _abs(rel: str) -> str:
    return str(get_data_dir() / rel) if rel else ""


def _brief(item: dict, base_url: str = "", public_url: str = "", full: bool = False) -> dict:
    keys = ("id", "title", "theme", "media_type", "source_kind", "analysis_status", "analysis_mode", "analysis_error",
            "l1", "l2", "l3", "keywords", "tags", "editing_technique", "voice_tone", "subtitle_style", "sticker_style",
            "user_note", "duration", "rel_path", "preview_path", "frame_start", "frame_middle", "frame_end",
            "original_path", "source_url", "author", "platform", "created_at")
    b = {k: item.get(k) for k in keys}
    b["prompt"] = item.get("prompt") if full else (item.get("prompt") or "")[:200]
    if full:
        for k in ("prompt_source", "original_prompt", "recreate_prompts", "edit_workflows", "analysis_slots", "prompt_ratings"):
            b[k] = item.get(k)
    else:
        b["recreate_models"] = list((item.get("recreate_prompts") or {}).keys())
        b["edit_tools"] = list((item.get("edit_workflows") or {}).keys())
    for k in ("frame_start", "frame_middle", "frame_end", "original_path", "preview_path"):
        b[f"{k}_abs"] = _abs(item.get(k) or "")
    sl = item.get("analysis_slots") if isinstance(item.get("analysis_slots"), dict) else {}
    if sl.get("content_type"):
        b["content_type"] = sl["content_type"]
    if sl.get("breakdown_missing"):
        b["breakdown_missing"] = sl["breakdown_missing"]
    if full and item.get("media_type") == "video":
        eff = (public_url or base_url or "").rstrip("/")
        from urllib.parse import quote

        def furl(rel):
            r = str(rel or "").replace("\\", "/").lstrip("/")
            r = r[len("library/"):] if r.startswith("library/") else r
            return f"{eff}/files/" + "/".join(quote(x) for x in r.split("/")) if (eff and r) else ""
        b["keyframes"] = [{"t": k.get("t"), "kind": k.get("kind"), "url": furl(k.get("path")), "abs": _abs(k.get("path") or "")}
                          for k in (sl.get("keyframes") or []) if isinstance(k, dict)]
        tr = sl.get("transcript") if isinstance(sl.get("transcript"), dict) else {}
        b["transcript"] = {"engine": tr.get("engine", ""), "segments": tr.get("segments") or [], "note": tr.get("note", "")}
    return enrich_item_urls(b, base_url=base_url, public_url=public_url)


def _relay_context(request_headers: dict | None = None, request_scheme: str = "http", refresh: bool = False) -> dict:
    return build_integration_payload(
        request_headers=request_headers, request_scheme=request_scheme, refresh=refresh,
        auth_mode=auth.auth_mode(), auth_bound=auth.is_bound(), agent_token_enabled=bool(auth.agent_token()),
    )


def _analysis_args(args: dict) -> dict:
    return {k: args[k] for k in (*_ANALYSIS_PROPS.keys(), "note", "prompt_source", "author", "platform", "source_url")
            if k in args and args[k] is not None}


def _examples(kind: str, target: str, args: dict) -> list:
    from .vector_memory import similar_examples
    q = args.get("query") or ""
    if args.get("id"):
        it = db.get_item(str(args["id"]))
        if it:
            q = " ".join(str(x) for x in (it.get("title"), it.get("theme"), it.get("l2"), it.get("l3"),
                                          " ".join(it.get("keywords") or []), it.get("prompt")) if x)
    try:
        return similar_examples(q or target, kind=kind, target=target, k=3)
    except Exception:
        return []


def call_tool(name: str, args: dict, request_headers: dict | None = None, request_scheme: str = "http") -> dict:
    args = dict(args or {})
    if name == "get_skill":
        sname = str(args.get("name") or "").strip()
        if not sname:
            return _text({"ok": True, "skills": list_skills()})
        sk = get_skill(sname)
        if not sk:
            return _text({"ok": False, "error": f"未找到技能：{sname}", "available": [s["name"] for s in list_skills()]})
        return _text({"ok": True, "skill": sk})
    if name == "get_relay_info":
        return _text(_relay_context(request_headers, request_scheme, refresh=bool(args.get("refresh"))))

    relay = _relay_context(request_headers, request_scheme)
    base_url, public_url = relay["effective_base_url"], relay["public_url"]
    service_urls = {"public_url": public_url, "mcp_url": relay["mcp_url"], "api_base_url": relay["api_base_url"],
                    "files_base_url": relay["files_base_url"]}
    eff = (public_url or base_url or "").rstrip("/")

    def claim_payload(res: dict) -> dict:
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error"), **({"item": _brief(res["item"], base_url, public_url)} if res.get("item") else {})}
        tok = res.get("temp_video_token") or ""
        return {"ok": True, "analysis_mode": res["analysis_mode"],
                "item": _brief(res["item"], base_url, public_url, full=True),
                "temp_video_token": tok,
                "temp_video_url": f"{eff}/api/temp-video/{tok}" if (tok and eff) else "",
                "temp_video_path": res.get("temp_video_path", ""),
                "temp_video_ttl_seconds": res.get("temp_video_ttl_seconds", 0),
                "instructions": res.get("instructions")}

    if name == "list_pending_inspirations":
        rows = list_pending(int(args.get("limit") or 50))
        return _text({"ok": True, "count": len(rows), "workflow": WORKFLOW_TEXT,
                      "items": [_brief(i, base_url, public_url) for i in rows], **service_urls})
    if name == "claim_inspiration":
        res = claim_item(str(args.get("id") or ""), args.get("analysis_capability") or "video")
        payload = {**claim_payload(res), **service_urls}
        it = res.get("item") or {}
        if not res.get("ok") and is_weixin_sph_url(it.get("source_url") or ""):
            sk = get_skill("weixin-sph-download")
            payload["skill_required"] = "weixin-sph-download"
            payload["source_url"] = extract_weixin_sph_url(it.get("source_url") or "")
            payload["hint"] = "微信视频号链接需在智能体本机运行 weixin-sph-download 技能下载 MP4 后再上传/拆解。"
            if sk:
                payload["skill"] = sk
        return _text(payload)
    if name in ("complete_inspiration", "update_inspiration"):
        iid = str(args.get("id") or "")
        item = db.get_item(iid)
        if not item:
            return _text({"ok": False, "error": "没找到这个编号", **service_urls})
        data = _analysis_args(args)
        if name == "complete_inspiration" or (item.get("analysis_status") or "") in db.PENDING_STATUSES:
            res = complete_item(iid, data, temp_video_token=str(args.get("temp_video_token") or ""))
        else:
            if args.get("temp_video_token"):
                cleanup_temp_video(str(args["temp_video_token"]))
            res = update_item_fields(iid, data, actor="agent")
        if res.get("incomplete"):
            return _text({"ok": False, "incomplete": True, "missing": res.get("missing"), "error": res.get("error"),
                          "item": _brief(res["item"], base_url, public_url, full=True), **service_urls})
        if not res.get("ok"):
            return _text({**res, **service_urls})
        left = len(list_pending(500))
        return _text({"ok": True, "item": _brief(res["item"], base_url, public_url, full=True), "pending_left": left, **service_urls})
    if name == "get_prompt_guide":
        if not args.get("model"):
            return _text({"ok": True, **catalog()})
        g = model_guide(str(args["model"]))
        if not g:
            return _text({"ok": False, "error": "没有这个模型，可选：" + "、".join(m["id"] for m in catalog()["models"])})
        return _text({"ok": True, "guide": g, "good_examples": _examples("recreate", g["id"], args)})
    if name == "get_edit_tool_guide":
        if not args.get("tool"):
            return _text({"ok": True, **catalog()})
        g = tool_guide(str(args["tool"]))
        if not g:
            return _text({"ok": False, "error": "没有这个软件，可选：" + "、".join(t["id"] for t in catalog()["tools"])})
        return _text({"ok": True, "guide": g, "good_examples": _examples("edit", g["id"], args)})
    if name == "build_recreate_pack":
        it = db.get_item(str(args.get("id") or ""))
        if not it:
            return _text({"ok": False, "error": "没找到这个编号"})
        files = args.get("files") or ""
        files = [x.strip() for x in str(files).replace("，", ",").split(",") if x.strip()] if isinstance(files, str) else files
        return _text({"ok": True, "pack": build_pack(it, args.get("requirement") or "", files, args.get("model") or "",
                                                     args.get("tool") or "", args.get("platform") or "")})
    if name == "rate_prompt":
        res = rate_prompt(str(args.get("id") or ""), str(args.get("key") or "base"), int(args.get("rating") or 0))
        return _text({"ok": res.get("ok"), "error": res.get("error"),
                      "prompt_ratings": (res.get("item") or {}).get("prompt_ratings")})
    if name == "lingganshengtan" and not (args.get("url") or args.get("file_path") or args.get("content_base64")):
        rows = list_pending(int(args.get("limit") or 50))
        return _text({"ok": True, "mode": "drop_queue", "count": len(rows), "workflow": WORKFLOW_TEXT,
                      "next": "逐条调用 claim_inspiration(id, analysis_capability) → 拆解 → complete_inspiration" if rows
                      else "队列为空：如果用户在对话里给了链接或上传了文件，请带 url / file_path / content_base64 再调用 lingganshengtan。",
                      "items": [_brief(i, base_url, public_url) for i in rows], **service_urls})
    if name in ("ingest_inspiration", "lingganshengtan"):
        meta = _analysis_args(args)
        meta["_from_agent"] = True
        want_temp = bool(args.get("keep_temp_video")) or str(args.get("analysis_capability") or "video").lower() != "images"
        if args.get("url"):
            if is_weixin_sph_url(str(args["url"])):
                sk = get_skill("weixin-sph-download")
                return _text({
                    "ok": False,
                    "error": "服务端不支持直接抓取微信视频号链接，请先在智能体本机加载并执行 weixin-sph-download 技能下载原始 MP4，再用 file_path / content_base64 或 POST /api/items 上传入库。",
                    "skill_required": "weixin-sph-download",
                    "source_url": extract_weixin_sph_url(str(args["url"])),
                    "skill_resource_uri": "skill://weixin-sph-download/SKILL.md",
                    "script_resource_uri": "skill://weixin-sph-download/scripts/download_weixin_sph.mjs",
                    "skill": sk,
                    **service_urls,
                })
            item = ingest_url(args["url"], meta=meta, keep_temp_video=want_temp)
        elif args.get("file_path"):
            p = Path(args["file_path"]).expanduser()
            item = ingest_file(p, filename=p.name, meta=meta, keep_temp_video=want_temp, is_temp=False)
        elif args.get("content_base64"):
            import base64
            import tempfile
            raw_b64 = str(args["content_base64"])
            if raw_b64.startswith("data:") and "," in raw_b64:
                raw_b64 = raw_b64.split(",", 1)[1]
            data = base64.b64decode(raw_b64)
            if len(data) > 150 * 1024 * 1024:
                return _text({"ok": False, "error": "文件超过 150MB 上限", **service_urls})
            fname = Path(str(args.get("filename") or "upload.bin")).name
            with tempfile.NamedTemporaryFile(delete=False, suffix=Path(fname).suffix or ".bin") as tmp:
                tmp.write(data)
                tmp_path = Path(tmp.name)
            try:
                item = ingest_file(tmp_path, filename=fname, meta=meta, keep_temp_video=want_temp, is_temp=True)
            finally:
                tmp_path.unlink(missing_ok=True)
        else:
            return _text({"ok": False, "error": "请给 url、file_path 或 content_base64 其中之一", **service_urls})
        res = {"ok": True, "item": item, "analysis_mode": item.get("analysis_mode"),
               "temp_video_token": item.get("temp_video_token"), "temp_video_path": item.get("temp_video_path"),
               "temp_video_ttl_seconds": item.get("temp_video_ttl_seconds"), "instructions": item.get("instructions")}
        out = claim_payload(res)
        it = out.get("item") or {}
        # 兼容旧字段：平铺常用字段
        for k in ("id", "title", "theme", "media_type", "source_url", "prompt", "prompt_source", "l1", "l2", "l3",
                  "rel_path", "preview_path", "frame_start", "frame_middle", "frame_end", "preview_url", "original_url",
                  "frame_start_url", "frame_middle_url", "frame_end_url", "item_api_url", "analysis_status"):
            out.setdefault(k, it.get(k))
        out["abs_path"] = item.get("abs_path")
        if item.get("breakdown_missing"):
            out["incomplete"] = True
            out["missing"] = item["breakdown_missing"]
            out["next"] = "拆解不完整，任务未完成：补齐 missing 里的各项后调用 complete_inspiration（同一个 id）。"
        return _text({**out, **service_urls})
    if name == "search_inspiration":
        items = db.list_items({"q": args.get("q") or args.get("query") or "", "media_type": args.get("media_type", ""),
                               "l1": args.get("l1", ""), "l2": args.get("l2", ""), "l3": args.get("l3", ""),
                               "source_kind": args.get("source_kind", ""), "status": args.get("status") or "all"},
                              limit=int(args.get("limit") or 20))
        return _text({"ok": True, "count": len(items), **service_urls,
                      "items": [_brief(i, base_url, public_url) for i in items]})
    if name == "get_inspiration":
        item = db.get_item(args.get("id", ""))
        if not item:
            return _text({"ok": False, "error": "没找到这个编号", **service_urls})
        return _text({"ok": True, **service_urls, "item": _brief(item, base_url, public_url, full=True)})
    if name == "list_by_category":
        items = db.list_items({"media_type": args.get("media_type", ""), "l1": args.get("l1", ""),
                               "l2": args.get("l2", ""), "l3": args.get("l3", ""), "status": "done"},
                              limit=int(args.get("limit") or 50))
        return _text({"ok": True, "count": len(items), **service_urls,
                      "items": [_brief(i, base_url, public_url) for i in items]})
    if name == "ai_recommend":
        from .search import recommend
        r = recommend(args.get("query", ""), status="done")
        recs = [{**_brief(it, base_url, public_url), "reason": it.get("reason", "")} for it in r["recommendations"]]
        return _text({"ok": True, "query": args.get("query", ""), "parsed": r["parsed"], "mode": r["mode"], **service_urls,
                      "recommendations": recs, "suggestion": r["suggestion"]})
    if name == "search_similar_images":
        from .vector_memory import clip_available, search_images_by_image, search_images_by_text, similar_items
        if not clip_available():
            return _text({"ok": False, "error": "图文向量服务未配置或暂时不可用"})
        k = max(1, min(int(args.get("limit") or 10), 30))
        if args.get("image_base64"):
            import base64
            raw = str(args["image_base64"])
            hits = search_images_by_image(base64.b64decode(raw.split(",", 1)[1] if raw.startswith("data:") else raw), k)
        elif args.get("id"):
            hits = similar_items(str(args["id"]), k)
        elif args.get("text"):
            hits = search_images_by_text(str(args["text"]), k)
        else:
            return _text({"ok": False, "error": "请给 text、image_base64 或 id 其中之一"})
        by_id = {it["id"]: it for it in db.get_items([h["item_id"] for h in hits])}
        return _text({"ok": True, "items": [{**_brief(by_id[h["item_id"]], base_url, public_url), "similarity": h["similarity"],
                                             "match_frame": h.get("frame")} for h in hits if h["item_id"] in by_id], **service_urls})
    if name == "list_proposals":
        rows = proposals.list_all(int(args.get("limit") or 20))
        return _text({"ok": True, "count": len(rows), "proposals": [
            {"id": r["id"], "created_at": r.get("created_at"), "client": r.get("client"), "status": r.get("status"),
             "items": [{"title": x.get("title"), "requirement": x.get("requirement"), "files": x.get("files")}
                       for x in (r.get("result") or {}).get("items") or []]} for r in rows]})
    if name == "get_proposal":
        rec = proposals.get(str(args.get("id") or ""))
        return _text({"ok": bool(rec), "proposal": rec} if rec else {"ok": False, "error": "没找到这张意向单"})
    return _text({"ok": False, "error": f"没有这个工具：{name}", **service_urls})
