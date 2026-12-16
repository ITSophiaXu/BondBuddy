"""[Phase 4/4] A chapter workspace reads the run's shared ledger instead of a per-attempt copy.

BondBuddy publishes ledger.json and notes.json once under the run's shared/data/docir/ (read-only to
attempts, reached through the attempt cwd's data/ link). `host workspace --shared-data` then builds
the POC workspace without data/ and names that location in task.json; the agent tools follow it.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from bondbuddy_docir import host
from docir_cases import synthetic_run


def _run(ws: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-B", *args], cwd=ws, capture_output=True, text=True, encoding="utf-8")


class SharedLedgerWorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        source = synthetic_run.write(self.tmp / "source")
        self.out = self.tmp / "docir"
        summary = host.prepare(source / "host" / "input.json", source / "shared", self.out, "run")
        self.task = summary["tasks"][0]["task_id"]
        # Attempt cwd: data/docir stands for the shared, read-only copy (a link in BondBuddy).
        self.cwd = self.tmp / "attempt"
        (self.cwd / "data" / "docir").mkdir(parents=True)
        for name in ("ledger.json", "notes.json"):
            shutil.copy(self.out / "prep" / "data" / name, self.cwd / "data" / "docir" / name)

    def build(self, ws: Path, shared: str | None) -> Path:
        host.workspace(self.out / "prep", self.task, ws, shared_data=shared)
        task = json.loads((ws / "task.json").read_text(encoding="utf-8"))
        (ws / "out" / "report.json").write_text(json.dumps({"task_id": self.task, "result": "no_change", "summary": "s",
                                                            "no_change_reason": "无需更新", "pending": []}), encoding="utf-8")
        return ws, task

    def test_shared_ledger_is_named_not_copied_and_the_tools_follow_it(self):
        ws, task = self.build(self.cwd / "output" / "docir", "../../data/docir")
        self.assertFalse((ws / "data").exists())
        self.assertEqual(task["data"]["ledger"], "../../data/docir/ledger.json")
        self.assertEqual(task["data"]["notes"], "../../data/docir/notes.json")
        self.assertTrue((ws / task["data"]["ledger"]).resolve().samefile(self.cwd / "data" / "docir" / "ledger.json"))
        for args in (("tools/docfacts.py", "find", "营业收入"), ("tools/docfind.py", "税"), ("tools/doclint.py",)):
            r = _run(ws, *args)
            self.assertEqual(r.returncode, 0, (args, r.stdout, r.stderr))

        # Same lint verdict as the POC layout with a private copy.
        poc, _ = self.build(self.tmp / "poc", None)
        self.assertTrue((poc / "data" / "ledger.json").exists())
        self.assertEqual(_run(ws, "tools/doclint.py").stdout, _run(poc, "tools/doclint.py").stdout)

    def test_a_missing_shared_ledger_is_an_error_not_a_silent_empty_ledger(self):
        ws, _ = self.build(self.cwd / "output" / "docir", "../../data/docir")
        shutil.rmtree(self.cwd / "data")
        r = _run(ws, "tools/docfacts.py", "find", "营业收入")
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
