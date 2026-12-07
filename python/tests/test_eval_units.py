import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from docx import Document


ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "scripts" / "eval_direct.py"


def write_doc(path, paragraphs, rows=()):
    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    if rows:
        table = doc.add_table(rows=0, cols=len(rows[0]))
        for values in rows:
            for cell, value in zip(table.add_row().cells, values):
                cell.text = value
    doc.save(path)


class UnitEvaluation(unittest.TestCase):
    def test_signed_review_reads_exact_cell_and_sentence_coordinates(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import review_inputs
            cell = "docx/t/13/4/2"
            note = "\n".join((
                "## 待人工确认", "- 请核对 `" + cell + "#s2t1` 及 docx/t/13/r4。",
                "<!-- bondbuddy:unit-deletions:start -->",
                "### 无据删除（未恢复，请核对）", "#### 披露",
                f"- {cell}#s2 · 原文「旧句」", f"- {cell}#s2n1 · 原文「旧数」",
                "### 已恢复无据删除", f"- {cell}#s2a1 · 原文「限定」",
                "### 大幅改写，请核对", f"- {cell}#s2t1 · 原文「期间」",
                "### 有依据的删除", f"- {cell}（第 3 个数） · 原文「旧数」 · 到期日（expired） 2024年",
                f"- {cell}#t2 · 原文「期间」", f"- {cell}#n1 · 原文「数字」",
                "- docx/t/13/r4 · 原文「一行」", "- docx/t/13 · 原文「整表」",
                f"- {cell}#s3n · 原文「坏后缀」", f"- {cell}#s3/1 · 原文「坏后缀」",
                f"- {cell}（第 三 个数） · 原文「坏后缀」", "<!-- bondbuddy:unit-deletions:end -->",
            )).encode()
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "note.md").write_bytes(note)
                (root / "summary.json").write_text(json.dumps({"delivery_note": {
                    "byte_size": len(note), "sha256": sha256(note).hexdigest()}}))
                rows, pending = review_inputs(root / "summary.json", root / "note.md")
            self.assertEqual([(r["unit_id"], r["group"]) for r in rows], [
                (cell + "#s2", "unrestored"), (cell + "#s2n1", "unrestored"),
                (cell + "#s2a1", "restored"), (cell + "#s2t1", "rewrite"),
                *((unit, "verified") for unit in (cell + "#n3", cell + "#t2", cell + "#n1",
                                                  "docx/t/13/r4", "docx/t/13"))])
            self.assertEqual(rows[4]["basis"], "expired")
            self.assertEqual(pending, {cell + "#s2t1", "docx/t/13/r4"})
        finally:
            sys.path.remove(str(ROOT / "scripts"))

    def test_narrative_cell_scores_use_the_signed_sentence_and_actual_standard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kept = "保留提示。"
            lost = "旧担保项目余额为23万元。"
            old = [["类别", "情况"], ["应删除", kept + lost], ["标准有改写", kept + lost],
                   ["标准保留", kept + lost], ["人工已列", kept + lost], ["原生数字", kept + lost]]
            gold = [*old[:1], ["应删除", kept], ["标准有改写", kept + lost.replace("23", "25")],
                    *old[3:]]
            made = [*old[:1], *[[row[0], kept] for row in old[1:4]], old[4], [old[5][0], kept]]
            for name, rows in (("old", old), ("gold", gold), ("made", made)):
                write_doc(root / (name + ".docx"), [], rows)
            source = "docx/t/0"
            truth = [{"id": "removed", "unit": source + "/1/1#s2", "expect": "delete"},
                     {"id": "pending", "unit": source + "/4/1#s2", "expect": "delete"},
                     {"id": "flat-number", "unit": source + "/5/1#n1", "expect": "keep"}]
            (root / "truth.json").write_text(json.dumps(truth))
            note = ("## 待人工确认\n<!-- bondbuddy:unit-deletions:start -->\n"
                    "### 无据删除（未恢复，请核对）\n- " + source + "/4/1#s2 · 原文「原事项」\n"
                    "### 有依据的删除\n- " + source + "/1/1#s2 · 原文「原事项」 · 到期日（expired） 2024年\n"
                    "<!-- bondbuddy:unit-deletions:end -->\n").encode()
            (root / "note.md").write_bytes(note)
            (root / "summary.json").write_text(json.dumps({"delivery_note": {
                "sha256": sha256(note).hexdigest(), "byte_size": len(note)}}))
            subprocess.run([sys.executable, CLI, "--baseline", root / "old.docx", "--standard", root / "gold.docx",
                            "--draft", root / "made.docx", "--truth", root / "truth.json", "--guard", root / "summary.json",
                            "--delivery-note", root / "note.md", "--out", root / "result.json"], check=True, capture_output=True)
            report = json.loads((root / "result.json").read_bytes())
            self.assertEqual(report["unresolved_truth_ids"], [])
            self.assertEqual(report["unit_metrics"], {"unsupported_deletions": 1, "unsupported_updates": 0,
                             "missed_deletions": 0, "outside_truth_deletions": 1,
                             "justified_precision": {"expired": {"correct": 1, "total": 1, "rate": 1.0}}})
            self.assertEqual({(d["metric"], d["unit"]) for d in report["details"]},
                             {("justified_deletion", source + "/1/1#s2"),
                              ("outside_truth_deletions", source + "/3/1#s2"),
                              ("unsupported_deletions", source + "/5/1#s2")})

    def test_native_cell_number_keeps_its_sentence_after_a_preceding_deletion(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import score
            table = lambda value: [{"kind": "t", "loc": "docx/t/0", "rows": [["项目", "情况"], ["债务", value]]}]
            old = "已解除的担保金额为13万元。其余债券余额为25万元。"
            for new, updates in (("其余债券余额为25万元。", 0), ("其余债券余额为30万元。", 1)):
                with self.subTest(new=new):
                    loc = "docx/t/0/1/1#n2"
                    truth = [{"id": "balance", "loc": loc, "original": "", "action": "keep", "standard": None}]
                    result = score(table(old), table(old), table(new), truth, [])
                    self.assertEqual(result["unit_metrics"]["unsupported_updates"], updates)
                    self.assertEqual(result["unit_metrics"]["outside_truth_deletions"], 1)
                    self.assertEqual(result["unresolved_truth_ids"], [])
        finally:
            sys.path.remove(str(ROOT / "scripts"))

    def test_inserted_cell_sentence_does_not_replace_an_original_amount_or_period(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import score
            table = lambda value: [{"kind": "t", "loc": "docx/t/0", "rows": [["项目", "情况"], ["债务", value]]}]
            old = "2024年债券余额为25万元。"
            prefix = "2025年新增票据金额为18万元。"
            loc = "docx/t/0/1/1"
            truth = [{"id": code, "loc": loc + "#" + code, "action": "keep", "original": "", "standard": None}
                     for code in ("n1", "t1")]
            for body, changed in ((old, set()), (old.replace("25", "30"), {"n1"}),
                                  (old.replace("2024", "2023"), {"t1"})):
                with self.subTest(body=body):
                    result = score(table(old), table(prefix + old), table(prefix + body), truth, [])
                    self.assertEqual(result["unresolved_truth_ids"], [])
                    self.assertEqual({d["unit"] for d in result["details"] if d["metric"] == "unsupported_updates"},
                                     {loc + "#" + code for code in changed})
        finally:
            sys.path.remove(str(ROOT / "scripts"))

    def test_cell_slot_truth_aliases_count_once_and_conflicts_are_unresolved(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import score
            table = [{"kind": "t", "loc": "docx/t/0", "rows": [["说明", "2024年债券余额为25万元。"]]}]
            loc = "docx/t/0/0/1"
            for code in ("n1", "t1"):
                for other_action in ("keep", "delete"):
                    for order in ((code, "s1" + code), ("s1" + code, code)):
                        with self.subTest(code=code, action=other_action, order=order):
                            truth = [{"id": slot, "loc": loc + "#" + slot, "action": action,
                                      "original": "", "standard": None} for slot, action in zip(order, ("keep", other_action))]
                            result = score(table, table, table, truth, [])
                            conflict = other_action == "delete"
                            self.assertEqual(result["resolved_truth_units"], 0 if conflict else 1)
                            self.assertEqual(set(result["unresolved_truth_ids"]), set(order) if conflict else set())
                            self.assertEqual(result["details"], [])
        finally:
            sys.path.remove(str(ROOT / "scripts"))

    def test_same_sentence_insertions_preserve_source_slots_in_paragraphs_and_cells(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import score
            for kind, loc in (("p", "docx/p/0#s1"), ("t", "docx/t/0/0/1#s1")):
                def doc(value):
                    if kind == "p":
                        return [{"kind": "p", "loc": "docx/p/0", "text": value}]
                    return [{"kind": "t", "loc": "docx/t/0", "rows": [["说明", value]]}]

                cases = [
                    ("2024年借款余额为25万元。", "2023年新增项目0万元，2024年借款余额为25万元。", ("t1", "n1"), set()),
                    ("2024年借款余额为25万元。", "2023年新增项目0万元，2024年借款余额为30万元。", ("t1", "n1"), {"n1"}),
                    ("借款分别为25万元、30万元。", "借款分别为18万元、25万元、30万元。", ("n1", "n2"), set()),
                    ("借款25万元，存款30万元。", "借款30万元，存款25万元。", ("n1", "n2"), {"n1", "n2"}),
                ]
                for old, new, slots, expected in cases:
                    with self.subTest(kind=kind, new=new):
                        truth = [{"id": s, "loc": loc + s, "action": "keep", "original": "", "standard": None}
                                 for s in slots]
                        result = score(doc(old), doc(old), doc(new), truth, [])
                        self.assertEqual(result["unresolved_truth_ids"], [])
                        self.assertEqual({d["unit"] for d in result["details"] if d["metric"] == "unsupported_updates"},
                                         {loc + s for s in expected})
        finally:
            sys.path.remove(str(ROOT / "scripts"))

    def test_whole_kept_cell_counts_changes_to_retained_source_values(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import score
            table = lambda text: [{"kind": "t", "loc": "docx/t/0", "rows": [["项目", text]]}]
            loc = "docx/t/0/0/1"
            truth = [{"id": "cell", "loc": loc, "original": "", "action": "keep", "standard": None}]
            old = "2024年借款为25万元。"
            extra = "2025年新增票据18万元。"
            for body, updates in ((old, 0), (old.replace("25", "30"), 1), (old.replace("2024", "2023"), 1)):
                with self.subTest(body=body):
                    result = score(table(old), table(extra + old), table(extra + body), truth, [])
                    self.assertEqual(result["unit_metrics"]["unsupported_updates"], updates)
            invented = score(table(old), table(old), table(extra + old), truth, [])
            self.assertEqual(invented["unit_metrics"]["unsupported_updates"], 1)
        finally:
            sys.path.remove(str(ROOT / "scripts"))

    def test_removed_truth_period_remains_reportable_when_the_sentence_survives(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import score
            for kind, loc in (("p", "docx/p/0"), ("t", "docx/t/0/0/1")):
                def doc(s):
                    return ([{"kind": "p", "loc": loc, "text": s}] if kind == "p" else
                            [{"kind": "t", "loc": "docx/t/0", "rows": [["项目", s]]}])
                old, new = "2024年借款为25万元。", "借款为25万元。"
                for label in (loc + ("#s1t1" if kind == "p" else "#t1"), loc):
                    with self.subTest(label=label):
                        truth = [{"id": "keep", "loc": label, "original": "", "action": "keep", "standard": None}]
                        result = score(doc(old), doc(old), doc(new), truth, [])
                        self.assertEqual(result["unit_metrics"]["unsupported_deletions"], 1)
                        self.assertEqual(result["unit_metrics"]["unsupported_updates"], 0)
        finally:
            sys.path.remove(str(ROOT / "scripts"))

    def test_one_retained_date_cannot_cover_two_original_period_facts(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import score
            doc = lambda text: [{"kind": "p", "loc": "docx/p/0", "text": text}]
            old = "2024年借款25万元，2024年存款30万元。"
            truth = [{"id": i, "loc": f"docx/p/0#s1t{i}", "original": "", "action": "keep", "standard": None}
                     for i in (1, 2)]
            for new, missing in (("借款25万元，2024年存款30万元。", 1), ("2024年借款25万元，存款30万元。", 2),
                                 (old, None)):
                with self.subTest(missing=missing):
                    result = score(doc(old), doc(old), doc(new), truth, [])
                    losses = [d["unit"] for d in result["details"] if d["metric"] == "unsupported_deletions"]
                    self.assertEqual(losses, [] if missing is None else [f"docx/p/0#s1t{missing}"])
                    self.assertEqual(result["unit_metrics"]["unsupported_updates"], 0)
        finally:
            sys.path.remove(str(ROOT / "scripts"))

    def test_final_guard_and_delivery_note_supply_distinct_manual_and_verified_units(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = ["解除的旧担保事项。", "已终止的旧协议。", "应删除的旧事项。", "另一个已结束项目。"]
            original, standard, made = [root / name for name in ("old.docx", "gold.docx", "made.docx")]
            write_doc(original, source)
            write_doc(standard, [""] * len(source))
            write_doc(made, [*source[:3], ""])
            (root / "truth.json").write_text(json.dumps(
                [{"id": i, "unit": f"docx/p/{i}", "expect": "delete"} for i in range(4)]), encoding="utf-8")
            (root / "guard.json").write_text(json.dumps({
                "manual_review": [{"id": "item-0", "loc": "docx/p/0", "reason": "UNRESOLVED"}],
                "unit_deletion_review": [{"unit_id": "docx/p/3", "group": "verified", "basis": "expired"}]}),
                encoding="utf-8")
            note = """## 待人工确认

- 请核实 `docx/p/1` 的终止日期。

<!-- bondbuddy:unit-deletions:start -->
### 有依据的删除
#### 诉讼
- docx/p/3 · 原文「旧项目」 · 到期日（expired） 2024年6月末
<!-- bondbuddy:unit-deletions:end -->

## 其他说明

- docx/p/2 已阅读。
"""
            (root / "final-delivery.md").write_text(note, encoding="utf-8")
            subprocess.run([sys.executable, CLI, "--baseline", original, "--standard", standard,
                            "--draft", made, "--truth", root / "truth.json", "--guard", root / "guard.json",
                            "--delivery-note", root / "final-delivery.md", "--out", root / "report.json"],
                           check=True, capture_output=True, text=True)
            report = json.loads((root / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["unit_metrics"]["missed_deletions"], 1)
            self.assertEqual(report["unit_metrics"]["justified_precision"],
                             {"expired": {"correct": 1, "total": 1, "rate": 1.0}})
            findings = {(v["metric"], v["unit"]) for v in report["details"]}
            self.assertIn(("missed_deletions", "docx/p/2"), findings)
            subprocess.run([sys.executable, CLI, "--baseline", original, "--standard", standard,
                            "--draft", made, "--truth", root / "truth.json",
                            "--delivery-note", root / "final-delivery.md", "--out", root / "note.json"],
                           check=True, capture_output=True, text=True)
            note_only = json.loads((root / "note.json").read_text(encoding="utf-8"))
            self.assertEqual(note_only["unit_metrics"]["missed_deletions"], 2)
            self.assertEqual(note_only["unit_metrics"]["justified_precision"], report["unit_metrics"]["justified_precision"])
            body = (root / "final-delivery.md").read_bytes()
            signed = {"delivery_note": {"sha256": sha256(body).hexdigest(), "byte_size": len(body)},
                      "manual_review": [{"loc": "docx/p/0"}]}
            (root / "summary.json").write_text(json.dumps(signed), encoding="utf-8")
            args = [sys.executable, CLI, "--baseline", original, "--standard", standard,
                    "--draft", made, "--truth", root / "truth.json", "--guard", root / "summary.json",
                    "--delivery-note", root / "final-delivery.md", "--out", root / "signed.json"]
            subprocess.run(args, check=True, capture_output=True)
            self.assertEqual(json.loads((root / "signed.json").read_bytes())["unit_metrics"], report["unit_metrics"])
            (root / "final-delivery.md").write_bytes(body.replace(b"docx/p/1", b"docx/p/6"))
            changed = subprocess.run(args, capture_output=True, text=True)
            self.assertNotEqual(changed.returncode, 0)
            self.assertIn("does not match the saved product summary", changed.stderr)

    def test_native_offsets_distinguish_repeated_periods_and_amounts(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import blocks, project, resolve_truth, score
            from r0_unit_deletions import bind_native, read_truth
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                sentence = "2024年借款为10万元，2024年存款为10万元。"
                write_doc(root / "old.docx", [sentence])
                write_doc(root / "made.docx", [sentence.replace("存款为10", "存款为12")])
                native = lambda a, b: {"paragraph": 0, "start": a, "end": b}
                rows = [{"id": id_, "kind": kind, "expect": action, "old_locator": native(start, start + width)}
                        for id_, kind, action, start, width in (
                            ("period-one", "period_expr", "update", sentence.index("2024年"), 5),
                            ("period-two", "period_expr", "retain", sentence.rindex("2024年"), 5),
                            ("first", "narrative_number", "update", sentence.index("10"), 2),
                            ("last", "narrative_number", "retain", sentence.rindex("10"), 2),
                            ("last-again", "narrative_number", "retain", sentence.rindex("10"), 2))]
                (root / "changes.json").write_text(json.dumps(rows), encoding="utf-8")
                locations = {}
                old = blocks(root / "old.docx", locations)
                truth = bind_native(read_truth(root / "changes.json"), locations)
                labels, missing = resolve_truth(truth, project(old, old).before)
                self.assertEqual(missing, [])
                self.assertEqual(labels, {"docx/p/0#s1t1": "update", "docx/p/0#s1t2": "keep",
                                          "docx/p/0#s1n1": "update", "docx/p/0#s1n2": "keep"})
                result = score(old, old, blocks(root / "made.docx"), truth, [])
                self.assertEqual(result["unit_metrics"]["unsupported_updates"], 1)
                self.assertEqual(result["details"][0]["unit"], "docx/p/0#s1n2")
        finally:
            sys.path.remove(str(ROOT / "scripts"))

    def test_native_cell_paragraph_offsets_preserve_identical_paragraphs_and_reject_wrong_spans(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import blocks, project, resolve_truth
            from r0_unit_deletions import bind_native, read_truth
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                doc = Document()
                cell = doc.add_table(rows=1, cols=1).cell(0, 0)
                cell.text = "余额10元"
                cell.add_paragraph("余额10元")
                doc.save(root / "old.docx")
                rows = [{"id": i, "kind": "narrative_number", "expect": action,
                         "old_locator": {"paragraph": i, "start": 2, "end": 4}}
                        for i, action in enumerate(("retain", "change"))]
                rows.append({"id": "stale", "kind": "narrative_number", "expect": "retain", "original": "10",
                             "old_locator": {"paragraph": 0, "start": 22, "end": 24}})
                (root / "changes.json").write_text(json.dumps(rows), encoding="utf-8")
                locations = {}
                old = blocks(root / "old.docx", locations)
                truth = bind_native(read_truth(root / "changes.json"), locations)
                labels, missing = resolve_truth(truth, project(old, old).before)
                self.assertEqual(labels, {"docx/t/0/0/0#n1": "keep", "docx/t/0/0/0#n2": "update"})
                self.assertEqual(missing, ["stale"])
        finally:
            sys.path.remove(str(ROOT / "scripts"))

    def test_native_header_annotation_cannot_claim_a_matching_body_coordinate(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import resolve_truth
            from r0_unit_deletions import bind_native
            annotated = [{"id": "header", "action": "keep", "loc": "", "original": "2023年", "standard": None,
                          "native": {"part": "word/header1.xml", "paragraph": 0, "start": 0, "end": 5}}]
            labels, misses = resolve_truth(bind_native(annotated, {}), {"docx/p/0#s1t1": "2023年"})
            self.assertEqual((labels, misses), ({}, ["header"]))
        finally:
            sys.path.remove(str(ROOT / "scripts"))

    def test_native_cell_can_bind_normalized_numeric_truth(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import blocks, score
            from r0_unit_deletions import bind_native, read_truth
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                write_doc(root / "old.docx", ["项目"], [["类别", "余额"], ["存款", "1,000.00"]])
                write_doc(root / "made.docx", ["项目"], [["类别", "余额"], ["存款", "—"]])
                row = {"id": "cell-1", "kind": "table_cell", "expect": "retain",
                       "old_locator": {"part": "word/document.xml", "table": 0, "row": 1, "cell": 1},
                       "detail": {"old": {"value": "1000"}}}
                (root / "changes.jsonl").write_text(json.dumps(row), encoding="utf-8")
                locations = {}
                old = blocks(root / "old.docx", locations)
                results = score(old, old, blocks(root / "made.docx"),
                                bind_native(read_truth(root / "changes.jsonl"), locations), [])
                self.assertEqual(results["unresolved_truth_ids"], [])
                self.assertEqual(results["unit_metrics"]["unsupported_deletions"], 1)
        finally:
            sys.path.remove(str(ROOT / "scripts"))

    def test_native_table_row_deletion_annotation(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import blocks, score
            from r0_unit_deletions import bind_native, read_truth
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                write_doc(root / "old.docx", ["项目"], [["类别", "余额"], ["担保", "12"]])
                write_doc(root / "gold.docx", ["项目"], [["类别", "余额"]])
                row = {"id": "row-1", "kind": "table_row", "dimension": "table", "expect": "delete",
                       "old_locator": {"part": "word/document.xml", "table": 0, "row": 1, "cell": 0},
                       "detail": {"old": {"label": "担保"}}}
                (root / "changes.jsonl").write_text(json.dumps(row), encoding="utf-8")
                locations = {}
                old = blocks(root / "old.docx", locations)
                result = score(old, blocks(root / "gold.docx"), old,
                               bind_native(read_truth(root / "changes.jsonl"), locations), [])
            self.assertEqual(result["unresolved_truth_ids"], [])
            self.assertEqual(result["unit_metrics"]["missed_deletions"], 1)
            self.assertEqual(result["details"][0]["unit"], "docx/t/1/r1")
        finally:
            sys.path.remove(str(ROOT / "scripts"))

    def test_removed_historical_audit_qualification_is_an_independent_unit(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import score
            old = "截至2025年6月末（未经审计），发行人总资产为200亿元。"
            made = "截至2025年9月末，发行人总资产为210亿元。"
            doc = lambda text: [{"kind": "p", "loc": "docx/p/0", "text": text}]
            result = score(doc(old), doc(old), doc(made), [], [])
            self.assertIn(("outside_truth_deletions", "docx/p/0#s1a1"),
                          {(x["metric"], x["unit"]) for x in result["details"]})
        finally:
            sys.path.remove(str(ROOT / "scripts"))
    def test_partial_text_truth_and_mixed_number_change_at_one_location(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from eval_direct import score
            from r0_unit_deletions import read_truth
            old = "截至2025年6月末，货币资金为20亿元，其中受限资金为3亿元。担保余额为12亿元。"
            new = "截至2025年9月末，货币资金为25亿元。担保余额为12亿元。"
            doc = lambda s: [{"kind": "p", "loc": "docx/p/0", "text": s}]
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "truth.json"
                path.write_text(json.dumps({"positions": [
                    {"original": "其中受限资金为3亿元", "expect": "keep"},
                    {"loc": "docx/p/0#s1n1", "expect": "keep"}]}), encoding="utf-8")
                report = score(doc(old), doc(old), doc(new), read_truth(path), [])
            self.assertEqual(report["unresolved_truth_ids"], [])
            self.assertEqual(report["unit_metrics"]["unsupported_deletions"], 1)
            self.assertEqual(report["unit_metrics"]["unsupported_updates"], 1)
        finally:
            sys.path.remove(str(ROOT / "scripts"))

    def test_three_manuscripts_truth_aliases_review_and_five_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = ["保留开头。发行人授信额度为43亿元。", "截至2025年6月末，抵押资产为20亿元。",
                      "原诉讼事项已经结案。", "这笔质押已经解除。", "保留提示。融资租赁已经到期。",
                      "保留说明。旧借款合同已解除。", "发行人资本公积。未标注的仲裁待审。",
                      "保留说明。原项目已经处置。"]
            original, standard, made = [root / name for name in ("base.docx", "standard.docx", "clean.docx")]
            write_doc(original, source)
            expected = source.copy()
            expected[2:4] = ["", ""]
            expected[4] = "保留提示。"
            write_doc(standard, expected)
            actual = source.copy()
            actual[0] = "保留开头。"
            actual[1] = "截至2025年9月末，抵押资产为20亿元。"
            actual[4], actual[5], actual[6], actual[7] = "保留提示。", "保留说明。", "发行人资本公积。", "保留说明。"
            write_doc(made, actual)
            rows = [
                {"坐标": "docx/p/0#s2", "期望": "保留"},
                {"原文": source[1], "标准稿": source[1]},
                {"loc": "docx/p/2", "action": "delete"},
                {"location": "docx/p/3", "action": "删除"},
                {"原文": "融资租赁已经到期。", "类别": "应删除"},
                {"loc": "docx/p/5#s2", "期望": "更新"},
                {"loc": "docx/p/7#s2", "原文": "原项目已经处置。", "标准稿": "原项目已经处置。", "期望": "更新"},
            ]
            (root / "truth.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
            reviews = [{"unit_id": "docx/p/3", "group": "restored", "basis": None},
                       {"unit_id": "docx/p/4#s2", "group": "verified", "basis": "expired"},
                       {"unit_id": "docx/p/5#s2", "group": "verified", "basis": "period_window"},
                       {"unit_id": "docx/p/7#s2", "group": "rewrite", "basis": "rewrite"}]
            (root / "guard.json").write_text(json.dumps({"unit_deletion_review": reviews}))
            (root / "item-scores.jsonl").write_text("\n".join(
                json.dumps({"id": str(i), "run_id": "run-1", "outcome": "correct" if i < 800 else "missed"})
                for i in range(810)))
            subprocess.run([sys.executable, CLI, "--baseline", original, "--standard", standard,
                            "--draft", made, "--truth", root / "truth.jsonl", "--guard", root / "guard.json",
                            "--item-scores", root / "item-scores.jsonl", "--run-id", "run-1",
                            "--out", root / "report.json"], check=True, capture_output=True, text=True)
            report = json.loads((root / "report.json").read_text(encoding="utf-8"))
            self.assertEqual((report["item_accuracy"]["correct"], report["item_accuracy"]["total"]), (800, 810))
            metrics = report["unit_metrics"]
            self.assertEqual(metrics["unsupported_deletions"], 1)
            self.assertEqual(metrics["unsupported_updates"], 1)
            self.assertEqual(metrics["missed_deletions"], 1)
            self.assertEqual(metrics["outside_truth_deletions"], 1)
            self.assertEqual(metrics["justified_precision"], {
                "expired": {"correct": 1, "total": 1, "rate": 1.0},
                "period_window": {"correct": 0, "total": 1, "rate": 0.0}})
            findings = {(v["metric"], v["unit"]) for v in report["details"]}
            self.assertIn(("unsupported_deletions", "docx/p/0#s2"), findings)
            self.assertIn(("outside_truth_deletions", "docx/p/6#s2"), findings)
            self.assertTrue(all(len(item["original"]) <= 80 for item in report["details"]))

    def test_cell_amount_and_unlabelled_coordinate_keep(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = [["项目", "金额"], ["应收账款", "123.00"], ["应付账款", "12.00"]]
            for name in ("base", "standard"):
                write_doc(root / (name + ".docx"), ["余额明细"], rows)
            write_doc(root / "made.docx", ["新增引言", "余额明细"], [*rows[:1], ["应收账款", "125.00"], rows[2]])
            with (root / "truth.csv").open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=["位置", "标准稿"])
                writer.writeheader()
                writer.writerow({"位置": "docx/t/1/1/1", "标准稿": "123.00"})
            subprocess.run([sys.executable, CLI, "--baseline", root / "base.docx", "--standard", root / "standard.docx",
                            "--draft", root / "made.docx", "--truth", root / "truth.csv",
                            "--out", root / "result.json"], check=True, capture_output=True, text=True)
            metrics = json.loads((root / "result.json").read_text(encoding="utf-8"))["unit_metrics"]
            self.assertEqual((metrics["unsupported_deletions"], metrics["unsupported_updates"]), (0, 1))
            raw = {"id": "frozen-cell", "kind": "table_cell", "expect": "retain", "dimension": "number",
                   "old_locator": {"part": "word/document.xml", "table": 0, "row": 1, "cell": 1},
                   "detail": {"old": {"value": "123.00"}}}
            (root / "changes.jsonl").write_text(json.dumps(raw), encoding="utf-8")
            subprocess.run([sys.executable, CLI, "--baseline", root / "base.docx", "--standard", root / "standard.docx",
                            "--draft", root / "made.docx", "--truth", root / "changes.jsonl",
                            "--out", root / "native.json"], check=True, capture_output=True, text=True)
            report = json.loads((root / "native.json").read_text(encoding="utf-8"))
            self.assertEqual(report["unresolved_truth_ids"], [])
            self.assertEqual(report["unit_metrics"]["unsupported_updates"], 1)
