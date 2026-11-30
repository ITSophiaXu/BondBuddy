import copy
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from scripts.eval.expect import build_expected as expected


TARGET = {"stock": "2000-06-30", "flow": {"start": "2000-01-01", "end": "2000-06-30"}}
SOURCES = {"historical_sha256": "a" * 64, "gold_sha256": "c" * 64, "financial_sha256": ["b" * 64]}
ID = "upd-synthetic-001"


def observation(dimension, kind, actual, *, old=None, new=None, anchor=None, reference=None):
    return {"dimension": dimension, "kind": kind, "actual": actual, "anchor": anchor or {"ordinal": 1},
            "old": old, "new": new, "reference": reference,
            "old_locator": {"part": "word/document.xml", "index": 2} if old else None,
            "new_locator": {"part": "word/document.xml", "index": 3} if new else None}


class FixtureSources:
    def __init__(self):
        self.calls = []

    def contains(self, value, unit, decimal_places):
        call = (value, unit, decimal_places)
        self.calls.append(call)
        return call == (Decimal("2.30"), "CNY_10K", 2)


def build(observations, *, archive=False, aligned=9, total=10, index=None, **options):
    comparison = {"alignment": {"historical_paragraphs": total, "aligned": aligned, "rate": round(aligned / total, 2)},
                  "observations": observations}
    sources = {**SOURCES, "gold_sha256": None} if archive else SOURCES
    return expected.make_expected(ID, sources, TARGET, comparison, source_index=index or FixtureSources(),
                                  format_equal=lambda kind, before, after: before == after, **options)


class ProjectionTest(unittest.TestCase):
    def test_reference_gaps_stay_in_the_ruler_and_bind_the_original_observations(self):
        base_period = {"period": {"end": "1999-12-31"}}
        base_amount = {"value": "2.30", "unit": "CNY_10K"}
        observations = [
            observation("number", "period_expr", "changed", old=base_period, new={"unresolved_period": "该期间"}),
            observation("number", "table_cell", "changed", old=base_amount, new={"blank": True}),
            observation("number", "narrative_number", "added", new={"unsupported": "（8.7）万元"}),
            observation("number", "period_expr", "unchanged", old={"unresolved_period": "该期间"},
                        new={"unresolved_period": "该期间"}),
            observation("number", "table_cell", "added", new={"value": "0", "unit": "CNY_10K"}),
        ]
        document, evidence = build(observations)
        self.assertEqual(len(document["items"]), len(observations))
        self.assertEqual([r["reason"] for r in evidence], [
            "reference_period_unresolved", "reference_amount_blank", "reference_amount_unsupported"])
        for item, original, note in zip(document["items"], observations, evidence):
            self.assertEqual(note["id"], item["id"])
            self.assertEqual((note["old_locator"], note["gold_locator"]),
                             (original["old_locator"], original["new_locator"]))
            self.assertEqual(note["gold"], original["new"])
        self.assertEqual(document["items"][3]["expect"], "retain")

    def test_existing_number_display_uses_its_own_historical_precision(self):
        old = {"decimal_places":2}
        obs = observation("format","number_display","changed",old=old,new={"decimal_places":0})
        doc, notes = build([obs])
        self.assertEqual(len(doc["items"]),1)
        item = doc["items"][0]
        self.assertEqual((item["expect"],item["strength"],item["old"]),("retain","strict",old))
        self.assertEqual(notes[0]["id"],item["id"])
        self.assertEqual(notes[0]["gold"],{"decimal_places":0})

    def test_numeric_provenance_matches_unrounded_financial_workbook(self):
        from scripts.eval.core.sources import build_source_index
        from scripts.eval.fixtures.synthetic.make_fixture import make_fixture
        with tempfile.TemporaryDirectory() as work:
            path = make_fixture(Path(work) / "fixture")["financial.xlsx"]
            material = {"role": "financial", "path": path, "ext": ".xlsx",
                        "case_id": ID, "home": Path(work) / "private",
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            index = build_source_index([material], "2026-06-30")
            anchor = {"period": {"end": "2026-06-30"}}
            values = [observation("number", "table_cell", "added", anchor=anchor,
                                  new={"value": amount, "unit": "CNY_10K", "decimal_places": 2})
                      for amount in ("100.00", "9.87")]
            items, _ = expected.project_observations(values, cutoff="2026-06-30", has_gold=True,
                                                      source_index=index, format_equal=None)
            self.assertEqual([(i["source"], i["strength"], i["history"]) for i in items],
                             [("found", "strict", False), ("unknown", "soft", False)])

    def test_numeric_cases_use_only_changed_or_added_value_and_bound_period(self):
        first = {"value": Decimal("1.234"), "unit": "CNY_10K"}
        added = {"value": Decimal("2.30"), "unit": "CNY_10K", "decimal_places": 2}
        unknown = {"value": Decimal("9.10"), "unit": "CNY_10K"}
        past = {"column": {"period": {"end": "1999-12-31"}, "header": "合成旧期"}}
        observations = [
            observation("number", "table_cell", "unchanged", old=first, new=first, anchor=past),
            observation("number", "table_cell", "added", new=added),
            observation("number", "narrative_number", "changed", old=first, new=unknown),
            observation("number", "narrative_number", "deleted", old=first, anchor=past),
            observation("number", "table_cell", "deleted", old=first, anchor=past),
            observation("number", "period_expr", "changed", old={"period": {"end": "1999-12-31"}},
                        new={"period": {"end": "2000-06-30"}}),
            observation("number", "period_expr", "deleted", old={"period": {"end": "1999-12-31"}}),
            observation("number", "narrative_number", "changed", old=first, new={"marker": "合成待核"}),
        ]
        index = FixtureSources()
        document, evidence = build(observations, index=index)
        self.assertEqual(evidence, [])
        self.assertEqual(index.calls, [(Decimal("2.30"), "CNY_10K", 2), (Decimal("9.10"), "CNY_10K", 2)])
        self.assertEqual([(i["kind"], i["expect"], i["strength"], i.get("source"), i["history"])
                          for i in document["items"]], [
            ("table_cell", "retain", "strict", None, True), ("table_cell", "insert", "strict", "found", False),
            ("narrative_number", "change", "soft", "unknown", False),
            ("narrative_number", "delete", "soft", None, True),
            ("period_expr", "change", "strict", None, False),
            ("narrative_number", "change", "soft", "unknown", False)])
        self.assertIn('"value":"2.30"', expected.canonical(document))
        self.assertEqual(document["counts"], dict(retain=1, change=3, insert=1, delete=1, reword=0, strict=3, soft=3))

    def test_sentence_ids_use_canonical_utf8_and_document_order(self):
        anchor = {"section": ["合成"], "old_paragraph": 3}
        sentence = {"text_masked": "私有合成段落仅供这个用例。"}
        pairs = [observation("text", "sentence", act, old=sentence if act != "added" else None,
                             new=sentence if act != "deleted" else None, anchor=anchor)
                 for act in ["unchanged", "unchanged", "changed", "added", "deleted"]]
        document, _ = build(pairs)
        alternate_order = [{**o, "anchor": dict(reversed(o["anchor"].items()))} for o in pairs]
        self.assertEqual(expected.canonical(document), expected.canonical(build(alternate_order)[0]))
        items = document["items"]
        self.assertEqual([i["id"] for i in items[:2]], ["T-41fe3d27", "T-41fe3d27-2"])
        self.assertEqual([(i["expect"], i["strength"]) for i in items],
                         [("retain", "strict"), ("retain", "strict"), ("reword", "soft"),
                          ("insert", "soft"), ("delete", "soft")])
        self.assertTrue(all("history" not in i and "source" not in i for i in items))
        self.assertNotIn("new", items[0])

    def test_structure_format_and_archive_follow_retention_and_neighbor_rules(self):
        old, gold = {"size_half_points": 24}, {"size_half_points": 28}
        structural = [observation("structure", kind, "changed", old=old, new=gold)
                      for kind in sorted(expected.PRESERVE_STRUCTURE)]
        formats = [observation("format", kind, "changed", old=old, new=gold)
                   for kind in sorted(expected.PRESERVE_FORMAT)]
        observations = structural + formats + [
            observation("structure", "period_column", "added", new={"period": {"end": "2000-06-30"}}),
            observation("structure", "period_column", "deleted", old={"period": {"end": "1997-12-31"}}),
            observation("structure", "table_row", "added", new={"label": "合成行"}),
            observation("structure", "table_row", "deleted", old={"label": "合成原行"}),
            observation("format", "new_column_format", "added", reference=old, new=gold),
            observation("format", "number_display", "added", reference={"decimal_places": 2}, new={"decimal_places": 2}),
            observation("format", "paragraph_format", "deleted", old=old),
            observation("text", "sentence", "added", new={"text_masked": "一条等待其他章节比较的合成句子。"}),
            observation("format", "number_display", "added", new={"decimal_places": 1}),
        ]
        document, evidence = build(observations)
        self.assertEqual(len(document["items"]), 14)
        self.assertEqual(document["items"][11]["new"], old)
        self.assertEqual(document["items"][12]["new"], {"decimal_places": 2})
        self.assertEqual([i["strength"] for i in document["items"][7:11]], ["strict", "strict", "soft", "soft"])
        self.assertEqual(len(evidence), 9)
        self.assertEqual(evidence[0]["id"], document["items"][0]["id"])
        self.assertEqual((evidence[0]["old"], evidence[0]["gold"]), (old, gold))
        self.assertTrue(evidence[0]["old_locator"] and evidence[0]["gold_locator"])
        self.assertEqual(evidence[-2]["reason"], "gold_differs_from_adjacent_historical_column")
        self.assertEqual(evidence[-1]["reason"], "adjacent_historical_column_unavailable")
        archive, _ = build(observations, archive=True)
        self.assertEqual(len(archive["items"]), 7)
        self.assertTrue(all(i["expect"] == "retain" and i["strength"] == "strict" for i in archive["items"]))

    def test_low_alignment_uses_unrounded_counts_and_requires_specific_acceptance(self):
        self.assertEqual(build([], freeze=True)[0]["alignment"]["rate"], 0.9)
        draft, _ = build([], aligned=8999, total=10000)
        self.assertEqual(draft["alignment"]["rate"], 0.8999)
        with self.assertRaisesRegex(expected.ExpectedError, "^EXPECT_ALIGNMENT_LOW$"):
            build([], aligned=8999, total=10000, freeze=True)
        for options in ({"accept_low": True}, {"accept_low": True, "reason": "  "},
                        {"reason": "原因"}, {"reason": "  "}):
            with self.subTest(options=options), self.assertRaisesRegex(expected.ExpectedError, "REASON_REQUIRED"):
                build([], aligned=4, freeze=True, **options)
        accepted, _ = build([], aligned=4, freeze=True, accept_low=True, reason="  合成测试故意删除六段  ")
        self.assertEqual(accepted["alignment"]["accepted_low_reason"], "合成测试故意删除六段")


class PublicationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "private"
        self.registry = Path(temp.name) / "registry"
        self.registry.mkdir()
        self.index = self.registry / (ID + ".json")
        fixture = expected.EVAL_DIR / "schemas" / "examples" / "eval-case-v1.json"
        self.index.write_bytes(fixture.read_bytes())
        self.record = json.loads(self.index.read_bytes())
        self.seed_registration(self.record)
        self.observation = observation("text", "sentence", "added", new={"text_masked": "仅存私有的合成内容"})
        self.expected, self.evidence = build([self.observation])

    def seed_registration(self, record):
        manifest_path = self.resolve({"ref":record["materials_manifest"]})
        manifest_path.parent.mkdir(exist_ok=True, parents=True)
        tags = {k:record["tags"][k] for k in ("market","offering")}
        manifest = {"case_id":ID,"split":record["split"],"target_tags":tags,"source_tags":tags,
                    "relation":record["tags"]["relation"],"cutoff":{"value":record["inputs"]["target"]["reporting_cutoff"]},
                    "materials":record["materials"],"gold":record["gold"]}
        manifest_path.write_text(json.dumps(manifest),encoding="utf-8")

    def save(self, mode, document=None):
        return expected.call_store(mode, ID, case_directory=self.registry, home=self.home,
                                   payload={"expected": document or self.expected, "deviations": self.evidence})

    def resolve(self, receipt):
        return self.home / receipt["ref"].removeprefix("private://")

    def test_concurrent_freeze_recovers_orphan_and_preserves_core_pointer(self):
        draft = self.save("draft")
        self.assertIsNone(json.loads(self.index.read_bytes())["expected_changes"])
        staged = self.resolve(draft)
        original = staged.read_bytes()
        self.assertTrue(staged.with_name("expected-draft-" + draft["sha256"] + ".gold-deviations.jsonl").exists())
        orphan = staged.with_name("expected-v1.json")
        orphan.write_bytes(original)
        core = {"status": "draft", "ref": "private://core/synthetic/draft.json",
                "sha256": "e" * 64, "metric_set": "core-27-v1"}

        def update_core():
            return subprocess.run(["node", str(expected.EVAL_DIR / "lib" / "case-store.mjs"), "--case", ID,
                                   "--case-dir", str(self.registry), "--field", "core_metrics"],
                                  input=json.dumps(core), capture_output=True, encoding="utf-8", check=True,
                                  env={**os.environ, "BB_EVAL_HOME": str(self.home), "BB_EVAL_PYTHON": sys.executable})

        with ThreadPoolExecutor(3) as pool:
            freezes = [pool.submit(self.save, "freeze") for _ in range(2)]
            core_job = pool.submit(update_core)
            receipts = [job.result() for job in freezes]
            self.assertEqual(core_job.result().returncode, 0)
        self.assertEqual(receipts[0], receipts[1])
        self.assertEqual(self.resolve(receipts[0]), orphan)
        self.assertEqual(hashlib.sha256(original).hexdigest(), receipts[0]["sha256"])
        after = json.loads(self.index.read_bytes())
        self.assertEqual(after["core_metrics"], core)
        self.assertEqual(after["expected_changes"]["frozen_at"], receipts[0]["frozen_at"])
        new_version = self.save("freeze", {**self.expected, "extractor_version": self.expected["extractor_version"] + "-next"})
        self.assertEqual(self.resolve(new_version).name, "expected-v2.json")
        self.assertEqual(orphan.read_bytes(), original)
        self.assertNotIn("仅存私有", self.index.read_text(encoding="utf-8"))
        self.assertNotIn("仅存私有", json.dumps(receipts, ensure_ascii=False))

    def test_inconsistent_case_schema_and_tampering_are_refused(self):
        wrong = copy.deepcopy(self.expected)
        wrong["sources"]["gold_sha256"] = "9" * 64
        with self.assertRaisesRegex(expected.ExpectedError, "EXPECT_CASE_CHANGED"):
            self.save("freeze", wrong)
        wrong = copy.deepcopy(self.expected)
        wrong["alignment"].update(aligned=8, rate=1)
        with self.assertRaisesRegex(expected.ExpectedError, "EXPECT_ALIGNMENT_INVALID"):
            self.save("freeze", wrong)
        wrong = copy.deepcopy(self.expected)
        wrong["items"][0]["id"] = "synthetic-secret"
        with self.assertRaisesRegex(expected.ExpectedError, "^EVAL_SCHEMA_INVALID$"):
            self.save("freeze", wrong)
        self.assertIsNone(json.loads(self.index.read_bytes())["expected_changes"])
        frozen = self.save("freeze")
        self.resolve(frozen).write_text("private corruption", encoding="utf-8")
        with self.assertRaisesRegex(expected.ExpectedError, "EXPECT_FROZEN_TAMPERED"):
            self.save("freeze")

    def test_holdout_versions_stay_under_the_holdout_private_tree(self):
        holdout = {**self.record,"split":"holdout","materials_manifest":"private://holdout/manifests/"+ID+".json"}
        self.index.write_text(json.dumps(holdout), encoding="utf-8")
        self.seed_registration(holdout)
        receipt = self.save("freeze")
        self.assertTrue(receipt["ref"].startswith("private://holdout/expect/"))
        self.assertFalse((self.home / "expect").exists())

    def test_publication_compares_registered_cutoff_inside_case_lock(self):
        changed = copy.deepcopy(self.record)
        changed["inputs"]["target"]["reporting_cutoff"] = "2001-06-30"
        self.index.write_text(json.dumps(changed),encoding="utf-8")
        ruler = copy.deepcopy(self.expected)
        ruler["target"] = {"stock":"2001-06-30","flow":{"start":"2001-01-01","end":"2001-06-30"}}
        with self.assertRaisesRegex(expected.ExpectedError,"EXPECT_CASE_CHANGED"):
            self.save("freeze",ruler)
        self.assertIsNone(json.loads(self.index.read_bytes())["expected_changes"])


if __name__ == "__main__":
    unittest.main()
