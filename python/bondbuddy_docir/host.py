"""[Phase 3/4] Host commands for multi-chapter File Authoring.

The worker calls these with paths it owns; none of them talks to a model:

  prepare    locked BondBuddy input -> DocIR chapters, financial ledger, update context, task cards
  workspace  build one chapter workspace (under the attempt's writable output/) from the prepared run
  check      host validation of one returned chapter (lint against the host's own copies + report rules)
  assemble   merge accepted chapters, whole-document consistency, pending items, tracked/clean Word export

Ported from the DocIR POC (bondbuddy-multi-chapter, docir/orchestrator.py). The POC's runners and
orchestration loop are not ported: BondBuddy's task runtime executes each chapter as an Agent task.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import date
from pathlib import Path

from . import knowledge as kn
from .context import all_variables, build_context, render
from .converter import convert
from .exporter import export
from .extract import extract
from .lint import MARK_RE, Sources, check_report, consistency_issues, lint
from .prompts import metrics_status
from .tasks import build_tasks, make_workspace, match_chapter_prompts, update_task_file
from .util import ROOT, read_json, validate, write_json

TURN_TEMPLATE = ROOT / "agent" / "turn_prompt.md"
FINANCIAL_ROLES = {"audit", "financial", "interimFinancial", "notes"}


# ------------------------------------------------------------------ input mapping
def _latest(periods: list[dict]) -> dict | None:
    ends = sorted(p["end"] for p in periods or [] if p.get("end"))
    if not ends:
        return None
    d = date.fromisoformat(ends[-1])
    return {"year": d.year, "month": d.month}


def project_from_input(data: dict, root: Path) -> dict:
    """BondBuddy locked input (codex-file-input-v1) -> the POC project shape used by prepare.
    `root` is the directory the input's relative material paths refer to."""
    target, details = data["target"], data["target"].get("details") or {}
    source = (details.get("source_prospectuses") or [{}])[0]
    confirm = source.get("update_confirmation") or {}
    cutoff = details.get("reporting_cutoff")
    periods = details.get("target_reporting_periods") or []
    annual_ends = sorted(p["end"] for p in periods if p.get("period_kind") == "annual" and p.get("end"))
    financials = []
    for m in data["materials"]:
        if m.get("role") not in FINANCIAL_ROLES or m.get("editing_baseline"):
            continue
        suffix = Path(m["path"]).suffix.lower()
        if suffix not in (".xlsx", ".docx"):
            continue        # PDF statements are not extracted by DocIR; they stay readable through read_material.py
        end = cutoff if m["role"] == "interimFinancial" else (annual_ends[-1] if annual_ends else None)
        financials.append({"path": str(root / m["path"]), "kind": "statements" if suffix == ".xlsx" else "notes",
                           **({"period_end": end} if end else {})})
    # Same order as the POC projects: statements before notes, newest period first. File and fact
    # ids follow this order, so the ledger matches a POC run of the same materials.
    financials.sort(key=lambda f: (f["kind"] != "statements", f.get("period_end") is None,
                                   "".join(chr(0x10FFFF - ord(c)) for c in f.get("period_end", ""))))
    latest = _latest([{"end": cutoff}]) if cutoff else _latest(periods)
    if not latest or not data.get("baseline_path"):
        raise ValueError("DOCIR_INPUT_INCOMPLETE")
    notes = "\n".join(x for x in [details.get("supplementary_notes") or "",
                                  *[r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)
                                    for r in data.get("requirements") or []]] if x)
    return {
        "target": {"issuer_name": target["issuer_name"], "market": target["market"], "offering": target["offering"],
                   # No report_periods: like the POC, the structure follows the original for the same issuer
                   # and offering, otherwise the product knowledge (context.decide_structure).
                   "latest_period": latest, "issue_params": None},
        "base": {"prospectus": str(root / data["baseline_path"]),
                 "market": source.get("market") or target["market"],
                 "offering": source.get("offering") or target["offering"],
                 "same_issuer": source.get("relation") == "same_issuer",
                 "same_offering": bool(confirm.get("same_offering")),
                 "latest_period": _latest(source.get("reporting_periods") or [])},
        "materials": {"financials": financials},
        "user_prompt": {"global": notes, "by_chapter": {}},
        "config": str(ROOT / "knowledge"),
    }


# ------------------------------------------------------------------ prepare
def _render_context_files(cdir: Path, knowledge: dict, ctx: dict, manifest: dict, project: dict) -> list[str]:
    """Agent-facing ORG_PROMPT.md, METRICS.md and guide/<chapter>.md with {{变量}} replaced (POC, unchanged)."""
    variables = all_variables(ctx)
    paths = knowledge["_paths"]
    errors: list[str] = []

    def put(name: str, text: str, origin: str):
        out, unknown = render(text, variables)
        if unknown:
            errors.append(f"{origin} 中引用了未定义的变量：{'、'.join(sorted(set(unknown)))}")
        (cdir / name).parent.mkdir(parents=True, exist_ok=True)
        (cdir / name).write_text(out, encoding="utf-8")

    org = paths["org_prompt"]
    put("ORG_PROMPT.md", re.sub(r"<!--.*?-->\s*", "", org[0].read_text(encoding="utf-8"), flags=re.S) if org
        else "# 组织写作规范\n\n（未提供）\n", "组织写作规范")
    put("METRICS.md", kn.merged_markdown(paths["metrics"], "财务指标公式（合并）"), "指标公式")
    std = kn.match_outline(kn.load_outline(knowledge["target"]["combo"]), manifest["chapters"])
    for ch in manifest["chapters"]:
        put(f"guide/{ch['key']}.md", kn.chapter_guide(paths["guide"], std[ch["key"]], ch["title"],
                                                     knowledge["target"]["label"]), "撰写要点")
    up = project.get("user_prompt") or {}
    for k, v in [("global", up.get("global", ""))] + list((up.get("by_chapter") or {}).items()):
        _, unknown = render(v, variables)
        if unknown:
            errors.append(f"本期要求（{k}）中引用了未定义的变量：{'、'.join(sorted(set(unknown)))}")
    return errors


# Chapters longer than this (characters of text and table cells) become several tasks, cut at second-level
# headings and, inside an oversized second-level section, at third-level headings. The longest chapter
# set the whole run's time (Renqiu June 财务会计信息 58k chars: 46-76 minutes as one task).
SEGMENT_LIMIT = 15000


def prepare(input_path: Path, materials_root: Path, out: Path, run_id: str, segment_limit: int = SEGMENT_LIMIT) -> dict:
    """Split, extract and plan once. Deterministic for the same locked input, so a new lease may redo it."""
    project = project_from_input(read_json(input_path), materials_root)
    prep = out / "prep"
    if prep.exists():
        shutil.rmtree(prep)
    prep.mkdir(parents=True)
    write_json(out / "project.json", project)
    manifest, doc_blocks = convert(Path(project["base"]["prospectus"]), prep, segment_limit)
    ledger, notes, quality = extract(project["materials"]["financials"])
    validate(ledger, "ledger")
    validate(notes, "notes")
    write_json(prep / "data" / "ledger.json", ledger)
    write_json(prep / "data" / "notes.json", notes)
    blocks = {b["id"]: b for b in doc_blocks}
    header_cells = [cell for ch in manifest["chapters"] if "财务" in ch["title"]
                    for bid in ch["block_ids"] if blocks[bid]["kind"] == "t" and blocks[bid]["rows"]
                    for cell in blocks[bid]["rows"][0]]
    knowledge = kn.resolve(project)
    ctx, mapping = build_context(project, header_cells, knowledge, ledger)
    validate(ctx, "update_context")
    validate(mapping, "period_mapping")
    write_json(prep / "context" / "update_context.json", ctx)
    write_json(prep / "period_mapping.json", mapping)
    warnings = _render_context_files(prep / "context", knowledge, ctx, manifest, project)
    _, unmatched = match_chapter_prompts(manifest["chapters"], project["user_prompt"]["by_chapter"])
    warnings += [f"按章节要求“{k}”没有唯一匹配的章节，未生效" for k in unmatched]
    st = metrics_status((prep / "context" / "METRICS.md").read_text(encoding="utf-8"))
    if st.get("待确认") or st.get("原稿公式"):
        warnings.append(f"财务指标公式：待确认 {st.get('待确认', 0)} 项、未经业务确认的原稿公式 {st.get('原稿公式', 0)} 项")
    warnings += [f"[{i['level']}] {i['message']}" for i in ctx["issues"] if i["level"] != "info"]
    # The POC's data-quality report, unchanged in shape (schema: check_report).
    report = {"schema_version": "1.0", "generated_at": date.today().isoformat() + "T00:00:00Z", "files": quality["files"],
              "conflicts": quality["conflicts"], "note_mismatches": quality.get("note_mismatches", []),
              "chapters": [{"key": c["key"], "title": c["title"], "char_count": c["char_count"],
                            "segments": len(c["segments"])} for c in manifest["chapters"]],
              "period_mapping": {"mode": mapping["mode"],
                                 "pairs": [{"from": m["from"]["labels"][0] if m["from"] else None,
                                            "to": m["to"]["labels"][0] if m["to"] else None, "action": m["action"]}
                                           for m in mapping["mapping"]]},
              "update_context": {"target": ctx["knowledge"]["target"], "base": ctx["knowledge"]["base"],
                                 "structure": ctx["structure"], "scenario": ctx["scenario"],
                                 "report_period": ctx["variables"]["报告期"],
                                 "base_report_period": ctx["base_variables"]["报告期"],
                                 "required_materials": ctx["required_materials"], "issues": ctx["issues"]},
              "warnings": warnings}
    validate(report, "check_report")
    write_json(prep / "check_report.json", report)
    tasks = build_tasks(prep, project, run_id)
    for t in tasks:
        write_json(prep / "tasks" / f"{t['task_id']}.json", t)
    summary = {"version": "docir-prepare-v1", "chapters": len(manifest["chapters"]),
               "blocks": manifest["document"]["block_count"], "facts": len(ledger["facts"]),
               "note_tables": len(notes["tables"]), "conflicts": len(ledger["conflicts"]),
               "files": quality["files"], "report_period": ctx["variables"]["报告期"],
               "base_report_period": ctx["base_variables"]["报告期"], "structure": ctx["structure"]["label"],
               "period_mapping": [{"from": m["from"]["labels"][0] if m["from"] else None,
                                   "to": m["to"]["labels"][0] if m["to"] else None, "action": m["action"]}
                                  for m in mapping["mapping"]],
               "warnings": warnings,
               "tasks": [{"task_id": t["task_id"], "chapter_key": t["chapter"]["key"], "title": t["chapter"]["title"],
                          "file": t["chapter"]["file"], "char_count": t["chapter"]["char_count"],
                          "scoped": t.get("scope") is not None} for t in tasks]}
    write_json(out / "prepare.json", summary)
    return summary


# ------------------------------------------------------------------ one chapter
def _task(prep: Path, task_id: str) -> dict:
    if not re.fullmatch(r"c\d{2}(-s[1-9]\d*)?", task_id):
        raise ValueError("DOCIR_TASK_INVALID")
    return read_json(prep / "tasks" / f"{task_id}.json")


def turn_input(task: dict, attempt: int, errors: list[dict]) -> str:
    """POC turn prompt: '## first' for attempt 1, '## retry' with the host's errors afterwards."""
    text = TURN_TEMPLATE.read_text(encoding="utf-8")
    sections = dict(re.findall(r"^## (\w+)\n(.*?)(?=^## |\Z)", text, flags=re.M | re.S))
    body = sections["first" if attempt == 1 else "retry"].strip()
    lines = "\n".join(f"- [{e['rule']}] {e.get('block_id') or '-'}: {e['message']}" for e in errors[:40])
    return body.format(task_id=task["task_id"], chapter_title=task["chapter"]["title"],
                       chapter_file=task["chapter"]["file"], attempt=attempt - 1, errors=lines)


def workspace(prep: Path, task_id: str, ws: Path, attempt: int = 1, errors: list[dict] | None = None,
              previous: Path | None = None, shared_data: str | None = None) -> dict:
    """Build the POC chapter workspace at `ws`. A retry starts from the previous attempt's chapter.

    `shared_data` (relative to `ws`) points at the run's read-only ledger and notes; the workspace then
    holds no copy of them and the task card names that location."""
    task = _task(prep, task_id)
    if shared_data:
        task = {**task, "data": {**task["data"], "ledger": f"{shared_data}/ledger.json", "notes": f"{shared_data}/notes.json"}}
    make_workspace(task, prep, ws, copy_data=not shared_data)
    if attempt > 1:
        task = {**task, "attempt": attempt, "previous_errors": (errors or [])[:40]}
        update_task_file(ws, task)
    if previous is not None:
        shutil.copy(previous, ws / task["chapter"]["file"])
    return {"task_id": task_id, "chapter_file": task["chapter"]["file"], "turn_input": turn_input(task, attempt, errors or [])}


def check(prep: Path, task_id: str, chapter: Path, report: Path | None) -> dict:
    """Host validation of a returned chapter, against the host's own copies (POC run loop, unchanged rules)."""
    task = _task(prep, task_id)
    base_md = (prep / task["chapter"]["file"]).read_text(encoding="utf-8")
    new_md = chapter.read_text(encoding="utf-8")
    scope = set(task["scope"]["block_ids"]) if task.get("scope") else None
    errors = lint(base_md, new_md, scope, Sources.load(prep / "data"))
    data = None
    try:
        data = read_json(report)
        validate(data, "agent_report")
        if data["task_id"] != task_id:
            errors.append({"rule": "R00", "block_id": None, "message": "report.task_id 不一致"})
        errors += check_report(new_md, data)
    except Exception as e:  # noqa: BLE001 - any malformed or missing report is a validation error
        errors.append({"rule": "R00", "block_id": None, "message": f"out/report.json 缺失或格式错误：{e}"})
    status = "failed" if errors else ("no_change" if data["result"] == "no_change" else "committed")
    return {"task_id": task_id, "status": status, "errors": errors[:200], "report": data if not errors else None}


# ------------------------------------------------------------------ merge + export
def _chunks(md: str) -> list[tuple[str, str]]:
    out, cur_id, buf = [], None, []
    for line in md.splitlines():
        m = MARK_RE.match(line)
        if m:
            if cur_id is not None:
                out.append((cur_id, "\n".join(buf).strip("\n")))
            cur_id, buf = m.group(1), [line]
        elif cur_id is not None:
            buf.append(line)
    if cur_id is not None:
        out.append((cur_id, "\n".join(buf).strip("\n")))
    return out


def merge_chapter(base_md: str, results: list[tuple[dict | None, str]]) -> str:
    """POC merge: a whole-chapter result replaces the base; scoped results replace their block range."""
    if len(results) == 1 and results[0][0] is None:
        return results[0][1]
    base = _chunks(base_md)
    out, i = [], 0
    ranges = {s["first_block"]: (s, md) for s, md in results if s}
    while i < len(base):
        bid, raw = base[i]
        if bid in ranges:
            s, md = ranges[bid]
            ch = _chunks(md)
            ids = [c[0] for c in ch]
            a, b = ids.index(s["first_block"]), ids.index(s["last_block"])
            while b + 1 < len(ch) and ch[b + 1][0] == "new":
                b += 1
            out += [c[1] for c in ch[a:b + 1]]
            while i < len(base) and base[i][0] != s["last_block"]:
                i += 1
            i += 1
            continue
        out.append(raw)
        i += 1
    return "\n\n".join(out) + "\n"


def assemble(out: Path, results_path: Path, tracked: Path, clean: Path | None, author: str) -> dict:
    """results.json: [{task_id, status, chapter (path) | null, report | null, errors}] in any order.
    Failed or missing chapters keep the original text and become pending items; nothing is dropped."""
    prep = out / "prep"
    manifest = read_json(prep / "manifest.json")
    results = {r["task_id"]: r for r in read_json(results_path)}
    tasks = [read_json(p) for p in sorted((prep / "tasks").glob("*.json"))]
    merged = out / "merged"
    if merged.exists():
        shutil.rmtree(merged)
    pending: list[dict] = []
    counts = {"committed": 0, "no_change": 0, "failed": 0}
    for ch in manifest["chapters"]:
        base_md = (prep / ch["file"]).read_text(encoding="utf-8")
        edited = []
        for t in (t for t in tasks if t["chapter"]["key"] == ch["key"]):
            r = results.get(t["task_id"]) or {"status": "failed", "errors": [{"message": "章节任务未完成"}]}
            counts[r["status"] if r["status"] in counts else "failed"] += 1
            if r["status"] in ("committed", "no_change") and r.get("chapter"):
                edited.append((t.get("scope"), Path(r["chapter"]).read_text(encoding="utf-8")))
                pending += [{"task_id": t["task_id"], "chapter_key": ch["key"], **p} for p in (r.get("report") or {}).get("pending", [])]
            else:
                pending.append({"task_id": t["task_id"], "chapter_key": ch["key"], "block_id": None, "kind": "chapter_failed",
                                "description": "; ".join(e["message"] for e in (r.get("errors") or [])[:5]) or "章节未通过宿主校验，保留原文"})
        md = merge_chapter(base_md, edited) if edited else base_md
        (merged / ch["file"]).parent.mkdir(parents=True, exist_ok=True)
        (merged / ch["file"]).write_text(md, encoding="utf-8")
    consistency = consistency_issues([p.read_text(encoding="utf-8") for p in sorted((merged / "doc" / "sections").glob("*.md"))])
    for c in read_json(prep / "data" / "ledger.json")["conflicts"]:
        pending.append({"task_id": None, "chapter_key": None, "block_id": None, "kind": "conflict",
                        "description": f"资料冲突：{c['item']} {c['period_end']} " +
                                       " vs ".join(f"{v['file_id']}={v['value']}" for v in c["values"])})
    exported = export(out, tracked, False, author, base_dir=prep / "doc" / "sections", new_dir=merged / "doc" / "sections")
    clean_report = export(out, clean, True, author, base_dir=prep / "doc" / "sections",
                          new_dir=merged / "doc" / "sections") if clean else None
    summary = {"version": "docir-assemble-v1", "counts": counts, "consistency": consistency,
               "pending": pending, "export": {k: exported[k] for k in ("revisions", "paragraphs", "tables",
                                                                      "new_paragraphs", "fallbacks", "skipped")},
               "clean_revisions": clean_report["revisions"] if clean_report else None}
    write_json(out / "assemble.json", summary)
    return summary


# ------------------------------------------------------------------ CLI
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bondbuddy_docir.host")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--materials-root", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--run-id", required=True)
    p.add_argument("--segment-limit", type=int, default=SEGMENT_LIMIT, help="0 keeps one task per chapter")
    w = sub.add_parser("workspace")
    w.add_argument("--out", type=Path, required=True)
    w.add_argument("--task", required=True)
    w.add_argument("--ws", type=Path, required=True)
    w.add_argument("--attempt", type=int, default=1)
    w.add_argument("--errors", type=Path)
    w.add_argument("--previous", type=Path)
    w.add_argument("--shared-data")
    tp = sub.add_parser("turn")
    tp.add_argument("--out", type=Path, required=True)
    tp.add_argument("--task", required=True)
    tp.add_argument("--attempt", type=int, default=1)
    tp.add_argument("--errors", type=Path)
    c = sub.add_parser("check")
    c.add_argument("--out", type=Path, required=True)
    c.add_argument("--task", required=True)
    c.add_argument("--chapter", type=Path, required=True)
    c.add_argument("--report", type=Path)
    a = sub.add_parser("assemble")
    a.add_argument("--out", type=Path, required=True)
    a.add_argument("--results", type=Path, required=True)
    a.add_argument("--tracked", type=Path, required=True)
    a.add_argument("--clean", type=Path)
    a.add_argument("--author", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "prepare":
        result = prepare(args.input, args.materials_root, args.out, args.run_id, args.segment_limit)
    elif args.cmd == "workspace":
        errors = read_json(args.errors) if args.errors else []
        result = workspace(args.out / "prep", args.task, args.ws, args.attempt, errors, args.previous, args.shared_data)
    elif args.cmd == "turn":
        errors = read_json(args.errors) if args.errors else []
        task = _task(args.out / "prep", args.task)
        result = {"task_id": args.task, "chapter_file": task["chapter"]["file"],
                  "turn_input": turn_input(task, args.attempt, errors)}
    elif args.cmd == "check":
        result = check(args.out / "prep", args.task, args.chapter, args.report)
    else:
        result = assemble(args.out, args.results, args.tracked, args.clean, args.author)
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
