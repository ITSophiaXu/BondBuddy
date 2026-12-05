import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring import direct_obligations as ob, direct_protection as word


ISSUER = "海东样本设备有限公司"
RULE = "六张表滚动窗口、审计意见、重述、合并范围、指标、MD&A、债务和或有事项全量更新。\n按附注和专项台账核对关系、金额、期限及口径。担保余额/总资产与担保余额/净资产是不同指标；不混用市场要求的分母。"
OLD = "截至2034年6月末，发行人对外担保余额为800万元，占同期净资产的5.00%，具体情况如下："


class IssuerGuaranteeDisclosure(unittest.TestCase):
    def job(self, *, source_line=None, historical=OLD, rule=RULE, headings=None, solvency=False, other_owner=None,
            note_section=None, archive_state=None, archive_role='financial', related=False, related_note=False):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root = Path(area.name)
        base = Document()
        for line in (ISSUER, "本募集说明书的财务数据均为合并口径。", "表3-1 发行人合并资产负债表", "单位：万元"):
            base.add_paragraph(line)
        grid = base.add_table(rows=2,cols=3)
        for r, values in zip(grid.rows,[("项目","2034年6月末","2033年末"),("货币资金","20.00","15.00")]):
            for c, value in zip(r.cells,values):
                c.text=value
        for line, style in headings or [("七、发行人或有事项及其他重要事项", None), ("（一）对外担保", None)]:
            base.add_paragraph(line, style=style)
        for line in (historical, "表3-2 截至2034年6月末发行人对外担保情况明细"):
            base.add_paragraph(line)
        if related:
            base.add_heading("2、关联方担保情况", 3)
            base.add_paragraph("截至2034年6月末，发行人对关联方的担保情况明细如下表：")
            base.add_paragraph("表4-8 截至2034年6月末发行人对关联方的担保情况明细")
            base.add_paragraph("单位：万元")
            tb=base.add_table(rows=2,cols=5)
            for row,vals in zip(tb.rows,[("被担保方","担保金额","担保起始日","担保到期日","担保是否已经履行完毕"),
                                         ("海山云林有限公司","28","2032.1.1","2038.1.1","否")]):
                for c,v in zip(row.cells,vals):
                    c.text=v
        if solvency:
            base.add_heading("第八节 增信情况", 1)
            base.add_paragraph("本期债券由海东交通（控股）有限公司提供全额无条件不可撤销连带责任保证担保。")
            base.add_heading("（四）担保人偿债能力分析", 3)
            base.add_paragraph("担保人的偿债能力指标如下：")
            metrics=base.add_table(rows=2, cols=2)
            for row, values in zip(metrics.rows, [("项目","2034年6月末"),("资产负债率","45.30%")]):
                for c, value in zip(row.cells, values):
                    c.text=value
            base.add_paragraph("截至2034年6月末，担保人资产负债率为45.30%，偿债能力较为稳定。")
            base.add_heading("（五）其他事项", 3)
        base.save(root/"old.docx")
        notes = Document()
        for line in (ISSUER+"2034年1-9月财务报表附注",*(note_section or ["五、或有事项","（一）对外担保"]),
                     *(source_line if isinstance(source_line,list) else [source_line or "截至2034年9月30日，另一担保有限公司为发行人的银行借款提供担保。"])):
            notes.add_paragraph(line)
        if related_note:
            for line in ("七、关联方及关联交易","（一）关联担保情况",
                         "截至2034年9月30日，本公司对关联方的担保情况明细如下表：","单位：万元"):
                notes.add_paragraph(line)
            tb=notes.add_table(rows=2,cols=5)
            for row,vals in zip(tb.rows,[("被担保方","担保余额","担保起始日","担保到期日","担保是否已经履行完毕"),
                                         ("海山云林有限公司","12","2032.1.1","2038.1.1","否")]):
                for c,v in zip(row.cells,vals):
                    c.text=v
        notes.save(root/"notes.docx")
        book=Workbook()
        sh=book.active
        sh.title="合并资产负债表"
        for row in [[sh.title],["编制单位："+ISSUER,"2034年9月末","单位：元"],["项目","期末余额","年初余额"],["货币资金",250000,150000]]:
            sh.append(row)
        archive=book.create_sheet("附注备份")
        for row in [["发行人对外担保"],["截至2031年6月30日，本公司对外担保余额为600万元。"],["借款于2039年到期。"]]:
            archive.append(row)
        if other_owner:
            assets=book.create_sheet("附表合并资产负债表")
            for row in [["合并资产负债表"],["编制单位："+other_owner,"2034年9月末","单位：元"],
                        ["项目","期末余额","年初余额"],["资产总计",400,350],["负债合计",150,140]]:
                assets.append(row)
        book.save(root/"book.xlsx")
        book.close()
        (root/"rules.md").write_text(rule,encoding="utf-8")
        sha=lambda name:hashlib.sha256((root/name).read_bytes()).hexdigest()
        before=[dict(end="2034-06-30",scope="consolidated")]
        materials=[dict(path=file,role=role,sha256=sha(file)) for file,role in
                   [("old.docx","historical"),("notes.docx","notes"),("book.xlsx","financial")]]
        materials[0]["source_information"]=dict(issuer_name=ISSUER,relation="same_issuer",reporting_periods=before)
        if archive_state:
            extra=Workbook()
            tab=extra.create_sheet("附表")
            for value in ("编制单位："+ISSUER,"或有事项","截至2034年9月30日，本公司无未到期的对外担保。"):
                tab.append([value])
            tab.sheet_state=archive_state
            extra.save(root/"additional.xlsx")
            extra.close()
            materials.append(dict(path="additional.xlsx",role=archive_role,sha256=sha("additional.xlsx")))
        job=dict(input_hash="b"*64,materials=materials,baseline_path="old.docx",baseline_sha256=sha("old.docx"),
                 source_reporting_periods=before,knowledge=[dict(local_path="rules.md",sha256=sha("rules.md"))],
                 target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[dict(end="2034-09-30",scope="consolidated")])))
        (root/"input.json").write_text(json.dumps(job),encoding="utf-8")
        result=ob.prepare(root)
        plan=json.loads((root/result["plan"]).read_bytes())
        ledger=json.loads((root/result["ledger"]).read_bytes())
        groups=json.loads((root/result["groups"]).read_bytes())
        if not solvency:
            self.assertFalse(groups["groups"])
        kind="guarantor_solvency" if solvency else "issuer_related_guarantee" if related else "issuer_outbound_guarantee"
        items=[o for o in ledger["obligations"] if o["kind"]==kind]
        picked=[o for o in plan["operations"] if o.get("obligation_id") in {i["id"] for i in items}]
        return root, plan, items, picked

    def test_related_guarantees_are_checked_at_their_own_table(self):
        rules=RULE+"\n关联方、或有事项和受限资产需材料及签署日后续事项核验。"
        for supplied in (False,True):
            with self.subTest(current_related_table=supplied):
                root,plan,items,ops=self.job(related=True,related_note=supplied,rule=rules,
                    source_line="截至2034年9月30日，本公司对外担保余额为580万元。")
                item,=items
                op,=ops
                self.assertIn("发行人对关联方",op["old"])
                self.assertIn("2034年9月30日",op["new"])
                self.assertIn("海山云林有限公司",op["new"])
                self.assertEqual(item["disclosed_gap"],not supplied)
                self.assertEqual("12万元" in op["new"],supplied)
                self.assertNotIn("580万元",op["new"])
                marked,clean=root/"tracked.docx",root/"clean.docx"
                self.assertEqual(word.apply_protected_edits(root/"old.docx",marked,clean,"QA",plan["operations"])["status"],"passed")
                checked=ob.verify(root,clean)
                self.assertTrue(checked["ok"],checked["issues"])
                self.assertEqual(any(p["id"]==item["id"] for p in checked["pending"]),not supplied)

    def test_external_guarantor_needs_its_own_current_evidence(self):
        rules = ("子公司、担保人及参考发行人不得混入本企业。\n"
                 "有评级/增信以本期报告及合同为准，不添加担保人承诺。")
        for owner, supported in [(None, False), ("另一设备有限公司", False), ("海东交通（控股）有限公司", True)]:
            with self.subTest(owner=owner):
                root, plan, items, ops = self.job(solvency=True, rule=rules, other_owner=owner)
                item, = items
                op, = ops
                self.assertIn("45.30%", op["old"])
                self.assertIn("2034年9月30日", op["new"])
                self.assertIn("2034年6月30日", op["new"])
                self.assertIn("海东交通", op["new"])
                self.assertEqual("37.50%" in op["new"], supported)
                self.assertEqual(item["disclosed_gap"], not supported)
                self.assertNotIn("25.00", op["new"])
                if not supported:
                    self.assertIn("担保人", item["gap_summary"])
                    self.assertIn("待核", item["gap_summary"])
                marked, clean=root/"tracked.docx", root/"clean.docx"
                self.assertEqual(word.apply_protected_edits(root/"old.docx",marked,clean,"QA",plan["operations"])["status"],"passed")
                checked=ob.verify(root,clean)
                self.assertEqual(any(p["id"]==item["id"] for p in checked["pending"]), not supported)
        self.assertFalse(self.job(solvency=True, rule="以原文为准。")[2])

    def test_guarantee_subheading_in_issuer_contingencies_preserves_the_parent_scope(self):
        for parent, level, found in [
                ("四、发行人或有事项", "Heading 3", True),
                ("四、增信机构财务信息", "Heading 3", False),
                ("四、发行人或有事项", "Heading 2", False)]:
            with self.subTest(parent=parent, level=level):
                _, _, items, _ = self.job(headings=[(parent, "Heading 2"), ("（一）担保情况", level)])
                self.assertEqual(len(items), int(found))

    def test_only_the_issuers_current_financial_declarations_can_clear_the_gap(self):
        explicit="截至2034年9月30日，本公司无未到期的对外担保。"
        for kwargs, supported in [
                (dict(source_line=explicit,note_section=["五、或有事项","（一）担保情况"]),True),
                (dict(source_line=explicit,note_section=["五、或有事项","报告主体：海东其他有限公司"]),False),
                (dict(source_line=explicit,note_section=["五、或有事项","报告主体：海东其他有限公司","（一）对外担保"]),False),
                (dict(archive_state="visible"),True),(dict(archive_state="veryHidden"),False),
                (dict(archive_state="visible",archive_role="historical"),False)]:
            with self.subTest(kwargs=kwargs):
                _,_,items,ops=self.job(**kwargs)
                self.assertEqual(items[0]["disclosed_gap"],not supported)
                self.assertEqual("披露无未到期" in ops[0]["new"],supported)

    def test_outdated_guarantor_borrower_and_policy_cannot_supply_current_issuer_guarantees(self):
        root,plan,items,picked=self.job()
        self.assertEqual(len(items),1)
        op,=picked
        self.assertEqual(op["old"],OLD)
        for term in ("2034年9月30日","发行人对外担保","余额","被担保","期限","待核"):
            self.assertIn(term,op["new"])
        self.assertNotIn("600万",op["new"])
        clean,marked=root/"clean.docx",root/"tracked.docx"
        all_ops=plan["operations"]
        self.assertEqual(word.apply_protected_edits(root/"old.docx",marked,clean,"QA",all_ops)["status"],"passed")
        self.assertEqual(word.verify_protected_edits(root/"old.docx",marked,clean,"QA",all_ops)["status"],"passed")
        paragraphs=[p.text for p in Document(clean).paragraphs]
        self.assertEqual(paragraphs[paragraphs.index(OLD)+1],op["new"])
        checked=ob.verify(root,clean)
        self.assertTrue(checked["ok"],checked["issues"])
        rows=[p for p in checked["pending"] if p["id"]==items[0]["id"]]
        self.assertEqual(len(rows),1)
        self.assertIn("发行人对外担保",rows[0]["disclosure"])
        self.assertIn("2034年9月30日",rows[0]["disclosure"])

    def test_current_issuer_declaration_has_priority_and_optional_rule_and_other_party_are_excluded(self):
        for line,expected,missing in [
                ("截至2034年9月30日，本公司无未到期的对外担保。","无未到期的对外担保",False),
                ("截至2034年9月30日，本公司无对外担保余额。","无对外担保余额",True),
                ("截至2034年9月30日，本公司对外担保余额为320万元。","320万元",True),
                ("截至2034年6月30日，本公司对外担保余额为777万元。","待核",True)]:
            with self.subTest(line=line):
                _,_,items,ops=self.job(source_line=line)
                self.assertEqual(len(items),1)
                self.assertIn(expected,ops[0]["new"])
                self.assertEqual(items[0]["disclosed_gap"],missing)
        for params in ({"rule":"记录旧稿。"},{"historical":OLD.replace("发行人","增信机构")}):
            with self.subTest(params=params):
                self.assertFalse(self.job(**params)[2])

    def test_compare_like_guarantee_fields_in_the_same_currency_unit(self):
        lead="截至2034年9月30日，本公司对外担保"
        for claims, conflict, terms in [
                (["余额为1亿元。","余额为10,000.00万元。"],False,["余额为"]),
                (["总额为1亿元。","余额为350万元。"],False,["总额为1亿元","余额为350万元"]),
                (["总额为42万元。"],False,["总额为42万元","余额"]),
                (["余额为42万元。","余额为52万元。"],True,["42万元","52万元"])]:
            with self.subTest(claims=claims):
                _,_,_,ops=self.job(source_line=[lead+v for v in claims])
                text=ops[0]["new"]
                self.assertEqual("不一致" in text, conflict)
                for term in terms:
                    self.assertIn(term,text)
