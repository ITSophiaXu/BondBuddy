import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile
from zlib import error as ZlibError

from scripts.eval.fixtures.synthetic.make_fixture import make_fixture
from scripts.eval.scorers.update.score import _page_counts, _quality_summary, file_hash, score_document


class QualitySummaryTest(unittest.TestCase):
    def test_unreadable_output_member_fails_the_output_gate_and_keeps_a_scorecard(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = make_fixture(root)
            base, output = files["historical.docx"], files["gold.docx"]
            original_hash = file_hash(base)
            expected = root / "expected.json"
            expected.write_text(json.dumps({"case_id": "sample", "items": [], "target": {"stock": "2026-06-30"},
                                            "sources": {"historical_sha256": original_hash}}), encoding="utf-8")
            job = {"case": {"case_id": "sample", "pending_policy": "other"}, "base_path": base,
                   "base_sha256": original_hash, "output_paths": {"clean": output}, "stage": root,
                   "debug_id": "debug-synthetic", "scores_ref": "private://scores/debug/sample/invalid",
                   "expected": {"path": expected, "sha256": file_hash(expected)}, "ignore_sha256": None}
            real_read = ZipFile.read
            def read(archive, member, *args, **kwargs):
                if Path(archive.filename) == output and getattr(member, "filename", member) == "word/document.xml":
                    raise ZlibError("synthetic decoder failure")
                return real_read(archive, member, *args, **kwargs)
            with patch.object(ZipFile, "read", read):
                card = score_document(job, metrics=[], issuer_disclosure=None)["scorecard"]
            self.assertEqual(card["verdict"], "fail")
            self.assertEqual(card["hard_gates"]["required_outputs"], "fail")
            self.assertEqual(card["hard_gates"]["structure_preserved"], "not_run")
            evidence = json.loads((root / "evidence.json").read_bytes())
            self.assertEqual(evidence["gate_codes"]["required_outputs"], ["GATE_REQUIRED_OUTPUTS_MISSING"])

    def test_only_a_case_bound_writer_receipt_satisfies_the_page_rule(self):
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "synthetic"
            src.write_bytes(b"synthetic-page-evidence")
            receipt = {"case_id": "sample", "role": "base", "sha256": file_hash(src),
                       "renderer": "LibreOffice 24.2.7.2", "pages": 49}
            with patch("scripts.eval.scorers.update.score._render_pages", return_value=None) as render:
                for bad in ({"renderer": "manual estimate"}, {"case_id": "other"}, {"role": "base-estimate"},
                            {"sha256": "0"*64}, {"renderer": ""}, {"pages": True}):
                    with self.subTest(bad=bad):
                        self.assertIsNone(_page_counts(src, src, [{**receipt, **bad}], tmp, "sample")["base"])
                self.assertEqual(render.call_count, 6)
                self.assertEqual(_page_counts(src, src, [receipt], tmp, "sample")["base"], 49)
                self.assertEqual(render.call_count, 6)

    def test_rates_keep_their_own_denominators_and_deduplicate_the_printed_marker(self):
        loc = {"part": "word/document.xml", "paragraph": 1}
        at_marker = {**loc, "start": 2, "end": 5}
        doc = {"paragraphs": [{"text": "合计【X】，复核【待人工确认】。", "locator": loc}], "tables": []}
        def row(expect, state, *, dim="number", strength="strict", **more):
            return {"dimension": dim, "expect": expect, "strength": strength, "state": state,
                    "good": state in {"changed_ok", "retained", "covered"}, "detail": {}, **more}
        changes = [
            row("change", "marked_pending", source="found", locator=at_marker, detail={"new": {"marker": "【X】"}}),
            row("insert", "changed_ok"), row("delete", "missed", stale=True),
            row("retain", "extra_change", history=True), row("retain", "retained"),
            row("reword", "covered", dim="text", strength="soft"), row("reword", "not_covered", dim="text", strength="soft"),
        ]
        core = {"verdicts": [
            {"verdict": "CORE_PENDING_MARKED", "correct": False, "applicability": "applicable", "locator": at_marker},
            {"verdict": "CORE_PENDING_EXPECTED_MISSING", "correct": False, "applicability": "not_derivable"},
            {"verdict": "CORE_RETAINED_AS_EXPECTED", "correct": True, "applicability": "not_derivable"},
            {"verdict": "CORE_UNDECIDED", "correct": None, "applicability": "unresolved"},
        ], "stale_hits": [{}], "unparsed_stale": []}
        _, dimensions, summary, scores, bases, _ = _quality_summary(changes, core, doc, {}, None)
        self.assertEqual((summary["correct"], summary["positions"], bases["core_check_positions"]), (1, 4, 3))
        self.assertEqual((scores["change_coverage"], scores["change_accuracy"]), (2/3, 1/3))
        self.assertEqual((scores["soft_coverage"], scores["retention_rate"], scores["history_altered_count"]), (.5, .5, 1))
        self.assertEqual((scores["core_metric_accuracy"], scores["pending_miss_rate"], scores["pending_mislabel_rate"]),
                         (1/3, .5, .5))
        self.assertEqual((bases["markers"], bases["mislabeled_markers"], bases["missed_stale"]), (2, 1, 1))
        self.assertEqual((dimensions["text"]["soft"], dimensions["number"]["strict_changes"]), (2, 3))
        self.assertIsNone(dimensions["format"]["change_coverage"])
