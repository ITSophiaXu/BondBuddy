"""Write a synthetic retained-run layout (host/input.json + shared/materials/m0.docx) for DocIR host tests.

Fictional issuer and text only. Used by the worker chapter-mode test and runnable standalone:
    python -m docir_cases.synthetic_run <root>
"""
import json
import sys
from pathlib import Path

from docx import Document

CHAPTERS = [
    ("第一节 风险提示及说明", ["本期债券面临利率风险。", "发行人截至2024年9月末的有息负债规模较大。"]),
    ("第二节 发行条款", ["本期债券发行规模不超过10亿元。"]),
    ("第三节 发行人基本情况", ["发行人成立于2001年。", "截至2024年9月末，发行人共有子公司5家。"]),
]


def write(root: Path, chapters=None) -> Path:
    shared, host = root / "shared", root / "host"
    (shared / "materials").mkdir(parents=True, exist_ok=True)
    (shared / "knowledge").mkdir(exist_ok=True)
    host.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_paragraph("虚构发行人2025年面向专业投资者非公开发行公司债券募集说明书")
    for title, paras in chapters or CHAPTERS:
        doc.add_heading(title, level=1)
        for p in paras:
            doc.add_paragraph(p)
    table = doc.add_table(rows=2, cols=3)
    for i, v in enumerate(["项目", "2024年9月末", "2023年末"]):
        table.cell(0, i).text = v
    for i, v in enumerate(["子公司数量", "5", "4"]):
        table.cell(1, i).text = v
    doc.save(shared / "materials" / "m0.docx")
    data = {"version": "codex-file-input-v1", "revision_author": "BondBuddy-synthetic", "baseline_path": "materials/m0.docx",
            "target": {"issuer_name": "虚构发行人", "market": "sse", "offering": "private",
                       "details": {"reporting_cutoff": "2025-06-30",
                                   "target_reporting_periods": [{"end": "2023-12-31", "period_kind": "annual"},
                                                                {"end": "2024-12-31", "period_kind": "annual"},
                                                                {"end": "2025-06-30", "period_kind": "interim"}],
                                   "source_prospectuses": [{"market": "sse", "offering": "private", "relation": "same_issuer",
                                                            "update_confirmation": {"same_offering": True},
                                                            "reporting_periods": [{"end": "2024-09-30"}]}]}},
            "materials": [{"path": "materials/m0.docx", "role": "historical", "editing_baseline": True}],
            "requirements": []}
    (host / "input.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return root


if __name__ == "__main__":
    write(Path(sys.argv[1]))
