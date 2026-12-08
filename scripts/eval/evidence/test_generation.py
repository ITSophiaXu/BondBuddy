import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from scripts.eval.evidence.build import read_output_changes


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


class GenerationTests(unittest.TestCase):
    def setUp(self):
        scope = tempfile.TemporaryDirectory()
        self.addCleanup(scope.cleanup)
        self.root = Path(scope.name)
        self.doc = self.root / "output.docx"
        self.doc.write_bytes(b"synthetic-output")
        self.ruler = {"case_id":"synthetic", "text_changes":[], "period_alignment":"separate_tenure",
                      "sources":{}, "items":[{"id":"period", "dimension":"number", "kind":"period_expr",
                          "anchor":{"old_paragraph":2,"ordinal":1,"section":[]}, "expect":"change",
                          "strength":"strict","old":{"period":{"end":"2024-12-31"}},
                          "new":{"period":{"end":"2025-12-31"}}}],
                      "counts":{"retain":0,"change":1,"insert":0,"delete":0,"reword":0,"strict":1,"soft":0}}
        frozen = self.root / "expected.json"
        frozen.write_bytes(json.dumps(self.ruler, indent=2).encode()+b"\n")
        self.decisions = self.root / "decision-snapshot.jsonl"
        self.job = {"case_id":"synthetic", "expected_sha256":digest(frozen.read_bytes()),
                    "expected_path":frozen, "decision_path":self.decisions, "output_docx":self.doc}
        self.erratum = {"version":"ignore-v1","case_id":"synthetic","item_id":"period", "output_form_sha256":None,
                        "decision":"gold_erratum","corrected_expect":{"expect":"retain"},
                        "reviewer":"synthetic-operator","reviewed_at":"2000-01-01T00:00:00Z",
                        "compare_id":"synthetic-erratum", "note":"fixture"}
        corrected = json.loads(frozen.read_bytes())
        corrected["items"][0]["expect"] = "retain"
        del corrected["items"][0]["new"]
        corrected["counts"].update(change=0,retain=1)
        self.corrected_hash = digest(canonical(corrected))
        self.raw_decision = canonical(self.erratum)+b"\n"

    def stage(self, effective_sha, decisions=b""):
        if decisions:
            self.decisions.write_bytes(decisions)
        parts = {"changes.jsonl":b'{"id":"period","expect":"retain"}\n', "core.jsonl":b"",
                 "evidence.json":canonical({"output_sha256":digest(self.doc.read_bytes())}), "text-audit.jsonl":b""}
        generation = digest(canonical([digest(data) for data in parts.values()]))
        directory = self.root/generation
        directory.mkdir(exist_ok=True)
        for name,data in parts.items():
            (directory/name).write_bytes(data)
        card = {"case_id":"synthetic","expected_sha256":effective_sha,"ignore_list_sha256":digest(decisions),
                "changes_ref":f"private://scores/example/{generation}/changes.jsonl"}
        (self.root/"scorecard.json").write_bytes(canonical(card))
        self.job["changes_path"] = directory/"changes.jsonl"
        return directory

    def test_scored_document_and_every_sidecar_must_match(self):
        generation = self.stage(self.job["expected_sha256"])
        self.assertEqual(read_output_changes(self.job), [{"id":"period","expect":"retain"}])
        self.doc.write_bytes(b"other-output")
        with self.assertRaisesRegex(ValueError,"DOCUMENT_MISMATCH"):
            read_output_changes(self.job)
        (generation/"changes.jsonl").write_bytes(b'{"id":"other"}\n')
        with self.assertRaises(ValueError):
            read_output_changes(self.job)

    def test_gold_erratum_accepts_independently_computed_effective_hash_with_exact_decision_snapshot(self):
        directory = self.stage(self.corrected_hash,self.raw_decision)
        receipt = {}
        self.assertEqual(read_output_changes(self.job,binding=receipt), [{"id":"period","expect":"retain"}])
        self.assertEqual(receipt["frozen_expected_sha256"],self.job["expected_sha256"])
        self.assertEqual(receipt["effective_expected_sha256"],self.corrected_hash)
        self.assertEqual(receipt["ignore_list_sha256"],digest(self.raw_decision))
        self.assertEqual(receipt["generation_sha256"],directory.name)
        self.assertEqual(receipt["applied_errata"],[{"item_id":"period","line":1,"excluded":False}])
        self.assertEqual(digest(self.job["expected_path"].read_bytes()),self.job["expected_sha256"])

    def test_stale_snapshot_revocation_and_different_effective_ruler_fail(self):
        self.stage(self.corrected_hash,self.raw_decision)
        self.decisions.write_bytes(self.raw_decision+b"\n")
        with self.assertRaisesRegex(ValueError,"DECISION_SNAPSHOT"):
            read_output_changes(self.job)
        revocation = {k:v for k,v in self.erratum.items() if k != "corrected_expect"}
        revocation["decision"] = "revoked"
        revoked = self.raw_decision+canonical(revocation)+b"\n"
        self.stage(self.corrected_hash,revoked)
        with self.assertRaisesRegex(ValueError,"RULER_MISMATCH"):
            read_output_changes(self.job)
        self.stage(self.job["expected_sha256"],revoked)
        receipt = {}
        read_output_changes(self.job,binding=receipt)
        self.assertEqual(receipt["applied_errata"],[])
        self.stage("b"*64,self.raw_decision)
        with self.assertRaisesRegex(ValueError,"RULER_MISMATCH"):
            read_output_changes(self.job)
        self.stage(self.corrected_hash,self.raw_decision)
        self.job["expected_path"].write_bytes(b"{}\n")
        with self.assertRaisesRegex(ValueError,"FROZEN"):
            read_output_changes(self.job)
