"""Product knowledge: per <market>-<offering> combo, layered with organisation and project files.

Layout (maintained by different people, see README):
  knowledge/common/*.md               shared by every combo           (knowledge maintainers)
  knowledge/<market>-<offering>/      profile.json, outline.json (host), guide.md, metrics.md (agent)
  <config>/                           org_prompt.md, metrics.md        (organisation admin)
  projects/<project>/                 metrics.md, user_prompt.md       (project team)
Layering order for Markdown knowledge: common -> combo -> config -> project; later layers take precedence.
The target combo is used to WRITE the new prospectus; the base combo only helps to READ the original.
"""
from __future__ import annotations

import re
from pathlib import Path

from .util import ROOT, read_json, sha256_file

KDIR = ROOT / "knowledge"
MARKETS = {"sse": "上交所", "szse": "深交所", "nafmii": "交易商协会"}
OFFERINGS = {"private": "普通私募公司债", "public": "小公募", "public_all": "大公募", "ppn": "PPN · 定向债务融资工具",
             "mtn": "MTN · 中期票据", "cp": "CP · 短期融资券", "scp": "SCP · 超短期融资券", "dfi": "DFI · 储架发行"}
# Same constraint as the front-end (packages/contracts public-enums): each offering belongs to one market.
MARKET_OFFERINGS = {"sse": ["private", "public", "public_all"], "szse": ["private", "public", "public_all"],
                    "nafmii": ["ppn", "mtn", "cp", "scp", "dfi"]}


class KnowledgeError(ValueError):
    pass


def combo_id(market: str, offering: str) -> str:
    if offering not in MARKET_OFFERINGS.get(market, []):
        raise KnowledgeError(f"发行市场“{market}”不支持品种“{offering}”（允许：{MARKET_OFFERINGS.get(market)}）")
    return f"{market}-{offering}"


def load_profile(combo: str) -> dict:
    p = KDIR / combo / "profile.json"
    if not p.exists():
        raise KnowledgeError(f"知识库缺少组合 {combo}")
    return read_json(p)


def load_outline(combo: str) -> dict | None:
    p = KDIR / combo / "outline.json"
    return read_json(p) if p.exists() else None


def _rel(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(p)


def resolve(project: dict) -> dict:
    """Which knowledge files apply to this project, in layering order (with hashes, for traceability)."""
    t, b = project["target"], project["base"]
    target, base = combo_id(t["market"], t["offering"]), combo_id(b["market"], b["offering"])
    tp, bp = load_profile(target), load_profile(base)
    config = Path(project["config"])
    layers = {
        "metrics": [KDIR / "common" / "metrics.md", KDIR / target / "metrics.md", config / "metrics.md",
                    Path(project["metrics"]) if project.get("metrics") else None],
        "guide": [KDIR / target / "guide.md"],
        "org_prompt": [config / "org_prompt.md"],
    }
    layers = {k: [p for p in v if p is not None and p.exists()] for k, v in layers.items()}
    return {
        "target": {"combo": target, "status": tp["status"], "label": f"{tp['market_label']} · {tp['offering_label']}"},
        "base": {"combo": base, "status": bp["status"], "label": f"{bp['market_label']} · {bp['offering_label']}"},
        "target_profile": tp, "base_profile": bp,
        "files": {k: [{"path": _rel(p), "sha256": sha256_file(p)} for p in v] for k, v in layers.items()},
        "_paths": layers,
    }


def merged_markdown(paths: list[Path], title: str) -> str:
    """Concatenate Markdown layers; each part is labelled with its source so the agent knows the precedence."""
    out = [f"# {title}", "",
           "> 以下内容按层叠加：通用知识 → 品种知识 → 组织配置 → 本项目。同一指标或规则出现多次时，**后面的层优先**。", ""]
    for p in paths:
        body = re.sub(r"<!--.*?-->", "", p.read_text(encoding="utf-8"), flags=re.S).strip()
        out += ["---", f"<!-- 来源：{_rel(p)} -->", "", body, ""]
    return "\n".join(out)


# ------------------------------------------------------------------ chapter guide
def _sections(md: str) -> dict[str, str]:
    """'## heading' -> section text (heading included)."""
    out, cur, buf = {}, None, []
    for line in md.splitlines():
        if line.startswith("## "):
            if cur:
                out[cur] = "\n".join(buf).strip()
            cur, buf = line[3:].strip(), [line]
        elif cur:
            buf.append(line)
    if cur:
        out[cur] = "\n".join(buf).strip()
    return out


def _section_no(title: str) -> str | None:
    m = re.match(r"^第([一二三四五六七八九十]+)节", re.sub(r"\s", "", title))
    return f"第{m.group(1)}节" if m else None


def match_outline(outline: dict | None, chapters: list[dict]) -> dict[str, dict | None]:
    """Prospectus chapter key -> standard chapter of the outline (by 第X节 number; front matter by position)."""
    if not outline:
        return {c["key"]: None for c in chapters}
    by_no = {c["number"]: c for c in outline["chapters"] if c.get("number")}
    front = next((c for c in outline["chapters"] if not c.get("number")), None)
    return {c["key"]: (by_no.get(_section_no(c["title"])) if _section_no(c["title"]) else front) for c in chapters}


def chapter_guide(guide_paths: list[Path], std: dict | None, chapter_title: str, combo_label: str) -> str:
    """General section + the section of the matching standard chapter, from the target combo's guide.md."""
    if not guide_paths:
        return (f"# 撰写要点\n\n本品种（{combo_label}）的知识尚未整理，没有撰写要点。请按 AGENTS.md、ORG_PROMPT.md 和原稿处理，"
                "对规则或口径不确定的内容列入 pending（needs_input）。\n")
    secs = _sections(guide_paths[0].read_text(encoding="utf-8"))
    general = next((v for k, v in secs.items() if k.startswith("通用")), "")
    own = secs.get(std["title"], "") if std else ""
    head = (f"# 撰写要点 · {combo_label} · 本章：{chapter_title}\n\n"
            + (f"> 对应标准章节：{std['title']}（{std['id']}）。\n" if std else "> 未在标准章节结构中找到对应章节，只提供通用要点。\n"))
    return "\n\n".join(x for x in (head, general, own) if x) + "\n"
