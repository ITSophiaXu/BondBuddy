import hashlib
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from openpyxl import Workbook

from text_support import build_text_context, text_row


class ChangedFacts(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.material = Path(area.name) / "evidence.txt"
        self.material.write_text("报告期记录\n乙方示例有限公司评级 AA+。\n金额为 1200 万元。\n", encoding="utf-8")
        self.context = build_text_context([self.material])

    def classify(self, original, target):
        return text_row({"old_full": original, "new_full": target}, {}, self.context)

    def test_phrase_hit_retains_file_line_and_hash(self):
        row = self.classify("主体评级为 AA。", "主体评级为 AA+。")
        self.assertEqual(row["class"], "候选支持")
        self.assertEqual(row["recommended_status"], "unresolved")
        hit = row["evidence"]["hits"][0]
        self.assertEqual(hit["locator"], "line:2")
        self.assertEqual(hit["sha256"], hashlib.sha256(self.material.read_bytes()).hexdigest())

    def test_unrelated_digits_and_substrings_do_not_give_support(self):
        row = self.classify("余额 15 万元。", "余额 200 万元。")
        self.assertEqual((row["class"], row["recommended_status"]), ("A3候选", "missing"))
        self.assertTrue(row["evidence"]["materials"][0]["sha256"])
        self.assertTrue(row["evidence"]["queries"])

    def test_changed_name_is_bounded_and_not_a_whole_sentence(self):
        row = self.classify("主体为甲方样例有限公司。", "主体为乙方示例有限公司。")
        self.assertEqual(row["class"], "候选支持")
        self.assertIn("乙方示例有限公司", row["evidence"]["queries"])
        self.assertNotIn("主体为乙方示例有限公司。", row["evidence"]["queries"])

    def test_unmodified_facts_and_title_numbers_are_ignored(self):
        row = self.classify("公司在2024年积极推进。", "公司在2024年稳步推进。")
        self.assertEqual(row["class"], "A5")
        self.assertEqual(self.classify("第一章 概述", "第二章 概述")["class"], "A5")
        self.assertEqual(self.classify("公司发展", "公司持续发展")["evidence"]["queries"], [])

    def test_changed_date_requires_the_complete_date(self):
        row = self.classify("日期为2024年1月3日。", "日期为2025年1月3日。")
        self.assertEqual(row["evidence"]["queries"], ["2025年1月3日"])
        self.assertEqual(row["class"], "A3候选")

    def test_changed_value_must_not_collide_with_an_unchanged_occurrence(self):
        row = self.classify("上限为20万元，下限为15万元。", "上限为20万元，下限为20万元。")
        self.assertEqual(row["class"], "A3候选")
        self.assertTrue(any("20" in term for term in row["evidence"]["queries"]))

    def test_partial_support_lists_missing_facts(self):
        row = self.classify("评级AA，余额15万元。", "评级AA+，余额19万元。")
        self.assertEqual(row["class"], "候选支持")
        self.assertTrue(row["evidence"]["unmatched_queries"])
        self.assertEqual(row["recommended_status"], "unresolved")

    def test_empty_scope_and_mismatched_hash_block_negative_search(self):
        with self.assertRaises(ValueError):
            build_text_context([])
        with self.assertRaises(ValueError):
            build_text_context([{"path": self.material, "sha256": "0"*64}])





    def test_shorter_fact_still_changes_with_deletion_at_right_edge(self):
        row = self.classify("主体评级为AAA。", "主体评级为AA。")
        self.assertEqual(row["evidence"]["queries"], ["AA"])

    def test_explicit_people_list_cannot_use_role_or_single_character(self):
        row = text_row({"old":"张示例", "new":"王小明", "group":"人员与签署栏"}, {}, self.context)
        self.assertEqual(row["evidence"]["queries"], ["王小明"])
        row = text_row({"old":"董事", "new":"负责人", "group":"人员与签署栏"}, {}, self.context)
        self.assertEqual(row["class"], "A5")

    def test_multipart_periods_and_bond_regulatory_ids_are_not_isolated_numbers(self):
        self.assertIn("最近三年及一期", self.classify("最近两年", "最近三年及一期")["evidence"]["queries"])
        self.assertIn("示例〔2024〕123号", self.classify("示例〔2023〕10号", "示例〔2024〕123号")["evidence"]["queries"])

    def test_heading_and_list_enumeration_is_removed(self):
        self.assertEqual(self.classify("（1）表述说明", "（2）表述说明")["class"], "A5")



    def test_selectors_in_one_block_only_retrieve_their_own_fact(self):
        source = {"old_full":"评级AA，余额12万元。", "new_full":"评级AA+，余额19万元。", "mode":"selector"}
        rating = dict(source, old="", new="+", selector={"prefix":"评级AA", "suffix":"，余额1"})
        amount = dict(source, old="2", new="9", selector={"prefix":"，余额1","suffix":"万元。"})
        self.assertEqual(text_row(rating, {}, self.context)["evidence"]["queries"], ["AA+"])
        self.assertEqual(text_row(amount, {}, self.context)["evidence"]["queries"], ["19万元"])
        self.assertEqual(text_row(amount, {}, self.context)["class"], "A3候选")

    def test_bad_or_ambiguous_selector_rejected(self):
        row={"old_full":"甲3甲3", "new_full":"甲5甲5", "old":"3", "new":"5",
             "selector":{"prefix":"甲","suffix":""},"mode":"selector"}
        with self.assertRaises(ValueError):
            text_row(row, {}, self.context)


class RegisteredBlob(unittest.TestCase):
    def test_registered_extensions_read_addressed_excel_and_word_parts(self):
        with tempfile.TemporaryDirectory() as area:
            workbook = Path(area) / "table-blob"
            book = Workbook()
            book.active.title = "Data"
            book.active["B7"] = "文档记录"
            book.save(workbook)
            book.close()
            doc = Path(area) / "word-blob"
            with ZipFile(doc, "w") as archive:
                archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:tbl><w:tr><w:tc><w:p><w:r><w:t>登记事实</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>')
            context = build_text_context([{"path": workbook, "ext": ".xlsx", "role": "table"},
                                          {"path": doc, "ext": ".docx", "role": "report"}])
            self.assertEqual(context.lookup("文档记录")[0]["locator"], "sheet:Data!B7")
            self.assertEqual(context.lookup("登记事实")[0]["material_id"], "report")


if __name__ == "__main__":
    unittest.main()
