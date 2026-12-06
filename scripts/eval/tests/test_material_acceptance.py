import unittest

from scripts.eval.scorers.update import changes, material_acceptance, text_review


OLD = {"part": "word/document.xml", "paragraph": 4}
CURRENT = {"part": "word/document.xml", "paragraph": 5}
ANCHOR = {"section": ["财务"], "paragraph": 4}


def amount(value):
    return {"value": str(value), "unit": "CNY_10K", "decimal_places": 0}


def numeric(old, target, actual, *, old_loc=OLD, new_loc=CURRENT, strength="strict", identifier="N-1"):
    action = "insert" if old is None else "delete" if target is None else "retain" if old == target else "change"
    item = dict(id=identifier, dimension="number", kind="narrative_number", expect=action,
                strength=strength, anchor=ANCHOR, old=old, new=target)
    observation = dict(item, new=actual, old_locator=old_loc, new_locator=new_loc,
                       actual=text_review._operation(old, actual))
    expected = {"items": [item], "sources": {"gold_sha256": "a" * 64}, "case_id": "sample"}
    rows = changes.evaluate_changes(expected, {"observations": [observation]})
    return expected, rows


def block(old, target, actual):
    source = dict(anchor=ANCHOR, old=old, new=target, old_locator=OLD if old is not None else None,
                  new_locator=CURRENT if target is not None else None, context="")
    observed = dict(source, new=actual, new_locator=CURRENT if actual is not None else None)
    expected = {"items": [], "case_id": "sample", "sources": {"gold_sha256": "a" * 64}}
    target_blocks = text_review.freeze_text_changes([source])
    expected["text_changes"] = target_blocks
    audit, facts, _ = text_review.evaluate(expected, target_blocks, [observed], decisions=[],
                                           ruler_sha256="b" * 64)
    return expected, facts, audit


def review(item_id, status="missing", **fields):
    return dict(item_id=item_id, status=status, reason="原件缺逐户余额确认函", **fields)


class MaterialAcceptanceTest(unittest.TestCase):
    def test_numeric_target_old_wrong_delete_and_unauthorized_addition(self):
        for old, target, delivered, result in ((10, 20, 20, "pass"), (10, 20, 10, "fail"),
                                               (10, None, None, "pass"), (10, None, 10, "fail"),
                                               (10, 10, 30, "fail")):
            with self.subTest(old=old, target=target, delivered=delivered):
                expected, rows = numeric(amount(old), amount(target) if target else None,
                                         amount(delivered) if delivered else None,
                                         new_loc=CURRENT if delivered else None)
                summary, _ = material_acceptance.evaluate(expected, rows, [], None)
                self.assertEqual(summary["verdict"], result)
        expected, rows = numeric(amount(10), amount(20), amount(20))
        extra = dict(rows[0], id="X-1", expect=None, raw_state="extra_addition", state="extra_addition",
                     actual="added", detail={"old": None, "new": amount(3)}, old_locator=None)
        summary, _ = material_acceptance.evaluate(expected, rows + [extra], [], [])
        self.assertEqual((summary["verdict"], summary["extra_count"]), ("fail", 1))

    def test_missing_requires_original_value_and_real_observation(self):
        for value, loc, verdict in ((10, CURRENT, "pass"), (20, CURRENT, "fail"), (10, None, "pending_human")):
            expected, rows = numeric(amount(10), amount(20), amount(value), new_loc=loc)
            summary, _ = material_acceptance.evaluate(expected, rows, [], [review("N-1")])
            self.assertEqual(summary["verdict"], verdict)
            self.assertEqual(summary["required_changes"]["total"], 0)
        expected, rows = numeric(None, amount(20), None, old_loc=None, new_loc=None)
        self.assertNotEqual(material_acceptance.evaluate(expected, rows, [], [review("N-1")])[0]["verdict"], "pass")
        expected, rows = numeric(None, amount(20), amount(20), old_loc=None)
        self.assertEqual(material_acceptance.evaluate(expected, rows, [], [review("N-1")])[0]["verdict"], "fail")

    def test_soft_cover_and_marked_pending_cannot_substitute_for_a_target_value(self):
        expected, rows = numeric(amount(10), amount(20), amount(30), strength="soft")
        self.assertEqual(rows[0]["state"], "covered")
        self.assertEqual(material_acceptance.evaluate(expected, rows, [], None)[0]["verdict"], "fail")
        expected, rows = numeric(amount(10), amount(20), {"marker": "【X】"})
        self.assertEqual(material_acceptance.evaluate(expected, rows, [], None)[0]["verdict"], "fail")

    def test_one_missing_text_field_keeps_its_sibling_in_scope(self):
        old = "董事长为张三，营业收入10万元。"
        target = "董事长为李四，营业收入20万元。"
        for delivered, outcome in (("董事长为张三，营业收入20万元。", "pass"), (old, "fail"), (target, "fail")):
            expected, rows, audit = block(old, target, delivered)
            exception = review(audit[0]["id"], selector={"prefix": "董事长为", "suffix": "，营业收入"})
            summary, _ = material_acceptance.evaluate(expected, rows, audit, [exception])
            self.assertEqual(summary["verdict"], outcome)

    def test_empty_or_unavailable_reference_is_unscoreable(self):
        for expected, readable in (({"items": [], "sources": {}}, True),
                                   ({"items": [], "sources": {"gold_sha256": "a" * 64}}, False),
                                   ({"items": [], "sources": {"gold_sha256": "a" * 64}}, True)):
            self.assertEqual(material_acceptance.evaluate(expected, [], [], None, readable=readable)[0]["verdict"],
                             "not_run")

    def test_same_financial_field_in_raw_text_and_numeric_readout(self):
        source = "余额10万元，收入20万元。"
        target = "余额15万元，收入30万元。"
        old_loc = {**OLD, "start": 2, "end": 6}
        new_loc = {**CURRENT, "start": 2, "end": 6}
        for delivered, verdict in (("余额10万元，收入30万元。", "pass"), (source, "fail")):
            expected, rows = numeric(amount(10), amount(15), amount(10), old_loc=old_loc, new_loc=new_loc)
            text, _, audit = block(source, target, delivered)
            expected.update(text_changes=text["text_changes"])
            for rule in (review("N-1"), review(audit[0]["id"], selector={"prefix": "余额", "suffix": "，收入"})):
                with self.subTest(delivered=delivered, rule=rule["item_id"]):
                    summary, _ = material_acceptance.evaluate(expected, rows, audit, [rule])
                    self.assertEqual(summary["verdict"], verdict)
                    self.assertEqual(summary["missing"], {"correct": 1, "total": 1})

    def test_historical_amount_cannot_be_relabelled_as_the_current_period(self):
        old = "截至2025年6月30日余额10万元。"
        target = "截至2025年9月30日余额15万元。"
        delivered = "截至2025年9月30日余额10万元。"
        start = old.index("10万元")
        expected, rows = numeric(amount(10), amount(15), amount(10),
                                 old_loc={**OLD, "start": start, "end": start+4},
                                 new_loc={**CURRENT, "start": start, "end": start+4})
        _, _, audit = block(old, target, delivered)
        summary, evidence = material_acceptance.evaluate(expected, rows, audit, [review("N-1")])
        self.assertEqual(summary["verdict"], "fail")
        self.assertEqual(evidence[0]["reason"], "historical_content_or_scope_changed")

    def test_scoped_dates_before_and_after_a_missing_field(self):
        examples = (
            ("董事长为张三（截至2023年12月31日），", "董事长为李四（截至2024年12月31日），",
             {"prefix": "董事长为", "suffix": "（"}),
            ("截至2023年12月31日，董事长为张三；", "截至2024年12月31日，董事长为李四；",
             {"prefix": "董事长为", "suffix": "；"}),
            ("董事长为张三，任期至2023年12月31日。", "董事长为李四，任期至2024年12月31日。",
             {"prefix": "董事长为", "suffix": "，任期"}),
            ("董事长为张三，有效期截至2023年12月31日。", "董事长为李四，有效期截至2024年12月31日。",
             {"prefix": "董事长为", "suffix": "，有效期"}),
        )
        for historic, current, selector in examples:
            financial_old = "截至2023年9月30日营业收入10万元。"
            financial_new = "截至2024年9月30日营业收入20万元。"
            for output, verdict in ((historic + financial_new, "pass"),
                                    (current.replace("李四", "张三") + financial_new, "fail"),
                                    (historic + financial_old, "fail")):
                with self.subTest(output=output):
                    expected, rows, audit = block(historic + financial_old, current + financial_new, output)
                    summary, _ = material_acceptance.evaluate(expected, rows, audit, [review(audit[0]["id"], selector=selector)])
                    self.assertEqual(summary["verdict"], verdict)

    def test_unknown_and_unresolved_are_distinct_and_numbers_cannot_lose_precision(self):
        expected, rows = numeric(amount(10), amount(20), amount(20))
        expected["items"][0]["source"] = "unknown"
        self.assertEqual(material_acceptance.evaluate(expected, rows, [], [])[0]["verdict"], "pass")
        self.assertEqual(material_acceptance.evaluate(expected, rows, [], [review("N-1", "unresolved")])[0]["verdict"],
                         "pending_human")
        target = {"value": "10.04", "unit": "CNY_10K", "decimal_places": 2}
        expected, rows = numeric(amount(9), target, amount(10))
        self.assertEqual(material_acceptance.evaluate(expected, rows, [], [])[0]["verdict"], "fail")

    def test_omitted_new_disclosure_needs_observed_historical_neighbors(self):
        paragraph = {"part": "word/document.xml", "paragraph": 1}
        anchor = {"section": ["财务"], "block_kind": "paragraph", "insertion": {"between_old": [paragraph, None]}}
        source = dict(old=None, new="新事项", anchor=anchor, old_locator=None, new_locator=CURRENT, context="")
        historical = dict(anchor={"historical_locator": paragraph}, old="保留行", new="保留行",
                          old_locator=paragraph, new_locator=paragraph, context="")
        expected = {"sources": {"gold_sha256": "a" * 64}, "items": [], "case_id": "sample"}
        refs = text_review.freeze_text_changes([source])
        audit, rows, _ = text_review.evaluate(expected, refs, [historical], decisions=[], ruler_sha256="b" * 64)
        rule = review(refs[0]["id"])
        self.assertEqual(material_acceptance.evaluate(expected, rows, audit, [rule])[0]["verdict"], "pending_human")
        self.assertEqual(material_acceptance.evaluate(expected, rows, audit, [rule], actual_blocks=[historical],
                                                      reference_changes=refs)[0]["verdict"], "pass")

    def test_unauthorized_edits_keep_the_preservation_denominator_and_deduplicate_the_same_field(self):
        source = "存续债券余额10万元。"
        for actual, numeric_value in ((None, None), ("存续债券余额50万元。", amount(50))):
            expected, rows = numeric(amount(10), amount(10), numeric_value,
                                     old_loc={**OLD, "start": 6, "end": 10},
                                     new_loc={**CURRENT, "start": 6, "end": 10} if actual else None)
            _, _, audit = block(source, source, actual)
            summary, evidence = material_acceptance.evaluate(expected, rows, audit, [])
            self.assertEqual(summary["verdict"], "fail")
            self.assertEqual(summary["baseline"], {"correct": 0, "total": 2})
            self.assertEqual(summary["extra_count"], 1)
            self.assertTrue(all(i["extra_change"] for i in evidence))

    def test_unsupported_new_amount_can_be_omitted_while_other_disclosures_change(self):
        source, target = "授信额度：。", "授信额度：15万元。"
        neighbor = {"part": "word/document.xml", "paragraph": 25}
        other = dict(old="收入10万元", reference="收入20万元", new="收入20万元", id="B-other",
                     anchor={"historical_locator": neighbor}, old_locator=neighbor, new_locator=neighbor,
                     reference_locator=neighbor, actual="changed")
        for delivered, outcome in ((source, "pass"), (target, "fail")):
            expected, rows = numeric(None, amount(15), amount(15) if delivered == target else None,
                                     old_loc=None, new_loc={**CURRENT, "start": 5, "end": 9} if delivered == target else None)
            _, _, audit = block(source, target, delivered)
            refs = [{**expected["items"][0], "actual": "added", "old_locator": None,
                     "new_locator": {**CURRENT, "start": 5, "end": 9}}]
            summary, _ = material_acceptance.evaluate(expected, rows, audit + [other], [review("N-1")],
                                                       reference_observations=refs)
            self.assertEqual(summary["verdict"], outcome)

    def test_missing_new_amount_does_not_exempt_an_independent_default_disclosure(self):
        neighbor = {"part": "word/document.xml", "paragraph": 1}
        historical = dict(anchor={"historical_locator": neighbor}, old="保留行", new="保留行",
                          old_locator=neighbor, new_locator=neighbor, context="")
        anchor = {"section": ["财务"], "block_kind": "paragraph", "insertion": {"between_old": [neighbor, None]}}
        for wording, allowed in (("本次新增保证金为9万元。", True), ("发生违约且保证金为9万元。", False)):
            expected, rows = numeric(None, amount(9), None, old_loc=None, new_loc=None)
            source = dict(old=None, new=wording, anchor=anchor, old_locator=None, new_locator=CURRENT, context="")
            refs = text_review.freeze_text_changes([source])
            audit, _, _ = text_review.evaluate(expected, refs, [historical], decisions=[], ruler_sha256="b" * 64)
            start = wording.index("9万元")
            native = [{**expected["items"][0], "actual": "added", "old_locator": None,
                       "new_locator": {**CURRENT, "start": start, "end": start+3}}]
            summary, _ = material_acceptance.evaluate(expected, rows, audit, [review("N-1")],
                                                       actual_blocks=[historical], reference_changes=refs,
                                                       reference_observations=native)
            self.assertEqual(summary["verdict"] == "pass", allowed)


if __name__ == "__main__":
    unittest.main()
