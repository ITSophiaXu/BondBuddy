import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from lxml import etree

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from scripts.eval.core import sources
from scripts.eval.expect import build_expected
from scripts.eval.fixtures.synthetic import make_fixture as fixture


class DocumentPipelineTest(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.work = Path(area.name)
        self.inputs = fixture.make_fixture(self.work / "inputs")
        self.home = self.work / "private"
        self.registry = self.work / "registry"
        self.env = {**os.environ, "BB_EVAL_HOME": str(self.home), "BB_EVAL_CASES_DIR": str(self.registry),
                    "BB_EVAL_PYTHON": sys.executable, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}

    def register(self, case, gold):
        command = ["node", str(build_expected.EVAL_DIR / "intake.mjs"), "--case-id", case, "--split", "dev",
                   "--historical", str(self.inputs["historical.docx"]), "--financial", str(self.inputs["financial.xlsx"]),
                   "--requirements", str(self.inputs["requirements.txt"]), "--authorization", str(self.inputs["authorization.md"]),
                   "--market", "sse", "--offering", "private", "--pending-policy", "other",
                   "--source-cutoff", fixture.SOURCE_CUTOFF, "--target-cutoff", fixture.TARGET_CUTOFF]
        if gold:
            command.extend(["--gold", str(gold)])
        run = subprocess.run(command, env=self.env, capture_output=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)

    def run_cli(self, case, *args, error=None):
        command = [sys.executable, "-B", str(build_expected.EVAL_DIR / "expect" / "build_expected.py"),
                   "--case", case, *args]
        run = subprocess.run(command, env=self.env, capture_output=True, encoding="utf-8")
        self.assertNotIn(fixture.ISSUER, run.stdout + run.stderr)
        self.assertNotIn(str(self.inputs["gold.docx"]), run.stdout + run.stderr)
        self.assertNotIn("专项备用额度", run.stdout + run.stderr)
        if error:
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual(run.stderr.strip(), error)
            self.assertEqual(run.stdout, "")
            return None
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stderr, "")
        return json.loads(run.stdout)

    def file_for(self, receipt):
        return self.home / receipt["ref"].removeprefix("private://")

    def changed_gold(self, filename, edit):
        with ZipFile(self.inputs["gold.docx"]) as original:
            entries = {name: original.read(name) for name in original.namelist()}
        tree = etree.fromstring(entries["word/document.xml"])
        edit(tree)
        entries["word/document.xml"] = fixture.xml(tree)
        target = self.work / filename
        target.write_bytes(fixture.package(entries))
        return target

    def test_registered_pair_builds_byte_identical_draft_and_freezes(self):
        case = "upd-pair-synthetic"
        self.register(case, self.inputs["gold.docx"])
        draft = self.run_cli(case)
        first = self.run_cli(case, "--freeze")
        second = self.run_cli(case, "--freeze")
        self.assertEqual(first["frozen_at"], second["frozen_at"])
        self.assertEqual(first["ref"], second["ref"])
        content = self.file_for(first).read_bytes()
        self.assertEqual(content, self.file_for(draft).read_bytes())
        self.assertEqual(hashlib.sha256(content).hexdigest(), second["sha256"])
        document = json.loads(content)
        self.assertGreaterEqual(first["alignment_rate"], 0.9)
        self.assertTrue(all(first["dimensions"][key] > 0 for key in ("number", "structure", "format")))
        self.assertEqual(first["dimensions"]["text"], 0)
        self.assertEqual(first["counts"]["reword"], 0)
        self.assertTrue(all(value > 0 for key, value in first["counts"].items() if key != "reword"))
        self.assertEqual(first["gold_deviations"], 0)
        items = document["items"]
        self.assertEqual(len(items), len({i["id"] for i in items}))
        assets = [i for i in items if i["kind"] == "table_cell" and i["anchor"].get("row_label") == "资产总计"]
        self.assertTrue(any(i["expect"] == "insert" and i["source"] == "found" and
                            i["strength"] == "strict" and not i["history"] for i in assets))
        self.assertTrue(any(i["expect"] == "retain" and i["history"] for i in assets))
        self.assertTrue(any(i["kind"] == "narrative_number" and i.get("source") == "unknown" and
                            i["strength"] == "soft" and i["new"].get("value") == "9.87" for i in items))
        self.assertFalse(any(i["kind"] == "sentence" for i in items))
        raw = document["text_changes"]
        self.assertEqual(len(raw), first["text_blocks_changed"])
        self.assertEqual(len({r["id"] for r in raw}), len(raw))
        self.assertTrue(all(r["old"] != r["new"] for r in raw))
        self.assertTrue(any(r["old"] is None for r in raw))
        self.assertTrue(any(r["new"] is None for r in raw))
        self.assertTrue(any(r["old"] and r["new"] and r["old"] != r["new"] for r in raw))
        self.assertEqual({i["expect"] for i in items if i["kind"] == "period_column"}, {"insert", "delete"})

    def test_independent_case_contexts_honor_structural_and_format_deviations(self):
        def alter(tree):
            margin = tree.find(".//{%s}pgMar" % fixture.W)
            margin.set("{%s}left" % fixture.W, "1750")
            formula = next(t for t in tree.iter("{%s}t" % fixture.W) if "资产负债率=负债合计" in (t.text or ""))
            formula.text = formula.text.replace("负债合计/", "流动负债合计/")
        altered = self.changed_gold("alternative.docx", alter)
        cases = {"upd-synthetic-a": self.inputs["gold.docx"], "upd-synthetic-b": altered}
        seen, receipts = [], []
        real_index = sources.build_source_index

        def record_materials(materials, cutoff):
            seen.append([(m["case_id"], Path(m["home"]), m["sha256"]) for m in materials])
            return real_index(materials, cutoff)
        for case, gold in cases.items():
            self.register(case, gold)
            with patch.object(sources, "build_source_index", side_effect=record_materials):
                receipts.append(build_expected.build_case(case, home=self.home, case_directory=self.registry, freeze=True))
        self.assertEqual([group[0][0] for group in seen], list(cases))
        self.assertTrue(all(home == self.home for group in seen for _, home, _ in group))
        self.assertEqual(seen[0][0][2], seen[1][0][2])
        first, changed = (self.file_for(receipt) for receipt in receipts)
        self.assertNotEqual(first.parent, changed.parent)
        self.assertNotEqual(json.loads(first.read_bytes())["sources"]["gold_sha256"],
                            json.loads(changed.read_bytes())["sources"]["gold_sha256"])
        evidence = [json.loads(line) for line in changed.with_suffix(".gold-deviations.jsonl").read_bytes().splitlines()]
        by_kind = {item["kind"]: item for item in evidence}
        by_id = {i["id"]: i for i in json.loads(changed.read_bytes())["items"]}
        for kind in ("formula_note", "section_format"):
            item = by_kind[kind]
            self.assertEqual(item["reason"], "gold_differs_from_required_retention")
            self.assertEqual(by_id[item["id"]]["expect"], "retain")
            self.assertEqual(by_id[item["id"]]["old"], item["old"])
            self.assertNotEqual(item["old"], item["gold"])
            self.assertTrue(item["old_locator"] and item["gold_locator"])
        self.assertFalse(first.with_suffix(".gold-deviations.jsonl").read_bytes())

    def test_low_alignment_refusal_explicit_reason_and_archive_without_gold(self):
        def remove_paragraphs(tree):
            body = tree.find("{%s}body" % fixture.W)
            for block in list(body.findall("{%s}p" % fixture.W))[1:]:
                body.remove(block)
        low = "upd-synthetic-low"
        self.register(low, self.changed_gold("reduced.docx", remove_paragraphs))
        draft = self.run_cli(low)
        self.assertLess(draft["alignment_rate"], 0.90)
        self.run_cli(low, "--freeze", error="EXPECT_ALIGNMENT_LOW")
        self.run_cli(low, "--freeze", "--accept-low-alignment", error="EXPECT_ALIGNMENT_REASON_REQUIRED")
        self.assertIsNone(json.loads((self.registry / (low + ".json")).read_bytes())["expected_changes"])
        reason = "该合成用例刻意移除了主体文本。"
        receipt = self.run_cli(low, "--freeze", "--accept-low-alignment", "--reason", reason)
        self.assertEqual(json.loads(self.file_for(receipt).read_bytes())["alignment"]["accepted_low_reason"], reason)
        archive = "upd-synthetic-archive"
        self.register(archive, None)
        archived = self.run_cli(archive, "--freeze")
        archived_document = json.loads(self.file_for(archived).read_bytes())
        self.assertIsNone(archived_document["sources"]["gold_sha256"])
        self.assertEqual(archived["alignment_rate"], 1)
        self.assertEqual({i["dimension"] for i in archived_document["items"]}, {"structure", "format"})
        self.assertTrue(all(i["expect"] == "retain" and i["strength"] == "strict" for i in archived_document["items"]))

    def test_tampered_source_fails_before_publication(self):
        case = "upd-synthetic-integrity"
        self.register(case, self.inputs["gold.docx"])
        digest = hashlib.sha256(self.inputs["financial.xlsx"].read_bytes()).hexdigest()
        blob = self.home / "materials" / digest
        blob.chmod(stat.S_IRUSR | stat.S_IWUSR)
        blob.write_bytes(b"synthetic tamper")
        self.run_cli(case, "--freeze", error="EXPECT_SOURCE_TAMPERED")
        self.assertFalse((self.home / "expect" / case).exists())
        self.assertIsNone(json.loads((self.registry / (case + ".json")).read_bytes())["expected_changes"])


if __name__ == "__main__":
    unittest.main()
