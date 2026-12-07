import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class DiagnosticExportTests(unittest.TestCase):
    def test_only_coordinates_condition_codes_and_command_counters_leave_the_report(self):
        private = "private document text"
        def export(kind, data):
            with tempfile.TemporaryDirectory() as temp:
                file = Path(temp)/"input.json"
                file.write_text(json.dumps(data),encoding="utf-8")
                script = Path(__file__).resolve().parents[2]/"scripts/export_direct_diagnostics.py"
                result = subprocess.check_output([sys.executable,str(script),kind,str(file)],text=True)
                self.assertNotIn(private,result)
                return json.loads(result)
        row = dict(table="t100",reason="F1_FORMAT_MISMATCH",reason_counts={"F1_FORMAT_MISMATCH":2},
                   groups=[{"label":private}])
        self.assertEqual(export("tables",dict(version="host-plan-report-v2",tables=[row]))["tables"][0]["conditions"],{"c1":2})
        legacy = export("tables",dict(tables=[dict(table="t100",reason="F1_SOURCE_NOT_UNIQUE")]))["tables"][0]
        self.assertIn("F1_NO_RECORD",legacy["possible_reasons"])
        at = "2030-01-01T00:00:00Z"
        window = dict(index=1,started_at=at,ended_at=at,compaction_ms=0,successful_commits=1,recovery_commands=0,
                      recovery_bytes=0,counts={"bb_apply":1},output_bytes={"bb_apply":20},
                      commands=[dict(category="bb_apply",window=1,exit_code=0,output_bytes=20,at=at,command=private)])
        self.assertEqual(export("windows",{"windows":[window]})["windows"][0]["commands"][0]["output_bytes"],20)
        b4 = dict(candidates=1,states=dict(model_changed=0,explicitized=0,unprocessed=0,
                                          refused={"PROTECTED_CONTENT":1},excluded={}))
        hit = dict(loc="docx/p/12",term="最近一期末",state="refused",why="PROTECTED_CONTENT")
        for field in ("guard_invariants","invariants"):
            record = {"b4":dict(b4,notes=private),field:{"I7":{"ok":False,"hits":[dict(hit,original=private)]}}}
            self.assertEqual(export("periods",record),{"b4":b4,"invariants":{"I7":{"ok":False,"hits":[hit]}}})
        self.assertEqual(export("periods",{}),{})
