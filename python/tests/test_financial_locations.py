import unittest
import test_financial_occurrences as fixtures
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import Patcher, paragraph_text


class FinancialLocationTests(unittest.TestCase):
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
