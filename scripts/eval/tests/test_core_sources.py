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
from scripts.eval.core import draft_core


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
                    if stored == "#REF!":
                        c.set("t","e")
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


def equity_workbook(path, *, balance_total=("#REF!","#REF!"), scope="合并", preparer="编制单位：合成甲公司",
                    units="金额单位：人民币元", period="2033年1-9月", label="所有者权益合计", second_closing=False,
                    caption="2033年1-9月", nested=False, closing=100, minority=20):
    base=workbook(path,[["项目","2033年9月30日","2032年9月30日"],["资产总计",150,140],
                        ["负债合计",50,60],["所有者权益合计",balance_total,80]])
    with zipfile.ZipFile(path) as old:
        parts={name:old.read(name) for name in old.namelist()}
    s=sources.S
    book=ET.fromstring(parts["xl/workbook.xml"])
    ET.SubElement(book.find(s+"sheets"),s+"sheet",{"name":"权益表",sources.R+"id":"s2"})
    rels=ET.fromstring(parts["xl/_rels/workbook.xml.rels"])
    ET.SubElement(rels,"Relationship",Id="s2",Target="worksheets/equity.xml")
    sheet=ET.Element(s+"worksheet")
    data=ET.SubElement(sheet,s+"sheetData")
    title=scope+"所有者权益变动表"
    values={1:{"A":title,"G":title},3:{"A":preparer,"D":caption,"F":units,"G":preparer,"J":caption,"L":units},
            4:{"A":"项目","B":period,"G":"项目","H":"上期金额"},
            5:{"B":"归属于母公司所有者权益","E":"少数股东权益","F":label,
               "H":"归属于母公司所有者权益","K":"少数股东权益","L":"所有者权益合计"},
            6:{"B":"股本","C":"资本公积","D":"小计","H":"股本","J":"小计"},
            8:{"A":"一、上年年末余额","D":1,"E":2,"F":3,"G":"一、上年年末余额","L":4},
            12:{"A":"四、本期期末余额","D":80,"E":minority,"F":closing,"G":"四、本期期末余额","J":500,"K":400,"L":900}}
    if second_closing:
        values[13]={"A":"本年年末余额","D":81,"E":20,"F":101}
    if nested:
        values[5].pop("F")
        values[6]["D"]="所有者权益合计"
    for row_no,row_values in sorted(values.items()):
        row=ET.SubElement(data,s+"row",r=str(row_no))
        for col,value in row_values.items():
            if value is None:
                continue
            c=ET.SubElement(row,s+"c",r=f"{col}{row_no}")
            if isinstance(value,str):
                c.set("t","inlineStr")
                ET.SubElement(ET.SubElement(c,s+"is"),s+"t").text=value
            else:
                ET.SubElement(c,s+"v").text=str(value)
    merges=ET.SubElement(sheet,s+"mergeCells")
    for span in ("A1:F1","G1:L1","B4:F4","H4:L4","B5:D5","H5:J5","E5:E6","F5:F6","K5:K6","L5:L6"):
        ET.SubElement(merges,s+"mergeCell",ref=span)
    parts.update({"xl/workbook.xml":ET.tostring(book),"xl/_rels/workbook.xml.rels":ET.tostring(rels),
                  "xl/worksheets/equity.xml":ET.tostring(sheet)})
    with zipfile.ZipFile(path,"w") as archive:
        for name,content in parts.items():
            archive.writestr(name,content)
    return {**base,"sha256":hashlib.sha256(path.read_bytes()).hexdigest()}


def word_report(path, *blocks, styles=None, amend=None):
    """Paragraph strings and table rows in native Word document order."""
    w = sources.W
    body = ET.Element(w + "body")

    def paragraph(parent, value):
        para = ET.SubElement(parent, w + "p")
        run = ET.SubElement(para, w + "r")
        if isinstance(value, tuple):
            value, properties = value
            props = ET.SubElement(run, w + "rPr")
            for name, setting in properties.items():
                ET.SubElement(props, w + name, {w + "val": setting} if setting is not None else {})
        ET.SubElement(run, w + "t").text = str(value)

    for block in blocks:
        if isinstance(block, (str, tuple)):
            paragraph(body, block)
            continue
        table = ET.SubElement(body, w + "tbl")
        for values in block:
            row = ET.SubElement(table, w + "tr")
            for value in values:
                paragraph(ET.SubElement(row, w + "tc"), value)
    document = ET.Element(w + "document")
    document.append(body)
    if amend:
        amend(body)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", ET.tostring(document, encoding="utf-8"))
        if styles is not None:
            archive.writestr("word/styles.xml", ET.tostring(styles, encoding="utf-8"))
    return {"role": "interimFinancial", "path": path, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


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

    def test_scoped_word_statement_columns_and_balance_continuation(self):
        declaration = "编制单位：合成甲有限公司　会合01表　金额单位：元"
        balance_columns = ["期初-合并", "期末-母公司", "期初-母公司", "期末-合并"]
        flow_columns = ["本期-合并", "上期-母公司", "上期-合并", "本期-母公司"]
        material = word_report(
            self.root / "financial", "资产负债表", "2033年6月30日", declaration,
            [["资产", *balance_columns], ["资产总计", 401, "205.30", 104, 765]],
            "", [["负债和所有者权益", *balance_columns], ["负债合计", 31, 32, 33, 34]],
            "利润表", "2033年1-6月", declaration,
            [["项目", *flow_columns], ["四、净利润（净亏损以负号填列）", 91, 28, 57, "(12.50)"]],
            "现金流量表", "2033年1月1日至2033年6月30日", declaration,
            [["项目", *flow_columns], ["经营活动产生的现金流量净额", 60, 41, 52, "—"]])
        ix = sources.build_source_index([material], "2033-06-30")
        for metric, statement, table, columns in (
                ("total_assets", "balance_sheet", 1, (("C", "205.30"), ("E", "765"))),
                ("total_liabilities", "balance_sheet", 2, (("C", "32"), ("E", "34"))),
                ("net_profit", "income_statement", 3, (("E", "-12.50"), ("B", "91"))),
                ("operating_cash_flow", "cash_flow", 4, (("E", "0"), ("B", "60")))):
            for scope, (col, value) in zip(("parent", "consolidated"), columns):
                with self.subTest(metric=metric, scope=scope):
                    found, = ix.lookup(scope, metric, statement=statement)
                    locator = f"table:{table}!{col}2"
                    bound = {"end": "2033-06-30"}
                    if statement != "balance_sheet":
                        bound["start"] = "2033-01-01"
                    self.assertEqual((found["value"], found["period"], found["locator"]), (value, bound, locator))
                    self.assertEqual((found["entity"], found["unit"], found["grade"]), ("合成甲有限公司", "CNY", "A"))
                    self.assertEqual(ix.by_locator(material["sha256"], locator), found)
        self.assertEqual(ix.coverage[material["sha256"]]["accepted"], 8)
        self.assertTrue(ix.contains(401, "CNY", 0))
        self.assertTrue(ix.contains(28, "CNY", 0))
        self.assertIsNone(ix.by_locator(material["sha256"], "table:1!B2"))
        self.assertFalse(sources.build_source_index([material], "2033-03-31").lookup("parent", "net_profit"))

    def test_scoped_word_statement_needs_local_unambiguous_metadata(self):
        declaration = "编制单位：合成甲有限公司"
        unit = "金额单位：万元"
        dated = "2033年1-6月"
        header = ["项目", "本期-合并", "本期-母公司", "上期-合并", "上期-母公司"]
        for caption, columns in [
            (["利润表", dated, unit], header),
            (["利润表", dated, declaration], header),
            (["利润表", declaration, unit], header),
            (["利润表", dated, declaration, unit, "币种：美元"], header),
            (["利润表", dated, declaration, unit, "单位：元"], header),
            (["利润表", dated, declaration, unit, "编制单位：合成乙有限公司"], header),
            (["利润表", "现金流量表", dated, declaration, unit], header),
            (["有关利润表的说明", dated, declaration, unit], header),
            (["利润表", dated, declaration, unit, "附注"], header),
            (["利润表", dated, "2032年1-6月", declaration, unit], header),
            (["利润表", "2033年4-6月", declaration, unit], header),
            (["利润表", "2033年1-6月和2032年1-6月", declaration, unit], header),
            (["利润表", "2033年6月30日", declaration, unit], header),
            (["利润表", dated, declaration, unit], ["项目", "期末-合并", "期末-母公司"]),
            (["利润表", dated, declaration, unit], ["项目", "本期-合并", "合并-本期", "上期-合并"]),
            (["利润表", dated, declaration, unit], ["项目", "本期-合并/母公司", "上期-合并"])]:
            with self.subTest(caption=caption, columns=columns):
                row = ["净利润", *range(11, 11 + len(columns) - 1)]
                material = word_report(self.root / "ambiguous", *caption, [columns, row])
                ix = sources.build_source_index([material], "2033-06-30")
                self.assertFalse(ix.lookup("consolidated", "net_profit"))
                self.assertFalse(ix.lookup("parent", "net_profit"))

    def test_scoped_word_rejects_mixed_units_and_preparers_in_one_paragraph(self):
        declarations = [
            "编制单位：合成甲有限公司　单位：万元／亿元",
            "编制单位：合成甲有限公司　单位：人民币万元及人民币元",
            "编制单位：合成甲有限公司　单位：万元亿元",
            "编制单位：合成甲有限公司　单位：元、金额单位：待定",
            "编制单位：合成甲有限公司编制单位：合成乙有限公司　单位：元",
            "编制单位：合成甲有限公司；编报单位：合成乙有限公司　单位：元",
            "编制单位：合成甲有限公司、合成乙有限公司　单位：元",
            "编制单位：合成甲有限公司/合成乙有限公司　单位：元",
            "编制单位：合成甲有限公司合成乙有限公司　单位：元",
        ]
        for line in declarations:
            with self.subTest(line=line):
                material = word_report(self.root / "ambiguous-line", "利润表", "2033年1-6月", line,
                                       [["项目", "本期-母公司", "本期-合并"], ["净利润", "52", "71"]])
                ix = sources.build_source_index([material], "2033-06-30")
                self.assertEqual(ix.coverage[material["sha256"]]["accepted"], 0)
                self.assertFalse(ix.lookup("consolidated", "net_profit"))
                self.assertFalse(ix.lookup("parent", "net_profit"))
                for unit in sources.MONEY:
                    self.assertFalse(ix.contains(52, unit, 2))
        material = word_report(self.root / "clear-line", "利润表", "2033年1-6月",
                               "编制单位：合成甲（集团）有限公司；币种：人民币，金额单位：万元",
                               [["项目", "本期-合并", "本期-母公司"], ["净利润", "52", "71"]])
        ix = sources.build_source_index([material], "2033-06-30")
        found, = ix.lookup("consolidated", "net_profit")
        self.assertEqual((found["entity"], found["unit"], found["value"]), ("合成甲(集团)有限公司", "CNY_10K", "52"))

    def test_scoped_word_uses_visible_headings_labels_and_amounts_at_native_addresses(self):
        w = sources.W
        styles = ET.Element(w + "styles")
        base = ET.SubElement(styles, w + "style", {w + "type": "character", w + "styleId": "Hide"})
        ET.SubElement(ET.SubElement(base, w + "rPr"), w + "vanish")
        derived = ET.SubElement(styles, w + "style", {w + "type": "character", w + "styleId": "Derived"})
        ET.SubElement(derived, w + "basedOn", {w + "val": "Hide"})
        hidden = {"vanish": None}
        inherited = {"rStyle": "Derived"}
        visible = {"rStyle": "Derived", "vanish": "0"}
        columns = ["项目", "本期-母公司", "本期-合并"]
        declaration = "编制单位：合成甲有限公司　单位：元"
        material = word_report(
            self.root / "display", "利润表", "2033年1-6月", declaration,
            [columns, [("其他", hidden), ("111", hidden), ("112", hidden)],
             ["净利润", ("55", hidden), ("71", visible)], ["营业收入", ("66", inherited), 18],
             [("利润总额", inherited), 33, 34]],
            ("现金流量表", inherited), "2033年1-6月", declaration,
            [columns, ["经营活动产生的现金流量净额", 21, 22]], styles=styles)
        ix = sources.build_source_index([material], "2033-06-30")
        self.assertFalse(ix.lookup("parent", "net_profit"))
        self.assertFalse(ix.lookup("parent", "operating_revenue"))
        self.assertFalse(ix.lookup("consolidated", "total_profit"))
        self.assertFalse(ix.lookup("consolidated", "operating_cash_flow"))
        for value in (55, 66, 111, 112):
            self.assertFalse(ix.contains(value, "CNY", 0))
        found, = ix.lookup("consolidated", "net_profit")
        self.assertEqual((found["locator"], found["value"]), ("table:1!C3", "71"))
        self.assertIsNone(ix.by_locator(material["sha256"], "table:1!B3"))
        self.assertEqual(ix.coverage[material["sha256"]]["accepted"], 2)

    def test_scoped_word_accepted_revisions_and_alternates_keep_original_grid(self):
        w = sources.W
        mc = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"

        def revisions(body):
            first, table = body.findall(w + "tbl")
            body.remove(first)
            removed = ET.Element(w + "del")
            removed.append(first)
            body.insert(0, removed)
            header, old, net, revenue = table.findall(w + "tr")
            ET.SubElement(ET.SubElement(old, w + "trPr"), w + "del")
            parent_cell = net.findall(w + "tc")[1]
            ET.SubElement(ET.SubElement(parent_cell, w + "tcPr"), w + "cellDel")
            for cell, prefix in zip(revenue.findall(w + "tc")[1:], ("known", "unknown")):
                para = cell.find(w + "p")
                para.remove(para.find(w + "r"))
                branches = ET.SubElement(para, mc + "AlternateContent")
                for tag, amount in (("Choice", "55"), ("Fallback", "85")):
                    node = ET.SubElement(branches, mc + tag)
                    if tag == "Choice":
                        node.set("Requires", prefix)
                        node.set("xmlns:" + prefix, w[1:-1] if prefix == "known" else "urn:unsupported")
                    ET.SubElement(ET.SubElement(node, w + "r"), w + "t").text = amount

        material = word_report(
            self.root / "current", [["旧表"]], "利润表", "2033年1-6月", "编制单位：合成甲有限公司　单位：元",
            [["项目", "本期-母公司", "本期-合并"], ["利润总额", 909, 919], ["净利润", 808, 71],
             ["营业收入", "", ""]], amend=revisions)
        ix = sources.build_source_index([material], "2033-06-30")
        for scope in ("parent", "consolidated"):
            self.assertFalse(ix.lookup(scope, "total_profit"))
        self.assertFalse(ix.lookup("parent", "net_profit"))
        retained, = ix.lookup("consolidated", "net_profit")
        self.assertEqual((retained["locator"], retained["value"]), ("table:2!C3", "71"))
        for scope, col, value in (("parent", "B", "55"), ("consolidated", "C", "85")):
            hit, = ix.lookup(scope, "operating_revenue")
            self.assertEqual((hit["locator"], hit["value"]), (f"table:2!{col}4", value))
            self.assertEqual(ix.by_locator(material["sha256"], hit["locator"]), hit)
        for obsolete in (909, 919, 808, 5585):
            self.assertFalse(ix.contains(obsolete, "CNY", 2))

    def test_scoped_word_placeholder_preparers_and_real_organization_names(self):
        for name in ("", "无", "（无）", "暂无", "未提供", "未填写", "不适用", "待补充", "NULL", "N.A.", "N/A", "——", "___", "0"):
            with self.subTest(name=name):
                material = word_report(self.root / "missing-preparer", "利润表", "2033年1-6月", f"编制单位：{name} 单位：元",
                                       [["项目", "本期-母公司", "本期-合并"], ["净利润", 11, 12]])
                ix = sources.build_source_index([material], "2033-06-30")
                self.assertEqual(ix.coverage[material["sha256"]]["accepted"], 0)
        for legal in ("无锡合成甲有限公司", "合成甲基金（有限合伙）", "合成甲银行", "合成甲事业发展中心"):
            with self.subTest(legal=legal):
                material = word_report(self.root / "preparer", "利润表", "2033年1-6月", f"编制单位：{legal} 单位：元",
                                       [["项目", "本期-母公司", "本期-合并"], ["净利润", 11, 12]])
                hit, = sources.build_source_index([material], "2033-06-30").lookup("parent", "net_profit")
                self.assertEqual(hit["entity"], sources.compact(legal))

    def test_scoped_word_repeated_headers_rebind_the_following_rows(self):
        first = ["项目", "本期-母公司", "上期-合并", "本期-合并"]
        second = ["项目", "本期-合并", "本期-母公司", "上期-合并"]
        material = word_report(
            self.root / "repeat", "利润表", "2033年1-6月", "编制单位：合成甲有限公司　单位：元",
            [first, ["营业收入", 10, 11, 12], first, ["利润总额", 20, 21, 22], second,
             ["净利润", 41, 42, 43], ["项目", "本期", "上期", "未标口径"], ["财务费用", 80, 81, 82],
             second, ["营业成本", 51, 52, 53]])
        ix = sources.build_source_index([material], "2033-06-30")
        for metric, parent, consolidated in (("operating_revenue", ("B2", "10"), ("D2", "12")),
                                               ("total_profit", ("B4", "20"), ("D4", "22")),
                                               ("net_profit", ("C6", "42"), ("B6", "41")),
                                               ("operating_cost", ("C10", "52"), ("B10", "51"))):
            for scope, (cell, value) in (("parent", parent), ("consolidated", consolidated)):
                found, = ix.lookup(scope, metric)
                self.assertEqual((found["cell"], found["value"]), (cell, value))
        self.assertFalse(ix.lookup("parent", "finance_expenses"))
        self.assertFalse(ix.lookup("consolidated", "finance_expenses"))

    def test_scoped_word_balance_context_ends_before_notes_and_unrelated_tables(self):
        headers = ["期末-母公司", "期末-合并", "期初-母公司", "期初-合并"]
        assets = [["资产", *headers], ["资产总计", 11, 12, 13, 14]]
        liabilities = [["负债和所有者权益", *headers], ["负债合计", 51, 52, 53, 54]]
        for intervening in (["附注"], [[["项目", *headers], ["其中：其他", 1, 2, 3, 4]]]):
            with self.subTest(intervening=intervening):
                material = word_report(self.root / "notes", "资产负债表", "2033年6月30日",
                                       "编制单位：合成甲有限公司", "单位：万元", assets, *intervening, liabilities)
                ix = sources.build_source_index([material], "2033-06-30")
                self.assertEqual(ix.lookup("parent", "total_assets")[0]["value"], "11")
                self.assertFalse(ix.lookup("parent", "total_liabilities"))
                self.assertFalse(ix.lookup("consolidated", "total_liabilities"))

    def test_scoped_word_blank_current_and_ordinary_dated_table(self):
        material = word_report(
            self.root / "both", "利润表", "2033年1-6月", "编制单位：合成甲有限公司", "单位：元",
            [["项目", "合并-本期", "本期-母公司", "上期-母公司"], ["净利润", "85", "", "53"]],
            [["合并财务报表附注"], ["编制单位：合成乙有限公司", "金额单位：万元"],
             ["项目", "2033年6月30日", "2032年12月31日"], ["利息支出", "27", "16"]])
        ix = sources.build_source_index([material], "2033-06-30")
        self.assertFalse(ix.lookup("parent", "net_profit"))
        self.assertTrue(ix.contains(53, "CNY", 0))
        found, = ix.lookup("consolidated", "net_profit")
        self.assertEqual((found["value"], found["locator"]), ("85", "table:1!B2"))
        ordinary, = ix.lookup("consolidated", "利息支出", statement="notes")
        self.assertEqual((ordinary["value"], ordinary["unit"], ordinary["locator"]), ("27", "CNY_10K", "table:2!B4"))

    def test_equity_changes_current_panel_and_main_error(self):
        m=equity_workbook(self.root/"current")
        ix=sources.build_source_index([m],"2033-09-30")
        hit,=ix.lookup("consolidated","net_assets",statement="balance_sheet")
        self.assertEqual((hit["locator"],hit["value"],hit["statement"],hit["period"]),
                         ("权益表!F12","100","equity_changes",{"end":"2033-09-30"}))
        proof=hit["verification"]
        self.assertEqual((proof["period_header"],proof["equity_header"],proof["closing_label"]),("B4","F5","A12"))
        self.assertEqual([(i["cell"],i["excel_error"]) for i in proof["balance_sheet_errors"]],[("B6","#REF!")])
        self.assertEqual({q["method"]:q["raw_equal"] for q in proof["independent_checks"]},
                         {"assets_less_liabilities":True,"owners_plus_minority":True})
        self.assertIsNone(ix.by_locator(m["sha256"],"权益表!L12"))
        self.assertIsNone(ix.by_locator(m["sha256"],"权益表!F8"))

    def test_equity_changes_scope_period_units_and_owner_subtotal(self):
        for options in ({"scope":""},{"preparer":None},{"units":None},{"period":"上期金额"},{"nested":True},
                        {"period":"本期金额","caption":None},
                        {"period":"2032年1-9月"},{"units":"单位：万元、币种：美元"},{"label":"归属于母公司所有者权益合计"}):
            with self.subTest(**options):
                m=equity_workbook(self.root/"bad",**options)
                self.assertEqual(sources.build_source_index([m],"2033-09-30").lookup("consolidated","net_assets"),[])
        m=equity_workbook(self.root/"parent",scope="母公司",period="本期金额")
        ix=sources.build_source_index([m],"2033-09-30")
        self.assertEqual(ix.lookup("consolidated","net_assets"),[])
        hit,=ix.lookup("parent","net_assets",statement="balance_sheet")
        self.assertEqual((hit["value"],hit["scope"]),("100","parent"))

    def test_equity_total_repeated_in_gold_requires_consistent_independent_checks(self):
        metric=next(m for m in draft_core.read_json(draft_core.CATALOG)["metrics"] if m["key"]=="consolidated.net_assets")
        for closing,minority,want in [(110,20,"unresolved"),(100,30,"unresolved"),(100,20,"verified")]:
            with self.subTest(closing=closing,minority=minority):
                material=equity_workbook(self.root/"equity-cross-check",closing=closing,minority=minority)
                index=sources.build_source_index([material],"2033-09-30")
                number={"status":"value","value":str(closing),"unit":"CNY","decimal_places":2}
                row=draft_core.build_metric(index,{},{"tables":[{}]},metric,[{"gold_number":number}],[{"number":number}])
                self.assertEqual(row["verification_status"],want)
                candidate,=row["source_candidates"][metric["key"]]
                checks=candidate["verification"]["independent_checks"]
                self.assertEqual(len(checks),2)
                if want=="unresolved":
                    self.assertIn("勾稽",row["reason"])
                    self.assertNotIn("expected",row)
                    self.assertTrue(any(check["cny_cent_equal"] is False for check in checks))

    def test_equity_changes_conflicting_sources_and_ambiguous_closing_rows(self):
        m=equity_workbook(self.root/"conflict",balance_total=99,second_closing=True)
        ix=sources.build_source_index([m],"2033-09-30")
        rows=ix.lookup("consolidated","net_assets",statement="资产负债表")
        self.assertEqual({(r["locator"],r["value"],r["grade"]) for r in rows},
                         {("样表!B6","99","B"),("权益表!F12","100","B"),("权益表!F13","101","B")})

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
