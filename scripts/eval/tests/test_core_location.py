import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.eval.scorers.update import align, core, docx_model, score
from scripts.eval.tests.test_update_docx_model import document, fixture, write_document


METRIC = {"key": "consolidated.total_assets", "label": "资产总计", "aliases": ["总资产"],
          "scope": "consolidated", "period_kind": "stock", "unit": "CNY_10K"}
TARGET = "2026-06-30"
SECTION = "第一章 财务信息"
CAPTION = "主要财务指标表（单位：万元）"
LABEL = "资产总计"
VALUE = "20000.00"


def manuscript(path, *, section=SECTION, caption=CAPTION, date=TARGET, label=LABEL, value=VALUE, copies=1, labels=None):
    doc, body = document()
    fixture.paragraph(body, section, "Heading1")
    for row_label in (labels if labels is not None else (label,) * copies):
        fixture.paragraph(body, caption)
        fixture.table(body, [("项目", date), (row_label, value)], [2400, 2400])
    return write_document(path, doc)


class CoreLocationTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.gold_path = manuscript(self.root / "gold.docx")
        self.base_path = manuscript(self.root / "base.docx", date="2025-12-31", value="5000.00")
        self.base = docx_model.read_docx(self.base_path)
        gold = docx_model.read_docx(self.gold_path)
        hits = align.find_metric_positions(gold, labels=[LABEL], period={"end": TARGET},
                                           scope="consolidated", metrics=[METRIC])
        self.assertEqual(len(hits), 1)
        self.case = {"case_id": "sample", "pending_policy": "other", "inputs": {"source_cutoff": "2025-12-31"}}
        position = {"pos_id": "asset-table", "kind": hits[0]["kind"], "anchor": hits[0]["anchor"]}
        self.ledger = {"status": "frozen", "case_id": "sample", "periods": {
            "stock_target": TARGET, "flow_target": {"start": "2026-01-01", "end": TARGET}},
            "metrics": [{"key": METRIC["key"], "applicability": "applicable", "verification_status": "verified",
                         "expected": {"value": VALUE, "unit": "CNY_10K", "decimal_places": 2},
                         "positions": [position]}]}

    def verdict(self, **changes):
        path = manuscript(self.root / "output.docx", **changes)
        output = docx_model.read_docx(path)
        result = core.evaluate_core(self.case, self.ledger, self.base, output, metrics=[METRIC])
        self.assertEqual(len(result["verdicts"]), 1)
        return result["verdicts"][0]

    def assert_located(self, verdict, code, correct):
        self.assertEqual((verdict["verdict"], verdict["correct"]), (code, correct))
        self.assertIsNone(verdict["locate_failure"])
        self.assertEqual(verdict["candidates"], [])
        self.assertIsNotNone(verdict["locator"])

    def assert_missed(self, verdict, failure):
        self.assertIn(verdict["verdict"], ("CORE_MISSING", "CORE_UNDECIDED"))
        self.assertIsNone(verdict["correct"])
        self.assertIsNone(verdict["locator"])
        self.assertEqual(verdict["locate_failure"], failure)
        self.assertIsInstance(verdict["candidates"], list)
        for candidate in verdict["candidates"]:
            self.assertTrue(candidate["anchor"])
            self.assertTrue(candidate["locator"])
            self.assertTrue(candidate["actual"])
            self.assertTrue(candidate["relaxed"])

    def test_row_unit_overrides_caption_unit(self):
        verdict = self.verdict(label="资产总计（亿元）", value="2.00")
        self.assert_located(verdict, "CORE_CORRECT", True)
        self.assertIn("unit", verdict["equivalent_forms"])

    def test_equal_period_spellings_bind_only_the_target_column(self):
        for date in ("2026年6月30日", TARGET, "2026年6月末", "2026.6.30"):
            with self.subTest(date=date):
                verdict = self.verdict(date=date)
                self.assert_located(verdict, "CORE_CORRECT", True)
                if date != TARGET:
                    self.assertIn("date", verdict["equivalent_forms"])

    def test_wrong_value_at_exact_location_stays_wrong(self):
        self.assert_located(self.verdict(value="22222.00"), "CORE_WRONG", False)

    def test_caption_substitution_offers_the_same_cell_for_either_value(self):
        for value in (VALUE, "22222.00"):
            with self.subTest(value=value):
                verdict = self.verdict(caption=CAPTION.replace("主要", "首要"), value=value)
                self.assert_missed(verdict, "table_not_found")
                candidates = verdict["candidates"]
                self.assertEqual(len(candidates), 1)
                self.assertEqual(candidates[0]["relaxed"], ["table_caption"])
                self.assertEqual(candidates[0]["actual"]["value"], value)

    def test_duplicate_caption_changes_occurrence_and_retains_both_cells_for_review(self):
        verdict = self.verdict(copies=2)
        self.assert_missed(verdict, "table_occurrence_changed")
        candidates = verdict["candidates"]
        self.assertEqual(len({entry["locator"]["table"] for entry in candidates}), 2)
        self.assertTrue(all(entry["relaxed"] == ["table_occurrence"] for entry in candidates))

    def test_same_number_in_another_section_is_only_a_candidate(self):
        verdict = self.verdict(section="第五章 其他资料")
        self.assertIn(verdict["verdict"], ("CORE_MISSING", "CORE_UNDECIDED"))
        self.assertIsNone(verdict["correct"])
        self.assertEqual(verdict["locate_failure"], "section_not_found")
        self.assertEqual([entry["relaxed"] for entry in verdict["candidates"]], [["section"]])

    def test_same_number_from_wrong_period_or_scope_is_never_promoted(self):
        for change, failure in (({"date": "2025-12-31"}, "period_column_not_found"),
                                ({"date": "母公司 " + TARGET}, "scope_mismatch")):
            with self.subTest(failure=failure):
                self.assert_missed(self.verdict(**change), failure)

    def test_same_number_in_another_metric_reports_missing_label(self):
        self.assert_missed(self.verdict(label="存货"), "row_label_not_found")


    def test_caption_and_column_currency_declarations_convert_yuan_and_hundred_million(self):
        for unit, value in (("元", "200000000.00"), ("亿元", "2.00")):
            for field in ("caption", "column"):
                with self.subTest(field=field, unit=unit):
                    changes = ({"caption": CAPTION.replace("万元", unit)} if field == "caption"
                               else {"date": TARGET + f"（{unit}）"})
                    verdict = self.verdict(**changes, value=value)
                    self.assert_located(verdict, "CORE_CORRECT", True)
                    self.assertIn("unit", verdict["equivalent_forms"])

    def test_unknown_row_currency_cannot_be_interpreted_as_yuan(self):
        verdict = self.verdict(label="资产总计（美元）", value="200000000.00")
        self.assert_missed(verdict, "unit_unparsed")


    def test_explicit_unsupported_column_unit_blocks_the_table_default(self):
        for unit in ("美元", "百万元"):
            with self.subTest(unit=unit):
                verdict = self.verdict(date=f"{TARGET}（单位：{unit}）")
                self.assertIn(verdict["verdict"], ("CORE_MISSING", "CORE_UNDECIDED"))
                self.assertIsNone(verdict["correct"])
                self.assertEqual(verdict["locate_failure"], "unit_unparsed")
                self.assertIsInstance(verdict["candidates"], list)

    def test_relaxed_candidate_identifies_each_changed_axis(self):
        verdict = self.verdict(caption=CAPTION.replace("主要", "首要"), section="第五章 其他资料")
        self.assertIn(verdict["verdict"], ("CORE_MISSING", "CORE_UNDECIDED"))
        self.assertIsNone(verdict["correct"])
        self.assertTrue(verdict["locate_failure"])
        candidates = verdict["candidates"]
        self.assertEqual(len(candidates), 1)
        self.assertCountEqual(candidates[0]["relaxed"], ["table_caption", "section"])

    def test_invalid_calendar_date_has_its_own_diagnostic(self):
        self.assert_missed(self.verdict(date="2026年2月30日"), "date_unparsed")

    def test_legacy_period_only_column_and_ordinal_anchor(self):
        anchor = self.ledger["metrics"][0]["positions"][0]["anchor"]
        for field in ("table_occurrence", "table_occurrences", "row_occurrences", "column_occurrences"):
            anchor.pop(field)
        anchor["column"] = {"period": {"end": TARGET}}
        for has_caption in (True, False):
            with self.subTest(has_caption=has_caption):
                if not has_caption:
                    del anchor["table_caption"]
                self.assert_located(self.verdict(date="2026.6.30"), "CORE_CORRECT", True)
                self.assert_missed(self.verdict(date="2025-12-31"), "period_column_not_found")

    def test_table_rank_change_with_the_same_number_of_tables(self):
        # Both frozen tables share a caption. The target row moves from the first to the second.
        position = self.ledger["metrics"][0]["positions"][0]
        gold_path = manuscript(self.root / "multi.docx", labels=(LABEL, "存货"))
        hits = align.find_metric_positions(docx_model.read_docx(gold_path), labels=[LABEL], period={"end": TARGET},
                                           scope="consolidated", metrics=[METRIC])
        self.assertEqual(len(hits), 1)
        position["anchor"] = hits[0]["anchor"]
        self.assertEqual((position["anchor"]["table_occurrence"], position["anchor"]["table_occurrences"]), (1, 2))
        verdict = self.verdict(labels=("存货", LABEL))
        self.assert_missed(verdict, "table_occurrence_changed")
        candidates = verdict["candidates"]
        self.assertEqual([entry["relaxed"] for entry in candidates], [["table_occurrence"]])
        self.assertEqual(candidates[0]["anchor"]["table_occurrence"], 2)

    def test_published_core_rows_scorecard_and_evidence_agree(self):
        output = manuscript(self.root / "output.docx", date="2025-12-31")
        base_hash = score.file_hash(self.base_path)
        expected = {"case_id": "sample", "items": [], "target": {"stock": TARGET},
                    "sources": {"historical_sha256": base_hash}}
        def ruler(name, data):
            path = self.root / name
            path.write_text(json.dumps(data), encoding="utf-8")
            return {"path": path, "sha256": score.file_hash(path)}
        job = {"case": self.case, "base_path": self.base_path, "base_sha256": base_hash,
               "output_paths": {"clean": output}, "expected": ruler("expected.json", expected),
               "core": ruler("ledger.json", self.ledger), "debug_id": "debug-synthetic", "stage": self.root,
               "scores_ref": "private://scores/debug/sample/locations", "ignore_sha256": None,
               "page_receipts": [{"case_id": "sample", "role": role, "sha256": score.file_hash(path),
                                  "renderer": "LibreOffice 24.2", "pages": 1}
                                 for role, path in (("base", self.base_path), ("output", output))]}
        card = score.score_document(job, metrics=[METRIC], issuer_disclosure=None)["scorecard"]
        evidence = json.loads((self.root / "evidence.json").read_bytes())
        rows = [json.loads(line) for line in (self.root / "core.jsonl").read_bytes().splitlines()]
        self.assertEqual(len(rows), 1)
        self.assert_missed(rows[0], "period_column_not_found")
        self.assertEqual(card["core"]["missing"], 1)
        self.assertEqual(card["core"]["locate_failures"], {"period_column_not_found": 1})
        self.assertEqual(evidence["core_locate_failures"], card["core"]["locate_failures"])
