import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from lxml import etree

from scripts.eval.scorers.update import align, docx_model
from scripts.eval.tests.test_update_docx_model import MC, W, document, fixture, word, write_document
from scripts.eval.tests.test_update_sections import manuscript


def key(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def model(path, *, lines=(), rows=(), stories=False):
    doc, body = document()
    fixture.paragraph(body, "第一章 发行资料", "Heading1")
    for line in lines:
        fixture.paragraph(body, line)
    if rows:
        fixture.paragraph(body, "任职登记表")
        fixture.table(body, rows, [1800] * len(rows[0]))
        table = body.findall(f"{{{W}}}tbl")[-1]
        first = table.find(f"{{{W}}}tr")
        first.insert(0, etree.Element(f"{{{W}}}trPr"))
        word("tblHeader", first[0])
    links, extras = [], {}
    if stories:
        cell = first.getnext().findall(f"{{{W}}}tc")[-1]
        fixture.paragraph(cell, "第二行\u3000甲")
        nested=word("sdtContent", word("sdt", cell))
        fixture.table(nested, [["嵌套表原件"]], [1200])
        p = fixture.paragraph(body, "现行文字")
        word("t", word("r", word("ins", p))).text = "已接受"
        word("delText", word("r", word("del", p))).text = "已撤下"
        alt=etree.SubElement(word("r",p),f"{{{MC}}}AlternateContent")
        for variant,txt in (("Choice","文本框"),("Fallback","备用副本")):
            branch=etree.SubElement(alt,f"{{{MC}}}{variant}")
            if variant=="Choice": branch.set("Requires","wps")
            fixture.paragraph(word("txbxContent",word("pict",branch)),txt)
        word("footnoteReference",word("r",p),id=7)
        footer_section=word("sectPr",body)
        for typ,tag,txt in (("header","hdr","页眉原文"),("footer","ftr","页脚原文")):
            word(typ+"Reference",footer_section,type="default").set(f"{{{fixture.R}}}id",typ)
            part=etree.Element(f"{{{W}}}"+tag)
            fixture.paragraph(part,txt)
            links.append((typ,typ,typ+".xml"))
            extras["word/"+typ+".xml"]=part
        notes=etree.Element(f"{{{W}}}footnotes")
        fixture.paragraph(word("footnote",notes,id=7),"脚注原文")
        links.append(("note","footnotes","footnotes.xml"))
        extras["word/footnotes.xml"]=notes
    return docx_model.read_docx(write_document(path,doc,links=links,extras=extras))


def physical_text(doc):
    cells=(c for t in doc["tables"] for r in t["rows"] for c in r["cells"])
    return {key(b["locator"]):b["text"] for b in [*doc["paragraphs"],*cells] if b["text"].strip()}


def compare(old,new):
    return align.compare_documents(old,new,target={})["text_blocks"]


class OriginalTextAuditTest(unittest.TestCase):
    def setUp(self):
        work=tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root=Path(work.name)

    def test_self_compare_exposes_every_accepted_raw_block_and_real_locator_once(self):
        doc=model(self.root/"sample.docx",lines=["王甲","金额 １，０００.００ 万元。","复核人"],
                  rows=[["姓名","职责"],["王甲","原始单元内容"]],stories=True)
        result=compare(doc,doc)
        self.assertTrue(all(set(r)=={"anchor","old","new","old_locator","new_locator","context","old_context","new_context"} for r in result))
        present=physical_text(doc)
        self.assertEqual(len(result),len(present))
        self.assertEqual({key(r["old_locator"]):r["old"] for r in result},present)
        self.assertEqual({key(r["new_locator"]):r["new"] for r in result},present)
        self.assertEqual(len({key(r["anchor"]) for r in result}),len(result))
        self.assertTrue(all(isinstance(r["context"],str) for r in result))
        strings=[r["new"] for r in result]
        for raw in ("金额 １，０００.００ 万元。","第一章 发行资料","页眉原文","页脚原文",
                    "现行文字已接受","脚注原文","文本框","嵌套表原件","原始单元内容\n第二行\u3000甲"):
            self.assertIn(raw,strings)
        self.assertFalse(any(s in raw for raw in strings for s in ("备用副本","已撤下")))

    def test_one_short_replacement_uses_its_neighboring_role_and_historical_anchor(self):
        before=manuscript([("签署信息",["法定代表人","张甲","声明结束"] )])
        after=manuscript([("签署信息",["前置说明","法定代表人","王乙","声明结束"])])
        same=next(r for r in compare(before,before) if r["old"]=="张甲")
        changed=next(r for r in compare(before,after) if r["old"]=="张甲")
        self.assertEqual(changed["new"],"王乙")
        self.assertEqual(changed["anchor"],same["anchor"])
        self.assertIn("法定代表人",changed["context"])
        self.assertNotEqual(changed["old_locator"],changed["new_locator"])

    def test_changed_first_column_name_keeps_role_after_both_axes_move(self):
        old=model(self.root/"before.docx",rows=[["姓名","岗位","主要职责"],["陈甲","负责人","审批文件"],["钟乙","经办人","登记文件"]])
        new=model(self.root/"after.docx",rows=[["岗位","主要职责","姓名"],["经办人","登记文件","钟乙"],["负责人","审批文件","薛丙"]])
        blocks=compare(old,new)
        expected=next(r for r in compare(old,old) if r["old"]=="陈甲")
        row=next(r for r in blocks if r["old"]=="陈甲")
        self.assertEqual(row["new"],"薛丙")
        self.assertEqual(row["anchor"],expected["anchor"])
        self.assertIn("负责人",row["context"])
        self.assertIn("姓名",row["context"])
        self.assertEqual((row["old_locator"]["row"],row["old_locator"]["cell"]),(1,0))
        self.assertEqual((row["new_locator"]["row"],row["new_locator"]["cell"]),(2,2))
        self.assertEqual({key(r["new_locator"]):r["new"] for r in blocks if r["new"] is not None},physical_text(new))

    def test_added_paragraphs_in_same_gap_keep_distinct_ids_under_additions_and_reordering(self):
        def doc(inside): return manuscript([("项目记录",["起始边界",*inside,"结束边界"])])
        original=doc([])
        first=compare(original,doc(["新增甲","新增乙","重复","重复"]))
        second=compare(original,doc(["新增乙","另一条","重复","新增甲","重复"]))
        def added(rows):
            return {(r["new"],key(r["anchor"])) for r in rows if r["old"] is None}
        self.assertTrue(added(first).issubset(added(second)))
        self.assertEqual(len(added(first)),4)
        self.assertEqual(len(added(second)),5)
        self.assertTrue(all(r["old_locator"] is None for r in second if r["old"] is None))

    def test_unchanged_name_reports_role_from_each_own_document_without_other_people(self):
        old=model(self.root/"old-roles.docx",rows=[["姓名","岗位","其他联系人"],["陈甲","负责人","莫乙"]])
        new=model(self.root/"new-roles.docx",rows=[["姓名","岗位","其他联系人"],["陈甲","经办人","李丙"]])
        record=next(r for r in compare(old,new) if r["old"]=="陈甲")
        self.assertEqual(record["old"],record["new"])
        self.assertIn("负责人",record["old_context"])
        self.assertNotIn("经办人",record["old_context"])
        self.assertIn("经办人",record["new_context"])
        self.assertNotIn("负责人",record["new_context"])
        self.assertNotIn("莫乙",record["old_context"])
        self.assertNotIn("李丙",record["new_context"])
        self.assertEqual(record["context"],record["old_context"])

    def test_whitespace_is_literal_evidence_without_changing_the_alignment_denominator(self):
        def doc(name, gap, last, value, blank_name):
            root, body = document()
            fixture.paragraph(body, "开头边界")
            p = fixture.paragraph(body, "")
            run = word("r", p)
            for char in gap:
                if char in "\t\n":
                    word("tab" if char == "\t" else "br", run)
                else:
                    node = word("t", run)
                    node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                    node.text = char
            fixture.paragraph(body, "中间边界")
            fixture.paragraph(body, last)
            fixture.paragraph(body, "末尾边界")
            fixture.table(body, [["岗位", "姓名"], ["经办人", value], ["联络人", blank_name],
                                 ["签字人", ""], ["候补", "\u3000"]], [1800, 1800])
            return docx_model.read_docx(write_document(self.root/name,root))
        before = doc("old-white.docx", " \t", "\n", " ", "\t")
        after = doc("new-white.docx", "\t\n", "新增姓名", "\n", "王甲")
        result = align.compare_documents(before,after,target={})
        self.assertEqual(result["alignment"]["historical_paragraphs"],3)
        pairs = [(r["old"], r["new"]) for r in result["text_blocks"]]
        for pair in [(" \t", "\t\n"), ("\n", "新增姓名"), (" ", "\n"), ("\t", "王甲"), ("\u3000", "\u3000")]:
            self.assertIn(pair,pairs)
        self.assertNotIn(("",""),pairs)
        for row in result["text_blocks"]:
            if (row["old"],row["new"]) == (" \t","\t\n"):
                self.assertEqual(row["old_locator"],{"part":"word/document.xml","paragraph":1})
                self.assertEqual(row["new_locator"],row["old_locator"])
        self.assertEqual(compare(before,after),result["text_blocks"])

    def test_native_math_and_hidden_direct_or_inherited_runs_use_the_displayed_view(self):
        math = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
        def make(name, symbol, secret):
            root, body = document()
            p = fixture.paragraph(body, "等式 ")
            vanish = word("r", p)
            word("vanish", word("rPr", vanish))
            word("t", vanish).text = secret
            layer = word("r", p)
            word("rStyle", word("rPr", layer), val="HiddenDerived")
            word("t", layer).text = secret
            shown = word("r", p)
            fmt = word("rPr", shown)
            word("rStyle", fmt, val="HiddenDerived")
            word("vanish", fmt, val="0")
            word("t", shown).text = "可见"
            eq = etree.SubElement(p,math+"oMath")
            for term in ("甲",symbol,"乙"):
                etree.SubElement(etree.SubElement(eq,math+"r"),math+"t").text = term
            math_only = etree.SubElement(fixture.paragraph(body,""),math+"oMath")
            etree.SubElement(etree.SubElement(math_only,math+"r"),math+"t").text = symbol
            styles = fixture.styles()
            styles = etree.fromstring(styles) if isinstance(styles,bytes) else styles
            base = word("style",styles,type="character",styleId="HiddenBase")
            word("vanish",word("rPr",base))
            child = word("style",styles,type="character",styleId="HiddenDerived")
            word("basedOn",child,val="HiddenBase")
            return docx_model.read_docx(write_document(self.root/name,root,extras={"word/styles.xml":styles}))
        before, after = make("formula-old.docx","+","暗文甲"),make("formula-new.docx","−","暗文乙")
        rows = compare(before,after)
        self.assertIn(("等式 可见甲+乙","等式 可见甲−乙"),[(r["old"],r["new"]) for r in rows])
        self.assertIn(("+","−"),[(r["old"],r["new"]) for r in rows])
        self.assertTrue(all("暗文" not in (r["old"] or "")+(r["new"] or "")+r["context"] for r in rows))

    def test_tenure_date_does_not_bind_amount_or_hide_the_actual_financial_period(self):
        names = {"营业收入": {"label": "营业收入", "unit": "CNY"}}
        examples = [
            ("张青于2023年7月1日起任董事长，营业收入100万元。", None),
            ("张青于2023年7月1日起任董事长，2024年1-6月营业收入100万元。",
             {"start": "2024-01-01", "end": "2024-06-30"}),
            ("2024年1-6月，张青于2023年7月1日起任董事长，营业收入100万元。",
             {"start": "2024-01-01", "end": "2024-06-30"}),
        ]
        for text, expected in examples:
            with self.subTest(expected=expected):
                hits = align._narrative_tokens(text, {}, names)
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0]["number"]["raw"], "100万元")
                self.assertEqual(hits[0]["period"], expected)

    def test_native_fraction_scripts_and_roots_keep_distinct_formula_observations(self):
        math = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"

        def doc(name, kind, arguments):
            root, body = document()
            p = fixture.paragraph(body, "流动比率=")
            equation = etree.SubElement(p, math + "oMath")
            value = etree.SubElement(equation, math + kind)
            for role, literal in arguments:
                slot = etree.SubElement(value, math + role)
                run = etree.SubElement(slot, math + "r")
                etree.SubElement(run, math + "t").text = literal
            return docx_model.read_docx(write_document(self.root / (name + ".docx"), root))

        forms = [
            ("f", [("num", "A"), ("den", "B")], "A/B"),
            ("sSup", [("e", "A"), ("sup", "B")], "A^B"),
            ("sSub", [("e", "A"), ("sub", "B")], "A_B"),
            ("sSubSup", [("e", "A"), ("sub", "B"), ("sup", "C")], "A_B^C"),
            ("rad", [("deg", "3"), ("e", "A+B")], "√[3](A+B)"),
            ("rad", [("deg", ""), ("e", "A+B")], "√(A+B)"),
            ("f", [("num", "A+B"), ("den", "C−D")], "(A+B)/(C−D)"),
        ]
        reference = doc("base-fraction", forms[0][0], forms[0][1])
        for i, (kind, arguments, expression) in enumerate(forms):
            with self.subTest(kind=kind, expression=expression):
                current = doc(str(i), kind, arguments)
                result = align.compare_documents(reference, current, target={})
                self.assertEqual(current["formula_notes"][0]["expression"], expression)
                self.assertTrue(current["uses_display_view"])
                self.assertIn("流动比率=" + expression, [r["new"] for r in result["text_blocks"]])
                facts = [r for r in result["observations"] if r["kind"] == "formula_note"]
                self.assertEqual([(r["new"]["expression"], r["actual"]) for r in facts],
                                 [(expression, "unchanged" if i == 0 else "changed")])

    def test_hidden_amount_and_period_are_absent_from_mechanical_and_core_lookups(self):
        math = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"

        def doc(name, amount, year):
            root, body = document()
            p = fixture.paragraph(body, "按财务报表披露。")
            hidden = word("r", p)
            word("vanish", word("rPr", hidden))
            word("t", hidden).text = f"{year}年6月末，营业收入{amount}万元。"
            fixture.table(body, [["项目", "2024年6月末"], ["资产总计", ""]], [2200, 1800])
            row = body.find(f"{{{W}}}tbl").findall(f"{{{W}}}tr")[-1]
            hidden = word("r", row.findall(f"{{{W}}}tc")[-1].find(f"{{{W}}}p"))
            word("vanish", word("rPr", hidden))
            word("t", hidden).text = amount + "万元"
            visible = fixture.paragraph(body, "披露当期")
            run = etree.SubElement(etree.SubElement(visible, math + "oMath"), math + "r")
            etree.SubElement(run, math + "t").text = "2024年6月末，营业收入350万元"
            return docx_model.read_docx(write_document(self.root / name, root))

        old, new = doc("old-hide.docx", "100", "2021"), doc("new-hide.docx", "200", "2022")
        observed = align.compare_documents(old, new, target={})["observations"]
        amounts = [r for r in observed if r["kind"] == "narrative_number"]
        self.assertEqual([(r["old"]["value"], r["new"]["value"]) for r in amounts], [("350", "350")])
        periods = [r for r in observed if r["kind"] == "period_expr"]
        self.assertEqual([(r["new"]["period"], r["actual"]) for r in periods],
                         [({"end": "2024-06-30"}, "unchanged")])
        for model in (old, new):
            self.assertTrue(model["uses_display_view"])
            self.assertEqual(model["tables"][0]["rows"][1]["cells"][1]["text"], "")
            hits = align.find_metric_positions(model, labels=["资产总计"], period={"end": "2024-06-30"},
                                               scope="consolidated")
            self.assertFalse(any(hit["number"].get("status") == "value" for hit in hits))

    def test_unused_hidden_style_and_rejected_math_do_not_trigger_legacy_view_filter(self):
        math = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
        root, body = document()
        p = fixture.paragraph(body, "可见资料")
        math_run = etree.SubElement(etree.SubElement(word("del", p), math + "oMath"), math + "r")
        etree.SubElement(math_run, math + "t").text = "150"
        shown = word("r", p)
        word("vanish", word("rPr", shown), val="0")
        word("t", shown).text = "。"
        styles = etree.fromstring(fixture.styles())
        unused = word("style", styles, type="character", styleId="NeverUsed")
        word("vanish", word("rPr", unused))
        result = docx_model.read_docx(write_document(self.root / "no-projection.docx", root,
                                                    extras={"word/styles.xml": styles}))
        self.assertEqual(result["paragraphs"][0]["text"], "可见资料。")
        self.assertIs(result["uses_display_view"], False)

    def test_native_script_scope_is_preserved_next_to_literal_text(self):
        math = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"

        def doc(name, exponent, following):
            root, body = document()
            p = fixture.paragraph(body, "流动比率=")
            eq = etree.SubElement(p, math + "oMath")
            power = etree.SubElement(eq, math + "sSup")
            for tag, text in [("e", "A"), ("sup", exponent)]:
                term = etree.SubElement(power, math + tag)
                etree.SubElement(etree.SubElement(term, math + "r"), math + "t").text = text
            word("t", word("r", p)).text = following
            return docx_model.read_docx(write_document(self.root / name, root))

        result = align.compare_documents(doc("mixed-math.docx", "B", "C"),
                                         doc("native-power.docx", "BC", ""), target={})
        formulas = [r for r in result["observations"] if r["kind"] == "formula_note"]
        self.assertEqual([r["actual"] for r in formulas], ["changed"])
        self.assertNotEqual(formulas[0]["old"]["expression"], formulas[0]["new"]["expression"])

    def test_deletion_and_same_caption_table_moves_preserve_each_own_coordinates(self):
        def doc(name,table_order):
            root,body=document()
            for value in table_order:
                fixture.paragraph(body,"人员名册")
                fixture.table(body,[["姓名","岗位"],[value,"专项负责人"]],[1600,1800])
            return docx_model.read_docx(write_document(self.root/name,root))
        before=doc("table-previous.docx",["夏甲","余乙","杜丙"])
        after=doc("table-current.docx",["余乙","夏甲"])
        rows=compare(before,after)
        for r in rows:
            if r["old"] in ("夏甲","余乙"):
                self.assertEqual(r["old"],r["new"])
                self.assertNotEqual(r["old_locator"]["table"],r["new_locator"]["table"])
        deleted=next(r for r in rows if r["old"]=="杜丙")
        self.assertIsNone(deleted["new"])
        self.assertIsNone(deleted["new_locator"])
        self.assertEqual(deleted["new_context"],"")

    def test_added_rows_and_columns_keep_coordinates_and_reused_historical_anchors(self):
        before=model(self.root/"old.docx",rows=[["岗位","姓名"],["甲岗","曾甲"],["乙岗","曾乙"]])
        added=model(self.root/"added.docx",rows=[["岗位","说明","姓名"],["甲岗","首行","曾甲"],["新岗","新增职责","曾丙"],["乙岗","次行","曾乙"]])
        moved=model(self.root/"moved.docx",rows=[["说明","姓名","岗位"],["次行","曾乙","乙岗"],["首行","曾甲","甲岗"],["新增职责","曾丙","新岗"]])
        outputs=[compare(before,d) for d in (added,moved)]
        for blocks,current in zip(outputs,(added,moved)):
            self.assertEqual(len({key(r["anchor"]) for r in blocks}),len(blocks))
            for side,doc in (("old",before),("new",current)):
                hits=Counter(key(r[side+"_locator"]) for r in blocks if (r[side] or "").strip())
                self.assertEqual(hits,Counter({loc:1 for loc in physical_text(doc)}))
        for text in ("曾甲","曾乙","姓名","说明","新岗","曾丙","新增职责"):
            anchors=[next(r["anchor"] for r in o if r["new"]==text) for o in outputs]
            self.assertEqual(anchors[0],anchors[1],text)


if __name__=="__main__":
    unittest.main()
