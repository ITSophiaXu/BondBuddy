import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from scripts.eval.expect.build_expected import make_expected
from scripts.eval.scorers.update import align, docx_format, docx_model, score
from scripts.eval.tests.test_update_docx_model import document, fixture, write_document


TARGET = {"stock": "2025-09-30", "flow": {"start": "2025-01-01", "end": "2025-09-30"}}


def manuscript(path, paragraphs):
    doc, body = document()
    fixture.paragraph(body, "第一章 财务会计信息", "Heading1")
    for text in paragraphs:
        fixture.paragraph(body, text)
    return write_document(path, doc)


class MaterialReviewProjectionTest(unittest.TestCase):
    def assert_manuscript(self, old, target, output, select, verdict):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            base, gold, actual = [manuscript(root / name, lines) for name, lines in
                                  (("old.docx", old), ("gold.docx", target), ("output.docx", output))]
            base_hash, gold_hash, output_hash = map(score.file_hash, (base, gold, actual))
            sources = {"historical_sha256": base_hash, "gold_sha256": gold_hash, "financial_sha256": []}
            compared = align.compare_documents(docx_model.read_docx(base), docx_model.read_docx(gold), target=TARGET)
            source_index = Mock()
            source_index.contains.return_value = False
            expected, _ = make_expected("sample", sources, TARGET, compared, source_index=source_index,
                                        format_equal=docx_format.equivalent, freeze=True)
            frozen = root / "expected.json"
            frozen.write_text(json.dumps(expected, ensure_ascii=False), encoding="utf-8")
            stage = root / "score"
            stage.mkdir()
            review = {"items": [{"status": "missing", "reason": "合成案例缺少该字段的凭据", **select(expected)}]}
            receipts = [{"case_id": "sample", "role": role, "sha256": digest, "pages": 1,
                         "renderer": "LibreOffice 24.2"} for role, digest in (("base", base_hash), ("output", output_hash))]
            job = {"case": {"case_id": "sample", "pending_policy": "other"}, "base_path": base, "base_sha256": base_hash,
                   "gold_path": gold, "output_paths": {"clean": actual}, "expected": {"path": frozen, "sha256": score.file_hash(frozen)},
                   "material_review": review, "page_receipts": receipts, "stage": stage, "debug_id": "debug-synthetic",
                   "ignore_sha256": None, "scores_ref": "private://scores/debug/sample/projection"}
            card = score.score_document(job, metrics=[], issuer_disclosure=None)["scorecard"]["material_acceptance"]
            rows = json.loads((stage / "evidence.json").read_text(encoding="utf-8"))["material_acceptance_items"]
            self.assertEqual(card["verdict"], verdict, [(r["id"], r["reason"]) for r in rows if r["result"] != "pass"])
            if verdict == "pass":
                self.assertEqual(card["missing"], {"correct": 1, "total": 1})
                self.assertEqual(card["baseline"]["correct"], card["baseline"]["total"])
                self.assertEqual((card["extra_count"], card["pending_count"]), (0, 0))

    def test_retained_director_and_date_with_a_separate_required_financial_change(self):
        for separator, date_phrase, closing in [("（", "截至", "），"), ("，", "任期至", "。"), ("，", "有效期截至", "。")]:
            def paragraphs(name, year, value):
                director = f"董事长为{name}{separator}{date_phrase}{year}年12月31日{closing}"
                income = f"营业收入{value}万元。"
                return [director + income] if separator == "（" else [director, income]

            def select(ruler):
                block = next(b for b in ruler["text_changes"] if b["old"] and "董事长" in b["old"])
                return {"item_id": block["id"], "selector": {"prefix": "董事长为", "suffix": separator}}

            old, target = paragraphs("张三", 2023, 10), paragraphs("李四", 2024, 20)
            for name, date, revenue, verdict in [("张三", 2023, 20, "pass"), ("张三", 2024, 20, "fail"),
                                                 ("张三", 2023, 19, "fail"), ("李四", 2024, 20, "fail")]:
                with self.subTest(qualifier=date_phrase, output=(name, date, revenue)):
                    self.assert_manuscript(old, target, paragraphs(name, date, revenue), select, verdict)

    def test_omitted_new_amount_does_not_exempt_the_next_paragraph(self):
        old = ["甲方应付余额。", "营业收入10万元。"]
        deposit = "保证金为9万元。"
        target = [old[0], deposit, "营业收入20万元。"]

        def select_block(ruler):
            block = next(b for b in ruler["text_changes"] if b["old"] is None and b["new"] == deposit)
            return {"item_id": block["id"]}

        def select_amount(ruler):
            amounts = [i for i in ruler["items"] if i["kind"] == "narrative_number" and i["expect"] == "insert"]
            self.assertEqual(len(amounts), 1)
            return {"item_id": amounts[0]["id"]}

        for select in (select_block, select_amount):
            for output, verdict in [([old[0], target[-1]], "pass"), (target, "fail"), (old, "fail")]:
                with self.subTest(reviewed=select.__name__, output=output):
                    self.assert_manuscript(old, target, output, select, verdict)

    def test_numeric_review_keeps_the_old_period_and_balance_without_exempting_income(self):
        def lines(period, balance, income):
            return [f"截至2025年{period}月30日余额{balance}万元；营业收入{income}万元。"]

        old, target = lines(6, 10, 10), lines(9, 15, 20)

        def select(ruler):
            amount = next(i for i in ruler["items"] if i["kind"] == "narrative_number" and i["expect"] == "insert"
                          and float(i["new"]["value"]) == 15)
            return {"item_id": amount["id"]}

        for period, balance, income, verdict in [(6, 10, 20, "pass"), (9, 10, 20, "fail"),
                                                 (6, 12, 20, "fail"), (6, 10, 10, "fail")]:
            with self.subTest(output=(period, balance, income)):
                self.assert_manuscript(old, target, lines(period, balance, income), select, verdict)
