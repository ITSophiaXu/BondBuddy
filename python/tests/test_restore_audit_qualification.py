import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from docx import Document

from bondbuddy_file_authoring.check import resolve_revisions
from bondbuddy_file_authoring.direct_unit_guard import UnitGuard, _entry, _restore_text
from bondbuddy_file_authoring.direct_units import deleted_units
from bondbuddy_file_authoring.direct_worklist import visible
from bondbuddy_file_authoring.word_patch import Patcher


class RestoreAuditQualificationTests(unittest.TestCase):
    def restore(self, old, updated):
        author = "BondBuddy-QA"
        document = Document()
        paragraph = document.add_paragraph(old)._p
        patcher = Patcher(document._element, revision=True, author=author)
        patcher.patch(paragraph, old, updated)
        loc = "docx/p/0"
        lm = SimpleNamespace(tracked={loc:paragraph})
        facts = [u for u in deleted_units(old, updated, loc=loc) if u["kind"] == "audit_qualification"]
        self.assertTrue(facts, "missing historical qualification must appear in list_only")
        for fact in facts:
            _restore_text(fact, lm, author, None, patcher)
        rejected = deepcopy(paragraph)
        resolve_revisions(rejected, False, author)
        self.assertEqual(visible(rejected), old)
        return visible(paragraph)

    def test_only_one_of_two_qualifications_is_deleted(self):
        old = "2031年上半年未经审计和审阅的财务报告已披露，九月负债为3亿元。"
        updated = "2031年上半年未经审计的财务报告已披露，九月负债为5亿元。"
        self.assertEqual(self.restore(old, updated), old.replace("3亿元", "5亿元"))

    def test_historical_audit_by_an_accounting_firm_is_restored(self):
        old = "2031年1-6月财务报告未经会计师事务所审计，九月负债为3亿元。"
        updated = "2031年1-6月财务报告，九月负债为5亿元。"
        self.assertEqual(self.restore(old, updated), old.replace("3亿元", "5亿元"))

    def test_positive_and_negative_historical_conclusions_need_human_review(self):
        old = "2031年上半年未经审计和审阅的财务报告已披露。"
        updated = "2031年上半年经审计的财务报告已披露。"
        self.assertEqual(self.restore(old, updated), updated)

    def test_one_local_word_restoration_credits_both_missing_facts(self):
        old = "2031年上半年未经审计和审阅的财务报告已披露，九月负债为3亿元。"
        updated = "2031年上半年的财务报告已披露，九月负债为5亿元。"
        author, loc = "BondBuddy-QA", "docx/p/0"
        doc = Document()
        node = doc.add_paragraph(old)._p
        patcher = Patcher(doc._element, revision=True, author=author)
        patcher.patch(node, old, updated)
        units = [u for u in deleted_units(old, updated, loc=loc) if u["kind"] == "audit_qualification"]
        self.assertEqual(len(units), 2)
        guard = UnitGuard("revert", SimpleNamespace(data={"revision_author":author}), {}, None, {}, {})
        with patch("bondbuddy_file_authoring.direct_unit_guard.unit_deletion_report",
                   return_value=[(u,_entry(u,"s0")) for u in units]):
            self.assertTrue(guard.apply(SimpleNamespace(tracked={loc:node}),patcher))
        self.assertEqual(visible(node), old.replace("3亿元","5亿元"))
        self.assertEqual([entry["group"] for entry in guard.review.values()], ["restored","restored"])
