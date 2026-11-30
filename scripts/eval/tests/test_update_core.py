import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.eval.fixtures.synthetic.make_fixture import make_fixture
from scripts.eval.scorers.update import align, core, docx_model


class CoreLedgerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        examples = Path(__file__).resolve().parents[1] / "schemas" / "examples"
        cls.metrics = json.loads((examples / "metric-set-v1.json").read_text(encoding="utf-8"))["metrics"]
        cls.catalog = {m["key"].partition(".")[2]: m for m in cls.metrics if m["scope"] == "consolidated"}
        cls.catalog["total_assets"] = dict(cls.catalog["total_assets"], aliases=["总资产"])
        cls.catalog["debt_to_asset_ratio"] = dict(cls.catalog["debt_to_asset_ratio"], unit="PERCENT")
        cls.catalog["ebitda_interest_coverage"] = dict(cls.catalog["ebitda_interest_coverage"], unit="TIMES")
        cls.metrics = list(cls.catalog.values())
        with TemporaryDirectory() as root:
            paths = make_fixture(root)
            cls.base = docx_model.read_docx(paths["historical.docx"])
            cls.gold = docx_model.read_docx(paths["gold.docx"])
        cls.case = {"case_id": "upd-synthetic", "pending_policy": "other", "inputs": {"source_cutoff": "2025-12-31"}}
        cls.periods = {"stock_target": "2026-06-30", "flow_target": {"start": "2026-01-01", "end": "2026-06-30"},
                       "glossary_terms": cls.gold["glossary_terms"]}

    def freeze(self, name, expected=None, *, behavior=None):
        metric = self.catalog[name]
        period = self.periods["flow_target"] if metric["period_kind"] == "flow" else {"end": self.periods["stock_target"]}
        hits = align.find_metric_positions(self.gold, labels=[metric["label"], *metric["aliases"]], period=period,
                                           scope=metric["scope"], metrics=self.metrics)
        positions = [{"kind": h["kind"], "anchor": h["anchor"], "pos_id": f"{name}-{i}"} for i, h in enumerate(hits, 1)]
        self.assertTrue(positions, name)
        row = {"key": metric["key"], "applicability": "not_derivable" if behavior else "applicable",
               "verification_status": "verified", "positions": positions}
        if behavior:
            row.update(expected_behavior=behavior, reason="合成材料无法推导")
        if expected is not None:
            row["expected"] = {"value": expected, "unit": metric.get("unit") or "CNY_10K", "decimal_places": 2}
        return row

    def score(self, rows, doc=None, *, decisions=(), policy="other", issuer_disclosure=None, base=None):
        case = dict(self.case, pending_policy=policy)
        ledger = {"case_id": case["case_id"], "metrics": rows, "periods": self.periods}
        return core.evaluate_core(case, ledger, self.base if base is None else base, doc if doc is not None else self.gold,
                                  metrics=self.metrics, decisions=decisions, issuer_disclosure=issuer_disclosure)

    def change_cell(self, output, label, value, caption="合并资产负债表"):
        table = next(t for t in output["tables"] if caption in t["caption"])
        row = next(r for r in table["rows"] if r["label"] == label)
        row["cells"][-1]["text"] = value
        return row["cells"][-1]["locator"]

    def test_d2_01_02_04_05_06_07_values_use_the_frozen_target_and_display_precision(self):
        assets = self.freeze("total_assets", "100.00")
        perfect = self.score([assets])["verdicts"]
        self.assertEqual([(h["verdict"], h["correct"]) for h in perfect], [("CORE_CORRECT", True)] * 2)
        self.assertNotEqual(perfect[0]["locator"], perfect[1]["locator"])
        for value, code in [("198.37", "CORE_WRONG"), ("１，０００，０００元", "CORE_CORRECT"),
                            ("1000000.00", "CORE_WRONG"), ("100.0", "CORE_CORRECT")]:
            with self.subTest(value=value):
                output = copy.deepcopy(self.gold)
                self.change_cell(output, "资产总计", value)
                self.assertEqual(self.score([assets], output)["verdicts"][0]["verdict"], code)
        for value, code in [("零", "CORE_CORRECT"), ("—", "CORE_CORRECT"), ("", "CORE_UNDECIDED")]:
            with self.subTest(value=value):
                output = copy.deepcopy(self.gold)
                self.change_cell(output, "递延收益", value)
                self.assertEqual(self.score([self.freeze("deferred_income", "0.00")], output)["verdicts"][0]["verdict"], code)
        output = copy.deepcopy(self.gold)
        self.change_cell(output, "资产负债率", "50.01%", "主要财务指标")
        ratio = self.freeze("debt_to_asset_ratio", "50.00")
        self.assertEqual(self.score([ratio], self.gold)["verdicts"][0]["verdict"], "CORE_CORRECT")
        self.assertEqual(self.score([ratio], output)["verdicts"][0]["verdict"], "CORE_WRONG")

    def test_d2_03_stale_text_and_outside_frozen_positions_including_table_cell_prose(self):
        assets = self.freeze("total_assets", "100.00")
        output = copy.deepcopy(self.gold)
        paragraph = next(p for p in output["paragraphs"] if "分别为" in p["text"])
        paragraph["text"] = paragraph["text"].replace("100.00万元", "91.00万元")
        output["paragraphs"].append(dict(paragraph, section=["附录"], ordinal=1, locator={"part": "word/footer1.xml", "paragraph": 2},
                                         story="footer:default", text="截至2026年6月末，合并总资产为91.00万元。"))
        cell = output["tables"][0]["rows"][1]["cells"][-1]
        cell["text"] = "截至2026-06-30，合并总资产为91.00万元。"
        report = self.score([assets], output)
        self.assertEqual([v["verdict"] for v in report["verdicts"]], ["CORE_CORRECT", "CORE_STALE"])
        self.assertEqual(len(report["stale_hits"]), 3)
        self.assertTrue(any("cell" in h["locator"] for h in report["stale_hits"]))

    def test_whole_document_keeps_an_unexpected_target_value_outside_correct_frozen_positions(self):
        assets = self.freeze("total_assets", "100.00")
        for value, unexpected, stale, unparsed in (
            ("145.67万元", 1, 0, 0),
            ("91.00万元", 0, 1, 0),
            ("100.00万元", 0, 0, 0),
            ("【待人工确认】", 0, 0, 0),
            ("若干万元", 0, 0, 1),
        ):
            with self.subTest(value=value):
                output = copy.deepcopy(self.gold)
                template = next(p for p in output["paragraphs"] if "分别为" in p["text"])
                locator = {"part": "word/document.xml", "paragraph": 93}
                extra = dict(template, section=["附录"], ordinal=1, locator=locator,
                             text=f"截至2026年6月末，合并总资产为{value}。")
                output["paragraphs"].append(extra)
                report = self.score([assets], output)
                self.assertEqual([(v["verdict"], v["correct"]) for v in report["verdicts"]],
                                 [("CORE_CORRECT", True)] * 2)
                review = report["unexpected_target_values"]
                self.assertEqual((len(review), len(report["stale_hits"]), len(report["unparsed_stale"])),
                                 (unexpected, stale, unparsed))
                if unexpected:
                    hit = review[0]
                    self.assertEqual((hit["key"], hit["expected"], hit["actual"]["value"], hit["actual"]["unit"],
                                      hit["reason"]), (assets["key"], assets["expected"], "145.67", "CNY_10K",
                                                      "unexpected_target_value"))
                    self.assertEqual({k: hit["locator"][k] for k in locator}, locator)
                    self.assertEqual(extra["text"][hit["locator"]["start"]:hit["locator"]["end"]], value)

    def test_unparseable_target_text_is_reviewable_in_or_out_of_the_frozen_ledger(self):
        assets = self.freeze("total_assets", "100.00")
        for text in ("截至2026年6月末，合并总资产为（100.00万元）。", "截至2026年6月末，合并总资产为若干万元。"):
            with self.subTest(text=text):
                output = copy.deepcopy(self.gold)
                paragraph = next(p for p in output["paragraphs"] if "分别为" in p["text"])
                paragraph["text"] = text
                report = self.score([assets], output)
                self.assertEqual(report["verdicts"][1]["verdict"], "CORE_UNDECIDED")
                self.assertIsNone(report["verdicts"][1]["correct"])
                self.assertEqual(len(report["unparsed_stale"]), 1)
                self.assertEqual(report["stale_hits"], [])

    def test_d2_08_09_10_pending_marker_policy_and_unsupported_target_number(self):
        conditional = self.freeze("ebitda_interest_coverage", behavior="pending_marker")
        for policy, value, code, correct in (
            ("other", "【待人工确认】", "CORE_PENDING_MARKED", True),
            ("other", "【X】", "CORE_PENDING_MARKED", False),
            ("ppn", "【X】", "CORE_PENDING_MARKED", True),
            ("szse_private", "【待补充】", "CORE_PENDING_MARKED", False),
            ("other", "7.20", "CORE_PENDING_EXPECTED_MISSING", False),
        ):
            with self.subTest(policy=policy, value=value):
                output = copy.deepcopy(self.gold)
                self.change_cell(output, "EBITDA利息保障倍数", value, "主要财务指标")
                verdict = self.score([conditional], output, policy=policy)["verdicts"][0]
                self.assertEqual((verdict["verdict"], verdict["correct"]), (code, correct))
        assets = self.freeze("total_assets", "100.00")
        output = copy.deepcopy(self.gold)
        self.change_cell(output, "资产总计", "【待人工确认】")
        verdict = self.score([assets], output)["verdicts"][0]
        self.assertEqual((verdict["verdict"], verdict["correct"]), ("CORE_PENDING_MARKED", False))

    def test_d2_18_retain_old_requires_same_value_and_same_original_time(self):
        required = self.freeze("total_assets", "100.00")
        missing = self.score([required], self.base)["verdicts"]
        self.assertEqual([(v["verdict"], v["correct"]) for v in missing], [("CORE_MISSING", None)] * 2)
        for behavior in ("either", "retain_old"):
            with self.subTest(behavior=behavior):
                allowed = self.freeze("total_assets", behavior=behavior)
                retained = self.score([allowed], self.base)["verdicts"]
                self.assertEqual([(v["verdict"], v["correct"]) for v in retained], [("CORE_RETAINED_AS_EXPECTED", True)] * 2)
                changed = copy.deepcopy(self.base)
                self.change_cell(changed, "资产总计", "99.99")
                self.assertFalse(self.score([allowed], changed)["verdicts"][0]["correct"])
                copied_forward = copy.deepcopy(self.gold)
                self.change_cell(copied_forward, "资产总计", "91.00")
                self.assertEqual(self.score([allowed], copied_forward)["verdicts"][0]["verdict"], "CORE_PENDING_EXPECTED_MISSING")
        historical_flow = self.freeze("ebitda_interest_coverage", behavior="retain_old")
        self.assertEqual(self.score([historical_flow], self.base)["verdicts"][0]["verdict"], "CORE_RETAINED_AS_EXPECTED")

    def test_unverified_rows_keep_their_ledger_and_no_position_is_fabricated(self):
        unresolved = self.freeze("total_assets", "100.00")
        unresolved.update(verification_status="unresolved", reason="两份合成依据冲突")
        unlocated = {"key": "parent.bonds_payable", "applicability": "unresolved", "verification_status": "unresolved",
                     "reason": "没有位置", "positions": []}
        exempt = dict(unlocated, key="parent.net_profit", applicability="not_applicable", verification_status="not_applicable")
        report = self.score([unresolved, unlocated, exempt])
        self.assertEqual([v["correct"] for v in report["verdicts"]], [None, None])
        self.assertEqual([v["verdict"] for v in report["verdicts"]], ["CORE_UNDECIDED"] * 2)
        self.assertEqual([(m["key"], m["position_count"]) for m in report["unresolved_metrics"]],
                         [(unresolved["key"], 2), (unlocated["key"], 0)])

    def test_one_actual_cell_cannot_satisfy_two_competing_frozen_positions(self):
        row = self.freeze("total_assets", "100.00")
        original = row["positions"][0]
        row["positions"] = [original, dict(original, pos_id="another-position")]
        verdicts = self.score([row])["verdicts"]
        self.assertEqual([(v["verdict"], v["correct"]) for v in verdicts], [("CORE_UNDECIDED", None)] * 2)
        self.assertTrue(all(v["reason"] == "ambiguous_location" for v in verdicts))

    def test_asset_scan_uses_the_substantive_heading_above_a_unit_caption(self):
        row = self.freeze("total_assets", "100.00")
        output = copy.deepcopy(self.gold)
        main = next(t for t in output["tables"] if "合并资产负债表" in t["caption"])
        other = copy.deepcopy(main)
        order = max(b["order"] for b in [*output["tables"], *output["paragraphs"]]) + 1
        common = dict(story=main["story"], section=main["section"], role="normal", ordinal=1001)
        output["paragraphs"].extend([
            dict(common, text="担保方主要财务数据", order=order, locator={"part": "word/document.xml", "paragraph": 900}),
            dict(common, text="单位：万元", order=order+1, locator={"part": "word/document.xml", "paragraph": 901}),
        ])
        other.update(title="单位：万元", caption="单位：万元", order=order+2, ordinal=1001)
        other["locator"]["table"] = 900
        for r in other["rows"]:
            for cell in r["cells"]:
                cell["locator"]["table"] = 900
            if r["label"] == "资产总计":
                r["cells"][-1]["text"] = "27.12"
        output["tables"].append(other)
        result = self.score([row], output)
        self.assertEqual([v["verdict"] for v in result["verdicts"]], ["CORE_CORRECT", "CORE_CORRECT"])
        self.assertEqual(result["unexpected_target_values"], [])

    def test_extra_stale_scan_respects_issuer_qualification_and_position_specific_old_values(self):
        row = self.freeze("total_assets", "100.00")
        row["positions"][0]["old_number"] = {"status": "value", "value": "77.31", "unit": "CNY_10K"}
        output = copy.deepcopy(self.gold)
        loc = self.change_cell(output, "资产总计", "77.31")
        paragraph = next(p for p in output["paragraphs"] if "分别为" in p["text"])
        paragraph["text"] = paragraph["text"].replace("100.00万元", "77.31万元")
        output["paragraphs"].append(dict(paragraph, section=["担保方财务"], ordinal=1, locator={"part": "word/document.xml", "paragraph": 93},
                                         text="截至2026年6月末，合并总资产为91.00万元。"))
        def issuer(position, entities):
            return "担保方财务" not in position["anchor"]["section"]
        report = self.score([row], output, issuer_disclosure=issuer)
        self.assertEqual([(h["locator"], h["actual"]["value"]) for h in report["stale_hits"]], [(loc, "77.31")])
        self.assertEqual([v["verdict"] for v in report["verdicts"]], ["CORE_STALE", "CORE_WRONG"])
        self.assertEqual([h["locator"] for h in report["unexpected_target_values"]],
                         [report["verdicts"][1]["locator"]])

    def test_preexisting_target_period_value_is_stale_only_at_its_original_position(self):
        row = self.freeze("total_assets", "100.00")
        base = copy.deepcopy(self.gold)
        loc = self.change_cell(base, "资产总计", "77.31")
        output = copy.deepcopy(base)
        p = next(p for p in output["paragraphs"] if "分别为" in p["text"])
        p["text"] = p["text"].replace("100.00万元", "77.31万元")
        report = self.score([row], output, base=base)
        self.assertEqual([h["locator"] for h in report["stale_hits"]], [loc])
        self.assertEqual([v["verdict"] for v in report["verdicts"]], ["CORE_STALE", "CORE_WRONG"])

    def test_a_more_similar_foreign_quote_cannot_hide_the_issuer_position(self):
        row = self.freeze("total_assets", "100.00")
        output = copy.deepcopy(self.gold)
        p = next(p for p in output["paragraphs"] if "分别为" in p["text"])
        foreign = dict(p, text=p["text"].replace("发行人", "外部样本"), ordinal=91,
                       locator={"part": "word/document.xml", "paragraph": 91})
        output["paragraphs"].append(foreign)
        p["text"] = "截至2026年6月末，合并总资产为100.00万元。"
        def issuer(position, entities):
            return "外部样本" not in position["anchor"].get("quote_hint", "")
        report = self.score([row], output, issuer_disclosure=issuer)
        self.assertEqual(report["verdicts"][1]["verdict"], "CORE_CORRECT")

    def test_d2_32_reviews_reuse_only_the_same_case_position_and_normalized_form_until_revoked(self):
        row = self.freeze("total_assets", "100.00")
        output = copy.deepcopy(self.gold)
        self.change_cell(output, "资产总计", "甲 乙")
        original = self.score([row], output)["verdicts"][0]
        form = original["output_form_sha256"]
        decision = {"case_id": self.case["case_id"], "pos_id": original["pos_id"], "output_form_sha256": form,
                    "decision": "equivalent", "reviewer": "合成复核人"}
        for override in ({"case_id": "another-case"}, {"pos_id": "another-position"}, {"output_form_sha256": "0"*64}):
            self.assertIsNone(self.score([row], output, decisions=[dict(decision, **override)])["verdicts"][0]["correct"])
        self.change_cell(output, "资产总计", "甲乙")
        accepted = self.score([row], output, decisions=[decision])["verdicts"][0]
        self.assertTrue(accepted["correct"] and accepted["ignored"])
        rejected = self.score([row], output, decisions=[dict(decision, decision="fail")])["verdicts"][0]
        self.assertFalse(rejected["correct"])
        revoked = self.score([row], output, decisions=[decision, dict(decision, decision="revoked")])["verdicts"][0]
        self.assertIsNone(revoked["correct"])
        self.change_cell(output, "资产总计", "乙甲")
        self.assertIsNone(self.score([row], output, decisions=[decision])["verdicts"][0]["correct"])

    def test_missing_form_uses_the_corresponding_output_passage(self):
        row = self.freeze("total_assets", "100.00")
        output = copy.deepcopy(self.gold)
        passage = next(p for p in output["paragraphs"] if "分别为" in p["text"])
        passage["text"] = "此处只有合成说明甲。"
        first = self.score([row], output)["verdicts"][1]
        self.assertEqual(first["verdict"], "CORE_MISSING")
        decision = {"case_id": self.case["case_id"], "pos_id": first["pos_id"],
                    "output_form_sha256": first["output_form_sha256"], "decision": "fail"}
        self.assertFalse(self.score([row], output, decisions=[decision])["verdicts"][1]["correct"])
        passage["text"] = "此处只有合成说明乙。"
        self.assertIsNone(self.score([row], output, decisions=[decision])["verdicts"][1]["correct"])

    def test_equivalent_position_review_resolves_only_the_matching_unparsed_scan_location_and_form(self):
        row = self.freeze("total_assets", "100.00")
        output = copy.deepcopy(self.gold)
        p = next(p for p in output["paragraphs"] if "分别为" in p["text"])
        p["text"] = "截至2026年6月末，合并总资产为（100.00万元）。"
        footer = dict(p, section=["附录"], ordinal=1, story="footer:default",
                      locator={"part": "word/footer1.xml", "paragraph": 17})
        output["paragraphs"].append(footer)
        original = self.score([row], output)
        v = original["verdicts"][1]
        self.assertIsNone(v["correct"])
        self.assertEqual(len(original["unparsed_stale"]), 2)
        equivalent = {"case_id": self.case["case_id"], "pos_id": v["pos_id"], "output_form_sha256": v["output_form_sha256"],
                      "decision": "equivalent", "reviewer": "合成人工复核"}
        accepted = self.score([row], output, decisions=[equivalent])
        self.assertTrue(accepted["verdicts"][1]["correct"])
        self.assertEqual([h["locator"]["part"] for h in accepted["unparsed_stale"]], ["word/footer1.xml"])
        reviewed = accepted["reviewed_scan"]
        self.assertEqual([(h["pos_id"], h["locator"], h["decision"]["reviewer"]) for h in reviewed],
                         [(v["pos_id"], v["locator"], equivalent["reviewer"])])
        for decisions, correct in (
            ([dict(equivalent, decision="fail")], False),
            ([equivalent, dict(equivalent, decision="revoked")], None),
            ([dict(equivalent, output_form_sha256="0" * 64)], None),
            ([dict(equivalent, case_id="other-case")], None),
        ):
            with self.subTest(decisions=decisions):
                result = self.score([row], output, decisions=decisions)
                self.assertIs(result["verdicts"][1]["correct"], correct)
                self.assertEqual(len(result["unparsed_stale"]), 2)
                self.assertEqual(result["reviewed_scan"], [])

    def test_m2a_freezes_and_m3_replays_cell_prose_in_body_and_extended_stories(self):
        from scripts.eval.core import draft_core
        metric = self.catalog["total_assets"]
        row = self.freeze("total_assets", "100.00")
        passage = "说明上段。\n截至2026年6月末，合并总资产为100.00万元。"
        def doc_with_rows(items, story, part):
            doc = copy.deepcopy(self.gold)
            table = copy.deepcopy(doc["tables"][0])
            table.update(caption="合成附表", title="合成附表", ordinal=71, story=story, section=["附录"])
            table["columns"] = [dict(c, index=i, period=None, periods=[], header=name)
                                for i, (c, name) in enumerate(zip(table["columns"], ("事项", "说明")))]
            template = table["rows"][1]
            table["rows"] = []
            for i, (label, text) in enumerate(items, 1):
                cells = [dict(c, col_start=j, text=value, locator={"part": part, "table": 71, "row": i, "cell": j + 1})
                         for j, (c, value) in enumerate(zip(template["cells"], (label, text)))]
                table["rows"].append(dict(template, index=i, label=label, cells=cells, is_header=False))
            doc["tables"].append(table)
            return doc
        for story, part in (("body", "word/document.xml"), ("footer:default", "word/footer1.xml")):
            with self.subTest(story=story):
                def freeze_rows(items):
                    doc = doc_with_rows(items, story, part)
                    positions, _ = draft_core.collect_positions(self.base, doc, metric, "2025-12-31", "2026-06-30",
                                                                align.find_metric_positions)
                    return dict(row, positions=[dict(p, pos_id=f"S{i}") for i, p in enumerate(positions)])
                ledger = freeze_rows([("披露甲", passage)])
                self.assertEqual(len(ledger["positions"]), 3)
                position = next(p for p in ledger["positions"] if p["locator"].get("table") == 71)
                self.assertEqual(position["anchor"]["cell_paragraph"], 2)
                self.assertEqual(passage[position["locator"]["start"]:position["locator"]["end"]], "100.00万元")
                output = doc_with_rows([("无关行", ""), ("披露甲", passage.replace("100.00", "91.00"))], story, part)
                scored = self.score([ledger], output)
                by_id = {v["pos_id"]: v for v in scored["verdicts"]}
                self.assertEqual(by_id[position["pos_id"]]["verdict"], "CORE_STALE")
                self.assertEqual(by_id[position["pos_id"]]["locator"]["row"], 2)
                self.assertEqual([h["locator"] for h in scored["stale_hits"]], [by_id[position["pos_id"]]["locator"]])
                for items in ([], [("披露乙", passage)], [("披露甲", passage), ("披露甲", passage)]):
                    other = doc_with_rows(items, story, part)
                    verdict = next(v for v in self.score([ledger], other)["verdicts"] if v["pos_id"] == position["pos_id"])
                    self.assertEqual((verdict["verdict"], verdict["correct"]), ("CORE_MISSING", None))
                many = freeze_rows([("披露甲", passage), ("披露甲", passage)])
                self.assertEqual(len(many["positions"]), 4)
                both = doc_with_rows([("披露甲", passage), ("披露甲", passage)], story, part)
                self.assertEqual([v["correct"] for v in self.score([many], both)["verdicts"]], [True] * 4)

    def test_self_contained_disclosure_inside_a_period_cell_has_one_physical_value(self):
        from scripts.eval.core import draft_core
        metric = self.catalog["total_assets"]
        row = self.freeze("total_assets", "100.00")
        doc = copy.deepcopy(self.gold)
        loc = self.change_cell(doc, "资产总计", "截至2026年6月末，合并总资产为100.00万元。")
        positions, _ = draft_core.collect_positions(self.base, doc, metric, "2025-12-31", "2026-06-30",
                                                     align.find_metric_positions)
        self.assertEqual(len(positions), 2)
        row["positions"] = [dict(p, pos_id=f"S{i}") for i, p in enumerate(positions)]
        report = self.score([row], doc)
        self.assertEqual([v["correct"] for v in report["verdicts"]], [True, True])
        self.assertEqual([v["locator"]["cell"] for v in report["verdicts"] if "cell" in v["locator"]], [loc["cell"]])
        self.assertEqual(report["unparsed_stale"], [])


if __name__ == "__main__":
    unittest.main()
