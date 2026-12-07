import unittest

import test_direct_guard_p25 as fixture


class SubmittedUnitsTest(unittest.TestCase):
    loc = "docx/p/2"
    first = "最近两年及一期末，发行人资产总额分别为1,000万元、2,000万元及1,500万元。"
    missing = "2031年资产总额较上年增加1,000万元，增幅为100%，主要原因系流动资产的增加。"
    third = ("最近两年及一期末，发行人的资产中以非流动资产为主，分别为650万元、1,100万元和850万元，"
             "分别占当期期末总资产规模的65.00%、55.00%和56.67%")
    new = ("2030年末、2031年末及2032年6月末，发行人合并口径资产总额分别为1,000万元、2,000万元及1,600万元，"
           "非流动资产分别为650万元、1,100万元及950万元，占当期总资产的比例分别为65.00%、55.00%及59.38%。"
           "2031年资产总额较2030年末增加1,000万元；2032年6月末资产总额较2031年末减少400万元。")

    def setUp(self):
        self.word = fixture.GuardP25Tests()
        self.word.setUp()
        self.addCleanup(self.word.doCleanups)

    def submit(self, old, updated):
        self.word.original_paragraph(self.loc, old)
        self.word.edit(self.loc, updated)
        self.word.commit_model()

    def exercise_late_sentence(self, asset_scope):
        sentence = self.third.replace("发行人的资产", asset_scope) + "。"
        self.submit(self.first + self.missing + sentence, self.new)
        ids = {x["unit_id"] for x in self.word.guard("list_only")["unit_deletion_review"]}
        late = self.loc + "#s3"
        self.assertIn(late + "n3", ids)
        self.assertNotIn(late, ids)
        report = self.word.guard()
        review = {x["unit_id"]: x for x in report["unit_deletion_review"]}
        self.assertEqual(review[self.loc + "#s2"]["group"], "restored")
        self.assertIn(self.missing, self.word.accepted(self.loc))
        self.assertNotIn(sentence, self.word.accepted(self.loc))
        self.assertEqual(review[late]["group"], "unrestored")
        self.assertTrue(review[late]["position_uncertain"])
        self.assertIn("I3", report["invariants"]["failed"])
        self.word.assertI1()
        return late, sentence

    def test_guard_edits_cannot_authorize_restoration_of_a_newly_paired_original_sentence(self):
        self.exercise_late_sentence("发行人的资产")

    def test_a_real_collateral_scope_first_exposed_by_repair_stays_visible_for_review(self):
        late, _ = self.exercise_late_sentence("发行人已抵押的资产")
        repeated = self.word.guard()
        self.assertNotIn("已抵押", self.word.accepted(self.loc))
        review = {r["unit_id"]: r for r in repeated["unit_deletion_review"]}
        self.assertEqual(review[late]["group"], "unrestored")
        self.assertIn("已抵押", review[late]["original"])
        self.assertIn("I3", repeated["invariants"]["failed"])

    def test_a_standalone_deletion_in_the_submission_still_restores_in_place(self):
        head, lost, tail = "经营团队按月核对账龄。", "借款人须交付书面保证。", "每季度盘点存货。"
        self.submit(head + lost + tail, head + tail)
        report = self.word.guard()
        self.assertEqual(self.word.accepted(self.loc), head + lost + tail)
        self.assertEqual(report["reverted_unit_deletions"][0]["method"], "in_place")
        self.assertNotIn("I3", report["invariants"]["failed"])
        self.word.assertI1()

    def test_a_new_submission_can_report_a_previous_late_sentence_as_a_real_deletion(self):
        late, sentence = self.exercise_late_sentence("发行人已抵押的资产")
        self.submit(self.first + self.missing + sentence, self.first + self.missing)
        report = self.word.guard()
        entry = next(r for r in report["unit_deletion_review"] if r["unit_id"] == late)
        self.assertEqual(entry["group"], "restored")
        self.assertIn(sentence, self.word.accepted(self.loc))
        self.word.assertI1()
