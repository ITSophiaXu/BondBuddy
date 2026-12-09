"""Material-review decisions follow the signed position and keep independent fields in scope."""
import unittest

from scripts.eval.scorers.update import changes, material_acceptance, periods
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


if __name__ == "__main__":
    unittest.main()
