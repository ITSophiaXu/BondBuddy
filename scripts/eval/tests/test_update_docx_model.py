import hashlib
import tempfile
import unittest
from pathlib import Path

from lxml import etree

from scripts.eval.fixtures.synthetic import make_fixture as fixture
from scripts.eval.scorers.update.docx_model import read_docx
from scripts.eval.scorers.update import align


W = fixture.W
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
word = fixture.word


def document():
    doc = etree.Element(f"{{{W}}}document", nsmap={"w": W, "r": fixture.R, "mc": MC,
                                                 "wps": "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"})
    return doc, word("body", doc)


def write_document(path, doc, *, links=(), extras=None):
    parts = {
        "[Content_Types].xml": fixture.content_types({"word/document.xml": fixture.DOC + ".document.main+xml"}),
        "_rels/.rels": fixture.relationships([("rMain", "officeDocument", "word/document.xml")]),
        "word/_rels/document.xml.rels": fixture.relationships([("rStyles", "styles", "styles.xml"), *links]),
        "word/styles.xml": fixture.styles(),
        "word/document.xml": fixture.xml(doc),
    }
    parts.update({name: fixture.xml(root) for name, root in (extras or {}).items()})
    path.write_bytes(fixture.package(parts))
    return path


def cell(row, value, *, span=1, vmerge=None):
    tc = word("tc", row)
    pr = word("tcPr", tc)
    if span > 1:
        word("gridSpan", pr, val=span)
    if vmerge is not None:
        word("vMerge", pr, **({"val": vmerge} if vmerge else {}))
    fixture.paragraph(tc, value)
    return tc


class DocumentModelTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_period_group_keeps_currency_and_share_subcolumns_separate(self):
        def model(headers, units, suffix):
            doc, body = document()
            fixture.paragraph(body, "第一节 财务信息", "Heading1")
            fixture.paragraph(body, "合并负债构成")
            fixture.paragraph(body, "单位：" + units)
            table = word("tbl", body)
            grid = word("tblGrid", table)
            for width in (3200, 1700, 1700):
                word("gridCol", grid, w=width)
            top = word("tr", table)
            cell(top, "项目", vmerge="restart")
            cell(top, "2026年6月末", span=2)
            sub = word("tr", table)
            cell(sub, "", vmerge="")
            data = word("tr", table)
            cell(data, "递延收益")
            for label, value in headers:
                cell(sub, label)
                cell(data, value)
            return read_docx(write_document(self.root / (suffix + ".docx"), doc))

        period = {"end": "2026-06-30"}
        args = {"labels": ["递延收益"], "period": period, "scope": "consolidated"}
        for i, (amount, share, units, expected_unit) in enumerate((
                ("金额（万元）", "占比（%）", "万元、%", "CNY_10K"),
                ("金额", "占比", "万元、%", "CNY_10K"),
                ("金额", "占营业收入的比例", "万元、%", "CNY_10K"),
                ("金额", "占营业收入比重（%）", "万元、%", "CNY_10K"),
                ("金额", "占比", "亿元、万元、%", None))):
            with self.subTest(units=units, header=amount):
                headers = [(amount, "11.00"), (share, "2.50")]
                left = model(headers, units, "left" + str(i))
                right = model(list(reversed(headers)), units, "right" + str(i))
                hits = align.find_metric_positions(left, **args)
                self.assertEqual([(h["number"]["raw"], h["number"].get("unit")) for h in hits],
                                 [("11.00", expected_unit)])
                explicit = align.find_metric_positions(left, unit="CNY", **args)
                self.assertEqual([h["number"].get("unit") for h in explicit], [expected_unit])
                self.assertEqual([h["number"]["raw"] for h in align.find_metric_positions(left, unit="PERCENT", **args)],
                                 ["2.50"])
                replay = align.find_metric_positions(right, anchor=hits[0]["anchor"], **args)
                self.assertEqual([h["number"]["raw"] for h in replay], ["11.00"])
                rows = align.compare_documents(left, right, target={"stock": period["end"]})["observations"]
                numbers = [r for r in rows if r["kind"] == "table_cell" and r["anchor"]["row_label"] == "递延收益"]
                self.assertEqual([(r["new"]["value"], r["new"].get("unit"), r["actual"]) for r in numbers],
                                 [("11.00", expected_unit, "unchanged"), ("2.50", "PERCENT", "unchanged")])

    def test_canonical_pair_has_stable_locations_and_logical_period_columns(self):
        files = fixture.make_fixture(self.root)
        for name, end in [("historical.docx", "2025-12-31"), ("gold.docx", "2026-06-30")]:
            with self.subTest(name=name):
                path = files[name]
                digest = hashlib.sha256(path.read_bytes()).digest()
                model = read_docx(path)
                self.assertEqual(model, read_docx(str(path)))
                self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), digest)
                self.assertEqual(len(model["tables"]), 8)
                self.assertEqual([h["level"] for h in model["headings"]], [0, 0, 0])
                self.assertEqual(model["headings"][2]["section"], ["财务会计信息"])
                self.assertEqual(len(model["formula_notes"]), 5)
                self.assertTrue(all(f["label"] and "=" in f["text"] and f["expression"] for f in model["formula_notes"]))
                self.assertEqual(model["sections"][0]["format"]["page_width_twip"], 11906)
                self.assertTrue(model["sections"][0]["format"]["has_footer"])
                self.assertEqual([p["text"] for p in model["paragraphs"] if p["story"] == "footer:1:default"],
                                 ["合成募集说明书"])
                table = model["tables"][1]
                self.assertEqual(table["unit"], "CNY_10K")
                self.assertEqual(table["columns"][-1]["period"], {"end": end})
                self.assertTrue(table["rows"][0]["is_header"])
                data = table["rows"][1]
                self.assertEqual(data["label"], "资产总计")
                self.assertFalse(data["is_header"])
                self.assertEqual([(c["col_start"], c["col_span"]) for c in data["cells"]],
                                 [(0, 1), (1, 1), (2, 1), (3, 1)])
                self.assertEqual(data["cells"][3]["unit"], "CNY_10K")
                self.assertEqual(data["cells"][3]["format"]["align"], "right")
                self.assertEqual(data["cells"][3]["locator"], {"part": "word/document.xml", "table": 1, "row": 1, "cell": 3})
                self.assertFalse(any(p["text"] == "资产总计" for p in model["paragraphs"]))
                self.assertEqual(table["locator"]["part"], "word/document.xml")
                self.assertIn("发行人", model["glossary_terms"])
                orders = [b["order"] for b in model["paragraphs"] + model["tables"] + model["sections"]]
                self.assertEqual(len(orders), len(set(orders)))

    def test_multilevel_headers_and_vertical_owners(self):
        doc, body = document()
        fixture.paragraph(body, "第一节 报表", "Heading1")
        fixture.paragraph(body, "合并余额表（单位：万元）")
        table = word("tbl", body)
        grid = word("tblGrid", table)
        for width in (3200, 1900, 1700):
            word("gridCol", grid, w=width)
        first = word("tr", table)
        cell(first, "项目", vmerge="restart")
        cell(first, "合并金额", span=2)
        second = word("tr", table)
        cell(second, "", vmerge="")
        cell(second, "2025年末")
        cell(second, "2026年6月末")
        third = word("tr", table)
        cell(third, "资产总计", vmerge="restart")
        cell(third, "1.00")
        cell(third, "2.00")
        fourth = word("tr", table)
        cell(fourth, "", vmerge="")
        cell(fourth, "3.00")
        cell(fourth, "4.00")
        fifth = word("tr", table)
        props = word("trPr", fifth)
        word("gridBefore", props, val=1)
        cell(fifth, "5.00")
        cell(fifth, "6.00")
        model = read_docx(write_document(self.root/"merged.docx", doc))
        actual = model["tables"][0]
        self.assertEqual([r["is_header"] for r in actual["rows"]], [True, True, False, False, False])
        self.assertEqual([col["width_twip"] for col in actual["columns"]], [3200, 1900, 1700])
        self.assertEqual(actual["columns"][2]["header_parts"], ["合并金额", "2026年6月末"])
        self.assertEqual(actual["columns"][2]["period"], {"end": "2026-06-30"})
        self.assertEqual(actual["rows"][0]["cells"][1]["col_span"], 2)
        self.assertEqual(actual["rows"][0]["cells"][0]["row_span"], 2)
        self.assertEqual(len(actual["rows"][1]["cells"]), 2)
        self.assertEqual(actual["rows"][2]["cells"][0]["row_span"], 2)
        self.assertEqual(actual["rows"][3]["label"], "资产总计")
        self.assertEqual(actual["rows"][4]["label"], "")
        self.assertEqual([c["col_start"] for c in actual["rows"][4]["cells"]], [1, 2])

    def test_revisions_alternate_textbox_and_related_stories_have_no_double_count(self):
        doc, body = document()
        removed = word("del", body)
        fixture.paragraph(removed, "整段已删除")
        p = fixture.paragraph(body, "当前")
        word("t", word("r", word("ins", p))).text = "新增"
        word("delText", word("r", word("del", p))).text = "旧文"
        word("t", word("r", word("moveFrom", p))).text = "删除移动"
        word("t", word("r", word("moveTo", p))).text = "移动"
        alternate = etree.SubElement(word("r", p), f"{{{MC}}}AlternateContent")
        for variant, value in [("Choice", "框中内容"), ("Fallback", "不应重复的兼容副本")]:
            branch = etree.SubElement(alternate, f"{{{MC}}}{variant}")
            if variant == "Choice":
                branch.set("Requires", "wps")
            fixture.paragraph(word("txbxContent", word("pict", branch)), value)
        word("footnoteReference", word("r", p), id=42)
        sect = word("sectPr", body)
        reference = word("headerReference", sect, type="default")
        reference.set(f"{{{fixture.R}}}id", "rHdr")
        header = etree.Element(f"{{{W}}}hdr")
        fixture.paragraph(header, "运行页眉")
        notes = etree.Element(f"{{{W}}}footnotes")
        fixture.paragraph(word("footnote", notes, id=42), "脚注独立内容")
        fixture.paragraph(word("footnote", notes, id=-1, type="separator"), "占位分隔符")
        fixture.paragraph(word("footnote", notes, id=43), "脱离引用内容")
        path = write_document(self.root/"stories.docx", doc,
                              links=[("rHdr", "header", "renamed-header.xml"), ("rFeet", "footnotes", "footnotes.xml")],
                              extras={"word/renamed-header.xml": header, "word/footnotes.xml": notes})
        m = read_docx(path)
        self.assertEqual({p["story"]: p["text"] for p in m["paragraphs"]}, {
            "body": "当前新增移动", "body/textbox:1": "框中内容", "header:1:default": "运行页眉", "footnote:1": "脚注独立内容"})
        self.assertEqual(len(m["paragraphs"]), 4)
        body_p = next(p for p in m["paragraphs"] if p["story"] == "body")
        self.assertEqual(body_p["locator"], {"part": "word/document.xml", "paragraph": 1})
        self.assertEqual(body_p["ordinal"], 1)

    def test_glossary_without_header_retains_conflicts(self):
        doc, body = document()
        fixture.paragraph(body, "第一节 释义", "Heading1")
        fixture.table(body, [("报告期", "指", "2025年度"), ("最近一期末", "指", "2026年6月末"),
                             ("最近一期末", "是", "2025年12月末"), ("发行人、公司", "指", "合成甲方")], [2000, 500, 3000])
        m = read_docx(write_document(self.root/"glossary.docx", doc))
        self.assertEqual(m["glossary_terms"], {"报告期": "2025年度", "发行人": "合成甲方", "公司": "合成甲方"})
        self.assertEqual(m["glossary_conflicts"], {"最近一期末": ["2026年6月末", "2025年12月末"]})

    def test_accepts_paragraph_mark_deletion_and_row_and_cell_revisions(self):
        doc, body = document()
        p = fixture.paragraph(body, "仍须保留的上段")
        word("del", word("rPr", p.find(f"{{{W}}}pPr")))
        fixture.paragraph(body, "续写下段")
        tbl = word("tbl", body)
        # A content control is a legal wrapper for table rows.
        rows = word("sdtContent", word("sdt", tbl))
        old_row = word("tr", rows)
        word("del", word("trPr", old_row))
        cell(old_row, "整行历史值")
        active = word("tr", rows)
        cell(active, "保留单元格")
        deleted = cell(active, "已删除单元格")
        word("cellDel", deleted.find(f"{{{W}}}tcPr"))
        row = read_docx(write_document(self.root/"revisions.docx", doc))
        self.assertEqual([p["text"] for p in row["paragraphs"]], ["仍须保留的上段续写下段"])
        self.assertEqual(len(row["tables"]), 1)
        grid = row["tables"][0]["rows"]
        self.assertEqual(len(grid), 1)
        self.assertEqual([c["text"] for c in grid[0]["cells"]], ["保留单元格"])
        self.assertEqual(grid[0]["cells"][0]["locator"]["row"], 1)

    def test_separate_unit_caption_and_explicit_mixed_period_header(self):
        doc, body = document()
        fixture.paragraph(body, "母公司主要财务指标")
        fixture.paragraph(body, "单位：万元")
        fixture.table(body, [("项目", "2026年1-6月/6月末"), ("指标甲", "1.25")], [2700, 1700])
        tbl = body.find(f"{{{W}}}tbl")
        tbl.remove(tbl.find(f"{{{W}}}tblGrid"))
        m = read_docx(write_document(self.root/"caption.docx", doc))
        table = m["tables"][0]
        self.assertEqual(table["title"], "母公司主要财务指标")
        self.assertEqual(table["caption"], "单位：万元")
        self.assertEqual(table["unit"], "CNY_10K")
        column = table["columns"][1]
        self.assertEqual(column["periods"], [{"start": "2026-01-01", "end": "2026-06-30"}, {"end": "2026-06-30"}])
        self.assertEqual(column["period"], column["periods"][0])
        self.assertEqual(column["width_twip"], 1700)

    def test_toc_entry_and_bare_formula_are_distinct_from_headings(self):
        doc, body = document()
        toc = word("p", body)
        field = word("fldSimple", toc, instr='TOC \\o "1-3"')
        word("t", word("r", field)).text = "第一节 经营概况"
        word("tab", word("r", field))
        word("t", word("r", field)).text = "3"
        fixture.paragraph(body, "第一节 经营概况", "Heading1")
        fixture.paragraph(body, "资产负债率＝总负债/总资产")
        fixture.paragraph(body, "注：速动比率=以未列示的调整数计算")
        m = read_docx(write_document(self.root/"notes.docx", doc))
        self.assertEqual([t["text"] for t in m["toc"]], ["第一节 经营概况"])
        self.assertEqual([h["text"] for h in m["headings"]], ["第一节 经营概况"])
        self.assertEqual([r["expression"] for r in m["formula_notes"]], ["总负债/总资产", "以未列示的调整数计算"])

    def test_sections_bind_preceding_blocks_and_shared_footer_once(self):
        doc, body = document()
        p = fixture.paragraph(body, "第一版心")
        first = word("sectPr", p.find(f"{{{W}}}pPr"))
        fixture.paragraph(body, "第二版心")
        last = word("sectPr", body)
        for sect, width in [(first, 12000), (last, 15000)]:
            word("pgSz", sect, w=width, h=16838)
            word("pgMar", sect, left=1000, right=1000)
            word("footerReference", sect, type="default").set(f"{{{fixture.R}}}id", "rFooter")
        footer = etree.Element(f"{{{W}}}ftr")
        fixture.paragraph(footer, "各节共享页脚")
        m = read_docx(write_document(self.root/"sections.docx", doc, links=[("rFooter", "footer", "footer1.xml")],
                                     extras={"word/footer1.xml": footer}))
        self.assertEqual([s["ordinal"] for s in m["sections"]], [1, 2])
        self.assertEqual([s["format"]["body_width_twip"] for s in m["sections"]], [10000, 13000])
        self.assertEqual([p["text"] for p in m["paragraphs"]].count("各节共享页脚"), 1)


if __name__ == "__main__":
    unittest.main()
