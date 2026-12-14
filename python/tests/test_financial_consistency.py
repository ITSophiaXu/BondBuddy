import copy
import unittest
from decimal import Decimal
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.financial_consistency import inspect_output, source_conflicts, agrees
from bondbuddy_file_authoring.word_patch import q, paragraph_text


class ConsistencyTests(unittest.TestCase):
    def fixture(self):
        issuer="合成制造有限公司"
        old=Document();old.add_paragraph(issuer);old.add_paragraph("第五节 财务信息");old.add_paragraph("发行人合并资产负债表 单位：万元")
        values=[["项目","2025年6月末"],["资产总计","100.00"],["货币资金","20.00"],["负债合计","40.00"],["所有者权益合计","60.00"]]
        table=old.add_table(rows=len(values),cols=2)
        for row,vs in zip(table.rows,values):
            for cell,text in zip(row.cells,vs):cell.text=text
        source=Document();source.add_paragraph(issuer);source.add_paragraph("合并资产负债表 单位：万元")
        st=source.add_table(rows=5,cols=2)
        for row,vs in zip(st.rows,[["项目","2025年6月末"],["资产总计","120.00"],["货币资金","30.00"],["负债合计","50.00"],["所有者权益合计","70.00"]]):
            for cell,text in zip(row.cells,vs):cell.text=text
        plan=f.build_plan({"baseline_path":"old","target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":"2025-06-30"}]}},"source_reporting_periods":[{"end":"2025-06-30"}]},
            [{"file":"old","blocks":f.layout_document(old._element.body)},
             {"file":"source","financial":True,"blocks":f.layout_document(source._element.body)}])
        return old,plan

    def test_independent_check_ignores_forged_expected_values(self):
        doc,plan=self.fixture()
        for p in plan["positions"]:p["expected"]="999999999"
        result=inspect_output(doc._element,plan)
        self.assertEqual(result["balance_errors"],0)
        self.assertEqual(result["document_conflicts"],0)

    def test_literal_prose_table_disagreement_is_detected(self):
        doc,plan=self.fixture();doc.add_paragraph("截至2025年6月末，发行人合并资产总计为90.00万元。")
        result=inspect_output(doc._element,plan)
        self.assertEqual(result["document_conflicts"],1)

    def test_parent_and_subset_prose_do_not_conflict_with_consolidated_total(self):
        doc,plan=self.fixture();doc.add_paragraph("截至2025年6月末，母公司资产总计为90.00万元。")
        doc.add_paragraph("截至2025年6月末，发行人合并有息负债合计为30.00万元。")
        self.assertEqual(inspect_output(doc._element,plan)["document_conflicts"],0)

    def test_foreign_company_statements_are_not_issuer_disclosure_conflicts(self):
        doc,plan=self.fixture();doc.add_paragraph("其他制造有限公司合并资产负债表 单位：万元")
        t=doc.add_table(rows=2,cols=2)
        for row,vs in zip(t.rows,[["项目","2025年6月末"],["资产总计","900.00"]]):
            for cell,text in zip(row.cells,vs):cell.text=text
        doc.add_paragraph("截至2025年6月末，其他制造有限公司合并资产总计为900.00万元。")
        self.assertEqual(inspect_output(doc._element,plan)["document_conflicts"],0)

    def test_balance_is_checked_from_actual_cells(self):
        doc,plan=self.fixture();doc.tables[0].cell(3,1).text="50.00"
        self.assertEqual(inspect_output(doc._element,plan)["balance_errors"],1)

    def test_rounding_uses_source_precision_not_arbitrary_percent(self):
        self.assertTrue(agrees({"value":"1234567.89","quantum":"0.01"},{"value":"1234600","quantum":"100"}))
        self.assertFalse(agrees({"value":"1234567.89","quantum":"0.01"},{"value":"1234000","quantum":"100"}))

    def test_source_conflict_preserves_both_physical_witnesses(self):
        item={"scope":"consolidated","period":"2025-06-30","account":"资本公积","priority":100,"family":"balance","value":"100","source":"s","location":"pdf/1","quantum":"0.01"}
        issues=source_conflicts({"source_facts":[item,{**item,"value":"80","location":"pdf/2"}]})
        self.assertEqual(len(issues),1);self.assertEqual(len(issues[0]["evidence"]),2)

    def test_note_basis_difference_is_not_claimed_as_confirmed_source_conflict(self):
        doc,plan=self.fixture();fact=next(p for p in plan["source_facts"] if p["account"]=="货币资金")
        plan["source_facts"].append({**fact,"priority":50,"family":"analysis:受限资金","value":"100000","location":"note"})
        result=inspect_output(doc._element,plan)
        self.assertEqual(result["source_conflicts"],0)
        self.assertEqual(result["source_ambiguities"],1)
        self.assertEqual(result["status"],"not_checked")

    def test_new_balance_error_rolls_back_related_change_only(self):
        doc,plan=self.fixture();base=copy.deepcopy(doc._element)
        plan["positions"]=[p for p in plan["positions"] if p["account"] in {"资产总计","货币资金"}]
        report=f.repair_document(doc._element,plan,"Test",base)
        self.assertEqual(doc.tables[0].cell(1,1).text,"100.00")
        self.assertEqual(paragraph_text(doc._element.find(q("body")).find(q("tbl")).findall(q("tr"))[2].findall(q("tc"))[1].find(q("p"))),"30.00")
        self.assertTrue(report["rolled_back"])
        self.assertTrue(report["rollback_events"][0]["issues"])
        self.assertTrue(any(x["reason"]=="independent_consistency_regression" and not x["allowed"] for x in report["decisions"]))
        self.assertTrue(report["corrected"])
        self.assertEqual(report["consistency"]["balance_errors"],0)

    def test_sourced_balanced_corrections_are_committed_automatically(self):
        doc,plan=self.fixture();report=f.repair_document(doc._element,plan,"Test",copy.deepcopy(doc._element))
        self.assertEqual(report["consistency"]["balance_errors"],0)
        self.assertEqual(report["rolled_back"],[])
        self.assertEqual(len(report["corrected"]),4)

    def test_second_check_is_idempotent(self):
        doc,plan=self.fixture();base=copy.deepcopy(doc._element)
        f.repair_document(doc._element,plan,"Test",base)
        from bondbuddy_file_authoring.word_patch import serialized
        before=serialized(doc._element)
        second=f.repair_document(doc._element,plan,"Test",base)
        self.assertEqual(second["corrected"],[])
        self.assertEqual(serialized(doc._element),before)

    def test_metadata_only_repair_does_not_mutate_or_count_as_correction(self):
        from bondbuddy_file_authoring.financial_safety import repair_with_evidence
        from bondbuddy_file_authoring.word_patch import serialized
        doc,plan=self.fixture();before=serialized(doc._element)
        def no_op(candidate,unused,author):
            candidate.find(q("body")).find(q("p")).set("synthetic_metadata","changed")
            return {"corrected":[plan["positions"][0]["id"]]}
        report=repair_with_evidence(doc._element,plan,"Test",copy.deepcopy(doc._element),no_op)
        self.assertEqual(report["corrected"],[])
        self.assertEqual(serialized(doc._element),before)

    def test_source_conflict_cannot_be_reported_as_passed(self):
        doc,plan=self.fixture();fact=next(p for p in plan["source_facts"] if p["account"]=="资产总计")
        plan["source_facts"].append({**fact,"value":"1300000","location":"other"})
        report=f.repair_document(doc._element,plan,"Test",copy.deepcopy(doc._element))
        self.assertEqual(f.summary(report)["status"],"mismatch")
        self.assertGreater(f.summary(report)["consistency"]["source_conflicts"],0)

if __name__=="__main__":unittest.main()
