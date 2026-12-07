import unittest
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import Patcher, paragraph_text


class FinancialPeriodRoleTests(unittest.TestCase):
    def test_equal_dates_have_distinct_roles(self):
        for year in [2027,2034]:
            cases=[(f"根据{year}年度审计报告", "report_year"),
                   (f"公司于{year}年6月30日成立", "historical_event"),
                   (f"截至{year}年6月末，营业收入为3万元", "data_period")]
            for text,role in cases:
                with self.subTest(text=text):self.assertEqual(f.periods(text)[0]["role"],role)

    def test_replacement_span_consumes_duplicate_month_end(self):
        text="截至2031年6月末末，余额为3万元。"
        value=f.periods(text)[0];lo,hi=value["span"]
        updated=text[:lo]+f.period_text("2031-09-30")+text[hi:]
        self.assertEqual(updated,"截至2031年9月末，余额为3万元。")

    def test_adjacent_duplicate_as_of_is_idempotent(self):
        doc=Document();p=doc.add_paragraph("原文")._element
        patcher=Patcher(doc._element,True,"Synthetic")
        f.try_replace(p,"原文","截至2031年9月末，2031年9月末，余额为3万元。",patcher,"Synthetic")
        current=doc.paragraphs[0]._element
        self.assertEqual(paragraph_text(current),"截至2031年9月末，余额为3万元。")
        f.try_replace(current,paragraph_text(current),paragraph_text(current),patcher,"Synthetic")
        self.assertEqual(paragraph_text(doc.paragraphs[0]._element),"截至2031年9月末，余额为3万元。")

    def test_equal_periods_for_different_facts_are_not_collapsed(self):
        doc=Document();p=doc.add_paragraph("原文")._element
        text="截至2031年9月末，甲余额为3万元；截至2031年9月末，乙余额为4万元。"
        f.try_replace(p,"原文",text,Patcher(doc._element,True,"Synthetic"),"Synthetic")
        self.assertEqual(paragraph_text(doc.paragraphs[0]._element),text)
