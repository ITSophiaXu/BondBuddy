"""Scoring uses case-specific source evidence and never a reference paragraph as proof."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.eval.scorers.update import text_review
from scripts.eval.scorers.update.score import _change_summary


CASE = "upd-synthetic-disclosure"
RULER = "5" * 64
TARGET = "2026-06-30"
ANCHOR = {"block_kind": "cell", "historical_locator": {"part": "word/document.xml", "table": 3, "row": 2, "cell": 1}}
ROLE = "发行人\n法定代表人"


def block(old, new, *, anchor=ANCHOR, old_context=ROLE, new_context=ROLE):
    return {"anchor": anchor, "old": old, "new": new, "old_context": old_context, "new_context": new_context,
            "context": old_context if old is not None else new_context,
            "old_locator": {"row": 2} if old is not None else None, "new_locator": {"row": 3} if new is not None else None}


class SourceBackedTextReview(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        material = "合成人事决议，第二页，指定报告期法定代表人为张青。".encode("utf-8")
        self.digest = hashlib.sha256(material).hexdigest()
        self.source = self.directory / self.digest
        self.source.write_bytes(material)
        self.expected = {"case_id": CASE, "target": {"stock": TARGET},
                         "sources": {"historical_sha256": "1" * 64, "gold_sha256": "2" * 64, "financial_sha256": []}}
        self.decision = {"decision": "fact_requirement", "case_id": CASE, "item_id": "D-representative",
                         "output_form_sha256": None, "fact": {
                             "block_id": text_review.block_id(ANCHOR), "ruler_sha256": RULER,
                             "context_sha256": text_review.context_hash(ROLE), "role": "发行人法定代表人",
                             "report_date": TARGET, "source_sha256": self.digest, "source_locator": "第二页，任命事项",
                             "reviewed_reasons": ["person_name"], "accepted_forms": ["张青"], "rejected_forms": ["张清", "李青"]}}

    def evaluate(self, old, target, output, decisions=(), *, context=ROLE):
        reference = text_review.freeze_text_changes([block(old, target)])
        return text_review.evaluate(self.expected, reference, [block(old, output, new_context=context)],
                                    decisions=decisions, ruler_sha256=RULER, source_directories={"disclosure": self.directory})

    def test_equivalent_and_extra_prose_never_inflate_content_measures(self):
        for old, target, output in [("业务平稳。", "业务平稳。", " 业务平稳。 "),
                                    ("下表列示。", "下表列示。", "详见下表。"),
                                    (None, None, "详见下表。")]:
            audit, facts, counts = self.evaluate(old, target, output, context="经营")
            self.assertEqual((counts["audit_only"], facts), (1, []))
            self.assertIsNone(_change_summary(facts)[1]["retention_rate"])
            self.assertEqual(audit[0]["new"], output)
            self.assertTrue(audit[0]["edits"])

    def test_reference_alone_cannot_validate_rating_or_miss_even_against_gold_and_base(self):
        old, target = "本期债券无评级。", "本期债券评级为 AA+。"
        for actual in [old, target, "本期债券评级为 B。"]:
            audit, scored, counts = self.evaluate(old, target, actual)
            self.assertEqual((counts["pending_review"], scored), (1, []))
            self.assertIn("credit_rating", audit[0]["unresolved_reasons"])
            self.assertTrue(audit[0]["reference_edits"])
            self.assertEqual(audit[0]["reference"], target)

    def test_bound_evidence_confirms_correct_updates_and_rejects_stale_or_wrong_people(self):
        for actual, status, state in [("张青", "verified", "changed_ok"), (" 张青 ", "verified", "changed_ok"),
                                      ("张清", "incorrect", "missed"), ("李青", "incorrect", "changed_wrong"),
                                      ("张菁", "pending_review", None)]:
            audit, scores, summary = self.evaluate("张清", "张青", actual, [self.decision])
            self.assertEqual(summary[status], 1, (actual, audit))
            self.assertEqual([row["state"] for row in scores], [state] if state else [])
            self.assertEqual(_change_summary(scores)[2]["strict_changes"], int(state is not None))
        _, retained, _ = self.evaluate("张青", "张青", "张青", [self.decision])
        self.assertEqual([r["state"] for r in retained], ["retained"])

    def test_rule_is_bound_to_source_period_role_context_ruler_and_case_and_revocable(self):
        for fields in [{"case_id": "another"}, {"fact": {**self.decision["fact"], "report_date": "2025-12-31"}},
                       {"fact": {**self.decision["fact"], "ruler_sha256": "0"*64}},
                       {"fact": {**self.decision["fact"], "context_sha256": "0"*64}}]:
            audit, scores, summary = self.evaluate("张清", "张青", "张青", [{**self.decision, **fields}])
            self.assertEqual((summary["pending_review"], scores), (1, []))
        revoke = {"case_id": CASE, "decision": "revoked", "item_id": self.decision["item_id"], "output_form_sha256": None}
        self.assertEqual(self.evaluate("张清", "张青", "张青", [self.decision, revoke])[2]["pending_review"], 1)
        self.assertEqual(self.evaluate("张清", "张青", "张青", [self.decision], context="监事")[2]["pending_review"], 1)
        self.source.write_bytes(b"incorrect independent bytes")
        self.assertEqual(self.evaluate("张清", "张青", "张青", [self.decision])[2]["pending_review"], 1)

    def test_one_decision_does_not_close_a_second_unreviewed_disclosure(self):
        old, new = "张清担任董事长，本期债券无评级。", "张青担任董事长，本期债券评级为 AA+。"
        rule = {**self.decision, "fact": {**self.decision["fact"], "selector": {"prefix": "", "suffix": "担任"}}}
        audit, scored, summary = self.evaluate(old, new, new, [rule])
        self.assertEqual((summary["pending_review"], len(scored)), (1, 1))
        self.assertIn("credit_rating", audit[0]["unresolved_reasons"])
        self.assertNotIn("person_name", audit[0]["unresolved_reasons"])

    def test_one_person_cannot_confirm_another_and_duplicate_fields_never_count_twice(self):
        old, new = "法定代表人为张清，董事长为李清。", "法定代表人为张青，董事长为李青。"
        broad = {**self.decision, "fact": {**self.decision["fact"], "accepted_forms": [new], "rejected_forms": [old]}}
        self.assertEqual(self.evaluate(old, new, new, [broad])[1], [])
        scoped = {**self.decision, "fact": {**self.decision["fact"],
                                            "selector": {"prefix": "法定代表人为", "suffix": "，"}}}
        audit, scored, summary = self.evaluate(old, new, new, [scoped])
        self.assertEqual((len(scored), summary["pending_review"]), (1, 1))
        self.assertIn("person_name", audit[0]["unresolved_reasons"])
        with self.assertRaisesRegex(ValueError, "SCORE_DISCLOSURE_DUPLICATE_REQUIREMENT"):
            self.evaluate(old, new, new, [scoped, {**scoped, "item_id": "D-duplicate"}])

    def test_source_can_confirm_equivalent_financial_wording_without_awarding_points(self):
        old, new = "应收款项余额较大。", "应收款项金额较大。"
        fact = {**self.decision["fact"], "role": "披露口径", "assessment": "equivalent",
                "selector": {"prefix": "应收款项", "suffix": "较大。"}, "accepted_forms": ["余额", "金额"],
                "rejected_forms": [], "reviewed_reasons": ["financial_scope"]}
        audit, scores, summary = self.evaluate(old, new, new, [{**self.decision, "fact": fact}])
        self.assertEqual((audit[0]["decisions"][0]["reason"], scores, summary["audit_only"]),
                         ("verified_equivalence", [], 1))

    def test_confirming_first_appointment_keeps_second_name_visible_and_binds_the_actual_role(self):
        old, new = "董事会聘任胡山和李清为董事。", "董事会聘任胡岩和李青为董事。"
        fact = {**self.decision["fact"], "selector": {"prefix": "董事会聘任", "suffix": "和"},
                "accepted_forms": ["胡岩"], "rejected_forms": ["胡山"], "role": "董事"}
        audit, scored, summary = self.evaluate(old, new, new, [{**self.decision, "fact": fact}])
        self.assertEqual((len(scored), summary["pending_review"]), (1, 1))
        self.assertIn("person_name", audit[0]["unresolved_reasons"])
        fact = {**self.decision["fact"], "selector": {"prefix": "", "suffix": "担任"}, "role": "董事长"}
        audit, scored, summary = self.evaluate("张清担任董事长。", "张青担任董事长。", "张青担任监事。",
                                               [{**self.decision, "fact": fact}])
        self.assertEqual((scored, summary["pending_review"]), ([], 1))
        self.assertEqual(audit[0]["decisions"][0]["reason"], "role_context_changed")

    def test_reference_location_when_retained_text_moved_before_output_only_edit(self):
        original = block("张清", "张清")
        self.expected["text_locations"] = text_review.reference_locations([original])
        audit, _, _ = self.evaluate("张清", "张清", "张青")
        self.assertEqual(audit[0]["reference_locator"], {"row": 3})

    def test_same_person_in_a_different_role_requires_verification(self):
        body = block("张青", "张青", old_context="列标题：姓名\n岗位：董事长", new_context="列标题：姓名\n岗位：监事")
        self.expected["text_locations"] = text_review.reference_locations([body])
        audit, scored, summary = text_review.evaluate(self.expected, [], [body], decisions=[], ruler_sha256=RULER)
        self.assertEqual((scored, summary["pending_review"]), ([], 1))
        self.assertEqual((audit[0]["edits"], audit[0]["reference_edits"]), ([], []))
        self.assertEqual({row["side"] for row in audit[0]["role_context_changes"]}, {"reference", "output"})
        self.assertIn("role", audit[0]["unresolved_reasons"])

    def test_unique_added_field_can_be_right_wrong_missing_or_ambiguous(self):
        target_anchor = {"block_kind": "paragraph", "insertion": {"between_old": [1, 2], "inserted": "target", "occurrence": 1}}
        actual_anchor = {**target_anchor, "insertion": {**target_anchor["insertion"], "inserted": "actual"}}
        gold = block(None, "张青", anchor=target_anchor, old_context="")
        gold["old_locator"] = None
        expected = text_review.freeze_text_changes([gold])
        rule = {**self.decision, "fact": {**self.decision["fact"], "block_id": expected[0]["id"],
                                           "rejected_forms": ["李青", None]}}
        incorrect = block(None, "李青", anchor=actual_anchor, old_context="")
        for blocks, state in [([gold], "changed_ok"), ([incorrect], "changed_wrong"), ([], "missed")]:
            audit, facts, _ = text_review.evaluate(self.expected, expected, blocks, decisions=[rule],
                ruler_sha256=RULER, source_directories={"disclosure": self.directory})
            self.assertEqual([x["state"] for x in facts], [state], audit)
        third = block(None, "张红", anchor={**actual_anchor, "insertion": {**actual_anchor["insertion"], "inserted":"other"}},
                      old_context="")
        audit, facts, summary = text_review.evaluate(self.expected, expected, [incorrect, third], decisions=[rule],
            ruler_sha256=RULER, source_directories={"disclosure": self.directory})
        self.assertEqual((facts, summary["pending_review"]), ([], 3))

    def test_incomplete_block_pairing_preserves_both_sides_and_exact_character_offsets(self):
        old, target = " A＋张清\n额１.0", "A+张青\n额1.00 "
        reference = text_review.freeze_text_changes([block(old, target)])
        audit, _, _ = text_review.evaluate(self.expected, reference, [], decisions=[], ruler_sha256=RULER)
        row = audit[0]
        self.assertEqual((row["old"], row["reference"], row["new"]), (old, target, None))
        for key, result in [("reference_edits", target), ("edits", "")]:
            restored = old
            for edit in reversed(row[key]):
                i, before = edit["old_start"], edit["old"]
                self.assertEqual(restored[i:i+len(before)], before)
                restored = restored[:i] + edit["new"] + restored[i+len(before):]
            self.assertEqual(restored, result)

    def test_wrong_source_cannot_establish_truth_and_conflicting_forms_cannot_be_approved(self):
        self.expected["sources"]["gold_sha256"] = self.digest
        self.assertEqual(self.evaluate("张清", "张青", "张青", [self.decision])[2]["pending_review"], 1)
        rule = {**self.decision, "fact": {**self.decision["fact"], "rejected_forms": [" 张青 "]}}
        with self.assertRaisesRegex(ValueError, "SCORE_DISCLOSURE_FORMS_CONFLICT"):
            self.evaluate("张清", "张青", "张青", [rule])

    def test_legacy_amount_visible_on_neither_side_is_not_a_mechanical_miss(self):
        numeric = {"dimension": "number", "kind": "narrative_number", "anchor": {"old_paragraph": 1, "ordinal": 1}}
        hidden = {**numeric, "id": "N-aaaa0001", "expect": "change", "old": {"value": "100"}, "new": {"value": "200"}}
        visible = {**numeric, "id": "N-aaaa0002", "expect": "retain", "old": {"value": "10"}}
        obs = {**numeric, "old": {"value": "10"}, "new": {"value": "10"}, "actual": "unchanged"}
        self.assertEqual(list(text_review.legacy_display_gaps([hidden, visible], {"observations": [obs]})),
                         [hidden["id"]])
