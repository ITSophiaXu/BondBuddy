import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring import direct_obligations as ob, direct_protection as word


def table(document, rows):
    grid = document.add_table(rows=len(rows), cols=len(rows[0]))
    for physical, printed in zip(grid.rows, rows):
        for cell, value in zip(physical.cells, printed):
            cell.text = str(value)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class InventorySourceConflict(unittest.TestCase):
    def run_job(self, source=55, old=40, reference="五、（一）", note_owner="合成设备公司有限公司", rule=True,
                other_parent=False, project=None):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root = Path(area.name)
        issuer = "合成设备公司有限公司"
        baseline = Document()
        for line in (issuer, "本募集说明书的财务数据均为合并口径。", "表3-1 发行人合并资产负债表", "单位：元"):
            baseline.add_paragraph(line)
        table(baseline, [["项目","2035年6月末","2034年末"],["存货","110.00","100.00"],["资产总计","200.00","195.00"]])
        for line in ("发行人存货按类别列示如下。", "表3-2 发行人存货构成情况", "单位：元"):
            baseline.add_paragraph(line)
        table(baseline, [["项目","2035年6月末","2034年末"],["备用配件","45.00","40.00"],
                         *([["生产储备","0.00","0.00"]] if project else []),
                         ["在产品","65.00","60.00"],["合计","110.00","100.00"]])
        baseline.save(root / "source.docx")
        note = Document()
        for line in (note_owner+"2035年1-9月财务报表附注", "五、合并财务报表项目附注", "金额单位为人民币元。", "（一）存货", "1、存货分类"):
            note.add_paragraph(line)
        for period, values in [("期末余额",(50,70,120)),("年初余额",(40,60,100))]:
            if period == "年初余额":
                note.add_paragraph("（续上表）")
            table(note, [["项目",period,"",""],["","账面余额","跌价准备","账面价值"],
                         *([["生产储备","","",""]] if project else []),
                         *[[label,f"{v:.2f}","",f"{v:.2f}"] for label,v in zip(("备用配件","在产品","合计"),values)]])
        if project:
            title,printed,total=project
            note.add_paragraph("2、"+title)
            table(note,[["项目名称","年初余额","本期增加","本期减少","期末余额"],
                        ["仓储扩建",printed,"15","35",""],["合计",total,"15","35",""]])
        note.save(root / "note.docx")
        book = Workbook()
        sheet = book.active
        sheet.title = "合并资产负债表"
        for row in [[sheet.title],["编制单位："+issuer,"2035年9月末","单位：元"],["项目","附注","期末余额","年初余额"],
                    ["存货","五、（一）",120,100],*([["其他流动资产","五、（七）",90,85]] if other_parent else []),
                    ["其中：备用配件",reference,source,old],["资产总计","",220,195]]:
            sheet.append(row)
        book.save(root / "book.xlsx")
        book.close()
        (root / "rule.md").write_text("保留相互冲突的值、版本、时点和来源。" if rule else "核对资料。", encoding="utf-8")
        before = [{"end":"2035-06-30","scope":"consolidated"}]
        mats = [dict(path=p,role=role,sha256=digest(root/p)) for p,role in
                [("source.docx","historical"),("note.docx","notes"),("book.xlsx","financial")]]
        mats[0]["source_information"] = dict(issuer_name=issuer,relation="same_issuer",reporting_periods=before)
        data = dict(input_hash="a"*64, baseline_path="source.docx", baseline_sha256=mats[0]["sha256"], materials=mats,
                    source_reporting_periods=before,knowledge=[dict(local_path="rule.md",path="rule.md",sha256=digest(root/"rule.md"))],
                    target=dict(issuer_name=issuer,details=dict(target_reporting_periods=[dict(end="2035-09-30",scope="consolidated")])))
        (root / "input.json").write_text(json.dumps(data),encoding="utf-8")
        files = ob.prepare(root)
        ledger = json.loads((root/files["ledger"]).read_bytes())
        operations = json.loads((root/files["plan"]).read_bytes())["operations"]
        rows = [it for it in ledger["obligations"] if it["reason"]=="referenced_carrying_component_conflict"]
        related = [op for op in operations if op.get("obligation_id") in {it["id"] for it in rows}]
        return root, rows, related

    def test_conflicting_component_is_disclosed_in_context_even_when_parent_totals_reconcile(self):
        root, rows, operations = self.run_job()
        self.assertEqual(len(rows),1)
        self.assertEqual(len(operations),1)
        marked, clean = root/"revision.docx", root/"clean.docx"
        self.assertEqual(word.apply_protected_edits(root/"source.docx",marked,clean,"QA",operations)["status"],"passed")
        self.assertEqual(word.verify_protected_edits(root/"source.docx",marked,clean,"QA",operations)["status"],"passed")
        text = operations[0]["new"]
        for token in ("备用配件","55.00元","50.00元","2035年9月30日","待核实"):
            self.assertIn(token,text)
        self.assertIn(text,[p.text for p in Document(clean).paragraphs])
        paragraphs=[p.text for p in Document(clean).paragraphs]
        caption=paragraphs.index("表3-2 发行人存货构成情况")
        self.assertEqual(paragraphs[caption+1],"单位：元")
        self.assertTrue(any("book.xlsx#xlsx/" in ref for ref in operations[0]["evidence"]))
        self.assertTrue(any("note.docx#docx/t/" in ref for ref in operations[0]["evidence"]))

    def test_matching_unbound_and_unlicensed_comparisons(self):
        for variant in (dict(source=50),dict(old=41),dict(reference="五、（二）"),dict(note_owner="合成担保集团有限公司"),
                        dict(rule=False),dict(other_parent=True)):
            with self.subTest(variant=variant):
                self.assertEqual(self.run_job(**variant)[1],[])

    def test_comparative_project_detail_keeps_undated_activity_and_blank_class_separate(self):
        for project,found in [(("生产储备","20","20"),True),(("另一科目","20","20"),False),
                              (("生产储备","20","90"),False),(("生产储备","0","0"),False)]:
            with self.subTest(project=project):
                root,_,_=self.run_job(source=50,project=project)
                files=ob.prepare(root)
                items=[o for o in json.loads((root/files["ledger"]).read_bytes())["obligations"]
                       if o["reason"]=="referenced_project_opening_conflict"]
                self.assertEqual(len(items),int(found))
                if found:
                    row,=items
                    for term in ("生产储备","年初余额","20.00元","留空","待核实"):
                        self.assertIn(term,row["expected"])
                    self.assertIn("时点",row["gap_summary"])
                    self.assertTrue(row["disclosed_gap"])
