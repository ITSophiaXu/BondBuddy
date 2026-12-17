"""Task cards and per-task agent workspaces."""
from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from .context import all_variables, render
from .knowledge import MARKETS, OFFERINGS
from .util import ROOT, norm_space, read_json, validate, write_json

ASSETS = Path(__file__).resolve().parent / "agent"


def match_chapter_prompts(chapters: list[dict], by_chapter: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """Map user per-chapter prompts to chapter keys. A prompt key matches a chapter whose normalized title
    starts with (or equals) the normalized key, e.g. "第四节" or "第四节发行人基本情况"."""
    out, unmatched = {}, []
    for k, text in (by_chapter or {}).items():
        nk = norm_space(k)
        hits = [c for c in chapters if norm_space(c["title"]).startswith(nk) or c["key"] == k]
        if len(hits) != 1:
            unmatched.append(k)
            continue
        out[hits[0]["key"]] = (out.get(hits[0]["key"], "") + "\n" + text).strip()
    return out, unmatched


def _mapping_note(m: dict) -> str:
    f = m["from"]["labels"][0] if m["from"] else None
    t = m["to"]["labels"][0] if m["to"] else None
    if m["action"] == "new_data":
        return f"原“{f}”的位置改为“{t}”，数值通过 docfacts 查询（期末日 {m['to']['end']}）"
    if m["action"] == "reuse_base":
        return f"原“{f}”的位置改为“{t}”，数值取自原稿中“{m['values_from']['labels'][0]}”对应的数字，不需要查询"
    if m["action"] == "remove":
        return f"移出“{f}”"
    return f"新增“{t}”（原稿没有对应位置），数值通过 docfacts 查询"


def build_tasks(prep: Path, project: dict, run_id: str) -> list[dict]:
    manifest = read_json(prep / "manifest.json")
    mapping = read_json(prep / "period_mapping.json")
    ledger = read_json(prep / "data" / "ledger.json")
    coverage: dict[str, int] = {}
    for f in ledger["facts"]:
        coverage[f["period"]["end"]] = coverage.get(f["period"]["end"], 0) + 1
    periods = {"mode": mapping["mode"], "keep_values_for": mapping["keep_values_for"],
               "mapping": [{"action": m["action"],
                            "from_labels": m["from"]["labels"] if m["from"] else [],
                            "to_labels": m["to"]["labels"] if m["to"] else [],
                            "to_end": m["to"]["end"] if m["to"] else None,
                            "values_from_labels": m["values_from"]["labels"] if m.get("values_from") else [],
                            "note": _mapping_note(m)} for m in mapping["mapping"]]}
    ctx = read_json(prep / "context" / "update_context.json")
    variables = all_variables(ctx)
    up = project.get("user_prompt") or {"global": "", "by_chapter": {}}
    # the project prompt may use {{变量}}; unknown names were already reported by prepare
    per_chapter, _ = match_chapter_prompts(manifest["chapters"], {k: render(v, variables)[0]
                                                                  for k, v in up.get("by_chapter", {}).items()})
    g = render(up.get("global", ""), variables)[0]
    t = project["target"]
    target = {"issuer_name": t["issuer_name"], "project_name": t.get("project_name"), "market": t["market"],
              "offering": t["offering"], "market_label": MARKETS[t["market"]], "offering_label": OFFERINGS[t["offering"]],
              "document_purpose": t.get("document_purpose"), "latest_period": t["latest_period"]}
    uctx = {"scenario": ctx["scenario"], "structure": ctx["structure"], "variables": ctx["variables"],
            "base_variables": ctx["base_variables"],
            "issues": [f"[{i['level']}] {i['message']}" for i in ctx["issues"]]}
    tasks = []
    for ch in manifest["chapters"]:
        base = {"schema_version": "1.0", "run_id": run_id, "attempt": 1,
                "target": target, "issue_params": t.get("issue_params") or {}, "update_context": uctx,
                "prompts": {"org_prompt_file": "ORG_PROMPT.md", "metrics_file": "METRICS.md",
                            "guide_file": "GUIDE.md",
                            "user_prompt": {"global": g, "chapter": per_chapter.get(ch["key"])},
                            "followup": None},
                "chapter": {"key": ch["key"], "title": ch["title"], "file": ch["file"], "char_count": ch["char_count"]},
                "periods": periods, "data": {"ledger": "data/ledger.json", "notes": "data/notes.json",
                                              "facts_by_period_end": coverage},
                "previous_errors": [], "outputs": {"chapter_file": ch["file"], "report": "out/report.json"}}
        if not ch["segments"]:
            tasks.append({**base, "task_id": ch["key"], "scope": None})
            continue
        ids = ch["block_ids"]
        for s in ch["segments"]:
            a, b = ids.index(s["first_block"]), ids.index(s["last_block"])
            tasks.append({**base, "task_id": f"{ch['key']}-{s['key']}",
                          "scope": {"first_block": s["first_block"], "last_block": s["last_block"],
                                    "from_heading": s["from_heading"], "block_ids": ids[a:b + 1]}})
    for t in tasks:
        validate(t, "task_card")
    return tasks


def _readonly(path: Path) -> None:
    for p in [path] + (list(path.rglob("*")) if path.is_dir() else []):
        if p.is_file():
            os.chmod(p, stat.S_IREAD)


def make_workspace(task: dict, prep: Path, ws: Path, copy_data: bool = True) -> Path:
    """One isolated directory per task. Only the chapter file and out/ are meant to be written; everything
    else is marked read-only. Read-only is a convenience, not the security boundary: the host re-checks the
    result against its own copies (prep/), so tampering with base/ or data/ inside the workspace is useless."""
    if ws.exists():
        for p in ws.rglob("*"):
            if p.is_file():
                os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
        shutil.rmtree(ws)
    rel = Path(task["chapter"]["file"])
    (ws / rel.parent).mkdir(parents=True)
    for d in ("base", "context", "tools", "out") + (("data",) if copy_data else ()):
        (ws / d).mkdir()
    shutil.copy(prep / rel, ws / rel)
    shutil.copy(prep / rel, ws / "base" / rel.name)
    if copy_data:  # otherwise task["data"] names the run's shared, read-only copy
        shutil.copy(prep / "data" / "ledger.json", ws / "data" / "ledger.json")
        shutil.copy(prep / "data" / "notes.json", ws / "data" / "notes.json")
    shutil.copy(ROOT / "lint.py", ws / "tools" / "docir_lint.py")
    for f in (ASSETS / "tools").glob("*.py"):
        shutil.copy(f, ws / "tools" / f.name)
    shutil.copy(ASSETS / "AGENTS.md", ws / "AGENTS.md")
    # agent-facing knowledge, rendered once per run by prepare (variables already replaced)
    ctxd = prep / "context"
    shutil.copy(ctxd / "ORG_PROMPT.md", ws / "ORG_PROMPT.md")
    shutil.copy(ctxd / "METRICS.md", ws / "METRICS.md")
    shutil.copy(ctxd / "guide" / f"{task['chapter']['key']}.md", ws / "GUIDE.md")
    manifest = read_json(prep / "manifest.json")
    toc = "\n".join(f"- {c['key']} {c['title']}（约 {c['char_count']} 字）" for c in manifest["chapters"])
    (ws / "context" / "toc.md").write_text("# 全文目录\n\n" + toc + "\n", encoding="utf-8")
    write_json(ws / "task.json", task)
    for p in ("base", "data", "tools", "context", "AGENTS.md", "ORG_PROMPT.md", "METRICS.md", "GUIDE.md", "task.json"):
        if (ws / p).exists():
            _readonly(ws / p)
    return ws


def update_task_file(ws: Path, task: dict) -> None:
    p = ws / "task.json"
    os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
    write_json(p, task)
    os.chmod(p, stat.S_IREAD)
