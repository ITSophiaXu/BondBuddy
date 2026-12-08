import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


TOOL = Path(__file__).resolve().parents[1] / "compare_scorecards.py"
SECRET = "PRIVATE-SYNTHETIC-CONTENT"
SIDECARS = ("changes.jsonl", "core.jsonl", "evidence.json", "text-audit.jsonl")


def item(item_id, result="pass", reason="matches_target", **fields):
    return {"id": item_id, "result": result, "reason": reason, "policy": "baseline",
            "locator": {"part": "word/document.xml", "paragraph": 2, "start": 0, "end": 4,
                        "section": SECRET}, **fields}


class CompareScorecardsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def card(self, label, rows, version=11, text=SECRET, audit=None):
        directory = self.root / label
        staging = directory / "staging"
        staging.mkdir(parents=True)
        (staging / "evidence.json").write_text(json.dumps({"material_acceptance_items": rows}), encoding="utf-8")
        if audit is None:
            audit = [{"id": row["id"], "old": text, "reference": text, "new": text} for row in rows]
        (staging / "text-audit.jsonl").write_text("\n".join(map(json.dumps, audit)), encoding="utf-8")
        (staging / "changes.jsonl").write_text("", encoding="utf-8")
        (staging / "core.jsonl").write_text("", encoding="utf-8")
        hashes = [hashlib.sha256((staging / name).read_bytes()).hexdigest() for name in SIDECARS]
        generation = hashlib.sha256(json.dumps(hashes, separators=(",", ":")).encode()).hexdigest()
        staging.rename(directory / generation)
        reference = f"private://scores/debug/sample/{label}/{generation}/"
        card = {"case_id": "sample", "scorer_version": f"eval-update-scorer-{version}",
                "changes_ref": reference + "changes.jsonl", "text_audit_ref": reference + "text-audit.jsonl",
                "core_verdicts_ref": reference + "core.jsonl"}
        path = directory / "scorecard.json"
        path.write_text(json.dumps(card), encoding="utf-8")
        return path

    def generation(self, card):
        return card.parent / json.loads(card.read_bytes())["changes_ref"].split("/")[-2]

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True,
                              encoding="utf-8", check=False)

    def test_matrix_counts_unchanged_changed_new_and_removed(self):
        before = self.card("before", [item("native-target-1"), item("native-target-2"), item("native-target-3")])
        after = self.card("after", [item("native-target-1"), item("native-target-2", "fail", "target_mismatch"),
                                    item("unmatched-4", "fail", "unexpected_change")], 12)
        response = self.run_tool(before, after)
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assertNotIn(SECRET, response.stdout)
        diff = json.loads(response.stdout)
        self.assertEqual((diff["compared"], diff["matched"], diff["changed"]), (4, 2, 3))
        self.assertEqual(sum(row["count"] for row in diff["matrix"]), 4)
        self.assertEqual({row["id"] for row in diff["changes"]}, {"native-target-2", "native-target-3", "unmatched-4"})
        row = next(r for r in diff["changes"] if r["id"] == "native-target-2")
        self.assertEqual(row["before"]["reason"], "matches_target")
        self.assertEqual(row["after"]["locator"]["paragraph"], 2)

    def test_changed_bytes_in_any_sidecar_refuse_even_an_apparent_zero_diff(self):
        before = self.card("before", [item("native-target-0")])
        for number, name in enumerate(SIDECARS):
            with self.subTest(name=name):
                after = self.card("after" + str(number), [item("native-target-0")], 12)
                with (self.generation(after) / name).open("ab") as stream:
                    stream.write(b"\n")
                result = self.run_tool(before, after)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")

    def test_multiple_selectors_on_one_id_align_after_reordering(self):
        rows = [item("native-target-1", selector={"prefix": SECRET, "suffix": "a"}),
                item("native-target-1", selector={"prefix": SECRET, "suffix": "b"}),
                item("native-target-1")]
        before = self.card("before", rows)
        after = self.card("after", [dict(rows[1], result="fail", reason="target_mismatch"), rows[2], rows[0]], 12)
        response = self.run_tool(before, after)
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assertNotIn(SECRET, response.stdout)
        diff = json.loads(response.stdout)
        self.assertEqual((diff["compared"], diff["matched"], diff["changed"]), (3, 3, 1))

    def test_invalid_codes_and_missing_generation_fail_without_echoing_private_data(self):
        before = self.card("before", [item("native-target-0")])
        for number, bad in enumerate([item(SECRET), item("native-target-1", reason=SECRET),
                                      item("native-target-1", result=SECRET)]):
            response = self.run_tool(before, self.card("bad" + str(number), [bad]))
            self.assertNotEqual(response.returncode, 0)
            self.assertNotIn(SECRET, response.stderr + response.stdout)
        missing = self.card("missing", [item("native-target-3")])
        (self.generation(missing) / "evidence.json").rename(missing.parent / "evidence.json")
        response = self.run_tool(before, missing)
        self.assertNotEqual(response.returncode, 0)
        self.assertFalse(response.stdout)

    def test_new_reason_from_installed_scorer_and_unregistered_private_slug(self):
        tool = self.root / "installed" / TOOL.name
        source = tool.parent / "scorers" / "update" / "next_rule.py"
        source.parent.mkdir(parents=True)
        tool.write_bytes(TOOL.read_bytes())
        source.write_text('def score():\n    return "fail", "new_synthetic_reason"\n', encoding="utf-8")
        before = self.card("before", [item("native-target-0")])
        after = self.card("after", [item("native-target-0", "fail", "new_synthetic_reason")], 12)
        response = subprocess.run([sys.executable, str(tool), str(before), str(after)], capture_output=True,
                                  encoding="utf-8", check=False)
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assertEqual(json.loads(response.stdout)["changes"][0]["after"]["reason"], "new_synthetic_reason")
        bogus = self.card("bogus", [item("native-target-1", reason="a_confidential_unregistered_slug")])
        response = self.run_tool(before, bogus)
        self.assertNotEqual(response.returncode, 0)
        self.assertNotIn("a_confidential_unregistered_slug", response.stdout + response.stderr)

    def test_local_text_recovers_a_native_item_from_its_physical_word_position(self):
        location = {"part": "word/document.xml", "paragraph": 2, "start": 2, "end": 6}
        block = {"id": "B-" + "0" * 64, "new": "abWXYZcd", "new_locator":
                 {"part": "word/document.xml", "paragraph": 2}}
        before = self.card("before", [item("native-target-1", locator=location)], audit=[block])
        after = self.card("after", [item("native-target-1", "fail", "target_mismatch", locator=location)], 12,
                          audit=[block])
        output = self.root / "private-comparison.json"
        response = self.run_tool(before, after, "--with-text", "--out", output)
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assertNotIn("WXYZ", response.stdout + response.stderr)
        diff = json.loads(output.read_text(encoding="utf-8"))
        self.assertIn({"new": "WXYZ"}, diff["changes"][0]["before"]["text"])

    def test_text_requires_explicit_local_output_and_reads_its_own_generation(self):
        before = self.card("before", [item("native-target-1")])
        after = self.card("after", [item("native-target-1", "fail", "target_mismatch")], 12)
        response = self.run_tool(before, after, "--with-text")
        self.assertNotEqual(response.returncode, 0)
        self.assertNotIn(SECRET, response.stdout + response.stderr)
        output = self.root / "private-comparison.json"
        response = self.run_tool(before, after, "--with-text", "--out", output)
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assertNotIn(SECRET, response.stdout + response.stderr)
        self.assertIn(SECRET, output.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
