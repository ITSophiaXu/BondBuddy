import unittest

from scripts.eval.core import draft_core
from scripts.eval.scorers.update import align, core


class IssuerNarrativeTest(unittest.TestCase):
    entities = {"issuer": "合成发行有限公司", "issuer_aliases": ["合成发行"], "related_allowed": ["合成投资有限公司"],
                "foreign_entities": []}
    specs = {m["key"]: m for m in draft_core.read_json(draft_core.CATALOG)["metrics"]}
    flow = "2024年1-3月"
    stock = "截至2024年3月末"

    def doc(self, *texts, section="财务会计信息"):
        return {"tables": [], "paragraphs": [
            {"role": "body", "story": "body", "section": [section], "ordinal": i, "order": i,
             "text": text, "locator": {"part": "word/document.xml", "paragraph": i}}
            for i, text in enumerate(texts, 1)
        ]}

    def positions(self, doc, key):
        hits, _ = draft_core.collect_positions({}, doc, self.specs[key], None, "2024-03-31",
                                               align.find_metric_positions, self.entities, metrics=self.specs.values())
        return hits

    def amounts(self, doc, key):
        return [r["gold_number"]["raw"] for r in self.positions(doc, key)]

    def test_external_report_then_explicit_issuer_switch_carries_only_its_own_siblings(self):
        text = ("根据合成投资有限公司编制的季度财务报表，截至2024年3月末，投资平台总资产3万元，负债合计2万元。"
                "2024年1-3月实现营业收入7万元。同期担保人仅提供保证。"
                "截至2024年3月末，发行人总资产8万元，负债合计4万元。")
        doc = self.doc(text)
        self.assertEqual(self.amounts(doc, "consolidated.total_assets"), ["8万元"])
        self.assertEqual(self.amounts(doc, "consolidated.total_liabilities"), ["4万元"])
        self.assertEqual(self.amounts(doc, "consolidated.operating_revenue"), [])

    def test_guarantor_report_switches_to_issuer_in_same_sentence(self):
        doc = self.doc(self.stock + "，担保人合并报表总资产3万元，净资产2万元，发行人总资产8万元，净资产5万元。")
        self.assertEqual(self.amounts(doc, "consolidated.total_assets"), ["8万元"])
        self.assertEqual(self.amounts(doc, "consolidated.net_assets"), ["5万元"])

    def test_documented_investee_profile_and_explicit_issuer_in_one_paragraph(self):
        doc = self.doc("虚构项目有限公司成立于2020年，发行人直接持有其40%的股权。",
                       self.stock + "，该公司资产总额3万元，净资产2万元。",
                       self.flow + "，该公司实现营业收入5万元，发行人实现营业收入9万元。", section="发行人对其他企业的权益投资")
        self.assertEqual(self.amounts(doc, "consolidated.total_assets"), [])
        self.assertEqual(self.amounts(doc, "consolidated.net_assets"), [])
        self.assertEqual(self.amounts(doc, "consolidated.operating_revenue"), ["9万元"])
        general = self.doc("发行人与客户签署合同，由担保人提供保证。", self.stock + "，发行人总资产8万元。")
        self.assertEqual(self.amounts(general, "consolidated.total_assets"), ["8万元"])

    def test_ambiguous_joint_subject_retains_location_and_unresolved_ruler(self):
        doc = self.doc(self.stock + "，担保人与发行人共同披露的总资产为8万元。")
        hit, = self.positions(doc, "consolidated.total_assets")
        self.assertEqual(hit["issuer_attribution"]["status"], "ambiguous")
        self.assertEqual(hit["issuer_attribution"]["locator"]["paragraph"], 1)
        row = {"positions": [hit], "verification_status": "verified"}
        draft_core.compare_gold(row, 80000, "money", True, "other")
        self.assertEqual(row["verification_status"], "unresolved")
        self.assertEqual(hit["gold_result"], "unresolved")
        base = self.doc(self.stock + "，发行人总资产为8万元。")
        frozen, = self.positions(base, "consolidated.total_assets")
        metric = self.specs["consolidated.total_assets"]
        row = {"key": metric["key"], "positions": [{"kind": "narrative_number", "anchor": frozen["anchor"], "pos_id": "C001"}],
               "verification_status": "verified", "applicability": "applicable",
               "expected": {"value": "8", "unit": "CNY_10K", "decimal_places": 0}}
        case = {"case_id": "upd-synthetic", "pending_policy": "other", "inputs": {"source_cutoff": "2023-12-31"}}
        ledger = {"case_id": case["case_id"], "metrics": [row], "entities": self.entities,
                  "periods": {"stock_target": "2024-03-31", "flow_target": {"start": "2024-01-01", "end": "2024-03-31"}}}
        result = core.evaluate_core(case, ledger, base, doc, metrics=list(self.specs.values()))
        verdict, = result["verdicts"]
        self.assertEqual((verdict["verdict"], verdict["reason"]), ("CORE_UNDECIDED", "ambiguous_financial_subject"))
        self.assertEqual(result["unparsed_stale"][0]["issuer_attribution"]["status"], "ambiguous")

    def test_attributable_profit_in_risk_heading_does_not_change_reporting_scope(self):
        doc = self.doc(self.flow + "，发行人净利润为8万元，发行人归属于母公司所有者的净利润为6万元。",
                       section="营业收入、净利润及归属于母公司所有者的净利润下降风险")
        self.assertEqual(self.amounts(doc, "consolidated.net_profit"), ["8万元"])
        self.assertEqual(self.amounts(doc, "parent.net_profit"), [])
        parent = self.doc(self.flow + "，母公司净利润为6万元。", section="母公司利润表")
        self.assertEqual(self.amounts(parent, "parent.net_profit"), ["6万元"])

    def test_segment_margin_and_whole_issuer_in_the_same_paragraph(self):
        doc = self.doc("2023年度，发行人物流业务毛利率为8%。2024年1-3月，该业务毛利率为9%。"
                       "2024年1-3月，发行人综合毛利率为14%。")
        self.assertEqual(self.amounts(doc, "consolidated.gross_margin"), ["14%"])

    def test_partial_liabilities_and_series_before_the_metric_keep_their_own_scope(self):
        doc = self.doc(self.stock + "，发行人已披露的有息负债合计为3万元，占发行人总资产的20%。"
                       + self.stock + "，发行人负债合计为8万元。",
                       "2022年度、2023年度及2024年1-3月，发行人分别实现营业收入3万元、4万元和8万元。")
        self.assertEqual(self.amounts(doc, "consolidated.total_liabilities"), ["8万元"])
        self.assertEqual(self.amounts(doc, "consolidated.operating_revenue"), ["8万元"])


if __name__ == "__main__":
    unittest.main()
