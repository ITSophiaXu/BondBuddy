import unittest
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f


class FinancialRequirementTests(unittest.TestCase):
    def fixture(self,concept="其他收益",applicable=True,labels=("补助甲","补助乙")):
        issuer="合成制造有限公司";old=Document();old.add_paragraph(issuer);old.add_paragraph("第五节 财务信息")
        if applicable:old.add_paragraph("1、"+concept+"分析")
        source=Document();source.add_paragraph(issuer);source.add_paragraph("合并"+concept+"明细 单位：万元")
        table=source.add_table(rows=4,cols=2)
        for row,values in zip(table.rows,[["项目","2035年9月末"],[labels[0],"3"],[labels[1],"5"],["合计","8"]]):
            for cell,value in zip(row.cells,values):cell.text=value
        data={"baseline_path":"old","target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":"2035-09-30"}]}}}
        plan=f.build_plan(data,[{"file":"old","blocks":f.layout_document(old._element.body)},
                               {"file":"source","financial":True,"blocks":f.layout_document(source._element.body)}])
        return old,plan

    def test_absent_table_remains_in_pre_generation_denominator(self):
        for concept in ["其他收益","营业外收入"]:
            with self.subTest(concept=concept):
                old,plan=self.fixture(concept)
                self.assertEqual(len([p for p in plan["positions"] if p["kind"]=="disclosure"]),3)
                report=f.audit(plan,f.layout_document(old._element.body))
                self.assertEqual(report["total"],3);self.assertEqual(report["missing"],3)
                self.assertTrue(all(p["requirement_type"]=="add" for p in plan["positions"]))

    def test_unrelated_note_does_not_create_new_disclosure(self):
        _,plan=self.fixture(applicable=False)
        self.assertEqual(plan["positions"],[])

    def test_missing_disclosure_is_written_once_and_rejects_to_baseline(self):
        import copy
        from bondbuddy_file_authoring.check import stories
        from bondbuddy_file_authoring.word_patch import serialized
        old,plan=self.fixture();baseline=copy.deepcopy(old._element)
        first=f.repair_document(old._element,plan,"Synthetic")
        self.assertEqual(first["missing"],0);self.assertEqual(first["correct"],3)
        count=len(old.paragraphs)
        second=f.repair_document(old._element,plan,"Synthetic")
        self.assertEqual(len(old.paragraphs),count);self.assertEqual(second["corrected"],[])
        self.assertEqual(stories({"word/document.xml":serialized(old._element)},False,"Synthetic"),
                         stories({"word/document.xml":serialized(baseline)},True))
        self.assertNotIn(b"data-bb-guard",serialized(old._element))

    def test_two_character_detail_labels_are_not_reinserted(self):
        from bondbuddy_file_authoring.word_patch import serialized
        old,plan=self.fixture(labels=("现金","其他"))
        f.repair_document(old._element,plan,"Synthetic");saved=serialized(old._element)
        second=f.repair_document(old._element,plan,"Synthetic")
        self.assertEqual(second["correct"],3);self.assertEqual(second["corrected"],[])
        self.assertEqual(serialized(old._element),saved)

    def test_complete_equivalent_prose_satisfies_without_table(self):
        old,plan=self.fixture()
        for label,value in [("补助甲",3),("补助乙",5),("其他收益",8)]:
            old.add_paragraph(f"2035年1—9月，合并其他收益中{label}为{value}万元。")
        report=f.audit(plan,f.layout_document(old._element.body))
        self.assertEqual(report["correct"],3)

    def test_classification_needs_explicit_members_and_direct_evidence(self):
        basis={"measure":"gross","range":"whole","parent":"其他应收款","role":"component"}
        p={"label":"押金及保证金","account":"押金及保证金","scope":"consolidated","period":"2035-09-30"}
        fields=[{"account":a,"scope":p["scope"],"period":p["period"],"value":v,"basis":basis} for a,v in [("押金","30"),("保证金","20")]]
        plan={"source_facts":fields}
        self.assertEqual(f.classification_successor(p,fields,plan),["押金","保证金"])
        self.assertIsNone(f.classification_successor(p,fields,{"source_facts":[]}))
        self.assertIsNone(f.classification_successor({**p,"label":"押金及其他"},fields,plan))
        self.assertIsNone(f.classification_successor(p,[{**r,"value":"25"} for r in fields],plan))
