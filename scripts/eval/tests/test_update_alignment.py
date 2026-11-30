import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.eval.fixtures.synthetic.make_fixture import make_fixture
from scripts.eval.scorers.update import align, docx_model


class SharedAlignmentTest(unittest.TestCase):
    def test_new_indicator_caption_ends_the_previous_statements_local_scope(self):
        examples = (
            (["财务信息", "母公司现金流量表"], "主要财务指标", "期末", 0),
            (["母公司财务状况", "母公司现金流量表"], "主要财务指标", "期末", 1),
            (["财务信息", "合并现金流量表"], "母公司主要财务指标", "期末", 1),
            (["财务信息", "母公司现金流量表"], "主要财务指标", "母公司金额", 1),
            (["财务信息", "母公司现金流量表"], "主要财务指标", "合并金额", 0),
            (["财务信息", "母公司现金流量表"], "单位：万元", "期末", 1),
        )
        for section, title, header, count in examples:
            with self.subTest(section=section, title=title, header=header):
                doc = self.metric_grid(["资产总计"], ["2026-06-30"])
                table = doc["tables"][0]
                table.update(section=section, title=title, caption=title)
                table["columns"][1]["header"] = header
                hits = align.find_metric_positions(doc, labels=["资产总计"], period={"end": "2026-06-30"}, scope="parent")
                self.assertEqual(len(hits), count)

    def test_numeric_diff_matches_reordered_mentions_by_owner(self):
        body = next(p for p in self.gold["paragraphs"] if "分别为" in p["text"])
        def doc(clauses):
            preface = "根据本期已披露的财务资料，在同一报告截止日按各自报表口径列示如下，"
            paragraph = dict(body, text=preface + "截至2024年6月末，" + "，".join(clauses) + "。")
            return {**self.gold, "paragraphs": [paragraph], "tables": []}
        consolidated, parent = "合并资产总计为10万元", "母公司资产总计为8万元"
        result = align.compare_documents(doc([consolidated, parent]), doc([parent, consolidated]), **self.options)
        self.assertEqual(result["alignment"]["rate"], 1)
        amounts = [row for row in result["observations"] if row["kind"] == "narrative_number"]
        self.assertEqual(len(amounts), 2)
        self.assertEqual([row["actual"] for row in amounts], ["unchanged", "unchanged"])

    def narrative_raw(self, text, label, period, scope, *, section=(), metrics=()):
        template = next(p for p in self.gold["paragraphs"] if "分别为" in p["text"])
        doc = {"paragraphs": [dict(template, text=text, section=list(section))], "tables": []}
        hits = align.find_metric_positions(doc, labels=[label], period=period, scope=scope, metrics=metrics)
        return [hit["number"]["raw"] for hit in hits]

    def test_explicit_narrative_owner_is_per_metric_and_overrides_section(self):
        stock = {"end": "2024-06-30"}
        text = "截至2024年6月30日，合并资产总计为10万元，母公司资产总计为8万元。"
        for section in ((), ("母公司财务状况",), ("合并财务状况",)):
            for scope, amount in (("consolidated", "10万元"), ("parent", "8万元")):
                with self.subTest(section=section, scope=scope):
                    self.assertEqual(self.narrative_raw(text, "资产总计", stock, scope, section=section,
                                                        metrics=self.metrics), [amount])

    def test_attributable_profit_uses_whole_label_and_preserves_a_separate_parent_profit(self):
        flow = {"start": "2024-01-01", "end": "2024-06-30"}
        attributed = "归属于母公司所有者的净利润"
        text = f"2024年1-6月，{attributed}为10万元"
        for catalog in (self.metrics, ()):
            with self.subTest(catalog=bool(catalog)):
                self.assertEqual(self.narrative_raw(text, attributed, flow, "consolidated", metrics=catalog),
                                 ["10万元"])
                self.assertEqual(self.narrative_raw(text, "净利润", flow, "parent", metrics=catalog), [])
                self.assertEqual(self.narrative_raw(text, "净利润", flow, "consolidated", metrics=catalog), [])
                mixed = text + "，母公司净利润为8万元。"
                self.assertEqual(self.narrative_raw(mixed, "净利润", flow, "parent", metrics=catalog), ["8万元"])

    def test_unqualified_metric_uses_its_section_scope(self):
        stock = {"end": "2024-06-30"}
        text = "截至2024年6月30日，资产总计为8万元。"
        self.assertEqual(self.narrative_raw(text, "资产总计", stock, "parent", section=("母公司财务数据",)), ["8万元"])
        self.assertEqual(self.narrative_raw(text, "资产总计", stock, "consolidated", section=("母公司财务数据",)), [])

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

    def test_table_shape_preserves_order_and_multiplicity_around_inserted_rows(self):
        base = copy.deepcopy(self.old)
        table = next(t for t in base["tables"] if "合并资产负债表" in t["caption"])
        header = next(row for row in table["rows"] if row["is_header"])
        rows = [r for r in table["rows"] if not r["is_header"]]
        a, b, c = rows[:3]
        table["rows"] = [header, a, b, copy.deepcopy(a)]
        for sequence, state in (([a, c, b, a], "unchanged"), ([a, b], "changed"), ([a, a, b], "changed")):
            with self.subTest(state=state, labels=[r["label"] for r in sequence]):
                current = copy.deepcopy(base)
                target = next(t for t in current["tables"] if t["caption"] == table["caption"])
                target["rows"] = [header, *sequence]
                obs = align.compare_documents(base, current, **self.options)["observations"]
                shape = next(r for r in obs if r["kind"] == "table_shape"
                             and r["anchor"]["table_caption"] == table["caption"])
                self.assertEqual(shape["actual"], state)
                if state == "unchanged":
                    self.assertTrue(any(r["kind"] == "table_row" and r["actual"] == "added"
                                        and r["anchor"]["row_label"] == c["label"] for r in obs))


    def metric_grid(self, row_labels, column_dates):
        table = copy.deepcopy(next(t for t in self.gold["tables"] if "合并资产负债表" in t["caption"]))
        template_column = table["columns"][-1]
        template_row = next(r for r in table["rows"] if r["label"] == "资产总计")
        table["columns"] = [table["columns"][0]]
        for column_index, date in enumerate(column_dates, 1):
            column = dict(template_column, index=column_index, period={"end": date},
                          periods=[{"end": date}], header=date)
            table["columns"].append(column)
        table["rows"] = []
        for row_index, label in enumerate(row_labels, 1):
            cells = []
            for col_index in range(1, len(column_dates) + 1):
                locator = dict(template_row["cells"][-1]["locator"], row=row_index, cell=col_index)
                cells.append(dict(template_row["cells"][-1], text=str(100 * row_index + col_index),
                                  col_start=col_index, locator=locator))
            table["rows"].append(dict(template_row, label=label, index=row_index, cells=cells))
        return {"tables": [table], "paragraphs": [], "glossary_terms": {}}

    def test_core_duplicate_row_and_period_positions_survive_only_with_their_cardinality(self):
        label = "资产总计"
        cutoff = "2026-06-30"
        args = dict(labels=[label], period={"end": cutoff}, scope="consolidated")
        source = self.metric_grid([label, label], [cutoff, cutoff])
        frozen = align.find_metric_positions(source, **args)
        self.assertEqual(len(frozen), 4)
        for i, hit in enumerate(frozen):
            coords = (i // 2 + 1, i % 2 + 1)
            with self.subTest(coordinates=coords):
                replay = align.find_metric_positions(source, anchor=hit["anchor"], **args)
                self.assertEqual([(h["locator"]["row"], h["locator"]["cell"]) for h in replay], [coords])
                self.assertEqual((hit["anchor"].get("row_occurrence"), hit["anchor"].get("column_occurrence")), coords)
                self.assertEqual((hit["anchor"].get("row_occurrences"), hit["anchor"].get("column_occurrences")), (2, 2))
                for rows, cols in [(1, 2), (3, 2), (2, 1), (2, 3)]:
                    with self.subTest(rows=rows, cols=cols):
                        changed = self.metric_grid([label] * rows, [cutoff] * cols)
                        self.assertEqual(align.find_metric_positions(changed, anchor=hit["anchor"], **args), [])

    def test_core_legacy_missing_occurrence_never_falls_back_to_the_only_cell(self):
        label = "资产总计"
        cutoff = "2026-06-30"
        args = dict(labels=[label], period={"end": cutoff}, scope="consolidated")
        unique = self.metric_grid([label], [cutoff])
        hit = align.find_metric_positions(unique, **args)[0]
        legacy = {key: value for key, value in hit["anchor"].items()
                  if key not in ("row_occurrences", "column_occurrences", "row_occurrence", "column_occurrence")}
        self.assertEqual(len(align.find_metric_positions(unique, anchor=legacy, **args)), 1)
        for field in ("row_occurrence", "column_occurrence"):
            with self.subTest(field=field):
                self.assertEqual(align.find_metric_positions(unique, anchor={**legacy, field: 2}, **args), [])
        moved = self.metric_grid(["无关科目", label], ["2025-12-31", cutoff])
        replay = align.find_metric_positions(moved, anchor=hit["anchor"], **args)
        self.assertEqual([(h["locator"]["row"], h["locator"]["cell"]) for h in replay], [(2, 2)])

    def test_equity_group_heading_is_excluded_before_core_occurrences_are_numbered(self):
        labels = ["所有者权益", "所有者权益合计"]
        cutoff = "2026-06-30"
        args = dict(labels=labels, period={"end": cutoff}, scope="consolidated")
        for cue in ("colon", "merged_label", "numeric_detail_rows"):
            with self.subTest(cue=cue):
                title = "所有者权益：" if cue == "colon" else "所有者权益"
                doc = self.metric_grid([title, "实收资本", "资本公积", "所有者权益合计"], ["2025-12-31", cutoff])
                rows = doc["tables"][0]["rows"]
                for cell in rows[0]["cells"]:
                    cell["text"] = ""
                if cue == "merged_label":
                    label_cell = dict(rows[0]["cells"][0], text=title, col_start=0, col_span=2)
                    rows[0]["cells"] = [label_cell, rows[0]["cells"][1]]
                hits = align.find_metric_positions(doc, **args)
                self.assertEqual([(h["locator"]["row"], h["anchor"]["row_occurrences"]) for h in hits], [(4, 1)])
                self.assertEqual(align.find_metric_positions(doc, anchor=hits[0]["anchor"], **args), hits)

    def test_equity_data_row_with_an_empty_target_or_unproved_heading_remains_reviewable(self):
        labels = ["所有者权益", "所有者权益合计"]
        cutoff = "2026-06-30"
        args = dict(labels=labels, period={"end": cutoff}, scope="consolidated")
        doc = self.metric_grid(["所有者权益：", "实收资本", "所有者权益合计"], ["2025-12-31", cutoff])
        rows = doc["tables"][0]["rows"]
        rows[0]["cells"][-1]["text"] = ""
        hits = align.find_metric_positions(doc, **args)
        self.assertEqual([(h["locator"]["row"], h["number"]["status"]) for h in hits], [(1, "blank"), (3, "value")])
        rows[0]["cells"][0]["text"] = ""
        for cell in rows[-1]["cells"]:
            cell["text"] = ""
        hits = align.find_metric_positions(doc, **args)
        self.assertEqual([(h["locator"]["row"], h["number"]["status"]) for h in hits], [(1, "blank"), (3, "blank")])
        doc = self.metric_grid(["所有者权益", "所有者权益合计"], ["2025-12-31", cutoff])
        for cell in doc["tables"][0]["rows"][0]["cells"]:
            cell["text"] = ""
        hits = align.find_metric_positions(doc, **args)
        self.assertEqual([h["number"]["status"] for h in hits], ["blank", "value"])


if __name__ == "__main__":
    unittest.main()
