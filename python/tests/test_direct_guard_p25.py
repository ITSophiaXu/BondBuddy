"""Regression tests for the pre-delivery guard on tracked Word files."""
import json
import os
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
from lxml import etree

from bondbuddy_file_authoring import direct_guard
from bondbuddy_file_authoring.check import package, stories
from bondbuddy_file_authoring.direct_prepare import prepare, save
from bondbuddy_file_authoring.direct_worklist import Workspace, visible
from bondbuddy_file_authoring.word_patch import Patcher, q, run_with_text, serialized


class GuardP25Tests(unittest.TestCase):
    author = "BondBuddy-EXAMPLE"
    old = "截至2032年3月末，发行人货币资金余额为11亿元，其中受限资金5亿元。"
    new = "截至2032年6月末，发行人货币资金余额为19亿元。"
    preserved = "截至2032年6月末，发行人货币资金余额为19亿元，其中受限资金5亿元。"
    sentence = "受限资产因施工合同履约受到限制。"
    tail = "货币资金的归集由财务部门统一负责。"

    def setUp(self):
        area = TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        (self.root / "materials").mkdir()
        (self.root / "output").mkdir()
        doc = Document()
        doc.add_heading("财务会计信息", 1)
        doc.add_paragraph(self.old)
        doc.add_paragraph(self.sentence + self.tail)
        for _ in range(4):
            doc.add_paragraph("财务人员每月核对全部凭证，并对账簿逐项登记。")
        table = doc.add_table(rows=4, cols=3)
        for row, values in zip(table.rows, [("项目", "2032年3月末", "到期日"), ("受限资金", "15", "2032-05-01"),
                                            ("存货", "27", "2033-01-03"), ("其他", "38", "2034-01-03")]):
            for cell, value in zip(row.cells, values):
                cell.text = value
        self.original = self.root / "materials/m0.docx"
        doc.save(self.original)
        save(self.root / "input.json", {
            "baseline_path":"materials/m0.docx","baseline_sha256":sha256(self.original.read_bytes()).hexdigest(),
            "revision_author":self.author,"materials":[{"editing_baseline":True,"path":"materials/m0.docx",
            "source_information":{"relation":"same_issuer"}}],"source_reporting_periods":[{"end":"2032-03-31"}],
            "target":{"market":"SZSE","issuer_name":"示例制造有限公司","details":{
                "target_reporting_periods":[{"end":"2032-06-30"}]}}})
        prepare(self.root)
        self.work = Workspace(self.root)
        self.work.apply(["scratch/host-plan.json"], False, None)
        self.parts, self.doc, _, self.lm = self.work.docs()
        self.patcher = Patcher(self.doc, revision=True, author=self.author)
        # Keep the other guard policies as configured by the rulepack.
        self.checks = self.root / "checks.json"
        config = json.loads(direct_guard.CHECKS.read_text(encoding="utf-8"))
        config["UNIT_DELETION"] = "revert"
        save(self.checks, config)
        self.addCleanup(patch.stopall)
        patch.object(direct_guard, "CHECKS", self.checks).start()
        self.table = "docx/t/7"

    def edit(self, loc, value, whole=False):
        node = self.lm.tracked[loc]
        old = visible(node)
        if whole:
            self.patcher.replace(node, 0, len(old), value)
        else:
            self.patcher.patch(node, old, value)

    def commit_model(self):
        self.parts["word/document.xml"] = serialized(self.doc.getroottree().getroot())
        with ZipFile(self.work.output, "w", compression=ZIP_DEFLATED) as z:
            for name, value in self.parts.items():
                z.writestr(name, value)

    def guard(self, mode="revert"):
        with patch.dict(os.environ, {"BB_DIRECT_UNIT_GUARD":mode}):
            direct_guard.repair(self.root)
        return json.loads((self.root / "scratch/guard.json").read_text(encoding="utf-8"))

    def accepted(self, loc):
        return visible(self.work.docs()[-1].clean.get(loc))

    def test_list_only_keeps_word_bytes_and_grade(self):
        self.edit("docx/p/2", self.tail)
        self.commit_model()
        before = self.work.output.read_bytes()
        off = self.guard("off")
        self.work.output.write_bytes(before)
        result = self.guard("list_only")
        self.assertEqual(self.work.output.read_bytes(), before)
        self.assertEqual(result["completion"], off["completion"])
        row, = result["unit_deletion_review"]
        self.assertEqual((row["original"], row["group"]), (self.sentence, "unrestored"))

    def test_restoring_the_middle_of_a_deletion_keeps_distinct_revision_ids(self):
        from bondbuddy_file_authoring.check import resolve_revisions
        paragraph=etree.Element(q("p"))
        wrapper=etree.SubElement(paragraph,q("del"),{q("id"):"101",q("author"):self.author})
        runs=[]
        for text in ("左","原值","右"):
            run=etree.SubElement(wrapper,q("r"))
            etree.SubElement(run,q("delText")).text=text
            runs.append(run)
        resolve_revisions(paragraph,False,self.author,only=[runs[1]])
        ids=[n.get(q("id")) for n in paragraph.iter(q("del"))]
        self.assertEqual(len(ids),2)
        self.assertEqual(len(set(ids)),2)
        self.assertEqual(visible(paragraph),"原值")

    def test_sentence_restored_exactly(self):
        self.edit("docx/p/2", self.tail)
        self.commit_model()
        result = self.guard()
        self.assertEqual(self.accepted("docx/p/2"), self.sentence + self.tail)
        self.assertI1()
        self.assertEqual(result["reverted_unit_deletions"][0]["method"], "in_place")

    def test_mixed_runs_restore_missing_sentence_at_unique_preceding_boundary(self):
        loc = "docx/p/2"
        head = "财务部门根据原始凭证完成了期末逐项复核。"
        missing = "截至报告期末，其他应收款回款分别为67万元、54万元和15万元。"
        updated = "部分应收款的账龄较长，回款存在不确定性。"
        self.original_paragraph(loc, head + missing)
        self.edit(loc, head + updated)
        self.commit_model()
        result = self.guard()
        self.assertEqual(self.accepted(loc), head + missing + updated)
        self.assertI1()
        row, = result["unit_deletion_review"]
        self.assertEqual((row["restoration"],row["position_uncertain"]),("reinserted",False))
        self.assertNotIn("I3", result["invariants"]["failed"])

    def test_numeric_list_keeps_separator_when_adjacent_deletions_are_separate_word_runs(self):
        loc="docx/p/2"
        head="授信利率分别为12.78%"
        self.original_paragraph(loc,head+"、8.92%。")
        node=self.lm.tracked[loc]
        for child in list(node):
            if child.tag != q("pPr"):
                node.remove(child)
        node.append(run_with_text(etree.Element(q("r")),head))
        for value in ("、","8.92%"):
            run=run_with_text(etree.Element(q("r")),value,True)
            node.append(self.patcher.revision_node(run,"del"))
        node.append(run_with_text(etree.Element(q("r")),"。"))
        self.commit_model()
        report=self.guard()
        self.assertEqual(self.accepted(loc),head+"、8.92%。")
        self.assertI1()
        self.assertTrue(report["reverted_unit_deletions"])

    def test_final_review_only_credits_an_amount_covered_by_its_exact_restored_sentence(self):
        from bondbuddy_file_authoring.direct_unit_guard import UnitGuard, _entry
        loc="docx/p/1"
        guard=UnitGuard("revert",self.work,{},None,{}, {})
        def row(suffix,kind,text,value=None):
            u={"unit":loc+suffix,"loc":loc,"kind":kind,"text":text,"value":value,
               "slot_idx":1 if kind=="number" else None}
            entry=_entry(u,None)
            guard.review[(u["unit"],u["slot_idx"])]=entry
            return entry
        row("#s1","sentence",self.old).update(group="restored",restoration="reinserted")
        covered=row("#s1n1","number",self.old,"11")
        missing=row("#s2n1","number","另一期金额为45万元。","45")
        for entry in (covered,missing):
            entry["position_uncertain"]=True
        with patch.object(guard,"scan",return_value=[]):
            guard.finish(self.lm,{})
        self.assertEqual((covered["group"],covered["restoration"]),("restored","reinserted"))
        self.assertFalse(covered["position_uncertain"])
        self.assertEqual(missing["group"],"unrestored")
        self.assertEqual(guard.failed,{loc+"#s2n1"})

    def test_trial_rejects_an_amount_splitting_an_existing_period_series(self):
        from bondbuddy_file_authoring.direct_unit_guard import _preserves_projection
        before="截至2030年末、2031年末及2032年6月末，余额分别列示。"
        self.assertFalse(_preserves_projection(before,before.replace("及","，增加13万元及")))
        self.assertFalse(_preserves_projection("本期金额5万元。","本期金额5万元0.00。"))
        self.assertFalse(_preserves_projection("本期占比12.78%。","本期占比12.78%8.92%。"))
        self.assertTrue(_preserves_projection(before,before+"其中受限资金为13万元。"))

    def test_local_number_and_rewritten_number(self):
        for whole, method in ((False, "in_place"), (True, "reinserted")):
            with self.subTest(method=method):
                self.parts, self.doc, _, self.lm = self.work.docs()
                if whole:
                    self.edit("docx/p/1", self.new, whole=True)
                else:
                    node = self.lm.tracked["docx/p/1"]
                    # A local Word deletion is independent of the two replacements.
                    a = self.old.index("，其中")
                    self.patcher.replace(node, a, len(self.old)-1, "")
                    a = self.old.index("11亿元")
                    self.patcher.replace(node, a, a+2, "19")
                    a = self.old.index("3月")
                    self.patcher.replace(node, a, a+1, "6")
                self.commit_model()
                result = self.guard()
                self.assertEqual(self.accepted("docx/p/1"), self.preserved)
                self.assertI1()
                row, = result["unit_deletion_review"]
                self.assertTrue(row["period_check"])
                self.assertEqual(row["restoration"], method)
                self.work.apply(["scratch/host-plan.json"], False, None)
                with ZipFile(self.original) as orig, ZipFile(self.work.output, "w", compression=ZIP_DEFLATED) as dest:
                    for n in orig.namelist():
                        dest.writestr(n, orig.read(n))

    def test_whole_rewrite_replaces_only_the_placeholder_at_the_missing_slot(self):
        old = "截至2032年3月末，货币资金余额为11亿元。"
        new = "截至2032年6月末，货币资金余额为[待补充]亿元。"
        self.original_paragraph("docx/p/1", old)
        self.edit("docx/p/1", new, whole=True)
        self.commit_model()
        result = self.guard()
        self.assertEqual(self.accepted("docx/p/1"), new.replace("[待补充]", "11"))
        row, = result["unit_deletion_review"]
        self.assertEqual(row["restoration"], "reinserted")
        self.assertI1()

    def test_repair_of_overlapping_diff_preserves_the_updated_first_amount(self):
        # A word differ may reuse the unit from the second amount when it
        # removes the entire clause. The second amount must follow the first.
        self.edit("docx/p/1", self.new)
        self.commit_model()
        self.guard()
        self.assertEqual(self.accepted("docx/p/1"), self.preserved)
        self.assertI1()

    def assertI1(self):
        self.assertEqual(stories(package(self.work.output), False, self.author), stories(package(self.original), True))

    def test_cell_and_row(self):
        self.edit(self.table + "/2/1", "—")
        row = self.lm.tracked[self.table + "/1/0"].getparent()
        props = etree.Element(q("trPr"))
        row.insert(0, props)
        etree.SubElement(props, q("del"), {q("author"):self.author, q("id"):"300"})
        self.commit_model()
        result = self.guard()
        self.assertEqual(self.accepted(self.table + "/2/1"), "27")
        audit = {row["loc"]:row for row in result["unit_deletion_review"]}
        self.assertEqual(audit[self.table + "/r1"]["basis"], "expired")
        self.assertNotIn(self.table + "/1/0", self.work.docs()[-1].clean)
        self.assertI1()

    def test_updated_table_header_leaves_previous_amount_for_review(self):
        self.edit(self.table + "/0/1", "2032年6月末")
        self.edit(self.table + "/2/1", "—")
        self.commit_model()
        result = self.guard()
        self.assertEqual(self.accepted(self.table + "/2/1"), "—")
        row, = result["unit_deletion_review"]
        self.assertEqual((row["group"], row["original_period"]), ("unrestored", "2032年3月末"))
        self.assertNotIn("I3", result["invariants"]["failed"])

    def test_completed_golden_gate_required_for_recovery(self):
        save(self.checks, {"UNIT_DELETION":"list_only"})
        self.edit("docx/p/2", self.tail)
        self.commit_model()
        before = self.work.output.read_bytes()
        result = self.guard()
        self.assertEqual(result["unit_deletions"]["mode"], "list_only")
        self.assertEqual(self.work.output.read_bytes(), before)

    def test_immediate_author_paragraph_is_rewrite_but_existing_neighbor_is_not(self):
        self.edit("docx/p/2", self.tail)
        paragraph = etree.Element(q("p"))
        marker = etree.SubElement(etree.SubElement(etree.SubElement(paragraph,q("pPr")),q("rPr")),q("ins"))
        marker.set(q("author"), self.author)
        addition = self.patcher.revision_node(run_with_text(etree.Element(q("r")),
                            "本期受限资产已调整为18万元，全部用于合同保证。"), "ins")
        paragraph.append(addition)
        self.lm.tracked["docx/p/2"].addnext(paragraph)
        self.commit_model()
        result = self.guard()
        row, = result["unit_deletion_review"]
        self.assertEqual(row["group"], "rewrite")
        self.assertIn("18万元", row["basis_detail"])
        self.assertI1()

    def test_unexpired_deleted_row_restored_without_reverting_other_rows(self):
        row = self.lm.tracked[self.table + "/2/0"].getparent()
        props = etree.Element(q("trPr"))
        row.insert(0, props)
        etree.SubElement(props, q("del"), {q("author"):self.author, q("id"):"300"})
        self.edit(self.table + "/3/1", "48")
        self.commit_model()
        result = self.guard()
        self.assertEqual(self.accepted(self.table + "/2/1"), "27")
        self.assertEqual(self.accepted(self.table + "/3/1"), "48")
        self.assertEqual(result["unit_deletion_review"][0]["restoration"], "in_place")
        self.assertI1()

    def test_ambiguous_left_anchor_is_not_inserted(self):
        # Both surviving passages end with the same unit, and the original
        # immediately preceding amount/subject has changed in the rewrite.
        original = "截至2032年3月末，货币资金余额为11亿元，其中受限资金5亿元，其他收入12亿元。"
        replacement = "截至2032年6月末，货币资金余额为19亿元，其他收入13亿元。"
        self.original_paragraph("docx/p/1", original)
        self.edit("docx/p/1", replacement, whole=True)
        self.commit_model()
        result = self.guard()
        row, = result["unit_deletion_review"]
        self.assertTrue(row["position_uncertain"])
        self.assertIn("I3", result["invariants"]["failed"])
        self.assertEqual(result["completion"], "partial")
        self.assertEqual(self.accepted("docx/p/1"), replacement)
        self.assertI1()

    def original_paragraph(self, loc, text):
        from bondbuddy_file_authoring.word_patch import xml
        parts = package(self.original)
        doc = xml(parts["word/document.xml"])
        node = list(doc.find(q("body")))[int(loc.split("/")[-1])]
        for child in list(node):
            node.remove(child)
        node.append(run_with_text(etree.Element(q("r")), text))
        parts["word/document.xml"] = serialized(doc)
        for path in (self.original, self.work.output):
            with ZipFile(path, "w", compression=ZIP_DEFLATED) as z:
                for name, value in parts.items():
                    z.writestr(name, value)
        data = self.work.data
        data["baseline_sha256"] = sha256(self.original.read_bytes()).hexdigest()
        save(self.root / "input.json", data)
        prepare(self.root)
        self.work = Workspace(self.root)
        self.parts, self.doc, _, self.lm = self.work.docs()

    def test_inserted_column_promotes_cell_recovery_to_the_table(self):
        from copy import deepcopy
        self.edit(self.table + "/2/1", "—")
        table = self.lm.tracked[self.table]
        grid = table.find(q("tblGrid"))
        prior = deepcopy(grid)
        grid.append(deepcopy(grid.find(q("gridCol"))))
        change = etree.SubElement(grid, q("tblGridChange"), {q("id"):"300"})
        change.append(prior)
        for row in table.findall(q("tr")):
            cell = etree.SubElement(row, q("tc"))
            props = etree.SubElement(cell, q("tcPr"))
            etree.SubElement(props, q("cellIns"), {q("id"):"301", q("author"):self.author})
            etree.SubElement(cell, q("p"))
        self.commit_model()
        result = self.guard()
        self.assertI1()
        self.assertEqual(self.accepted(self.table + "/2/1"), "27")
        self.assertEqual(result["reverted_unit_deletions"][0]["method"], "table")
        self.assertEqual(len(list(self.work.docs()[1].iter(q("cellIns")))), 0)

    def test_synthetic_fixture_all_seven_units_at_original_word_locations(self):
        import csv
        import runpy
        import sys
        from bondbuddy_file_authoring.check import resolve_revisions
        from bondbuddy_file_authoring.word_patch import xml
        fixture = self.root / "fixture"
        source = Path(__file__).with_name("r0_synthetic_fixture.py")
        with patch.object(sys, "argv", [str(source), "--out", str(fixture)]):
            runpy.run_path(str(source), run_name="__main__")
        self.author = "BondBuddy"
        self.work.output.write_bytes((fixture / "fixture-tracked.docx").read_bytes())
        parts = package(self.work.output)
        doc = xml(parts["word/document.xml"])
        resolve_revisions(doc, False, self.author)
        resolve_revisions(doc, True)
        parts["word/document.xml"] = serialized(doc)
        with ZipFile(self.original, "w", compression=ZIP_DEFLATED) as z:
            for name, value in parts.items():
                z.writestr(name, value)
        data = self.work.data
        data.update(revision_author=self.author, baseline_sha256=sha256(self.original.read_bytes()).hexdigest(),
                    source_reporting_periods=[{"end":"2025-06-30"}])
        data["target"]["details"]["target_reporting_periods"] = [{"end":"2025-09-30"}]
        save(self.root / "input.json", data)
        prepare(self.root)
        result = self.guard("list_only")
        # R0's published fixture numbers blocks inside the TOC content control.
        # The host reports immutable body-child coordinates from direct_prepare.
        logical = []
        host = {}
        for idx, child in enumerate(doc.find(q("body"))):
            if child.tag in {q("p"), q("tbl")}:
                logical.append(child)
                host[child] = f"docx/{'p' if child.tag == q('p') else 't'}/{idx}"
            elif child.tag == q("sdt"):
                logical.extend(child.find(q("sdtContent")))
        with (fixture / "expected.csv").open(encoding="utf-8-sig", newline="") as stream:
            expected = []
            for item in csv.DictReader(stream):
                elem = item["element"]
                physical = host[logical[int(elem.split("/")[-1])]]
                expected.append((physical + item["unit"][len(elem):], item["kind"]))
        self.assertCountEqual([(e["unit_id"], e["kind"]) for e in result["unit_deletion_review"]], expected)
        self.assertEqual(sum(result["unit_deletions"]["detected"].values()), 7)
    def test_chinese_header_periods_keep_old_values_out_of_target_columns(self):
        from datetime import date
        from bondbuddy_file_authoring.direct_unit_guard import changed_period
        from bondbuddy_file_authoring.period_terms import PeriodTerms
        old, target = date(2025, 6, 30), date(2025, 9, 30)
        terms = PeriodTerms((old,), (target,), old, target, "replace_latest")
        for before, after in (
                ("2025年六月末", "2025年九月末"),
                ("二〇二五年六月末", "二〇二五年九月末"),
                ("2025年六月末、2025年九月末", "2025年九月末"),
                ("原期金额", "二〇二五年九月末")):
            with self.subTest(before=before):
                self.assertTrue(changed_period(before, after, terms))
        self.assertFalse(changed_period("二〇二五年九月末", "2025年9月末", terms))
