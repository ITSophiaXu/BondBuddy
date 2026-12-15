"""Synthetic format variations and negative identity cases; no model client."""
import copy,json,tempfile,unittest
from pathlib import Path
from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring import financial_occurrences as f,direct_batch
import test_pdf_financial_layout as pdf_fixture
Page=pdf_fixture.Page

ISSUER="合成多格式有限公司"
PERIOD="2026-06-30"


def doc():
    d=Document();d.add_paragraph(ISSUER);return d


def table(d,title,rows):
    d.add_paragraph(title);d.add_paragraph("编制单位："+ISSUER);d.add_paragraph("单位：元")
    t=d.add_table(rows=len(rows),cols=len(rows[0]))
    for r,vs in zip(t.rows,rows):
        for c,v in zip(r.cells,vs):c.text=v
    return t


def layout(d,name="source.docx"):
    return {"file":name,"financial":True,"blocks":f.layout_document(d._element.body)}


def getfacts(layouts):
    return f.source_facts(layouts,{"target":{"issuer_name":ISSUER}})[0]


def rows(values,period="2025年末"):
    return [["项目",period],*[list(x) for x in zip(["资产总计","货币资金","负债合计","所有者权益合计"],values)]]


class HeaderLayoutTests(unittest.TestCase):
    def merged(self,date_first=False):
        d=doc()
        if date_first:
            data=[["项目","2026年6月末","","2025年末",""],["","合并","母公司","合并","母公司"],["资产总计","900","700","800","600"]]
        else:
            data=[["项目","合并","","母公司",""],["","2026年6月末","2025年末","2026年6月末","2025年末"],["资产总计","900","800","700","600"]]
        t=table(d,"合并及母公司资产负债表",data)
        t.cell(0,0).merge(t.cell(1,0));t.cell(0,1).merge(t.cell(0,2));t.cell(0,3).merge(t.cell(0,4))
        return d

    def test_scopes_above_dates_and_dates_above_scopes_agree(self):
        expected={("consolidated",PERIOD):"900",("parent",PERIOD):"700",("consolidated","2025-12-31"):"800",("parent","2025-12-31"):"600"}
        for date_first in [False,True]:
            with self.subTest(date_first=date_first):
                fs=getfacts([layout(self.merged(date_first))]);got={(s,p):rs[0]["value"] for(s,p,a),rs in fs.items() if a=="资产总计"}
                self.assertEqual(got,expected)
                self.assertTrue(all(r["scope_proof"]["kind"]=="column_header" for rs in fs.values() for r in rs))

    def test_company_column_requires_paired_consolidated_header(self):
        for paired in [True,False]:
            d=doc();t=table(d,"资产负债表",[["项目","合并" if paired else "其他","公司"],["","2026年6月末","2026年6月末"],["资产总计","900","700"]])
            t.cell(0,0).merge(t.cell(1,0));fs=getfacts([layout(d)])
            self.assertEqual(bool(fs.get(("parent",PERIOD,"资产总计"))),paired)

    def test_equal_specificity_conflicting_scope_headers_are_unknown(self):
        d=doc();t=table(d,"资产负债表",[["项目","合并"],["","母公司"],["","2026年6月末"],["资产总计","900"]]);t.cell(0,0).merge(t.cell(2,0))
        self.assertFalse(getfacts([layout(d)]))

    def test_scope_and_unit_bands_are_independent(self):
        d=doc();t=table(d,"合并及母公司资产负债表",[["项目","合并 单位：万元","母公司 单位：元"],["","2026年6月末","2026年6月末"],["资产总计","9","700"]]);t.cell(0,0).merge(t.cell(1,0))
        fs=getfacts([layout(d)]);self.assertEqual(fs[("consolidated",PERIOD,"资产总计")][0]["value"],"90000");self.assertEqual(fs[("parent",PERIOD,"资产总计")][0]["value"],"700")

    def test_fullwidth_spacing_and_parent_title_variations(self):
        for title in ["母 公 司 资 产 负 债 表","公司本部资产负债表","单体资产负债表"]:
            with self.subTest(title=title):
                d=doc();table(d,title,rows(["700","100","300","400"],"2026年6月末"));self.assertTrue(getfacts([layout(d)]).get(("parent",PERIOD,"资产总计")))

    def test_repeated_identical_header_keeps_later_rows(self):
        d=doc();table(d,"合并资产负债表",[["项目","2026年6月末"],["资产总计","900"],["项目","2026年6月末"],["负债合计","400"]]);fs=getfacts([layout(d)])
        self.assertEqual(fs[("consolidated",PERIOD,"负债合计")][0]['value'],'400')

    def test_numeric_date_formats_bind_to_same_period(self):
        for date in ["2026-06-30","2026/6/30","2026.06.30","2026年6月30日"]:
            with self.subTest(date=date):
                d=doc();table(d,"合并资产负债表",rows(["900","100","400","500"],date));self.assertTrue(getfacts([layout(d)]).get(("consolidated",PERIOD,"资产总计")))
        self.assertEqual(f.periods("2026-02-31"),[])
        self.assertEqual(f.periods("2026年2月31日"),[])

    def test_excel_real_merged_scope_headers_preserve_coordinates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);wb=Workbook();sh=wb.active;sh.title="合并及母公司资产负债表"
            sh.append([ISSUER]);sh.append(["单位：元"]);sh.append(["项目","合并",None,"母公司",None]);sh.append([None,"2026年6月末","2025年末","2026年6月末","2025年末"]);sh.append(["资产总计",900,800,700,600]);sh.merge_cells("A3:A4");sh.merge_cells("B3:C3");sh.merge_cells("D3:E3");wb.save(root/'source.xlsx')
            (root/'input.json').write_text(json.dumps({"materials":[{"path":"source.xlsx","role":"audit"}]}),encoding='utf-8')
            ls=[r['financial_layout'] for r in direct_batch._records(root) if 'financial_layout'in r];fs=getfacts(ls);r=fs[("parent",PERIOD,"资产总计")][0]
            self.assertEqual(r['value'],'700');self.assertTrue(r['location'].endswith('/D5'))

    def comparative(self,parent_values=None,both_same=False,paired=True,contradiction=False):
        known=doc();table(known,"母公司资产负债表",rows(parent_values or ["600","100","250","350"]))
        if both_same:table(known,"合并资产负债表",rows(parent_values or ["600","100","250","350"]))
        incoming=doc()
        if paired:table(incoming,"合并资产负债表",rows(["1800","900","800","1000"]))
        values=parent_values or ["600","100","250","350"]
        if contradiction:values=[*values[:1],"999",*values[2:]]
        table(incoming,"资产负债表",[["项目","2026年6月末","2025年末"],*[list(x) for x in zip(["资产总计","货币资金","负债合计","所有者权益合计"],["700","110","300","400"],values)]])
        table(incoming,"现金流量表",[["项目","2026年1-6月"],["经营活动产生的现金流量净额","20"]])
        return [layout(known,'known.docx'),layout(incoming,'incoming.docx')]

    def test_unqualified_statement_requires_multiple_comparative_identities(self):
        fs=getfacts(self.comparative());r=next(r for r in fs[("parent",PERIOD,"资产总计")] if r['source']=='incoming.docx')
        self.assertEqual(r['value'],'700');self.assertEqual(r['scope_proof']['kind'],'corroborated_comparative');self.assertGreaterEqual(len(r['scope_proof']['accounts']),3)
        self.assertTrue(fs.get(("parent",PERIOD,"经营活动产生的现金流量净额")))

    def test_comparative_conflict_refuses_inference(self):
        fs=getfacts(self.comparative(contradiction=True));self.assertFalse(any(r['source']=='incoming.docx' for r in fs.get(("parent",PERIOD,"资产总计"),[])))

    def test_all_zero_comparatives_refuse_inference(self):
        fs=getfacts(self.comparative(parent_values=["0","0","0","0"]));self.assertFalse(any(r['source']=='incoming.docx' for r in fs.get(("parent",PERIOD,"资产总计"),[])))

    def test_same_values_in_two_scopes_refuse_inference(self):
        ls=self.comparative(both_same=True)
        # Do not let a conflicting additional consolidated table be the reason.
        for b in ls[1]['blocks']:
            if b['kind']=='t' and b['title'].startswith('合并'):
                for row,value in zip(b['rows'][1:],["600","100","250","350"]):row[1]['text']=value
        fs=getfacts(ls);self.assertFalse(any(r['source']=='incoming.docx' for r in fs.get(("parent",PERIOD,"资产总计"),[])))

    def test_comparative_alone_without_paired_statement_is_not_enough(self):
        fs=getfacts(self.comparative(paired=False));self.assertFalse(any(r['source']=='incoming.docx' for r in fs.get(("parent",PERIOD,"资产总计"),[])))

    def test_flow_comparatives_need_the_same_start_date(self):
        known=doc();table(known,"母公司利润表",[["项目","2025年7-12月"],["营业收入","60"],["营业成本","40"],["净利润","20"]])
        incoming=doc();table(incoming,"合并利润表",[["项目","2025年度"],["营业收入","160"],["营业成本","140"],["净利润","20"]]);table(incoming,"利润表",[["项目","2025年度"],["营业收入","60"],["营业成本","40"],["净利润","20"]])
        fs=getfacts([layout(known,'known.docx'),layout(incoming,'incoming.docx')]);self.assertFalse(any(r['source']=='incoming.docx' for r in fs.get(("parent","2025-12-31","净利润"),[])))

    def test_explicit_scoped_notes_heading_applies_to_local_notes(self):
        d=doc();d.add_paragraph("六、合并财务报表项目附注");table(d,"货币资金",[["项目","2026年6月末"],["货币资金","300"]]);fs=getfacts([layout(d)])
        self.assertTrue(any(r['value']=='300' for(s,p,a),rs in fs.items() for r in rs if s=='consolidated' and a.endswith('货币资金')))

    def test_marked_pdf_continuation_keeps_scope(self):
        helper=pdf_fixture.PdfFinancialTests();self.addCleanup(helper.doCleanups)
        _,ls=helper.fixture([Page("合并资产负债表",[["项目","2026年6月30日"],["资产总计","900"]]),Page("资产负债表（续）",[["项目","2026年6月30日"],["负债合计","400"]])])
        fs=f.source_facts([ls],{"target":{"issuer_name":"合成制造有限公司"}})[0]
        self.assertEqual(fs[("consolidated",PERIOD,"负债合计")][0]['value'],'400')

    def test_equity_projection_does_not_break_parent_statement_group(self):
        helper=pdf_fixture.PdfFinancialTests();self.addCleanup(helper.doCleanups)
        _,ls=helper.fixture([Page("母公司资产负债表",[["项目","2026年6月30日"],["资产总计","900"]]),Page("所有者权益变动表",[["项目","2026年1-6月",""],["","资本公积","所有者权益合计"],["四、本年年末余额","800","900"]]),Page("所有者权益变动表（续）",[["项目","2025年1-6月",""],["","资本公积","所有者权益合计"],["四、本年年末余额","700","800"]])])
        fs=f.source_facts([ls],{"target":{"issuer_name":"合成制造有限公司"}})[0]
        self.assertEqual(fs[("parent","2025-06-30","资本公积")][0]['value'],'700')

    def test_pdf_continuation_with_changed_period_is_not_inherited(self):
        helper=pdf_fixture.PdfFinancialTests();self.addCleanup(helper.doCleanups)
        _,ls=helper.fixture([Page("合并资产负债表",[["项目","2026年6月30日"],["资产总计","900"]]),Page("资产负债表（续）",[["项目","2025年6月30日"],["负债合计","400"]])])
        fs=f.source_facts([ls],{"target":{"issuer_name":"合成制造有限公司"}})[0]
        self.assertFalse(fs.get(("consolidated","2025-06-30","负债合计")))

if __name__=='__main__':unittest.main()
