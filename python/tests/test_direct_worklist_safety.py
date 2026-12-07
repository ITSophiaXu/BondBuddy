import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED
from lxml import etree
from docx import Document

from bondbuddy_file_authoring.check import package, stories
from bondbuddy_file_authoring.direct_batch import InvalidPlan
from bondbuddy_file_authoring.direct_guard import inspect_work, repair
from bondbuddy_file_authoring.direct_prepare import prepare, save, sha
from bondbuddy_file_authoring.direct_worklist import Workspace, visible
from bondbuddy_file_authoring.period_terms import explicit_old, terms
from bondbuddy_file_authoring.word_patch import Patcher, q, serialized


class PreparedBatchTests(unittest.TestCase):
    def setUp(self):
        area=TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root=Path(area.name)
        (self.root/"materials").mkdir()
        (self.root/"output").mkdir()
        d=Document()
        d.add_paragraph("发行人：示例制造有限公司")
        d.add_heading("财务会计信息",1)
        d.add_paragraph("截至2032年3月末，营业收入为11万元。")
        d.add_paragraph("条款依据合同有效。")
        t=d.add_table(rows=2,cols=2)
        t.cell(0,0).text,t.cell(0,1).text="项目","2032年3月末"
        t.cell(1,0).text,t.cell(1,1).text="营业收入","11"
        original=self.root/"materials/m0.docx"
        d.save(original)
        self.data={"baseline_path":"materials/m0.docx","baseline_sha256":sha256(original.read_bytes()).hexdigest(),
                   "revision_author":"BondBuddy-EXAMPLE","materials":[{"editing_baseline":True,"path":"materials/m0.docx",
                   "source_information":{"relation":"same_issuer"}}],"source_reporting_periods":[{"end":"2032-03-31"}],
                   "target":{"market":"SZSE","issuer_name":"示例制造有限公司","details":{"target_reporting_periods":[{"end":"2032-06-30"}]}}}
        save(self.root/"input.json",self.data)
        prepare(self.root)
        self.work=Workspace(self.root)
        self.work.apply(["scratch/host-plan.json"],False,None)

    def test_unchanged_table_is_visible_and_not_a_mass_deletion(self):
        *_,lm=self.work.docs()
        self.assertIn("营业收入",visible(lm.clean["docx/t/4"]))
        self.assertFalse(any(i["code"] in {"SECTION_MASS_DELETION","UNJUSTIFIED_DELETION"} for i in inspect_work(self.work)["issues"]))

    def test_dry_runs_and_invalid_batches_leave_last_word_intact(self):
        prior=self.work.output.read_bytes()
        a={"location":"docx/p/2","old":"截至2032年3月末，营业收入为11万元。","new":"截至2032年6月末，营业收入为19万元。"}
        b={"location":"docx/p/3","old":"条款依据合同有效。","new":""}
        f="scratch/test.json"
        save(self.root/f,{"version":"direct-batch-v1","operations":[a,b]})
        with self.assertRaises(InvalidPlan) as e:
            self.work.apply([f],False,None)
        self.assertEqual(e.exception.report["errors"][0]["code"],"DELETE_NEEDS_EVIDENCE")
        self.assertEqual(prior,self.work.output.read_bytes())
        save(self.root/f,{"version":"direct-batch-v1","operations":[a]})
        self.work.apply([f],True,None)
        self.assertEqual(prior,self.work.output.read_bytes())
        self.work.apply([f],False,None)
        self.assertEqual(stories(package(self.work.output),False,self.data["revision_author"]),
                         stories(package(self.root/self.data["baseline_path"]),True))
        bad=dict(a,location="docx/p/3",old=b["old"],new="新条款。",sha=sha("工作区过期"))
        save(self.root/f,{"version":"direct-batch-v1","operations":[bad]})
        with self.assertRaises(InvalidPlan) as e:
            self.work.apply([f],False,None)
        self.assertEqual(e.exception.report["errors"][0]["code"],"SHA_MISMATCH")

    def test_relative_slot_rejects_normative_intervening_words_and_quoted_terms(self):
        term=terms(self.data)
        for s in ("不低于最近一期末营业收入的百分之一。","报告期后，投资为10万元。","“最近一期末营业收入”为定义。",
                  "最近一期经审计的净资产为10万元。","最近一期利息为10万元。"):
            self.assertEqual(explicit_old(s,term,{},["营业收入","净资产"])[0],s)
        self.assertEqual(explicit_old("截至最近一期末，营业收入为10万元。",term,{},["营业收入"])[0],
                         "截至2032年3月末，营业收入为10万元。")

    def test_table_and_section_reads_reflect_committed_edits(self):
        edits=[{"location":"docx/t/4/1/1","old":"11","new":"19"},
               {"location":"docx/p/2","old":"截至2032年3月末，营业收入为11万元。","new":"本期收入为19万元。"}]
        save(self.root/"scratch/edit.json",{"version":"direct-batch-v1","operations":edits})
        self.work.apply(["scratch/edit.json"],False,None)
        opts=dict(item=None,next_batch=False,material=None,section=None,table=None,loc=None,cursor=0)
        for field,key,want in (("table","t4",edits[0]),("section","s1",edits[1])):
            data=self.work.read(SimpleNamespace(**(opts|{field:key})))
            row=next(i for i in data["items"] if i.get("loc")==want["location"])
            self.assertEqual((row["text"],row["sha"]),(want["new"],sha(want["new"])))

    def test_decide_rechecks_word_even_with_matching_receipt(self):
        item=next(i for i in self.work.items.values() if i["loc"]=="docx/p/2")
        loc=item["loc"]
        self.work.receipt={"digest":sha256(self.work.output.read_bytes()).hexdigest(),"locations":[loc]}
        save(self.root/"scratch/decision.json",{"version":"direct-decide-v1","items":[
            {"id":item["id"],"disposition":"changed","locs":[loc]}]})
        self.assertFalse(self.work.decide("scratch/decision.json",False,None)["ok"])

    def test_recover_after_word_replaced_before_receipt(self):
        f="scratch/edit.json"
        save(self.root/f,{"version":"direct-batch-v1","operations":[
            {"location":"docx/p/2","old":"截至2032年3月末，营业收入为11万元。","new":"本期收入为19万元。"}]})
        def interrupted(path,data):
            if path.name=="apply-receipt.json":
                raise OSError("simulated stop")
            return save(path,data)
        with patch("bondbuddy_file_authoring.direct_worklist.save",side_effect=interrupted):
            with self.assertRaises(OSError):
                self.work.apply([f],False,None)
        recovered=Workspace(self.root)
        self.assertEqual(recovered.receipt["digest"],sha256(recovered.output.read_bytes()).hexdigest())
        self.assertIn("docx/p/2",recovered.receipt["locations"])

    def test_unjustified_replacement_reverts_whole_unit(self):
        parts,doc,_,lm=self.work.docs()
        old=lm.tracked["docx/p/3"]
        author=self.data["revision_author"]
        Patcher(doc,revision=True,author=author).patch(old,"条款依据合同有效。","")
        inserted=etree.Element(q("p"))
        mark=etree.SubElement(etree.SubElement(etree.SubElement(inserted,q("pPr")),q("rPr")),q("ins"))
        mark.set(q("author"),author)
        addition=etree.SubElement(inserted,q("ins"))
        addition.set(q("author"),author)
        etree.SubElement(etree.SubElement(addition,q("r")),q("t")).text="相邻新增约定。"
        old.addnext(inserted)
        parts["word/document.xml"]=serialized(doc)
        with ZipFile(self.work.output,"w",compression=ZIP_DEFLATED) as z:
            for name,value in parts.items(): z.writestr(name,value)
        report=repair(self.root)
        *_,lm=self.work.docs()
        self.assertEqual(visible(lm.clean["docx/p/3"]),"条款依据合同有效。")
        self.assertFalse(lm.new_blocks)
        self.assertTrue(report["invariants"]["ok"])
        audit=json.loads((self.root/"scratch/guard.json").read_text(encoding="utf-8"))
        self.assertEqual(audit["reverted_insertions"][0]["excerpt"],"相邻新增约定。")
