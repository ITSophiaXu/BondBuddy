"""Synthetic regression for incomplete additive formulas and downstream shares."""
import copy
import unittest
from decimal import Decimal
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import paragraph_text, serialized, q
from bondbuddy_file_authoring.check import stories

AUTHOR = "Formula-regression"
ISSUER = "合成产业有限公司"

def table(doc, title, rows):
    doc.add_paragraph(title)
    result = doc.add_table(rows=len(rows), cols=len(rows[0]))
    for row, values in zip(result.rows, rows):
        for cell, value in zip(row.cells, values):
            cell.text = str(value)
    return result

def cell_text(doc, row):
    return f.table_layout(doc._element.body.find(q("tbl")))[row][1]["text"]

def fixture(short_bonds=None, unit="万元", order=False):
    old = Document(); old.add_paragraph(ISSUER); old.add_paragraph("第五节 财务信息")
    metrics = table(old, "发行人主要财务指标 单位：万元", [
        ["项目", "2034年末"], ["全部债务（万元）", "10.00"],
        ["债务资本比率（%）", "10.00"], ["所有者权益（万元）", "90.00"]])
    old.add_paragraph("全部债务=短期借款+长期借款+应付短期债券；债务资本比率（%）=全部债务/（全部债务+所有者权益）×100%。")
    source = Document(); source.add_paragraph(ISSUER)
    scale = Decimal(10000) if unit == "元" else Decimal(1)
    values = [["短期借款", str(12*scale)], ["长期借款", str(18*scale)],
              ["所有者权益合计", str(70*scale)], ["资产总计", str(100*scale)]]
    if short_bonds is not None:
        values.append(["应付短期债券", short_bonds if short_bonds in ("", "—", "未识别") else str(Decimal(short_bonds)*scale)])
    if order:
        values.reverse()
    table(source, "合并资产负债表 单位："+unit, [["项目", "2035年6月末"], *values])
    data = {"baseline_path": "old", "source_reporting_periods": [{"end": "2034-12-31"}],
            "target": {"issuer_name": ISSUER, "details": {"target_reporting_periods": [{"end": "2035-06-30"}]}}}
    locked = f.build_plan(data, [{"file": "old", "blocks": f.layout_document(old._element.body)},
                               {"file": "source", "financial": True, "blocks": f.layout_document(source._element.body)}])
    metrics.cell(0, 1).text = "2035年6月末"
    metrics.cell(1, 1).text = "—"; metrics.cell(2, 1).text = "—"
    return old, metrics, source, locked

class FormulaDependencyTests(unittest.TestCase):
    def test_incomplete_sum_and_capital_ratio_are_written_as_qualified_estimates(self):
        for state in [None, "", "—", "未识别"]:
            with self.subTest(state=state):
                doc, metrics, _, plan = fixture(state)
                original = copy.deepcopy(doc._element)
                selected = [p for p in plan["positions"] if p["account"] in {"全部债务", "债务资本比率"}]
                self.assertEqual(len(selected), 2)
                for position in selected:
                    self.assertIsNone(position["expected"])
                    self.assertEqual(position["partial_calculation"]["value"], "300000" if position["account"] == "全部债务" else "30.0")
                    self.assertEqual(position["partial_calculation"]["missing"], ["应付短期债券"])
                report = f.repair_document(doc._element, plan, AUTHOR)
                for row in (1, 2):
                    text = cell_text(doc, row)
                    self.assertIn("30.00", text)
                    self.assertIn("仅按已取数项目测算", text)
                    self.assertIn("待核：应付短期债券", text)
                written = [p for p in report["positions"] if p.get("partial_written")]
                self.assertEqual(len(written), 2)
                self.assertTrue(all(p["verdict"] == "unresolved" for p in written))
                self.assertTrue(all(p["id"] not in report["corrected"] for p in written))
                self.assertNotEqual(f.summary(report)["status"], "passed")
                self.assertEqual(stories({"word/document.xml": serialized(doc._element)}, False, AUTHOR),
                                 stories({"word/document.xml": serialized(original)}, True))
                first = serialized(doc._element)
                f.repair_document(doc._element, plan, AUTHOR)
                self.assertEqual(serialized(doc._element), first)

    def test_explicit_zero_and_nonzero_components_complete_the_full_formula(self):
        for value, expected_debt, expected_ratio in [("0", "30.00", "30.00"), ("5", "35.00", "33.33")]:
            doc, metrics, _, plan = fixture(value)
            report = f.repair_document(doc._element, plan, AUTHOR)
            self.assertEqual(cell_text(doc, 1), expected_debt)
            self.assertEqual(cell_text(doc, 2), expected_ratio)
            self.assertFalse(any(p.get("partial_calculation") for p in report["positions"]))

    def test_unit_and_source_row_changes_preserve_estimate(self):
        for unit in ("元", "万元"):
            for reverse in (True, False):
                doc, metrics, _, plan = fixture(unit=unit, order=reverse)
                f.repair_document(doc._element, plan, AUTHOR)
                self.assertTrue(cell_text(doc, 1).startswith("30.00（"))

    def test_poisoned_partial_value_is_rejected_before_writing(self):
        doc, metrics, _, plan = fixture()
        for position in plan["positions"]:
            if position.get("partial_calculation"):
                position["partial_calculation"]["value"] = "999999"
        report = f.repair_document(doc._element, plan, AUTHOR)
        self.assertEqual(cell_text(doc, 1), "—")
        self.assertTrue(any(x["reason"] == "independent_partial_formula_disagrees" for x in report["write_guard"]["rejected"]))

    def test_conflicts_missing_divisors_and_duplicate_members_do_not_get_estimates(self):
        facts = {("consolidated", "2035-06-30", "短期借款"): [{"value": "12", "priority": 100}]}
        key = ("consolidated", "2035-06-30", "全部债务")
        for definition in ["全部债务=短期借款/长期借款", "全部债务=短期借款-长期借款", "全部债务=短期借款+短期借款+长期借款"]:
            self.assertIsNone(f.partial_formula_fact(facts, key, [definition]))
        facts[("consolidated", "2035-06-30", "长期借款")] = [{"value": "18", "priority": 100}, {"value": "19", "priority": 100}]
        self.assertIsNone(f.partial_formula_fact(facts, key, ["全部债务=短期借款+长期借款"]))

    def test_main_statement_components_keep_identity_without_being_aggregate_totals(self):
        basis = {"measure": "reported", "range": "whole", "role": "component", "parent": "", "currency": "CNY"}
        record = {"value": "12", "priority": 100, "basis": basis, "main_statement": True}
        facts = {("consolidated", "2035-06-30", "交易性金融负债"): [record]}
        key = ("consolidated", "2035-06-30", "全部债务")
        formulas = ["全部债务=交易性金融负债+应付短期债券"]
        self.assertEqual(f.partial_formula_fact(facts, key, formulas)["value"], "12")
        for changed in [{"parent": "其他应付款"}, {"currency": "USD"}, {"range": "interest_bearing"}]:
            record["basis"] = {**basis, **changed}
            self.assertIsNone(f.partial_formula_fact(facts, key, formulas))
        record["basis"] = basis
        self.assertIsNone(f.partial_formula_fact(facts, key, ["全部债务=交易性金融负债+全部债务"]))

    def test_monetary_subtotals_and_percentage_estimates_keep_units_separate(self):
        facts = {("consolidated", "2035-06-30", "短期借款"): [{"value": "12", "priority": 100}]}
        key = ("consolidated", "2035-06-30", "全部债务", None)
        definitions = ["全部债务=短期借款+长期借款"]
        self.assertIsNone(f.partial_formula_fact(facts, (*key, "%"), definitions))
        self.assertIsNone(f.partial_formula_fact(facts, (*key, "倍"), definitions))
        self.assertEqual(f.partial_formula_fact(facts, (*key, "万元"), definitions)["value"], "12")

    def test_partial_values_do_not_become_source_facts_or_confirmed_zero(self):
        doc, _, _, plan = fixture()
        self.assertFalse(any(p["account"] == "应付短期债券" for p in plan["source_facts"]))
        f.repair_document(doc._element, plan, AUTHOR)
        before = copy.deepcopy(plan)
        trusted, _ = f.independent_plan(plan)
        self.assertEqual(plan, before)
        self.assertTrue(all(p["expected"] is None for p in trusted["positions"] if p.get("partial_calculation")))

    def test_later_complete_evidence_replaces_estimate_and_qualification(self):
        doc, metrics, _, partial_plan = fixture()
        f.repair_document(doc._element, partial_plan, AUTHOR)
        _, _, _, complete_plan = fixture("5")
        f.repair_document(doc._element, complete_plan, AUTHOR)
        self.assertEqual(cell_text(doc, 1), "35.00")
        self.assertEqual(cell_text(doc, 2), "33.33")

if __name__ == "__main__":
    unittest.main()
