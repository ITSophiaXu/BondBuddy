import tempfile
import unittest
from pathlib import Path

from docx import Document

from bondbuddy_file_authoring import chapters as ch
from bondbuddy_file_authoring import financial_occurrences as finance
from bondbuddy_file_authoring.check import package, parse_xml, resolve_revisions, stories
from bondbuddy_file_authoring.word_patch import paragraph_text, q


def result(card, *edits):
    return {"version": ch.VERSION, "id": card["id"], "card_sha256": ch.digest(ch.encode(card)),
            "edits": [{"id": p["id"], "before": p["text"], "after": text} for p, text in edits]}


class Chapters(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.shared = self.root / "shared"
        self.host = self.root / "host"
        self.area = self.root / "work"
        (self.shared / "materials").mkdir(parents=True)
        self.host.mkdir()
        self.area.mkdir()
        self.source = self.shared / "materials/m0.docx"
        doc = Document()
        doc.add_paragraph("合成公司")
        doc.add_paragraph("第一节 风险提示\t12")
        doc.add_paragraph("第一节 风险提示")
        p = doc.add_paragraph("截至2024年末，发行人合并资产总计为")
        p.add_run("50.00").bold = True
        p.add_run("万元。")
        doc.add_heading("财务信息", level=1)
        doc.add_heading("报表", level=2)
        doc.add_paragraph("发行人合并资产负债表 单位：万元")
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "项目"
        table.cell(0, 1).text = "2024年末"
        table.cell(1, 0).text = "资产总计"
        table.cell(1, 1).text = "50.00"
        doc.add_paragraph("补充说明")
        doc.save(self.source)
        new = Document()
        new.add_paragraph("合成公司")
        new.add_paragraph("合并资产负债表 单位：元")
        table = new.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "项目"
        table.cell(0, 1).text = "2025年末"
        table.cell(1, 0).text = "资产总计"
        table.cell(1, 1).text = "1000000.00"
        self.data = {"baseline_path": "materials/m0.docx", "input_hash": "a" * 64,
                     "revision_author": "BondBuddy-test", "baseline_sha256": ch.digest(self.source.read_bytes()),
                     "target": {"issuer_name": "合成公司", "details": {"target_reporting_periods": [{"end": "2025-12-31"}]}},
                     "source_reporting_periods": [{"end": "2024-12-31"}]}
        (self.host / "input.json").write_bytes(ch.encode(self.data))
        self.plan = finance.build_plan(self.data, [
            {"file": "materials/m0.docx", "financial": False, "blocks": finance.layout_document(doc._element.body)},
            {"file": "materials/m1.docx", "financial": True, "headers": "", "blocks": finance.layout_document(new._element.body)}])
        self.prepare()

    def prepare(self):
        (self.host / "financial-plan.json").write_bytes(ch.encode(self.plan))
        self.manifest = ch.prepare(self.shared, self.host, self.area)
        self.cards = [ch.load(self.area / (item["id"] + ".json")) for item in self.manifest]
        self.front, self.risk, self.financial = self.cards
        self.prose = self.risk["blocks"][1]["paragraphs"][0]
        self.cells = self.financial["blocks"][3]["paragraphs"]
        self.results = [result(self.front), result(self.risk, (self.prose, "截至2025年末，发行人合并资产总计为100.00万元。")),
                        result(self.financial, (self.cells[3], "100.00"), (self.cells[1], "2025年末"))]

    def test_stable_physical_order_and_frozen_periods(self):
        self.assertEqual(ch.prepare(self.shared, self.host, self.area), self.manifest)
        self.assertEqual([c["title"] for c in self.cards], ["前置内容", "第一节 风险提示", "财务信息"])
        self.assertEqual([b["index"] for c in self.cards for b in c["blocks"]], list(range(10)))
        self.assertEqual(self.financial["target_periods"], [{"end": "2025-12-31"}])
        self.assertEqual(self.financial["source_periods"], [{"end": "2024-12-31"}])
        for card in [self.risk, self.financial]:
            self.assertEqual(len(card["positions"]), 1)
            self.assertEqual(card["positions"][0]["source"]["source"], "materials/m1.docx")
        self.assertEqual(list(ch.merge(self.cards, reversed(self.results))),
                         ["p00004", "t00008/r0/c1/p0", "t00008/r1/c1/p0"])

    def test_missing_duplicate_foreign_stale_or_locked_results(self):
        for invalid, reason in [(self.results[1:], "COVERAGE"), (self.results * 2, "DUPLICATE"),
                                ([*self.results, {"id": "unknown"}], "COVERAGE")]:
            with self.assertRaisesRegex(ValueError, reason):
                ch.merge(self.cards, invalid)
        for edit, reason in [
            (result(self.risk, (self.cells[3], "123")), "OUT_OF_SCOPE"),
            (result(self.risk, (self.risk["blocks"][0]["paragraphs"][0], "改章名")), "OUT_OF_SCOPE"),
            (result(self.risk, (self.prose, "甲"), (self.prose, "乙")), "DUPLICATE_EDIT"),
            (result(self.risk, ({**self.prose, "text": "旧稿"}, "更新")), "SOURCE_MISMATCH"),
            ({**self.results[1], "card_sha256": self.manifest[0]["sha256"]}, "RESULT_INVALID"),
        ]:
            with self.assertRaisesRegex(ValueError, reason):
                ch.validate(self.risk, edit)
        with self.assertRaisesRegex(ValueError, "NO_REVISIONS"):
            ch.merge(self.cards, [result(c) for c in self.cards])

    def export(self):
        for item in self.results:
            (self.area / (item["id"] + ".result.json")).write_bytes(ch.encode(item))
        return ch.export(self.shared, self.host, self.area)

    def test_tracked_output_rejects_to_source_accepts_exact_text_and_cell(self):
        report = self.export()
        self.assertEqual(report["financial"]["coverage"]["correct"], 2)
        source, tracked = package(self.source), package(self.area / "tracked.docx")
        self.assertEqual(stories(tracked, False, self.data["revision_author"]), stories(source, True))
        self.assertEqual({k: v for k, v in source.items() if k != ch.DOCUMENT},
                         {k: v for k, v in tracked.items() if k != ch.DOCUMENT})
        root = parse_xml(tracked[ch.DOCUMENT])
        self.assertTrue(list(root.iter(q("ins"))))
        self.assertTrue(list(root.iter(q("del"))))
        body = resolve_revisions(root, True).find(q("body"))
        self.assertEqual(paragraph_text(body[3]), self.results[1]["edits"][0]["after"])
        self.assertEqual([paragraph_text(p) for p in body[7].iter(q("p"))],
                         ["项目", "2025年末", "资产总计", "100.00"])

    def test_conflicting_known_or_new_references_never_export(self):
        valid = self.results[1]
        for text in ("截至2025年末，发行人合并资产总计为88.00万元。", "数字已移除。"):
            self.results[1] = result(self.risk, (self.prose, text))
            self.assertEqual([x["anchor"] for x in finance.chapter_prose_issues(self.risk,self.results[1])], ["p00004"])
            with self.assertRaisesRegex(ValueError, "FINANCIAL_MISMATCH"):
                self.export()
        self.results[1] = valid
        self.results[0] = result(self.front, (self.front["blocks"][0]["paragraphs"][0],
                                             "截至2025年末，发行人合并资产总计为99.00万元。"))
        with self.assertRaisesRegex(ValueError, "FINANCIAL_CONFLICT"):
            self.export()
        self.assertFalse((self.area / "tracked.docx").exists())

    def test_anchored_rewrite_checks_period_scope_and_new_claims(self):
        self.plan.update(anchored=True, reporting_periods=["2025-12-31"])
        self.prepare()
        self.assertFalse(self.cells[2]["editable"])
        self.results = [result(self.front), result(self.risk), result(self.financial, (self.cells[1], "2025年末"))]
        for text in ("2025年末，母公司资产总计100.00万元。", "2024年末，合并资产总计100.00万元。",
                     "2025年末，发行人合并资产总计99.00万元。", "发行人未披露该数据。"):
            self.results[1] = result(self.risk, (self.prose, text))
            with self.assertRaisesRegex(ValueError, "FINANCIAL_MISMATCH"):
                self.export()
        self.results[1] = result(self.risk, (self.prose, "2025年末，发行人合并资产总额达到100.00万元。"))
        self.assertFalse(list(finance.chapter_prose_issues(self.risk,self.results[1])))
        self.results[0] = result(self.front, (self.front["blocks"][0]["paragraphs"][0],
                                             "2025年末，发行人合并资产总额为300.00万元。"))
        with self.assertRaisesRegex(ValueError, "FINANCIAL_CONFLICT"):
            self.export()
        self.results[0] = result(self.front)
        report = self.export()
        self.assertEqual(report["financial"]["coverage"]["correct"], 2)
        self.assertEqual(len(report["corrected"]), 1)
        tracked = package(self.area / "tracked.docx")
        self.assertEqual(stories(tracked, False, self.data["revision_author"]), stories(package(self.source), True))
        xml = parse_xml(tracked[ch.DOCUMENT])
        self.assertFalse(finance.repair_document(xml, self.plan, self.data["revision_author"])["corrected"])
        self.assertEqual(ch.serialized(xml), tracked[ch.DOCUMENT])

    def test_new_references_distinguish_series_deltas_and_subsets(self):
        text = ("2024年末、2025年末，发行人应收账款分别为10、12万元。"
                "2025年末应收账款较上年增加2万元。2025年末前五名客户应收账款为8万元。")
        refs = list(ch.direct_references(text, {"应收账款"}, []))
        self.assertEqual([(r["period"], r["value"]) for r in refs], [("2024-12-31", 10), ("2025-12-31", 12)])

    def test_anchored_table_preserves_two_old_periods_when_adding_two_partial_periods(self):
        doc = Document()
        doc.add_paragraph("第五节 财务信息")
        doc.add_paragraph("发行人合并资产负债表 单位：万元")
        table = doc.add_table(rows=3, cols=3)
        for row, values in zip(table.rows, [["项目","2023年末","2022年末"],["资产总计","10","9"],["专用明细","8","7"]]):
            for cell, value in zip(row.cells,values):
                cell.text = value
        original = {ch.DOCUMENT: ch.serialized(doc._element)}
        source = Document()
        source.add_paragraph("合成公司")
        source.add_paragraph("合并资产负债表 单位：万元")
        table = source.add_table(rows=2, cols=3)
        for row, values in zip(table.rows, [["项目","2025年末","2024年末"],["资产总计","13","11"]]):
            for cell, value in zip(row.cells,values):
                cell.text = value
        data = {**self.data, "prospectus_engine":"multi-chapter", "target":{"issuer_name":"合成公司",
                "details":{"target_reporting_periods":[{"end":"2024-12-31"},{"end":"2025-12-31"}]}}}
        plan = finance.build_plan(data, [{"file":self.data["baseline_path"], "blocks":finance.layout_document(doc._element.body)},
                                         {"file":"new","financial":True,"blocks":finance.layout_document(source._element.body)}])
        author = self.data["revision_author"]
        report = finance.repair_document(doc._element, plan, author)
        self.assertEqual(report["correct"], 2)
        self.assertEqual(report["unresolved"], 2)
        rows = finance.table_layout(doc._element.body.find(q("tbl")))
        self.assertEqual([c["text"] for c in rows[1]], ["资产总计","13","11","10","9"])
        self.assertEqual([c["text"] for c in rows[2]], ["专用明细","","","8","7"])
        self.assertEqual(stories({ch.DOCUMENT:ch.serialized(doc._element)},False,author), stories(original,True))

    def test_pinned_source_and_financial_plan_cannot_be_substituted(self):
        plan = self.host / "financial-plan.json"
        plan.write_bytes(ch.encode({**self.plan, "positions": []}))
        with self.assertRaisesRegex(ValueError, "INPUT_REVISION_CONFLICT"):
            self.export()
        plan.write_bytes(ch.encode(self.plan))
        self.source.write_bytes(b"different source")
        with self.assertRaisesRegex(ValueError, "INPUT_REVISION_CONFLICT"):
            self.export()

    def test_only_host_adds_a_frozen_source_row_and_rejection_removes_it(self):
        fact = {**self.plan["source_facts"][0], "account": "货币资金", "value": "50000",
                "location": "docx/t/2/2/1", "order": 2}
        self.plan["source_facts"].append(fact)
        self.plan["positions"].append({"id": "new:0:货币资金:2025-12-31", "kind": "cell", "table": 0,
                                       "account": "货币资金", "label": "货币资金", "scope": "consolidated",
                                       "period": "2025-12-31", "unit": "万元", "precision": 2,
                                       "expected": fact["value"], "action": "insert", "source": fact, "old": None})
        self.prepare()
        report = self.export()
        self.assertEqual(report["inserted"], ["new:0:货币资金:2025-12-31"])
        tracked = package(self.area / "tracked.docx")
        self.assertEqual(stories(tracked, False, self.data["revision_author"]), stories(package(self.source), True))
        accepted = resolve_revisions(parse_xml(tracked[ch.DOCUMENT]), True)
        self.assertIn("5.00", [paragraph_text(p) for p in accepted.iter(q("p"))])

    def test_no_chapter_is_not_a_successful_whole_document_fallback(self):
        doc = Document()
        doc.add_paragraph("第一节 风险因素 12")
        doc.add_paragraph("普通段落")
        with self.assertRaisesRegex(ValueError, "HEADINGS_MISSING"):
            ch.docir(doc._element, {})

    def test_different_retained_values_cannot_both_pass_the_same_fact(self):
        doc = Document(self.source)
        doc.paragraphs[3].text = "截至2024年末，发行人合并资产总计为51.00万元。"
        data = {**self.data, "target": {"issuer_name": "合成公司",
                                       "details": {"target_reporting_periods": [{"end": "2024-12-31"}]}}}
        body = doc._element.body
        plan = finance.build_plan(data, [{"file": data["baseline_path"], "financial": False,
                                         "blocks": finance.layout_document(body)}])
        self.assertEqual(finance.audit(plan, finance.layout_document(body))["correct"], 2)
        with self.assertRaisesRegex(ValueError, "CHAPTER_FINANCIAL_CONFLICT"):
            ch.check_finance(plan, body, set())
