import copy
import unittest
from docx import Document
from lxml import etree as E
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.financial_safety import correction_evidence
from bondbuddy_file_authoring.word_patch import q, Patcher, paragraph_text
from bondbuddy_file_authoring.check import resolve_revisions, signature


class FinancialSafetyTests(unittest.TestCase):
    def fixture(self, sourced=False):
        issuer="合成制造有限公司"
        old=Document();old.add_paragraph(issuer);old.add_paragraph("第五节 财务信息")
        old.add_paragraph("发行人合并资产负债表 单位：万元")
        t=old.add_table(rows=4,cols=2)
        for row,values in zip(t.rows,[["项目","2025年6月末"],["资产总计","100.00"],["负债合计","40.00"],["所有者权益合计","60.00"]]):
            for cell,text in zip(row.cells,values):cell.text=text
        old.add_paragraph("发行人建立了采购和销售管理制度。")
        source=Document();source.add_paragraph(issuer);source.add_paragraph("合并资产负债表 单位：元")
        st=source.add_table(rows=4,cols=2)
        for row,values in zip(st.rows,[["项目","2025年6月末"],["资产总计","1200000"],["负债合计","500000"],["所有者权益合计","700000"]]):
            for cell,text in zip(row.cells,values):cell.text=text
        data={"baseline_path":"old.docx","target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":"2025-06-30"}]}},"source_reporting_periods":[{"end":"2025-06-30"}]}
        layouts=[{"file":"old.docx","financial":False,"blocks":f.layout_document(old._element.body)}]
        if sourced:layouts.append({"file":"source.docx","financial":True,"blocks":f.layout_document(source._element.body)})
        return copy.deepcopy(old._element),f.build_plan(data,layouts)

    def edit_amount(self, root, value):
        p=root.find(q("body")).find(q("tbl")).findall(q("tr"))[1].findall(q("tc"))[1].find(q("p"))
        Patcher(root,True,"Test").patch(p,paragraph_text(p),value)

    def amount(self, root):
        return paragraph_text(root.find(q("body")).find(q("tbl")).findall(q("tr"))[1].findall(q("tc"))[1].find(q("p")))

    def test_existing_model_amount_without_source_is_preserved(self):
        root,plan=self.fixture();base=copy.deepcopy(root);self.edit_amount(root,"120.00")
        report=f.repair_document(root,plan,"Test",base)
        self.assertEqual(self.amount(root),"120.00")
        self.assertEqual(report["corrected"],[])
        self.assertGreater(report["unresolved"],0)

    def test_explicit_source_corrects_wrong_model_amount_automatically(self):
        root,plan=self.fixture(True);base=copy.deepcopy(root);self.edit_amount(root,"90.00")
        report=f.repair_document(root,plan,"Test",base)
        self.assertEqual(self.amount(root),"120.00")
        self.assertTrue(report["changes"])
        self.assertTrue(all(c["source"]["location"] for c in report["changes"]))
        rejected=copy.deepcopy(root);resolve_revisions(rejected,False,"Test")
        self.assertEqual(signature(rejected),signature(base))

    def test_conflicting_source_vetoes_overwrite(self):
        root,plan=self.fixture(True);base=copy.deepcopy(root);self.edit_amount(root,"110.00")
        fact=next(x for x in plan["source_facts"] if x["account"]=="资产总计")
        plan["source_facts"].append({**fact,"location":"docx/t/9/1/1","value":"1300000"})
        f.repair_document(root,plan,"Test",base)
        self.assertEqual(self.amount(root),"110.00")

    def test_expected_cannot_be_forged_without_matching_source_fact(self):
        root,plan=self.fixture(True)
        p=next(x for x in plan["positions"] if x["account"]=="资产总计")
        p["expected"]="999999"
        self.assertFalse(correction_evidence(plan,p)[0])

    def test_deleted_amount_is_restored_but_not_financially_verified(self):
        root,plan=self.fixture();base=copy.deepcopy(root);self.edit_amount(root,"")
        report=f.repair_document(root,plan,"Test",base)
        self.assertEqual(self.amount(root),"100.00")
        self.assertEqual(len(report["restored"]),1)
        self.assertEqual(report["restored"][0]["financial_status"],"unverified")
        self.assertNotEqual(f.summary(report)["status"],"passed")

    def test_deleted_paragraph_is_restored_without_rewriting_facts(self):
        root,plan=self.fixture();base=copy.deepcopy(root)
        p=root.find(q("body")).findall(q("p"))[-1];text=paragraph_text(p)
        Patcher(root,True,"Test").patch(p,text,"")
        report=f.repair_document(root,plan,"Test",base)
        self.assertEqual(paragraph_text(root.find(q("body")).findall(q("p"))[-1]),text)
        self.assertEqual(len(report["restored"]),1)

    def test_authorized_deletion_is_not_restored(self):
        root,plan=self.fixture();base=copy.deepcopy(root)
        plan["retention_policy"]["requirements"]=["删除采购制度说明"]
        p=root.find(q("body")).findall(q("p"))[-1]
        Patcher(root,True,"Test").patch(p,paragraph_text(p),"")
        report=f.repair_document(root,plan,"Test",base)
        self.assertEqual(report["restored"],[])

    def test_whole_deleted_table_is_restored_from_exact_baseline(self):
        root,plan=self.fixture();base=copy.deepcopy(root)
        table=root.find(q("body")).find(q("tbl"))
        for i,row in enumerate(table.findall(q("tr"))):
            props=E.SubElement(row,q("trPr"));E.SubElement(props,q("del"),{q("author"):"Test",q("id"):str(i+1)})
        report=f.repair_document(root,plan,"Test",base)
        self.assertEqual(len(report["restored"]),4)
        accepted=copy.deepcopy(root);resolve_revisions(accepted,True)
        self.assertEqual(signature(accepted),signature(base))
        self.assertNotEqual(f.summary(report)["status"],"passed")

    def test_do_not_delete_instruction_preserves_retention(self):
        root,plan=self.fixture();base=copy.deepcopy(root)
        plan["retention_policy"]["requirements"]=["仅更新金额，不要删除原文"]
        self.edit_amount(root,"")
        report=f.repair_document(root,plan,"Test",base)
        self.assertEqual(self.amount(root),"100.00")
        self.assertEqual(len(report["restored"]),1)

    def test_foreign_revision_and_changed_baseline_are_not_restored(self):
        root,plan=self.fixture();base=copy.deepcopy(root);self.edit_amount(root,"")
        for n in root.iter(q("del")):n.set(q("author"),"Other")
        report=f.repair_document(root,plan,"Test",base)
        self.assertEqual(report["restored"],[])
        self.assertEqual(self.amount(root),"")

    def test_deleted_row_is_restored(self):
        root,plan=self.fixture();base=copy.deepcopy(root)
        row=root.find(q("body")).find(q("tbl")).findall(q("tr"))[1]
        props=E.SubElement(row,q("trPr"));E.SubElement(props,q("del"),{q("author"):"Test",q("id"):"1"})
        report=f.repair_document(root,plan,"Test",base)
        self.assertEqual(len(report["restored"]),1)
        self.assertIsNone(root.find('.//'+q("trPr")+'/'+q("del")))

if __name__=="__main__":unittest.main()
