"""Regression tests for the glossary used to freeze and score expected changes."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.eval.core.draft_core import CATALOG
from scripts.eval.expect import build_expected
from scripts.eval.scorers.update import align, docx_model, score
from scripts.eval.tests.test_update_docx_model import document, fixture, write_document


TERMS = {"最近一期末": "2025年12月末", "报告期": "2025年度"}


def glossary_hash(terms):
    data = json.dumps(terms, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def manuscript(path, amount):
    root, body = document()
    fixture.paragraph(body, "第一节 释义", "Heading1")
    fixture.table(body, [(term, "指", definition) for term, definition in TERMS.items()],
                  [2000, 500, 3000])
    fixture.paragraph(body, "第二节 财务情况", "Heading1")
    fixture.paragraph(body, f"最近一期末，资产总计{amount}万元。")
    return write_document(path, root)


class FrozenGlossaryTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.base = manuscript(self.root / "base.docx", 100)
        self.case = {"case_id": "sample", "pending_policy": "other",
                     "inputs": {"target": {"reporting_cutoff": "2025-12-31"}},
                     "gold": {"sha256": score.file_hash(self.base)}}

    def freeze(self, *, gold=True):
        historical = {"role": "historical", "ext": ".docx", "path": self.base,
                      "sha256": score.file_hash(self.base)}
        inputs = self.root, self.case, [historical], self.base if gold else None
        # The registry and private store are the only I/O boundaries replaced here.
        with patch("scripts.eval.core.draft_core.case_inputs", return_value=inputs), \
             patch.object(build_expected, "call_store", return_value={}) as store:
            build_expected.build_case("sample", home=self.root, freeze=True)
        return store.call_args.kwargs["payload"]["expected"]

    def evaluate(self, ruler, label, *, core_terms=None, gold=None, output=None):
        stage = self.root / label
        stage.mkdir()

        def frozen(name, value):
            path = stage / name
            path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            return {"path": path, "sha256": score.file_hash(path)}

        base_hash = score.file_hash(self.base)
        job = {"case": self.case, "debug_id": "synthetic", "base_path": self.base, "base_sha256": base_hash,
               "output_paths": {"clean": output or self.base}, "gold_path": gold or self.base,
               "expected": frozen("expected.json", ruler), "ignore_sha256": None, "stage": stage,
               "scores_ref": "private://scores/debug/sample/roles",
               "page_receipts": [{"case_id": "sample", "role": "base", "sha256": base_hash,
                                  "renderer": "LibreOffice 24.2", "pages": 1}]}
        metrics = json.loads(CATALOG.read_bytes())["metrics"]
        if core_terms is not None:
            metric = next(item for item in metrics if item["key"] == "consolidated.total_assets")
            period = {"end": "2025-12-31"}
            hits = align.find_metric_positions(docx_model.read_docx(self.base), labels=[metric["label"]],
                                              period=period, scope=metric["scope"], metrics=metrics)
            self.assertEqual(len(hits), 1)
            position = {"kind": hits[0]["kind"], "anchor": hits[0]["anchor"], "pos_id": "asset-prose"}
            row = {"key": metric["key"], "applicability": "applicable", "verification_status": "verified",
                   "positions": [position], "expected": {"value": "100", "unit": "CNY_10K", "decimal_places": 0}}
            job["core"] = frozen("core.json", {"case_id": "sample", "status": "frozen", "metrics": [row],
                                              "periods": {"stock_target": period["end"], "glossary_terms": core_terms}})
        card = score.score_document(job, metrics=metrics, issuer_disclosure=None)["scorecard"]
        self.assertEqual(score.file_hash(job["expected"]["path"]), job["expected"]["sha256"])
        evidence = json.loads((stage / "evidence.json").read_bytes())
        return card, evidence["material_acceptance_items"]

    @staticmethod
    def legacy(ruler):
        prior = dict(ruler, extractor_version="eval-expect-5")
        prior.pop("glossary_terms", None)
        return prior

    def test_freeze_records_the_glossary_used_for_alignment(self):
        ruler = self.freeze()
        self.assertEqual(ruler.get("glossary_terms"), TERMS)
        self.assertEqual(ruler["extractor_version"], "eval-expect-6-dev")

    def test_identical_manuscript_without_core_passes_every_material_item(self):
        ruler = self.freeze()
        card, items = self.evaluate(ruler, "no-core")
        self.assertTrue(any(row["kind"] == "narrative_number" for row in ruler["items"]))
        self.assertTrue(items)
        self.assertEqual([(i["id"], i["reason"]) for i in items if i["result"] != "pass"], [])
        self.assertEqual(card["material_acceptance"]["verdict"], "pass")
        self.assertEqual((card["glossary_source"], card["glossary_sha256"], card["glossary_mismatch"]),
                         ("expected", glossary_hash(TERMS), 0))

    def test_conflicting_core_keeps_its_own_gate_and_changes_no_material_item(self):
        ruler = self.freeze()
        consistent, before = self.evaluate(ruler, "matching", core_terms=TERMS)
        conflict = {"最近一期末": "2024年12月末", "年末": "2025年12月末"}
        card, after = self.evaluate(ruler, "conflict", core_terms=conflict)
        self.assertEqual(consistent["hard_gates"]["period_definitions"], "pass")
        self.assertEqual(card["hard_gates"]["period_definitions"], "fail")
        # A core position bound to 2025 becomes unavailable when its own ledger maps the alias to 2024.
        for stage, verdict in [("matching", "CORE_CORRECT"), ("conflict", "CORE_MISSING")]:
            core_row = json.loads((self.root / stage / "core.jsonl").read_text(encoding="utf-8"))
            self.assertEqual((core_row["pos_id"], core_row["verdict"]), ("asset-prose", verdict))
        self.assertEqual([(i["id"], i["result"], i["reason"]) for i in after],
                         [(i["id"], i["result"], i["reason"]) for i in before])
        self.assertEqual((consistent["glossary_mismatch"], card["glossary_mismatch"]), (0, 3))
        self.assertEqual((card["glossary_source"], card["glossary_sha256"]), ("expected", glossary_hash(TERMS)))

    def test_legacy_and_current_rulers_score_identically(self):
        ruler = self.freeze()
        current, current_items = self.evaluate(ruler, "current")
        prior, prior_items = self.evaluate(self.legacy(ruler), "legacy")
        self.assertEqual(current_items, prior_items)
        self.assertEqual(current["material_acceptance"], prior["material_acceptance"])
        self.assertEqual((current["glossary_source"], prior["glossary_source"]), ("expected", "gold"))
        self.assertEqual((current["glossary_sha256"], prior["glossary_sha256"]), (glossary_hash(TERMS),) * 2)

    def test_legacy_gold_hash_must_match(self):
        ruler = self.legacy(self.freeze())
        other = manuscript(self.root / "other.docx", 120)
        with self.assertRaisesRegex(ValueError, "SCORE_TEXT_REFERENCE_TAMPERED"):
            self.evaluate(ruler, "tampered", gold=other)

    def test_explicit_empty_glossary_governs_both_comparisons(self):
        ruler = dict(self.freeze(), glossary_terms={})
        output = manuscript(self.root / "changed.docx", 120)
        with patch.object(align, "compare_documents", wraps=align.compare_documents) as compared:
            card, _ = self.evaluate(ruler, "empty", output=output)
        self.assertEqual([call.kwargs["glossary_terms"] for call in compared.call_args_list], [{}, {}])
        self.assertEqual((card["glossary_source"], card["glossary_sha256"]), ("expected", glossary_hash({})))

    def test_legacy_ruler_without_gold_records_no_source(self):
        ruler = self.legacy(self.freeze(gold=False))
        card, _ = self.evaluate(ruler, "no-gold")
        self.assertEqual((card["glossary_source"], card["glossary_sha256"]), ("none", glossary_hash({})))
