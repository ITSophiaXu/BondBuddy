"""Synthetic, source-owned expectations for issue #1964; no customer data."""
import json
from itertools import permutations
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring import direct_batch
from bondbuddy_file_authoring.word_patch import q, xml, serialized
from bondbuddy_file_authoring.check import stories

ISSUER = "合成结构验证有限公司"
CURRENT = "2026-06-30"


def document(rows):
    doc = Document()
    doc.add_paragraph(ISSUER)
    doc.add_paragraph("第五节 财务信息")
    doc.add_paragraph("合并资产负债表 单位：元")
    t = doc.add_table(rows=len(rows), cols=len(rows[0]))
    for row, values in zip(t.rows, rows):
        for cell, value in zip(row.cells, values):
            cell.text = value
    return doc


def layout(doc):
    return next(b for b in f.layout_document(doc._element.body) if b["kind"] == "t")


def records(doc):
    return f.fields(layout(doc), default_scope="consolidated", default_unit="元", source=True)


def grouped_rows(groups=2, gap=False, note=False, order=None):
    specs = [(["资产", "2026年6月末", "2025年末"], ["货币资金", "1100.00", "900.00"]),
             (["负债和所有者权益", "2026年6月末", "2025年末"], ["短期借款", "400.00", "300.00"]),
             (["项目", "2026年6月末", "2025年末"], ["未分配利润", "700.00", "600.00"])]
    rows = [[], []]
    for n, index in enumerate(order or range(groups)):
        header, row = specs[index]
        if n and gap:
            rows[0].append(""); rows[1].append("")
        if note:
            header = [header[0], "附注", *header[1:]]
            row = [row[0], "五、1", *row[1:]]
        rows[0].extend(header); rows[1].extend(row)
    return rows


class FinancialColumnGroupTests(unittest.TestCase):
    def test_two_groups_bind_right_values_to_right_account(self):
        fs = records(document(grouped_rows()))
        got = {(x["account"], x["period"]): x["value"] for x in fs}
        self.assertEqual(len(fs), 4)
        self.assertEqual(got, {("货币资金", CURRENT): "1100.00", ("货币资金", "2025-12-31"): "900.00",
                               ("短期借款", CURRENT): "400.00", ("短期借款", "2025-12-31"): "300.00"})

    def test_three_groups_spacers_notes_and_permutations(self):
        for gap in [False, True]:
            for note in [False, True]:
                for order in permutations(range(3)):
                    with self.subTest(gap=gap, note=note, order=order):
                        fs = records(document(grouped_rows(3, gap, note, order)))
                        actual = {x["account"]: x["value"] for x in fs if x["period"] == CURRENT}
                        self.assertEqual(actual, {"货币资金": "1100.00", "短期借款": "400.00", "未分配利润": "700.00"})
                        self.assertEqual(len(fs), 6)

    def test_multirow_merged_headers_preserve_coordinates(self):
        doc = document([["项目", "金额", "", "科目", "金额", ""],
                        ["", "2026年6月末", "2025年末", "", "2026年6月末", "2025年末"],
                        ["货币资金", "1100", "900", "短期借款", "400", "300"]])
        t = doc.tables[0]
        t.cell(0, 0).merge(t.cell(1, 0)); t.cell(0, 3).merge(t.cell(1, 3))
        t.cell(0, 1).merge(t.cell(0, 2)); t.cell(0, 4).merge(t.cell(0, 5))
        fs = records(doc)
        right = next(x for x in fs if x["account"] == "短期借款" and x["period"] == CURRENT)
        self.assertEqual((right["row"], right["cell"], right["col"]), (2, 4, 4))
        self.assertEqual(right["value"], "400")
        self.assertEqual(right["label_cell"], 3)

    def test_merged_label_width_is_not_a_fixed_column_number(self):
        doc = document([["资产项目", "", "2026年6月末", "2025年末", "负债项目", "", "2026年6月末", "2025年末"],
                        ["货币资金", "", "1100", "900", "短期借款", "", "400", "300"]])
        for ri in range(2):
            doc.tables[0].cell(ri, 0).merge(doc.tables[0].cell(ri, 1))
            doc.tables[0].cell(ri, 4).merge(doc.tables[0].cell(ri, 5))
        fs = records(doc)
        right = next(x for x in fs if x["account"] == "短期借款" and x["period"] == CURRENT)
        self.assertEqual((right["cell"], right["col"], right["value"]), (4, 6, "400"))

    def test_blank_left_and_vertical_right_labels_are_independent(self):
        doc = document([["资产", "2026年6月末", "2025年末", "负债和所有者权益", "2026年6月末", "2025年末"],
                        ["货币资金", "1100", "900", "短期借款", "400", "300"],
                        ["", "", "", "负债合计", "400", "300"],
                        ["", "", "", "所有者权益合计", "1100", "900"]])
        fs = records(doc)
        self.assertEqual({x["account"] for x in fs}, {"货币资金", "短期借款", "负债合计", "所有者权益合计"})
        self.assertEqual(len(fs), 8)

    def test_true_conflict_is_retained_and_not_chosen(self):
        doc = document(grouped_rows())
        # Add a second explicit main statement containing an actual inconsistent cash value.
        doc.add_paragraph("合并资产负债表 单位：元")
        t = doc.add_table(rows=2, cols=2)
        for row, vs in zip(t.rows, [["项目", "2026年6月末"], ["货币资金", "1200"]]):
            for c, v in zip(row.cells, vs): c.text = v
        facts, _ = f.source_facts([{"file": "source.docx", "financial": True, "blocks": f.layout_document(doc._element.body)}], {"target": {"issuer_name": ISSUER}})
        self.assertIsNone(f.unique_fact(facts, ("consolidated", CURRENT, "货币资金")))
        loan = f.unique_fact(facts, ("consolidated", CURRENT, "短期借款"))
        self.assertIsNotNone(loan)
        self.assertEqual(loan["value"], "400.00")

    def test_source_inventory_and_repair_use_actual_right_coordinates(self):
        old = document([["项目", "2026年6月末"], ["资产总计", "1500.00"], ["货币资金", "1.00"],
                        ["短期借款", "2.00"], ["负债合计", "3.00"], ["所有者权益合计", "4.00"]])
        source = document([["资产", "2026年6月末", "负债和所有者权益", "2026年6月末"],
                           ["货币资金", "1100.00", "短期借款", "400.00"],
                           ["资产总计", "1500.00", "负债合计", "400.00"],
                           ["", "", "所有者权益合计", "1100.00"]])
        data = {"baseline_path": "old.docx", "target": {"issuer_name": ISSUER, "details": {"target_reporting_periods": [{"end": CURRENT}]}},
                "source_reporting_periods": [{"end": CURRENT}]}
        plan = f.build_plan(data, [{"file": "old.docx", "financial": False, "blocks": f.layout_document(old._element.body)},
                                    {"file": "source.docx", "financial": True, "blocks": f.layout_document(source._element.body)}])
        positions = [x for x in plan["positions"] if x["kind"] == "cell"]
        self.assertEqual({x["account"]: x["expected"] for x in positions},
                         {"资产总计": "1500.00", "货币资金": "1100.00", "短期借款": "400.00", "负债合计": "400.00", "所有者权益合计": "1100.00"})
        base = {"word/document.xml": serialized(old._element)}
        report = f.repair_document(old._element, plan, "synthetic-1964")
        self.assertEqual((report["wrong"], report["missing"], report["unresolved"]), (0, 0, 0))
        self.assertEqual(report["total"], len(plan["positions"]))
        self.assertEqual(stories({"word/document.xml": serialized(old._element)}, False, "synthetic-1964"), stories(base, True))

    def test_ambiguous_second_label_is_not_assigned_to_first(self):
        doc = document([["项目", "2026年6月末", "未知栏目", "2026年6月末"],
                        ["货币资金", "1100", "短期借款", "400"], ["资产总计", "1500", "负债合计", "400"]])
        table = layout(doc)
        fs = f.fields(table, default_scope="consolidated", default_unit="元", source=True)
        self.assertFalse(any(x["account"] == "货币资金" and x["value"] == "400" for x in fs))
        self.assertTrue(table.get("_unresolved_label_groups"))

    def test_zero_blank_dash_and_unit_scaling(self):
        rows = [["项目", "2026年6月末", "科目", "2026年6月末"],
                ["货币资金", "0.00", "短期借款", "—"], ["资产总计", "10.00", "负债合计", ""]]
        fs = f.fields(layout(document(rows)), default_scope="consolidated", default_unit="万元", source=True)
        got = {x["account"]: x["value"] for x in fs}
        self.assertEqual(got, {"货币资金": "0.00", "短期借款": None, "资产总计": "100000.00", "负债合计": None})

    def test_group_scope_and_unit_headers_are_independent(self):
        doc = document([["合并项目（单位：万元）", "2026年6月末", "母公司项目（单位：元）", "2026年6月末"],
                        ["货币资金", "11", "货币资金", "400"]])
        got = {(x["scope"], x["unit"]): x["value"] for x in records(doc)}
        self.assertEqual(got, {("consolidated", "万元"): "110000", ("parent", "元"): "400"})

    def test_excel_real_reader_accepts_asset_headers_and_keeps_locations(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp); wb = Workbook(); sh = wb.active; sh.title = "合并资产负债表"
            sh.append([ISSUER]); sh.append(["单位：元"])
            for row in grouped_rows(): sh.append(row)
            wb.save(root / "source.xlsx")
            (root / "input.json").write_text(json.dumps({"materials": [{"path": "source.xlsx", "role": "audit"}]}), "utf-8")
            layouts = [r["financial_layout"] for r in direct_batch._records(root) if "financial_layout" in r]
            self.assertEqual(len(layouts), 1)
            facts, _ = f.source_facts(layouts, {"target": {"issuer_name": ISSUER}, "materials": [{"path": "source.xlsx", "sha256": "a" * 64}]})
            value = f.unique_fact(facts, ("consolidated", CURRENT, "短期借款"))
            self.assertIsNotNone(value)
            self.assertEqual(value["value"], "400.00")
            self.assertTrue(value["location"].endswith("/E4"))
            self.assertTrue(value["label_location"].endswith("/D4"))
            self.assertEqual(value["source_sha256"], "a" * 64)

    def test_vertical_label_merge_uses_restart_as_evidence(self):
        doc = document([["项目", "2026年6月末", "项目", "2026年6月末"],
                        ["货币资金", "1100", "短期借款", "400"], ["", "1100", "负债合计", "400"]])
        doc.tables[0].cell(1, 0).merge(doc.tables[0].cell(2, 0))
        fs = records(doc)
        cash = [x for x in fs if x["account"] == "货币资金"]
        self.assertEqual(len(cash), 2)
        self.assertTrue(all(x["label_row"] == 1 for x in cash))
        self.assertEqual({x["row"] for x in cash}, {1, 2})

    def test_unparsed_group_stays_in_coverage_and_source_diagnostics(self):
        doc = document([["项目", "2026年6月末", "未知栏目", "2026年6月末"],
                        ["资产总计", "1500", "自定义负债项目", "400"]])
        table = layout(doc); fs = f.fields(table, default_scope="consolidated", default_unit="元", source=True)
        unknown = list(f.unlocated_financial_cells(table, fs, "元"))
        self.assertEqual(len(unknown), 1)
        self.assertEqual(unknown[0]["action"], "uncovered")
        _, gaps = f.source_facts([{"file": "source", "financial": True, "blocks": f.layout_document(doc._element.body)}], {"target": {"issuer_name": ISSUER}})
        self.assertTrue(any("financial_label_group_unresolved" in x for x in gaps))

    def test_entity_prefix_is_not_silently_discarded(self):
        doc = document([["公司名称", "项目", "2026年6月末"], ["其他主体", "资产总计", "1100"]])
        table = layout(doc)
        self.assertEqual(f.fields(table, default_scope="consolidated", default_unit="元", source=True), [])
        self.assertTrue(table.get("_unresolved_label_groups"))

    def test_numeric_note_below_merged_date_is_not_a_fact(self):
        doc = document([["项目", "2026年6月末", "", "项目", "2026年6月末", ""],
                        ["", "附注", "金额", "", "行次", "金额"],
                        ["货币资金", "7", "1100", "短期借款", "8", "400"]])
        for col in [1, 4]: doc.tables[0].cell(0, col).merge(doc.tables[0].cell(0, col + 1))
        fs = records(doc)
        self.assertEqual([(x["account"], x["value"]) for x in fs], [("货币资金", "1100"), ("短期借款", "400")])

    def test_parallel_target_repairs_without_moving_right_values(self):
        source = document([["资产", "2026年6月末", "负债和所有者权益", "2026年6月末"],
                           ["货币资金", "1100.00", "短期借款", "400.00"],
                           ["资产总计", "1500.00", "负债合计", "400.00"],
                           ["", "", "所有者权益合计", "1100.00"]])
        target = document([["资产", "2026年6月末", "负债和所有者权益", "2026年6月末"],
                           ["货币资金", "1.00", "短期借款", "2.00"],
                           ["资产总计", "1500.00", "负债合计", "3.00"],
                           ["", "", "所有者权益合计", "4.00"]])
        data = {"baseline_path": "old", "target": {"issuer_name": ISSUER, "details": {"target_reporting_periods": [{"end": CURRENT}]}}, "source_reporting_periods": [{"end": CURRENT}]}
        plan = f.build_plan(data, [{"file": "old", "financial": False, "blocks": f.layout_document(target._element.body)},
                                    {"file": "new", "financial": True, "blocks": f.layout_document(source._element.body)}])
        first = f.repair_document(target._element, plan, "synthetic-1964")
        self.assertEqual((first["wrong"], first["missing"], first["unresolved"]), (0, 0, 0))
        self.assertEqual([x["value"] for x in records(target) if x["account"] == "短期借款"], ["400.00"])
        before = serialized(target._element)
        f.repair_document(target._element, plan, "synthetic-1964")
        self.assertEqual(serialized(target._element), before)

    def test_custom_labels_dates_and_units_do_not_require_catalog_entries(self):
        doc = document([["资产科目", "2027年3月末", "负债名称", "2027年3月末"],
                        ["自定义资产类别", "37.21", "地方专项借款", "12.34"]])
        fs = f.fields(layout(doc), default_scope="consolidated", default_unit="亿元", source=True)
        self.assertEqual([(x["label"], x["period"], x["value"]) for x in fs],
                         [("自定义资产类别", "2027-03-31", "3721000000.00"), ("地方专项借款", "2027-03-31", "1234000000.00")])

    def test_unparsed_source_cannot_pass_even_when_observed_values_are_retained(self):
        doc = document([["项目", "2026年6月末", "未知栏目", "2026年6月末"],
                        ["资产总计", "1500.00", "短期借款", "400.00"]])
        data = {"baseline_path": "old", "target": {"issuer_name": ISSUER, "details": {"target_reporting_periods": [{"end": CURRENT}]}}}
        plan = f.build_plan(data, [{"file": "old", "financial": False, "blocks": f.layout_document(doc._element.body)},
                                    {"file": "source", "financial": True, "blocks": f.layout_document(doc._element.body)}])
        report = f.audit(plan, f.layout_document(doc._element.body))
        self.assertEqual(report["total"], len(plan["positions"]))
        self.assertEqual(f.summary(report)["status"], "not_checked")
        self.assertIn("financial_occurrences_uncovered", f.summary(report)["unchecked"])

    def test_merged_group_with_unbound_member_column_cannot_use_account_total(self):
        doc = document([["项目名称", "关联方", "2026年6月末", "2025年末"],
                        ["应收账款", "合成甲公司", "11", "8"],
                        ["", "合成乙公司", "22", "17"]])
        doc.tables[0].cell(1, 0).merge(doc.tables[0].cell(2, 0))
        table = layout(doc)
        fs = f.fields(table, default_scope="consolidated", default_unit="元", source=True)
        self.assertEqual(fs, [])
        self.assertTrue(table.get("_unresolved_label_groups"))
        # Every amount remains in coverage; none becomes the issuer's total.
        gaps = list(f.unlocated_financial_cells(table, fs, "元"))
        self.assertEqual(len(gaps), 4)
        self.assertTrue(all(x["reason"] == "financial_label_group_unresolved" for x in gaps))

    def test_unbound_group_keeps_zero_dash_and_blank_in_coverage(self):
        doc = document([["项目", "2026年6月末", "未知栏目", "2026年6月末"],
                        ["自定义资产", "11", "自定义负债甲", "0"],
                        ["自定义资产", "12", "自定义负债乙", "—"],
                        ["自定义资产", "13", "自定义负债丙", ""],
                        ["自定义资产", "14", "自定义负债丁", "1.68-"]])
        table = layout(doc)
        fs = f.fields(table, default_scope="consolidated", default_unit="元", source=True)
        gaps = list(f.unlocated_financial_cells(table, fs, "元"))
        self.assertEqual(len(gaps), 4)
        self.assertTrue(all(x["reason"] == "financial_label_group_unresolved" for x in gaps))
        self.assertTrue(all(x["expected"] is None for x in gaps))

    def test_explicit_region_scope_overrides_shared_statement_banner(self):
        doc = document([["合并资产负债表", "", "", ""],
                        ["合并项目", "2026年6月末", "母公司项目", "2026年6月末"],
                        ["货币资金", "1100", "货币资金", "400"]])
        doc.tables[0].cell(0, 0).merge(doc.tables[0].cell(0, 3))
        fs = records(doc)
        self.assertEqual({x["scope"]: x["value"] for x in fs}, {"consolidated": "1100", "parent": "400"})


if __name__ == "__main__":
    unittest.main()
