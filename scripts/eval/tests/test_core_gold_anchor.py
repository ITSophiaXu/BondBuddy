"""Binding a legacy unit-only anchor to a title in the verified reference."""
import copy
import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.eval.scorers.update import align, docx_model, score
from scripts.eval.tests.test_core_location import LABEL, METRIC, SECTION, TARGET, VALUE, manuscript
from scripts.eval.tests.test_update_docx_model import document, fixture, write_document


HISTORICAL_TITLE = "表1-1 合成蓝色项目汇总"
GOLD_TITLE = "表1-1 合成绿色项目汇总"
OTHER_TITLE = "表1-1 合成橙色项目汇总"
OLD_DATE = "2025-12-31"
NOTE = "单位：万元"


def separate_title(path, title, *, section=SECTION, date=TARGET, value=VALUE, introduction=None, caption=NOTE):
    doc, body = document()
    fixture.paragraph(body, section, "Heading1")
    if introduction:
        fixture.paragraph(body, introduction)
    fixture.paragraph(body, title)
    fixture.paragraph(body, caption)
    fixture.table(body, [("项目", date), (LABEL, value)], [2400, 2400])
    return write_document(path, doc)


class CoreGoldAnchorTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.base = separate_title(self.root / "base.docx", HISTORICAL_TITLE, date=OLD_DATE, value="50.00")
        self.gold = separate_title(self.root / "gold.docx", GOLD_TITLE)
        self.output = self.root / "output.docx"
        self.case = {"case_id": "sample", "pending_policy": "other", "inputs": {"source_cutoff": OLD_DATE}}
        self.position = self.freeze_position(self.gold)
        self.assertEqual(self.position["anchor"]["table_caption"], NOTE)
        self.assertNotIn("disclosure_title", self.position)

    def freeze_position(self, path):
        hit, = align.find_metric_positions(docx_model.read_docx(path), labels=[LABEL], period={"end": TARGET},
                                           scope=METRIC["scope"], metrics=[METRIC])
        return {"pos_id": "asset-table", "kind": hit["kind"], "anchor": hit["anchor"],
                "locator": hit["locator"], "gold_number": hit["number"], "gold_result": "agrees"}

    def ruler(self, name, data):
        path = self.root / name
        path.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
        return {"path": path, "sha256": score.file_hash(path)}

    def score_row(self, output, *, verified_gold=True, supplied_gold=None):
        sources = {"historical_sha256": score.file_hash(self.base)}
        if verified_gold:
            sources["gold_sha256"] = score.file_hash(self.gold)
        expected = {"case_id": "sample", "items": [], "target": {"stock": TARGET}, "sources": sources,
                    "period_alignment": "separate_tenure", "text_locations": {}, "text_changes": []}
        ledger = {"status": "frozen", "case_id": "sample", "periods": {
            "stock_target": TARGET, "flow_target": {"start": "2026-01-01", "end": TARGET}},
            "metrics": [{"key": METRIC["key"], "applicability": "applicable", "verification_status": "verified",
                         "expected": {"value": VALUE, "unit": "CNY_10K", "decimal_places": 2},
                         "positions": [self.position]}]}
        job = {"case": self.case, "base_path": self.base, "base_sha256": sources["historical_sha256"],
               "output_paths": {"clean": output}, "expected": self.ruler("expected.json", expected),
               "core": self.ruler("ledger.json", ledger), "stage": self.root, "debug_id": "debug-synthetic",
               "scores_ref": "private://scores/debug/sample/anchor", "ignore_sha256": None}
        if verified_gold:
            job["gold_path"] = supplied_gold or self.gold
        # The suite checks position binding and does not render these synthetic manuscripts.
        with patch.object(score, "_page_counts", return_value={}):
            score.score_document(job, metrics=[METRIC], issuer_disclosure=None)
        row, = (self.root / "core.jsonl").read_text(encoding="utf-8").splitlines()
        return json.loads(row)

    def assert_completed(self, row):
        digest = hashlib.sha256(GOLD_TITLE.encode("utf-8")).hexdigest()[:8]
        self.assertEqual(row.get("anchor_completed_from"), "gold")
        self.assertEqual(row.get("anchor_completed_title_sha256_8"), digest)
        self.assertNotIn(GOLD_TITLE, json.dumps(row, ensure_ascii=False))

    def assert_no_completion(self, row):
        self.assertNotIn("anchor_completed_from", row)
        self.assertNotIn("anchor_completed_title_sha256_8", row)

    def assert_candidate(self, row, reason):
        self.assertIsNone(row["correct"])
        self.assertIsNone(row["locator"])
        self.assertEqual(row["locate_failure"], reason)
        self.assertEqual(len(row["candidates"]), 1)
        return row["candidates"][0]

    def test_self_and_changed_amount_bind_to_the_same_gold_location(self):
        for amount, code in ((VALUE, "CORE_CORRECT"), ("12345.00", "CORE_WRONG")):
            with self.subTest(amount=amount):
                output = self.gold if amount == VALUE else separate_title(self.output, GOLD_TITLE, value=amount)
                row = self.score_row(output)
                self.assertEqual((row["verdict"], row["correct"]), (code, amount == VALUE))
                self.assertEqual(row["locator"], self.position["locator"])
                self.assertEqual(row["candidates"], [])
                self.assert_completed(row)

    def test_historical_and_other_substituted_titles_only_give_candidates(self):
        for title in (HISTORICAL_TITLE, OTHER_TITLE):
            with self.subTest(title=title):
                row = self.score_row(separate_title(self.output, title))
                candidate = self.assert_candidate(row, "table_not_found")
                self.assertEqual(candidate["relaxed"], ["table_caption"])
                self.assert_completed(row)

    def test_common_explanation_above_the_physical_title_cannot_bind_substituted_titles(self):
        intro = "本期财务数据说明"
        self.base = separate_title(self.base, HISTORICAL_TITLE, introduction=intro, date=OLD_DATE, value="50.00")
        self.gold = separate_title(self.gold, GOLD_TITLE, introduction=intro)
        self.position = self.freeze_position(self.gold)
        self.assertEqual(self.position["anchor"]["table_caption"], NOTE)
        self.assertEqual(docx_model.read_docx(self.gold)["tables"][0]["title"], GOLD_TITLE)
        for title in (GOLD_TITLE, OTHER_TITLE, HISTORICAL_TITLE):
            with self.subTest(title=title):
                output = self.gold if title == GOLD_TITLE else separate_title(self.output, title, introduction=intro)
                row = self.score_row(output)
                if title == GOLD_TITLE:
                    self.assertEqual((row["verdict"], row["correct"]), ("CORE_CORRECT", True))
                    self.assertEqual(row["locator"], self.position["locator"])
                else:
                    candidate = self.assert_candidate(row, "table_not_found")
                    self.assertEqual(candidate["relaxed"], ["table_caption"])
                self.assert_completed(row)

    def test_punctuation_alone_cannot_trigger_reference_title_completion(self):
        for source in ("manuscript", "frozen_anchor"):
            with self.subTest(source=source):
                if source == "manuscript":
                    self.gold = separate_title(self.gold, "合并资产负债表", caption="，")
                    self.position = self.freeze_position(self.gold)
                    self.assertEqual(self.position["anchor"]["table_caption"], "，")
                else:
                    self.gold = separate_title(self.gold, GOLD_TITLE)
                    self.position = self.freeze_position(self.gold)
                    self.position["anchor"]["table_caption"] = "，"
                self.assert_no_completion(self.score_row(self.gold))

    def test_caption_only_candidate_precedes_a_namesake_in_another_section(self):
        for other_label in ("合成独立行", LABEL):
            with self.subTest(other_label=other_label):
                doc, body = document()
                for section, title, label in ((SECTION, OTHER_TITLE, LABEL),
                                              ("第二章 合成资料", GOLD_TITLE, other_label)):
                    fixture.paragraph(body, section, "Heading1")
                    fixture.paragraph(body, title)
                    fixture.paragraph(body, NOTE)
                    fixture.table(body, [("项目", TARGET), (label, VALUE)], [2400, 2400])
                row = self.score_row(write_document(self.output, doc))
                candidate = self.assert_candidate(row, "table_not_found")
                self.assertEqual(candidate["relaxed"], ["table_caption"])
                self.assertEqual(candidate["anchor"]["section"], self.position["anchor"]["section"])
                self.assertEqual(candidate["locator"], self.position["locator"])
                self.assert_completed(row)

    def test_gold_title_in_another_section_only_gives_a_candidate(self):
        row = self.score_row(separate_title(self.output, GOLD_TITLE, section="第二章 其他资料"))
        candidate = self.assert_candidate(row, "section_not_found")
        self.assertEqual(candidate["relaxed"], ["section"])
        self.assert_completed(row)

    def test_verified_reference_sha_is_required(self):
        other = separate_title(self.output, HISTORICAL_TITLE)
        with self.assertRaisesRegex(ValueError, "^SCORE_TEXT_REFERENCE_TAMPERED$"):
            self.score_row(other, supplied_gold=other)

    def test_without_a_reference_historical_title_binding_still_applies(self):
        restored = self.score_row(separate_title(self.output, HISTORICAL_TITLE), verified_gold=False)
        self.assertEqual(restored["verdict"], "CORE_CORRECT")
        self.assert_no_completion(restored)
        changed = self.score_row(self.gold, verified_gold=False)
        self.assert_candidate(changed, "table_not_found")
        self.assert_no_completion(changed)

    def test_existing_frozen_title_is_authoritative_in_both_representations(self):
        for representation in ("caption", "disclosure"):
            with self.subTest(representation=representation):
                self.position = self.freeze_position(self.gold)
                if representation == "caption":
                    self.position["anchor"]["table_caption"] = HISTORICAL_TITLE
                else:
                    self.position["disclosure_title"] = {"text": HISTORICAL_TITLE}
                changed = self.score_row(self.gold)
                self.assert_candidate(changed, "table_not_found")
                self.assert_no_completion(changed)
                retained = self.score_row(separate_title(self.output, HISTORICAL_TITLE))
                self.assertEqual((retained["verdict"], retained["correct"]), ("CORE_CORRECT", True))
                self.assertEqual(retained["locator"], self.position["locator"])
                self.assert_no_completion(retained)

    def test_wrong_physical_part_table_row_or_cell_cannot_supply_a_title(self):
        restored = separate_title(self.output, HISTORICAL_TITLE)
        for field in ("part", "table", "row", "cell"):
            with self.subTest(field=field):
                self.position = self.freeze_position(self.gold)
                loc = self.position["locator"]
                loc[field] = "word/header1.xml" if field == "part" else loc[field] + 1
                row = self.score_row(restored)
                self.assert_candidate(row, "table_not_found")
                self.assert_no_completion(row)

    def test_gold_with_wrong_period_cannot_supply_a_title(self):
        self.gold = separate_title(self.root / "previous.docx", GOLD_TITLE, date=OLD_DATE)
        row = self.score_row(separate_title(self.output, HISTORICAL_TITLE))
        self.assert_candidate(row, "table_not_found")
        self.assert_no_completion(row)

    def test_two_gold_cells_at_the_same_coordinates_cannot_supply_a_title(self):
        restored = separate_title(self.output, HISTORICAL_TITLE)
        read = docx_model.read_docx

        def duplicate_gold_table(path):
            model = read(path)
            if path == self.gold:
                # Model two hits for one physical key, both with the very same title and amount.
                model["tables"].append(copy.deepcopy(model["tables"][0]))
                hits = align.find_metric_positions(model, labels=[LABEL], period={"end": TARGET},
                                                   scope=METRIC["scope"], metrics=[METRIC])
                matches = [hit for hit in hits if hit["locator"] == self.position["locator"]
                           and hit["anchor"]["column"]["period"] == {"end": TARGET}]
                self.assertEqual(len(matches), 2)
            return model

        with patch.object(docx_model, "read_docx", side_effect=duplicate_gold_table):
            row = self.score_row(restored)
        self.assert_candidate(row, "table_not_found")
        self.assert_no_completion(row)

    def test_a_history_projected_locator_is_never_attributed_to_gold(self):
        self.position["target_projected_from_history"] = True
        self.position["old_number"] = self.position.pop("gold_number")
        self.position.pop("gold_result")
        row = self.score_row(self.gold)
        self.assertIsNone(row["correct"])
        self.assertIsNone(row["locator"])
        self.assert_no_completion(row)

    def test_damaged_unit_note_and_changed_business_title_have_distinct_reasons(self):
        title = "合并利润表（单位：万元）"
        self.gold = manuscript(self.root / "with-note.docx", caption=title)
        self.position = self.freeze_position(self.gold)
        for caption, failure in (("合并利润表位：万元）", "unit_unparsed"),
                                 ("合并现金流量表（单位：万元）", "table_not_found")):
            with self.subTest(caption=caption):
                row = self.score_row(manuscript(self.output, caption=caption))
                self.assert_candidate(row, failure)
                self.assert_no_completion(row)
