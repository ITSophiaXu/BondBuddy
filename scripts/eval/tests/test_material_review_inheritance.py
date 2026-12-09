"""Material-review decisions follow the signed position and keep independent fields in scope."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from scripts.eval.expect.build_expected import make_expected
from scripts.eval.scorers.update import align, changes, docx_format, docx_model, material_acceptance, periods, text_review
from scripts.eval.tests.test_update_docx_model import document, fixture, write_document
from scripts.eval.tests.test_material_acceptance import ANCHOR, CURRENT, OLD, amount, block, numeric, review


def new_cell(rules, *, adjacent=False):
    """The frozen target contains a new cell. The output supplies no position witness."""
    loc = {"part": "word/document.xml", "table": 1, "row": 4, "cell": 2}
    anchor = {"section": ["财务"], "row_label": "合计", "column": {"header": "本期"}}
    n = dict(id="N-cell", dimension="number", kind="table_cell", expect="insert",
             strength="strict", anchor=anchor, old=None, new=amount(24))
    f = dict(n, id="F-cell", dimension="format", kind="number_display", new={"decimals": 0})
    items = [n, f]
    reference = [dict(item, actual="added", old_locator=None, new_locator=loc) for item in items]
    b = dict(id="B-cell", anchor=anchor, old=None, reference="24", new=None, actual="unchanged",
             old_locator=None, reference_locator=loc, new_locator=None)
    if adjacent:
        neighbor = dict(n, id="N-next", anchor={**anchor, "row_label": "其他"})
        items.append(neighbor)
        reference.append(dict(neighbor, actual="added", old_locator=None, new_locator={**loc, "row": 5}))
    expected = {"items": items, "case_id": "sample", "sources": {"gold_sha256": "a" * 64}}
    rows = changes.evaluate_changes(expected, {"observations": []})
    return material_acceptance.evaluate(expected, rows, [b], rules, reference_observations=reference)


def sentence(delivered, register, *, two_fields=False):
    old, target = ("余额10万元，收入20万元。", "余额15万元，收入30万元。") if two_fields else (
        "余额10万元。", "余额15万元。")
    expected, _, audit = block(old, target, delivered)
    rows = []
    for item_id, previous, wanted in [("N-balance", 10, 15)] + ([("N-income", 20, 30)] if two_fields else []):
        label = "余额" if item_id == "N-balance" else "收入"
        start = old.index(label) + len(label)
        value = int(delivered[start:start + 2])
        local, numeric_rows = numeric(amount(previous), amount(wanted), amount(value), identifier=item_id,
                                      old_loc={**OLD, "start": start, "end": start + 4},
                                      new_loc={**CURRENT, "start": start, "end": start + 4})
        expected["items"].extend(local["items"])
        rows.extend(numeric_rows)
    bid = audit[0]["id"]
    summary, evidence = material_acceptance.evaluate(expected, rows, audit, register(bid))
    return bid, summary, evidence


def entry(rows, item_id):
    hits = [row for row in rows if row["id"] == item_id]
    if len(hits) != 1:
        raise AssertionError(f"Expected one evidence row for {item_id}, found {len(hits)}")
    return hits[0]


class MaterialReviewInheritanceTest(unittest.TestCase):
    def assert_blank_cell(self, *signed):
        summary, rows = new_cell([review(item_id) for item_id in signed])
        self.assertEqual(summary["verdict"], "pending_human")
        for item_id in ("N-cell", "F-cell", "B-cell"):
            row = entry(rows, item_id)
            self.assertEqual((row["policy"], row["result"]), ("missing", "pending_human"))
            if item_id in signed:
                self.assertNotIn("review_inherited_from", row)
            else:
                self.assertIn(row.get("review_inherited_from"), signed)
        if len(signed) == 1:
            self.assertEqual((summary["missing"]["total"], summary["pending_count"]), (1, 1))

    def test_blank_cell_number_registered(self):
        self.assert_blank_cell("N-cell")

    def test_blank_cell_block_registered(self):
        self.assert_blank_cell("B-cell")

    def test_blank_cell_number_and_block_registered(self):
        self.assert_blank_cell("N-cell", "B-cell")

    def test_blank_cell_all_registered(self):
        self.assert_blank_cell("N-cell", "B-cell", "F-cell")

    def test_retained_sentence_number_registered(self):
        bid, summary, rows = sentence("余额10万元。", lambda _: [review("N-balance")])
        self.assertEqual(summary["verdict"], "pass")
        self.assertEqual(entry(rows, "N-balance")["result"], "pass")
        text_row = entry(rows, bid)
        self.assertEqual(text_row.get("review_inherited_from"), "N-balance")
        self.assertIs(text_row.get("counted"), False)

    def test_retained_sentence_block_registered(self):
        bid, summary, rows = sentence("余额10万元。", lambda b: [review(b)])
        self.assertEqual((summary["verdict"], summary["missing"]), ("pass", {"correct": 1, "total": 1}))
        self.assertEqual(entry(rows, "N-balance").get("review_inherited_from"), bid)

    def test_unresolved_sentence_stays_pending_once(self):
        bid, summary, rows = sentence("余额10万元。", lambda b: [review(b, "unresolved")])
        child = entry(rows, "N-balance")
        self.assertEqual((child["result"], child["policy"], child.get("review_inherited_from")),
                         ("pending_human", "unresolved", bid))
        self.assertEqual((summary["verdict"], summary["pending_count"]), ("pending_human", 1))

    def test_blank_cell_format_registered(self):
        self.assert_blank_cell("F-cell")

    def test_guessing_target_is_still_wrong(self):
        bid, summary, rows = sentence("余额15万元。", lambda b: [review(b)])
        self.assertEqual(summary["verdict"], "fail")
        child = entry(rows, "N-balance")
        self.assertEqual((child["policy"], child["result"], child.get("review_inherited_from")),
                         ("missing", "fail", bid))

    def test_explicit_decision_takes_precedence_in_both_input_orders(self):
        for reversed_order in (False, True):
            with self.subTest(reversed_order=reversed_order):
                def register(bid):
                    rules = [review(bid, "unresolved"), review("N-balance")]
                    return rules[::-1] if reversed_order else rules
                bid, summary, rows = sentence("余额10万元。", register)
                self.assertEqual(summary["verdict"], "pending_human")
                child = entry(rows, "N-balance")
                self.assertEqual((child["policy"], child["result"]), ("missing", "pass"))
                self.assertNotIn("review_inherited_from", child)
                self.assertEqual(entry(rows, bid)["policy"], "unresolved")

    def test_selector_only_protects_its_field(self):
        selector = {"prefix": "余额", "suffix": "，收入"}
        for output, verdict, sibling_result in [("余额10万元，收入30万元。", "pass", "pass"),
                                                ("余额10万元，收入20万元。", "fail", "fail")]:
            with self.subTest(output=output):
                bid, summary, rows = sentence(output, lambda b: [review(b, selector=selector)], two_fields=True)
                self.assertEqual(summary["verdict"], verdict)
                self.assertEqual(entry(rows, "N-balance").get("review_inherited_from"), bid)
                sibling = entry(rows, "N-income")
                self.assertEqual((sibling["policy"], sibling["result"]), ("baseline", sibling_result))
                self.assertNotIn("review_inherited_from", sibling)

    def test_whole_block_includes_each_field(self):
        bid, summary, rows = sentence("余额10万元，收入20万元。", lambda b: [review(b)], two_fields=True)
        self.assertEqual(summary["verdict"], "pass")
        self.assertEqual(summary["missing"], {"correct": 1, "total": 1})
        for item_id in ("N-balance", "N-income"):
            self.assertEqual(entry(rows, item_id).get("review_inherited_from"), bid)

    def test_new_target_cell_does_not_exempt_the_next_row(self):
        _, rows = new_cell([review("F-cell")], adjacent=True)
        self.assertEqual(entry(rows, "N-cell").get("review_inherited_from"), "F-cell")
        neighbor = entry(rows, "N-next")
        self.assertEqual((neighbor["policy"], neighbor["result"]), ("baseline", "fail"))
        self.assertNotIn("review_inherited_from", neighbor)

    def test_only_output_paragraph_agrees_with_a_reviewed_field(self):
        old, target = "余额10万元。", "余额15万元。"
        _, _, audit = block(old, target, old)
        expected, rows = numeric(amount(10), amount(15), amount(10),
                                 old_loc={**OLD, "paragraph": 66, "start": 2, "end": 6},
                                 new_loc={**CURRENT, "start": 2, "end": 6})
        bid = audit[0]["id"]
        _, evidence = material_acceptance.evaluate(expected, rows, audit,
                                                  [review(bid, selector={"prefix": "余额", "suffix": "。"})])
        unrelated = entry(evidence, "N-1")
        self.assertEqual((unrelated["policy"], unrelated["result"]), ("baseline", "fail"))
        self.assertNotIn("review_inherited_from", unrelated)

    def test_number_without_offsets_does_not_exempt_another_number_in_the_same_paragraph(self):
        old = "余额10万元，收入20万元。"
        target = "余额15万元，收入30万元。"
        for offsets in (True, False):
            with self.subTest(offsets=offsets):
                expected, _, audit = block(old, target, old)
                rows = []
                fields = [("N-balance", 10, 15, 2), ("N-income", 20, 30, 9)]
                for ordinal, (item_id, previous, wanted, start) in enumerate(fields, 1):
                    span = {"start": start, "end": start + 4} if offsets else {}
                    item, observed = numeric(amount(previous), amount(wanted), amount(previous), identifier=item_id,
                                             old_loc={**OLD, **span}, new_loc={**CURRENT, **span})
                    anchor = {"section": ["财务"], "old_paragraph": 4, "ordinal": ordinal}
                    item["items"][0]["anchor"] = observed[0]["anchor"] = anchor
                    expected["items"].extend(item["items"])
                    rows.extend(observed)
                _, regular = material_acceptance.evaluate(expected, rows, audit, [])
                self.assertEqual([entry(regular, key)["result"] for key in ("N-balance", "N-income")],
                                 ["fail", "fail"])
                summary, evidence = material_acceptance.evaluate(expected, rows, audit, [review("N-balance")])
                signed = entry(evidence, "N-balance")
                self.assertEqual((signed["policy"], signed["result"]), ("missing", "pass"))
                neighbor = entry(evidence, "N-income")
                self.assertEqual((neighbor["policy"], neighbor["result"]), ("baseline", "fail"))
                self.assertNotIn("review_inherited_from", neighbor)
                self.assertEqual(summary["verdict"], "fail")

    def test_existing_period_follows_historical_block_after_a_move(self):
        old, target = "截至2024年6月末。", "截至2025年6月末。"
        _, _, audit = block(old, target, old)
        old_period = next(p for p in periods.scan_periods(old) if p.get("period"))
        new_period = next(p for p in periods.scan_periods(target) if p.get("period"))
        item = dict(id="N-period", dimension="number", kind="period_expr", expect="change",
                    strength="strict", anchor={**ANCHOR, "ordinal": 0},
                    old={"period": old_period["period"]}, new={"period": new_period["period"]})
        old_loc = {**OLD, "start": old_period["start"], "end": old_period["end"]}
        target_loc = {**CURRENT, "start": new_period["start"], "end": new_period["end"]}
        output_loc = {**old_loc, "paragraph": 22}
        ref = dict(item, actual="changed", old_locator=old_loc, new_locator=target_loc)
        observed = dict(ref, actual="unchanged", new=item["old"], new_locator=output_loc)
        expected = {"case_id": "sample", "items": [item], "sources": {"gold_sha256": "a" * 64}}
        rows = changes.evaluate_changes(expected, {"observations": [observed]})
        bid = audit[0]["id"]
        audit[0]["new_locator"] = {**OLD, "paragraph": 22}
        summary, evidence = material_acceptance.evaluate(expected, rows, audit, [review(bid)],
                                                         reference_observations=[ref])
        self.assertEqual(summary["verdict"], "pass")
        self.assertEqual(entry(evidence, "N-period").get("review_inherited_from"), bid)



def manuscripts_with_two_added_columns(root, duplicate_heading):
    latest = "2026年6月末"
    headings = ["项目", "2025年12月末", latest, latest if duplicate_heading else "2026年9月末"]

    def write(name, headers, values):
        doc, body = document()
        fixture.paragraph(body, "财务信息", "Heading1")
        fixture.paragraph(body, "合并资产负债表")
        fixture.paragraph(body, "单位：万元")
        fixture.table(body, [headers, ["存货", *values]], [1800] * len(headers))
        return docx_model.read_docx(write_document(root / name, doc))

    historical = write("historical.docx", headings[:2], ["10"])
    gold = write("target.docx", headings, ["10", "12", "15"])
    target = {"stock": "2026-09-30", "flow": {"start": "2026-01-01", "end": "2026-09-30"}}
    comparison = align.compare_documents(historical, gold, target=target)
    index = Mock()
    index.contains.return_value = False
    expected, _ = make_expected("sample", {"historical_sha256": "a" * 64, "gold_sha256": "b" * 64,
                                            "financial_sha256": []}, target, comparison, source_index=index,
                                format_equal=docx_format.equivalent, freeze=True)
    rows = changes.evaluate_changes(expected, comparison)
    audit, facts, _ = text_review.evaluate(expected, expected["text_changes"], comparison["text_blocks"],
                                           decisions=[], ruler_sha256="b" * 64)
    native = {"actual_blocks": comparison["text_blocks"], "actual_observations": comparison["observations"],
              "reference_changes": expected["text_changes"], "reference_observations": comparison["observations"]}
    return expected, rows + facts, audit, native


class MaterialReviewColumnInheritanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as tmp:
            cls.rulers = {duplicate: manuscripts_with_two_added_columns(Path(tmp), duplicate)
                          for duplicate in (False, True)}

    def compare_columns(self, duplicate, source_kind, explicit=False):
        expected, rows, audit, native = self.rulers[duplicate]
        baseline, _ = material_acceptance.evaluate(expected, rows, audit, None, **native)
        fields = [i for i in expected["items"] if i["kind"] in {"new_column_format", "period_column"}
                  and i["expect"] == "insert"]
        anchors = []
        for field in fields:
            if field["anchor"] not in anchors:
                anchors.append(field["anchor"])
        self.assertEqual(len(fields), 4)
        self.assertEqual(len(anchors), 2)
        if duplicate:
            self.assertEqual(anchors[0]["column"], anchors[1]["column"])
            self.assertEqual({a.get("column_occurrence", 1) for a in anchors}, {1, 2})
        for owner_anchor in anchors:
            with self.subTest(owner_anchor=owner_anchor, source=source_kind, duplicate=duplicate):
                same_column = [i for i in fields if i["anchor"] == owner_anchor]
                owner = next(i["id"] for i in same_column if i["kind"] == source_kind)
                peer = next(i["id"] for i in same_column if i["id"] != owner)
                rules = [review(owner, "unresolved")]
                if explicit:
                    rules.append(review(peer))
                summary, evidence = material_acceptance.evaluate(expected, rows, audit, rules, **native)
                source = entry(evidence, owner)
                self.assertEqual((source["policy"], source["result"]), ("unresolved", "pending_human"))
                self.assertNotIn("review_inherited_from", source)
                for other in fields:
                    if other["anchor"] != owner_anchor:
                        neighbor = entry(evidence, other["id"])
                        self.assertEqual(neighbor["policy"], "baseline")
                        self.assertNotIn("review_inherited_from", neighbor)
                child = entry(evidence, peer)
                if explicit:
                    self.assertEqual((child["policy"], child["result"]), ("missing", "fail"))
                    self.assertNotIn("review_inherited_from", child)
                else:
                    self.assertEqual((child["result"], child.get("review_inherited_from")),
                                     ("pending_human", owner))
                    self.assertIs(child.get("counted"), False)
                self.assertEqual(summary["pending_count"], baseline["pending_count"] + 1)

    def test_column_format_review_follows_only_its_period(self):
        self.compare_columns(False, "new_column_format")

    def test_column_period_review_follows_only_its_format(self):
        self.compare_columns(False, "period_column")

    def test_columns_with_repeated_headings_keep_their_occurrence(self):
        for kind in ("new_column_format", "period_column"):
            self.compare_columns(True, kind)

    def test_column_peer_explicit_review_takes_precedence(self):
        for kind in ("new_column_format", "period_column"):
            self.compare_columns(False, kind, explicit=True)

if __name__ == "__main__":
    unittest.main()
