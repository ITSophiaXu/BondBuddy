import unittest
from collections import Counter

from scripts.eval.scorers.update import align


def manuscript(sections):
    paragraphs, ordinals = [], Counter()
    def append(path, text, heading):
        ordinals[tuple(path)] += 1
        order = len(paragraphs) + 1
        paragraphs.append(dict(story="body", section=list(path), order=order, ordinal=ordinals[tuple(path)],
                               role="heading" if heading else "paragraph", text=text, format={},
                               level=len(path)-1 if heading else None, numbering="none",
                               locator={"part": "word/document.xml", "paragraph": order}))
    append(["总章"], "总章", True)
    for title, lines in sections:
        path = ["总章", title]
        append(path, title, True)
        for line in lines:
            append(path, line, False)
    return dict(paragraphs=paragraphs, tables=[], headings=[p for p in paragraphs if p["role"] == "heading"],
                toc=[], sections=[], formula_notes=[])


class PhysicalSectionTest(unittest.TestCase):
    def test_repeated_sibling_headings_keep_their_own_evidence_when_renamed_and_reordered(self):
        a = ["本批合成资产已由甲方按照约定登记入账。", "形成原值的各笔购置凭证均留存在甲方档案。"]
        b = ["园区西部绿化植物种植明细已逐行抄录。", "次年栽种的樱花以及松柏均记入苗圃名册。"]
        c = ["交通线路起讫站点已经经过运营机构审定。", "周末开往终点的晚班发车时刻已经公布。"]
        before = manuscript([("项目经营情况", a), ("项目经营情况", b), ("项目经营情况", c)])
        after = manuscript([("项目经营概况", b), ("项目经营情况", c), ("项目经营情况", a)])
        outcome = align.compare_documents(before, after, target={})
        self.assertEqual(outcome["alignment"]["aligned"], len(before["paragraphs"]))
        for row in outcome["observations"]:
            if row["kind"] == "sentence" and row["old"]:
                self.assertEqual(row["actual"], "unchanged")
        self.assertEqual(len([s for s in outcome["alignment_by_section"] if len(s["section"])==2]), 3)

    def test_same_paragraph_cannot_transfer_to_an_unrelated_sibling(self):
        moved = ["本批合成资产已由甲方按照约定登记入账。", "形成原值的各笔购置凭证均留存在甲方档案。"]
        before = manuscript([("项目经营情况", moved), ("董事会", [])])
        after = manuscript([("项目经营情况", []), ("董事会", moved)])
        result = align.compare_documents(before, after, target={})
        states = [r["actual"] for r in result["observations"] if r["kind"] == "sentence"]
        self.assertEqual(Counter(states), {"added": 2, "deleted": 2})
