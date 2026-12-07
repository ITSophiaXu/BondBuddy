import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from docx import Document

from bondbuddy_file_authoring import period_terms
from bondbuddy_file_authoring.direct_batch import InvalidPlan
from bondbuddy_file_authoring.direct_prepare import prepare, save
from bondbuddy_file_authoring.direct_worklist import Workspace
from hashlib import sha256


JUNE = "截至2025年6月末，发行人获得银行授信合计85.00亿元。"


def reporting_periods(dates):
    return [{"end": date} for date in dates]


class PeriodWindowTests(unittest.TestCase):
    def setUp(self):
        area = TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)

    def work(self, source, target, paragraph=JUNE):
        baseline = self.root / "materials" / "baseline.docx"
        baseline.parent.mkdir()
        (self.root / "output").mkdir()
        doc = Document()
        doc.add_heading("授信与财务", level=1)
        doc.add_paragraph(paragraph)
        table = doc.add_table(rows=2, cols=3)
        for i, value in enumerate(("项目", "2022年度", "2025年1-9月")):
            table.cell(0, i).text = value
        for i, value in enumerate(("授信", "85.00", "90.00")):
            table.cell(1, i).text = value
        doc.save(baseline)
        data = {"baseline_path": "materials/baseline.docx",
                "baseline_sha256": sha256(baseline.read_bytes()).hexdigest(),
                "revision_author": "BondBuddy-QA",
                "materials": [{"path": "materials/baseline.docx", "editing_baseline": True,
                               "source_information": {"relation": "same_issuer"}}],
                "source_reporting_periods": reporting_periods(source),
                "target": {"market": "sse", "issuer_name": "合成授信公司",
                           "details": {"target_reporting_periods": reporting_periods(target)}}}
        save(self.root / "input.json", data)
        prepare(self.root)
        return Workspace(self.root)

    def submit(self, workspace, location, original, *, dry=True):
        plan = "scratch/period-test.json"
        save(self.root / plan, {"version": "direct-batch-v1", "operations": [
            {"location": location, "old": original, "new": "", "delete_reason": {"kind": "period_window"}}]})
        return workspace.apply([plan], dry, None)

    def test_june_disclosure_is_retained_when_september_material_is_missing(self):
        work = self.work(["2024-12-31", "2025-06-30"], ["2024-12-31", "2025-09-30"])
        with patch.dict(os.environ, {"BB_DIRECT_PERIOD_WINDOW": "v16"}):
            self.assertTrue(self.submit(work, "docx/p/1", JUNE)["ok"])
        with patch.dict(os.environ):
            os.environ.pop("BB_DIRECT_PERIOD_WINDOW", None)
            with self.assertRaises(InvalidPlan) as caught:
                self.submit(work, "docx/p/1", JUNE, dry=False)
        error = caught.exception.report["errors"][0]
        self.assertEqual(error["code"], "DELETE_PERIOD_STILL_IN_WINDOW")
        self.assertIn("keep_no_material", error["hint"])

    def test_year_that_leaves_the_window_is_eligible_in_its_original_table_column(self):
        src = ["2022-12-31","2023-12-31","2024-12-31","2025-09-30"]
        tgt = ["2023-12-31","2024-12-31","2025-12-31"]
        work = self.work(src, tgt)
        t = period_terms.terms(work.data)
        self.assertEqual({d.isoformat() for d in period_terms.moved_out(t)}, {"2022-12-31"})
        with patch.dict(os.environ, {"BB_DIRECT_PERIOD_WINDOW":"moved_out"}):
            self.assertTrue(self.submit(work, "docx/t/2/1/1", "85.00")["ok"])
            with self.assertRaises(InvalidPlan):
                self.submit(work, "docx/t/2/1/2", "90.00")
        for text in ("2022年度与2025年1-9月", "2022年度及最近一期末", "2022年12月02日",
                     "2022年度和2021年度", "最近一期末", "没有期间的授信说明"):
            with self.subTest(text=text):
                self.assertFalse(period_terms.period_window_ok(text,t))
        self.assertTrue(period_terms.period_window_ok("2022年度的授信余额。",t))

    def test_append_rolls_nothing_out(self):
        work = self.work(["2024-12-31"], ["2024-12-31","2025-06-30"])
        t = period_terms.terms(work.data)
        self.assertEqual(period_terms.moved_out(t), frozenset())
        self.assertFalse(period_terms.period_window_ok("2024年度",t))
