import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.eval.fixtures.synthetic import make_fixture as fixture
from scripts.eval.scorers.update.score import file_hash, score_document
from scripts.eval.tests.test_update_docx_model import document, write_document


FINANCIAL = (("项目", "2024年末"), ("总资产", "120.00"), ("总负债", "50.00"))
SIGNATURE = (("职务", "签字", "日期"), ("负责人", "", ""), ("经办人", "", ""))
OTHER = (("事项", "说明"), ("通知方式", "书面"), ("收件方式", "邮寄"))


def manuscript(path, sections):
    doc, body = document()
    for section in sections:
        heading, tables = section[:2]
        narrative = section[2] if len(section) == 3 else ("本节另有合成正文。",)
        if heading:
            fixture.paragraph(body, heading, "Heading1")
        for caption, rows in tables:
            if caption:
                fixture.paragraph(body, caption)
            fixture.table(body, rows, [1800] * len(rows[0]))
        for paragraph in narrative:
            fixture.paragraph(body, paragraph)
    return write_document(path, doc)


class TableStructureTests(unittest.TestCase):
    def setUp(self):
        private = tempfile.TemporaryDirectory()
        self.addCleanup(private.cleanup)
        self.root = Path(private.name)

    def score(self, base_sections, output_sections):
        base = manuscript(self.root / "base.docx", base_sections)
        output = manuscript(self.root / "output.docx", output_sections)
        expected = self.root / "expected.json"
        base_hash = file_hash(base)
        expected.write_text(json.dumps({
            "case_id": "sample", "items": [], "text_changes": [],
            "target": {"stock": "2024-12-31"}, "sources": {"historical_sha256": base_hash},
        }), encoding="utf-8")
        job = {
            "case": {"case_id": "sample", "pending_policy": "other"},
            "base_path": base, "base_sha256": base_hash, "output_paths": {"clean": output},
            "expected": {"path": expected, "sha256": file_hash(expected)}, "ignore_sha256": None,
            "stage": self.root, "scores_ref": "private://scores/debug/sample/tables", "debug_id": "debug-synthetic",
        }
        with patch("scripts.eval.scorers.update.score._render_pages", return_value=None):
            card = score_document(job, metrics=[], issuer_disclosure=None)["scorecard"]
        evidence = json.loads((self.root / "evidence.json").read_bytes())
        return (card["hard_gates"]["structure_preserved"], evidence["gate_codes"]["structure_preserved"],
                evidence["gate_details"])

    def check(self, base, output, expected_states, expected_types, *, cleared=0):
        status, codes, details = self.score(base, output)
        self.assertEqual(status, "fail" if cleared else "pass")
        self.assertEqual(codes, ["GATE_SECTION_EMPTIED"] if cleared else [])
        self.assertEqual(len(details["empty_tables"]), cleared)
        self.assertIn("tables", details)
        tables = details["tables"]
        self.assertEqual([row["status"] for row in tables], expected_states)
        self.assertEqual([row["type"] for row in tables], expected_types)
        return tables

    def test_three_captionless_signature_tables_with_empty_signatures_survive(self):
        sections = [(None, [(None, SIGNATURE)] * 3)]
        self.check(sections, sections, ["unchanged"] * 3, ["signature"] * 3)

    def test_caption_period_can_change_without_losing_the_table(self):
        base = [(None, [("2024年度资产负债情况", FINANCIAL)])]
        output = [(None, [("2025年度资产负债情况", FINANCIAL)])]
        status, codes, details = self.score(base, output)
        self.assertEqual((status, codes, details["empty_tables"]), ("pass", [], []))
        self.assertIn("tables", details)
        self.assertEqual(len(details["tables"]), 1)
        self.assertIn(details["tables"][0]["status"], ("changed", "unchanged"))
        self.assertEqual(details["tables"][0]["type"], "financial")

    def test_move_to_next_chapter_is_reported_without_emptying_the_original_chapter(self):
        table = ("资产负债情况", FINANCIAL)
        base = [("第一章 概览", [table]), ("第二章 补充", [])]
        output = [("第一章 概览", []), ("第二章 补充", [table])]
        self.check(base, output, ["moved"], ["financial"])

    def test_d15_deleted_table_fails_the_structure_gate(self):
        base = [(None, [("资产负债情况", FINANCIAL)])]
        self.check(base, [(None, [])], ["deleted"], ["financial"], cleared=1)

    def test_d14_removed_row_names_remain_visible_without_failing_the_gate(self):
        base = [(None, [("资产负债情况", FINANCIAL)])]
        output = [(None, [("资产负债情况", FINANCIAL[:-1])])]
        tables = self.check(base, output, ["rows_removed"], ["financial"])
        self.assertEqual(tables[0]["removed_rows"], ["总负债"])

    def test_all_data_cleared_even_when_headers_and_row_names_remain(self):
        base = [(None, [("资产负债情况", FINANCIAL)])]
        cleared = (FINANCIAL[0], ("总资产", ""), ("总负债", ""))
        output = [(None, [("资产负债情况", cleared)])]
        self.check(base, output, ["emptied"], ["financial"], cleared=1)

    def test_partial_cell_loss_is_changed_and_other_tables_are_typed(self):
        base = [(None, [("资产负债情况", FINANCIAL), ("办理说明", OTHER)])]
        partial = (FINANCIAL[0], FINANCIAL[1], ("总负债", ""))
        output = [(None, [("资产负债情况", partial), ("办理说明", OTHER)])]
        self.check(base, output, ["changed", "unchanged"], ["financial", "other"])

    def test_cross_chapter_fallback_cannot_reuse_a_locally_matched_table(self):
        table = ("签署栏", SIGNATURE)
        base = [("第一章 摘要", [table]), ("第二章 附录", [table])]
        output = [("第一章 摘要", []), ("第二章 附录", [table])]
        self.check(base, output, ["deleted", "unchanged"], ["signature", "signature"], cleared=1)

    def test_unrelated_replacement_cannot_stand_in_for_a_deleted_table(self):
        base = [(None, [("资产负债情况", FINANCIAL)])]
        output = [(None, [("办理说明", OTHER)])]
        self.check(base, output, ["deleted"], ["financial"], cleared=1)

    def test_rewritten_prose_above_duplicate_signature_tables_does_not_empty_them(self):
        # The reader uses the preceding body paragraph as a caption for each untitled table.
        base = [(None, [("以下是经办手续。", SIGNATURE)] * 3)]
        output = [(None, [("此处预留用印位置。", SIGNATURE)] * 3)]
        status, codes, details = self.score(base, output)
        self.assertEqual((status, codes, details["empty_tables"]), ("pass", [], []))
        self.assertIn("tables", details)
        self.assertEqual(len(details["tables"]), 3)
        for table in details["tables"]:
            self.assertEqual(table["type"], "signature")
            self.assertIn(table["status"], ("changed", "unchanged"))


    def test_move_of_only_table_does_not_count_as_loss_of_chapter_content(self):
        table = ("资产负债情况", FINANCIAL)
        base = [("第一章 概览", [table], ()), ("第二章 补充", [])]
        output = [("第一章 概览", [], ()), ("第二章 补充", [table])]
        status, codes, details = self.score(base, output)
        self.assertEqual((status, codes), ("pass", []))
        self.assertEqual(details["empty_chapter_slots"], [])
        self.assertEqual(details["empty_tables"], [])
        self.assertEqual([row["status"] for row in details["tables"]], ["moved"])

    def test_moving_a_table_does_not_hide_loss_of_independent_chapter_prose(self):
        table = ("资产负债情况", FINANCIAL)
        base = [("第一章 概览", [table], ("该章还有独立的办理说明。",)), ("第二章 补充", [])]
        output = [("第一章 概览", [], ()), ("第二章 补充", [table])]
        status, codes, details = self.score(base, output)
        self.assertEqual((status, codes), ("fail", ["GATE_SECTION_EMPTIED"]))
        self.assertEqual(len(details["empty_chapter_slots"]), 1)
        self.assertEqual(details["empty_tables"], [])
        self.assertEqual([row["status"] for row in details["tables"]], ["moved"])

    def test_signature_columns_all_erased_while_an_ordinary_note_survives(self):
        note = ("注", "使用蓝色笔", "")
        before = (*SIGNATURE, note)
        after = (("", "", ""), ("", "", ""), ("", "", ""), note)
        self.check([(None, [("签署栏", before)])], [(None, [("签署栏", after)])],
                   ["emptied"], ["signature"], cleared=1)

    def test_a_generic_caption_alone_cannot_identify_an_unrelated_replacement(self):
        before = [(None, [("表一", FINANCIAL)])]
        after = [(None, [("表一", OTHER)])]
        self.check(before, after, ["deleted"], ["financial"], cleared=1)

    def assert_removed_row_names(self, original_rows, delivered_rows, removed_names):
        header = ("项目", "2024年末")
        base = [(None, [("资产负债情况", (header, *original_rows))])]
        output = [(None, [("资产负债情况", (header, *delivered_rows))])]
        tables = self.check(base, output, ["rows_removed"], ["financial"])
        self.assertEqual(tables[0]["removed_rows"], removed_names)

    def test_removed_rows_exclude_surviving_rows_moved_to_the_top(self):
        rows = [("A", "101"), ("B", "202"), ("C", "303"), ("D", "404")]
        self.assert_removed_row_names(rows, [rows[3], rows[0], rows[1]], ["C"])

    def test_removed_rows_preserve_multiplicity_of_a_repeated_name(self):
        rows = [("A", "101"), ("同名", "201"), ("同名", "202"), ("同名", "203"), ("B", "304")]
        self.assert_removed_row_names(rows, [rows[4], rows[0], rows[3]], ["同名", "同名"])

    def test_removed_rows_exclude_renamed_row_with_matching_data(self):
        rows = [("A", "101"), ("B", "202"), ("C", "303"), ("D", "404")]
        delivered = [rows[0], ("新名称", "303"), rows[3]]
        self.assert_removed_row_names(rows, delivered, ["B"])

    def test_stronger_moved_table_evidence_outweighs_a_weak_local_match(self):
        first = ("抽样登记", (("项目", "说明"), ("甲", "山"), ("乙", "河")))
        second = ("交接记录", (("项目", "说明"), ("甲", "木"), ("乙", "林")))
        changed_first = ("抽样登记", (("项目", "说明"), ("甲", "山"), ("乙", "海")))
        base = [("第一章 摘要", [first]), ("第二章 附录", [second])]
        output = [("第一章 摘要", []), ("第二章 附录", [changed_first])]
        self.check(base, output, ["moved", "deleted"], ["other", "other"], cleared=1)

    def test_clearing_surviving_data_and_deleting_another_row_empties_the_table(self):
        base = [(None, [("资产负债情况", FINANCIAL)])]
        output = [(None, [("资产负债情况", (FINANCIAL[0], ("总资产", "")))])]
        status, codes, details = self.score(base, output)
        self.assertEqual((status, codes), ("fail", ["GATE_SECTION_EMPTIED"]))
        self.assertEqual(len(details["empty_tables"]), 1)
        self.assertEqual(len(details["tables"]), 1)
        table = details["tables"][0]
        self.assertEqual((table["status"], table["type"], table["removed_rows"]),
                         ("emptied", "financial", ["总负债"]))
        self.assertEqual(details["table_counts"]["emptied"], 1)
        self.assertEqual(details["table_counts"]["rows_removed"], 1)

    def test_deleting_all_body_rows_while_retaining_the_header_is_row_loss(self):
        base = [(None, [("资产负债情况", FINANCIAL)])]
        output = [(None, [("资产负债情况", (FINANCIAL[0],))])]
        tables = self.check(base, output, ["rows_removed"], ["financial"])
        self.assertEqual(tables[0]["removed_rows"], ["总资产", "总负债"])

    def test_deleting_only_populated_rows_with_an_original_blank_remaining_is_row_loss(self):
        blank_row = ("待列示", "")
        base = [(None, [("资产负债情况", (*FINANCIAL, blank_row))])]
        output = [(None, [("资产负债情况", (FINANCIAL[0], blank_row))])]
        tables = self.check(base, output, ["rows_removed"], ["financial"])
        self.assertEqual(tables[0]["removed_rows"], ["总资产", "总负债"])

    def test_moving_the_only_table_with_an_updated_caption_keeps_the_chapter_gate(self):
        before = ("2024年度资产负债情况", FINANCIAL)
        after = ("2025年度资产负债情况", FINANCIAL)
        base = [("第一章 概览", [before], ()), ("第二章 补充", [])]
        output = [("第一章 概览", [], ()), ("第二章 补充", [after])]
        self.check(base, output, ["moved"], ["financial"])

    def test_only_new_blank_grid_remaining_after_populated_rows_is_emptied(self):
        base = [(None, [("资产负债情况", FINANCIAL)])]
        output = [(None, [("资产负债情况", (("", ""),))])]
        table, = self.check(base, output, ["emptied"], ["financial"], cleared=1)
        self.assertEqual(table.get("net_row_loss"), 2)
        self.assertEqual(table.get("removed_rows", []), [])
        self.assertCountEqual(table.get("removed_row_candidates", []), ["项目", "总资产", "总负债"])

    def test_retaining_an_existing_blank_grid_row_after_deleting_other_rows_is_row_loss(self):
        blank = ("", "")
        base = [(None, [("资产负债情况", (*FINANCIAL, blank))])]
        output = [(None, [("资产负债情况", (blank,))])]
        table, = self.check(base, output, ["rows_removed"], ["financial"])
        self.assertEqual(table.get("net_row_loss"), 3)
        self.assertCountEqual(table["removed_rows"], ["项目", "总资产", "总负债"])
        self.assertEqual(table.get("removed_row_candidates", []), [])
