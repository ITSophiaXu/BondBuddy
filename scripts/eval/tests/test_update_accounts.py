import copy
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from scripts.eval.fixtures.synthetic.make_fixture import make_fixture
from scripts.eval.scorers.update import align, core, docx_model


class FinancialAccountRowsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            doc = docx_model.read_docx(make_fixture(tmp)["gold.docx"])
        cls.template = next(t for t in doc["tables"] if "合并利润表" in t["caption"])

    def document(self, labels):
        table = copy.deepcopy(self.template)
        row = next(r for r in table["rows"] if r["label"] == "净利润")
        table["rows"] = []
        for i, label in enumerate(labels, 1):
            entry = copy.deepcopy(row)
            entry["label"] = entry["cells"][0]["text"] = label
            for cell in entry["cells"]:
                cell["locator"]["row"] = i
            table["rows"].append(entry)
        return {"tables": [table], "paragraphs": [], "cell_narratives": [], "glossary_terms": {}}

    def positions(self, doc, names, anchor=None):
        return align.find_metric_positions(doc, labels=names, scope="consolidated",
            period={"start": "2026-01-01", "end": "2026-06-30"}, anchor=anchor)

    def test_account_numbers_and_loss_sign_presentation_notes(self):
        decorations = [
            ("净利润", "四、净利润（净亏损以“－”号填列）"),
            ("归属于母公司所有者的净利润", "（一）归属于母公司所有者的净利润（净亏损以“-”号填列）"),
            ("投资收益", "加：投资收益（损失以“－”号填列）"),
            ("营业收入", "一、营业收入"),
        ]
        doc = self.document([decorated for _, decorated in decorations] + ["其他收益（其中：净利润）", "净利润率"])
        for i, (metric, decorated) in enumerate(decorations, 1):
            with self.subTest(metric=metric):
                hits = self.positions(doc, [metric])
                self.assertEqual([p["locator"]["row"] for p in hits], [i])
                self.assertEqual(hits[0]["anchor"]["row_label"], decorated)
                self.assertEqual(self.positions(doc, [metric], hits[0]["anchor"]), hits)

    def test_non_presentation_qualifiers_and_other_beneficiaries_are_distinct(self):
        labels = ["归属于母公司所有者的净利润（净亏损以“-”号填列）", "持续经营净利润",
                  "其他收益（其中：净利润）", "净利润（扣除非经常性损益后）", "净利润率",
                  "投资收益（不含处置收益）", "营业总收入", "1年内到期的非流动负债"]
        doc = self.document(labels)
        for metric in ("净利润", "投资收益", "营业收入", "非流动负债"):
            self.assertEqual(self.positions(doc, [metric]), [])

    def test_abbreviated_loss_note_and_combined_number_prefix(self):
        labels = ["（四）净利润（净亏损“－”填列）", "其中：1.投资收益（损失以“-”号填列）"]
        doc = self.document(labels)
        for i, metric in enumerate(("净利润", "投资收益"), 1):
            self.assertEqual([p["locator"]["row"] for p in self.positions(doc, [metric])], [i])

    def test_duplicate_accounts_retain_raw_labels_ordinals_and_replay(self):
        labels = ["四、净利润（净亏损以“－”号填列）", "净利润"]
        doc = self.document(labels)
        hits = self.positions(doc, ["净利润"])
        self.assertEqual([p["anchor"]["row_label"] for p in hits], labels)
        for i, hit in enumerate(hits, 1):
            self.assertEqual((hit["anchor"]["row_occurrence"], hit["anchor"]["row_occurrences"]), (i, 2))
            self.assertEqual(self.positions(doc, ["净利润"], hit["anchor"]), [hit])

    def score(self, base, output, positions):
        periods = {"stock_target": "2026-06-30", "flow_target": {"start": "2026-01-01", "end": "2026-06-30"}}
        metric = {"key": "consolidated.net_profit", "label": "净利润", "scope": "consolidated", "period_kind": "flow"}
        row = {"key": metric["key"], "positions": positions, "applicability": "applicable",
               "verification_status": "verified", "expected": {"value": "8.45", "unit": "CNY_10K", "decimal_places": 2}}
        case = {"case_id": "upd-synthetic", "pending_policy": "other", "inputs": {"source_cutoff": "2025-12-31"}}
        ledger = {"case_id": case["case_id"], "metrics": [row], "periods": periods}
        return core.evaluate_core(case, ledger, base, output, metrics=[metric])

    def test_scoring_replays_raw_anchor_after_presentation_changes(self):
        frozen_doc = self.document(["四、净利润（净亏损以“－”号填列）"])
        hit, = self.positions(frozen_doc, ["净利润"])
        position = {"kind": hit["kind"], "anchor": hit["anchor"], "pos_id": "C001"}
        for label in (hit["anchor"]["row_label"], "（四）净利润（净亏损“－”填列）"):
            with self.subTest(label=label):
                verdict, = self.score(frozen_doc, self.document([label]), [position])["verdicts"]
                self.assertEqual(verdict["verdict"], "CORE_CORRECT")

    def test_full_document_stale_scan_without_a_frozen_row(self):
        base = self.document(["净利润"])
        output = self.document(["（四）净利润（净亏损“－”填列）"])
        cells = output["tables"][0]["rows"][0]["cells"]
        cells[-1]["text"] = cells[-2]["text"]
        result = self.score(base, output, [])
        self.assertEqual([h["locator"] for h in result["stale_hits"]], [cells[-1]["locator"]])


if __name__ == "__main__":
    unittest.main()
