import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).with_name("r0_synthetic_fixture.py")


class R0Parity(unittest.TestCase):
    def test_all_columns_match_supplied_prototype(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run([sys.executable, FIXTURE, "--out", root], check=True, capture_output=True)
            subprocess.run([sys.executable, ROOT / "scripts" / "r0_unit_deletions.py",
                            "--draft", f"1={root / 'fixture-tracked.docx'}",
                            "--logs", root / "logs", "--truth", root / "keep-truth.csv",
                            "--author", "BondBuddy", "--out", root / "result"], check=True, capture_output=True)
            output = root / "result" / "unit_deletions.csv"
            with output.open(encoding="utf-8-sig", newline="") as stream:
                actual = list(csv.DictReader(stream))
            with (root / "expected.csv").open(encoding="utf-8-sig", newline="") as stream:
                expected = list(csv.DictReader(stream))
            self.assertEqual([{k: row[k] for k in expected[0]} for row in actual], expected)
            # Captured from the supplied prototype, including every field, row order and BOM.
            self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(),
                             "7cf1730db700e283f6a01eb28fafc1689e1e2c976710f911b0e293b47c4ed58b")
            report, = json.loads((root / "result" / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((report["total"], report["truth_keep_deleted"], report["outside_logged_writes"]), (7, 3, 2))
            self.assertEqual(report["scheme"], "A_shared_flat")
            self.assertEqual(len(report["scheme_scores"]), 8)
