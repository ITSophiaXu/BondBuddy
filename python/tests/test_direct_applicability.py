import unittest
from datetime import date

from bondbuddy_file_authoring import direct_prepare as prep
from bondbuddy_file_authoring.finance_ledger import explicit_end
from bondbuddy_file_authoring.period_terms import terms


class SourceApplicabilityTests(unittest.TestCase):
    def test_only_styles_touched_by_the_replacement_must_agree(self):
        from docx import Document
        from bondbuddy_file_authoring.docx_write import host_patch
        from bondbuddy_file_authoring.word_patch import Patcher,PatchError
        from bondbuddy_file_authoring.check import resolve_revisions
        d=Document()
        p=d.add_paragraph()
        p.add_run("2032").bold=True
        p.add_run("年3月末")
        patcher=Patcher(d.element,revision=True,author="测试")
        host_patch(patcher,p._p,"2032年3月末","2032年9月末","F2",set())
        resolve_revisions(d.element,False,"测试")
        self.assertEqual(p.text,"2032年3月末")
        self.assertTrue(p.runs[0].bold)
        with self.assertRaises(PatchError):
            host_patch(patcher,p._p,p.text,"全新期间","F2",set())
    def test_bookmark_spanning_blocks_only_protects_its_markers(self):
        from docx import Document
        from docx.oxml import OxmlElement
        from bondbuddy_file_authoring.docx_write import field_paragraphs, host_patch
        from bondbuddy_file_authoring.word_patch import Patcher,q
        from bondbuddy_file_authoring.check import resolve_revisions
        doc=Document()
        start=doc.add_paragraph("开头")._p
        row=doc.add_table(rows=1,cols=1).cell(0,0)
        row.text="41.00"
        end=doc.add_paragraph("尾注")._p
        for node,name in [(start,"bookmarkStart"),(end,"bookmarkEnd")]:
            mark=OxmlElement("w:"+name)
            mark.set(q("id"),"17")
            node.insert(0,mark)
        fields=field_paragraphs(doc.element.body)
        self.assertIn(start,fields)
        self.assertIn(end,fields)
        host_patch(Patcher(doc.element,revision=True,author="测试"),row._tc,"41.00","42.00","F1",fields)
        resolve_revisions(doc.element,False,"测试")
        self.assertEqual(row.text,"41.00")
        self.assertTrue(all(node.find(q(name)).get(q("id"))=="17" for node,name in [(start,"bookmarkStart"),(end,"bookmarkEnd")]))
    def test_bookmark_end_between_blocks_unblocks_following_text(self):
        from docx import Document
        from docx.oxml import OxmlElement
        from bondbuddy_file_authoring.docx_write import field_paragraphs
        from bondbuddy_file_authoring.word_patch import q
        doc=Document()
        first=doc.add_paragraph("书签内")._p
        mark=OxmlElement("w:bookmarkStart")
        mark.set(q("id"),"10")
        first.insert(0,mark)
        end=OxmlElement("w:bookmarkEnd")
        end.set(q("id"),"10")
        first.addnext(end)
        second=doc.add_paragraph("书签外")._p
        blocked=field_paragraphs(doc.element.body)
        self.assertIn(first,blocked)
        self.assertNotIn(second,blocked)
    def test_calendar_and_cumulative_periods(self):
        examples = {"2032年1-3月": date(2032, 3, 31), "2032年1月至6月": date(2032, 6, 30),
                    "2032年01月03日": date(2032, 1, 3), "2032/01/03": date(2032, 1, 3),
                    "2032.1.3": date(2032, 1, 3), "2032/01-03": None, "2032年1-13月": None,
                    "2032年2月30日": None}
        for val, expected in examples.items():
            with self.subTest(val=val):
                self.assertEqual(explicit_end(val), expected)

    def setUp(self):
        self.issuer = "示例科技有限公司"
        self.dates = ["2030-12-31", "2031-12-31", "2032-03-31"]
        self.data = {"source_reporting_periods": [{"end": s} for s in self.dates],
                     "materials": [{"editing_baseline": True, "source_information": {"relation": "same_issuer"}}],
                     "target": {"issuer_name": self.issuer, "market": "SSE", "details": {
                         "target_reporting_periods": [{"end": s} for s in self.dates[:-1] + ["2032-06-30"]]}}}
        self.ledger = {"main_periods": ["2032-06-30"], "preparers": [self.issuer]}

    def table(self, caption, dates):
        return {"kind": "balance_sheet", "caption": caption, "section_path": ["财务会计信息", "合并财务报表"],
                "columns": [{"period": s} for s in dates]}

    def check(self, tables, defs=None):
        return prep.applicability(self.data, terms(self.data), defs or {}, [self.issuer], tables, self.ledger)

    def test_only_issuer_statements_verify_window(self):
        extra = ["另家有限公司合并资产负债表", "发行人备考合并资产负债表", "合并资产负债表结构变化情况"]
        tables = [self.table("表2-1 发行人最近两年及一期合并资产负债表", self.dates)]
        tables.extend(self.table(c, ["2028-12-31"]) for c in extra)
        self.assertTrue(self.check(tables)["host_rules"])
        self.assertFalse(self.check(tables[1:])["host_rules"])

    def test_missing_annual_column_blocks_host_even_if_latest_matches(self):
        table = self.table("发行人合并资产负债表", self.dates[1:])
        res = self.check([table])
        self.assertIn("SOURCE_WINDOW_MISMATCH", res["verify_failures"])
        self.assertFalse(res["host_rules"])

    def test_mismatch_and_entity_mismatch_independently_block_writes(self):
        tables = [self.table("发行人合并资产负债表", self.dates)]
        self.assertFalse(self.check(tables, {"最近一期": [{"text": "2032年1-6月"}]})["host_rules"])
        self.ledger["preparers"].append("第二家公司")
        res = self.check(tables)
        self.assertFalse(res["same_issuer"])
        self.assertFalse(res["host_rules"])
