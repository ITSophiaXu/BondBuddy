import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from lxml import etree

from scripts.eval.core.draft_core import file_hash
from scripts.eval.core.sources import build_source_index
from scripts.eval.expect.build_expected import make_expected
from scripts.eval.fixtures.synthetic import make_fixture as fixture
from scripts.eval.scorers.update import align, changes, docx_format, docx_model
from scripts.eval.scorers.update.score import _change_summary


CASE = "upd-synthetic"
TARGET = {"stock": "2026-06-30", "flow": {"start": "2026-01-01", "end": "2026-06-30"}}
PERIOD = {"end": TARGET["stock"]}
TABLE = {"section": ["财务信息"], "table_caption": "合成表", "table_ordinal": 1}
CELL = {**TABLE, "row_label": "合成资产", "column": {"period": PERIOD, "header": "2026年6月末"}}


def amount(value, unit="CNY_10K"):
    return {"value": value, "unit": unit, "decimal_places": len(value.partition(".")[2])}


def item(identifier, dimension, kind, expect, anchor, *, strength="strict", **fields):
    return dict(id=identifier, dimension=dimension, kind=kind, expect=expect, strength=strength,
                anchor=anchor, **fields)


def observation(expected_item, actual, value, **fields):
    return {**{k: expected_item[k] for k in ("dimension", "kind", "anchor")},
            "actual": actual, "old": expected_item.get("old"), "new": value,
            "old_locator": {"row": 2} if expected_item.get("old") else None,
            "new_locator": {"row": 2} if value is not None else None, **fields}


def ruler(items):
    return {"case_id": CASE, "target": TARGET, "items": list(items)}


def evaluate(items, observations, *, decisions=()):
    effective, errata = changes.merge_errata(ruler(items), decisions)
    return changes.evaluate_changes(effective, {"observations": observations}, decisions=decisions, errata=errata)


def decision(identifier, form, action, field="item_id", case=CASE, **fields):
    return {"case_id": case, field: identifier, "output_form_sha256": form, "decision": action, **fields}


class SharedObservationStates(unittest.TestCase):
    def test_retention_of_unparsed_forms_preserves_only_the_same_spelling(self):
        for kind, field, value, other in (("period_expr", "unresolved_period", "本期", "上期"),
                                           ("narrative_number", "unsupported", "（1.20）", "（2.10）")):
            with self.subTest(kind=kind):
                old = {field: value}
                keep = item("same", "number", kind, "retain", CELL, old=old)
                self.assertEqual(evaluate([keep], [observation(keep, "unchanged", dict(old))])[0]["state"], "retained")
                self.assertEqual(evaluate([keep], [observation(keep, "changed", {field: other})])[0]["state"], "extra_change")
                insert = item("insert", "number", kind, "insert", CELL, new=old)
                self.assertEqual(evaluate([insert], [observation(insert, "added", old)])[0]["state"], "changed_wrong")

    def test_preexisting_empty_table_is_retained_and_an_added_or_emptied_table_is_reported(self):
        empty = {"nonempty": False, "row_labels": []}
        full = {"nonempty": True, "row_labels": ["合成行"]}
        keep = item("shape", "structure", "table_shape", "retain", TABLE, old=empty)
        same = observation(keep, "unchanged", dict(empty))
        self.assertEqual(evaluate([keep], [same])[0]["state"], "retained")
        self.assertTrue(align.table_shape_preserved(empty, dict(empty)))
        self.assertFalse(align.table_shape_preserved(None, empty))
        self.assertEqual(evaluate([], [observation(keep, "added", empty)])[0]["state"], "extra_addition")
        originally_full = dict(keep, old=full)
        self.assertEqual(evaluate([originally_full], [observation(originally_full, "changed", empty)])[0]["state"],
                         "extra_change")
        self.assertEqual(evaluate([keep], [observation(keep, "deleted", None)])[0]["state"], "extra_change")

    def test_strict_amounts_zero_scale_precision_markers_blank_and_history(self):
        insert = item("num", "number", "table_cell", "insert", CELL, new=amount("12.35"), source="found")
        for value, expected, state in (
                (amount("12.4"), amount("12.35"), "changed_ok"),              # D.2 #5
                (amount("123500.00"), amount("12.35"), "changed_wrong"),     # D.2 #6
                (amount("0"), amount("0.00"), "changed_ok"),                 # D.2 #4
                (amount("12.34"), amount("12.35"), "changed_wrong"),         # D.2 #2
                ({"marker": "【待人工确认】"}, amount("12.35"), "marked_pending"),  # D.2 #10
                ({"blank": True}, amount("0"), "missed"),
                ({"unsupported": "约若干"}, amount("0"), "changed_wrong")):
            with self.subTest(value=value):
                row = evaluate([dict(insert, new=expected)], [observation(insert, "added", value)])[0]
                self.assertEqual(row["state"], state)
                self.assertEqual(row["good"], state == "changed_ok")
                self.assertEqual(row["detail"]["new"], value)
                self.assertEqual(row["locator"], {"row": 2})
        history = dict(insert, expect="retain", old=amount("21.00"), history=True)
        row = evaluate([history], [observation(history, "changed", amount("22.00"))])[0]  # D.2 #17
        self.assertEqual((row["state"], row["history"], row["good"]), ("extra_change", True, False))
        self.assertEqual(evaluate([history], [observation(history, "changed", {"blank": True})])[0]["state"],
                         "extra_change")

    def test_latest_value_at_same_account_and_bound_period_only_is_stale(self):
        base = {"section": ["财务信息"], "old_paragraph": 2, "metric_label": "合成资产", "ordinal": 1}
        old_period = item("prev", "number", "narrative_number", "retain",
                          {**base, "period": {"end": "2025-12-31"}}, old=amount("10.00"))
        insert = item("cur", "number", "narrative_number", "insert", {**base, "period": PERIOD},
                      new=amount("16.60"), source="found")
        different = item("other", "number", "narrative_number", "retain",
                         {**old_period["anchor"], "metric_label": "其他合成资产"}, old=amount("11.00"))
        historical = [observation(row, "unchanged", row["old"]) for row in (old_period, different)]
        for out, state, stale in (("10.00", "missed", True), ("11.00", "changed_wrong", False),
                                  ("16.60", "changed_ok", False)):
            with self.subTest(out=out):
                row = evaluate([insert], historical + [observation(insert, "added", amount(out))])[0]
                self.assertEqual((row["state"], row["stale"]), (state, stale))  # D.2 #3
        self.assertFalse(evaluate([insert], historical)[0]["stale"])
        change = dict(insert, expect="change", old=amount("10.00"))
        row = evaluate([change], [observation(change, "unchanged", amount("10.00"))])[0]
        self.assertEqual((row["state"], row["stale"]), ("missed", True))
        change["old"] = amount("14.00")
        # A previously filled target slot changes to the old reporting period's number.
        obs = observation(change, "changed", amount("10.00"), scope="parent")
        historical = [observation(old_period, "unchanged", amount("10.00"), scope="parent"),
                      observation(old_period, "unchanged", amount("13.00"), old=amount("13.00"), scope="consolidated")]
        row = evaluate([change], [*historical, obs])[0]
        self.assertEqual((row["state"], row["stale"]), ("missed", True))
        row = evaluate([change], [*historical, dict(obs, scope="consolidated")])[0]
        self.assertEqual((row["state"], row["stale"]), ("changed_wrong", False))

    def test_soft_numbers_and_proven_deletions(self):
        soft = item("soft", "number", "table_cell", "change", CELL, old=amount("2.00"), new=amount("3.00"),
                    strength="soft", source="unknown")
        for actual, value, state, mismatch in (
                ("unchanged", amount("2.00"), "not_covered", True),             # D.2 #31
                ("changed", amount("7.00"), "covered", True),
                ("changed", amount("3.00"), "covered", False),
                ("changed", {"marker": "【X】"}, "covered", True),                # D.2 #9
                ("changed", {"blank": True}, "not_covered", True)):
            with self.subTest(value=value):
                row = evaluate([soft], [observation(soft, actual, value)])[0]
                self.assertEqual((row["state"], row["soft_value_mismatch"]), (state, mismatch))
        old_col = item("prior", "structure", "period_column", "delete",
                       {**TABLE, "column": {"period": {"end": "2023-12-31"}}}, old={"period": {"end": "2023-12-31"}})
        target_col = item("target", "structure", "period_column", "insert", {**TABLE, "column": {"period": PERIOD}},
                          new={"period": PERIOD})
        expected = [old_col, target_col, dict(soft, expect="insert", strength="strict", source="found")]
        rows = evaluate(expected, [observation(old_col, "unchanged", old_col["old"])])
        self.assertEqual([r["state"] for r in rows], ["missed", "missed", "missed"])     # D.2 #18, #19
        removed = evaluate([old_col], [observation(old_col, "deleted", None)])[0]
        self.assertEqual(removed["state"], "changed_ok")
        self.assertIsNone(removed["locator"])
        self.assertIsNotNone(removed["old_locator"])
        self.assertEqual(evaluate([old_col], [])[0]["state"], "missed")
        soft_delete = item("delete", "text", "sentence", "delete", {"section": ["第一节"], "old_paragraph": 2},
                           old={"text_masked": "原有的文字说明。"}, strength="soft")
        for action, value, state in (("deleted", None, "covered"),
                                     ("changed", {"text_masked": "改写后的文字说明。"}, "covered"),
                                     ("unchanged", soft_delete["old"], "not_covered")):
            self.assertEqual(evaluate([soft_delete], [observation(soft_delete, action, value)])[0]["state"], state)

    def test_structure_format_and_evidence_narrowing(self):
        shape = item("shape", "structure", "table_shape", "retain", TABLE,
                     old={"row_labels": ["a", "a", "b"], "nonempty": True})
        for labels, nonempty, state in ((["a", "x", "a", "b"], True, "retained"),
                                        (["a", "b", "a"], True, "extra_change"),
                                        ([], False, "extra_change")):                       # D.2 #21
            row = evaluate([shape], [observation(shape, "changed", {"row_labels": labels, "nonempty": nonempty})])[0]
            self.assertEqual(row["state"], state)
        fmt = item("table", "format", "table_format", "retain", TABLE,
                   old={"width_twip": 1000, "within_body": True, "column_widths_twip": [500, 500],
                        "font_size_pt": 10, "numeric_alignments": ["right"]})
        new = {**fmt["old"], "column_widths_twip": [600, 400]}
        added = item("col", "structure", "period_column", "insert", {**TABLE, "column": {"period": PERIOD}},
                     new={"period": PERIOD})
        self.assertEqual(evaluate([fmt], [observation(fmt, "unchanged", new)])[0]["state"], "extra_change")
        self.assertEqual(evaluate([fmt, added], [observation(fmt, "changed", new)])[0]["state"], "retained")
        overflow = {**new, "within_body": False}
        self.assertEqual(evaluate([fmt, added], [observation(fmt, "changed", overflow)])[0]["state"], "extra_change")
        adjacent = item("added_fmt", "format", "new_column_format", "insert", added["anchor"],
                        new={"width_twip": 500, "align": "right", "font_size_pt": 10})
        row = evaluate([adjacent], [observation(adjacent, "added", {**adjacent["new"], "width_twip": 590})])[0]
        self.assertEqual(row["state"], "changed_wrong")                                     # D.2 #29
        display = item("precision", "format", "number_display", "insert", CELL, new={"decimal_places": 2})
        row = evaluate([display], [observation(display, "added", {"decimal_places": 1})])[0]
        self.assertEqual(row["state"], "changed_wrong")                                     # D.2 #5
        para = item("para", "format", "paragraph_format", "retain", {"old_paragraph": 2}, old={"bold": False})
        self.assertEqual(evaluate([para], []), [])
        heading = item("head", "structure", "heading", "retain", {"heading_ordinal": 1}, old={"level": 1})
        for actual in ("changed", "deleted"):
            obs = observation(heading, actual, heading["old"] if actual == "changed" else None)
            self.assertEqual(evaluate([heading], [obs])[0]["state"], "extra_change")        # D.2 #20
        period = item("expr", "number", "period_expr", "change", {"old_paragraph": 4, "ordinal": 1},
                      new={"period": PERIOD}, old={"period": {"end": "2025-12-31"}})
        self.assertEqual(evaluate([period], [observation(period, "unchanged", period["old"])])[0]["state"], "missed")
        unresolved = {"unresolved_period": "某期"}
        self.assertEqual(evaluate([period], [observation(period, "changed", unresolved)])[0]["state"], "changed_wrong")
        self.assertEqual(evaluate([], [observation(period, "added", unresolved)]), [])
        self.assertEqual(evaluate([], [observation(period, "added", {"period": PERIOD})])[0]["state"], "extra_addition")
        proof = changes.unresolved_periods({"observations": [observation(period, "added", unresolved),
                                                             observation(period, "added", {"period": PERIOD})]})
        self.assertEqual([(p["new"], p["locator"]) for p in proof], [(unresolved, {"row": 2})])

    def test_new_containers_do_not_hide_an_extra_row_number_or_sentence(self):
        wanted = item("required", "number", "table_cell", "insert", CELL, new=amount("12.00"), source="found")
        table = item("table", "structure", "table_shape", "insert", TABLE)
        heading = item("head", "structure", "heading", "insert", {"section": TABLE["section"], "heading_ordinal": 1})
        extra_cell = dict(wanted, anchor={**CELL, "row_label": "额外合成科目"})
        extra_row = item("row", "structure", "table_row", "insert", {**TABLE, "row_label": "额外合成科目"})
        sentence = item("sentence", "text", "sentence", "insert", {"section": TABLE["section"], "old_paragraph": 3,
                        "after_sentence": 1, "insertion_ordinal": 1})
        observations = [observation(table, "added", {"nonempty": True, "row_labels": ["合成资产", "额外合成科目"]}),
                        observation(heading, "added", {"level": 1}), observation(wanted, "added", wanted["new"]),
                        observation(extra_cell, "added", amount("7.00")),
                        observation(extra_row, "added", {"label": "额外合成科目"}),
                        observation(sentence, "added", {"text_masked": "额外的原因文字说明。"})]
        scored = evaluate([wanted], observations)
        self.assertEqual(scored[0]["state"], "changed_ok")
        extras = [r for r in scored if r["state"] == "extra_addition"]
        self.assertEqual([r["kind"] for r in extras], ["table_cell", "table_row", "sentence"])
        self.assertTrue(all(r["id"].startswith("X-") for r in extras))
        self.assertEqual(len({r["id"] for r in extras}), 3)
        self.assertEqual(scored, evaluate([wanted], observations))                         # D.2 #15, #16, #24
        alone = evaluate([], observations[:2])
        self.assertEqual([r["kind"] for r in alone], ["table_shape", "heading"])
        self.assertTrue(all(r["state"] == "extra_addition" for r in alone))

    def test_gap_covers_one_sentence_across_a_paragraph_break(self):
        gap = {"section": ["辅助资料"], "after_old_paragraph": 7}
        first = item("first", "text", "sentence", "insert", {**gap, "insertion_ordinal": 1, "sentence_ordinal": 1},
                     strength="soft", new={"text_masked": "新增第一句。"})
        second = dict(first, id="second", anchor={**first["anchor"], "sentence_ordinal": 2})
        split = dict(first, anchor={**first["anchor"], "insertion_ordinal": 2})
        extra = dict(first, anchor={**first["anchor"], "insertion_ordinal": 3})
        values = [observation(x, "added", {"text_masked": "变体表述。"}) for x in (first, split, extra)]
        self.assertEqual([r["state"] for r in evaluate([first, second], values)],
                         ["covered", "covered", "extra_addition"])

    def test_form_specific_decisions_and_revoke_separate_case_item_position_and_spelling(self):
        numeric = item("overlap", "number", "table_cell", "change", CELL, old=amount("1.00"), new=amount("5.00"),
                       source="found")
        zero = observation(numeric, "changed", amount("0"), output_form="零")
        dash = {**zero, "output_form": "—"}
        sha = changes.output_form_sha256("零")
        self.assertNotEqual(sha, changes.output_form_sha256("—"))
        self.assertEqual(changes.output_form_sha256("　Ａ， B"), changes.output_form_sha256("A,B"))
        self.assertEqual(changes.output_form_sha256({"b": 1, "a": 2}), changes.output_form_sha256({"a": 2, "b": 1}))
        approvals = [decision("overlap", sha, "equivalent", case="other"),
                     decision("overlap", sha, "equivalent", field="pos_id"), decision("overlap", sha, "equivalent")]
        accepted = evaluate([numeric], [zero], decisions=approvals)[0]
        self.assertEqual((accepted["state"], accepted["raw_state"], accepted["ignored"], accepted["good"]),
                         ("changed_ok", "changed_wrong", True, True))                       # D.2 #32
        self.assertFalse(evaluate([numeric], [dash], decisions=approvals)[0]["ignored"])
        revoked = [*approvals, decision("overlap", sha, "revoked")]
        self.assertFalse(evaluate([numeric], [zero], decisions=revoked)[0]["ignored"])
        self.assertEqual(set(changes.active_decisions(revoked, CASE)), {("pos_id", "overlap", sha)})
        extra = observation(numeric, "added", amount("0"), output_form="零")
        x = evaluate([], [extra])[0]
        row = evaluate([], [extra], decisions=[decision(x["id"], sha, "equivalent")])[0]
        self.assertEqual((row["state"], row["raw_state"], row["ignored"]), ("ignored", "extra_addition", True))
        counts, scores, _ = _change_summary([accepted, row])
        self.assertEqual((counts["ignored"], counts["changed_ok"], scores["extra_addition_count"]), (2, 1, 0))

    def test_errata_change_effective_ruler_keep_line_and_revoke_or_exclude(self):
        numeric = item("amount", "number", "table_cell", "change", CELL, old=amount("2"), new=amount("5"),
                       source="found")
        before = ruler([numeric])
        snapshot = copy.deepcopy(before)
        corrections = [decision("amount", None, "gold_erratum", corrected_expect={"expect": "retain"}, case="other"),
                       decision("amount", None, "gold_erratum", corrected_expect={"expect": "retain"})]
        effective, errata = changes.merge_errata(before, corrections)
        self.assertEqual(before, snapshot)
        self.assertNotEqual(changes.output_form_sha256(before), changes.output_form_sha256(effective))
        self.assertEqual(effective["counts"]["retain"], 1)
        self.assertNotIn("source", effective["items"][0])
        row = evaluate([numeric], [observation(numeric, "unchanged", numeric["old"])], decisions=corrections)[0]
        self.assertEqual((row["state"], row["erratum"], errata["amount"]["line"]), ("retained", 2, 2))  # D.2 #33
        self.assertEqual(changes.merge_errata(before, corrections + [decision("amount", None, "revoked")]),
                         (before, {}))
        for patch, strength in (({}, "soft"), ({"strength": "strict"}, "strict")):
            correction = {"expect": "change", "new": amount("8"), **patch}
            edited, _ = changes.merge_errata(before, [decision("amount", None, "gold_erratum", corrected_expect=correction)])
            self.assertEqual((edited["items"][0]["source"], edited["items"][0]["strength"]), ("unknown", strength))
        new_item = dict(numeric, expect="insert")
        self.assertEqual(evaluate([new_item], [observation(new_item, "added", numeric["new"])],
                                  decisions=[decision("amount", None, "gold_erratum", corrected_expect={"exclude": True})]), [])


class DocumentObservationStates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.area = TemporaryDirectory()
        cls.addClassCleanup(cls.area.cleanup)
        cls.files = fixture.make_fixture(cls.area.name)
        cls.old = docx_model.read_docx(cls.files["historical.docx"])
        cls.gold = docx_model.read_docx(cls.files["gold.docx"])
        catalog = Path(__file__).resolve().parents[1] / "schemas" / "examples" / "metric-set-v1.json"
        cls.options = dict(target=TARGET, glossary_terms=cls.gold["glossary_terms"],
                           metrics=json.loads(catalog.read_text(encoding="utf-8"))["metrics"])
        comparison = align.compare_documents(cls.old, cls.gold, **cls.options)
        cls.reference = comparison["observations"]
        financial = cls.files["financial.xlsx"]
        sources = {"historical_sha256": file_hash(cls.files["historical.docx"]),
                   "gold_sha256": file_hash(cls.files["gold.docx"]), "financial_sha256": [file_hash(financial)]}
        cls.frozen, _ = make_expected(CASE, sources, TARGET, comparison, freeze=True,
                                      source_index=build_source_index([{"path": financial, "role": "financial"}], TARGET["stock"]),
                                      format_equal=docx_format.equivalent)

    def mutate_document_xml(self, mutate):
        with ZipFile(self.files["gold.docx"]) as original:
            parts = {name: original.read(name) for name in original.namelist()}
        tree = etree.fromstring(parts["word/document.xml"])
        mutate(tree)
        parts["word/document.xml"] = fixture.xml(tree)
        path = Path(self.area.name) / "perturbed.docx"
        path.write_bytes(fixture.package(parts))
        return align.compare_documents(self.old, docx_model.read_docx(path), **self.options)["observations"]

    def change_docx(self, replace):
        def mutate(tree):
            for node in tree.iter("{%s}t" % fixture.W):
                node.text = replace(node.text or "")
        return self.mutate_document_xml(mutate)

    def test_d2_26_28_frozen_paragraph_font_replacement_and_alias(self):
        text = "发行人不存在对外担保。"
        paragraph = next(p for p in self.gold["paragraphs"] if p["text"] == text)
        source = next(r for r in self.reference if r["kind"] == "paragraph_format" and r["new_locator"] == paragraph["locator"])
        target = next(i for i in self.frozen["items"] if i["kind"] == "paragraph_format" and i["anchor"] == source["anchor"])
        self.assertEqual((target["expect"], target["strength"], target["old"]["font_east_asia"]), ("retain", "strict", "SimSun"))
        with ZipFile(self.files["historical.docx"]) as original:
            styles = etree.fromstring(original.read("word/styles.xml"))
        self.assertEqual(styles.xpath('string(w:style[@w:styleId="Normal"]/w:rPr/w:rFonts/@w:eastAsia)',
                                      namespaces={"w": fixture.W}), "宋体")
        for font, displayed, state in (("黑体", "SimHei", "extra_change"), ("SimSun", "SimSun", "retained")):
            with self.subTest(font=font):
                def set_font(tree):
                    runs = tree.xpath(".//w:r[w:t=$text]", namespaces={"w": fixture.W}, text=text)
                    self.assertEqual(len(runs), 1)
                    props = etree.Element(etree.QName(fixture.W, "rPr"))
                    runs[0].insert(0, props)
                    fixture.word("rFonts", props, eastAsia=font)
                observations = self.mutate_document_xml(set_font)
                scores = changes.evaluate_changes(self.frozen, {"observations": observations})
                current = next(r for r in scores if r["id"] == target["id"])
                self.assertEqual((current["state"], current["detail"]["new"]["font_east_asia"], current["locator"]),
                                 (state, displayed, paragraph["locator"]))
                bad_fonts = [r["id"] for r in scores if r["kind"] == "paragraph_format" and not r["good"]]
                self.assertEqual(bad_fonts, [target["id"]] if state == "extra_change" else [])

    def test_d2_30_frozen_formula_note_detects_a_changed_numerator(self):
        before = fixture.FORMULAS[0]
        after = before.replace("负债合计/", "流动负债合计/")
        self.assertNotEqual(before, after)
        label, expression = before.split("=", 1)
        target = next(i for i in self.frozen["items"] if i["kind"] == "formula_note" and i["old"]["label"] == label)
        self.assertEqual((target["expect"], target["strength"], target["old"]["expression"]), ("retain", "strict", expression))
        observations = self.change_docx(lambda text: text.replace(before, after))
        scores = changes.evaluate_changes(self.frozen, {"observations": observations})
        notes = [r for r in scores if r["kind"] == "formula_note"]
        self.assertEqual(len(notes), len(fixture.FORMULAS))
        self.assertEqual([(r["id"], r["state"]) for r in notes if not r["good"]], [(target["id"], "extra_change")])
        current = next(r for r in notes if r["id"] == target["id"])
        self.assertEqual(current["detail"]["new"]["expression"], after.split("=", 1)[1])

    def test_docx_preserved_sentence_and_diff_highlight(self):
        text = "发行人不存在对外担保。"
        source = next(obs for obs in self.reference if obs["kind"] == "sentence" and obs.get("output_form") == text)
        keep = item("sentence", "text", "sentence", "retain", source["anchor"], old=source["old"])
        for replacement, state in (("发行人存在对外担保。", "extra_change"), ("发行人 不存在对外担保。", "retained")):
            with self.subTest(replacement=replacement):
                obs = self.change_docx(lambda x: x.replace(text, replacement))
                row = evaluate([keep], obs)[0]
                self.assertEqual(row["state"], state)                                  # D.2 #11, #12
                self.assertEqual(row["output_form_sha256"], changes.output_form_sha256(replacement))
                if state == "extra_change":
                    self.assertEqual([h["old"] for h in row["detail"]["edits"]], ["不"])
        variant = "发行人依托持续经营活动安排到期债务资金。"
        changed = next(obs for obs in self.reference if obs["kind"] == "sentence" and obs.get("output_form") == variant)
        reword = item("word", "text", "sentence", "reword", changed["anchor"], old=changed["old"],
                      new=changed["new"], strength="soft")
        other = self.change_docx(lambda x: x.replace(variant, "发行人依托经营活动安排到期偿债资金。"))
        self.assertEqual(evaluate([reword], other)[0]["state"], "covered")               # D.2 #13
        unchanged = align.compare_documents(self.old, self.old, **self.options)["observations"]
        self.assertEqual(evaluate([reword], unchanged)[0]["state"], "not_covered")       # D.2 #14

    def test_docx_adding_an_unrelated_amount_and_preserving_distinct_zero_forms(self):
        text = "发行人不存在对外担保。"
        obs = self.change_docx(lambda x: x.replace(text, "发行人不存在对外担保，补充金额8万元。"))
        extra = [r for r in evaluate([], obs) if r["kind"] == "narrative_number" and
                 r["output_form_sha256"] == changes.output_form_sha256("8万元")]
        self.assertEqual(len(extra), 1)
        self.assertEqual(extra[0]["state"], "extra_addition")
        zero = next(r for r in self.reference if r["kind"] == "table_cell" and r["actual"] == "added"
                    and r["anchor"]["row_label"] == "递延收益" and r["new"].get("value") == "0.00")
        expected = item("z", "number", "table_cell", "insert", zero["anchor"], new=zero["new"], source="found")
        for raw in ("零", "—"):
            with self.subTest(raw=raw):
                obs = self.change_docx(lambda x: raw if x == "0.00" else x)
                row = evaluate([expected], obs)[0]
                self.assertEqual((row["state"], row["output_form_sha256"]),
                                 ("changed_ok", changes.output_form_sha256(raw)))         # D.2 #4


if __name__ == "__main__":
    unittest.main()
