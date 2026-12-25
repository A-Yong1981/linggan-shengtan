"""内置 Agent Skills 加载器：统一读取项目 .agents/skills/ 并通过 MCP tools / resources / prompts 暴露给所有接入的智能体。"""
from __future__ import annotations

import re
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = _REPO_ROOT / ".agents" / "skills"

_WEIXIN_SPH_RE = re.compile(r"https?://(?:www\.)?weixin\.qq\.com/sph/[A-Za-z0-9_-]+", re.IGNORECASE)


def is_weixin_sph_url(text: str) -> bool:
    return bool(_WEIXIN_SPH_RE.search(str(text or "")))


def extract_weixin_sph_url(text: str) -> str:
    m = _WEIXIN_SPH_RE.search(str(text or ""))
    return m.group(0) if m else ""


def _parse_frontmatter(md_text: str) -> tuple[str, str]:
    """从 SKILL.md 头部解析 name 和 description。"""
    name, desc = "", ""
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", md_text, flags=re.DOTALL)
    if not m:
        return name, desc
    fm = m.group(1)
    nm = re.search(r"^name:\s*(.+?)\s*$", fm, flags=re.MULTILINE)
    if nm:
        name = nm.group(1).strip().strip("\"'")
    dm = re.search(r"^description:\s*(?:>-?|\|-?)?\s*\n((?:[ \t]+.+\n?)+)", fm, flags=re.MULTILINE)
    if dm:
        desc = " ".join(line.strip() for line in dm.group(1).splitlines() if line.strip())
    else:
        dm2 = re.search(r"^description:\s*(.+?)\s*$", fm, flags=re.MULTILINE)
        if dm2:
            desc = dm2.group(1).strip().strip("\"'")
    return name, desc


def list_skills() -> list[dict]:
    if not SKILLS_DIR.is_dir():
        return []
    out = []
    for d in sorted(SKILLS_DIR.iterdir()):
        if not d.is_dir():
            continue
        md_file = d / "SKILL.md"
        if not md_file.is_file():
            continue
        md_text = md_file.read_text(encoding="utf-8")
        fm_name, fm_desc = _parse_frontmatter(md_text)
        skill_name = fm_name or d.name
        scripts_dir = d / "scripts"
        scripts = sorted(f.name for f in scripts_dir.iterdir() if f.is_file()) if scripts_dir.is_dir() else []
        out.append({
            "name": skill_name,
            "dir": d.name,
            "description": fm_desc,
            "resource_uri": f"skill://{skill_name}/SKILL.md",
            "scripts": [f"skill://{skill_name}/scripts/{s}" for s in scripts],
        })
    return out


def get_skill(name: str) -> dict | None:
    target = str(name or "").strip().lower()
    if not target or not SKILLS_DIR.is_dir():
        return None
    for d in sorted(SKILLS_DIR.iterdir()):
        if not d.is_dir():
            continue
        md_file = d / "SKILL.md"
        if not md_file.is_file():
            continue
        md_text = md_file.read_text(encoding="utf-8")
        fm_name, fm_desc = _parse_frontmatter(md_text)
        skill_name = fm_name or d.name
        if target not in (d.name.lower(), skill_name.lower()):
            continue
        scripts_dir = d / "scripts"
        scripts = {}
        if scripts_dir.is_dir():
            for f in sorted(scripts_dir.iterdir()):
                if f.is_file():
                    scripts[f.name] = f.read_text(encoding="utf-8")
        return {
            "name": skill_name,
            "description": fm_desc,
            "resource_uri": f"skill://{skill_name}/SKILL.md",
            "skill_md": md_text,
            "scripts": scripts,
        }
    return None


def list_mcp_resources() -> list[dict]:
    resources = []
    for s in list_skills():
        name = s["name"]
        resources.append({
            "uri": f"skill://{name}/SKILL.md",
            "name": f"Skill: {name}",
            "description": s["description"] or f"内置技能 {name}",
            "mimeType": "text/markdown",
        })
        skill_dir = SKILLS_DIR / s["dir"] / "scripts"
        if skill_dir.is_dir():
            for f in sorted(skill_dir.iterdir()):
                if f.is_file():
                    mime = "application/javascript" if f.suffix in (".js", ".mjs") else "text/plain"
                    resources.append({
                        "uri": f"skill://{name}/scripts/{f.name}",
                        "name": f"Skill Script: {name}/{f.name}",
                        "description": f"技能 {name} 配套脚本 {f.name}",
                        "mimeType": mime,
                    })
    return resources


def read_mcp_resource(uri: str) -> dict | None:
    u = str(uri or "").strip()
    if not u.startswith("skill://"):
        return None
    rest = u[len("skill://"):]
    parts = rest.split("/", 1)
    if len(parts) != 2:
        return None
    skill_name, rel = parts
    sk = get_skill(skill_name)
    if not sk:
        return None
    if rel == "SKILL.md":
        return {"uri": u, "mimeType": "text/markdown", "text": sk["skill_md"]}
    if rel.startswith("scripts/"):
        fname = rel[len("scripts/"):]
        if fname in sk["scripts"]:
            mime = "application/javascript" if fname.endswith((".js", ".mjs")) else "text/plain"
            return {"uri": u, "mimeType": mime, "text": sk["scripts"][fname]}
    return None
