import json
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from scripts.eval.expect.build_expected import make_expected
from scripts.eval.scorers.update import align, disclosure, docx_format, docx_model, score
from scripts.eval.tests.test_update_docx_model import W, document, fixture, word, write_document


TARGET = {"stock": "2025-12-31", "flow": {"start": "2025-01-01", "end": "2025-12-31"}}


def manuscript(path, tenure, report):
    doc, body = document()
    fixture.paragraph(body, "第一章 发行资料", "Heading1")
    fixture.paragraph(body, f"张青于{tenure}起任董事长，截至{report}，营业收入100万元。")
    fixture.paragraph(body, "人员变动请参阅本节。")
    return write_document(path, doc)


def score_ruler(ruler, stage, base, gold, output, decisions=()):
    stage.mkdir()
    base_hash = score.file_hash(base)
    job = {"case": {"case_id": "sample", "pending_policy": "other"}, "base_path": base, "base_sha256": base_hash,
           "output_paths": {"clean": output}, "expected": {"path": ruler, "sha256": score.file_hash(ruler)},
           "gold_path": gold, "debug_id": "debug-synthetic", "scores_ref": "private://scores/debug/sample/roles",
           "decisions": decisions, "ignore_sha256": None, "page_receipts": [{"case_id": "sample", "role": "base", "sha256": base_hash,
               "renderer": "LibreOffice 24.2", "pages": 1}], "stage": stage}
    card = score.score_document(job, metrics=[], issuer_disclosure=None)["scorecard"]
    rows = [json.loads(line) for line in (stage / "changes.jsonl").read_text("utf-8").splitlines()]
    evidence = json.loads((stage / "evidence.json").read_text("utf-8"))
    return card, rows, evidence


def pre_separation_ruler(target, sources, old_dates, new_dates, index, *, with_raw_text=False):
    # Actual v4 placement: all dates in this paragraph shared one ordinal sequence,
    # including a change whose reference was an appointment date.
    observations = [r for r in target["observations"] if r["kind"] != "period_expr"]
    for ordinal, (old, new) in enumerate(zip_longest(old_dates, new_dates), 1):
        state = "added" if old is None else "deleted" if new is None else "changed"
        observations.append({"dimension": "number", "kind": "period_expr", "actual": state,
                             "anchor": {"section": [], "old_paragraph": 1, "ordinal": ordinal},
                             "old": {"period": {"end": old}} if old else None,
                             "new": {"period": {"end": new}} if new else None})
    prior = {"alignment": target["alignment"], "observations": observations}
    if with_raw_text:
        prior["text_blocks"] = target["text_blocks"]
    frozen, _ = make_expected("sample", sources, TARGET, prior,
                              source_index=index, format_equal=docx_format.equivalent)
    return frozen


class TenureDateOwnership(unittest.TestCase):
    def test_only_the_local_appointment_or_effective_date_is_owned_by_text_review(self):
        examples = [
            ("张青于2023年7月1日起任董事长，截至2024年12月末，营业收入100万元。", "", ["2023年7月1日"]),
            ("董事长介绍了2025年6月末的财务数据。", "", []),
            ("本决议自2024年7月1日起生效。", "", ["2024年7月1日"]),
            ("2024年7月1日，董事会决定聘任胡山为总经理。", "", ["2024年7月1日"]),
            ("董事会于2023年7月1日决定聘任张青为总经理。", "", ["2023年7月1日"]),
            ("发行人董事会于2023年7月1日审议通过免去张青的董事职务。", "", ["2023年7月1日"]),
            ("董事长任职期间为2022年5月1日至2025年4月30日。", "", ["2022年5月1日至2025年4月30日"]),
            ("董事长任职期间自2022年5月1日起，至2025年4月30日止，截至2025年6月末，公司收入增加。", "",
             ["2022年5月1日", "2025年4月30日"]),
            ("经审计的财务数据截至2024年12月末，董事会决定聘任张青为总经理。", "", []),
            ("2023年7月1日", "列标题：任职起始时间", ["2023年7月1日"]),
            ("2023年7月末", "列标题：任职起始时间", ["2023年7月末"]),
            ("2023", "列标题：任职起始年份", ["2023"]),
            ("3", "列标题：任期（年）", ["3"]),
            ("2025年6月末", "列标题：报告期末", []),
        ]
        for text, context, expected in examples:
            with self.subTest(text=text):
                spans = disclosure.tenure_date_spans(text, context)
                self.assertEqual([text[i:j] for i, j in sorted(spans)], expected)
        old = "董事长介绍了2025年6月末的财务数据。"
        self.assertNotIn("role_period", disclosure.review_reasons(old, old.replace("6月末", "9月末")))
        self.assertIn("role_period", disclosure.review_reasons("董事任期为三年。", "董事任期为五年。"))

    def test_fact_review_owns_decision_dates_and_both_ends_of_a_term(self):
        texts = [
            ("董事会于2023年7月1日决定聘任张青为总经理", "2023", "2024"),
            ("董事长任职期间为2022年5月1日至2025年4月30日", "2022", "2023"),
            ("董事长任职期间为2022年5月1日至2025年4月30日", "2025", "2026"),
        ]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for sentence, old_year, new_year in texts:
                with self.subTest(sentence=sentence, old_year=old_year):
                    old = sentence + "，截至2024年12月末，营业收入100万元。"
                    changed = old.replace(old_year, new_year, 1)
                    self.assertIn("role_period", disclosure.review_reasons(old, changed))
                    models = []
                    for side, text in [("old", old), ("gold", changed.replace("截至2024", "截至2025"))]:
                        doc, body = document()
                        fixture.paragraph(body, text)
                        models.append(docx_model.read_docx(write_document(root / (side + ".docx"), doc)))
                    compared = align.compare_documents(*models, target=TARGET)
                    excluded = disclosure.unverified_tenure_slots(compared)
                    remaining = [r["new"]["period"]["end"] for r in compared["observations"] if r["kind"] == "period_expr"
                                 and align.slot_key(r["dimension"], r["kind"], r["anchor"]) not in excluded]
                    self.assertEqual(remaining, ["2025-12-31"])

    def test_numeric_year_and_open_ended_tenure_cell_are_not_financial_values(self):
        def table_model(path, start, end):
            doc, body = document()
            fixture.paragraph(body, "第一章 人员", "Heading1")
            fixture.table(body, [["姓名", "任职起始年份", "任职结束年份", "收入（万元）"],
                                 ["张青", start, end, "100"]], [1200] * 4)
            row = body.find(f"{{{W}}}tbl/{{{W}}}tr")
            word("tblHeader", word("trPr", row))
            return docx_model.read_docx(write_document(path, doc))

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            compared = align.compare_documents(table_model(root / "old.docx", "2020", "2025"),
                                               table_model(root / "new.docx", "2021", "—"), target=TARGET)
            excluded = disclosure.unverified_tenure_slots(compared)
            cells = [r for r in compared["observations"] if r["kind"] == "table_cell"]
            self.assertEqual(len(cells), 3)
            self.assertEqual({r["anchor"]["column"]["header"] for r in cells
                              if align.slot_key(r["dimension"], r["kind"], r["anchor"]) in excluded},
                             {"任职起始年份", "任职结束年份"})

    def test_competing_dates_share_a_paragraph_but_not_a_scored_requirement(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = manuscript(root / "old.docx", "2023年7月1日", "2024年12月末")
            gold = manuscript(root / "target.docx", "2024年7月1日", "2025年12月末")
            sources = {"historical_sha256": score.file_hash(base), "gold_sha256": score.file_hash(gold), "financial_sha256": []}
            target = align.compare_documents(docx_model.read_docx(base), docx_model.read_docx(gold), target=TARGET)
            observations = [r for r in target["observations"] if r["kind"] == "period_expr"]
            tokens = [r["new"]["period"]["end"] for r in observations]
            self.assertEqual(tokens, ["2024-07-01", "2025-12-31"])
            excluded = disclosure.unverified_tenure_slots(target)
            self.assertEqual([r["new"]["period"]["end"] for r in observations
                              if align.slot_key(r["dimension"], r["kind"], r["anchor"]) in excluded], ["2024-07-01"])
            # Build both a current ruler and an old, sentence-only frozen object.
            index = Mock()
            index.contains.return_value = False
            for legacy in (False, True):
                projection = {k: v for k, v in target.items() if not legacy or k != "text_blocks"}
                expected, _ = make_expected("sample", sources, TARGET, projection, source_index=index,
                                            format_equal=docx_format.equivalent)
                if not legacy:
                    self.assertEqual([i["new"]["period"]["end"] for i in expected["items"] if i["kind"] == "period_expr"],
                                     ["2025-12-31"])
                ruler = root / "expected.json"
                ruler.write_text(json.dumps(expected, ensure_ascii=False), encoding="utf-8")
                for name, output, state in [("base", base, "missed"), ("gold", gold, "changed_ok")]:
                    stage = root / (str(legacy) + name)
                    card, scored, _ = score_ruler(ruler, stage, base, gold, output)
                    self.assertEqual([r["state"] for r in scored if r["kind"] == "period_expr"], [state])
                    self.assertEqual((card["text_review"]["pending_review"], card["text_review"]["verified"]), (1, 0))

    def test_amount_does_not_inherit_the_directors_start_date_as_a_reporting_period(self):
        text = "张青于2023年7月1日起任董事长，营业收入100万元。"
        amounts = align._narrative_tokens(text, {}, {})
        self.assertEqual(len(amounts), 1)
        self.assertIsNone(amounts[0]["period"])

    def test_inserted_or_removed_appointment_does_not_shift_financial_periods_in_current_or_frozen_rulers(self):
        def doc(path, report_year, has_date, amount):
            decision_date = "于2025年7月1日" if has_date else ""
            root, body = document()
            fixture.paragraph(body, f"公司董事会{decision_date}决定聘任张青为总经理，截至{report_year}年12月末，营业收入{amount}万元。")
            return write_document(path, root)

        with TemporaryDirectory() as tmp:
            for operation, was_present in [("insert", False), ("remove", True)]:
                root = Path(tmp) / operation
                root.mkdir()
                base = doc(root / "old.docx", 2024, was_present, 100)
                gold = doc(root / "reference.docx", 2025, not was_present, 105)
                comparison = align.compare_documents(docx_model.read_docx(base), docx_model.read_docx(gold), target=TARGET)
                sources = {"historical_sha256": score.file_hash(base), "gold_sha256": score.file_hash(gold), "financial_sha256": []}
                index = Mock()
                index.contains.return_value = True
                current, _ = make_expected("sample", sources, TARGET, comparison, source_index=index, format_equal=docx_format.equivalent)
                old_dates = (["2025-07-01"] if was_present else []) + ["2024-12-31"]
                new_dates = ([] if was_present else ["2025-07-01"]) + ["2025-12-31"]
                old = pre_separation_ruler(comparison, sources, old_dates, new_dates, index)
                early = pre_separation_ruler(comparison, sources, old_dates, new_dates, index, with_raw_text=True)
                with self.subTest(operation=operation, ruler="current"):
                    slots = [(r["old"]["period"]["end"], r["new"]["period"]["end"])
                             for r in current["items"] if r["kind"] == "period_expr" and "old" in r and "new" in r]
                    self.assertEqual(slots, [("2024-12-31", "2025-12-31")])
                    self.assertEqual(sum(r["kind"] == "period_expr" for r in current["items"]), 1)
                    self.assertEqual({(r["anchor"]["period"]["end"], (r["old"] or r["new"])["value"])
                                      for r in comparison["observations"] if r["kind"] == "narrative_number"},
                                     {("2024-12-31", "100"), ("2025-12-31", "105")})
                self.assertEqual(old["extractor_version"], "eval-expect-4")
                self.assertEqual(early["extractor_version"], "eval-expect-5")
                self.assertEqual(early["text_changes"], current["text_changes"])
                self.assertEqual(early["text_locations"], current["text_locations"])
                self.assertNotIn("period_alignment", early)
                for version, frozen in [("current", current), ("v4", old), ("early-v5", early)]:
                    ruler = root / (version + ".json")
                    ruler.write_text(json.dumps(frozen, ensure_ascii=False), encoding="utf-8")
                    fixed_hash = score.file_hash(ruler)
                    retired_id = next(r["id"] for r in frozen["items"] if r["kind"] == "period_expr")
                    decisions = [] if version == "current" else [
                        {"case_id": "sample", "item_id": retired_id, "decision": "gold_erratum", "_line": 7,
                         "output_form_sha256": None, "corrected_expect": {"exclude": True}}]
                    for year, amount in [(2025, 105), (2024, 100)]:
                        for has_date in (False, True):
                            with self.subTest(operation=operation, ruler=version, year=year, appointment=has_date):
                                key = f"{version}-{year}-{has_date}"
                                output = doc(root / (key + ".docx"), year, has_date, amount)
                                card, rows, evidence = score_ruler(ruler, root / key, base, gold, output, decisions)
                                period_rows = [r for r in rows if r["kind"] == "period_expr"]
                                self.assertEqual([r["state"] for r in period_rows],
                                                 ["changed_ok" if year == 2025 else "missed"])
                                self.assertEqual((card["text_review"]["pending_review"], card["text_review"]["verified"]), (1, 0))
                                if decisions:
                                    replay, = evidence["legacy_period_replay"]
                                    self.assertIn(retired_id, replay["frozen_ids"])
                                    self.assertNotIn(retired_id, replay["replayed_ids"])
                                    self.assertEqual(replay["replayed_ids"], [period_rows[0]["id"]])
                                    self.assertEqual(replay["pending_decisions"],
                                                     [{"item_id": retired_id, "line": 7, "decision": "gold_erratum"}])
                    self.assertEqual(score.file_hash(ruler), fixed_hash)

    def test_standalone_tenure_label_owns_its_date_and_the_next_financial_date_stays_scoreable(self):
        with TemporaryDirectory() as tmp:
            doc, body = document()
            for line in ("任职日期", "2025年7月1日", "截至2025年12月末，营业收入105万元。"):
                fixture.paragraph(body, line)
            model = docx_model.read_docx(write_document(Path(tmp) / "standalone.docx", doc))
            pairs = align.compare_documents(model, model, target=TARGET)
            dates = [r for r in pairs["observations"] if r["kind"] == "period_expr"]
            self.assertEqual([(r["new"]["period"]["end"], bool(r.get("tenure_period"))) for r in dates],
                             [("2025-07-01", True), ("2025-12-31", False)])

    def test_mixed_dates_in_a_table_cell_use_the_financial_slot_and_physical_cell_offsets(self):
        def table_model(path, text):
            root, body = document()
            fixture.table(body, [["项目", "说明"], ["人员变动", text]], [1600, 6200])
            row = body.find(f"{{{W}}}tbl/{{{W}}}tr")
            word("tblHeader", word("trPr", row))
            return docx_model.read_docx(write_document(path, root))

        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            before = "董事会决定聘任张青为总经理，截至2024年12月末，营业收入100万元。"
            after = "董事会于2025年7月1日决定聘任张青为总经理，截至2025年12月末，营业收入105万元。"
            for old, new in [(before, after), (after, before)]:
                compared = align.compare_documents(table_model(path / "base.docx", old), table_model(path / "new.docx", new),
                                                   target=TARGET)
                excluded = disclosure.unverified_tenure_slots(compared)
                periods = [r for r in compared["observations"] if r["kind"] == "period_expr"]
                self.assertEqual(len(periods), 2)
                for row in periods:
                    slot = align.slot_key(row["dimension"], row["kind"], row["anchor"])
                    for side, text in [("old", old), ("new", new)]:
                        if row[side]:
                            loc = row[side + "_locator"]
                            self.assertIn("cell", loc)
                            label = text[loc["start"]:loc["end"]]
                            self.assertEqual(slot in excluded, label == "2025年7月1日")
                            if slot not in excluded:
                                self.assertRegex(label, r"^截至202[45]年12月末$")


if __name__ == "__main__":
    unittest.main()
