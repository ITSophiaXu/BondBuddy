"""A separate currency note must not hide a changed substantive table caption."""
import copy
import unittest

from scripts.eval.tests import test_update_core as fixtures


class UnitCaptionBindingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.CoreLedgerTest.setUpClass()

    def test_equal_amount_in_renamed_table_below_identical_unit_note_is_only_a_candidate(self):
        for note in ("单位：万元", "万元", "单位：万元、倍"):
            with self.subTest(note=note):
                self.assert_changed_title_is_candidate(note)

    def assert_changed_title_is_candidate(self, note):
        ledger = fixtures.CoreLedgerTest()
        ledger.gold = copy.deepcopy(ledger.gold)
        table = next(t for t in ledger.gold["tables"] if "合并资产负债表" in t["caption"])
        table.update(caption=note, title="合并资产负债表")
        row = ledger.freeze("total_assets", "100.00")
        position = next(p for p in row["positions"] if p["kind"] == "table_cell"
                        and p["anchor"]["table_ordinal"] == table["ordinal"])
        position["disclosure_title"] = {"text": table["title"], "locator": table["locator"]}
        row["positions"] = [position]
        output = copy.deepcopy(ledger.gold)
        changed = next(t for t in output["tables"] if t["locator"] == table["locator"])
        changed["title"] = "合并资产负债表附表"

        verdict, = ledger.score([row], output)["verdicts"]
        self.assertEqual(verdict["verdict"], "CORE_MISSING")
        self.assertEqual(verdict["locate_failure"], "table_not_found")
        self.assertEqual([c["relaxed"] for c in verdict["candidates"]], [["table_caption"]])
        self.assertIsNone(verdict["locator"])
