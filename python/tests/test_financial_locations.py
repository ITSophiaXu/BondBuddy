import unittest
import test_financial_occurrences as fixtures
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import Patcher, paragraph_text


class FinancialLocationTests(unittest.TestCase):
    def test_whole_and_restricted_references_have_distinct_bases(self):
        refs=f.narrative_references("2037年9月末货币资金为20万元，其中受限货币资金为5万元。",["货币资金"])
        self.assertEqual([r["basis"]["range"] for r in refs],["whole","restricted"])

    def test_equivalent_rewritten_ratio_uses_numerator_anchor_without_supplements(self):
        from docx import Document
        from bondbuddy_file_authoring.word_patch import serialized
        issuer="合成运输有限公司";old=Document();old.add_paragraph(issuer);old.add_paragraph("第五节 财务信息")
        paragraph=old.add_paragraph("2034年末发行人合并应收账款为10万元，占资产总额的比例为10%。")
        source=Document();source.add_paragraph(issuer);source.add_paragraph("发行人合并资产负债表 单位：万元")
        table=source.add_table(rows=3,cols=2)
        for row,values in zip(table.rows,[["项目","2035年9月末"],["应收账款","20"],["资产总计","400"]]):
            for cell,value in zip(row.cells,values):cell.text=value
        plan=f.build_plan({"baseline_path":"old","source_reporting_periods":[{"end":"2034-12-31"}],
            "target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":"2035-09-30"}]}}},
            [{"file":"old","blocks":f.layout_document(old._element.body)},{"file":"source","financial":True,"blocks":f.layout_document(source._element.body)}])
        paragraph.text="2035年9月末发行人合并应收账款为20万元，占总资产的5%。其他文字已经改写。"
        saved=serialized(old._element)
        for _ in range(2):
            report=f.repair_document(old._element,plan,"Synthetic")
            self.assertEqual(report["correct"],2);self.assertEqual(report["corrected"],[])
            self.assertEqual(serialized(old._element),saved)

    def test_explicit_series_binds_each_amount_before_repeated_reference(self):
        text="2033年度、2034年度及2035年1—9月，发行人营业收入分别为10万元、20万元和30万元。2035年1—9月，合并营业收入为30万元。"
        refs=f.narrative_references(text,["营业收入"])
        self.assertEqual([r["period"] for r in refs],["2033-12-31","2034-12-31","2035-09-30","2035-09-30"])

    def test_rewritten_correct_series_is_not_supplemented_repeatedly(self):
        from docx import Document
        from bondbuddy_file_authoring.word_patch import serialized
        issuer="合成运输有限公司";old=Document();old.add_paragraph(issuer);old.add_paragraph("第五节 财务信息")
        old.add_paragraph("最近两年及一期，发行人营业收入分别为10万元、20万元和30万元。")
        source=Document();source.add_paragraph(issuer);source.add_paragraph("合并利润表 单位：万元")
        table=source.add_table(rows=3,cols=4)
        for row,values in zip(table.rows,[["项目","2035年1—9月","2034年度","2033年度"],["营业收入","40","30","20"],["净利润","4","3","2"]]):
            for cell,value in zip(row.cells,values):cell.text=value
        plan=f.build_plan({"baseline_path":"old","source_reporting_periods":[{"end":p} for p in ["2032-12-31","2033-12-31","2034-09-30"]],
            "target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":p} for p in ["2035-09-30","2034-12-31","2033-12-31"]]}}},
            [{"file":"old","blocks":f.layout_document(old._element.body)},{"file":"source","financial":True,"blocks":f.layout_document(source._element.body)}])
        node=old.paragraphs[-1]._element
        f.try_replace(node,paragraph_text(node),"2033年度、2034年度及2035年1—9月，发行人营业收入分别为20万元、30万元和40万元。经营周转影响回款。",Patcher(old._element,True,"Synthetic"),"Synthetic")
        first=f.repair_document(old._element,plan,"Synthetic");saved=serialized(old._element)
        second=f.repair_document(old._element,plan,"Synthetic")
        self.assertEqual(first["correct"],3);self.assertEqual(second["corrected"],[])
        self.assertEqual(serialized(old._element),saved)
        self.assertEqual(paragraph_text(old.paragraphs[-1]._element).count("40万元"),1)

    def test_hierarchical_disclosure_can_be_satisfied_by_explicit_leaf_prose(self):
        from docx import Document
        old=Document();old.add_paragraph("第五节 财务信息");old.add_paragraph("截至2035年9月末，发行人合并长期应付款中融资租赁为10.00万元。")
        position={"id":"synthetic","kind":"disclosure","action":"insert","account":"长期应付款/明细/融资租赁","context_account":"长期应付款",
                  "scope":"consolidated","period":"2035-09-30","unit":"万元","expected":"100000","precision":2,"section":"第五节财务信息"}
        report=f.audit({"positions":[position],"tables":[],"source_facts":[],"unresolved":[]},f.layout_document(old._element.body))
        self.assertEqual(report["correct"],1)

    def test_rewritten_unnumbered_paragraph_uses_revision_correspondence(self):
        fixture=fixtures.FinancialOccurrenceTests();root,_,plan=fixture.fixture();fixture.model_table_only(root)
        body=root.find(f.q("body"));node=body[-2]
        patcher=Patcher(root,True,"BondBuddy-test")
        f.try_replace(node,paragraph_text(node),"截至2025年6月末，关于资产情况，发行人合并资产总计为90.00万元，负债合计为45.00万元。",patcher,"BondBuddy-test")
        report=f.repair_document(root,plan,"BondBuddy-test")
        text=paragraph_text(root.find(f.q("body"))[-2])
        self.assertIn("关于资产情况",text);self.assertIn("100.00万元",text);self.assertIn("50.00万元",text)
        self.assertEqual(report["wrong"],0)

    def test_two_semantic_candidates_are_not_guessed(self):
        fixture=fixtures.FinancialOccurrenceTests();root,_,plan=fixture.fixture()
        from lxml import etree as E
        body=root.find(f.q("body"));node=body[-2];body.remove(node)
        for value in ["80.00","90.00"]:
            p=E.SubElement(body,f.q("p"));r=E.SubElement(p,f.q("r"));E.SubElement(r,f.q("t")).text="截至2025年6月末，发行人资产总计为"+value+"万元。"
        report=f.repair_document(root,plan,"BondBuddy-test")
        unresolved=[p for p in report["positions"] if p["kind"]=="prose"]
        self.assertTrue(any(p["verdict"]=="uncovered" for p in unresolved))
