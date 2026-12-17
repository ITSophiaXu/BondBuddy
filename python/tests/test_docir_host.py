"""[Phase 3/4] DocIR host commands on a real retained File Authoring run.

Set BB_DOCIR_REAL_RUN to a retained run root (contains host/input.json and shared/materials), e.g. one
kept with BB_TEST_KEEP_AUTHORING_WORKSPACE. Skipped otherwise: the data is customer material.

Checks the Phase 3 acceptance rules on the real prospectus: every chapter is covered, a run where no
chapter changes exports a document without revisions, and after one edit rejecting all revisions
restores the original while accepting them yields exactly the edited paragraph.
"""
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

from lxml import etree

from bondbuddy_docir import host

RUN = os.environ.get("BB_DOCIR_REAL_RUN")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def paragraphs(path: Path, mode: str = "plain") -> list[str]:
    """Paragraph texts; mode 'reject' drops insertions, 'accept' drops deletions."""
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    out = []
    for p in root.iter(W + "p"):
        text = ""
        for t in p.iter(W + "t", W + "delText"):
            if mode == "reject" and any(a.tag == W + "ins" for a in t.iterancestors()):
                continue
            if mode == "accept" and t.tag == W + "delText":
                continue
            text += t.text or ""
        out.append(text)
    return out


@unittest.skipUnless(RUN, "BB_DOCIR_REAL_RUN not set")
class RealRunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_root = Path(RUN)
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "docir"
        cls.summary = host.prepare(cls.run_root / "host" / "input.json", cls.run_root / "shared", cls.out, "real")
        data = json.loads((cls.run_root / "host" / "input.json").read_text(encoding="utf-8"))
        baseline = next(m["path"] for m in data["materials"] if m.get("editing_baseline"))
        cls.original = paragraphs(cls.run_root / "shared" / baseline)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def results(self, edits: dict[str, Path] | None = None) -> Path:
        prep = self.out / "prep"
        rows = []
        for t in self.summary["tasks"]:
            edited = (edits or {}).get(t["task_id"])
            rows.append({"task_id": t["task_id"], "status": "committed" if edited else "no_change",
                         "chapter": str(edited or prep / t["file"]), "report": {"pending": []}, "errors": []})
        path = self.out / f"results-{len(edits or {})}.json"
        path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        return path

    def test_chapters_cover_the_document(self):
        manifest = json.loads((self.out / "prep" / "manifest.json").read_text(encoding="utf-8"))
        ids = [b for c in manifest["chapters"] for b in c["block_ids"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), manifest["document"]["block_count"])
        chapters = manifest["chapters"]
        self.assertEqual(len(self.summary["tasks"]), sum(max(1, len(c["segments"])) for c in chapters))
        # [Phase 4/4] Chapters above the host limit run as segments that cover every block exactly once.
        for c in chapters:
            if c["char_count"] > host.SEGMENT_LIMIT:
                self.assertGreater(len(c["segments"]), 1, c["key"])
            if c["segments"]:
                cards = [json.loads((self.out / "prep" / "tasks" / f"{c['key']}-{s['key']}.json").read_text(encoding="utf-8"))
                         for s in c["segments"]]
                ids = [b for card in cards for b in card["scope"]["block_ids"]]
                self.assertEqual(len(ids), len(set(ids)), c["key"])
                self.assertEqual(ids, c["block_ids"], c["key"])

    def test_unchanged_chapters_export_without_revisions(self):
        tracked = self.out / "same.docx"
        result = host.assemble(self.out, self.results(), tracked, None, "BondBuddy-test")
        self.assertEqual(result["export"]["revisions"], 0)
        self.assertEqual(paragraphs(tracked), self.original)

    def test_one_edit_rejects_to_original_and_accepts_to_the_edit(self):
        task = self.summary["tasks"][-1]
        ws = self.out / "ws"
        info = host.workspace(self.out / "prep", task["task_id"], ws)
        chapter = ws / info["chapter_file"]
        lines = chapter.read_text(encoding="utf-8").splitlines()
        i = next(k for k, line in enumerate(lines) if line.startswith("<!-- b:p") and lines[k + 1].strip())
        lines[i + 1] += "（测试新增）"
        edited = self.out / "edited.md"
        edited.write_text("\n".join(lines) + "\n", encoding="utf-8")
        report = self.out / "report.json"
        report.write_text(json.dumps({"task_id": task["task_id"], "result": "changed", "summary": "test",
                                      "no_change_reason": None, "pending": []}), encoding="utf-8")
        self.assertEqual(host.check(self.out / "prep", task["task_id"], edited, report)["status"], "committed")
        tracked, clean = self.out / "tracked.docx", self.out / "clean.docx"
        result = host.assemble(self.out, self.results({task["task_id"]: edited}), tracked, clean, "BondBuddy-test")
        self.assertEqual(result["export"]["revisions"], 1)
        self.assertEqual(paragraphs(tracked, "reject"), self.original)
        accepted = paragraphs(tracked, "accept")
        changed = [k for k, (a, b) in enumerate(zip(accepted, self.original)) if a != b]
        self.assertEqual(len(changed), 1)
        self.assertTrue(accepted[changed[0]].endswith("（测试新增）"))
        self.assertEqual(paragraphs(clean), accepted)


if __name__ == "__main__":
    unittest.main()
