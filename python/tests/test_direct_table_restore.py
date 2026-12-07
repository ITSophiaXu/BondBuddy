"""Real Word revisions must retain updated figures even when a missing unit shares their cell/table."""
from copy import deepcopy
from hashlib import sha256
import unittest

from docx import Document
from lxml import etree

import test_direct_guard_p25 as fixtures
from bondbuddy_file_authoring.direct_prepare import prepare, save
from bondbuddy_file_authoring.direct_worklist import Workspace, visible
from bondbuddy_file_authoring.word_patch import Patcher, q


class TableRestorationTests(unittest.TestCase):
    def setUp(self):
        self.word = fixtures.GuardP25Tests()
        self.word.setUp()
        self.addCleanup(self.word.doCleanups)

    def set_original_cell(self, value):
        w = self.word
        doc = Document(w.original)
        doc.tables[0].cell(2, 1).text = value
        doc.save(w.original)
        data = w.work.data
        data["baseline_sha256"] = sha256(w.original.read_bytes()).hexdigest()
        save(w.root / "input.json", data)
        prepare(w.root)
        w.work = Workspace(w.root)
        w.work.output.write_bytes(w.original.read_bytes())
        w.parts, w.doc, _, w.lm = w.work.docs()
        w.patcher = Patcher(w.doc, revision=True, author=w.author)

    def add_column(self, texts):
        w = self.word
        table = w.lm.tracked[w.table]
        grid = table.find(q("tblGrid"))
        prior = deepcopy(grid)
        grid.append(deepcopy(grid.find(q("gridCol"))))
        change = etree.SubElement(grid, q("tblGridChange"), {q("id"):"300"})
        change.append(prior)
        for i, (row, value) in enumerate(zip(table.findall(q("tr")), texts, strict=True)):
            cell = etree.SubElement(row, q("tc"))
            props = etree.SubElement(cell, q("tcPr"))
            etree.SubElement(props, q("cellIns"), {q("id"):str(301+i), q("author"):w.author})
            p = etree.SubElement(cell,q("p"))
            if value:
                etree.SubElement(etree.SubElement(p, q("r")), q("t")).text = value

    def test_restore_one_slot_without_rejecting_its_updated_neighbor(self):
        w = self.word
        self.set_original_cell("授信10亿元，受限3亿元")
        loc = w.table + "/2/1"
        w.edit(loc, "授信11亿元")
        w.commit_model()
        report = w.guard()
        hit, = [e for e in report["unit_deletion_review"] if e["loc"] == loc and e["value"] == "3"]
        self.assertEqual(w.accepted(loc), "授信11亿元，受限3亿元")
        self.assertEqual(hit["group"], "restored")
        w.assertI1()

    def test_two_amount_numeric_cell_keeps_new_first_value(self):
        w = self.word
        self.set_original_cell("10亿元，受限3亿元")
        loc = w.table + "/2/1"
        w.edit(loc, "11亿元")
        w.commit_model()
        report = w.guard()
        hit, = [e for e in report["unit_deletion_review"] if e["kind"] == "cell_number"]
        self.assertEqual(w.accepted(loc), "11亿元，受限3亿元")
        self.assertEqual(hit["group"], "restored")
        w.assertI1()

    def test_table_promotion_retains_existing_per_cell_values_and_inserted_period(self):
        w = self.word
        loc = w.table + "/2/1"
        w.edit(loc, "—")
        w.edit(w.table + "/3/1", "48")
        self.add_column(("2032年6月末","15","48","38"))
        w.commit_model()
        report = w.guard()
        self.assertEqual(w.accepted(w.table + "/3/1"), "48")
        current = w.work.docs()[1]
        self.assertTrue(list(current.iter(q("cellIns"))))
        self.assertIn("2032年6月末", visible(w.work.docs()[-1].clean[w.table]))
        hit, = [e for e in report["unit_deletion_review"] if e["loc"] == loc]
        self.assertTrue(hit["position_uncertain"])
        self.assertEqual(hit["group"], "unrestored")
        self.assertEqual(w.accepted(loc), "—")
        self.assertIn("I3", report["invariants"]["failed"])
        w.assertI1()

    def test_safe_empty_inserted_column_still_promotes_and_recovers(self):
        w = self.word
        loc = w.table + "/2/1"
        w.edit(loc, "—")
        self.add_column(("", "", "", ""))
        w.commit_model()
        report = w.guard()
        self.assertEqual(w.accepted(loc), "27")
        self.assertEqual(report["reverted_unit_deletions"][0]["method"], "table")
        w.assertI1()