import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from scripts.eval.expect.build_expected import make_expected
from scripts.eval.scorers.update import align, disclosure, docx_format, docx_model, score
from scripts.eval.tests.test_update_docx_model import W, document, fixture, word, write_document


TARGET = {"stock": "2025-12-31", "flow": {"start": "2025-01-01", "end": "2025-12-31"}}


def manuscript(path, tenure, report):
    doc, body = document()
    fixture.paragraph(body, "第一章 发行资料", "Heading1")
    fixture.paragraph(body, f"张青于{tenure}起任董事长，截至{report}，营业收入100万元。")
    fixture.paragraph(body, "人员变动请参阅本节。")
    return write_document(path, doc)


class TenureDateOwnership(unittest.TestCase):
    def test_only_the_local_appointment_or_effective_date_is_owned_by_text_review(self):
        examples = [
            ("张青于2023年7月1日起任董事长，截至2024年12月末，营业收入100万元。", "", ["2023年7月1日"]),
            ("董事长介绍了2025年6月末的财务数据。", "", []),
            ("本决议自2024年7月1日起生效。", "", ["2024年7月1日"]),
            ("2024年7月1日，董事会决定聘任胡山为总经理。", "", ["2024年7月1日"]),
            ("2023年7月1日", "列标题：任职起始时间", ["2023年7月1日"]),
            ("2023", "列标题：任职起始年份", ["2023"]),
            ("3", "列标题：任期（年）", ["3"]),
            ("2025年6月末", "列标题：报告期末", []),
        ]
        for text, context, expected in examples:
            with self.subTest(text=text):
                spans = disclosure.tenure_date_spans(text, context)
                self.assertEqual([text[i:j] for i, j in sorted(spans)], expected)
        old = "董事长介绍了2025年6月末的财务数据。"
        self.assertNotIn("role_period", disclosure.review_reasons(old, old.replace("6月末", "9月末")))
        self.assertIn("role_period", disclosure.review_reasons("董事任期为三年。", "董事任期为五年。"))

    def test_numeric_year_and_open_ended_tenure_cell_are_not_financial_values(self):
        def table_model(path, start, end):
            doc, body = document()
            fixture.paragraph(body, "第一章 人员", "Heading1")
            fixture.table(body, [["姓名", "任职起始年份", "任职结束年份", "收入（万元）"],
                                 ["张青", start, end, "100"]], [1200] * 4)
            row = body.find(f"{{{W}}}tbl/{{{W}}}tr")
            word("tblHeader", word("trPr", row))
            return docx_model.read_docx(write_document(path, doc))

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            compared = align.compare_documents(table_model(root / "old.docx", "2020", "2025"),
                                               table_model(root / "new.docx", "2021", "—"), target=TARGET)
            excluded = disclosure.unverified_tenure_slots(compared)
            cells = [r for r in compared["observations"] if r["kind"] == "table_cell"]
            self.assertEqual(len(cells), 3)
            self.assertEqual({r["anchor"]["column"]["header"] for r in cells
                              if align.slot_key(r["dimension"], r["kind"], r["anchor"]) in excluded},
                             {"任职起始年份", "任职结束年份"})

    def test_competing_dates_share_a_paragraph_but_not_a_scored_requirement(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = manuscript(root / "old.docx", "2023年7月1日", "2024年12月末")
            gold = manuscript(root / "target.docx", "2024年7月1日", "2025年12月末")
            sources = {"historical_sha256": score.file_hash(base), "gold_sha256": score.file_hash(gold), "financial_sha256": []}
            target = align.compare_documents(docx_model.read_docx(base), docx_model.read_docx(gold), target=TARGET)
            observations = [r for r in target["observations"] if r["kind"] == "period_expr"]
            tokens = [r["new"]["period"]["end"] for r in observations]
            self.assertEqual(tokens, ["2024-07-01", "2025-12-31"])
            excluded = disclosure.unverified_tenure_slots(target)
            self.assertEqual([r["new"]["period"]["end"] for r in observations
                              if align.slot_key(r["dimension"], r["kind"], r["anchor"]) in excluded], ["2024-07-01"])
            # Build both a current ruler and an old, sentence-only frozen object.
            index = Mock()
            index.contains.return_value = False
            for legacy in (False, True):
                projection = {k: v for k, v in target.items() if not legacy or k != "text_blocks"}
                expected, _ = make_expected("sample", sources, TARGET, projection, source_index=index,
                                            format_equal=docx_format.equivalent)
                if not legacy:
                    self.assertEqual([i["new"]["period"]["end"] for i in expected["items"] if i["kind"] == "period_expr"],
                                     ["2025-12-31"])
                ruler = root / "expected.json"
                ruler.write_text(json.dumps(expected, ensure_ascii=False), encoding="utf-8")
                for name, output, state in [("base", base, "missed"), ("gold", gold, "changed_ok")]:
                    stage = root / (str(legacy) + name)
                    stage.mkdir()
                    job = {"case": {"case_id": "sample", "pending_policy": "other"}, "base_path": base,
                           "base_sha256": sources["historical_sha256"], "output_paths": {"clean": output},
                           "expected": {"path": ruler, "sha256": score.file_hash(ruler)}, "gold_path": gold,
                           "debug_id": "debug-synthetic", "scores_ref": "private://scores/debug/sample/roles",
                           "ignore_sha256": None, "page_receipts": [{"case_id": "sample", "role": "base",
                               "sha256": sources["historical_sha256"], "renderer": "LibreOffice 24.2", "pages": 1}],
                           "stage": stage}
                    card = score.score_document(job, metrics=[], issuer_disclosure=None)["scorecard"]
                    scored = [json.loads(line) for line in (stage / "changes.jsonl").read_text("utf-8").splitlines()]
                    self.assertEqual([r["state"] for r in scored if r["kind"] == "period_expr"], [state])
                    self.assertEqual((card["text_review"]["pending_review"], card["text_review"]["verified"]), (1, 0))

    def test_amount_does_not_inherit_the_directors_start_date_as_a_reporting_period(self):
        text = "张青于2023年7月1日起任董事长，营业收入100万元。"
        amounts = align._narrative_tokens(text, {}, {})
        self.assertEqual(len(amounts), 1)
        self.assertIsNone(amounts[0]["period"])


if __name__ == "__main__":
    unittest.main()
