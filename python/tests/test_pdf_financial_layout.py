import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
from pypdf import PdfWriter
from bondbuddy_file_authoring.pdf_financial_layout import extract_pdf_layout, _rows
from bondbuddy_file_authoring.financial_occurrences import source_facts
from bondbuddy_file_authoring.financial_safety import correction_evidence
from bondbuddy_file_authoring.read_material import MaterialReader

ISSUER="合成制造有限公司"

class Table:
    def __init__(self, values):
        self.values=values
        self.rows=[SimpleNamespace(cells=[(10+ci*80,80+ri*20,90+ci*80,100+ri*20) for ci in range(len(row))]) for ri,row in enumerate(values)]
        self.bbox=(10,80,400,80+len(values)*20)
    def extract(self,**kwargs):return self.values

class Page:
    width=600
    def __init__(self,title,values,text=None):
        self.header=title+"\n编制单位："+ISSUER+" 金额单位：人民币元"
        self.table=Table(values) if values else None
        self.text=self.header if text is None else text
    def extract_text(self,**kwargs):return self.text
    def find_tables(self):return [self.table] if self.table else []
    def crop(self,*args):return SimpleNamespace(extract_text=lambda **kwargs:self.header)

class PdfFinancialTests(unittest.TestCase):
    def fixture(self,pages):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        p=Path(temp.name)/"source.pdf";p.write_bytes(b"synthetic-pdf-parser-fixture")
        doc=MagicMock();doc.pages=pages;doc.__enter__.return_value=doc
        with patch("pdfplumber.open",return_value=doc):layout=extract_pdf_layout(p,"source.pdf","audit",hashlib.sha256(p.read_bytes()).hexdigest())
        return p,layout

    def test_native_amount_keeps_period_scope_unit_and_physical_locator(self):
        p,layout=self.fixture([Page("合并资产负债表",[["项目","2025年6月30日"],["资产总计","1 20,000.00"]])])
        facts,unknown=source_facts([layout],{"target":{"issuer_name":ISSUER}})
        fact=facts[("consolidated","2025-06-30","资产总计")][0]
        self.assertEqual(fact["value"],"120000.00")
        self.assertEqual(fact["location"],"pdf/1/table/0/row/1/cell/1")
        self.assertEqual(fact["source_sha256"],hashlib.sha256(p.read_bytes()).hexdigest())
        self.assertEqual(layout["raw_amount_cells"],1)
        self.assertEqual(unknown,[])

    def test_parent_and_consolidated_statements_remain_separate(self):
        _,layout=self.fixture([Page("合并资产负债表",[["项目","2025年6月30日"],["资产总计","120"]]),Page("母公司资产负债表",[["项目","2025年6月30日"],["资产总计","80"]])])
        facts,_=source_facts([layout],{"target":{"issuer_name":ISSUER}})
        self.assertEqual(facts[("consolidated","2025-06-30","资产总计")][0]["value"],"120")
        self.assertEqual(facts[("parent","2025-06-30","资产总计")][0]["value"],"80")

    def test_equity_closing_conflict_vetoes_correction(self):
        pages=[Page("合并资产负债表",[["项目","2025年6月30日"],["资产总计","120"],["资本公积","100"]]),
               Page("合并所有者权益变动表",[["项目","2025年1-6月",""],["","资本公积","所有者权益合计"],["一、上年年末余额","100","100"],["四、本年年末余额","80","80"]])]
        _,layout=self.fixture(pages);facts,_=source_facts([layout],{"target":{"issuer_name":ISSUER}})
        rows=[{"scope":s,"period":p,"account":a,**v} for (s,p,a),vs in facts.items() for v in vs]
        source=next(v for v in rows if v["account"]=="资本公积" and v["value"]=="100")
        pos={"action":"update","source":source,"scope":"consolidated","period":"2025-06-30","account":"资本公积","expected":"100"}
        allowed,reason=correction_evidence({"source_facts":rows},pos)
        self.assertFalse(allowed);self.assertEqual(reason,"financial_source_conflict_or_uncertain")
        self.assertEqual({v["value"] for v in rows if v["account"]=="资本公积"},{"100","80"})

    def test_real_blank_pdf_is_reported_as_ocr_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"blank.pdf";writer=PdfWriter();writer.add_blank_page(width=400,height=500)
            with p.open("wb") as stream:writer.write(stream)
            layout=extract_pdf_layout(p,"blank.pdf","audit")
            self.assertEqual(layout["pdf_coverage"][0]["status"],"ocr_required")
            self.assertTrue(layout["unresolved"])
            self.assertEqual(layout["raw_amount_cells"],0)

    def test_text_without_table_keeps_explicit_gap(self):
        _,layout=self.fixture([Page("财务说明",None)])
        self.assertEqual(layout["pdf_coverage"][0]["status"],"text_without_table")
        self.assertTrue(layout["unresolved"])

    def test_source_hash_mismatch_fails_before_parse(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"s.pdf";p.write_bytes(b"synthetic")
            with self.assertRaisesRegex(ValueError,"INPUT_REVISION_CONFLICT"):extract_pdf_layout(p,"s.pdf","audit","0"*64)

    def test_cell_locator_can_be_read_back_from_same_pdf_grid(self):
        page=Page("合并资产负债表",[["项目","2025年6月30日"],["资产总计","120"]])
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"s.pdf";p.write_bytes(b"synthetic")
            reader=MaterialReader();reader.cache[str(p.resolve())]=SimpleNamespace(pages=[page])
            result=reader.read(p,"pdf/1/table/0/row/1/cell/1")
            self.assertEqual(result["text"],"120");self.assertEqual(result["bbox"],[90,100,170,120])

if __name__=="__main__":unittest.main()
