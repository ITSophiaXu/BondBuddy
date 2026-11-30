import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from fractions import Fraction
from unittest.mock import patch

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from scripts.eval.core import draft_core as core
from scripts.eval.core import from_policy


CATALOG = {r["key"]: r for r in core.read_json(core.CATALOG)["metrics"]}
TARGET, PREVIOUS = "2001-06-30", "2000-12-31"
RATIO = CATALOG["consolidated.debt_to_asset_ratio"]
DIGEST = "2" * 64


def source(label, value, *, unit="CNY", cell="B3", scope="consolidated", stock=True):
    return {"material_sha256": DIGEST, "locator": "Invented!" + cell, "value": str(value), "unit": unit,
            "grade": "A", "scope": scope, "label": label,
            "period": core.metric_period(TARGET, {"period_kind": "stock" if stock else "flow"})}


class FixtureIndex:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.coverage = {DIGEST: {"accepted": len(self.rows)}}

    def lookup(self, scope, metric, aliases=(), statement=None):
        return [r for r in self.rows if r["scope"] == scope and r["label"] in {metric, *aliases}]

    def by_locator(self, digest, locator):
        return next((r for r in self.rows if r["material_sha256"] == digest and r["locator"] == locator), None)


def numeric(value, unit, decimals=2):
    return {"status": "value", "value": str(value), "unit": unit, "decimal_places": decimals}


def sample(metric, number, field="number"):
    return {"kind": "table_cell", "locator": "invented#r2c2",
            "anchor": {"section": ["合成财务信息"], "row_label": metric["label"], "table_ordinal": 1,
                       "column": {"period": core.metric_period(TARGET, metric)}}, field: number}


class MetricTest(unittest.TestCase):
    def test_corrected_entity_evidence_keeps_prior_frozen_provenance(self):
        case = {"case_id": "upd-synthetic", "split": "dev", "gold": {"sha256": "b" * 64}}
        materials = [{"role": "historical", "sha256": "a" * 64}]
        original = {"version": "eval-entity-evidence-v1", "case_id": case["case_id"],
                    "historical_sha256": "a" * 64, "gold_sha256": "b" * 64, "issuer": "合成甲方",
                    "issuer_aliases": [], "related_allowed": [], "foreign_entities": ["合成乙方"]}
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "source-evidence" / case["case_id"]
            folder.mkdir(parents=True)
            (folder / "entities.json").write_bytes(core.canonical(original))
            _, before = core.entity_evidence(work, case, materials)
            updated = dict(original, related_allowed=["合成乙方"], foreign_entities=[])
            (folder / "entities-v2.json").write_bytes(core.canonical(updated))
            found, after = core.entity_evidence(work, case, materials)
            self.assertEqual(found["related_allowed"], ["合成乙方"])
            self.assertTrue(after["ref"].endswith("/entities-v2.json"))
            self.assertEqual(core.file_hash(core.private_path(work, before["ref"])), before["sha256"])
            (folder / "entities-v10.json").write_bytes(core.canonical(dict(updated, gold_sha256="0" * 64)))
            with self.assertRaisesRegex(ValueError, "CORE_ENTITY_EVIDENCE_INVALID"):
                core.entity_evidence(work, case, materials)

    def test_dictionary_exactly_covers_policy_and_six_new_keys(self):
        old = core.read_json(ROOT / "scripts/prospectus-financial-policy.json")
        first = {b["scope"] + "." + b["metric"] for b in old["metrics"]}
        self.assertEqual(len(CATALOG), 27)
        self.assertEqual(set(list(CATALOG)[:21]), first)
        self.assertEqual({m.split(".")[-1] for m in set(CATALOG) - first},
                         {"operating_revenue", "debt_to_asset_ratio", "current_ratio", "quick_ratio",
                          "gross_margin", "ebitda_interest_coverage"})

    def test_d1_historical_formulas(self):
        terms = {"total_liabilities": 3, "total_assets": 8, "current_assets": 20, "inventory": 2,
                 "prepayments": 1, "other_current_assets": 3, "current_liabilities": 8,
                 "operating_revenue": 16, "operating_cost": 4, "ebitda": 27, "interest_expense": 6,
                 "capitalized_interest": 3}
        cases = [
            ("资产负债率=负债合计/资产总计×100%", True, Fraction(3, 8)),
            ("资产负债率=总负债/总资产", True, Fraction(3, 8)),
            ("流动比率=流动资产/流动负债", False, Fraction(5, 2)),
            ("速动比率=(流动资产-存货)/流动负债", False, Fraction(9, 4)),
            ("速动比率=（流动资产-存货-预付款项-其他流动资产）/流动负债", False, Fraction(7, 4)),
            ("营业毛利率=(营业收入-营业成本)/营业收入", True, Fraction(3, 4)),
            ("EBITDA利息保障倍数=EBITDA/(计入财务费用的利息支出+资本化利息)", False, Fraction(3, 1)),
        ]
        for full, percentage, expected in cases:
            with self.subTest(full=full):
                label, expr = full.split("=")
                self.assertEqual(len(core.formula_notes({"paragraphs": [{"text": full}]}, [label])), 1)
                tree, _ = core.parse_formula(expr, set(terms), percentage=percentage)
                self.assertEqual(core.evaluate(tree, {k: Fraction(v) for k, v in terms.items()}), expected)
        with self.assertRaises(ValueError):
            core.parse_formula("总资产/猜测科目", set(terms))
        tree, _ = core.parse_formula("总资产×0.12345678901234567890123456789", set(terms))
        exact = Fraction(Decimal("0.12345678901234567890123456789"))
        self.assertEqual(core.evaluate(tree, {"total_assets": Fraction(1)}), exact)

    def test_equivalent_historical_glosses_and_different_legal_entity(self):
        source_rows = [source("资产总计", 250, cell="B2"), source("负债合计", 100, cell="B3")]
        evidence = FixtureIndex(source_rows)
        notes = {"paragraphs": [{"text": "资产负债率=负债合计/资产总计"}, {"text": "资产负债率=总负债/总资产×100%"}]}
        row = {}
        self.assertEqual(core.formula_value(evidence, notes, RATIO, row, ()), 40)
        self.assertEqual(len(row["formula"]["historical_notes"]), 2)
        self.assertIn("consolidated.total_liabilities", row["formula"]["expr"])
        notes["paragraphs"][1]["text"] = "资产负债率=总资产/总负债"
        with self.assertRaisesRegex(ValueError, "多条不同"):
            core.formula_value(evidence, notes, RATIO, {}, ())
        source_rows[0]["entity"] = "虚构乙方有限公司"
        result = core.find_source(evidence, "consolidated", "资产总计", [], "balance_sheet", ["虚构甲方有限公司"])
        self.assertIsNone(result[0])
        self.assertIn("主体", result[2])

    def test_synthetic_document_pair_when_shared_reader_available(self):
        try:
            from scripts.eval.scorers.update.docx_model import read_docx
            from scripts.eval.scorers.update.align import find_metric_positions
        except ModuleNotFoundError as e:
            if e.name not in {"scripts.eval.scorers", "scripts.eval.scorers.update",
                              "scripts.eval.scorers.update.docx_model", "scripts.eval.scorers.update.align"}:
                raise
            self.skipTest("requires the shared document alignment module")
        from scripts.eval.core.sources import build_source_index
        from scripts.eval.fixtures.synthetic.make_fixture import make_fixture, raw_amount
        case = {"case_id": "invented", "inputs": {"target": {"reporting_cutoff": "2026-06-30"}, "source_cutoff": "2025-12-31"}}
        with tempfile.TemporaryDirectory() as tmp:
            fixture = make_fixture(tmp)
            index = build_source_index([{"path": fixture["financial.xlsx"], "role": "financial"}], "2026-06-30")
            draft = core.build_draft(case, index, read_docx(fixture["historical.docx"]), read_docx(fixture["gold.docx"]),
                                     find_metric_positions)
        expected_ratios = {
            "bonds_payable_noncurrent_liabilities_ratio": "45.45", "debt_to_asset_ratio": "50.00",
            "current_ratio": "2.49", "quick_ratio": "2.19", "gross_margin": "38.25",
        }
        for row in draft["metrics"]:
            definition = CATALOG[row["key"]]
            with self.subTest(key=row["key"]):
                self.assertEqual(row["verification_status"], "verified")
                if definition.get("conditional"):
                    self.assertEqual((row["applicability"], row["expected_behavior"]), ("not_derivable", "pending_marker"))
                elif definition.get("default_formula"):
                    self.assertEqual(row["expected"]["value"], expected_ratios[row["key"].split(".")[1]])
                else:
                    scope = "合并" if definition["scope"] == "consolidated" else "母公司"
                    self.assertEqual(Decimal(row["source"]["value"]), raw_amount(definition["label"], 2026, scope))
                    self.assertEqual(row["source_grade"], "A")
                self.assertTrue(row["positions"])
                self.assertEqual(row["gold_check"]["result"], "agrees")
                for pos in row["positions"]:
                    period = pos["anchor"].get("period") or pos["anchor"]["column"]["period"]
                    self.assertEqual(period, core.metric_period("2026-06-30", definition))

    def test_exact_source_ratio_historical_display_and_gold_disagreement(self):
        records = [source("资产总计", "1000041"), source("负债合计", "50.0051", unit="CNY_10K", cell="C3")]
        index = FixtureIndex(records)
        old = {"paragraphs": [{"text": "1、资产负债率=总负债/总资产"}]}
        gold = {"tables": [{"rows": [{"label": "资产负债率"}]}]}
        position = sample(RATIO, numeric("50.01", "PERCENT"), "gold_number")
        r = core.build_metric(index, old, gold, RATIO, [position], [sample(RATIO, numeric("30", "PERCENT"))])
        self.assertEqual(r["expected"]["value"], "50.00")
        self.assertEqual(r["formula"]["from"], "historical_note")
        self.assertEqual(r["gold_check"]["result"], "differs")
        self.assertEqual(r["verification_status"], "unresolved")
        position["gold_number"]["value"] = "50.00"
        r = core.build_metric(index, old, gold, RATIO, [position], [sample(RATIO, numeric("30", "PERCENT"))])
        self.assertEqual(r["verification_status"], "verified")
        self.assertEqual(r["gold_check"]["result"], "agrees")
        old["paragraphs"][0]["text"] = "资产负债率=总负债/无法判断的分母"
        r = core.build_metric(index, old, gold, RATIO, [position], [sample(RATIO, numeric("30", "PERCENT"))])
        self.assertNotIn("expected", r)
        self.assertEqual(r["verification_status"], "unresolved")
        self.assertEqual(r["formula"]["from"], "historical_note")

    def test_zero_negative_denominators_half_away_and_multiple_sources(self):
        display = [sample(RATIO, numeric("1.11", "PERCENT"))]
        for value in ("0", "-1"):
            index = FixtureIndex([source("资产总计", value), source("负债合计", 25, cell="C3")])
            row = core.build_metric(index, {}, {"tables": [1]}, RATIO,
                                    [sample(RATIO, {"status": "marker", "marker": "【待人工确认】"}, "gold_number")], display)
            self.assertEqual((row["applicability"], row["verification_status"]), ("not_derivable", "verified"))
        self.assertEqual(core.round_exact(Fraction(-5, 8), 2), "-0.63")
        self.assertEqual(core.round_exact(Fraction(5, 8), 2), "0.63")
        self.assertEqual(core.round_exact(Fraction(-1, 20000), 2), "0.00")
        multiple = FixtureIndex([source("资产总计", 10_000), source("总资产", 1, unit="CNY_10K", cell="B4")])
        chosen, candidates, reason = core.find_source(multiple, "consolidated", "资产总计", ["总资产"], "balance_sheet")
        self.assertIsNotNone(chosen)
        self.assertEqual((len(candidates), reason), (2, ""))
        multiple.rows[1]["value"] = "2"
        chosen, candidates, reason = core.find_source(multiple, "consolidated", "资产总计", ["总资产"], "balance_sheet")
        self.assertIsNone(chosen)
        self.assertEqual(len(candidates), 2)
        self.assertIn("冲突", reason)

    def test_incomplete_financial_attachment_does_not_prove_a_missing_component(self):
        metric = CATALOG["consolidated.ebitda_interest_coverage"]
        partial = FixtureIndex([source("利润总额", "80")])
        partial.coverage["3" * 64] = {"accepted": 18, "unresolved": 43}
        position = sample(metric, {"status": "marker", "marker": "【X】"}, "gold_number")
        displays = [sample(metric, numeric("1.11", "TIMES"))]
        for fully_read in (False, True):
            partial.absence_evidence = lambda aliases: {DIGEST: "closed synthetic source"} if fully_read else None
            row = core.build_metric(partial, {}, {"tables": [1]}, metric, [position], displays, pending_policy="ppn")
            expected = ("not_derivable", "verified") if fully_read else ("unresolved", "unresolved")
            self.assertEqual((row["applicability"], row["verification_status"]), expected)
            self.assertEqual("absence_evidence" in row, fully_read)

    def test_positions_exclude_projected_peer_and_subsidiary_figures_even_when_values_match(self):
        metric = CATALOG["consolidated.total_assets"]
        rows = [sample(metric, numeric("12.34", "CNY_10K")) for _ in range(4)]
        for row, title in zip(rows, ("发行人合并资产负债表", "合并资产负债表（发行后备考预测）",
                                     "虚构子公司合并财务报表", "虚构独立对照有限公司财务摘要")):
            row["anchor"]["table_caption"] = title
        identities = {"issuer": "虚构本案有限公司", "related_allowed": ["虚构子公司"], "foreign_entities": ["虚构独立对照有限公司"]}
        positions, old = core.collect_positions({"tables": []}, {"tables": []}, metric, PREVIOUS, TARGET,
                                                lambda *a, **k: rows, identities)
        self.assertEqual((len(positions), len(old)), (1, 1))
        self.assertEqual(positions[0]["anchor"]["table_caption"], "发行人合并资产负债表")
        for quote in ("报告期末发行人资产总计为12.34亿元，公司未作盈利预测。",
                      "本期发行人资产总计为12.34亿元，预计收入将增加。"):
            actual = {"kind": "narrative_number", "anchor": {"section": ["财务会计信息"], "quote_hint": quote},
                      "number": {"raw": "12.34亿元"}}
            self.assertTrue(core.issuer_disclosure(actual, identities))

    def test_explicit_report_owner_in_preceding_table_title_and_in_the_metric_clause(self):
        metric = CATALOG["consolidated.current_ratio"]
        ids = {"issuer": "虚构发行人有限公司", "related_allowed": ["虚构增信有限公司"], "foreign_entities": []}
        section = ["信用增进安排", "偿债能力"]
        def table(num, order):
            return {"story": "body", "order": order, "section": section, "title": "单位：万元、倍",
                    "caption": "单位：万元、倍", "locator": {"part": "word/document.xml", "table": num}}
        def paragraph(text, order):
            return {"story": "body", "order": order, "section": section, "text": text, "role": "paragraph"}
        doc = {"tables": [table(1, 3), table(2, 6), table(3, 9)], "paragraphs": [
            paragraph("发行人合并报表偿债能力指标", 1), paragraph("单位：万元、倍", 2),
            paragraph("最近两年及一期担保方偿债能力指标", 4), paragraph("单位：万元、倍", 5),
            paragraph("虚构增信有限公司主要财务指标", 7), paragraph("单位：万元、倍", 8)]}
        positions = [dict(sample(metric, numeric("2.12", "TIMES")), anchor={
            "section": section, "table_caption": "单位：万元、倍", "table_ordinal": i, "row_label": "流动比率",
            "column": {"period": {"end": TARGET}}}, locator=dict(t["locator"], row=1, cell=1))
                     for i, t in enumerate(doc["tables"], 1)]
        actual, historical = core.collect_positions(doc, doc, metric, PREVIOUS, TARGET, lambda *a, **k: positions, ids)
        self.assertEqual([x["locator"]["table"] for x in actual], [1])
        self.assertEqual([x["locator"]["table"] for x in historical], [1])
        for owner in ("担保人", "担保方", "保证人", "增信机构", "虚构增信有限公司"):
            item = {"kind": "narrative_number", "anchor": {"section": ["偿债能力"],
                    "metric_label": "流动比率", "quote_hint": f"截至报告期末，{owner}的合并流动比率分别为1.12、1.78和2.12倍。"},
                    "number": {"raw": "2.12倍"}}
            with self.subTest(owner=owner):
                self.assertFalse(core.issuer_disclosure(item, ids))
        normal = {"anchor": {"section": ["虚构增信有限公司的增信措施"], "metric_label": "流动比率",
                  "quote_hint": "担保方提供增信，发行人报告期末的实际流动比率为2.12倍。"}, "number": {"raw": "2.12倍"}}
        self.assertTrue(core.issuer_disclosure(normal, ids))
        normal_table = {"kind": "table_cell", "anchor": {"section": ["虚构增信有限公司的增信措施"],
                        "row_label": "资产总计", "table_caption": "发行人合并资产负债表"}}
        self.assertTrue(core.issuer_disclosure(normal_table, ids))

    def test_fundraising_projections_are_linked_to_the_projected_value(self):
        ids = {"issuer": "虚构发行人有限公司", "related_allowed": [], "foreign_entities": []}
        for quote, raw, expected in (
            ("按本次债券募集资金到账情景计算，发行人流动比率将由1.20倍增加至1.40倍。", "1.40倍", False),
            ("以报告期末合并报表为基准计算，本次融资后发行人流动比率将由1.20倍增加至1.40倍。", "1.20倍", True),
            ("假设本期融资分两阶段完成，预计流动比率将由1.20倍增加至1.40倍。", "1.20倍", False),
            ("截至报告期末，发行人实际流动比率为1.20倍；假设本期融资完成，流动比率将升至1.40倍。", "1.20倍", True),
            ("截至报告期末，发行人实际流动比率为1.20倍；假设本期融资完成，流动比率将升至1.40倍。", "1.40倍", False),
            ("发行人实际流动比率由去年末1.20倍增加至本期末1.40倍。", "1.40倍", True),
        ):
            item = {"kind": "narrative_number", "anchor": {"section": ["偿债能力分析"], "metric_label": "流动比率",
                    "quote_hint": quote}, "number": {"raw": raw}}
            with self.subTest(quote=quote, raw=raw):
                self.assertEqual(core.issuer_disclosure(item, ids), expected)
        quote = "以本期末为计算基准，发行人流动比率将由1.20倍调整至1.20倍。"
        for index, expected in ((quote.index("1.20倍"), True), (quote.rindex("1.20倍"), False)):
            item = {"kind": "narrative_number", "anchor": {"metric_label": "流动比率", "quote_hint": quote},
                    "number": {"raw": "1.20倍", "start": index, "end": index + 5}}
            self.assertEqual(core.issuer_disclosure(item, ids), expected)

    def test_parent_statement_scope_stops_at_a_new_general_financial_section(self):
        metric = CATALOG["parent.total_assets"]
        rows = [sample(metric, numeric("12.34", "CNY_10K")) for _ in range(3)]
        for r, scope, caption in zip(rows, (
            ["发行人主要财务信息", "母公司资产负债表"],
            ["发行人主要财务信息", "母公司现金流量表", "主要财务数据及财务指标"],
            ["母公司财务情况", "主要财务数据及财务指标"]),
            ("母公司资产负债表", "主要财务数据及财务指标", "主要财务数据及财务指标")):
            r["anchor"].update(section=scope, table_caption=caption)
        actual, historical = core.collect_positions({"tables": []}, {"tables": []}, metric, PREVIOUS, TARGET,
                                                    lambda *a, **k: rows, {})
        self.assertEqual([p["anchor"]["section"] for p in actual], [rows[0]["anchor"]["section"], rows[2]["anchor"]["section"]])
        self.assertEqual(len(historical), 2)

    def test_pending_marker_must_match_case_product(self):
        index = FixtureIndex([source("资产总计", 0), source("负债合计", 25, cell="C3")])
        for policy, correct in core.PENDING.items():
            for marker in ("【X】", "【待人工确认】", "【待确认】", "【待补充】"):
                with self.subTest(policy=policy, marker=marker):
                    pos = sample(RATIO, {"status": "marker", "marker": marker}, "gold_number")
                    row = core.build_metric(index, {}, {"tables": [1]}, RATIO, [pos], [], pending_policy=policy)
                    self.assertEqual(row["gold_check"]["result"], "agrees" if marker == correct else "differs")
                    self.assertEqual(row["verification_status"], "verified" if marker == correct else "unresolved")

    def test_glossary_identities_and_private_audit_workbook(self):
        doc = {"glossary_terms": {"公司、发行人": "虚构桥梁有限公司", "最近一期": "2001年上半年",
                                  "担保人": "虚构桥梁担保有限公司"}}
        self.assertEqual(core.infer_entities({}, doc)["issuer"], "虚构桥梁有限公司")
        self.assertIn("虚构桥梁担保有限公司", core.infer_entities({}, doc)["related_allowed"])
        case = {"case_id": "invented", "inputs": {"target": {"reporting_cutoff": TARGET}, "source_cutoff": PREVIOUS}}
        document = core.build_draft(case, FixtureIndex(), {}, doc, lambda *args, **kwargs: [])
        document["metrics"][0]["reason"] = "=1+1"
        document["metrics"][0]["source_candidates"] = {
            "z-ranked": [source("资产总计", "500")], "a-ranked": [source("负债合计", "300", cell="B4")]}
        with tempfile.TemporaryDirectory() as tmp:
            draft, sheet = core.write_draft(document, Path(tmp), 1)
            self.assertEqual(hashlib.sha256(draft.read_bytes()).digest(), hashlib.sha256(core.canonical(document)).digest())
            self.assertEqual(core.verify_review(sheet, core.read_json(draft), 1), {})
            book = load_workbook(sheet)
            self.assertEqual(tuple(book.sheetnames), core.SHEETS)
            self.assertEqual(book["指标"].max_row, 28)
            self.assertEqual(book["指标"]["N2"].data_type, "s")
            self.assertEqual(book["指标"]["P1"].value, "决定")
            self.assertEqual(book["说明"]["B4"].value, hashlib.sha256(draft.read_bytes()).hexdigest())
            book["指标"]["P2"] = "unresolved"
            book["指标"]["R2"] = "合成复核记录"
            book.save(sheet)
            self.assertIn(list(CATALOG)[0], core.verify_review(sheet, document, 1))
            book["指标"]["G2"] = "200001"
            book.save(sheet)
            book.close()
            with self.assertRaisesRegex(ValueError, "CORE_SHEET_MISMATCH"):
                core.verify_review(sheet, document, 1)

    def test_normal_cli_reads_case_bound_entity_list_and_reports_missing_coverage(self):
        try:
            from scripts.eval.scorers.update import align
        except ModuleNotFoundError as e:
            if e.name not in {"scripts.eval.scorers", "scripts.eval.scorers.update", "scripts.eval.scorers.update.align"}:
                raise
            self.skipTest("requires the shared document alignment module")
        from scripts.eval.fixtures.synthetic import make_fixture as fixtures
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            for subdir in ("manifests", "materials", "index"):
                (home / subdir).mkdir()
            cases = [("invented-north", "虚构北桥有限公司"), ("invented-south", "虚构南桥有限公司")]
            for i, (case_id, issuer) in enumerate(cases):
                with patch.object(fixtures, "ISSUER", issuer):
                    files = fixtures.make_fixture(home / ("input-" + case_id))
                intake = ["node", str(ROOT / "scripts/eval/intake.mjs"), "--case-id", case_id, "--case-dir", str(home / "index"),
                          "--gold", str(files["gold.docx"]), "--historical", str(files["historical.docx"]),
                          "--financial", str(files["financial.xlsx"]), "--authorization", str(files["authorization.md"]),
                          "--requirements", str(files["requirements.txt"]), "--market", "sse", "--offering", "private",
                          "--source-cutoff", "2025-12-31", "--target-cutoff", "2026-06-30"]
                env = dict(os.environ, BB_EVAL_HOME=str(home), BB_EVAL_PYTHON=sys.executable)
                subprocess.run(intake, capture_output=True, check=True, cwd=ROOT, timeout=90, env=env)
                public = home / "index" / (case_id + ".json")
                desc = core.read_json(public)
                receipt = home / "source-evidence" / case_id / "entities.json"
                if i == 0:
                    receipt.parent.mkdir(parents=True)
                    receipt.write_bytes(core.canonical({"version": "eval-entity-evidence-v1", "case_id": case_id,
                        "historical_sha256": core.file_hash(files["historical.docx"]), "gold_sha256": desc["gold"]["sha256"],
                        "issuer": issuer, "issuer_aliases": ["北桥"], "related_allowed": ["虚构子公司"],
                        "foreign_entities": [issuer, "北桥", "虚构子公司", cases[1][1]]}))
                cmd = [sys.executable, "-B", str(core.ROOT / "scripts/eval/core/draft_core.py"), "--case", case_id,
                       "--case-dir", str(home / "index"), "--home", str(home)]
                outcome = subprocess.run(cmd, capture_output=True, check=True, cwd=ROOT, timeout=90)
                output = core.read_json(home / "core" / case_id / "core-draft-v1.json")
                self.assertEqual(json.loads(outcome.stdout)["case_id"], case_id)
                self.assertEqual(output["entities"]["issuer"], issuer)
                self.assertEqual(output["entity_coverage"]["status"], "verified" if i == 0 else "unavailable")
                if i == 0:
                    self.assertEqual(output["entity_coverage"]["sha256"], core.file_hash(receipt))
                    self.assertEqual(output["entities"]["foreign_entities"], [cases[1][1]])
                    forged = core.read_json(receipt)
                    forged["gold_sha256"] = "0" * 64
                    receipt.write_bytes(core.canonical(forged))
                    failed = subprocess.run(cmd, capture_output=True, cwd=ROOT, timeout=90)
                    self.assertNotEqual(failed.returncode, 0)
                    self.assertEqual(failed.stderr.strip(), b"CORE_ENTITY_EVIDENCE_INVALID")
                else:
                    # Key order is not a content change. The original, sealed M1 order is reconstructed.
                    public.write_bytes(core.canonical(desc))
                    core.case_inputs(case_id, home / "index", home)
                    for field, altered in (("reporting_cutoff", "2005-12-31"), ("offering", "public")):
                        changed = core.read_json(public)
                        changed["inputs"]["target"][field] = altered
                        public.write_bytes(core.canonical(changed))
                        with self.assertRaisesRegex(ValueError, "CORE_REGISTRATION_MISMATCH"):
                            core.case_inputs(case_id, home / "index", home)
                        public.write_bytes(core.canonical(desc))

    def test_archived_policy_resolves_bound_source_and_required_roles(self):
        metric = CATALOG["consolidated.total_assets"]
        rows = [source("资产总计", 12500)]
        pos = sample(metric, numeric("0.99", "CNY_10K"), "old_number")
        role = "table:1:consolidated:total_assets"
        policy = {"case_id": "invented", "version": "invented-v1", "source_sha256": DIGEST,
                  "required_role_ids": [role], "required_occurrences": 1,
                  "metrics": [{"metric": "total_assets", "scope": "consolidated", "stock": True,
                               "locator": rows[0]["locator"], "unit": "CNY"}]}
        case = {"case_id": "invented", "inputs": {"target": {"reporting_cutoff": TARGET}, "source_cutoff": PREVIOUS}}
        draft = core.build_draft(case, FixtureIndex(), {}, None, lambda *a, **k: [])
        result = from_policy.apply_policy(draft, policy, FixtureIndex(rows), {role: pos})
        first = result["metrics"][0]
        self.assertEqual(first["source"]["locator"], "Invented!B3")
        self.assertEqual(first["expected"]["value"], "1.25")
        self.assertEqual(first["positions"][0]["policy_role"], role)
        self.assertEqual(first["gold_check"]["result"], "unavailable")
        self.assertEqual(sum("policy_version" in r for r in result["metrics"]), 1)
        with self.assertRaisesRegex(ValueError, "CORE_POLICY_OCCURRENCES_INVALID"):
            from_policy.apply_policy(draft, policy, FixtureIndex(rows), {})
        policy["source_sha256"] = "3" * 64
        contested = from_policy.apply_policy(draft, policy, FixtureIndex(rows), {role: pos})
        self.assertEqual(contested["metrics"][0]["verification_status"], "unresolved")

    def test_private_archive_if_present(self):
        home, directory = os.getenv("BB_EVAL_HOME"), os.getenv("BB_EVAL_CASES_DIR")
        case_id = "upd-rq-202509"
        if not home or not Path(home, "manifests", case_id + ".json").is_file():
            self.skipTest("requires the registered private archive")
        try:
            from scripts.eval.scorers.update import align
        except ModuleNotFoundError as e:
            if e.name not in {"scripts.eval.scorers", "scripts.eval.scorers.update", "scripts.eval.scorers.update.align"}:
                raise
            self.skipTest("requires the shared document alignment module")
        candidates = [Path(p) for p in (directory, Path(home) / "compatibility/index", ROOT / "scripts/eval/cases/update") if p]
        directory = next((p for p in candidates if (p / (case_id + ".json")).is_file()), None)
        if not directory:
            self.skipTest("requires the registered archive descriptor")
        home, case, materials, gold = core.case_inputs(case_id, directory, home)
        policy = core.read_json(ROOT / "scripts/prospectus-financial-policy.json")
        result = from_policy.convert(home, case, materials, gold, policy)
        old = [r for r in result["metrics"] if "policy_version" in r]
        self.assertEqual(len(old), 21)
        self.assertEqual(len(result["metrics"]) - len(old), 6)
        self.assertEqual({p["policy_role"] for r in old for p in r["positions"]}, set(policy["required_role_ids"]))
        self.assertEqual(sum(len(r["positions"]) for r in old), 43)
        self.assertTrue(all(r.get("source") or r.get("components") for r in old))
        self.assertTrue(all(r["verification_status"] == "verified" for r in old))


if __name__ == "__main__":
    unittest.main()
