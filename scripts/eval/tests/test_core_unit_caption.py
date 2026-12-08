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

    def test_self_contained_cell_keeps_its_position_across_display_units(self):
        from scripts.eval.core import draft_core
        from scripts.eval.scorers.update import align

        ledger = fixtures.CoreLedgerTest()
        original = copy.deepcopy(ledger.gold)
        location = ledger.change_cell(original, "资产总计", "截至2026年6月末，合并总资产为100.00万元。")
        table = next(t for t in original["tables"] if t["locator"]["table"] == location["table"])
        table.update(title="合并资产负债表（万元）", caption="合并资产负债表（万元）")
        positions, _ = draft_core.collect_positions(ledger.base, original, ledger.catalog["total_assets"],
                                                    "2025-12-31", "2026-06-30", align.find_metric_positions)
        frozen = next(p for p in positions if "cell_paragraph" in p["anchor"])
        row = dict(ledger.freeze("total_assets", "100.00"), positions=[dict(frozen, pos_id="cell-prose")])
        for title, row_unit, expected in (("合并资产负债表（亿元）", "", "CORE_CORRECT"),
                                          ("合并资产负债表（万元）", "（亿元）", "CORE_CORRECT"),
                                          ("合并资产负债附表（亿元）", "", "CORE_MISSING")):
            with self.subTest(title=title, row_unit=row_unit):
                output = copy.deepcopy(original)
                changed = next(t for t in output["tables"] if t["locator"] == table["locator"])
                changed.update(title=title, caption=title)
                asset = next(r for r in changed["rows"] if r["label"] == "资产总计")
                asset["label"] += row_unit
                asset["cells"][0]["text"] = asset["label"]
                verdict, = ledger.score([row], output)["verdicts"]
                self.assertEqual(verdict["verdict"], expected)
                if expected == "CORE_CORRECT":
                    self.assertIn("unit", verdict["equivalent_forms"])
                    self.assertEqual(verdict["locator"]["cell"], location["cell"])
                else:
                    self.assertEqual([c["relaxed"] for c in verdict["candidates"]], [["table_caption"]])

    def test_explicit_foreign_or_unknown_units_do_not_inherit_the_currency_default(self):
        from scripts.eval.tests.test_core_location import CAPTION, CoreLocationTest, TARGET

        example = CoreLocationTest()
        example.setUp()
        self.addCleanup(example.doCleanups)
        for changes in ({"date": TARGET + "（USD）"}, {"date": TARGET + "（HKD）"},
                        {"caption": CAPTION.replace("万元", "美元")},
                        {"caption": CAPTION.replace("万元", "百万元")}):
            with self.subTest(changes=changes):
                verdict = example.verdict(**changes)
                self.assertIn(verdict["verdict"], ("CORE_MISSING", "CORE_UNDECIDED"))
                self.assertIsNone(verdict["correct"])
                self.assertEqual(verdict["locate_failure"], "unit_unparsed")

    def test_freeze_and_score_separate_titles_without_financial_keywords(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from scripts.eval.core import draft_core
        from scripts.eval.scorers.update import align, docx_model
        from scripts.eval.tests.test_update_docx_model import document, fixture, write_document

        ledger = fixtures.CoreLedgerTest()
        with TemporaryDirectory() as tmp:
            def model(title, date):
                doc, body = document()
                fixture.paragraph(body, "第一章 财务信息", "Heading1")
                fixture.paragraph(body, title)
                fixture.paragraph(body, "单位：万元")
                fixture.table(body, [("项目", date), ("资产总计", "100.00")], [2400, 2400])
                return docx_model.read_docx(write_document(Path(tmp) / "probe.docx", doc))

            base = model("资产结构表", "2025-12-31")
            gold = model("资产结构表", "2026-06-30")
            changed = model("资产构成表", "2026-06-30")
            positions, _ = draft_core.collect_positions(base, gold, ledger.catalog["total_assets"],
                                                        "2025-12-31", "2026-06-30", align.find_metric_positions)
            self.assertEqual(len(positions), 1)
            position = dict(positions[0], pos_id="note-caption")
            row = dict(ledger.freeze("total_assets", "100.00"), positions=[position])
            self.assertEqual(ledger.score([row], gold, base=base)["verdicts"][0]["verdict"], "CORE_CORRECT")
            verdict, = ledger.score([row], changed, base=base)["verdicts"]
            self.assertEqual(verdict["verdict"], "CORE_MISSING")
            self.assertEqual(verdict["locate_failure"], "table_not_found")
            self.assertEqual([c["relaxed"] for c in verdict["candidates"]], [["table_caption"]])
            self.assertEqual(position["disclosure_title"]["text"], "资产结构表")

            # An old unit-only anchor can recover the title from the corresponding historical table.
            legacy = dict(position)
            legacy.pop("disclosure_title")
            row["positions"] = [legacy]
            self.assertEqual(ledger.score([row], gold, base=base)["verdicts"][0]["verdict"], "CORE_CORRECT")
            self.assertEqual(ledger.score([row], changed, base=base)["verdicts"][0]["verdict"], "CORE_MISSING")
            # With neither a frozen nor a historical title, the new title needs review.
            unknown = copy.deepcopy(base)
            unknown["tables"] = []
            verdict, = ledger.score([row], changed, base=unknown)["verdicts"]
            self.assertIn(verdict["verdict"], ("CORE_MISSING", "CORE_UNDECIDED"))
            self.assertIsNone(verdict["correct"])
            self.assertTrue(verdict["candidates"])

    def test_parent_narrative_does_not_satisfy_consolidated_disclosure(self):
        ledger = fixtures.CoreLedgerTest()
        gold = copy.deepcopy(ledger.gold)
        subject = next(p for p in gold["paragraphs"] if "分别为" in p["text"])
        subject["text"] = "截至2026年6月末，合并资产总计为100.00万元。"
        ledger.gold = gold
        row = ledger.freeze("total_assets", "100.00")
        row["positions"] = [p for p in row["positions"] if p["kind"] == "narrative_number"]
        self.assertEqual(len(row["positions"]), 1)
        output = copy.deepcopy(gold)
        paragraph = next(p for p in output["paragraphs"] if p["locator"] == subject["locator"])
        paragraph["text"] = paragraph["text"].replace("合并", "母公司")
        verdict, = ledger.score([row], output)["verdicts"]
        self.assertEqual(verdict["verdict"], "CORE_MISSING")
        self.assertEqual(verdict["locate_failure"], "scope_mismatch")

    def test_explicit_units_and_unresolved_dates_in_body_and_cell_prose(self):
        from scripts.eval.core import draft_core
        from scripts.eval.scorers.update import align

        ledger = fixtures.CoreLedgerTest()
        ledger.catalog = {**ledger.catalog, "total_assets": dict(ledger.catalog["total_assets"], unit="CNY_10K")}
        ledger.metrics = list(ledger.catalog.values())
        original = "截至2026年6月末，合并资产总计为100.00万元。"
        for cell in (False, True):
            with self.subTest(cell=cell):
                def manuscript(text):
                    doc = copy.deepcopy(ledger.gold)
                    if cell:
                        ledger.change_cell(doc, "资产总计", text)
                    else:
                        p = next(p for p in doc["paragraphs"] if "分别为" in p["text"])
                        p["text"] = text
                    return doc

                gold = manuscript(original)
                positions, _ = draft_core.collect_positions(ledger.base, gold, ledger.catalog["total_assets"],
                                                            "2025-12-31", "2026-06-30", align.find_metric_positions)
                frozen = next(p for p in positions if p["kind"] == "narrative_number"
                              and ("cell_paragraph" in p["anchor"]) == cell)
                row = dict(ledger.freeze("total_assets", "100.00"), positions=[dict(frozen, pos_id="note")])
                self.assertEqual(ledger.score([row], gold)["verdicts"][0]["verdict"], "CORE_CORRECT")
                for source, replacement, reason in (("万元", "美元", "unit_unparsed"),
                                                    ("万元", "百万元", "unit_unparsed"),
                                                    ("2026年6月末", "2026年2月30日", "date_unparsed")):
                    with self.subTest(replacement=replacement):
                        verdict, = ledger.score([row], manuscript(original.replace(source, replacement)))["verdicts"]
                        self.assertEqual(verdict["verdict"], "CORE_UNDECIDED")
                        self.assertIsNone(verdict["correct"])
                        self.assertEqual(verdict["locate_failure"], reason)
