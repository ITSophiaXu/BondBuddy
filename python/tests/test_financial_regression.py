import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from bondbuddy_file_authoring.financial_regression import evaluate, transitions, verify_inputs


class FrozenFinancialRegressionTests(unittest.TestCase):
    def test_missing_observations_remain_in_denominator(self):
        cohort = {"id": "synthetic", "denominator": 3, "expected": [
            {"id": "a", "value": "10"}, {"id": "b", "value": "20"},
            {"id": "c", "state": "source_conflict"}]}
        report = evaluate(cohort, [{"id": "a", "value": "10"}])
        self.assertEqual((report["correct"], report["uncovered"], report["source_conflict"]), (1, 1, 1))
        self.assertEqual(report["denominator"], 3)

    def test_equal_amount_at_wrong_scope_is_wrong(self):
        cohort = {"id": "synthetic", "denominator": 1, "expected": [
            {"id": "a", "value": "10", "scope": "parent", "identity_fields": ["scope"]}]}
        self.assertEqual(evaluate(cohort, [{"id": "a", "value": "10", "scope": "consolidated"}])["wrong"], 1)

    def test_repair_count_cannot_hide_regression(self):
        cohort = {"id": "synthetic", "denominator": 2, "expected": [
            {"id": "a", "value": "10"}, {"id": "b", "value": "20"}]}
        before = evaluate(cohort, [{"id": "a", "value": "10"}])
        after = evaluate(cohort, [{"id": "a", "value": "11"}, {"id": "b", "value": "20"}])
        result = transitions(before, after)
        self.assertEqual(result["repaired"], ["b"])
        self.assertEqual(result["regressed"], ["a"])

    def test_changed_or_missing_artifact_is_an_error(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "fixture"; p.write_bytes(b"synthetic")
            manifest = {"artifacts": [{"id": "input", "path": "fixture", "sha256": hashlib.sha256(b"synthetic").hexdigest()}]}
            self.assertEqual(verify_inputs(manifest, tmp), [])
            p.write_bytes(b"changed")
            self.assertEqual(verify_inputs(manifest, tmp)[0]["reason"], "hash_mismatch")
            p.unlink()
            self.assertEqual(verify_inputs(manifest, tmp)[0]["reason"], "missing")

    def test_duplicate_ids_and_shrunk_denominator_are_rejected(self):
        for rows, denominator in [([{"id": "a"}, {"id": "a"}], 2), ([{"id": "a"}], 0)]:
            with self.assertRaises(ValueError):
                evaluate({"id": "synthetic", "denominator": denominator, "expected": rows}, [])
