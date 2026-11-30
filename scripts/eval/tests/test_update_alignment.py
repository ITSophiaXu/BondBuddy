import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.eval.fixtures.synthetic.make_fixture import make_fixture
from scripts.eval.scorers.update import align, docx_model


class SharedAlignmentTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = TemporaryDirectory()
        cls.addClassCleanup(root.cleanup)
        paths = make_fixture(root.name)
        cls.old = docx_model.read_docx(paths["historical.docx"])
        cls.gold = docx_model.read_docx(paths["gold.docx"])
        examples = Path(__file__).resolve().parents[1] / "schemas" / "examples"
        cls.metrics = json.loads((examples / "metric-set-v1.json").read_text(encoding="utf-8"))["metrics"]
        cls.options = dict(target={"stock": "2026-06-30", "flow": {"start": "2026-01-01", "end": "2026-06-30"}},
                           glossary_terms=cls.gold["glossary_terms"], metrics=cls.metrics)

    def compare(self, doc):
        return align.compare_documents(self.old, doc, **self.options)

    def test_reference_and_actual_share_reproducible_positions(self):
        expected = self.compare(self.gold)
        self.assertEqual(expected, self.compare(copy.deepcopy(self.gold)))
        self.assertGreaterEqual(expected["alignment"]["rate"], 0.90)
        observations = expected["observations"]
        keys = [align.slot_key(r["dimension"], r["kind"], r["anchor"]) for r in observations]
        self.assertEqual(len(keys), len(set(keys)))
        all_kinds = {r["kind"] for r in observations}
        self.assertTrue({"sentence", "table_row", "table_cell", "formula_note", "heading", "period_column",
                         "paragraph_format", "section_format", "table_format", "period_expr", "narrative_number",
                         "new_column_format", "number_display", "table_shape"} <= all_kinds)
        self.assertTrue(any(r["kind"] == "period_column" and r["actual"] == "deleted" for r in observations))
        inserted = [r for r in observations if r["kind"] == "new_column_format"]
        self.assertEqual(len(inserted), 7)
        self.assertTrue(all(r["actual"] == "added" and r["new"] == r["reference"] for r in inserted))
        marked = [r for r in observations if r["kind"] == "table_cell" and (r["new"] or {}).get("marker")]
        self.assertEqual(len(marked), 1)
        self.assertEqual(marked[0]["new"]["marker"], "【待人工确认】")

    def test_old_as_its_own_output_contains_only_unchanged_items(self):
        result = self.compare(self.old)
        self.assertEqual(result["alignment"]["rate"], 1)
        self.assertGreater(len(result["observations"]), 200)
        self.assertEqual({r["actual"] for r in result["observations"]}, {"unchanged"})
        self.assertTrue(all(r["old_locator"] is not None and r["new_locator"] is not None
                            for r in result["observations"]))

    def test_unknown_amount_rephrased_sentences_and_deleted_row_do_not_disappear(self):
        records = self.compare(self.gold)["observations"]
        changed = [r for r in records if r["kind"] == "narrative_number" and r["actual"] == "changed"]
        self.assertTrue(any(r["old"]["value"] == "7.77" and r["new"]["value"] == "9.87" for r in changed))
        sentences = [r for r in records if r["kind"] == "sentence"]
        self.assertTrue(any(r["actual"] == "changed" and "偿债资金" in r["old"]["text_masked"] for r in sentences))
        self.assertTrue(any(r["actual"] == "added" and "合并口径" in r["new"]["text_masked"] for r in sentences))
        self.assertTrue(any(r["actual"] == "deleted" and "合作安排" in r["old"]["text_masked"] for r in sentences))
        # Structural observations for removed or newly required columns remain individually identifiable.
        dates = [(r["actual"], r["anchor"]["column"]["period"]["end"]) for r in records
                 if r["kind"] == "period_column"]
        self.assertIn(("deleted", "2023-12-31"), dates)
        self.assertIn(("added", "2026-06-30"), dates)

    def test_normalization_and_position_matching_are_separate(self):
        self.assertEqual(align.mask_text("截至2026年6月30日，金额为１，０００.００万元。"),
                         align.mask_text("截至2025年12月31日, 金额为100.00元。"))
        self.assertNotEqual(align.mask_text("发行人不存在对外担保。"), align.mask_text("发行人存在对外担保。"))
        period = {"end": "2026-06-30"}
        first = {"column": {"period": period, "header": "2026年6月末"}, "row_label": "合成科目"}
        second = {"row_label": "合成科目", "column": {"period": period, "header": "2026年6月30日"}}
        self.assertEqual(align.slot_key("number", "table_cell", first), align.slot_key("number", "table_cell", second))
        second["column"]["period"] = {"start": "2026-01-01", "end": "2026-06-30"}
        self.assertNotEqual(align.slot_key("number", "table_cell", first), align.slot_key("number", "table_cell", second))

    def test_core_candidates_keep_periods_scopes_and_markers(self):
        stock = {"end": "2026-06-30"}
        hits = align.find_metric_positions(self.gold, labels=["资产总计"], period=stock, scope="consolidated")
        self.assertEqual([r["kind"] for r in hits], ["table_cell", "narrative_number"])
        for hit in hits:
            narrowed = align.find_metric_positions(self.gold, labels=["资产总计"], period=stock,
                                                   scope="consolidated", anchor=hit["anchor"])
            self.assertEqual(narrowed, [hit])
        parent = align.find_metric_positions(self.gold, labels=["资产总计"], period=stock, scope="parent")
        self.assertEqual(len(parent), 1)
        self.assertNotEqual(parent[0]["number"]["value"], hits[0]["number"]["value"])
        self.assertEqual(align.find_metric_positions(self.old, labels=["资产总计"], period=stock), [])
        args = dict(labels=["EBITDA利息保障倍数"], period=self.options["target"]["flow"], scope="consolidated")
        self.assertEqual([r["number"]["status"] for r in align.find_metric_positions(self.gold, **args)], ["marker"])
        self.assertEqual(align.find_metric_positions(self.gold, glossary_terms={}, **args), [])

    def test_core_requires_the_right_metric_table_and_display_unit(self):
        test = copy.deepcopy(self.gold)
        p = next(p for p in test["paragraphs"] if "分别为" in p["text"])
        p["text"] = "截至2026年6月末，合并资产总计为10万元，负债合计为5万元。"
        args = dict(labels=["资产总计"], period={"end": "2026-06-30"}, scope="consolidated", unit="CNY")
        hits = align.find_metric_positions(test, **args)
        self.assertEqual([x["number"]["raw"] for x in hits if x["kind"] == "narrative_number"], ["10万元"])
        table_hit = next(x for x in hits if x["kind"] == "table_cell")
        self.assertEqual(table_hit["number"]["unit"], "CNY_10K")
        table = next(t for t in test["tables"] if t["caption"] == table_hit["anchor"]["table_caption"])
        duplicate = copy.deepcopy(table)
        duplicate["ordinal"] = table["ordinal"] + 20
        test["tables"].append(duplicate)
        frozen = [h for h in align.find_metric_positions(test, **args) if h["kind"] == "table_cell"]
        self.assertEqual(len(frozen), 2)
        test["tables"].pop()
        self.assertEqual(align.find_metric_positions(test, anchor=frozen[1]["anchor"], **args), [])

    def test_preserved_historical_numeric_display_and_unscored_counts(self):
        test = copy.deepcopy(self.old)
        table = next(t for t in test["tables"] if "合并资产负债表" in t["caption"])
        row = next(r for r in table["rows"] if r["label"] == "资产总计")
        cell = row["cells"][2]
        self.assertTrue(cell["text"].endswith(".00"))
        cell["text"] = cell["text"][:-3]
        result = self.compare(test)["observations"]
        self.assertTrue(any(r["kind"] == "number_display" and r["actual"] == "changed" for r in result))
        self.assertFalse(any(r["kind"] == "table_cell" and r["actual"] == "changed" for r in result))
        self.assertNotEqual(align.mask_text("本公司目前共有3家子公司。"), align.mask_text("本公司目前共有4家子公司。"))

    def test_preexisting_overflow_and_unknown_width_are_not_phantom_edits(self):
        test = copy.deepcopy(self.old)
        test["tables"][0]["format"]["within_body"] = False
        test["tables"][1]["format"]["within_body"] = None
        result = align.compare_documents(test, copy.deepcopy(test), **self.options)
        self.assertEqual({r["actual"] for r in result["observations"]}, {"unchanged"})
        self.assertIsNone(next(r["new"]["within_body"] for r in result["observations"]
                               if r["kind"] == "table_format" and r["new"]["within_body"] is None))

    def test_ratio_units_use_the_metric_but_preserve_explicit_conflicting_units(self):
        test = copy.deepcopy(self.gold)
        stock = {"end": "2026-06-30"}
        table = next(t for t in test["tables"] if "主要财务指标" in t["caption"])
        col = next(c for c in table["columns"] if c.get("period") == stock)
        def find(label, unit):
            hits = align.find_metric_positions(test, labels=[label], period=stock, scope="consolidated", unit=unit)
            self.assertEqual(len(hits), 1)
            return hits[0]["number"]["unit"]
        for label in ("流动比率", "速动比率"):
            self.assertEqual(find(label, "TIMES"), "TIMES")
        for row in table["rows"]:
            if row["label"] == "资产负债率":
                cell = next(c for c in row["cells"] if c["col_start"] == col["index"])
                cell["text"] = cell["text"].rstrip("%")
        self.assertEqual(find("资产负债率", "PERCENT"), "PERCENT")
        col["unit"] = "CNY_100M"
        self.assertEqual(find("流动比率", "TIMES"), "CNY_100M")
        row = next(r for r in table["rows"] if r["label"] == "流动比率")
        cell = next(c for c in row["cells"] if c["col_start"] == col["index"])
        cell["text"] += "万元"
        self.assertEqual(find("流动比率", "TIMES"), "CNY_10K")

    def test_toc_entry_and_missing_paragraph_are_observable(self):
        doc = copy.deepcopy(self.old)
        base = copy.deepcopy(self.old)
        entry = dict(base["headings"][0], role="toc", text="合成目录项")
        base["toc"] = [entry]
        doc["toc"] = []
        section = base["paragraphs"][4]["section"]
        doc["paragraphs"] = [p for p in doc["paragraphs"] if p["section"] != section]
        result = align.compare_documents(base, doc, **self.options)
        self.assertTrue(any(r["kind"] == "toc_entry" and r["actual"] == "deleted" for r in result["observations"]))
        self.assertLess(result["alignment"]["rate"], 1)


if __name__ == "__main__":
    unittest.main()
