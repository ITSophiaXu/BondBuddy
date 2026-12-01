import hashlib
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

EVAL = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(EVAL / "core"))
sys.path.insert(0,str(EVAL / "fixtures" / "synthetic"))
import sources
from make_fixture import make_fixture, raw_amount


def workbook(path, rows, *, title="合并资产负债表", hidden=False, units="金额单位：元"):
    """A synthetic workbook with an absolute relationship and one shared string."""
    s = sources.S
    workbook = ET.Element(s+"workbook")
    group = ET.SubElement(workbook,s+"sheets")
    ET.SubElement(group,s+"sheet", {"name":"样表","state":"hidden" if hidden else "visible",sources.R+"id":"s1"})
    rels = ET.Element("Relationships")
    ET.SubElement(rels,"Relationship",Id="s1",Target="/xl/worksheets/report.xml")
    sheet = ET.Element(s+"worksheet")
    data = ET.SubElement(sheet,s+"sheetData")
    for r, values in enumerate([[title], ["编制单位：合成甲公司",units], *rows],1):
        row = ET.SubElement(data,s+"row",r=str(r))
        for i,v in enumerate(values,1):
            if v is None:
                continue
            c = ET.SubElement(row,s+"c",r=f"{sources._column_name(i)}{r}")
            if isinstance(v,tuple):
                formula, stored = v
                ET.SubElement(c,s+"f").text = formula
                if stored is not None:
                    ET.SubElement(c,s+"v").text = stored
            elif r == 1 and i == 1:
                c.set("t","s")
                ET.SubElement(c,s+"v").text = "0"
            elif isinstance(v, str):
                c.set("t","inlineStr")
                ET.SubElement(ET.SubElement(c,s+"is"),s+"t").text = v
            else:
                ET.SubElement(c,s+"v").text = str(v)
    strings = ET.Element(s+"sst")
    ET.SubElement(ET.SubElement(strings,s+"si"),s+"t").text=title
    with zipfile.ZipFile(path,"w") as archive:
        for name, tree in (("xl/workbook.xml",workbook),("xl/_rels/workbook.xml.rels",rels),
                           ("xl/worksheets/report.xml",sheet),("xl/sharedStrings.xml",strings)):
            archive.writestr(name,ET.tostring(tree,encoding="utf-8"))
    return {"path":path, "role":"financial", "sha256":hashlib.sha256(path.read_bytes()).hexdigest()}


def receipt(directory, sha, *, cutoff="2033年3月31日", value="125.00"):
    directory.mkdir(parents=True,exist_ok=True)
    d = {"version":"table-ocr-20261130.2", "result":"recognized", "case_id": directory.name,
         "material_sha256":sha, "page":1, "im_size":[400,400], "grid_x":[0,50,100,150,230],
         "grid_y":[[0,2],[18,20],[38,40]], "header_ocr":["合并资产负债表",cutoff,"编制单位：合成甲公司","金额单位：元"],
         "column_header_ocr":["项目","行次",cutoff,"2032年12月31日"],
         "rows":[{"row":2,"current_rect":[100,20,150,38],"label_rect":[0,20,50,38],
                  "cell_labels":[{"text":"资产总计","conf":90},{"text":"资产总计","conf":90}],
                  "source_value":value,"cell_current":[{"text":value,"conf":91},{"text":value,"conf":82}]}]}
    f = directory / f"{sha}.page-001.verified.json"
    f.write_text(json.dumps(d,ensure_ascii=False),encoding="utf-8")
    return f,d


class FinancialSourceTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)

    def test_fixture_both_scopes_all_dated_statements(self):
        generated = make_fixture(self.root / "fixture")
        ix = sources.build_source_index([{"path":generated["financial.xlsx"],"role":"financial"}],"2026-06-30")
        for scope, scope_label in (("parent","母公司"),("consolidated","合并")):
            for key, label, statement in (("total_assets","资产总计","balance_sheet"),
                                          ("net_profit","净利润","利润表"),
                                          ("operating_cash_flow","经营活动产生的现金流量净额","cash_flow_statement")):
                with self.subTest(scope=scope,key=key):
                    source, = ix.lookup(scope,key,statement=statement)
                    self.assertEqual(source["value"],str(raw_amount(label,2026,scope_label)))
                    self.assertEqual(source["grade"],"A")
                    self.assertEqual(source["period"]["end"],"2026-06-30")
                    self.assertEqual(ix.by_locator(source["material_sha256"],source["locator"]),source)
        self.assertEqual(ix.lookup("consolidated","net_profit",statement="balance_sheet"),[])

    def test_comparative_column_blank_cache_and_substring_are_distinct(self):
        data = workbook(self.root/"one",[
            ["项目","2032年9月30日","2033年9月30日"],
            ["非流动负债合计",701,321], ["流动负债合计",702,None],
            ["应付债券",703,"—"],["所有者权益（或股东权益）合计",704,("SUM(B1:B2)","12.50")],
            ["资产总计",705,("SUM(B9:C9)",None)],["负债合计",706,-12550]])
        ix = sources.build_source_index([data],"2033-09-30")
        self.assertEqual(ix.lookup("consolidated","current_liabilities"),[])
        self.assertEqual(ix.lookup("consolidated","noncurrent_liabilities")[0]["value"],"321")
        self.assertEqual(ix.lookup("consolidated","bonds_payable")[0]["value"],"0")
        self.assertEqual(ix.lookup("consolidated","total_assets"),[])
        self.assertEqual(ix.lookup("consolidated","net_assets")[0]["value"],"12.50")
        self.assertTrue(ix.contains(701,"CNY",0))
        self.assertTrue(ix.contains("-1.26","CNY_10K",2))
        self.assertFalse(ix.contains("-1.25","CNY_10K",2))
        self.assertFalse(ix.contains("321","PERCENT",0))
        self.assertEqual(ix.by_locator("a"*64,"样表!C8"),None)
        with self.assertRaisesRegex(ValueError,"SOURCE_HASH_MISMATCH"):
            sources.build_source_index([{**data,"sha256":"0"*64}],"2033-09-30")

    def test_duplicate_sources_wrong_period_and_hidden_sheets(self):
        current = [["项目","2033年9月30日","2032年9月30日"],["负债合计",78,64]]
        one = workbook(self.root/"one",current)
        two = workbook(self.root/"two",[current[0],["负债合计",79,64]])
        other = workbook(self.root/"prior",[["项目","2032年9月30日","2031年9月30日"],["负债合计",54,44]])
        hidden = workbook(self.root/"hide",current,hidden=True)
        ix = sources.build_source_index([one,two,other,hidden,{**one,"role":"gold"}],"2033-09-30")
        found = ix.lookup("consolidated","total_liabilities")
        self.assertEqual({(f["value"],f["grade"]) for f in found},{("78","B"),("79","B")})
        self.assertIsNone(ix.by_locator(other["sha256"],"样表!B4"))
        self.assertTrue(ix.contains(44,"CNY",0))
        self.assertEqual(ix.coverage[hidden["sha256"]]["accepted"],0)

    def test_no_scope_and_wrong_flow_period_cannot_be_absolute_evidence(self):
        unbound = workbook(self.root/"unbound",[["项目","2033年9月30日","2032年9月30日"],["资产总计",280,290]],title="资产负债表")
        quarter = workbook(self.root/"quarter",[["项目","2033年7-9月","2032年7-9月"],["营业收入",550,450]],title="合并利润表")
        ix = sources.build_source_index([unbound,quarter],"2033-09-30")
        self.assertEqual(ix.lookup("parent","total_assets"),[])
        self.assertEqual(ix.lookup("consolidated","operating_revenue"),[])
        self.assertTrue(ix.contains("550","CNY",0))

    def test_explicit_interval_and_year_to_date_binding(self):
        self.assertEqual(sources.period("2033年1月1日至2033年9月30日","income_statement"),
                         {"start":"2033-01-01","end":"2033-09-30"})
        self.assertEqual(sources.period("2032-12-01到2033-09-30","income_statement"),
                         {"start":"2032-12-01","end":"2033-09-30"})
        self.assertIsNone(sources.period("2033年9月30日至2033年1月1日","income_statement"))
        start = "2033年1月1日至2033年9月30日"
        data = workbook(self.root/"flow",[["项目",start,"2033年7月1日至2033年9月30日","2032年1月1日至2032年9月30日"],
                                         ["营业收入",101,55,72]],title="合并利润表")
        hit,=sources.build_source_index([data],"2033-09-30").lookup("consolidated","operating_revenue")
        self.assertEqual((hit["value"],hit["period"]["start"]),("101","2033-01-01"))
        self.assertFalse(sources.build_source_index([data],"2033-06-30").lookup("consolidated","operating_revenue"))

    def test_negative_evidence_requires_entire_financial_set(self):
        generated = make_fixture(self.root / "fixture")
        material={"path":generated["financial.xlsx"],"role":"financial"}
        ix = sources.build_source_index([material],"2026-06-30")
        self.assertEqual(set(ix.absence_evidence(["计入财务费用的利息支出","费用化利息"])),set(ix.coverage))
        self.assertIsNone(ix.absence_evidence(["销售费用"]))
        p=self.root/"unreadable"
        p.write_bytes(b"synthetic unreadable financial attachment")
        partial=sources.build_source_index([material,{"role":"audit","path":p}],"2026-06-30")
        self.assertIsNone(partial.absence_evidence(["折旧"]))

    def test_balanced_amount_must_have_a_matching_printed_candidate(self):
        sha="9"*64
        def src(lab,location,value):
            return {"material_sha256":sha,"scope":"consolidated","statement":"balance_sheet","unit":"CNY","period":{"end":"2033-03-31"},
                    "locator":location,"grade":"C","label":lab,"value":value}
        verified=[src("负债合计","p2r8","37.10"),src("所有者权益合计","p2r12","62.90")]
        asset=src("资产总计","p1r20",None)
        mirror=src("负债和所有者权益总计","p2r13",None)
        ix=sources.SourceIndex("2033-03-31")
        self.assertEqual(sources._corroborate_balances(ix,verified,[(asset,[])]),0)
        self.assertEqual(sources._corroborate_balances(ix,verified,[(asset,[("99.00",80.0)]*2)]),0)
        self.assertEqual(sources._corroborate_balances(ix,verified,[(asset,[("100.00",50)])]),0)
        yes=[(asset,[("100.00",50)]),(mirror,[("100.00",45),("100.00",40)])]
        self.assertEqual(sources._corroborate_balances(ix,verified,yes),1)
        result,=ix.lookup("consolidated","total_assets")
        self.assertEqual(result["verification"]["source_locators"],["p2r8","p2r12","p2r13"])

    def test_pdf_text_distinguishes_page_scope_and_current_column(self):
        ix = sources.SourceIndex("2033-03-31")
        text = "\n".join(("合并利润表","编制单位：合成甲公司    金额单位：元","项目    2033年1-3月    2032年1-3月",
                          "净利润     110.60         99.20","归属于母公司所有者的净利润     100.40        91.20"))
        summary = sources._index_pdf_text(ix,"f"*64,[text])
        self.assertEqual(summary["accepted"],2)
        hit,=ix.lookup("consolidated","net_profit")
        self.assertEqual((hit["page"],hit["row"],hit["value"],hit["grade"],hit["extraction"]),(1,4,"110.60","C","pdf_text"))
        self.assertTrue(ix.contains("99.20","CNY",2))

    def test_explicit_foreign_or_conflicting_currency_is_never_yuan(self):
        headers=("单位：万元、币种：美元","单位：万元；币种：人民币及美元","单位：万元 币种：人民币/USD",
                 "币种：未知外币；单位：万元","币种：人民币及里亚尔，单位：万元")
        for i,header in enumerate(headers):
            with self.subTest(header=header):
                data=workbook(self.root/f"foreign{i}",[["项目","2033年3月31日","2032年12月31日"],["资产总计","135万元",90]],units=header)
                ix=sources.build_source_index([data],"2033-03-31")
                self.assertFalse(ix.lookup("consolidated","total_assets"))
                self.assertFalse(ix.contains(135,"CNY_10K",0))
                native=sources.SourceIndex("2033-03-31")
                page="\n".join(("合并资产负债表","编制单位：合成甲公司    "+header,
                                "项目    2033年3月31日    2032年12月31日","资产总计    135    90"))
                sources._index_pdf_text(native,"f"*64,[page])
                self.assertFalse(native.lookup("consolidated","total_assets"))
                self.assertFalse(native.contains(135,"CNY_10K",0))
        self.assertEqual(sources.monetary_unit(["单位：万元","币种","人民币"]),"CNY_10K")
        self.assertEqual(sources.monetary_unit(["单位；元，币种；人民币"]),"CNY")
        self.assertIsNone(sources.monetary_unit(["单位：万元","币种","港元"]))

    def test_scan_needs_correct_case_hash_page_period_geometry_and_numeric_consensus(self):
        path=self.root/"input"
        path.write_bytes(b"%PDF-1.6 synthetic test stub")
        sha=hashlib.sha256(path.read_bytes()).hexdigest()
        actual=self.root/"chosen"
        f,data=receipt(actual/"source-evidence"/"case-a",sha)
        receipt(self.root/"env"/"source-evidence"/"case-b",sha,value="999.00")
        material={"path":path,"case_id":"case-a","home":actual,"sha256":sha,"role":"interimFinancial"}
        with patch.object(sources,"_pdf_pages",return_value=[""]),patch.dict(os.environ,{"BB_EVAL_HOME":str(self.root/"env")}):
            api=lambda m=material:sources.build_source_index([m],"2033-03-31")
            hit,=api().lookup("consolidated","total_assets")
            self.assertEqual((hit["extraction"],hit["grade"],hit["value"]),("ocr_consensus","C","125.00"))
            self.assertEqual(hit["receipt_sha256"],hashlib.sha256(f.read_bytes()).hexdigest())
            self.assertFalse(api({**material,"case_id":"case-b"}).lookup("consolidated","total_assets"))
            f.write_text(json.dumps({**data,"material_sha256":"a"*64}),encoding="utf-8")
            self.assertFalse(api().lookup("consolidated","total_assets"))
            f,data=receipt(f.parent,sha,cutoff="2033年6月30日")
            self.assertFalse(api().lookup("consolidated","total_assets"))
            f,data=receipt(f.parent,sha)
            data["rows"][0]["current_rect"][0]+=1
            f.write_text(json.dumps(data),encoding="utf-8")
            self.assertFalse(api().lookup("consolidated","total_assets"))
            f,data=receipt(f.parent,sha)
            data["rows"][0]["cell_current"][1]["text"]="126.00"
            f.write_text(json.dumps(data),encoding="utf-8")
            self.assertFalse(api().lookup("consolidated","total_assets"))


if __name__=="__main__":
    unittest.main()
