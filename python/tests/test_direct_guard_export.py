import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[2]


class GuardExportTests(unittest.TestCase):
    def test_delivery_counters_only_and_legacy_absence(self):
        expected = {"mode": "revert", "detected": dict(sentence=1, number=0, cell=0, cell_number=0, row=0),
                    "justified": dict(period_window=0, expired=0, v16_reason=0), "treated_as_rewrite": 0,
                    "unjustified": 1, "repair": dict(restored_in_place=1, reinserted=0,
                    not_restored=dict(period_changed_column=0, position_uncertain=0), period_check=0),
                    "keep": dict(model_keep_no_material=0)}
        counts = json.loads(json.dumps(expected))
        counts["detected"]["excerpt"] = "private document text"
        with TemporaryDirectory() as folder:
            source = Path(folder) / "guard.json"
            def export(payload):
                source.write_text(json.dumps(payload), encoding="utf-8")
                return subprocess.run([sys.executable, str(ROOT / "scripts/export_direct_guard.py"), str(source)],
                                      check=True, capture_output=True, text=True).stdout
            self.assertEqual(json.loads(export({"unit_deletions": counts, "unit_deletion_review": ["private"]})),
                             {"unit_deletions": expected})
            self.assertEqual(json.loads(export({"completion": "partial"})), {})
            counts["detected"]["audit_qualification"] = 2
            self.assertEqual(json.loads(export({"unit_deletions": counts}))["unit_deletions"]["detected"]["audit_qualification"], 2)
            counts["unjustified"] = "private text in numeric field"
            with self.assertRaises(subprocess.CalledProcessError):
                export({"unit_deletions": counts})
