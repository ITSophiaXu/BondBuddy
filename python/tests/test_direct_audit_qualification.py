import unittest
from copy import deepcopy
from types import SimpleNamespace

from docx import Document
from bondbuddy_file_authoring import direct_units
from bondbuddy_file_authoring.check import resolve_revisions
from bondbuddy_file_authoring.direct_unit_guard import _restore_text
from bondbuddy_file_authoring.direct_worklist import visible
from bondbuddy_file_authoring.word_patch import Patcher


class HistoricalAuditTests(unittest.TestCase):
    def removed(self, before, after):
        return [u for u in direct_units.deleted_units(before, after, loc="docx/p/7")
                if u["kind"] == "audit_qualification"]

    def test_matched_sentence_loses_only_the_older_unaudited_source(self):
        before = "材料包括2030年度经审计的财务报告以及2031年1-6月未经审计的财务报告。"
        after = "材料包括2030年度经审计的财务报告以及2031年1-9月财务报表及附注。该期审计状态待核实。"
        lost = self.removed(before, after)
        self.assertEqual([(u["unit"],u["value"]) for u in lost],
                         [("docx/p/7#s1a2", "2031年1-6月未经审计的财务报告")])
        self.assertEqual(before[lost[0]["start"]:lost[0]["end"]], lost[0]["value"])

    def test_preserved_scope_and_period_in_an_adjacent_sentence(self):
        before = "2031年上半年财务报表未经审阅，发行人已披露负债总额。"
        after = "发行人已披露九月负债总额。2031年1-6月财务报表尚未审阅。"
        self.assertEqual(self.removed(before, after), [])

    def test_new_period_or_opposite_polarity_cannot_cover_an_original_qualification(self):
        original = "截至2031年6月末，合并财务报表未经审计，详见资金管理说明。"
        for new in (original.replace("6月", "9月"), original.replace("未经审计", "已经审计"),
                    original.replace("合并", "母公司")):
            with self.subTest(new=new):
                self.assertEqual(len(self.removed(original, new)), 1)

    def test_unscoped_or_unconfirmed_status_is_not_a_historical_fact(self):
        for phrase in ("公司应当接受审计。", "2031年上半年审阅状态待核实。", "2031年上半年尚未取得审计报告。"):
            self.assertEqual(self.removed(phrase, "该事项已核对。"), [])

    def test_selective_source_reinsertion_preserves_the_updated_source_and_both_word_views(self):
        old = "核对资料包括2030年度经审计的财务报告以及2031年1-6月未经审阅的财务报表。"
        new = "核对资料包括2030年度经审计的财务报告以及2031年1-9月财务报表及附注。该期审阅状态待核实。"
        document = Document()
        node = document.add_paragraph(old)._p
        patcher = Patcher(document._element, revision=True, author="BondBuddy-QA")
        patcher.patch(node, old, new)
        loc = "docx/p/7"
        fact, = self.removed(old, new)
        method = _restore_text(fact, SimpleNamespace(tracked={loc: node}), "BondBuddy-QA", None, patcher)
        self.assertEqual(method, "reinserted")
        self.assertEqual(visible(node), new.replace("以及", "以及2031年1-6月未经审阅的财务报表、"))
        rejected = deepcopy(node)
        resolve_revisions(rejected, False, "BondBuddy-QA")
        self.assertEqual(visible(rejected), old)
