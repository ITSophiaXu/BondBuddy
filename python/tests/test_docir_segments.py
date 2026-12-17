"""[Phase 4/4] Large chapters run as several segment tasks: cut at second-level headings and, inside an
oversized second-level section, at third-level headings; each segment edits only its own blocks and the host
merges the accepted segments back into one chapter (a rejected segment keeps its original text)."""
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from bondbuddy_docir import host
from docir_cases import synthetic_run

BODY = {"甲": "甲" * 1500 + "。", "乙": "乙" * 1500 + "。", "丙": "丙" * 1500 + "。"}
CHAPTERS = [("第一节 发行人基本情况", ["一、发行人概况", BODY["甲"], "二、发行人主要业务情况",
                                     "（一）主营业务", BODY["乙"], "（二）业务板块", BODY["丙"]]),
            ("第二节 其他事项", ["本节内容保持不变。"])]


class SegmentTasksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        source = synthetic_run.write(self.tmp / "source", CHAPTERS)
        self.out = self.tmp / "docir"
        self.summary = host.prepare(source / "host" / "input.json", source / "shared", self.out, "run", segment_limit=2500)
        self.prep = self.out / "prep"

    def edit(self, task_id: str, old: str, new: str) -> dict:
        ws = self.tmp / "ws" / task_id
        host.workspace(self.prep, task_id, ws)
        task = json.loads((ws / "task.json").read_text(encoding="utf-8"))
        path = ws / task["chapter"]["file"]
        md = path.read_text(encoding="utf-8")
        self.assertIn(old, md)
        path.write_text(md.replace(old, new), encoding="utf-8")
        report = ws / "out" / "report.json"
        report.write_text(json.dumps({"task_id": task_id, "result": "changed", "summary": "s", "no_change_reason": None,
                                      "pending": []}, ensure_ascii=False), encoding="utf-8")
        return {**host.check(self.prep, task_id, path, report), "chapter": str(path)}

    def test_oversized_second_level_section_is_cut_at_third_level_headings(self):
        chapter = [t for t in self.summary["tasks"] if t["chapter_key"] == "c01"]
        self.assertEqual([t["task_id"] for t in chapter], ["c01-s1", "c01-s2", "c01-s3"])
        cards = {t["task_id"]: json.loads((self.prep / "tasks" / f"{t['task_id']}.json").read_text(encoding="utf-8"))
                 for t in chapter}
        self.assertEqual(cards["c01-s2"]["scope"]["from_heading"], "（一）主营业务")
        self.assertEqual(cards["c01-s3"]["scope"]["from_heading"], "（二）业务板块")
        self.assertIsNone(json.loads((self.prep / "tasks" / "c02.json").read_text(encoding="utf-8"))["scope"])
        # The default host limit keeps these short chapters whole.
        self.assertEqual(host.SEGMENT_LIMIT, 15000)

    def test_segments_edit_only_their_blocks_and_merge_back_into_one_chapter(self):
        first = self.edit("c01-s1", BODY["甲"], "甲" * 1500 + "。本期新增披露甲。")
        third = self.edit("c01-s3", BODY["丙"], "丙" * 1500 + "。本期新增披露丙。")
        self.assertEqual((first["status"], third["status"]), ("committed", "committed"))
        # A segment that touches another segment's block is rejected (L07) and keeps its original text.
        stray = self.edit("c01-s2", BODY["甲"], "甲" * 1500 + "。越界修改。")
        self.assertEqual(stray["status"], "failed")
        self.assertIn("L07", {e["rule"] for e in stray["errors"]})
        results = self.tmp / "results.json"
        results.write_text(json.dumps([
            {"task_id": "c01-s1", "status": "committed", "chapter": first["chapter"], "report": first["report"], "errors": []},
            {"task_id": "c01-s2", "status": "failed", "chapter": None, "report": None, "errors": stray["errors"][:3]},
            {"task_id": "c01-s3", "status": "committed", "chapter": third["chapter"], "report": third["report"], "errors": []},
        ], ensure_ascii=False), encoding="utf-8")
        tracked = self.tmp / "tracked.docx"
        summary = host.assemble(self.out, results, tracked, None, "BondBuddy-synthetic")
        self.assertEqual(summary["counts"]["committed"], 2)
        merged = next((self.out / "merged" / "doc" / "sections").glob("01-*.md")).read_text(encoding="utf-8")
        self.assertIn("本期新增披露甲", merged)
        self.assertIn("本期新增披露丙", merged)
        self.assertNotIn("越界修改", merged)
        self.assertIn(BODY["乙"], merged)
        base = next((self.prep / "doc" / "sections").glob("01-*.md")).read_text(encoding="utf-8")
        self.assertEqual(merged.count("<!-- b:"), base.count("<!-- b:"))  # no block lost or duplicated by the merge
        self.assertTrue(any(p["kind"] == "chapter_failed" and p["task_id"] == "c01-s2" for p in summary["pending"]))
        with ZipFile(tracked) as package:
            xml = package.read("word/document.xml").decode("utf-8")
        inserted = "".join(re.findall(r"<w:ins\b.*?</w:ins>", xml, flags=re.S))
        self.assertIn("本期新增披露甲", inserted)
        self.assertIn("本期新增披露丙", inserted)


if __name__ == "__main__":
    unittest.main()
