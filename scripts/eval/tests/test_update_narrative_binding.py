import unittest

from scripts.eval.scorers.update import align, core


class NarrativeFinancialBindingTest(unittest.TestCase):
    stock = {"end": "2024-03-31"}
    flow = {"start": "2024-01-01", "end": "2024-03-31"}
    labels = ("资产总计", "负债合计", "所有者权益合计", "销售费用", "管理费用", "营业收入")

    def document(self, *texts):
        return {"tables": [], "paragraphs": [
            {"role": "body", "story": "body", "section": ["财务会计信息"], "ordinal": i,
             "text": text, "locator": {"part": "word/document.xml", "paragraph": i}}
            for i, text in enumerate(texts, 1)
        ]}

    def values(self, text, label, period):
        doc = self.document(text)
        metrics = [{"label": name} for name in self.labels]
        hits = align.find_metric_positions(doc, labels=[label], period=period, scope="consolidated", metrics=metrics)
        return [h["number"]["raw"] for h in hits]

    def test_multiple_amount_and_share_series_share_dates_but_keep_their_subjects(self):
        text = ("2022年末、2023年末及2024年3月末，发行人资产总计分别为6万元、7万元和8万元，"
                "占流动资产的比重分别为11%、12%和13%。")
        self.assertEqual(self.values(text, "资产总计", self.stock), ["8万元"])
        text = ("2023年度及2024年1-3月，销售费用分别为3万元和4万元，管理费用分别为5万元和6万元，"
                "占营业收入的比重分别为10%和15%。")
        self.assertEqual(self.values(text, "销售费用", self.flow), ["4万元"])
        self.assertEqual(self.values(text, "管理费用", self.flow), ["6万元"])
        self.assertEqual(self.values(text, "营业收入", self.flow), [])

    def test_range_of_year_ends_supplies_each_annual_date_in_a_series(self):
        for years in ("2021-2023年末", "2021年末-2023年末"):
            text = f"截至{years}及2024年3月末，发行人资产总计分别为4万元、5万元、6万元和7万元。"
            with self.subTest(years=years):
                self.assertEqual(self.values(text, "资产总计", self.stock), ["7万元"])
                self.assertEqual(self.values(text, "资产总计", {"end": "2022-12-31"}), ["5万元"])

    def test_adjacent_duplicate_year_leaves_the_duplicated_period_unresolved(self):
        text = ("2021年、2021年、2022年、2023年末和2024年1-3月，发行人管理费用分别为"
                "4万元、5万元、6万元和7万元。")
        self.assertEqual(self.values(text, "管理费用", self.flow), ["7万元"])
        self.assertEqual(self.values(text, "管理费用", {"start": "2021-01-01", "end": "2021-12-31"}), [])

    def test_unmatched_series_cardinality_does_not_assign_all_values_to_last_date(self):
        text = "截至2024年3月末，发行人资产总计分别为3万元、4万元及5万元。"
        self.assertEqual(self.values(text, "资产总计", self.stock), [])

    def test_each_of_several_accounts_can_have_one_value_at_the_same_date(self):
        text = "截至2024年3月末，合并资产总计、负债合计及所有者权益合计分别为8万元、6万元及2万元。"
        for label, amount in zip(self.labels, ("8万元", "6万元", "2万元")):
            with self.subTest(label=label):
                self.assertEqual(self.values(text, label, self.stock), [amount])

    def test_ratio_denominator_is_not_its_amount_but_an_explicit_wrong_unit_survives(self):
        separate = "截至2024年3月末，发行人担保余额占资产总计的12%。"
        self.assertEqual(self.values(separate, "资产总计", self.stock), [])
        wrong = "截至2024年3月末，发行人资产总计为12%。"
        self.assertEqual(self.values(wrong, "资产总计", self.stock), ["12%"])

    def test_scoring_finds_wrong_unit_and_does_not_flag_a_denominator_or_a_bound_sibling(self):
        text = "截至2024年3月末，发行人资产总计为8万元。"
        separate = "截至2024年3月末，发行人担保余额占资产总计的12%。"
        grouped = "截至2024年3月末，发行人资产总计、负债合计及所有者权益合计分别为8万元、6万元及2万元。"
        frozen = self.document(text)
        metrics = [{"key": f"consolidated.m{i}", "label": label, "scope": "consolidated", "period_kind": "stock"}
                   for i, label in enumerate(self.labels)]
        hit, = align.find_metric_positions(frozen, labels=["资产总计"], period=self.stock, scope="consolidated", metrics=metrics)
        row = {"key": metrics[0]["key"], "applicability": "applicable", "verification_status": "verified",
               "expected": {"value": "8", "unit": "CNY_10K", "decimal_places": 0},
               "positions": [{"kind": hit["kind"], "anchor": hit["anchor"], "pos_id": "C001"}]}
        case = {"case_id": "upd-synthetic", "pending_policy": "other", "inputs": {"source_cutoff": "2023-12-31"}}
        ledger = {"case_id": case["case_id"], "metrics": [row], "periods": {"stock_target": self.stock["end"],
                                                                          "flow_target": self.flow}}
        wrong = core.evaluate_core(case, ledger, frozen, self.document(text.replace("8万元", "12%")), metrics=metrics)
        self.assertEqual([v["verdict"] for v in wrong["verdicts"]], ["CORE_WRONG"])
        checked = core.evaluate_core(case, ledger, frozen, self.document(text, separate, grouped), metrics=metrics)
        self.assertEqual(checked["unparsed_stale"], [])


if __name__ == "__main__":
    unittest.main()
